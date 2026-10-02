"""
Unit tests for TelemetryQueryService: KPI math, anomaly filters, semantic search, and session grouping.
"""

import pytest
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog
from src.apps.telemetry.services import TelemetryQueryService


@pytest.mark.django_db
class TestTelemetryQueryService:
    """Test suite for TelemetryQueryService."""

    def test_kpi_metrics_empty(self):
        project = Project.objects.create(
            project_id="test_kpi_proj_0",
            display_name="KPI Empty Project",
            storage_type="local",
        )
        kpis = TelemetryQueryService.get_kpi_metrics(project)
        assert kpis["total_traces"] == 0
        assert kpis["error_rate_pct"] == 0.0
        assert kpis["p95_latency_ms"] == 0
        assert kpis["avg_tokens_per_turn"] == 0

    def test_kpi_metrics_calculations(self):
        project = Project.objects.create(
            project_id="test_kpi_proj_1",
            display_name="KPI Math Project",
            storage_type="local",
        )

        # Create 10 traces with known latencies: 100 to 1000ms
        for i in range(1, 11):
            status = "ERROR" if i in [9, 10] else "SUCCESS"  # 2 errors out of 10 = 20%
            RAGTraceLog.objects.create(
                project=project,
                session_id=f"session_{i % 3}",
                trace_id=f"trace_kpi_{i}",
                user_query=f"Query {i}",
                status=status,
                turn_count=2,
                total_tokens=200,  # 200 tokens / 2 turns = 100 tokens per turn
                latency_ms=i * 100,  # 100, 200, ..., 1000ms
            )

        kpis = TelemetryQueryService.get_kpi_metrics(project)
        assert kpis["total_traces"] == 10
        assert kpis["error_rate_pct"] == 20.0
        assert kpis["p95_latency_ms"] >= 900
        assert kpis["avg_tokens_per_turn"] == 100

    def test_anomaly_and_status_filtering(self):
        project = Project.objects.create(
            project_id="test_filter_proj",
            display_name="Filter Project",
            storage_type="local",
        )

        # 1. Normal trace
        RAGTraceLog.objects.create(
            project=project,
            session_id="s1",
            trace_id="t1",
            user_query="How do I change password?",
            status="SUCCESS",
            turn_count=1,
            total_tokens=150,
        )
        # 2. Max turns exceeded
        RAGTraceLog.objects.create(
            project=project,
            session_id="s1",
            trace_id="t2",
            user_query="Infinite loop query",
            status="MAX_TURNS_EXCEEDED",
            turn_count=10,
            total_tokens=3000,
        )
        # 3. Tool exception
        RAGTraceLog.objects.create(
            project=project,
            session_id="s2",
            trace_id="t3",
            user_query="Crash query",
            status="ERROR",
            error_details="ZeroDivisionError",
            turn_count=2,
            total_tokens=250,
        )

        # Test max_turns filter
        max_turns_traces = TelemetryQueryService.filter_traces(project, anomaly_filter="max_turns")
        assert len(max_turns_traces) == 1
        assert max_turns_traces[0].trace_id == "t2"

        # Test exceptions filter
        exceptions_traces = TelemetryQueryService.filter_traces(project, anomaly_filter="exceptions")
        assert len(exceptions_traces) == 1
        assert exceptions_traces[0].trace_id == "t3"

        # Test high_tokens filter (> 2000)
        high_tokens_traces = TelemetryQueryService.filter_traces(project, anomaly_filter="high_tokens")
        assert len(high_tokens_traces) == 1
        assert high_tokens_traces[0].trace_id == "t2"

        # Test text search
        password_traces = TelemetryQueryService.filter_traces(project, search_query="password")
        assert len(password_traces) == 1
        assert password_traces[0].trace_id == "t1"

    def test_session_reconstruction_grouping(self):
        project = Project.objects.create(
            project_id="test_session_proj",
            display_name="Session Grouping Project",
            storage_type="local",
        )

        # 3 traces in session_A, 1 in session_B
        RAGTraceLog.objects.create(project=project, session_id="session_A", trace_id="sA_1", user_query="Step 1")
        RAGTraceLog.objects.create(project=project, session_id="session_A", trace_id="sA_2", user_query="Step 2")
        RAGTraceLog.objects.create(project=project, session_id="session_A", trace_id="sA_3", user_query="Step 3")
        RAGTraceLog.objects.create(project=project, session_id="session_B", trace_id="sB_1", user_query="Single step")

        traces = list(RAGTraceLog.objects.filter(project=project))
        groups = TelemetryQueryService.get_session_groups(traces)

        assert len(groups) == 2
        group_a = next(g for g in groups if g["session_id"] == "session_A")
        assert group_a["count"] == 3
        assert len(group_a["traces"]) == 3

    def test_semantic_search_fallback(self):
        project = Project.objects.create(
            project_id="test_semantic_proj",
            display_name="Semantic Search Project",
            storage_type="local",
        )

        RAGTraceLog.objects.create(
            project=project,
            session_id="s_sem",
            trace_id="sem_1",
            user_query="What is the refund and cancellation policy?",
            response_text="Refunds are 30 days.",
            query_embedding=[0.1] * 768,
        )
        RAGTraceLog.objects.create(
            project=project,
            session_id="s_sem",
            trace_id="sem_2",
            user_query="How do I change my billing credit card?",
            response_text="Go to account settings.",
            query_embedding=[0.9] * 768,
        )

        # Search matching refund
        results = TelemetryQueryService.semantic_search(
            project=project,
            query_text="refund",
            query_embedding=[0.1] * 768,
        )
        assert len(results) >= 1
        assert results[0].trace_id == "sem_1"
