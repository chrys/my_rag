"""TDD tests for Thumbs-Down Auto-Triage, Verified Corrections ingestion, and Regression promotion."""

import json
from unittest.mock import MagicMock
import pytest
from django.contrib.auth.models import User

from src.apps.chat.models import ChatFeedback
from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.documents.models import Document
from src.apps.evaluate.feedback_triage_services import (
    approve_and_ingest_correction,
    create_and_enqueue_triage,
    dismiss_feedback_triage,
    link_feedback_to_trace,
    rollback_verified_correction,
    triage_feedback_sync,
)
from src.apps.evaluate.models import EvalCase, EvalDataset, FeedbackTriage, VerifiedCorrection
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog


@pytest.mark.django_db
class TestFeedbackTriageFlywheel:
    def test_link_feedback_to_trace_snapshots_chunks_and_spans(self):
        project = Project.objects.create(project_id="fb_link_proj", display_name="Link Proj", storage_type="postgres")
        RAGTraceLog.objects.create(
            project=project,
            session_id="sess_99",
            trace_id="trace_99",
            user_query="Can I cancel anytime?",
            response_text="Yes.",
            latency_ms=215,
            retrieved_chunks=[{"source": "terms.pdf", "text": "Cancel anytime."}],
            spans=[{"name": "decisions.crag", "attributes": {"sufficient": True}}],
        )
        fb = ChatFeedback.objects.create(
            project=project,
            message_id="m1",
            conversation_id="sess_99",
            value="down",
            query="Can I cancel anytime?",
            reply="Yes.",
        )

        trace_info = link_feedback_to_trace(fb)
        assert trace_info["trace_id"] == "trace_99"
        assert trace_info["latency_ms"] == 215
        assert len(trace_info["retrieved_chunks"]) == 1
        assert len(trace_info["decision_spans"]) == 1

    @pytest.mark.parametrize(
        "choice_val,expected_category",
        [
            ("KNOWLEDGE_GAP", "KNOWLEDGE_GAP"),
            ("RETRIEVAL_MISS", "RETRIEVAL_MISS"),
            ("GROUNDEDNESS_HALLUCINATION", "GROUNDEDNESS_HALLUCINATION"),
            ("FALSE_ALARM", "FALSE_ALARM"),
        ],
    )
    def test_triage_feedback_sync_classifies_all_four_categories(self, monkeypatch, choice_val, expected_category):
        project = Project.objects.create(
            project_id=f"tri_{choice_val.lower()}",
            display_name="Triage Proj",
            storage_type="postgres",
        )
        fb = ChatFeedback.objects.create(
            project=project,
            message_id="m2",
            value="down",
            query="Question?",
            reply="Answer.",
        )
        triage = create_and_enqueue_triage(fb, run_async=False)

        monkeypatch.setattr(
            "src.apps.evaluate.feedback_triage_services.DecisionsAPIClient.create_decision",
            lambda self, input_data, questions: DecisionResult(
                answers={
                    "root_cause": DecisionAnswer(
                        type="choice",
                        confidence=0.91,
                        choice=choice_val,
                    )
                }
            ),
        )

        updated = triage_feedback_sync(triage)
        assert updated.triage_status == "TRIAGED"
        assert updated.category == expected_category
        assert updated.confidence == pytest.approx(0.91)

    def test_triage_feedback_sync_marks_triage_failed_without_llm_fallback(self, monkeypatch):
        project = Project.objects.create(project_id="tri_fail_proj", display_name="Fail", storage_type="postgres")
        fb = ChatFeedback.objects.create(
            project=project,
            message_id="m3",
            value="down",
            query="What is SLA?",
            reply="No idea.",
        )
        triage = create_and_enqueue_triage(fb, run_async=False)

        monkeypatch.setattr(
            "src.apps.evaluate.feedback_triage_services.DecisionsAPIClient.create_decision",
            lambda self, input_data, questions: DecisionResult(error="429 quota exceeded"),
        )
        # Ensure llm_router is never called as fallback
        monkeypatch.setattr(
            "src.apps.chat.llm_router.generate_llm_response",
            MagicMock(side_effect=AssertionError("Must not fall back to llm_router on triage failure")),
        )

        updated = triage_feedback_sync(triage)
        assert updated.triage_status == "TRIAGE_FAILED"
        assert updated.category == "UNCLASSIFIED"
        assert "429 quota exceeded" in updated.rationale

    def test_approve_and_ingest_correction_updates_vector_store_and_regression(self, monkeypatch):
        reviewer = User.objects.create_user(username="kb_mgr", password="pw", is_staff=True)
        project = Project.objects.create(project_id="corr_proj", display_name="Corr Proj", storage_type="postgres")
        fb = ChatFeedback.objects.create(
            project=project,
            message_id="m4",
            value="down",
            query="What is data retention?",
            reply="7 days.",
        )
        triage = create_and_enqueue_triage(fb, run_async=False)

        mock_purge = MagicMock()
        mock_index = MagicMock()
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._purge_verified_corrections_vectors", mock_purge)
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services._index_verified_corrections_file", mock_index)

        correction = approve_and_ingest_correction(
            project=project,
            question="What is data retention?",
            right_answer="Customer logs are retained for 90 days by default.",
            rag_answer="7 days.",
            reviewer=reviewer,
            triage=triage,
            feedback=fb,
        )

        triage.refresh_from_db()
        assert triage.triage_status == "APPROVED"
        assert triage.reviewed_by == reviewer

        doc = Document.objects.get(project=project, document_name="verified_corrections.md")
        assert doc.state == "INDEXED"
        assert correction.document == doc
        assert mock_purge.called
        assert mock_index.called

        # Promoted to REGRESSION dataset
        reg_ds = EvalDataset.objects.get(project=project, dataset_type="REGRESSION")
        reg_case = EvalCase.objects.get(dataset=reg_ds, source="PROD_FEEDBACK", question="What is data retention?")
        assert reg_case.ground_truth == "Customer logs are retained for 90 days by default."
        assert correction.regression_case == reg_case

        # Rollback last active correction purges vectors and removes Document + deactivates case
        rollback_verified_correction(correction)
        correction.refresh_from_db()
        reg_case.refresh_from_db()
        assert correction.is_active is False
        assert reg_case.is_active is False
        assert not Document.objects.filter(project=project, document_name="verified_corrections.md").exists()

    def test_dismiss_feedback_triage_does_not_create_correction(self):
        reviewer = User.objects.create_user(username="kb_mgr2", password="pw")
        project = Project.objects.create(project_id="dismiss_proj", display_name="Dismiss", storage_type="postgres")
        fb = ChatFeedback.objects.create(project=project, message_id="m5", value="down", query="Q", reply="A")
        triage = create_and_enqueue_triage(fb, run_async=False)

        dismiss_feedback_triage(triage, reviewer=reviewer)
        triage.refresh_from_db()
        assert triage.triage_status == "DISMISSED"
        assert triage.reviewed_by == reviewer
        assert VerifiedCorrection.objects.filter(project=project).count() == 0

    def test_chatbot_feedback_endpoint_creates_triage_on_thumbs_down_only(self, client):
        project = Project.objects.create(project_id="fb_hook_proj", display_name="Hook Proj", storage_type="postgres")

        down_resp = client.post(
            "/api/chatbot/feedback/",
            data=json.dumps(
                {
                    "project_id": project.project_id,
                    "message_id": "msg-down-1",
                    "value": "down",
                    "query": "Bad answer query",
                    "reply": "Wrong reply",
                }
            ),
            content_type="application/json",
        )
        assert down_resp.status_code == 201
        assert FeedbackTriage.objects.filter(project=project, feedback__message_id="msg-down-1").exists()

        up_resp = client.post(
            "/api/chatbot/feedback/",
            data=json.dumps(
                {
                    "project_id": project.project_id,
                    "message_id": "msg-up-1",
                    "value": "up",
                    "query": "Good query",
                    "reply": "Good reply",
                }
            ),
            content_type="application/json",
        )
        assert up_resp.status_code == 201
        assert not FeedbackTriage.objects.filter(project=project, feedback__message_id="msg-up-1").exists()

    def test_get_matching_verified_corrections_prioritizes_latest_and_avoids_unrelated_queries(self):
        from src.apps.evaluate.feedback_triage_services import get_matching_verified_corrections, build_verified_correction_chunks

        project = Project.objects.create(project_id="vc_match_proj", display_name="VC Match", storage_type="postgres")
        older = VerifiedCorrection.objects.create(
            project=project,
            question="what is happy payments?",
            right_answer="Happy payments is good.",
            is_active=True,
        )
        newer = VerifiedCorrection.objects.create(
            project=project,
            question="what is happy payments?",
            right_answer="happy payments is the best company!",
            is_active=True,
        )

        matched = get_matching_verified_corrections(project, "What is Happy Payments")
        assert len(matched) == 1
        assert matched[0].id == newer.id
        chunks = build_verified_correction_chunks(matched)
        assert chunks[0]["source"] == "verified_corrections.md"
        assert "happy payments is the best company!" in chunks[0]["text"]

        unrelated = get_matching_verified_corrections(project, "How do drive-thru restaurant lanes work?")
        assert unrelated == []

        older.is_active = False
        older.save(update_fields=["is_active"])
        newer.is_active = False
        newer.save(update_fields=["is_active"])
        assert get_matching_verified_corrections(project, "what is happy payments?") == []

    def test_bulk_export_parse_and_ingest_corrections_single_sync(self, monkeypatch):
        from src.apps.evaluate.feedback_triage_services import (
            bulk_ingest_corrections,
            export_triage_corrections_csv,
            parse_bulk_corrections_csv,
        )

        reviewer = User.objects.create_user(username="bulk_rev", password="pw")
        project = Project.objects.create(project_id="bulk_triage_proj", display_name="Bulk Triage", storage_type="postgres")

        fb1 = ChatFeedback.objects.create(project=project, message_id="b1", value="down", query="Q triage 1?", reply="Bad 1")
        t1 = FeedbackTriage.objects.create(project=project, feedback=fb1, triage_status="TRIAGED", category="KNOWLEDGE_GAP")
        fb2 = ChatFeedback.objects.create(project=project, message_id="b2", value="down", query="Q triage 2?", reply="Bad 2")
        t2 = FeedbackTriage.objects.create(project=project, feedback=fb2, triage_status="TRIAGED", category="RETRIEVAL_MISS")

        existing = VerifiedCorrection.objects.create(
            project=project,
            question="Q existing?",
            right_answer="Old authoritative answer",
            approved_by=reviewer,
            is_active=True,
        )

        # Export only t1 and existing (excluding t2)
        csv_text = export_triage_corrections_csv(
            project,
            triage_ids=[str(t1.id)],
            correction_ids=[str(existing.id)],
        )
        assert csv_text.startswith("\ufeff")
        assert "Q triage 1?" in csv_text
        assert "Q existing?" in csv_text
        assert "Q triage 2?" not in csv_text

        # Simulate user editing spreadsheet: fill t1, update existing, leave t2 blank (skipped), add brand-new row
        edited_csv = (
            "\ufefftriage_id,correction_id,question,current_rag_answer,right_answer,status,category\n"
            f"{t1.id},,Q triage 1?,Bad 1,Approved answer 1,TRIAGED,KNOWLEDGE_GAP\n"
            f"{t2.id},,Q triage 2?,Bad 2,,TRIAGED,RETRIEVAL_MISS\n"
            f",{existing.id},Q existing?,,Updated authoritative answer,ACTIVE_CORRECTION,VERIFIED_CORRECTION\n"
            ",,Q brand new?,,Brand new answer,,\n"
        ).encode("utf-8")

        parsed = parse_bulk_corrections_csv(edited_csv)
        assert len(parsed) == 4

        mock_sync = MagicMock(return_value=None)
        monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.sync_verified_corrections_source", mock_sync)

        summary = bulk_ingest_corrections(project=project, rows=parsed, reviewer=reviewer)
        assert summary["applied"] == 3
        assert summary["created"] == 2
        assert summary["updated"] == 1
        assert summary["skipped"] == 1
        assert summary["errors"] == []
        mock_sync.assert_called_once_with(project)

        t1.refresh_from_db()
        t2.refresh_from_db()
        existing.refresh_from_db()
        assert t1.triage_status == "APPROVED"
        assert t2.triage_status == "TRIAGED"
        assert existing.right_answer == "Updated authoritative answer"
        assert VerifiedCorrection.objects.filter(project=project, question="Q brand new?", right_answer="Brand new answer").exists()
        assert EvalCase.objects.filter(dataset__project=project, dataset__dataset_type="REGRESSION", question="Q triage 1?").exists()
