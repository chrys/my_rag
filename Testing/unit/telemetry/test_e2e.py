"""
End-to-end integration and resilience tests for the Telemetry Stack:
Full loop: Chat execution -> Asynchronous buffer -> Inbox display -> Drilldown inspector -> Annotation engine -> Anomaly triage.
"""

import pytest
from unittest.mock import MagicMock, patch
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog, TraceAnnotation, AxialTaxonomyTag
from src.apps.telemetry.instrumentation.buffer import enqueue_trace, persist_trace_record
from src.apps.telemetry.instrumentation.dispatcher import trace_context
from src.apps.telemetry.services import TelemetryQueryService


@pytest.mark.django_db
class TestTelemetryEndToEndWorkflow:
    """Validates the complete operational lifecycle of a telemetry trace."""

    @pytest.fixture
    def environment(self):
        user = User.objects.create_user(username="lead_engineer", password="password_secure_456")
        project = Project.objects.create(
            user=user,
            project_id="oct1_e2e_store",
            display_name="Oct 1 E2E Store",
            storage_type="local",
        )
        client = Client()
        client.login(username="lead_engineer", password="password_secure_456")
        return {
            "user": user,
            "project": project,
            "client": client,
        }

    def test_full_query_to_annotation_lifecycle(self, environment):
        project = environment["project"]
        client = environment["client"]
        user = environment["user"]

        session_id = "session_e2e_99"
        query_text = "What is the return policy for defective electronics?"
        trace_id_val = "trace_e2e_abc_123"

        # 1. Execute query within instrumented trace context
        with trace_context(
            project=project,
            session_id=session_id,
            user_query=query_text,
            trace_id=trace_id_val,
            sync=True,
        ) as recorder:
            # Simulate a synthesis response
            recorder.response_text = "Defective items can be returned within 30 days for a full refund."
            recorder.extra_chunks = [
                {
                    "doc_id": "chunk_policy_01",
                    "source": "WarrantyPolicy.pdf",
                    "text": "Electronics with factory defects qualify for 100% refund within 30 calendar days.",
                    "score": 0.942,
                }
            ]
            recorder.extra_tokens = {
                "prompt": 45,
                "completion": 18,
                "total": 63,
            }

        # 2. Verify trace log was persisted to the database
        trace = RAGTraceLog.objects.filter(trace_id=trace_id_val).first()
        assert trace is not None
        assert trace.project == project
        assert trace.session_id == session_id
        assert trace.user_query == query_text
        assert trace.status == "SUCCESS"
        assert trace.total_tokens == 63
        assert len(trace.retrieved_chunks) == 1
        assert trace.retrieved_chunks[0]["source"] == "WarrantyPolicy.pdf"

        # 3. Request the Telemetry Inbox view via Client
        inbox_url = reverse("telemetry_inbox", kwargs={"store_id": project.project_id})
        response = client.get(inbox_url)
        assert response.status_code == 200
        content = response.content.decode()
        assert "What is the return policy for defective electronics?" in content
        assert "WarrantyPolicy.pdf" not in content  # Not in table view, only in drilldown

        # 4. Request the Drilldown Inspector view for this trace
        detail_url = reverse("telemetry_trace_detail", kwargs={"store_id": project.project_id, "trace_id": trace_id_val})
        response = client.get(detail_url)
        assert response.status_code == 200
        content = response.content.decode()
        assert "Trace Inspector" in content
        assert "Defective items can be returned within 30 days" in content
        assert "WarrantyPolicy.pdf" in content
        assert "0.942" in content
        assert "Qualitative Annotation" in content

        # 5. Create a dynamic project-scoped axial failure tag
        create_tag_url = reverse("telemetry_create_taxonomy_tag", kwargs={"store_id": project.project_id})
        tag_resp = client.post(create_tag_url, {
            "name": "policy_scope_misinterpretation",
            "label": "Policy Scope Misinterpretation",
            "description": "Model confused return policies with replacement warranties",
        })
        assert tag_resp.status_code == 200
        assert "policy_scope_misinterpretation" in tag_resp.content.decode()

        # 6. Submit a qualitative annotation for the trace
        annotate_url = reverse("telemetry_annotate", kwargs={"store_id": project.project_id, "trace_id": trace_id_val})
        annot_resp = client.post(annotate_url, {
            "span_id": "",
            "open_coding_notes": "Synthesis was accurate but omitted requirement for original receipt.",
            "axial_tags": ["policy_scope_misinterpretation", "retrieval_miss"],
        })
        assert annot_resp.status_code == 200
        assert "Annotation saved!" in annot_resp.content.decode()

        # 7. Verify the annotation is attached in the database
        annotation = TraceAnnotation.objects.get(trace=trace)
        assert annotation.reviewer == user
        assert "policy_scope_misinterpretation" in annotation.axial_tags
        assert "retrieval_miss" in annotation.axial_tags
        assert "omitted requirement for original receipt" in annotation.open_coding_notes

        # 8. Check that Inbox Table now displays the annotation tags
        table_resp = client.get(inbox_url, {"table_only": "true"}, HTTP_HX_REQUEST="true")
        assert table_resp.status_code == 200
        table_html = table_resp.content.decode()
        assert "policy_scope_misinterpretation" in table_html

    def test_resilience_empty_context_retrieval(self, environment):
        """Validates that a trace with zero retrieved chunks records cleanly."""
        project = environment["project"]
        with trace_context(
            project=project,
            session_id="empty_retrieval_sess",
            user_query="Non-existent query with zero chunks",
            trace_id="trace_zero_chunks",
            sync=True,
        ) as recorder:
            recorder.response_text = "I don't have information on this topic."

        trace = RAGTraceLog.objects.get(trace_id="trace_zero_chunks")
        assert trace.retrieved_chunks == []
        assert trace.status == "SUCCESS"

    def test_resilience_exception_handling_in_trace(self, environment):
        """Validates that exceptions during trace execution are captured and marked as ERROR."""
        project = environment["project"]
        try:
            with trace_context(
                project=project,
                session_id="exc_session",
                user_query="Query triggering error",
                trace_id="trace_error_captured",
                sync=True,
            ) as recorder:
                raise ValueError("Simulated downstream vector database connection loss")
        except ValueError:
            pass

        trace = RAGTraceLog.objects.get(trace_id="trace_error_captured")
        assert trace.status == "ERROR"
        assert "Simulated downstream vector database connection loss" in trace.error_details
