"""Operational Monitor services for Integrations Health, Per-Project Errors & Spike Detection, and Queries Explorer."""

from __future__ import annotations

import csv
import io
import os
import re
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from django.conf import settings
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils.dateparse import parse_date, parse_datetime

from src.apps.chat.models import ChatFeedback, ChatMessage
from src.apps.documents.models import Document
from src.apps.projects.db_utils import test_postgres_connection
from src.apps.projects.models import Project
from src.apps.telemetry.models import RAGTraceLog

POSTGRES_HEALTH_CACHE_KEY = "my_rag:monitor:postgres_health:v1"
POSTGRES_HEALTH_TTL_SECONDS = 15
GEMINI_HEALTH_CACHE_KEY_PREFIX = "my_rag:monitor:gemini_health:v1:"
GEMINI_HEALTH_TTL_SECONDS = 60
RECHECK_COOLDOWN_PREFIX = "my_rag:monitor:recheck_cooldown:"
RECHECK_COOLDOWN_SECONDS = 5


def _sanitize_error_string(raw: str, secrets: tuple[str, ...] = ()) -> str:
    """Strip URLs with credentials, API keys, and sensitive tokens from error text."""
    text = str(raw or "").strip()
    for secret in secrets:
        if secret and secret in text:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"([a-zA-Z0-9+.-]+://)[^@\s]+@", r"\1[REDACTED]@", text)
    text = re.sub(r"AIza[0-9A-Za-z_-]{10,}", "[REDACTED_KEY]", text)
    return text[:300]


class IntegrationHealthService:
    """Cached connectivity probes for PostgreSQL and Google Gemini API."""

    @staticmethod
    def can_force_recheck(user_id: Any) -> bool:
        """Return True if the user is outside the 5-second manual refresh cooldown."""
        if user_id is None:
            return True
        key = f"{RECHECK_COOLDOWN_PREFIX}{user_id}"
        if cache.get(key):
            return False
        cache.set(key, True, timeout=RECHECK_COOLDOWN_SECONDS)
        return True

    @staticmethod
    def check_postgres_health(project: Project, force_refresh: bool = False) -> Dict[str, Any]:
        """Check remote PostgreSQL reachability with a 15-second server-side cache."""
        if not force_refresh:
            cached = cache.get(POSTGRES_HEALTH_CACHE_KEY)
            if isinstance(cached, dict):
                result = dict(cached)
                result["storage_mode"] = project.storage_type
                return result

        t0 = time.monotonic()
        try:
            ok, err_msg = test_postgres_connection()
        except Exception as exc:
            ok, err_msg = False, str(exc)
        latency_ms = int((time.monotonic() - t0) * 1000)

        payload = {
            "status": "UP" if ok else "DOWN",
            "latency_ms": latency_ms,
            "last_checked": datetime.now(dt_timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "storage_mode": project.storage_type,
            "error_message": "" if ok else _sanitize_error_string(err_msg),
        }
        cache.set(POSTGRES_HEALTH_CACHE_KEY, payload, timeout=POSTGRES_HEALTH_TTL_SECONDS)
        return payload

    @staticmethod
    def check_gemini_health(project: Project, force_refresh: bool = False) -> Dict[str, Any]:
        """Execute a zero-token Gemini API metadata probe with a 60-second cache."""
        api_key = (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
        cache_key = f"{GEMINI_HEALTH_CACHE_KEY_PREFIX}{project.project_id}"

        if not api_key:
            return {
                "status": "UNCONFIGURED",
                "latency_ms": 0,
                "configured_model": project.llm_model,
                "last_checked": datetime.now(dt_timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "error_message": "GOOGLE_API_KEY is not configured in environment.",
            }

        if not force_refresh:
            cached = cache.get(cache_key)
            if isinstance(cached, dict):
                result = dict(cached)
                result["configured_model"] = project.llm_model
                return result

        t0 = time.monotonic()
        status = "DOWN"
        error_message = ""
        try:
            resp = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
                headers={"x-goog-api-key": api_key},
                timeout=5.0,
            )
            if resp.status_code == 200:
                status = "ACTIVE"
            elif resp.status_code in (401, 403):
                status = "DOWN"
                error_message = f"Invalid or unauthorized API key (HTTP {resp.status_code})."
            elif resp.status_code == 429:
                status = "DEGRADED"
                error_message = "Rate limit or quota exceeded (HTTP 429)."
            else:
                status = "DOWN"
                error_message = f"Gemini API returned HTTP {resp.status_code}."
        except httpx.TimeoutException:
            status = "DOWN"
            error_message = "Network timeout contacting Gemini API (5s limit)."
        except Exception as exc:
            status = "DOWN"
            error_message = _sanitize_error_string(f"Gemini probe failed: {exc}", secrets=(api_key,))

        latency_ms = int((time.monotonic() - t0) * 1000)
        payload = {
            "status": status,
            "latency_ms": latency_ms,
            "configured_model": project.llm_model,
            "last_checked": datetime.now(dt_timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "error_message": error_message,
        }
        cache.set(cache_key, payload, timeout=GEMINI_HEALTH_TTL_SECONDS)
        return payload


def _parse_date_bounds(
    preset: str = "7d",
    start_str: str = "",
    end_str: str = "",
) -> Tuple[Optional[datetime], Optional[datetime]]:
    """Resolve preset or custom date/datetime bounds into UTC-aware datetimes."""
    now = datetime.now(dt_timezone.utc)
    if preset == "24h":
        return now - timedelta(hours=24), now
    if preset == "7d":
        return now - timedelta(days=7), now
    if preset == "30d":
        return now - timedelta(days=30), now
    if preset == "14d":
        return now - timedelta(days=14), now
    if preset == "custom":
        start_dt: Optional[datetime] = None
        end_dt: Optional[datetime] = None
        if start_str:
            parsed = parse_datetime(start_str)
            if parsed is None:
                d = parse_date(start_str)
                if d:
                    parsed = datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=dt_timezone.utc)
            elif parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt_timezone.utc)
            start_dt = parsed
        if end_str:
            parsed = parse_datetime(end_str)
            if parsed is None:
                d = parse_date(end_str)
                if d:
                    parsed = datetime(d.year, d.month, d.day, 23, 59, 59, 999999, tzinfo=dt_timezone.utc)
            elif parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt_timezone.utc)
            end_dt = parsed
        return start_dt, end_dt
    return None, None


