"""Unit tests for Post-Retrieval Reranking service and ProjectRerankPostprocessor."""

import math
from types import SimpleNamespace

from llama_index.core.postprocessor.types import BaseNodePostprocessor
from llama_index.core.schema import NodeWithScore, QueryBundle, TextNode

from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.decisions.reranker import (
    MAX_RERANK_CHUNK_CHARS,
    ProjectRerankPostprocessor,
    RerankConfig,
    rerank_chunks,
)


def _make_nws(nid: str, text: str, score: float = 0.75, source: str = "doc.pdf") -> NodeWithScore:
    return NodeWithScore(
        node=TextNode(id_=nid, text=text, metadata={"file_name": source}),
        score=score,
    )


def test_rerank_config_from_project_defaults_and_clamping():
    """RerankConfig.from_project handles None, missing attrs, invalid bounds, and NaN."""
    assert RerankConfig.from_project(None) == RerankConfig(enabled=False)

    stub = SimpleNamespace(storage_type="postgres")
    assert RerankConfig.from_project(stub) == RerankConfig(enabled=False)

    bad_proj = SimpleNamespace(
        enable_reranking=True,
        reranker_provider="invalid",
        rerank_initial_top_k=100,
        rerank_top_n=25,
        rerank_min_score=math.nan,
    )
    cfg = RerankConfig.from_project(bad_proj)
    assert cfg.enabled is True
    assert cfg.provider == "decisions"
    assert cfg.initial_top_k == 50
    assert cfg.top_n == 20
    assert cfg.min_score == 1.5

    n_gt_k = SimpleNamespace(
        enable_reranking=True,
        reranker_provider="litellm",
        rerank_initial_top_k=4,
        rerank_top_n=10,
        rerank_min_score=2.0,
    )
    cfg2 = RerankConfig.from_project(n_gt_k)
    assert cfg2.provider == "litellm"
    assert cfg2.initial_top_k == 4
    assert cfg2.top_n == 4
    assert cfg2.min_score == 2.0


def test_rerank_chunks_skips_trivial_inputs():
    """Inputs with 0 or 1 node skip provider calls and return status='SKIPPED'."""
    calls = []

    class FakeClient:
        def create_decision(self, **kwargs):
            calls.append(kwargs)
            return DecisionResult()

    cfg = RerankConfig(enabled=True, provider="decisions", initial_top_k=15, top_n=5, min_score=1.5)

    out_empty, meta_empty = rerank_chunks([], "What is refund policy?", config=cfg, client=FakeClient())
    assert out_empty == []
    assert meta_empty["status"] == "SKIPPED"
    assert meta_empty["candidates_in"] == 0
    assert meta_empty["candidates_out"] == 0

    single = [_make_nws("n1", "Client cancellation gets 50% refund.", score=0.81)]
    out_single, meta_single = rerank_chunks(single, "What is refund policy?", config=cfg, client=FakeClient())
    assert len(out_single) == 1
    assert out_single[0].node.node_id == "n1"
    assert out_single[0].score == 0.81
    assert meta_single["status"] == "SKIPPED"
    assert meta_single["candidates_in"] == 1
    assert meta_single["candidates_out"] == 1
    assert calls == []


