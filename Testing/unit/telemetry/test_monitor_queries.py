"""TDD tests for Monitor Tab 3 (Queries Explorer, Filters, Pagination, ChatMessage Fallback & CSV Export)."""

import csv
import io
from datetime import datetime, timedelta, timezone as dt_timezone
import pytest
from django.contrib.auth.models import User

from src.apps.chat.models import ChatFeedback, ChatMessage
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog
from src.apps.telemetry.monitor_services import MonitorQueryService


@pytest.mark.django_db
class TestMonitorQueriesExplorer:
    def test_queries_service_joins_feedback_falls_back_to_chat_message_and_filters(self):
        project = Project.objects.create(project_id="qry_proj_1", display_name="Query Proj", storage_type="postgres")
        other = Project.objects.create(project_id="qry_proj_other", display_name="Other", storage_type="postgres")

        # Trace-backed Q&A with thumbs down
        RAGTraceLog.objects.create(
            project=project,
            session_id="sess_tr_1",
            trace_id="trace_q1",
            user_query="What is refund window?",
            response_text="14 days refund.",
            status="SUCCESS",
            latency_ms=180,
            retrieved_chunks=[{"source": "terms.pdf", "text": "14 days"}],
        )
        ChatFeedback.objects.create(
            project=project,
            message_id="m_q1",
            conversation_id="sess_tr_1",
            customer_id="cust_42",
            value="down",
            query="What is refund window?",
            reply="14 days refund.",
        )

        # Trace-backed error query
        RAGTraceLog.objects.create(
            project=project,
            session_id="sess_tr_2",
            trace_id="trace_q2",
            user_query="Timeout query",
            response_text="",
            status="ERROR",
            latency_ms=5000,
        )

        # Legacy ChatMessage fallback (no RAGTraceLog)
        ChatMessage.objects.create(
            project=project,
            session_id="legacy_sess_1",
            message_type="user",
            content="Legacy onboarding question?",
        )
        ChatMessage.objects.create(
            project=project,
            session_id="legacy_sess_1",
            message_type="assistant",
            content="Legacy onboarding answer.",
            context_documents=["guide.md"],
        )

        # Other project row must never appear
        RAGTraceLog.objects.create(
            project=other,
            session_id="sess_other",
            trace_id="trace_other",
            user_query="Secret other project query",
            response_text="Secret reply",
            status="SUCCESS",
        )

        all_res = MonitorQueryService.get_queries_page(project)
        assert all_res["total_count"] == 3
        questions = [row["question"] for row in all_res["items"]]
        assert "What is refund window?" in questions
        assert "Legacy onboarding question?" in questions
        assert "Secret other project query" not in questions

        # Filter by feedback=down
        down_res = MonitorQueryService.get_queries_page(project, feedback_filter="down")
        assert down_res["total_count"] == 1
        assert down_res["items"][0]["question"] == "What is refund window?"
        assert down_res["items"][0]["feedback_value"] == "down"
        assert down_res["items"][0]["customer_id"] == "cust_42"

        # Filter by keyword search matching answer
        kw_res = MonitorQueryService.get_queries_page(project, search="onboarding answer")
        assert kw_res["total_count"] == 1
        assert kw_res["items"][0]["question"] == "Legacy onboarding question?"
        assert "guide.md" in kw_res["items"][0]["sources"]

        # Filter by status=ERROR
        err_res = MonitorQueryService.get_queries_page(project, status_filter="ERROR")
        assert err_res["total_count"] == 1
        assert err_res["items"][0]["trace_id"] == "trace_q2"

    def test_queries_pagination_25_per_page_and_custom_date_range(self):
        project = Project.objects.create(project_id="qry_page_proj", display_name="Page Proj", storage_type="postgres")
        now = datetime.now(dt_timezone.utc)
        old_dt = now - timedelta(days=20)

        for i in range(30):
            tr = RAGTraceLog.objects.create(
                project=project,
                session_id=f"s_{i}",
                trace_id=f"tr_pg_{i}",
                user_query=f"Question {i}",
                response_text=f"Answer {i}",
                status="SUCCESS",
            )
            if i == 0:
                RAGTraceLog.objects.filter(id=tr.id).update(created_at=old_dt)

        p1 = MonitorQueryService.get_queries_page(project, page=1, per_page=25)
        p2 = MonitorQueryService.get_queries_page(project, page=2, per_page=25)
        assert p1["total_count"] == 30
        assert len(p1["items"]) == 25
        assert len(p2["items"]) == 5

        recent_7d = MonitorQueryService.get_queries_page(project, preset="7d", per_page=50)
        assert recent_7d["total_count"] == 29

    def test_queries_view_htmx_table_swap_xss_escaping_and_csv_export(self, client):
        owner = User.objects.create_user(username="qry_owner", password="pw")
        client.login(username="qry_owner", password="pw")
        project = Project.objects.create(project_id="qry_view_proj", display_name="Qry View", storage_type="postgres", user=owner)

        RAGTraceLog.objects.create(
            project=project,
            session_id="s_xss",
            trace_id="tr_xss",
            user_query='<script>alert("xss")</script>',
            response_text="Safe reply",
            status="SUCCESS",
            latency_ms=95,
            retrieved_chunks=[{"source": "faq.md", "text": "Safe"}],
        )
        ChatFeedback.objects.create(
            project=project,
            message_id="m_xss",
            conversation_id="s_xss",
            value="down",
            query='<script>alert("xss")</script>',
            reply="Safe reply",
        )
        RAGTraceLog.objects.create(
            project=project,
            session_id="s_up",
            trace_id="tr_up",
            user_query="Happy query",
            response_text="Happy reply",
            status="SUCCESS",
        )
        ChatFeedback.objects.create(
            project=project,
            message_id="m_up",
            conversation_id="s_up",
            value="up",
            query="Happy query",
            reply="Happy reply",
        )

        # Full queries subtab render
        full_resp = client.get(f"/rag/projects/{project.project_id}/monitor/queries/")
        assert full_resp.status_code == 200
        html = full_resp.content.decode("utf-8")
        assert '<script>alert("xss")</script>' not in html
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html
        assert "monitor-queries-filter-form" in html

        # Table-only HTMX swap excludes filter form
        table_resp = client.get(
            f"/rag/projects/{project.project_id}/monitor/queries/?table_only=1&feedback=down",
            HTTP_HX_REQUEST="true",
        )
        assert table_resp.status_code == 200
        table_html = table_resp.content.decode("utf-8")
        assert "monitor-queries-filter-form" not in table_html
        assert "Happy query" not in table_html
        assert "tr_xss" in table_html

        # Filtered CSV export exports exact filtered slice
        csv_resp = client.get(f"/rag/projects/{project.project_id}/monitor/queries/export-csv/?feedback=down")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp["Content-Type"]
        rows = list(csv.reader(io.StringIO(csv_resp.content.decode("utf-8"))))
        assert len(rows) == 2
        assert rows[0][0] == "Timestamp"
        assert rows[1][1] == "s_xss"
        assert rows[1][7] == "down"
