"""Post-Retrieval Reranking service (`gemini-decision-1` + LiteLLM JSON fallback)."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from llama_index.core.postprocessor.types import BaseNodePostprocessor
from llama_index.core.schema import NodeWithScore, QueryBundle
from pydantic import ConfigDict, Field, PrivateAttr

from src.apps.decisions.client import DecisionsAPIClient

logger = logging.getLogger(__name__)

VALID_RERANKER_PROVIDERS = {"decisions", "litellm"}
DEFAULT_RERANK_TIMEOUT_SECONDS = 8.0
MAX_RERANK_CHUNK_CHARS = 1500

RERANK_RELEVANCE_RUBRIC: List[str] = [
    "Completely unrelated to the query.",
    "Mentions related keywords but does not help answer the query.",
    "Partially relevant background or context; insufficient on its own.",
    "Directly relevant and answers part or most of the query.",
    "Authoritative, exact passage that directly and completely answers the query.",
]


@dataclass(frozen=True)
class RerankConfig:
    """Decoupled configuration snapshot passed to Post-Retrieval Reranking helpers."""

    enabled: bool = False
    provider: str = "decisions"
    initial_top_k: int = 15
    top_n: int = 5
    min_score: float = 1.5

    @classmethod
    def from_project(cls, project: Any) -> "RerankConfig":
        """Build configuration from a Project instance, or disabled defaults when None."""
        if project is None:
            return cls(enabled=False)

        raw_provider = getattr(project, "reranker_provider", "decisions") or "decisions"
        provider = raw_provider if raw_provider in VALID_RERANKER_PROVIDERS else "decisions"

        try:
            initial_top_k = max(3, min(50, int(getattr(project, "rerank_initial_top_k", 15))))
        except (TypeError, ValueError):
            initial_top_k = 15

        try:
            top_n = max(1, min(20, int(getattr(project, "rerank_top_n", 5))))
        except (TypeError, ValueError):
            top_n = 5
        top_n = min(top_n, initial_top_k)

        raw_min = getattr(project, "rerank_min_score", 1.5)
        try:
            min_score = float(raw_min)
        except (TypeError, ValueError):
            min_score = 1.5
        if not math.isfinite(min_score):
            min_score = 1.5
        min_score = max(0.0, min(4.0, min_score))

        return cls(
            enabled=bool(getattr(project, "enable_reranking", False)),
            provider=provider,
            initial_top_k=initial_top_k,
            top_n=top_n,
            min_score=min_score,
        )


def _extract_node_text(nws: NodeWithScore) -> str:
    """Safely extract text content from a NodeWithScore instance."""
    inner = getattr(nws, "node", nws)
    get_content = getattr(inner, "get_content", None)
    if callable(get_content):
        try:
            content = get_content()
            if isinstance(content, str):
                return content
        except Exception:
            pass
    text = getattr(inner, "text", None)
    return text if isinstance(text, str) else ""


def _clamp_score(value: Any) -> Optional[float]:
    """Parse and clamp a numeric score onto [0.0, 4.0]; return None if invalid."""
    if isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return max(0.0, min(4.0, num))


def _format_rerank_payload(nodes: Sequence[NodeWithScore], query: str) -> str:
    """Format raw user query and 1,500-char truncated candidate chunks for scoring."""
    sections: List[str] = [f"[USER_QUERY]\n{(query or '').strip()}"]
    for idx, nws in enumerate(nodes):
        snippet = _extract_node_text(nws).strip()[:MAX_RERANK_CHUNK_CHARS]
        sections.append(f"[CHUNK_{idx}]\n{snippet}")
    return "\n\n".join(sections)


def _build_decisions_rerank_questions(count: int) -> Dict[str, Dict[str, Any]]:
    """Build 0-4 query-relevance score questions for each candidate chunk."""
    return {
        f"chunk_{idx}": {
            "type": "score",
            "instructions": (
                f"Rate how directly [CHUNK_{idx}] answers or helps answer [USER_QUERY] on the 0-4 rubric."
            ),
            "criteria": RERANK_RELEVANCE_RUBRIC,
        }
        for idx in range(count)
    }


def _score_with_decisions(
    nodes: Sequence[NodeWithScore],
    query: str,
    client: Optional[DecisionsAPIClient] = None,
) -> Tuple[Dict[int, float], Optional[str]]:
    """Score all candidate chunks in a single Decisions API call."""
    decisions_client = client or DecisionsAPIClient(timeout=DEFAULT_RERANK_TIMEOUT_SECONDS)
    payload = _format_rerank_payload(nodes, query)
    questions = _build_decisions_rerank_questions(len(nodes))

    result = decisions_client.create_decision(input_data=payload, questions=questions)
    if getattr(result, "error", ""):
        return {}, str(result.error)

    scores: Dict[int, float] = {}
    answers = getattr(result, "answers", None) or {}
    for idx in range(len(nodes)):
        ans = answers.get(f"chunk_{idx}")
        if ans is not None and ans.score is not None:
            clamped = _clamp_score(ans.score)
            if clamped is not None:
                scores[idx] = clamped
    return scores, None if scores else "Decisions API returned no valid rerank scores."


def _extract_json_dict(raw_text: str) -> Dict[str, Any]:
    """Parse JSON object from LiteLLM text, tolerating markdown code fences."""
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
    return {}


def _score_with_litellm(
    nodes: Sequence[NodeWithScore],
    query: str,
    model_id: str,
) -> Tuple[Dict[int, float], Optional[str]]:
    """Score all candidate chunks via LiteLLM structured JSON completion."""
    from src.apps.chat.llm_router import generate_llm_response

    payload = _format_rerank_payload(nodes, query)
    prompt = (
        "Score each candidate chunk ([CHUNK_0], [CHUNK_1], ...) on a 0.0 to 4.0 relevance scale "
        "for answering [USER_QUERY]:\n"
        "0 = completely unrelated, 1 = tangential keywords only, 2 = partial background, "
        "3 = directly relevant, 4 = exact authoritative answer.\n"
        'Return strict JSON: {"scores": {"0": <float>, "1": <float>, ...}}.\n\n'
        f"{payload}"
    )
    raw = generate_llm_response(
        prompt=prompt,
        model_id=model_id,
        temperature=0.0,
        max_tokens=512,
        disable_thinking=True,
        timeout=DEFAULT_RERANK_TIMEOUT_SECONDS,
        response_format={"type": "json_object"},
    )
    parsed = _extract_json_dict(raw)
    raw_scores = parsed.get("scores")
    if not isinstance(raw_scores, dict):
        return {}, "LiteLLM reranker returned malformed or missing 'scores' JSON."

    scores: Dict[int, float] = {}
    for idx in range(len(nodes)):
        val = raw_scores.get(str(idx))
        if val is None and idx in raw_scores:
            val = raw_scores[idx]
        if val is not None:
            clamped = _clamp_score(val)
            if clamped is not None:
                scores[idx] = clamped
    return scores, None if scores else "LiteLLM reranker returned zero valid numeric scores."


def _clone_node_with_rerank_score(
    nws: NodeWithScore,
    original_score: float,
    rerank_score: float,
) -> NodeWithScore:
    """Create a non-mutating NodeWithScore copy storing both original and rerank scores."""
    inner = getattr(nws, "node", None)
    existing_meta = dict(getattr(inner, "metadata", {}) or {}) if inner is not None else {}
    existing_meta["original_vector_score"] = original_score
    existing_meta["rerank_score"] = rerank_score

    if inner is not None:
        cloned_inner = copy.copy(inner)
        cloned_inner.metadata = existing_meta
    else:
        cloned_inner = inner

    return NodeWithScore(node=cloned_inner, score=rerank_score)


def _build_metadata(
    *,
    provider: str,
    candidates_in: int,
    candidates_out: int,
    dropped: int,
    top_score: Optional[float],
    latency_ms: float,
    status: str,
) -> Dict[str, Any]:
    """Construct consistent telemetry metadata dict for RERANKING spans."""
    return {
        "provider": provider,
        "candidates_in": candidates_in,
        "candidates_out": candidates_out,
        "dropped_below_threshold": dropped,
        "top_score": round(float(top_score), 4) if top_score is not None else None,
        "latency_ms": round(float(latency_ms), 2),
        "status": status,
    }


def rerank_chunks(
    nodes: Sequence[NodeWithScore],
    query: str,
    *,
    config: Optional[RerankConfig] = None,
    project: Any = None,
    model_id: Optional[str] = None,
    client: Optional[DecisionsAPIClient] = None,
) -> Tuple[List[NodeWithScore], Dict[str, Any]]:
    """
    Rerank candidate chunks in a single batched pass with threshold filtering and fail-open safety.
    """
    cfg = config if config is not None else RerankConfig.from_project(project)
    node_list = list(nodes or [])
    candidates_in = len(node_list)

    if candidates_in <= 1:
        top_score = float(getattr(node_list[0], "score", 0.0) or 0.0) if node_list else None
        return node_list, _build_metadata(
            provider=cfg.provider,
            candidates_in=candidates_in,
            candidates_out=candidates_in,
            dropped=0,
            top_score=top_score,
            latency_ms=0.0,
            status="SKIPPED",
        )

    t0 = time.monotonic()
    effective_model = model_id or getattr(project, "llm_model", None) or "gemini/gemini-2.5-flash-lite"

    scores: Dict[int, float] = {}
    err_reason: Optional[str] = None
    try:
        if cfg.provider == "litellm":
            scores, err_reason = _score_with_litellm(node_list, query, model_id=effective_model)
        else:
            scores, err_reason = _score_with_decisions(node_list, query, client=client)
    except Exception as exc:
        err_reason = str(exc)

    latency_ms = (time.monotonic() - t0) * 1000.0
    if not scores:
        logger.warning(
            "Post-retrieval reranker (%s) failed open; returning original top %d nodes: %s",
            cfg.provider,
            cfg.top_n,
            err_reason or "no scores returned",
        )
        fallback_nodes = node_list[: cfg.top_n]
        top_orig = float(getattr(fallback_nodes[0], "score", 0.0) or 0.0) if fallback_nodes else None
        return fallback_nodes, _build_metadata(
            provider=cfg.provider,
            candidates_in=candidates_in,
            candidates_out=len(fallback_nodes),
            dropped=0,
            top_score=top_orig,
            latency_ms=latency_ms,
            status="FAIL_OPEN",
        )

    scored_items: List[Tuple[Tuple[float, float, int], float, NodeWithScore]] = []
    for idx, nws in enumerate(node_list):
        orig_score = float(getattr(nws, "score", 0.0) or 0.0)
        r_score = scores.get(idx, 0.0)
        cloned = _clone_node_with_rerank_score(nws, orig_score, r_score)
        sort_key = (-r_score, -orig_score, idx)
        scored_items.append((sort_key, r_score, cloned))

    scored_items.sort(key=lambda item: item[0])

    kept = [item[2] for item in scored_items if item[1] >= cfg.min_score]
    if not kept:
        kept = [scored_items[0][2]]

    dropped = candidates_in - len(kept)
    final_nodes = kept[: cfg.top_n]
    top_rerank_score = float(scored_items[0][1])

    return final_nodes, _build_metadata(
        provider=cfg.provider,
        candidates_in=candidates_in,
        candidates_out=len(final_nodes),
        dropped=dropped,
        top_score=top_rerank_score,
        latency_ms=latency_ms,
        status="APPLIED",
    )


class ProjectRerankPostprocessor(BaseNodePostprocessor):
    """LlamaIndex BaseNodePostprocessor delegating to `rerank_chunks()`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    config: RerankConfig = Field(default_factory=RerankConfig)
    model_id: str = "gemini/gemini-2.5-flash-lite"
    _client: Optional[Any] = PrivateAttr(default=None)
    _last_metadata: Dict[str, Any] = PrivateAttr(default_factory=dict)

    def __init__(
        self,
        project: Any = None,
        *,
        config: Optional[RerankConfig] = None,
        model_id: Optional[str] = None,
        client: Optional[DecisionsAPIClient] = None,
    ) -> None:
        resolved_cfg = config if config is not None else RerankConfig.from_project(project)
        resolved_model = model_id or getattr(project, "llm_model", None) or "gemini/gemini-2.5-flash-lite"
        super().__init__(config=resolved_cfg, model_id=resolved_model)
        self._client = client
        self._last_metadata = {}

    @property
    def last_metadata(self) -> Dict[str, Any]:
        """Return telemetry metadata from the most recent postprocess call."""
        return dict(self._last_metadata)

    def _postprocess_nodes(
        self,
        nodes: List[NodeWithScore],
        query_bundle: Optional[QueryBundle] = None,
    ) -> List[NodeWithScore]:
        query_str = query_bundle.query_str if query_bundle is not None else ""
        reranked, meta = rerank_chunks(
            nodes,
            query_str,
            config=self.config,
            model_id=self.model_id,
            client=self._client,
        )
        self._last_metadata = meta
        return reranked
