"""TDD tests for Monitor Tab 2 (Per-Project Errors & Daily Thumbs-Down Spike Detector)."""

from datetime import datetime, timedelta, timezone as dt_timezone
import pytest
from django.contrib.auth.models import User

from src.apps.chat.models import ChatFeedback
from src.apps.documents.models import Document
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog
from src.apps.telemetry.monitor_services import MonitorErrorService


@pytest.mark.django_db
class TestMonitorErrorsAndSpikes:
    def test_project_isolation_for_errors_and_failed_documents(self):
        p_a = Project.objects.create(project_id="err_proj_a", display_name="Proj A", storage_type="postgres")
        p_b = Project.objects.create(project_id="err_proj_b", display_name="Proj B", storage_type="postgres")

        RAGTraceLog.objects.create(
            project=p_a,
            session_id="sa",
            trace_id="ta1",
            user_query="Q A",
            status="ERROR",
            error_details="Timeout error in A",
        )
        RAGTraceLog.objects.create(
            project=p_b,
            session_id="sb",
            trace_id="tb1",
            user_query="Q B",
            status="ERROR",
            error_details="Secret error in B",
        )
        Document.objects.create(project=p_a, document_name="a_bad.pdf", state="FAILED", error_message="Corrupt PDF A")
        Document.objects.create(project=p_b, document_name="b_bad.pdf", state="FAILED", error_message="Corrupt PDF B")

        kpis_a = MonitorErrorService.get_error_kpis(p_a)
        feed_a = MonitorErrorService.get_error_feed(p_a, is_staff=True)

        assert kpis_a["total_runtime_errors"] == 1
        assert kpis_a["failed_documents"] == 1
        titles = [item["title"] for item in feed_a["items"]]
        assert "Q A" in titles
        assert "a_bad.pdf" in titles
        assert "Q B" not in titles
        assert "b_bad.pdf" not in titles

    def test_daily_thumbs_down_spike_threshold_and_min_volume_guard(self):
        project = Project.objects.create(
            project_id="spike_proj",
            display_name="Spike Proj",
            storage_type="postgres",
            thumbs_down_spike_threshold=20.0,
            thumbs_down_min_daily_votes=5,
        )
        now = datetime.now(dt_timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
        yesterday = now - timedelta(days=1)

        # Today: 6 votes, 2 down -> 33.3% > 20% and 6 >= 5 -> SPIKE
        for i in range(4):
            fb = ChatFeedback.objects.create(project=project, message_id=f"tu_{i}", value="up", query="Q", reply="A")
            ChatFeedback.objects.filter(id=fb.id).update(created_at=now)
        for i in range(2):
            fb = ChatFeedback.objects.create(project=project, message_id=f"td_{i}", value="down", query="Q", reply="A")
            ChatFeedback.objects.filter(id=fb.id).update(created_at=now)

        # Yesterday: 1 vote, 1 down -> 100% > 20% BUT 1 < 5 -> NOT a spike
        fb_low = ChatFeedback.objects.create(project=project, message_id="yd_1", value="down", query="Q", reply="A")
        ChatFeedback.objects.filter(id=fb_low.id).update(created_at=yesterday)

        trend = MonitorErrorService.get_daily_thumbs_down_trend(project, days=14)
        assert trend["spike_active"] is True
        by_date = {row["date"].strftime("%Y-%m-%d"): row for row in trend["rows"]}

        today_row = by_date[now.strftime("%Y-%m-%d")]
        assert today_row["total_votes"] == 6
        assert today_row["down_votes"] == 2
        assert today_row["down_rate_pct"] == pytest.approx(33.3, abs=0.1)
        assert today_row["is_spike"] is True

        yest_row = by_date[yesterday.strftime("%Y-%m-%d")]
        assert yest_row["total_votes"] == 1
        assert yest_row["down_votes"] == 1
        assert yest_row["is_spike"] is False

    def test_error_feed_sanitizes_tracebacks_for_non_staff_and_renders_view(self, client):
        owner = User.objects.create_user(username="err_owner", password="pw", is_staff=False)
        staff = User.objects.create_user(username="err_staff", password="pw", is_staff=True)
        project = Project.objects.create(project_id="err_view_proj", display_name="Err View", storage_type="postgres", user=owner)

        RAGTraceLog.objects.create(
            project=project,
            session_id="s_err",
            trace_id="trace_err_1",
            user_query="Why failed?",
            status="ERROR",
            error_details='Traceback (most recent call last):\n  File "/Users/chrys/secret/app.py", line 42\nRuntimeError: Connection refused',
        )

        # Non-staff sees sanitized message, NOT filesystem path/traceback
        client.login(username="err_owner", password="pw")
        owner_resp = client.get(f"/rag/projects/{project.project_id}/monitor/errors/")
        assert owner_resp.status_code == 200
        owner_html = owner_resp.content.decode("utf-8")
        assert "Why failed?" in owner_html
        assert "/Users/chrys/secret/app.py" not in owner_html
        assert "Traceback" not in owner_html

        # Staff sees full traceback and Waterfall link
        client.login(username="err_staff", password="pw")
        staff_resp = client.get(f"/rag/projects/{project.project_id}/monitor/errors/")
        assert staff_resp.status_code == 200
        staff_html = staff_resp.content.decode("utf-8")
        assert "/Users/chrys/secret/app.py" in staff_html
        assert "trace_err_1" in staff_html
