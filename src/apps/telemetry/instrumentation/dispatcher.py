"""
Telemetry dispatcher setup and context manager for instrumenting LlamaIndex and chat views.
"""

from contextlib import contextmanager
import time
import traceback
import uuid
from typing import Any, Dict, Generator, Optional
import llama_index.core.instrumentation as instr

from .span_handler import LlamaIndexTraceSpanHandler
from .event_handler import LlamaIndexTraceEventHandler
from .buffer import enqueue_trace

_span_handler: Optional[LlamaIndexTraceSpanHandler] = None
_event_handler: Optional[LlamaIndexTraceEventHandler] = None
_dispatcher_initialized = False


def setup_telemetry_dispatcher() -> tuple[LlamaIndexTraceSpanHandler, LlamaIndexTraceEventHandler]:
    """
    Registers the custom SpanHandler and EventHandler onto LlamaIndex's root dispatcher.
    Safe to call multiple times (idempotent).
    """
    global _span_handler, _event_handler, _dispatcher_initialized
    if not _dispatcher_initialized:
        dispatcher = instr.get_dispatcher()
        _span_handler = LlamaIndexTraceSpanHandler()
        _event_handler = LlamaIndexTraceEventHandler()
        dispatcher.add_span_handler(_span_handler)
        dispatcher.add_event_handler(_event_handler)
        _dispatcher_initialized = True
    return _span_handler, _event_handler


class TraceContext:
    """Mutable context passed into trace_context blocks."""

    def __init__(self, trace_id: str):
        self.trace_id = trace_id
        self.response_text = ""
        self.status = "SUCCESS"
        self.error_details = ""
        self.turn_count = 1
        self.query_embedding: Optional[list[float]] = None
        self.extra_spans: list[Dict[str, Any]] = []
        self.extra_chunks: list[Dict[str, Any]] = []
        self.extra_tokens: Dict[str, int] = {}


@contextmanager
def trace_context(
    project: Any,
    session_id: str,
    user_query: str,
    trace_id: Optional[str] = None,
    sync: bool = False,
) -> Generator[TraceContext, None, None]:
    """
    Context manager that wraps an execution turn, automatically collecting LlamaIndex spans,
    events, and latency, and enqueuing the finished trace into the background worker.
    """
    span_handler, event_handler = setup_telemetry_dispatcher()
    tid = trace_id or f"trace_{uuid.uuid4().hex[:16]}"
    ctx = TraceContext(trace_id=tid)
    start_time = time.time()

    try:
        yield ctx
    except Exception as exc:
        ctx.status = "ERROR"
        ctx.error_details = traceback.format_exc()
        raise
    finally:
        latency_ms = max(1, int((time.time() - start_time) * 1000))

        # Collect captured spans and payloads
        spans = span_handler.pop_completed_spans()
        if ctx.extra_spans:
            spans.extend(ctx.extra_spans)

        payloads = event_handler.pop_payloads()
        retrieved_chunks = payloads.get("retrieved_chunks", [])
        if ctx.extra_chunks:
            retrieved_chunks.extend(ctx.extra_chunks)

        token_usage = payloads.get("token_usage", {"prompt": 0, "completion": 0, "total": 0})
        if ctx.extra_tokens:
            token_usage["prompt"] += ctx.extra_tokens.get("prompt", 0)
            token_usage["completion"] += ctx.extra_tokens.get("completion", 0)
            token_usage["total"] += ctx.extra_tokens.get("total", token_usage["prompt"] + token_usage["completion"])

        exceptions = payloads.get("exceptions", [])

        if exceptions and ctx.status == "SUCCESS":
            ctx.status = "ERROR"
            if not ctx.error_details:
                ctx.error_details = "; ".join(exceptions)

        trace_payload = {
            "project": project,
            "session_id": session_id or "default_session",
            "trace_id": ctx.trace_id,
            "user_query": user_query,
            "query_embedding": ctx.query_embedding,
            "response_text": ctx.response_text,
            "status": ctx.status,
            "turn_count": ctx.turn_count,
            "total_tokens": token_usage.get("total", 0),
            "prompt_tokens": token_usage.get("prompt", 0),
            "completion_tokens": token_usage.get("completion", 0),
            "latency_ms": latency_ms,
            "error_details": ctx.error_details,
            "spans": spans,
            "retrieved_chunks": retrieved_chunks,
        }

        enqueue_trace(trace_payload, sync=sync)
