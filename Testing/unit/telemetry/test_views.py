"""
Unit tests for Telemetry HTMX views: Inbox, KPI rendering, and filters.
"""

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog


@pytest.mark.django_db
class TestTelemetryInboxViews:
    """Test suite for telemetry_inbox_view and filtering."""

    @pytest.fixture
    def setup_data(self):
        user = User.objects.create_user(username="test_telemetry_user", password="securepassword123")
        other_user = User.objects.create_user(username="other_telemetry_user", password="securepassword123")
        project = Project.objects.create(
            user=user,
            project_id="test_inbox_project",
            display_name="Inbox Test Project",
            storage_type="local",
        )
        # Create sample traces
        RAGTraceLog.objects.create(
            project=project,
            session_id="session_01",
            trace_id="trace_test_01",
            user_query="How do I reset my password?",
            response_text="Click on forgot password.",
            status="SUCCESS",
            turn_count=1,
            latency_ms=350,
            total_tokens=120,
        )
        RAGTraceLog.objects.create(
            project=project,
            session_id="session_02",
            trace_id="trace_test_02",
            user_query="Broken query",
            status="ERROR",
            error_details="RuntimeError: Model timed out",
            turn_count=2,
            latency_ms=1500,
            total_tokens=400,
        )
        client = Client()
        client.login(username="test_telemetry_user", password="securepassword123")
        return {
            "client": client,
            "user": user,
            "other_user": other_user,
            "project": project,
        }

    def test_inbox_view_success(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]

        url = reverse("telemetry_inbox", kwargs={"store_id": project.project_id})
        response = client.get(url)
        assert response.status_code == 200
        assert "Total Traces" in response.content.decode()
        assert "How do I reset my password?" in response.content.decode()
        assert "Broken query" in response.content.decode()

    def test_inbox_htmx_table_only_filter(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]

        url = reverse("telemetry_inbox", kwargs={"store_id": project.project_id})
        # Filter exceptions only
        response = client.get(url, {"anomaly": "exceptions", "table_only": "true"}, HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        content = response.content.decode()
        assert "Broken query" in content
        assert "How do I reset my password?" not in content

    def test_inbox_search_filter(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]

        url = reverse("telemetry_inbox", kwargs={"store_id": project.project_id})
        response = client.get(url, {"q": "password", "table_only": "true"}, HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        content = response.content.decode()
        assert "How do I reset my password?" in content
        assert "Broken query" not in content

    def test_project_monitor_view_renders_dashboard(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]

        url = reverse("projects:monitor", kwargs={"store_id": project.project_id})
        response = client.get(url)
        assert response.status_code == 200
        content = response.content.decode()
        assert "Monitoring &amp; Telemetry" in content or "Monitoring & Telemetry" in content
        assert "Total Traces" in content
        assert 'hx-target="#monitor-section"' in content

        for active_tab, active_label in (("errors", "Errors &amp; Spikes"), ("queries", "Queries")):
            sub_resp = client.get(url, {"subtab": active_tab}, HTTP_HX_REQUEST="true")
            assert sub_resp.status_code == 200
            sub_html = sub_resp.content.decode()
            active_btn = sub_html.split(active_label)[0].rsplit("<button", 1)[1]
            int_btn = sub_html.split("Integrations")[0].rsplit("<button", 1)[1]
            assert 'class="primary"' in active_btn
            assert 'class="outline secondary"' in int_btn

    def test_unauthenticated_redirect(self, setup_data):
        anon_client = Client()
        project = setup_data["project"]
        url = reverse("telemetry_inbox", kwargs={"store_id": project.project_id})
        response = anon_client.get(url)
        assert response.status_code == 302

    def test_trace_inspector_detail_view(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]
        trace = RAGTraceLog.objects.get(trace_id="trace_test_01")
        trace.spans = [
            {"span_id": "span_root", "span_type": "QUERY", "duration_ms": 350, "status": "SUCCESS"},
            {"span_id": "span_retrieve", "span_type": "RETRIEVAL", "duration_ms": 120, "status": "SUCCESS"},
        ]
        trace.retrieved_chunks = [
            {"doc_id": "doc_1", "source": "Manual.pdf", "text": "To reset password, click forgot.", "score": 0.89}
        ]
        trace.save()

        url = reverse("telemetry_trace_detail", kwargs={"store_id": project.project_id, "trace_id": trace.trace_id})
        response = client.get(url)
        assert response.status_code == 200
        content = response.content.decode()
        assert "Trace Inspector" in content
        assert "Execution Waterfall Timeline" in content
        assert "Retrieved Context Chunks" in content
        assert "Manual.pdf" in content
        assert "Qualitative Annotation" in content
        assert "Back to Inbox" in content

    def test_trace_detail_unauthorized_user(self, setup_data):
        other_user = setup_data["other_user"]
        project = setup_data["project"]
        trace = RAGTraceLog.objects.get(trace_id="trace_test_01")

        other_client = Client()
        other_client.login(username="other_telemetry_user", password="securepassword123")
        url = reverse("telemetry_trace_detail", kwargs={"store_id": project.project_id, "trace_id": trace.trace_id})
        response = other_client.get(url)
        assert response.status_code == 404

    def test_save_annotation_endpoint(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]
        trace = RAGTraceLog.objects.get(trace_id="trace_test_02")

        url = reverse("telemetry_annotate", kwargs={"store_id": project.project_id, "trace_id": trace.trace_id})
        post_data = {
            "span_id": "span_timeout_01",
            "open_coding_notes": "The upstream LLM provider timed out after 3 retries.",
            "axial_tags": ["infinite_loop_max_turns", "context_truncation"],
        }
        response = client.post(url, post_data)
        assert response.status_code == 200
        content = response.content.decode()
        assert "Annotation saved!" in content
        assert "The upstream LLM provider timed out" in content

        # Verify DB record
        annotation = trace.annotations.first()
        assert annotation is not None
        assert annotation.span_id == "span_timeout_01"
        assert annotation.reviewer == setup_data["user"]
        assert "infinite_loop_max_turns" in annotation.axial_tags
        assert "context_truncation" in annotation.axial_tags

    def test_create_taxonomy_tag_endpoint(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]

        url = reverse("telemetry_create_taxonomy_tag", kwargs={"store_id": project.project_id})
        post_data = {
            "name": "custom_hallucination_tag",
            "label": "Custom Hallucination Phenotype",
            "description": "Custom project-scoped failure mode",
        }
        response = client.post(url, post_data)
        assert response.status_code == 200
        content = response.content.decode()
        assert "custom_hallucination_tag" in content
        assert "Custom Hallucination Phenotype" in content

        from src.apps.telemetry.models import AxialTaxonomyTag
        tag = AxialTaxonomyTag.objects.get(project=project, name="custom_hallucination_tag")
        assert tag.label == "Custom Hallucination Phenotype"
        assert tag.is_default is False

    def test_create_taxonomy_tag_validation(self, setup_data):
        client = setup_data["client"]
        project = setup_data["project"]

        url = reverse("telemetry_create_taxonomy_tag", kwargs={"store_id": project.project_id})
        response = client.post(url, {"name": ""})
        assert response.status_code == 400

