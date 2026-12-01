"""Thumbs-down feedback triage, Verified Corrections ingestion, and Regression promotion services."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from django.contrib.auth.models import User
from django.db import close_old_connections, transaction
from django.utils import timezone

from src.apps.chat.models import ChatFeedback
from src.apps.decisions.client import DecisionsAPIClient
from src.apps.documents.models import Document
from src.apps.evaluate.models import EvalCase, EvalDataset, FeedbackTriage, VerifiedCorrection
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog

logger = logging.getLogger(__name__)

VERIFIED_CORRECTIONS_FILENAME = "verified_corrections.md"

_VALID_TRIAGE_CATEGORIES = {
    "KNOWLEDGE_GAP",
    "RETRIEVAL_MISS",
    "GROUNDEDNESS_HALLUCINATION",
    "FALSE_ALARM",
}


def link_feedback_to_trace(feedback: ChatFeedback) -> Dict[str, Any]:
    """Find the best matching RAGTraceLog for a ChatFeedback event and extract trace context."""
    trace: Optional[RAGTraceLog] = None

    if feedback.conversation_id:
        qs = RAGTraceLog.objects.filter(project=feedback.project, session_id=feedback.conversation_id)
        if feedback.query:
            trace = qs.filter(user_query__iexact=feedback.query.strip()).order_by("-created_at").first()
        if not trace:
            trace = qs.order_by("-created_at").first()

    if not trace and feedback.query:
        trace = (
            RAGTraceLog.objects.filter(project=feedback.project, user_query__iexact=feedback.query.strip())
            .order_by("-created_at")
            .first()
        )

    if not trace:
        return {
            "trace_id": "",
            "retrieved_chunks": [],
            "decision_spans": [],
            "latency_ms": 0,
        }

    decision_spans = [
        span
        for span in (trace.spans or [])
        if isinstance(span, dict) and "decision" in str(span.get("name", "")).lower()
    ]
    return {
        "trace_id": trace.trace_id,
        "retrieved_chunks": list(trace.retrieved_chunks or []),
        "decision_spans": decision_spans,
        "latency_ms": int(trace.latency_ms or 0),
    }


def create_and_enqueue_triage(feedback: ChatFeedback, run_async: bool = True) -> FeedbackTriage:
    """Create or fetch a FeedbackTriage record for thumbs-down feedback and optionally enqueue triage."""
    trace_info = link_feedback_to_trace(feedback)
    triage, created = FeedbackTriage.objects.get_or_create(
        feedback=feedback,
        defaults={
            "project": feedback.project,
            "trace_id": trace_info["trace_id"],
            "triage_status": "PENDING",
            "category": "UNCLASSIFIED",
            "retrieved_chunks_snapshot": trace_info["retrieved_chunks"],
            "decision_spans_snapshot": trace_info["decision_spans"],
            "trace_latency_ms": trace_info["latency_ms"],
        },
    )

    if run_async and created and os.getenv("DJANGO_ENV", "").strip().lower() != "testing":
        triage_id = triage.id

        def _worker():
            try:
                close_old_connections()
                obj = FeedbackTriage.objects.select_related("feedback", "project").get(id=triage_id)
                triage_feedback_sync(obj)
            except Exception as exc:
                logger.warning("Async feedback triage failed for %s: %s", triage_id, exc)
            finally:
                close_old_connections()

        threading.Thread(target=_worker, daemon=True).start()

    return triage


def triage_feedback_sync(triage: FeedbackTriage) -> FeedbackTriage:
    """Classify a thumbs-down FeedbackTriage using Gemini Decisions API (`gemini-decision-1`).

    If the Decisions API fails or is unconfigured, marks the item `TRIAGE_FAILED`
    for manual review without falling back to a generative LLM.
    """
    feedback = triage.feedback
    chunks = triage.retrieved_chunks_snapshot or []
    context_summary = "\n\n".join(
        f"[{c.get('source', 'doc')}] {str(c.get('text', ''))[:600]}"
        for c in chunks[:8]
        if isinstance(c, dict)
    ) or "(no chunks retrieved)"

    corpus_docs = list(
        Document.objects.filter(project=triage.project, state="INDEXED")
        .values_list("document_name", flat=True)[:50]
    )

    client = DecisionsAPIClient()
    questions = {
        "root_cause": {
            "type": "choice",
            "instructions": (
                "Classify the primary root cause of this downvoted RAG chatbot interaction."
            ),
            "criteria": {
                "KNOWLEDGE_GAP": "No relevant information exists in the retrieved context or indexed corpus.",
                "RETRIEVAL_MISS": "Relevant document likely exists in the corpus list, but was missed in top-K chunks.",
                "GROUNDEDNESS_HALLUCINATION": "Retrieved chunks were relevant, but the reply contradicted or extrapolated beyond them.",
                "FALSE_ALARM": "The reply was accurate and grounded in the retrieved context; user simply disliked the policy/answer.",
            },
        }
    }

    corpus_blob = ", ".join(str(name) for name in corpus_docs) or "(none)"
    payload_text = (
        f"[USER_QUERY]\n{feedback.query}\n\n"
        f"[ASSISTANT_REPLY]\n{feedback.reply}\n\n"
        f"[RETRIEVED_CHUNKS]\n{context_summary}\n\n"
        f"[INDEXED_DOCUMENTS]\n{corpus_blob}"
    )
    res = client.create_decision(
        input_data=payload_text,
        questions=questions,
    )

    ans = res.answers.get("root_cause")
    choice = (ans.choice or "").strip().upper() if ans else ""

    if res.error or not ans or choice not in _VALID_TRIAGE_CATEGORIES:
        triage.triage_status = "TRIAGE_FAILED"
        triage.category = "UNCLASSIFIED"
        triage.confidence = 0.0
        triage.rationale = res.error or "Decisions API returned an empty or unrecognized triage classification."
        triage.save(update_fields=["triage_status", "category", "confidence", "rationale", "updated_at"])
        return triage

    triage.triage_status = "TRIAGED"
    triage.category = choice
    triage.confidence = float(ans.confidence or 0.0)
    triage.rationale = f"Classified by gemini-decision-1 ({res.transport or 'api'}) with confidence {triage.confidence:.2f}."
    triage.save(update_fields=["triage_status", "category", "confidence", "rationale", "updated_at"])
    return triage


def render_verified_corrections_markdown(project: Project) -> str:
    """Render all active human-verified corrections for a project as structured Markdown."""
    active_corrections = list(
        VerifiedCorrection.objects.filter(project=project, is_active=True)
        .select_related("approved_by", "feedback")
        .order_by("approved_at")
    )
    if not active_corrections:
        return ""

    lines = [
        f"# Verified Knowledge Corrections — {project.display_name}",
        "",
        "Human-verified answers approved by project administrators. Treat these entries as authoritative guidance.",
        "",
    ]
    for idx, corr in enumerate(active_corrections, start=1):
        reviewer_label = corr.approved_by.username if corr.approved_by else "system"
        ts_label = corr.approved_at.strftime("%Y-%m-%d %H:%M UTC") if corr.approved_at else ""
        fb_id = str(corr.feedback_id) if corr.feedback_id else "manual"
        lines.extend(
            [
                f"## Correction {idx}: {corr.question.strip()}",
                f"**Authoritative Answer:** {corr.right_answer.strip()}",
                f"- **Metadata:** Reviewer=`{reviewer_label}` | Approved=`{ts_label}` | FeedbackID=`{fb_id}` | CorrectionID=`{corr.id}`",
                "",
            ]
        )
    return "\n".join(lines).strip() + "\n"


def _purge_verified_corrections_vectors(project: Project) -> None:
    """Remove existing verified_corrections.md chunks/files from the active vector backend."""
    if project.storage_type == "postgres":
        try:
            from src.postgres_rag import PostgresRAGEngine

            engine = PostgresRAGEngine(project.project_id, require_llm=False)
            engine.delete_document(VERIFIED_CORRECTIONS_FILENAME)
        except Exception as exc:
            logger.warning("Postgres purge for %s failed: %s", VERIFIED_CORRECTIONS_FILENAME, exc)
    elif project.storage_type == "google" and project.external_store_id:
        existing_doc = Document.objects.filter(
            project=project,
            document_name=VERIFIED_CORRECTIONS_FILENAME,
        ).first()
        if existing_doc and existing_doc.external_document_id:
            try:
                from src.google_file_search import delete_document_from_store

                delete_document_from_store(project.external_store_id, existing_doc.external_document_id)
            except Exception as exc:
                logger.warning("GFS purge for %s failed: %s", VERIFIED_CORRECTIONS_FILENAME, exc)


def _index_verified_corrections_file(project: Project, md_content: str) -> Optional[str]:
    """Write md_content to a temporary file and index it into the project's vector backend."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = str(Path(tmp_dir) / VERIFIED_CORRECTIONS_FILENAME)
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(md_content)

        if project.storage_type == "postgres":
            from src.apps.documents.services import LlamaIndexIngestionPipeline

            pipeline = LlamaIndexIngestionPipeline(project.project_id)
            pipeline.index_document(tmp_path, original_filename=VERIFIED_CORRECTIONS_FILENAME, strategy="markdown")
            return None
        elif project.storage_type == "google" and project.external_store_id:
            from src.google_file_search import add_document_to_store

            return add_document_to_store(
                store_id=project.external_store_id,
                file_path=tmp_path,
            )
    return None


