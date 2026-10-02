"""
Telemetry services: KPI metrics aggregation, anomaly filtering, session grouping,
and dual-mode pgvector / SQLite semantic query search.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import numpy as np
from django.db.models import Avg, Count, Q, QuerySet
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog


class TelemetryQueryService:
    """
    Query service for computing high-level KPI cards and filtering traces.
    """

    @staticmethod
    def get_kpi_metrics(project: Project, days: int = 30) -> Dict[str, Any]:
        """
        Calculates aggregate KPIs for the project within the specified timeframe:
        - Total Traces
        - Error / Anomaly Rate (%)
        - P95 Latency (ms)
        - Avg Tokens per Turn
        """
        since = datetime.now(timezone.utc) - timedelta(days=days)
        qs = RAGTraceLog.objects.filter(project=project, created_at__gte=since)
        total_count = qs.count()

        if total_count == 0:
            return {
                "total_traces": 0,
                "error_rate_pct": 0.0,
                "p95_latency_ms": 0,
                "avg_tokens_per_turn": 0,
            }

        # Error / Anomaly count (status != SUCCESS or error_details present)
        error_count = qs.filter(
            Q(status__in=["ERROR", "MAX_TURNS_EXCEEDED", "TIMED_OUT"]) | ~Q(error_details="")
        ).count()
        error_rate_pct = round((error_count / total_count) * 100, 1)

        # P95 Latency
        latencies = list(qs.values_list("latency_ms", flat=True))
        p95_latency_ms = int(np.percentile(latencies, 95)) if latencies else 0

        # Avg Tokens per Turn
        token_turns = qs.values_list("total_tokens", "turn_count")
        tokens_per_turn = [
            t / max(1, turns) for t, turns in token_turns if t is not None and turns is not None
        ]
        avg_tokens_per_turn = int(np.mean(tokens_per_turn)) if tokens_per_turn else 0

        return {
            "total_traces": total_count,
            "error_rate_pct": error_rate_pct,
            "p95_latency_ms": p95_latency_ms,
            "avg_tokens_per_turn": avg_tokens_per_turn,
        }

    @staticmethod
    def filter_traces(
        project: Project,
        anomaly_filter: str = "",
        status: str = "",
        search_query: str = "",
        session_id: str = "",
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        limit: int = 50,
    ) -> QuerySet[RAGTraceLog]:
        """
        Filters project traces based on triage controls and anomaly criteria.
        """
        qs = RAGTraceLog.objects.filter(project=project).select_related("project")

        # 1. Anomaly filters
        if anomaly_filter == "max_turns":
            qs = qs.filter(Q(turn_count__gte=5) | Q(status="MAX_TURNS_EXCEEDED"))
        elif anomaly_filter == "exceptions":
            qs = qs.filter(Q(status="ERROR") | ~Q(error_details=""))
        elif anomaly_filter == "high_tokens":
            qs = qs.filter(total_tokens__gte=2000)

        # 2. Status filter
        if status and status.upper() in ["SUCCESS", "ERROR", "MAX_TURNS_EXCEEDED", "TIMED_OUT"]:
            qs = qs.filter(status=status.upper())

        # 3. Session filter
        if session_id:
            qs = qs.filter(session_id=session_id)

        # 4. Date ranges
        if date_from:
            qs = qs.filter(created_at__gte=date_from)
        if date_to:
            qs = qs.filter(created_at__lte=date_to)

        # 5. Search query (Text search fallback / filter)
        if search_query:
            qs = qs.filter(
                Q(user_query__icontains=search_query)
                | Q(response_text__icontains=search_query)
                | Q(trace_id__icontains=search_query)
            )

        return qs[:limit]

    @staticmethod
    def semantic_search(
        project: Project,
        query_text: str,
        query_embedding: Optional[List[float]] = None,
        limit: int = 20,
    ) -> List[RAGTraceLog]:
        """
        Performs semantic vector search over past queries:
        - If on PostgreSQL and query_embedding is provided: uses native pgvector cosine distance.
        - Falls back to SQL icontains text search and in-memory cosine similarity on SQLite.
        """
        if not query_text and not query_embedding:
            return list(RAGTraceLog.objects.filter(project=project)[:limit])

        # Attempt PostgreSQL native pgvector cosine search if available
        try:
            from django.db import connection
            if connection.vendor == "postgresql" and query_embedding:
                from pgvector.django import CosineDistance
                return list(
                    RAGTraceLog.objects.filter(
                        project=project,
                        query_embedding__isnull=False,
                    )
                    .annotate(distance=CosineDistance("query_embedding", query_embedding))
                    .order_by("distance")[:limit]
                )
        except Exception:
            pass

        # Fallback for SQLite / local development
        base_qs = RAGTraceLog.objects.filter(project=project)
        text_matches = list(
            base_qs.filter(
                Q(user_query__icontains=query_text) | Q(response_text__icontains=query_text)
            )[:limit]
        )

        # If query embedding is provided, rank by in-memory cosine similarity
        if query_embedding and text_matches:
            target_vec = np.array(query_embedding, dtype=np.float32)
            target_norm = np.linalg.norm(target_vec) + 1e-10

            def _sim(trace):
                if trace.query_embedding is not None:
                    vec = np.array(trace.query_embedding, dtype=np.float32)
                    norm = np.linalg.norm(vec) + 1e-10
                    return np.dot(target_vec, vec) / (target_norm * norm)
                return 0.0

            text_matches.sort(key=_sim, reverse=True)

        return text_matches[:limit]

    @staticmethod
    def get_session_groups(traces: List[RAGTraceLog]) -> List[Dict[str, Any]]:
        """
        Groups a list of traces by session_id in chronological order for session reconstruction.
        """
        sessions_map: Dict[str, List[RAGTraceLog]] = {}
        for trace in traces:
            sid = trace.session_id or "default_session"
            if sid not in sessions_map:
                sessions_map[sid] = []
            sessions_map[sid].append(trace)

        # Order traces within each session chronologically
        grouped = []
        for sid, group in sessions_map.items():
            group.sort(key=lambda t: t.created_at)
            grouped.append({
                "session_id": sid,
                "traces": group,
                "count": len(group),
                "started_at": group[0].created_at,
                "has_errors": any(t.status != "SUCCESS" for t in group),
            })
        return grouped
