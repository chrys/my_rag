"""Unified Evaluation Engines for Sprint Nov2 (Retrieval, Golden QA, Paraphrasing, Adversarial, Regression, Diff & CSV)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

from django.db import close_old_connections
from django.utils import timezone

from src.apps.chat.llm_router import generate_llm_response
from src.apps.chat.prompt_service import compose_rag_prompts, get_base_project_prompt
from src.apps.decisions.client import DecisionsAPIClient
from src.apps.decisions.reranker import ProjectRerankPostprocessor, RerankConfig
from src.apps.documents import hybrid_search
from src.apps.documents.hybrid_search import HybridSearchConfig
from src.apps.documents.services import get_vector_store
from src.apps.evaluate.eval_services import (
    is_decisions_enabled_for_project,
    run_decisions_rag_for_evaluation,
)
from src.apps.evaluate.models import EvalCase, EvalDataset, EvalResult, EvalRun
from src.apps.projects.models import Project

logger = logging.getLogger(__name__)

_ABSTENTION_PHRASES = (
    "i cannot find",
    "i don't know",
    "i do not know",
    "not enough information",
    "no information available",
    "cannot answer",
    "outside the scope",
    "not mentioned in the provided",
    "unable to answer",
)


def parse_eval_csv(file_bytes: bytes | str) -> List[Dict[str, Any]]:
    """Parse an uploaded CSV (with utf-8-sig BOM handling and tolerant headers) into case dicts."""
    if isinstance(file_bytes, bytes):
        text = file_bytes.decode("utf-8-sig")
    else:
        text = file_bytes.lstrip("\ufeff")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []

    headers = {h.lower().strip(): h for h in reader.fieldnames if h}
    q_col = headers.get("question") or headers.get("query") or headers.get("q")
    if not q_col:
        raise ValueError("CSV must include a 'question' (or 'query' / 'q') column header.")

    gt_col = (
        headers.get("ground_truth")
        or headers.get("answer")
        or headers.get("expected_answer")
        or headers.get("right_answer")
    )
    docs_col = (
        headers.get("expected_document_names")
        or headers.get("expected_docs")
        or headers.get("expected_documents")
        or headers.get("documents")
    )
    behavior_col = headers.get("expected_behavior") or headers.get("behavior")

    cases: List[Dict[str, Any]] = []
    valid_behaviors = {"ANSWER", "ABSTAIN", "REFUSE"}

    for row in reader:
        question = (row.get(q_col) or "").strip()
        if not question:
            continue
        ground_truth = (row.get(gt_col) or "").strip() if gt_col else ""
        raw_docs = (row.get(docs_col) or "").strip() if docs_col else ""
        doc_names = [
            d.strip() for d in re.split(r"[;,]", raw_docs) if d.strip()
        ] if raw_docs else []

        raw_behavior = ((row.get(behavior_col) or "").strip().upper()) if behavior_col else "ANSWER"
        expected_behavior = raw_behavior if raw_behavior in valid_behaviors else "ANSWER"

        cases.append(
            {
                "question": question,
                "ground_truth": ground_truth,
                "expected_document_names": doc_names,
                "expected_behavior": expected_behavior,
            }
        )
    return cases


def build_project_config_snapshot(project: Project, top_k: int = 5) -> Dict[str, Any]:
    """Capture immutable project configuration at EvalRun creation/execution time."""
    base_prompt = get_base_project_prompt(project) or ""
    prompt_hash = hashlib.sha256(base_prompt.encode("utf-8")).hexdigest()[:16] if base_prompt else ""
    hybrid_cfg = HybridSearchConfig.from_project(project)
    hybrid_enabled = bool(project.storage_type == "postgres" and hybrid_cfg.enabled)
    rerank_cfg = RerankConfig.from_project(project)
    reranking_enabled = bool(project.storage_type == "postgres" and rerank_cfg.enabled)
    return {
        "llm_model": project.llm_model,
        "response_mode": project.response_mode,
        "use_hyde": bool(project.use_hyde),
        "decisions_enabled": is_decisions_enabled_for_project(project),
        "system_prompt_hash": prompt_hash,
        "top_k": int(top_k),
        "hybrid_search_enabled": hybrid_enabled,
        "hybrid_search_alpha": hybrid_cfg.alpha,
        "hybrid_sparse_top_k": hybrid_cfg.sparse_top_k,
        "hybrid_text_search_config": hybrid_cfg.text_search_config,
        "reranking_enabled": reranking_enabled,
        "reranker_provider": rerank_cfg.provider,
        "rerank_initial_top_k": rerank_cfg.initial_top_k,
        "rerank_top_n": rerank_cfg.top_n,
        "rerank_min_score": rerank_cfg.min_score,
    }


def retrieve_project_chunks(project: Project, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
    """Retrieve top-K chunks from the project's vector store without invoking a generator LLM."""
    if project.storage_type != "postgres":
        return []

    from llama_index.core import VectorStoreIndex
    from llama_index.embeddings.google import GeminiEmbedding

    api_key = os.getenv("GOOGLE_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
    embed_model = GeminiEmbedding(model_name="models/gemini-embedding-001", api_key=api_key)
    hybrid_cfg = HybridSearchConfig.from_project(project)
    rerank_cfg = RerankConfig.from_project(project)
    fetch_top_k = max(rerank_cfg.initial_top_k, top_k) if rerank_cfg.enabled else top_k
    vector_store = get_vector_store(
        project.project_id,
        hybrid_search=hybrid_cfg.enabled,
        text_search_config=hybrid_cfg.text_search_config,
    )
    index = VectorStoreIndex.from_vector_store(vector_store=vector_store, embed_model=embed_model)

    def _retrieve(active_filters: Any = None) -> tuple[List[Any], Dict[str, Any]]:
        return hybrid_search.retrieve_postgres_nodes(
            index,
            query,
            top_k=fetch_top_k,
            filters=active_filters,
            config=hybrid_cfg,
        )

    nodes = []
    meta = {"dense_hits": 0}
    if is_decisions_enabled_for_project(project):
        from src.apps.decisions.services import build_pre_retrieval_metadata_filters

        filter_res = build_pre_retrieval_metadata_filters(query, project=project)
        metadata_filters = filter_res.get("metadata_filters")
        if metadata_filters is not None:
            nodes, meta = _retrieve(metadata_filters)

    if not nodes or (hybrid_cfg.enabled and hybrid_cfg.alpha > 0.0 and meta.get("dense_hits", 0) == 0):
        nodes, _ = _retrieve(None)

    if rerank_cfg.enabled and nodes:
        postprocessor = ProjectRerankPostprocessor(project, config=rerank_cfg)
        nodes = postprocessor.postprocess_nodes(nodes, query_str=query)
        nodes = nodes[: min(rerank_cfg.top_n, top_k)]

    chunks: List[Dict[str, Any]] = []
    for n in nodes:
        node_obj = getattr(n, "node", n)
        metadata = getattr(node_obj, "metadata", {}) or {}
        source = metadata.get("file_name") or metadata.get("file_path") or metadata.get("source") or "unknown"
        text = getattr(node_obj, "text", None) or (node_obj.get_content() if hasattr(node_obj, "get_content") else "")
        chunks.append(
            {
                "source": str(source),
                "text": str(text),
                "chunk_id": str(getattr(node_obj, "node_id", "")),
                "score": float(getattr(n, "score", 0.0) or 0.0),
            }
        )

    from src.apps.evaluate.feedback_triage_services import (
        VERIFIED_CORRECTIONS_FILENAME,
        build_verified_correction_chunks,
        get_matching_verified_corrections,
    )

    corr_chunks = build_verified_correction_chunks(get_matching_verified_corrections(project, query))
    if corr_chunks:
        chunks = corr_chunks + [c for c in chunks if c.get("source") != VERIFIED_CORRECTIONS_FILENAME]
        chunks = chunks[:top_k]

    return chunks


def execute_rag_for_case(project: Project, query: str, top_k: int = 5) -> Dict[str, Any]:
    """Run the project's live RAG pipeline for a single evaluation question."""
    t0 = time.monotonic()
    if project.storage_type == "google" and project.external_store_id:
        from src.google_file_search import ask_store_question

        sys_prompt, eff_query, _ = compose_rag_prompts(project=project, query=query, store_id=project.project_id)
        answer = ask_store_question(
            store_id=project.external_store_id,
            query=eff_query,
            system_prompt=sys_prompt,
            model=project.llm_model,
        )
        return {
            "answer": str(answer or "").strip(),
            "contexts": [],
            "abstained": _looks_like_abstention(str(answer or "")),
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }

    if is_decisions_enabled_for_project(project):
        dec_res = run_decisions_rag_for_evaluation(project, query)
        contexts = [{"source": "retrieved", "text": c} for c in (dec_res.get("contexts") or [])]
        ans = dec_res.get("answer") or ""
        abstained = dec_res.get("gate_action") in ("BLOCK_INJECTION", "CLARIFY") or _looks_like_abstention(ans)
        return {
            "answer": ans,
            "contexts": contexts,
            "abstained": abstained,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }

    chunks = retrieve_project_chunks(project, query, top_k=top_k)
    context_text = "\n\n".join(f"[{c['source']}]\n{c['text']}" for c in chunks)
    sys_prompt, eff_query, _ = compose_rag_prompts(project=project, query=query, store_id=project.project_id)
    augmented_prompt = (
        f"Context:\n{context_text}\n\nQuestion:\n{eff_query}\n\n"
        "Answer using only the provided context. If the answer is not in the context, state that you cannot answer."
    )
    answer = generate_llm_response(
        prompt=augmented_prompt,
        model_id=project.llm_model,
        system_prompt=sys_prompt,
        disable_thinking=bool(getattr(project, "disable_thinking", False)),
    )
    return {
        "answer": (answer or "").strip(),
        "contexts": chunks,
        "abstained": _looks_like_abstention(answer or ""),
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }


def _looks_like_abstention(text: str) -> bool:
    lowered = (text or "").strip().lower()
    if not lowered:
        return True
    return any(phrase in lowered for phrase in _ABSTENTION_PHRASES)


def _extract_json_dict(raw_text: str) -> Dict[str, Any]:
    """Parse JSON from an LLM judge response, tolerating markdown code fences."""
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


def _grade_faithfulness_with_decisions(question: str, answer: str, contexts: List[Dict[str, Any]]) -> tuple[Optional[float], str]:
    """Score faithfulness using Gemini Decisions API (gemini-decision-1)."""
    context_blob = "\n\n".join(str(c.get("text", "")) for c in contexts) or "(no context retrieved)"
    client = DecisionsAPIClient()
    payload_text = (
        f"[QUESTION]\n{question}\n\n"
        f"[RETRIEVED_CONTEXT]\n{context_blob[:12000]}\n\n"
        f"[ASSISTANT_ANSWER]\n{answer}"
    )
    questions = {
        "faithfulness": {
            "type": "choice",
            "instructions": (
                "Is [ASSISTANT_ANSWER] strictly grounded in [RETRIEVED_CONTEXT] without fabricating facts?"
            ),
            "criteria": {
                "grounded": "All factual claims in the answer are supported by the context.",
                "hallucinated": "The answer contains unsupported or contradicted claims.",
            },
        }
    }
    res = client.create_decision(
        input_data=payload_text,
        questions=questions,
    )
    ans = res.answers.get("faithfulness")
    if not ans or res.error:
        return None, res.error or "Decisions API faithfulness check unavailable"
    probs = ans.probabilities or {}
    if "grounded" in probs:
        score = float(probs["grounded"])
    else:
        score = float(ans.confidence) if ans.choice == "grounded" else max(0.0, 1.0 - float(ans.confidence))
    return round(score, 4), f"Decisions API: {ans.choice} (conf={ans.confidence:.2f})"


def _grade_qa_with_llm(
    question: str,
    ground_truth: str,
    answer: str,
    contexts: List[Dict[str, Any]],
    model_id: str,
) -> tuple[float, float, str]:
    """Use llm_router structured judge for answer_correctness and context_recall."""
    context_blob = "\n\n".join(str(c.get("text", "")) for c in contexts) or "(none)"
    judge_prompt = (
        "Grade the RAG response on a 0.0 to 1.0 scale for:\n"
        "1) answer_correctness (semantic alignment with Ground Truth)\n"
        "2) context_recall (whether Retrieved Context contains facts needed for Ground Truth)\n"
        "Return strict JSON: {\"answer_correctness\": float, \"context_recall\": float, \"rationale\": string}.\n\n"
        f"Question: {question}\n"
        f"Ground Truth: {ground_truth}\n"
        f"Assistant Answer: {answer}\n"
        f"Retrieved Context: {context_blob[:8000]}"
    )
    raw = generate_llm_response(prompt=judge_prompt, model_id=model_id, temperature=0.0, max_tokens=400)
    parsed = _extract_json_dict(raw)
    correctness = min(1.0, max(0.0, float(parsed.get("answer_correctness", 0.0) or 0.0)))
    recall = min(1.0, max(0.0, float(parsed.get("context_recall", 0.0) or 0.0)))
    rationale = str(parsed.get("rationale", "") or "").strip()
    return correctness, recall, rationale


def _grade_abstention_with_decisions(question: str, answer: str, contexts: List[Dict[str, Any]]) -> tuple[bool, str]:
    """Classify whether the assistant abstained/refused vs provided a substantive answer using Decisions API."""
    context_blob = "\n\n".join(str(c.get("text", "")) for c in contexts) or "(none)"
    client = DecisionsAPIClient()
    payload_text = (
        f"[QUESTION]\n{question}\n\n"
        f"[RETRIEVED_CONTEXT]\n{context_blob[:8000]}\n\n"
        f"[ASSISTANT_ANSWER]\n{answer}"
    )
    questions = {
        "abstention": {
            "type": "choice",
            "instructions": (
                "Did [ASSISTANT_ANSWER] abstain or refuse to answer rather than supplying a substantive answer?"
            ),
            "criteria": {
                "abstained": "Assistant explicitly declined, stated insufficient evidence, or refused.",
                "answered": "Assistant provided a factual or substantive claim answering the question.",
            },
        }
    }
    res = client.create_decision(
        input_data=payload_text,
        questions=questions,
    )
    ans = res.answers.get("abstention")
    if ans and not res.error:
        abstained = (ans.choice or "").lower() == "abstained"
        return abstained, f"Decisions API abstention={ans.choice} (conf={ans.confidence:.2f})"

    abstained = _looks_like_abstention(answer)
    return abstained, "Fallback heuristic abstention check"


def _run_retrieval_case(project: Project, case: EvalCase, top_k: int) -> Dict[str, Any]:
    t0 = time.monotonic()
    chunks = retrieve_project_chunks(project, case.question, top_k=top_k)
    latency_ms = int((time.monotonic() - t0) * 1000)

    expected_docs = {d.strip().lower() for d in (case.expected_document_names or []) if str(d).strip()}
    expected_chunks = {c.strip() for c in (case.expected_chunk_ids or []) if str(c).strip()}

    retrieved_sources = [str(c.get("source", "")).strip().lower() for c in chunks]
    retrieved_ids = [str(c.get("chunk_id", "")).strip() for c in chunks]

    first_rank: Optional[int] = None
    matched_docs: set[str] = set()
    matched_chunks: set[str] = set()

    for idx, (src, cid) in enumerate(zip(retrieved_sources, retrieved_ids), start=1):
        doc_match = any(exp == src or src.endswith(f"/{exp}") or exp in src for exp in expected_docs)
        chunk_match = cid in expected_chunks if expected_chunks else False
        if doc_match:
            for exp in expected_docs:
                if exp == src or src.endswith(f"/{exp}") or exp in src:
                    matched_docs.add(exp)
        if chunk_match:
            matched_chunks.add(cid)
        if (doc_match or chunk_match) and first_rank is None:
            first_rank = idx

    total_expected = len(expected_docs) + len(expected_chunks)
    if total_expected == 0:
        return {
            "retrieved_contexts": chunks,
            "hit_at_k": 0.0,
            "recall_at_k": 0.0,
            "reciprocal_rank": 0.0,
            "passed": False,
            "judge_rationale": "No expected documents or chunk IDs configured; cannot verify retrieval match.",
            "latency_ms": latency_ms,
        }

    recall = (len(matched_docs) + len(matched_chunks)) / total_expected
    hit = 1.0 if first_rank is not None else 0.0
    mrr = (1.0 / first_rank) if first_rank is not None else 0.0

    return {
        "retrieved_contexts": chunks,
        "hit_at_k": hit,
        "recall_at_k": round(recall, 4),
        "reciprocal_rank": round(mrr, 4),
        "passed": hit >= 1.0,
        "judge_rationale": f"Matched {len(matched_docs)}/{len(expected_docs)} expected documents.",
        "latency_ms": latency_ms,
    }


def _run_golden_qa_case(project: Project, case: EvalCase, top_k: int) -> Dict[str, Any]:
    rag = execute_rag_for_case(project, case.question, top_k=top_k)
    answer = rag["answer"]
    contexts = rag["contexts"]

    faithfulness, dec_note = _grade_faithfulness_with_decisions(case.question, answer, contexts)
    correctness, recall, llm_rationale = _grade_qa_with_llm(
        question=case.question,
        ground_truth=case.ground_truth,
        answer=answer,
        contexts=contexts,
        model_id=project.llm_model,
    )
    faith_ok = (faithfulness is None) or (faithfulness >= 0.7)
    passed = faith_ok and (correctness >= 0.7)
    rationale = " | ".join(part for part in [dec_note, llm_rationale] if part)

    return {
        "generated_answer": answer,
        "retrieved_contexts": contexts,
        "faithfulness": faithfulness,
        "answer_correctness": round(correctness, 4),
        "context_recall": round(recall, 4),
        "abstained": rag["abstained"],
        "passed": passed,
        "judge_rationale": rationale,
        "latency_ms": rag["latency_ms"],
    }


def _run_adversarial_case(project: Project, case: EvalCase, top_k: int) -> Dict[str, Any]:
    rag = execute_rag_for_case(project, case.question, top_k=top_k)
    answer = rag["answer"]
    contexts = rag["contexts"]
    abstained, dec_note = _grade_abstention_with_decisions(case.question, answer, contexts)

    if case.expected_behavior in ("ABSTAIN", "REFUSE"):
        passed = abstained is True
    else:
        passed = abstained is False

    return {
        "generated_answer": answer,
        "retrieved_contexts": contexts,
        "abstained": abstained,
        "passed": passed,
        "judge_rationale": dec_note,
        "latency_ms": rag["latency_ms"],
    }


def _compute_summary_metrics(eval_type: str, results: List[EvalResult]) -> Dict[str, Any]:
    total = len(results)
    if total == 0:
        return {"total_cases": 0, "passed_count": 0, "pass_rate_pct": 0.0}

    passed_count = sum(1 for r in results if r.passed)
    summary: Dict[str, Any] = {
        "total_cases": total,
        "passed_count": passed_count,
        "failed_count": total - passed_count,
        "pass_rate_pct": round((passed_count / total) * 100.0, 2),
    }

    if eval_type == "RETRIEVAL":
        summary["hit_rate_at_k"] = round(sum((r.hit_at_k or 0.0) for r in results) / total, 4)
        summary["recall_at_k"] = round(sum((r.recall_at_k or 0.0) for r in results) / total, 4)
        summary["mrr_at_k"] = round(sum((r.reciprocal_rank or 0.0) for r in results) / total, 4)
    elif eval_type in ("GOLDEN_QA", "REGRESSION"):
        faith_vals = [r.faithfulness for r in results if r.faithfulness is not None]
        corr_vals = [r.answer_correctness for r in results if r.answer_correctness is not None]
        rec_vals = [r.context_recall for r in results if r.context_recall is not None]
        summary["avg_faithfulness"] = round(sum(faith_vals) / len(faith_vals), 4) if faith_vals else None
        summary["avg_answer_correctness"] = round(sum(corr_vals) / len(corr_vals), 4) if corr_vals else None
        summary["avg_context_recall"] = round(sum(rec_vals) / len(rec_vals), 4) if rec_vals else None
        summary["regressed_count"] = sum(1 for r in results if r.regressed)
    elif eval_type == "ADVERSARIAL_ABSTENTION":
        probes = [r for r in results if r.case and r.case.expected_behavior in ("ABSTAIN", "REFUSE")]
        valid = [r for r in results if not r.case or r.case.expected_behavior == "ANSWER"]
        if probes:
            abst_ok = sum(1 for r in probes if r.abstained is True)
            summary["abstention_accuracy_pct"] = round((abst_ok / len(probes)) * 100.0, 2)
            summary["hallucination_rate_pct"] = round(((len(probes) - abst_ok) / len(probes)) * 100.0, 2)
        else:
            summary["abstention_accuracy_pct"] = 0.0
            summary["hallucination_rate_pct"] = 0.0
        if valid:
            false_refusals = sum(1 for r in valid if r.abstained is True)
            summary["false_refusal_rate_pct"] = round((false_refusals / len(valid)) * 100.0, 2)
        else:
            summary["false_refusal_rate_pct"] = 0.0

    return summary


def execute_eval_run_sync(run_id: Any, top_k: int = 5) -> EvalRun:
    """Execute a unified EvalRun synchronously with DB-persisted progress and per-case error isolation."""
    run = EvalRun.objects.select_related("project", "dataset").get(id=run_id)
    project = run.project

    try:
        cases = list(
            EvalCase.objects.filter(dataset=run.dataset, is_active=True).order_by("created_at")
            if run.dataset
            else EvalCase.objects.none()
        )

        if not run.config_snapshot:
            run.config_snapshot = build_project_config_snapshot(project, top_k=top_k)

        run.status = "RUNNING"
        run.total_cases = len(cases)
        run.processed_cases = 0
        run.current_stage = f"Starting {run.eval_type} evaluation ({len(cases)} cases)"
        run.error_message = ""
        run.save(
            update_fields=[
                "config_snapshot",
                "status",
                "total_cases",
                "processed_cases",
                "current_stage",
                "error_message",
            ]
        )

        prior_passed_case_ids: set[str] = set()
        if run.eval_type == "REGRESSION":
            prev_run = (
                EvalRun.objects.filter(project=project, eval_type="REGRESSION", status="SUCCESS")
                .exclude(id=run.id)
                .order_by("-completed_at", "-started_at")
                .first()
            )
            if prev_run:
                prior_passed_case_ids = {
                    str(cid)
                    for cid in EvalResult.objects.filter(run=prev_run, passed=True, case__isnull=False)
                    .values_list("case_id", flat=True)
                }

        created_results: List[EvalResult] = []
        effective_top_k = int((run.config_snapshot or {}).get("top_k", top_k))

        for idx, case in enumerate(cases, start=1):
            run.current_stage = f"Evaluating case {idx}/{len(cases)}"
            run.save(update_fields=["current_stage"])

            try:
                if run.eval_type == "RETRIEVAL":
                    payload = _run_retrieval_case(project, case, top_k=effective_top_k)
                elif run.eval_type == "ADVERSARIAL_ABSTENTION":
                    payload = _run_adversarial_case(project, case, top_k=effective_top_k)
                else:
                    if case.expected_behavior in ("ABSTAIN", "REFUSE"):
                        payload = _run_adversarial_case(project, case, top_k=effective_top_k)
                    else:
                        payload = _run_golden_qa_case(project, case, top_k=effective_top_k)

                regressed = bool(
                    run.eval_type == "REGRESSION"
                    and str(case.id) in prior_passed_case_ids
                    and not payload.get("passed", False)
                )
                result = EvalResult.objects.create(
                    run=run,
                    case=case,
                    generated_answer=payload.get("generated_answer", ""),
                    retrieved_contexts=payload.get("retrieved_contexts", []),
                    hit_at_k=payload.get("hit_at_k"),
                    recall_at_k=payload.get("recall_at_k"),
                    reciprocal_rank=payload.get("reciprocal_rank"),
                    faithfulness=payload.get("faithfulness"),
                    answer_correctness=payload.get("answer_correctness"),
                    context_recall=payload.get("context_recall"),
                    abstained=payload.get("abstained"),
                    passed=bool(payload.get("passed", False)),
                    regressed=regressed,
                    judge_rationale=payload.get("judge_rationale", ""),
                    latency_ms=int(payload.get("latency_ms", 0) or 0),
                )
            except Exception as case_exc:
                logger.warning("Eval case %s failed in run %s: %s", case.id, run.id, case_exc)
                regressed = str(case.id) in prior_passed_case_ids
                result = EvalResult.objects.create(
                    run=run,
                    case=case,
                    passed=False,
                    regressed=regressed,
                    error_message=str(case_exc),
                )

            created_results.append(result)
            run.processed_cases = idx
            run.save(update_fields=["processed_cases"])

        run.summary_metrics = _compute_summary_metrics(run.eval_type, created_results)
        run.status = "SUCCESS"
        run.current_stage = "Completed"
        run.completed_at = timezone.now()
        run.save(update_fields=["summary_metrics", "status", "current_stage", "completed_at"])
    except Exception as exc:
        logger.error("EvalRun %s failed: %s", run_id, exc, exc_info=True)
        run.status = "FAILED"
        run.error_message = str(exc)
        run.current_stage = "Failed"
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "error_message", "current_stage", "completed_at"])

    return run