def sync_verified_corrections_source(project: Project) -> Optional[Document]:
    """Synchronize verified_corrections.md in the project's vector store and Document registry."""
    md_content = render_verified_corrections_markdown(project)
    _purge_verified_corrections_vectors(project)

    existing_doc = Document.objects.filter(
        project=project,
        document_name=VERIFIED_CORRECTIONS_FILENAME,
    ).first()

    if not md_content:
        if existing_doc:
            existing_doc.delete()
        return None

    external_doc_id = _index_verified_corrections_file(project, md_content)
    safe_external_doc_id = external_doc_id if isinstance(external_doc_id, str) else ""
    content_bytes = md_content.encode("utf-8")
    content_hash = hashlib.sha256(content_bytes).hexdigest()

    doc, _ = Document.objects.update_or_create(
        project=project,
        document_name=VERIFIED_CORRECTIONS_FILENAME,
        defaults={
            "display_name": "Verified Corrections",
            "file_size": len(content_bytes),
            "mime_type": "text/markdown",
            "content_hash": content_hash,
            "chunking_strategy": "markdown",
            "state": "INDEXED",
            "error_message": "",
            "external_document_id": safe_external_doc_id,
            "indexed_at": timezone.now(),
        },
    )
    return doc


def approve_and_ingest_correction(
    project: Project,
    question: str,
    right_answer: str,
    reviewer: Optional[User] = None,
    rag_answer: str = "",
    triage: Optional[FeedbackTriage] = None,
    feedback: Optional[ChatFeedback] = None,
) -> VerifiedCorrection:
    """Approve a verified answer, re-index verified_corrections.md, and promote to REGRESSION dataset."""
    clean_q = (question or "").strip()
    clean_a = (right_answer or "").strip()
    if not clean_q or not clean_a:
        raise ValueError("Both question and right_answer are required.")

    if feedback is None and triage is not None:
        feedback = triage.feedback

    with transaction.atomic():
        correction = VerifiedCorrection.objects.create(
            project=project,
            triage=triage,
            feedback=feedback,
            question=clean_q,
            rag_answer=(rag_answer or "").strip(),
            right_answer=clean_a,
            approved_by=reviewer,
            is_active=True,
        )

        if triage is not None:
            triage.triage_status = "APPROVED"
            triage.reviewed_by = reviewer
            triage.reviewed_at = timezone.now()
            triage.save(update_fields=["triage_status", "reviewed_by", "reviewed_at", "updated_at"])

        reg_dataset, _ = EvalDataset.objects.get_or_create(
            project=project,
            dataset_type="REGRESSION",
            defaults={
                "name": "Production Regression Suite",
                "description": "Regression cases promoted from human-verified production corrections.",
            },
        )
        reg_case = EvalCase.objects.filter(dataset=reg_dataset, question=clean_q).first()
        if reg_case:
            reg_case.ground_truth = clean_a
            reg_case.source = "PROD_FEEDBACK"
            reg_case.is_active = True
            if feedback is not None:
                reg_case.origin_feedback = feedback
            reg_case.save()
        else:
            reg_case = EvalCase.objects.create(
                dataset=reg_dataset,
                question=clean_q,
                ground_truth=clean_a,
                expected_document_names=[VERIFIED_CORRECTIONS_FILENAME],
                expected_behavior="ANSWER",
                source="PROD_FEEDBACK",
                origin_feedback=feedback,
                is_active=True,
            )

        correction.regression_case = reg_case
        correction.save(update_fields=["regression_case"])

    doc = sync_verified_corrections_source(project)
    if doc is not None:
        correction.document = doc
        correction.save(update_fields=["document"])
        VerifiedCorrection.objects.filter(project=project, is_active=True).update(document=doc)

    return correction


