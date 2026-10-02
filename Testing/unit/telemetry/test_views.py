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

    def test_unauthenticated_redirect(self, setup_data):
        anon_client = Client()
        project = setup_data["project"]
        url = reverse("telemetry_inbox", kwargs={"store_id": project.project_id})
        response = anon_client.get(url)
        assert response.status_code == 302