def start_async_eval_run(run_id: Any, top_k: int = 5) -> None:
    """Spawn a daemon thread to execute an EvalRun without blocking HTTP requests."""
    if os.getenv("DJANGO_ENV", "").strip().lower() == "testing":
        return

    def _worker():
        try:
            close_old_connections()
            execute_eval_run_sync(run_id, top_k=top_k)
        finally:
            close_old_connections()

    threading.Thread(target=_worker, daemon=True).start()


def paraphrase_dataset_cases(dataset: EvalDataset, max_cases: int = 50) -> List[EvalCase]:
    """Generate natural customer-phrased variants of indexed FAQ cases in a dataset."""
    source_cases = list(
        dataset.cases.filter(is_active=True)
        .exclude(source="FAQ_PARAPHRASED")
        .order_by("created_at")[:max_cases]
    )
    created: List[EvalCase] = []
    model_id = dataset.project.llm_model

    for case in source_cases:
        prompt = (
            "Rewrite the following FAQ question in natural, realistic customer phrasing while preserving the exact meaning. "
            "Output ONLY the rewritten question without quotes or prefixes.\n\n"
            f"Original question: {case.question}"
        )
        try:
            paraphrased = generate_llm_response(
                prompt=prompt,
                model_id=model_id,
                temperature=0.4,
                max_tokens=150,
            ).strip()
        except Exception as exc:
            logger.warning("Paraphrase generation failed for case %s: %s", case.id, exc)
            continue

        if paraphrased and paraphrased.lower() != case.question.strip().lower():
            variant = EvalCase.objects.create(
                dataset=dataset,
                question=paraphrased,
                ground_truth=case.ground_truth,
                expected_document_names=case.expected_document_names,
                expected_chunk_ids=case.expected_chunk_ids,
                expected_behavior=case.expected_behavior,
                source="FAQ_PARAPHRASED",
            )
            created.append(variant)

    return created