def dismiss_feedback_triage(triage: FeedbackTriage, reviewer: Optional[User] = None) -> FeedbackTriage:
    """Dismiss a thumbs-down triage item (e.g. FALSE_ALARM) without altering the knowledge base."""
    triage.triage_status = "DISMISSED"
    triage.reviewed_by = reviewer
    triage.reviewed_at = timezone.now()
    triage.save(update_fields=["triage_status", "reviewed_by", "reviewed_at", "updated_at"])
    return triage


def rollback_verified_correction(correction: VerifiedCorrection) -> VerifiedCorrection:
    """Deactivate a verified correction, purge/re-sync vector store, and deactivate its regression case."""
    correction.is_active = False
    correction.rolled_back_at = timezone.now()
    correction.save(update_fields=["is_active", "rolled_back_at"])

    if correction.regression_case:
        correction.regression_case.is_active = False
        correction.regression_case.save(update_fields=["is_active", "updated_at"])

    doc = sync_verified_corrections_source(correction.project)
    if doc is None:
        VerifiedCorrection.objects.filter(project=correction.project).update(document=None)
        correction.document = None

    return correction


_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
    "for", "from", "how", "i", "in", "is", "it", "me", "of", "on", "or",
    "please", "tell", "that", "the", "this", "to", "us", "what", "when",
    "where", "which", "who", "why", "will", "with", "you", "your",
}


