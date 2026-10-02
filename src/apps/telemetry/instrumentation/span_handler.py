"""
Custom LlamaIndex SpanHandler for tracking hierarchical spans in RAG queries.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import inspect
from pydantic import Field
from llama_index.core.instrumentation.span_handlers import BaseSpanHandler
from llama_index.core.instrumentation.span import SimpleSpan


class LlamaIndexTraceSpanHandler(BaseSpanHandler[SimpleSpan]):
    """
    SpanHandler that intercepts execution spans (QUERY, RETRIEVAL, SYNTHESIS, LLM, TOOL_CALL)
    and serializes them into hierarchical timeline dictionaries for telemetry waterfall charts.
    """

    open_spans: Dict[str, SimpleSpan] = Field(default_factory=dict)
    completed_spans_list: List[Dict[str, Any]] = Field(default_factory=list)

    def new_span(
        self,
        id_: str,
        bound_args: inspect.BoundArguments,
        instance: Optional[Any] = None,
        parent_span_id: Optional[str] = None,
        tags: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Optional[SimpleSpan]:
        span = SimpleSpan(
            id_=id_,
            parent_id=parent_span_id,
        )
        self.open_spans[id_] = span
        return span

    def prepare_to_exit_span(
        self,
        id_: str,
        bound_args: inspect.BoundArguments,
        instance: Optional[Any] = None,
        result: Optional[Any] = None,
        **kwargs: Any,
    ) -> Optional[SimpleSpan]:
        span = self.open_spans.pop(id_, None)
        if span:
            span.end_time = datetime.now() if span.start_time.tzinfo is None else datetime.now(timezone.utc)
            duration_s = (span.end_time - span.start_time).total_seconds()
            duration_ms = max(1, int(duration_s * 1000))

            span_type = self._classify_span(span.id_)
            span_record = {
                "span_id": span.id_,
                "parent_id": span.parent_id,
                "span_type": span_type,
                "start_time": span.start_time.timestamp(),
                "end_time": span.end_time.timestamp(),
                "duration_ms": duration_ms,
                "status": "SUCCESS",
            }
            self.completed_spans_list.append(span_record)
        return span

    def prepare_to_drop_span(
        self,
        id_: str,
        bound_args: inspect.BoundArguments,
        instance: Optional[Any] = None,
        err: Optional[BaseException] = None,
        **kwargs: Any,
    ) -> Optional[SimpleSpan]:
        span = self.open_spans.pop(id_, None)
        if span:
            span.end_time = datetime.now() if span.start_time.tzinfo is None else datetime.now(timezone.utc)
            duration_s = (span.end_time - span.start_time).total_seconds()
            duration_ms = max(1, int(duration_s * 1000))
            span_type = self._classify_span(span.id_)
            span_record = {
                "span_id": span.id_,
                "parent_id": span.parent_id,
                "span_type": span_type,
                "start_time": span.start_time.timestamp(),
                "end_time": span.end_time.timestamp(),
                "duration_ms": duration_ms,
                "status": "ERROR",
                "error": str(err) if err else "Dropped span",
            }
            self.completed_spans_list.append(span_record)
        return span

    def _classify_span(self, span_id: str) -> str:
        lower = span_id.lower()
        if "query" in lower:
            return "QUERY"
        if "retrieve" in lower or "retrieval" in lower or "vector" in lower:
            return "RETRIEVAL"
        if "synthes" in lower:
            return "SYNTHESIS"
        if "llm" in lower or "chat" in lower or "predict" in lower:
            return "LLM"
        if "tool" in lower or "function" in lower:
            return "TOOL_CALL"
        return "AGENT_STEP"

    def pop_completed_spans(self) -> List[Dict[str, Any]]:
        spans = list(self.completed_spans_list)
        self.completed_spans_list.clear()
        return spans