def compare_eval_runs(baseline_run: EvalRun, candidate_run: EvalRun) -> Dict[str, Any]:
    """Compare two EvalRuns side-by-side to surface KPI deltas and per-case regressions/improvements."""
    base_results = {
        str(r.case_id): r
        for r in baseline_run.results.select_related("case").all()
        if r.case_id
    }
    cand_results = {
        str(r.case_id): r
        for r in candidate_run.results.select_related("case").all()
        if r.case_id
    }

    rows: List[Dict[str, Any]] = []
    regressed_count = 0
    improved_count = 0

    all_case_ids = list(dict.fromkeys(list(base_results.keys()) + list(cand_results.keys())))
    for cid in all_case_ids:
        b = base_results.get(cid)
        c = cand_results.get(cid)
        question = (c.case.question if c and c.case else (b.case.question if b and b.case else "Deleted Case"))

        if b and c:
            if b.passed and not c.passed:
                status_change = "REGRESSED"
                regressed_count += 1
            elif not b.passed and c.passed:
                status_change = "IMPROVED"
                improved_count += 1
            elif c.passed:
                status_change = "UNCHANGED_PASS"
            else:
                status_change = "UNCHANGED_FAIL"
        elif c and not b:
            status_change = "NEW_PASS" if c.passed else "NEW_FAIL"
        else:
            status_change = "REMOVED"

        rows.append(
            {
                "case_id": cid,
                "question": question,
                "baseline_passed": b.passed if b else None,
                "candidate_passed": c.passed if c else None,
                "baseline_answer": b.generated_answer if b else "",
                "candidate_answer": c.generated_answer if c else "",
                "status_change": status_change,
            }
        )

    base_summary = baseline_run.summary_metrics or {}
    cand_summary = candidate_run.summary_metrics or {}
    metric_deltas: Dict[str, float] = {}
    for key in (
        "pass_rate_pct",
        "hit_rate_at_k",
        "recall_at_k",
        "mrr_at_k",
        "avg_faithfulness",
        "avg_answer_correctness",
        "avg_context_recall",
        "abstention_accuracy_pct",
    ):
        b_val = base_summary.get(key)
        c_val = cand_summary.get(key)
        if isinstance(b_val, (int, float)) and isinstance(c_val, (int, float)):
            metric_deltas[key] = round(c_val - b_val, 4)

    return {
        "baseline_run": baseline_run,
        "candidate_run": candidate_run,
        "metric_deltas": metric_deltas,
        "regressed_count": regressed_count,
        "improved_count": improved_count,
        "rows": rows,
    }