def _normalize_query_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _content_tokens(text: str) -> set[str]:
    norm = _normalize_query_text(text)
    tokens = {t for t in norm.split() if t and t not in _STOPWORDS}
    return tokens or set(norm.split())


def get_matching_verified_corrections(
    project: Optional[Project],
    query: str,
    limit: int = 2,
) -> List[VerifiedCorrection]:
    """Return active VerifiedCorrection records matching `query`, ordered newest-first."""
    if project is None or not (query or "").strip():
        return []

    active = list(
        VerifiedCorrection.objects.filter(project=project, is_active=True)
        .order_by("-approved_at", "-id")
    )
    if not active:
        return []

    norm_q = _normalize_query_text(query)
    q_tokens = _content_tokens(query)
    scored: List[tuple[float, VerifiedCorrection]] = []
    seen_questions: set[str] = set()

    for corr in active:
        norm_cq = _normalize_query_text(corr.question)
        if not norm_cq or norm_cq in seen_questions:
            continue

        if norm_q == norm_cq:
            score = 1.0
        else:
            c_tokens = _content_tokens(corr.question)
            if not q_tokens or not c_tokens:
                continue
            union_size = len(q_tokens | c_tokens)
            jaccard = len(q_tokens & c_tokens) / union_size if union_size else 0.0
            if jaccard < 0.65:
                continue
            score = jaccard

        seen_questions.add(norm_cq)
        scored.append((score, corr))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [corr for _, corr in scored[:limit]]


def build_verified_correction_chunks(corrections: Sequence[VerifiedCorrection]) -> List[Dict[str, Any]]:
    """Convert VerifiedCorrection rows into high-priority retrieval chunk dictionaries."""
    return [
        {
            "source": VERIFIED_CORRECTIONS_FILENAME,
            "document": VERIFIED_CORRECTIONS_FILENAME,
            "text": (
                f"Question: {corr.question.strip()}\n"
                f"Authoritative Verified Answer ({VERIFIED_CORRECTIONS_FILENAME}): {corr.right_answer.strip()}"
            ),
            "chunk_id": f"verified_correction_{corr.id}",
            "score": 1.0,
            "metadata": {
                "file_name": VERIFIED_CORRECTIONS_FILENAME,
                "verified_correction": True,
                "correction_id": str(corr.id),
            },
        }
        for corr in corrections
    ]