def test_rerank_chunks_decisions_single_pass_promotion_tiebreak_truncation_and_immutability():
    """Decisions reranker runs 1 batched call, truncates chunks, sorts with tie-breaks, and does not mutate input."""
    long_text = "A" * 2200
    nodes = [
        _make_nws("c0", "Cancellation by Venue gives full refund.", score=0.92),
        _make_nws("c1", long_text, score=0.70),
        _make_nws("c2", "Cancellation by Client within 14 days.", score=0.88),
        _make_nws("c3", "Unrelated parking terms.", score=0.95),
    ]
    captured = {}

    class FakeClient:
        def create_decision(self, input_data, questions):
            captured["input_data"] = input_data
            captured["questions"] = questions
            return DecisionResult(
                answers={
                    "chunk_0": DecisionAnswer(type="score", score=3.0),
                    "chunk_1": DecisionAnswer(type="score", score=3.0),
                    "chunk_2": DecisionAnswer(type="score", score=4.0),
                    "chunk_3": DecisionAnswer(type="score", score=1.0),
                },
                latency_ms=85,
            )

    cfg = RerankConfig(enabled=True, provider="decisions", initial_top_k=15, top_n=3, min_score=1.5)
    reranked, meta = rerank_chunks(nodes, "Cancellation by client?", config=cfg, client=FakeClient())

    # Payload formatting & truncation checks
    assert "[USER_QUERY]\nCancellation by client?" in captured["input_data"]
    assert "[CHUNK_0]" in captured["input_data"]
    assert ("A" * MAX_RERANK_CHUNK_CHARS) in captured["input_data"]
    assert ("A" * (MAX_RERANK_CHUNK_CHARS + 1)) not in captured["input_data"]
    assert set(captured["questions"].keys()) == {"chunk_0", "chunk_1", "chunk_2", "chunk_3"}
    assert all(q["type"] == "score" for q in captured["questions"].values())

    # Ordering: c2 (4.0) -> c0 (3.0, orig=0.92) -> c1 (3.0, orig=0.70); c3 (1.0 < 1.5) dropped
    assert [n.node.node_id for n in reranked] == ["c2", "c0", "c1"]
    assert reranked[0].score == 4.0
    assert reranked[0].node.metadata["rerank_score"] == 4.0
    assert reranked[0].node.metadata["original_vector_score"] == 0.88
    assert reranked[1].node.metadata["original_vector_score"] == 0.92

    # Original nodes untouched
    assert nodes[0].score == 0.92
    assert "rerank_score" not in nodes[0].node.metadata
    assert nodes[2].score == 0.88
    assert "original_vector_score" not in nodes[2].node.metadata

    assert meta["provider"] == "decisions"
    assert meta["status"] == "APPLIED"
    assert meta["candidates_in"] == 4
    assert meta["candidates_out"] == 3
    assert meta["dropped_below_threshold"] == 1
    assert meta["top_score"] == 4.0


def test_rerank_chunks_min_score_fallback_keeps_single_highest_chunk():
    """When all candidates score below min_score, retain the single highest-scoring chunk."""
    nodes = [
        _make_nws("c0", "Weak chunk A", score=0.90),
        _make_nws("c1", "Weak chunk B", score=0.60),
    ]

    class FakeClient:
        def create_decision(self, input_data, questions):
            return DecisionResult(
                answers={
                    "chunk_0": DecisionAnswer(type="score", score=0.5),
                    "chunk_1": DecisionAnswer(type="score", score=1.2),
                }
            )

    cfg = RerankConfig(enabled=True, provider="decisions", initial_top_k=15, top_n=5, min_score=1.5)
    reranked, meta = rerank_chunks(nodes, "Specific query", config=cfg, client=FakeClient())

    assert [n.node.node_id for n in reranked] == ["c1"]
    assert reranked[0].score == 1.2
    assert meta["candidates_out"] == 1
    assert meta["dropped_below_threshold"] == 1
    assert meta["top_score"] == 1.2
    assert meta["status"] == "APPLIED"


def test_rerank_chunks_partial_scores_assign_zero_to_omitted_indices():
    """If at least one valid score is returned, omitted indices receive 0.0 and scores clamp to [0, 4]."""
    nodes = [
        _make_nws("c0", "Chunk 0", score=0.9),
        _make_nws("c1", "Chunk 1", score=0.4),
    ]

    class FakeClient:
        def create_decision(self, input_data, questions):
            return DecisionResult(
                answers={
                    "chunk_1": DecisionAnswer(type="score", score=6.0),  # clamped to 4.0
                }
            )

    cfg = RerankConfig(enabled=True, provider="decisions", initial_top_k=15, top_n=5, min_score=1.0)
    reranked, meta = rerank_chunks(nodes, "Query", config=cfg, client=FakeClient())

    assert [n.node.node_id for n in reranked] == ["c1"]
    assert reranked[0].score == 4.0
    assert meta["top_score"] == 4.0
    assert meta["dropped_below_threshold"] == 1
    assert meta["status"] == "APPLIED"


