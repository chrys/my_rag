"""
Non-blocking asynchronous trace buffer and background persistence worker.
"""

import logging
import queue
import threading
from typing import Any, Dict
from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger(__name__)

MAX_STRING_BYTES = 100 * 1024  # 100 KB per field safeguard
_trace_queue: queue.Queue = queue.Queue(maxsize=5000)
_worker_thread: threading.Thread | None = None
_worker_lock = threading.Lock()


def _sanitize_data(data: Any) -> Any:
    """
    Recursively sanitize trace payloads to prevent oversized payloads or unhandled types.
    """
    if isinstance(data, str):
        if len(data) > MAX_STRING_BYTES:
            return data[:MAX_STRING_BYTES] + "... [TRUNCATED]"
        return data
    elif isinstance(data, dict):
        return {str(k): _sanitize_data(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_sanitize_data(item) for item in data]
    return data


def persist_trace_record(sanitized: Dict[str, Any]):
    """
    Directly writes a sanitized trace payload to RAGTraceLog.
    """
    from src.apps.telemetry.models import RAGTraceLog
    from src.apps.projects.models import Project

    proj = sanitized["project"]
    if isinstance(proj, str):
        proj = Project.objects.filter(project_id=proj).first()
        if not proj:
            logger.warning("Project with id %s not found for trace persistence", sanitized["project"])
            return None

    close_old_connections()
    return RAGTraceLog.objects.create(
        project=proj,
        session_id=sanitized.get("session_id", "default_session"),
        trace_id=sanitized["trace_id"],
        user_query=sanitized.get("user_query", ""),
        query_embedding=sanitized.get("query_embedding"),
        response_text=sanitized.get("response_text", ""),
        status=sanitized.get("status", "SUCCESS"),
        turn_count=sanitized.get("turn_count", 1),
        total_tokens=sanitized.get("total_tokens", 0),
        prompt_tokens=sanitized.get("prompt_tokens", 0),
        completion_tokens=sanitized.get("completion_tokens", 0),
        latency_ms=sanitized.get("latency_ms", 0),
        error_details=sanitized.get("error_details", ""),
        spans=sanitized.get("spans", []),
        retrieved_chunks=sanitized.get("retrieved_chunks", []),
    )


def _process_queue_worker():
    """
    Background worker loop pulling completed traces and writing them to the database.
    """
    while True:
        try:
            item = _trace_queue.get()
            if item is None:
                # Sentinel shutdown signal
                break

            try:
                sanitized = _sanitize_data(item)
                persist_trace_record(sanitized)
            except Exception as e:
                logger.warning("Failed to persist RAGTraceLog: %s", e)
            finally:
                _trace_queue.task_done()
        except Exception as e:
            logger.error("Error in trace persistence worker loop: %s", e)


def _ensure_worker_running():
    global _worker_thread
    with _worker_lock:
        if _worker_thread is None or not _worker_thread.is_alive():
            _worker_thread = threading.Thread(
                target=_process_queue_worker,
                name="RAGTracePersistenceWorker",
                daemon=True,
            )
            _worker_thread.start()


def enqueue_trace(payload: Dict[str, Any], sync: bool = False) -> bool:
    """
    Enqueue trace bundle for non-blocking asynchronous database insertion.
    If sync=True or settings.TELEMETRY_SYNC_WRITES is True, writes immediately in-thread
    (useful for testing and transactional environments).
    """
    if sync or getattr(settings, "TELEMETRY_SYNC_WRITES", False):
        try:
            sanitized = _sanitize_data(payload)
            persist_trace_record(sanitized)
            return True
        except Exception as e:
            logger.warning("Failed to synchronously persist RAGTraceLog: %s", e)
            return False

    _ensure_worker_running()
    try:
        _trace_queue.put_nowait(payload)
        return True
    except queue.Full:
        logger.warning("RAG trace queue is saturated; dropping trace %s", payload.get("trace_id"))
        return False


def flush_trace_queue(timeout: float = 2.0):
    """
    Synchronously wait for all queued traces to be processed.
    """
    try:
        _trace_queue.join()
    except Exception:
        pass