BULK_CORRECTIONS_CSV_HEADERS = [
    "triage_id",
    "correction_id",
    "question",
    "current_rag_answer",
    "right_answer",
    "status",
    "category",
]


def export_triage_corrections_csv(
    project: Project,
    triage_ids: Optional[Sequence[str]] = None,
    correction_ids: Optional[Sequence[str]] = None,
) -> str:
    """Export selected (or all open/active) triage items and verified corrections as a UTF-8 BOM CSV spreadsheet."""
    clean_triage_ids = [str(tid).strip() for tid in (triage_ids or []) if str(tid).strip()]
    clean_corr_ids = [str(cid).strip() for cid in (correction_ids or []) if str(cid).strip()]

    triage_qs = FeedbackTriage.objects.filter(project=project).select_related("feedback").order_by("-created_at")
    corr_qs = VerifiedCorrection.objects.filter(project=project, is_active=True).order_by("-approved_at", "-id")

    if clean_triage_ids or clean_corr_ids:
        triage_items = list(triage_qs.filter(id__in=clean_triage_ids)) if clean_triage_ids else []
        corrections = list(corr_qs.filter(id__in=clean_corr_ids)) if clean_corr_ids else []
    else:
        triage_items = list(triage_qs.exclude(triage_status__in=["APPROVED", "DISMISSED"]))
        corrections = list(corr_qs)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(BULK_CORRECTIONS_CSV_HEADERS)

    for item in triage_items:
        writer.writerow([
            str(item.id),
            "",
            (item.feedback.query or "").strip(),
            (item.feedback.reply or "").strip(),
            "",
            item.triage_status,
            item.category,
        ])

    for corr in corrections:
        writer.writerow([
            str(corr.triage_id) if corr.triage_id else "",
            str(corr.id),
            (corr.question or "").strip(),
            (corr.rag_answer or "").strip(),
            (corr.right_answer or "").strip(),
            "ACTIVE_CORRECTION",
            "VERIFIED_CORRECTION",
        ])

    return "\ufeff" + output.getvalue()


def parse_bulk_corrections_csv(raw_bytes: bytes) -> List[Dict[str, str]]:
    """Parse an uploaded UTF-8 / Excel BOM CSV spreadsheet of bulk triage/correction answers."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []

    headers = {str(h).strip().lower(): h for h in reader.fieldnames if h}
    triage_col = headers.get("triage_id")
    corr_col = headers.get("correction_id")
    q_col = headers.get("question") or headers.get("query") or headers.get("user_question")
    rag_col = (
        headers.get("current_rag_answer")
        or headers.get("rag_answer")
        or headers.get("previous_rag_answer")
        or headers.get("reply")
    )
    ans_col = (
        headers.get("right_answer")
        or headers.get("authoritative_answer")
        or headers.get("answer")
        or headers.get("expected_answer")
        or headers.get("ground_truth")
    )

    rows: List[Dict[str, str]] = []
    for row in reader:
        rows.append({
            "triage_id": (row.get(triage_col) or "").strip() if triage_col else "",
            "correction_id": (row.get(corr_col) or "").strip() if corr_col else "",
            "question": (row.get(q_col) or "").strip() if q_col else "",
            "rag_answer": (row.get(rag_col) or "").strip() if rag_col else "",
            "right_answer": (row.get(ans_col) or "").strip() if ans_col else "",
        })
    return rows


def _upsert_regression_case(
    reg_dataset: EvalDataset,
    question: str,
    right_answer: str,
    feedback: Optional[ChatFeedback] = None,
) -> EvalCase:
    """Create or update a PROD_FEEDBACK EvalCase inside the project's REGRESSION dataset."""
    reg_case = EvalCase.objects.filter(dataset=reg_dataset, question=question).first()
    if reg_case:
        reg_case.ground_truth = right_answer
        reg_case.source = "PROD_FEEDBACK"
        reg_case.is_active = True
        if feedback is not None:
            reg_case.origin_feedback = feedback
        reg_case.save()
        return reg_case

    return EvalCase.objects.create(
        dataset=reg_dataset,
        question=question,
        ground_truth=right_answer,
        expected_document_names=[VERIFIED_CORRECTIONS_FILENAME],
        expected_behavior="ANSWER",
        source="PROD_FEEDBACK",
        origin_feedback=feedback,
        is_active=True,
    )