def test_rerank_chunks_decisions_fail_open_on_error_or_empty_answers():
    """On error, timeout, or zero valid scores, fail open to original top_n nodes unchanged."""
    nodes = [
        _make_nws("c0", "First", score=0.9),
        _make_nws("c1", "Second", score=0.8),
        _make_nws("c2", "Third", score=0.7),
    ]

    class ErrorClient:
        def create_decision(self, input_data, questions):
            return DecisionResult(answers={}, error="Timeout after 8s")

    cfg = RerankConfig(enabled=True, provider="decisions", initial_top_k=15, top_n=2, min_score=1.5)
    out_err, meta_err = rerank_chunks(nodes, "Query", config=cfg, client=ErrorClient())
    assert [n.node.node_id for n in out_err] == ["c0", "c1"]
    assert out_err[0].score == 0.9
    assert meta_err["status"] == "FAIL_OPEN"

    class BoomClient:
        def create_decision(self, input_data, questions):
            raise TimeoutError("8s timeout")

    out_boom, meta_boom = rerank_chunks(nodes, "Query", config=cfg, client=BoomClient())
    assert [n.node.node_id for n in out_boom] == ["c0", "c1"]
    assert meta_boom["status"] == "FAIL_OPEN"


def test_rerank_chunks_litellm_provider_json_and_fences_and_fail_open(monkeypatch):
    """LiteLLM provider forwards model/timeout/json/disable_thinking, parses fenced JSON, and fails open on bad JSON."""
    nodes = [
        _make_nws("c0", "Alpha", score=0.9),
        _make_nws("c1", "Beta", score=0.7),
        _make_nws("c2", "Gamma", score=0.5),
    ]
    llm_calls = []

    def _fake_generate(**kwargs):
        llm_calls.append(kwargs)
        return '```json\n{"scores": {"0": -1.0, "1": 3.5, "2": 5.0}}\n```'

    monkeypatch.setattr("src.apps.chat.llm_router.generate_llm_response", _fake_generate)

    cfg = RerankConfig(enabled=True, provider="litellm", initial_top_k=15, top_n=2, min_score=1.5)
    project = SimpleNamespace(
        enable_reranking=True,
        reranker_provider="litellm",
        rerank_initial_top_k=15,
        rerank_top_n=2,
        rerank_min_score=1.5,
        llm_model="ollama/gemma4:12b-mlx",
    )

    reranked, meta = rerank_chunks(nodes, "Gamma query", config=cfg, project=project)

    assert len(llm_calls) == 1
    assert llm_calls[0]["model_id"] == "ollama/gemma4:12b-mlx"
    assert llm_calls[0]["temperature"] == 0.0
    assert llm_calls[0]["timeout"] == 8.0
    assert llm_calls[0]["response_format"] == {"type": "json_object"}
    assert llm_calls[0]["disable_thinking"] is True

    # c2 clamped 5.0 -> 4.0, c1 = 3.5, c0 clamped -1.0 -> 0.0 (dropped)
    assert [n.node.node_id for n in reranked] == ["c2", "c1"]
    assert reranked[0].score == 4.0
    assert reranked[1].score == 3.5
    assert meta["provider"] == "litellm"
    assert meta["status"] == "APPLIED"
    assert meta["dropped_below_threshold"] == 1

    # Malformed JSON -> FAIL_OPEN
    monkeypatch.setattr("src.apps.chat.llm_router.generate_llm_response", lambda **kw: "not json at all")
    out_bad, meta_bad = rerank_chunks(nodes, "Gamma query", config=cfg, project=project)
    assert [n.node.node_id for n in out_bad] == ["c0", "c1"]
    assert meta_bad["status"] == "FAIL_OPEN"


def test_project_rerank_postprocessor_subclass_and_postprocess():
    """ProjectRerankPostprocessor subclasses BaseNodePostprocessor and tracks last_metadata."""
    nodes = [
        _make_nws("c0", "Generic", score=0.9),
        _make_nws("c1", "Exact answer", score=0.6),
    ]

    class FakeClient:
        def create_decision(self, input_data, questions):
            return DecisionResult(
                answers={
                    "chunk_0": DecisionAnswer(type="score", score=1.0),
                    "chunk_1": DecisionAnswer(type="score", score=4.0),
                }
            )

    project = SimpleNamespace(
        enable_reranking=True,
        reranker_provider="decisions",
        rerank_initial_top_k=15,
        rerank_top_n=5,
        rerank_min_score=1.5,
        llm_model="gemini/gemini-2.5-flash-lite",
    )
    postprocessor = ProjectRerankPostprocessor(project, client=FakeClient())
    assert isinstance(postprocessor, BaseNodePostprocessor)

    out = postprocessor.postprocess_nodes(nodes, query_bundle=QueryBundle(query_str="Exact?"))
    assert [n.node.node_id for n in out] == ["c1"]
    assert postprocessor.last_metadata["status"] == "APPLIED"
    assert postprocessor.last_metadata["top_score"] == 4.0