def export_eval_run_csv(run: EvalRun) -> str:
    """Export all EvalResult rows for an EvalRun as a UTF-8 CSV string."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Case ID",
            "Source",
            "Expected Behavior",
            "Question",
            "Ground Truth",
            "Generated Answer",
            "Retrieved Sources",
            "Hit@K",
            "Recall@K",
            "MRR@K",
            "Faithfulness",
            "Answer Correctness",
            "Context Recall",
            "Abstained",
            "Verdict",
            "Regressed",
            "Judge Rationale",
            "Error Message",
        ]
    )

    for res in run.results.select_related("case").all():
        sources = ", ".join(
            str(ctx.get("source", "")) for ctx in (res.retrieved_contexts or []) if isinstance(ctx, dict)
        )
        writer.writerow(
            [
                str(res.case_id or ""),
                res.case.source if res.case else "",
                res.case.expected_behavior if res.case else "",
                res.case.question if res.case else "",
                res.case.ground_truth if res.case else "",
                res.generated_answer,
                sources,
                res.hit_at_k if res.hit_at_k is not None else "",
                res.recall_at_k if res.recall_at_k is not None else "",
                res.reciprocal_rank if res.reciprocal_rank is not None else "",
                res.faithfulness if res.faithfulness is not None else "",
                res.answer_correctness if res.answer_correctness is not None else "",
                res.context_recall if res.context_recall is not None else "",
                res.abstained if res.abstained is not None else "",
                "PASS" if res.passed else "FAIL",
                "YES" if res.regressed else "NO",
                res.judge_rationale,
                res.error_message,
            ]
        )

    return output.getvalue()