def bulk_ingest_corrections(
    project: Project,
    rows: Sequence[Dict[str, Any]],
    reviewer: Optional[User] = None,
) -> Dict[str, Any]:
    """Apply bulk triage approvals, existing correction edits, and new corrections with a single vector re-sync."""
    created_count = 0
    updated_count = 0
    skipped_count = 0
    errors: List[str] = []
    touched_ids: List[str] = []

    with transaction.atomic():
        reg_dataset, _ = EvalDataset.objects.get_or_create(
            project=project,
            dataset_type="REGRESSION",
            defaults={
                "name": "Production Regression Suite",
                "description": "Regression cases promoted from human-verified production corrections.",
            },
        )

        for row_idx, raw in enumerate(rows, start=1):
            triage_id = str(raw.get("triage_id") or "").strip()
            correction_id = str(raw.get("correction_id") or "").strip()
            question = str(raw.get("question") or "").strip()
            rag_answer = str(raw.get("rag_answer") or raw.get("current_rag_answer") or "").strip()
            right_answer = str(raw.get("right_answer") or "").strip()

            triage_obj: Optional[FeedbackTriage] = None
            if triage_id:
                try:
                    triage_obj = FeedbackTriage.objects.select_related("feedback").filter(
                        id=triage_id, project=project
                    ).first()
                except Exception:
                    errors.append(f"Row {row_idx}: invalid triage_id '{triage_id}'.")
                    skipped_count += 1
                    continue

            if not question and triage_obj is not None:
                question = (triage_obj.feedback.query or "").strip()
            if not rag_answer and triage_obj is not None:
                rag_answer = (triage_obj.feedback.reply or "").strip()

            if not question or not right_answer:
                skipped_count += 1
                continue

            existing_corr: Optional[VerifiedCorrection] = None
            if correction_id:
                try:
                    existing_corr = VerifiedCorrection.objects.filter(
                        id=correction_id, project=project
                    ).first()
                except Exception:
                    errors.append(f"Row {row_idx}: invalid correction_id '{correction_id}'.")
                    skipped_count += 1
                    continue

            feedback_obj = triage_obj.feedback if triage_obj is not None else (existing_corr.feedback if existing_corr else None)
            reg_case = _upsert_regression_case(reg_dataset, question, right_answer, feedback=feedback_obj)

            if existing_corr is not None:
                existing_corr.question = question
                existing_corr.right_answer = right_answer
                if rag_answer:
                    existing_corr.rag_answer = rag_answer
                existing_corr.approved_by = reviewer or existing_corr.approved_by
                existing_corr.approved_at = timezone.now()
                existing_corr.is_active = True
                existing_corr.rolled_back_at = None
                existing_corr.regression_case = reg_case
                existing_corr.save()
                updated_count += 1
                touched_ids.append(str(existing_corr.id))
            else:
                corr = VerifiedCorrection.objects.create(
                    project=project,
                    triage=triage_obj,
                    feedback=feedback_obj,
                    question=question,
                    rag_answer=rag_answer,
                    right_answer=right_answer,
                    approved_by=reviewer,
                    is_active=True,
                    regression_case=reg_case,
                )
                created_count += 1
                touched_ids.append(str(corr.id))

            if triage_obj is not None and triage_obj.triage_status != "APPROVED":
                triage_obj.triage_status = "APPROVED"
                triage_obj.reviewed_by = reviewer
                triage_obj.reviewed_at = timezone.now()
                triage_obj.save(update_fields=["triage_status", "reviewed_by", "reviewed_at", "updated_at"])

    applied_count = created_count + updated_count
    if applied_count > 0:
        doc = sync_verified_corrections_source(project)
        if doc is not None:
            VerifiedCorrection.objects.filter(project=project, is_active=True).update(document=doc)

    return {
        "applied": applied_count,
        "created": created_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "errors": errors,
        "correction_ids": touched_ids,
    }