def _sanitize_error_for_non_staff(raw: str, fallback: str = "Execution failed. Contact an administrator for details.") -> str:
    """Strip Python tracebacks and filesystem paths before displaying errors to non-staff users."""
    text = str(raw or "").strip()
    if not text:
        return fallback
    if "Traceback" in text or re.search(r"(/[A-Za-z0-9_.-]+)+\.py", text):
        last_line = [ln.strip() for ln in text.splitlines() if ln.strip()][-1]
        cleaned = re.sub(r"(/[A-Za-z0-9_.-]+)+", "[path]", last_line)
        return cleaned[:240] if "Traceback" not in cleaned else fallback
    return re.sub(r"(/[A-Za-z0-9_.-]+)+", "[path]", text)[:240]


class MonitorErrorService:
    """Per-project runtime/ingestion error feed and daily thumbs-down spike detector."""

    @staticmethod
    def get_daily_thumbs_down_trend(
        project: Project,
        days: int = 14,
        start_dt: Optional[datetime] = None,
        end_dt: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Aggregate daily ChatFeedback in UTC and flag days exceeding threshold + min-volume guard."""
        threshold = float(
            getattr(
                project,
                "thumbs_down_spike_threshold",
                getattr(settings, "MONITOR_THUMBS_DOWN_SPIKE_THRESHOLD", 20.0),
            )
        )
        min_votes = int(
            getattr(
                project,
                "thumbs_down_min_daily_votes",
                getattr(settings, "MONITOR_THUMBS_DOWN_MIN_DAILY_VOTES", 5),
            )
        )

        if start_dt is None and end_dt is None:
            end_dt = datetime.now(dt_timezone.utc)
            start_dt = end_dt - timedelta(days=days)

        qs = ChatFeedback.objects.filter(project=project)
        if start_dt:
            qs = qs.filter(created_at__gte=start_dt)
        if end_dt:
            qs = qs.filter(created_at__lte=end_dt)

        daily_qs = (
            qs.annotate(day=TruncDate("created_at", tzinfo=dt_timezone.utc))
            .values("day")
            .annotate(
                total_votes=Count("id"),
                up_votes=Count("id", filter=Q(value="up")),
                down_votes=Count("id", filter=Q(value="down")),
            )
            .order_by("-day")
        )

        rows: List[Dict[str, Any]] = []
        spike_days: List[Dict[str, Any]] = []
        for entry in daily_qs:
            total_votes = int(entry["total_votes"] or 0)
            down_votes = int(entry["down_votes"] or 0)
            down_rate = round((down_votes / total_votes) * 100.0, 1) if total_votes > 0 else 0.0
            is_spike = (total_votes >= min_votes) and (down_rate > threshold)
            day_obj = entry["day"]
            day_iso = day_obj.strftime("%Y-%m-%d") if day_obj else ""
            row = {
                "date": day_obj,
                "date_iso": day_iso,
                "total_votes": total_votes,
                "up_votes": int(entry["up_votes"] or 0),
                "down_votes": down_votes,
                "down_rate_pct": down_rate,
                "threshold": threshold,
                "min_votes": min_votes,
                "is_spike": is_spike,
            }
            rows.append(row)
            if is_spike:
                spike_days.append(row)

        return {
            "threshold": threshold,
            "min_votes": min_votes,
            "spike_active": len(spike_days) > 0,
            "spike_days": spike_days,
            "rows": rows,
        }

    @staticmethod
    def get_error_kpis(
        project: Project,
        start_dt: Optional[datetime] = None,
        end_dt: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Compute KPI strip metrics for Monitor Tab 2."""
        if start_dt is None and end_dt is None:
            end_dt = datetime.now(dt_timezone.utc)
            start_dt = end_dt - timedelta(days=7)

        traces_qs = RAGTraceLog.objects.filter(project=project)
        if start_dt:
            traces_qs = traces_qs.filter(created_at__gte=start_dt)
        if end_dt:
            traces_qs = traces_qs.filter(created_at__lte=end_dt)

        total_queries = traces_qs.count()
        runtime_errors = traces_qs.filter(~Q(status="SUCCESS")).count()
        error_rate_pct = round((runtime_errors / total_queries) * 100.0, 1) if total_queries > 0 else 0.0

        docs_qs = Document.objects.filter(project=project, state="FAILED")
        if start_dt:
            docs_qs = docs_qs.filter(created_at__gte=start_dt)
        if end_dt:
            docs_qs = docs_qs.filter(created_at__lte=end_dt)
        failed_documents = docs_qs.count()

        trend = MonitorErrorService.get_daily_thumbs_down_trend(project, start_dt=start_dt, end_dt=end_dt)

        return {
            "total_runtime_errors": runtime_errors,
            "error_rate_pct": error_rate_pct,
            "failed_documents": failed_documents,
            "spike_active": trend["spike_active"],
            "spike_days": trend["spike_days"],
        }

    @staticmethod
    def get_error_feed(
        project: Project,
        error_type: str = "all",
        start_dt: Optional[datetime] = None,
        end_dt: Optional[datetime] = None,
        page: int = 1,
        per_page: int = 25,
        is_staff: bool = False,
    ) -> Dict[str, Any]:
        """Return paginated per-project error feed combining RAGTraceLog and failed Documents."""
        items: List[Dict[str, Any]] = []

        if error_type in ("all", "chat"):
            traces_qs = RAGTraceLog.objects.filter(project=project).exclude(status="SUCCESS")
            if start_dt:
                traces_qs = traces_qs.filter(created_at__gte=start_dt)
            if end_dt:
                traces_qs = traces_qs.filter(created_at__lte=end_dt)
            for tr in traces_qs.order_by("-created_at")[:200]:
                raw_err = tr.error_details or f"Execution terminated with status {tr.status}."
                items.append(
                    {
                        "kind": "chat",
                        "timestamp": tr.created_at,
                        "status": tr.status,
                        "title": tr.user_query,
                        "latency_ms": tr.latency_ms,
                        "summary": raw_err.splitlines()[-1][:140] if is_staff else _sanitize_error_for_non_staff(raw_err),
                        "detail": raw_err if is_staff else _sanitize_error_for_non_staff(raw_err),
                        "trace_id": tr.trace_id,
                    }
                )

        if error_type in ("all", "ingestion"):
            docs_qs = Document.objects.filter(project=project, state="FAILED")
            if start_dt:
                docs_qs = docs_qs.filter(created_at__gte=start_dt)
            if end_dt:
                docs_qs = docs_qs.filter(created_at__lte=end_dt)
            for doc in docs_qs.order_by("-created_at")[:200]:
                raw_err = doc.error_message or "Document ingestion failed."
                items.append(
                    {
                        "kind": "ingestion",
                        "timestamp": doc.created_at,
                        "status": "FAILED",
                        "title": doc.document_name,
                        "latency_ms": None,
                        "summary": raw_err[:140] if is_staff else _sanitize_error_for_non_staff(raw_err),
                        "detail": raw_err if is_staff else _sanitize_error_for_non_staff(raw_err),
                        "trace_id": "",
                    }
                )

        items.sort(key=lambda x: x["timestamp"], reverse=True)
        paginator = Paginator(items, per_page)
        page_obj = paginator.get_page(page)
        return {
            "items": list(page_obj.object_list),
            "page_obj": page_obj,
            "total_count": paginator.count,
        }


class MonitorQueryService:
    """Paginated, multi-axis filtered Q&A explorer and UTF-8 CSV exporter."""

    @staticmethod
    def _build_filtered_rows(
        project: Project,
        preset: str = "all",
        start_str: str = "",
        end_str: str = "",
        search: str = "",
        feedback_filter: str = "all",
        status_filter: str = "all",
    ) -> List[Dict[str, Any]]:
        start_dt, end_dt = _parse_date_bounds(preset=preset, start_str=start_str, end_str=end_str)

        traces_qs = RAGTraceLog.objects.filter(project=project)
        if start_dt:
            traces_qs = traces_qs.filter(created_at__gte=start_dt)
        if end_dt:
            traces_qs = traces_qs.filter(created_at__lte=end_dt)

        traces = list(traces_qs.order_by("-created_at")[:1000])

        # Bulk-load ChatFeedback for this project to avoid N+1 queries
        feedbacks = list(ChatFeedback.objects.filter(project=project).order_by("-created_at")[:2000])
        fb_by_conv_query: Dict[Tuple[str, str], ChatFeedback] = {}
        fb_by_conv: Dict[str, ChatFeedback] = {}
        fb_by_query: Dict[str, ChatFeedback] = {}
        for fb in feedbacks:
            q_key = (fb.query or "").strip().lower()
            if fb.conversation_id and q_key:
                fb_by_conv_query.setdefault((fb.conversation_id, q_key), fb)
            if fb.conversation_id:
                fb_by_conv.setdefault(fb.conversation_id, fb)
            if q_key:
                fb_by_query.setdefault(q_key, fb)

        rows: List[Dict[str, Any]] = []
        covered_sessions: set[str] = set()

        for tr in traces:
            if tr.session_id:
                covered_sessions.add(tr.session_id)
            q_norm = (tr.user_query or "").strip().lower()
            fb = (
                fb_by_conv_query.get((tr.session_id, q_norm))
                or fb_by_conv.get(tr.session_id)
                or fb_by_query.get(q_norm)
            )
            sources = [
                str(c.get("source", ""))
                for c in (tr.retrieved_chunks or [])
                if isinstance(c, dict) and c.get("source")
            ]
            rows.append(
                {
                    "id": f"trace_{tr.id}",
                    "trace_id": tr.trace_id,
                    "timestamp": tr.created_at,
                    "session_id": tr.session_id,
                    "question": tr.user_query,
                    "answer": tr.response_text,
                    "sources": list(dict.fromkeys(sources)),
                    "latency_ms": tr.latency_ms,
                    "status": tr.status,
                    "feedback_value": fb.value if fb else "",
                    "customer_id": fb.customer_id if fb else "",
                    "feedback_at": (fb.timestamp or fb.created_at) if fb else None,
                }
            )

        # Fallback: pair legacy ChatMessage rows not represented by RAGTraceLog
        msg_qs = ChatMessage.objects.filter(project=project)
        if start_dt:
            msg_qs = msg_qs.filter(created_at__gte=start_dt)
        if end_dt:
            msg_qs = msg_qs.filter(created_at__lte=end_dt)

        messages = list(msg_qs.order_by("session_id", "created_at")[:1000])
        sessions_map: Dict[str, List[ChatMessage]] = {}
        for msg in messages:
            sess = msg.session_id or f"msg_{msg.id}"
            if sess in covered_sessions:
                continue
            sessions_map.setdefault(sess, []).append(msg)

        for sess, msgs in sessions_map.items():
            pending_user: Optional[ChatMessage] = None
            for msg in msgs:
                if msg.message_type == "user":
                    if pending_user is not None:
                        q_norm = pending_user.content.strip().lower()
                        fb = fb_by_conv_query.get((sess, q_norm)) or fb_by_query.get(q_norm)
                        rows.append(
                            {
                                "id": f"msg_{pending_user.id}",
                                "trace_id": "",
                                "timestamp": pending_user.created_at,
                                "session_id": sess,
                                "question": pending_user.content,
                                "answer": "",
                                "sources": [],
                                "latency_ms": None,
                                "status": "SUCCESS",
                                "feedback_value": fb.value if fb else "",
                                "customer_id": fb.customer_id if fb else "",
                                "feedback_at": (fb.timestamp or fb.created_at) if fb else None,
                            }
                        )
                    pending_user = msg
                elif msg.message_type == "assistant":
                    q_text = pending_user.content if pending_user else ""
                    q_norm = q_text.strip().lower()
                    fb = fb_by_conv_query.get((sess, q_norm)) or fb_by_conv.get(sess) or fb_by_query.get(q_norm)
                    sources = [str(s) for s in (msg.context_documents or []) if s]
                    rows.append(
                        {
                            "id": f"msg_{msg.id}",
                            "trace_id": "",
                            "timestamp": pending_user.created_at if pending_user else msg.created_at,
                            "session_id": sess,
                            "question": q_text,
                            "answer": msg.content,
                            "sources": sources,
                            "latency_ms": None,
                            "status": "SUCCESS",
                            "feedback_value": fb.value if fb else "",
                            "customer_id": fb.customer_id if fb else "",
                            "feedback_at": (fb.timestamp or fb.created_at) if fb else None,
                        }
                    )
                    pending_user = None

        # Multi-axis filtering
        clean_search = (search or "").strip().lower()
        filtered: List[Dict[str, Any]] = []
        for row in rows:
            if clean_search:
                if clean_search not in (row["question"] or "").lower() and clean_search not in (row["answer"] or "").lower():
                    continue
            if feedback_filter == "up" and row["feedback_value"] != "up":
                continue
            elif feedback_filter == "down" and row["feedback_value"] != "down":
                continue
            elif feedback_filter == "unrated" and row["feedback_value"] != "":
                continue
            if status_filter == "SUCCESS" and row["status"] != "SUCCESS":
                continue
            elif status_filter == "ERROR" and row["status"] == "SUCCESS":
                continue
            filtered.append(row)

        filtered.sort(key=lambda r: r["timestamp"], reverse=True)
        return filtered

    @staticmethod
    def get_queries_page(
        project: Project,
        preset: str = "all",
        start_str: str = "",
        end_str: str = "",
        search: str = "",
        feedback_filter: str = "all",
        status_filter: str = "all",
        page: int = 1,
        per_page: int = 25,
    ) -> Dict[str, Any]:
        """Return paginated Q&A explorer rows for Monitor Tab 3."""
        filtered = MonitorQueryService._build_filtered_rows(
            project=project,
            preset=preset,
            start_str=start_str,
            end_str=end_str,
            search=search,
            feedback_filter=feedback_filter,
            status_filter=status_filter,
        )
        paginator = Paginator(filtered, per_page)
        page_obj = paginator.get_page(page)
        return {
            "items": list(page_obj.object_list),
            "page_obj": page_obj,
            "total_count": paginator.count,
        }

    @staticmethod
    def export_queries_csv(
        project: Project,
        preset: str = "all",
        start_str: str = "",
        end_str: str = "",
        search: str = "",
        feedback_filter: str = "all",
        status_filter: str = "all",
    ) -> str:
        """Export the active filtered Queries Explorer slice as UTF-8 CSV."""
        filtered = MonitorQueryService._build_filtered_rows(
            project=project,
            preset=preset,
            start_str=start_str,
            end_str=end_str,
            search=search,
            feedback_filter=feedback_filter,
            status_filter=status_filter,
        )
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Timestamp", "Session ID", "Question", "Answer", "Sources", "Latency ms", "Status", "Feedback"])
        for row in filtered:
            writer.writerow(
                [
                    row["timestamp"].isoformat() if row["timestamp"] else "",
                    row["session_id"],
                    row["question"],
                    row["answer"],
                    ", ".join(row["sources"]),
                    row["latency_ms"] if row["latency_ms"] is not None else "",
                    row["status"],
                    row["feedback_value"],
                ]
            )
        return output.getvalue()
