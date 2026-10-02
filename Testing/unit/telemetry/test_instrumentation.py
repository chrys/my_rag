"""
Unit tests for LlamaIndex SpanHandler and EventHandler instrumentation.
"""

import time
import pytest
from unittest.mock import MagicMock
from src.apps.telemetry.instrumentation.span_handler import LlamaIndexTraceSpanHandler
from src.apps.telemetry.instrumentation.event_handler import LlamaIndexTraceEventHandler


class TestSpanHandler:
    """Test suite for LlamaIndexTraceSpanHandler."""

    def test_span_lifecycle(self):
        handler = LlamaIndexTraceSpanHandler()
        mock_bound_args = MagicMock()

        # 1. Start root query span
        span1 = handler.new_span("query_root_001", mock_bound_args)
        assert span1 is not None
        assert "query_root_001" in handler.open_spans

        # 2. Start child retrieval span
        span2 = handler.new_span("retrieval_vector_001", mock_bound_args, parent_span_id="query_root_001")
        assert span2.parent_id == "query_root_001"

        time.sleep(0.01)  # 10ms

        # 3. Exit retrieval span
        handler.prepare_to_exit_span("retrieval_vector_001", mock_bound_args)
        assert "retrieval_vector_001" not in handler.open_spans

        # 4. Exit root query span
        handler.prepare_to_exit_span("query_root_001", mock_bound_args)

        completed = handler.pop_completed_spans()
        assert len(completed) == 2

        # Check retrieval span classification and duration
        ret_span = next(s for s in completed if s["span_id"] == "retrieval_vector_001")
        assert ret_span["span_type"] == "RETRIEVAL"
        assert ret_span["parent_id"] == "query_root_001"
        assert ret_span["duration_ms"] >= 5
        assert ret_span["status"] == "SUCCESS"

        # Check root query span
        query_span = next(s for s in completed if s["span_id"] == "query_root_001")
        assert query_span["span_type"] == "QUERY"
        assert query_span["parent_id"] is None

    def test_span_drop_on_error(self):
        handler = LlamaIndexTraceSpanHandler()
        mock_bound_args = MagicMock()

        handler.new_span("tool_search_001", mock_bound_args)
        handler.prepare_to_drop_span(
            "tool_search_001",
            mock_bound_args,
            err=RuntimeError("Search API 500 error"),
        )

        completed = handler.pop_completed_spans()
        assert len(completed) == 1
        assert completed[0]["status"] == "ERROR"
        assert completed[0]["span_type"] == "TOOL_CALL"
        assert "Search API 500 error" in completed[0]["error"]


class TestEventHandler:
    """Test suite for LlamaIndexTraceEventHandler."""

    def test_retrieval_event_handling(self):
        handler = LlamaIndexTraceEventHandler()

        mock_node = MagicMock()
        mock_node.id_ = "node_chunk_42"
        mock_node.get_content.return_value = "Refunds can be requested within 30 days of purchase."
        mock_node.metadata = {"file_name": "refund_policy.md"}

        mock_node_with_score = MagicMock()
        mock_node_with_score.node = mock_node
        mock_node_with_score.score = 0.9234

        mock_event = MagicMock()
        mock_event.class_name.return_value = "RetrievalEndEvent"
        mock_event.nodes = [mock_node_with_score]

        handler.handle(mock_event)

        payloads = handler.pop_payloads()
        chunks = payloads["retrieved_chunks"]
        assert len(chunks) == 1
        assert chunks[0]["doc_id"] == "node_chunk_42"
        assert chunks[0]["source"] == "refund_policy.md"
        assert chunks[0]["score"] == 0.9234
        assert "Refunds can be requested" in chunks[0]["text"]

    def test_llm_event_token_usage(self):
        handler = LlamaIndexTraceEventHandler()

        mock_event = MagicMock()
        mock_event.class_name.return_value = "LLMChatEndEvent"
        mock_response = MagicMock()
        mock_response.raw = {
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 45,
            }
        }
        mock_event.response = mock_response

        handler.handle(mock_event)
        payloads = handler.pop_payloads()
        assert payloads["token_usage"]["prompt"] == 120
        assert payloads["token_usage"]["completion"] == 45
        assert payloads["token_usage"]["total"] == 165


@pytest.mark.django_db(transaction=True)
class TestAsyncBufferAndDispatcher:
    """Test suite for trace buffer and trace_context manager."""

    def test_buffer_persistence(self):
        from src.apps.projects.models import Project
        from src.apps.telemetry.models import RAGTraceLog
        from src.apps.telemetry.instrumentation.buffer import enqueue_trace

        project = Project.objects.create(
            project_id="test_buffer_proj",
            display_name="Buffer Test Project",
            storage_type="local",
        )

        success = enqueue_trace({
            "project": project,
            "session_id": "session_async_1",
            "trace_id": "trace_async_999",
            "user_query": "Testing async buffer",
            "response_text": "Response from buffer",
            "status": "SUCCESS",
            "latency_ms": 120,
        }, sync=True)
        assert success is True

        trace = RAGTraceLog.objects.filter(trace_id="trace_async_999").first()
        assert trace is not None
        assert trace.project == project
        assert trace.latency_ms == 120

    def test_trace_context_manager(self, monkeypatch):
        from src.apps.projects.models import Project
        from src.apps.telemetry.models import RAGTraceLog
        from src.apps.telemetry.instrumentation.dispatcher import trace_context

        # Enable TELEMETRY_SYNC_WRITES for deterministic test assertions
        from django.conf import settings
        monkeypatch.setattr(settings, "TELEMETRY_SYNC_WRITES", True, raising=False)

        project = Project.objects.create(
            project_id="test_context_proj",
            display_name="Context Test Project",
            storage_type="local",
        )

        with trace_context(project, "session_ctx_1", "What is RAG?") as ctx:
            ctx.response_text = "RAG stands for Retrieval-Augmented Generation."
            ctx.turn_count = 1

        trace = RAGTraceLog.objects.filter(session_id="session_ctx_1").first()
        assert trace is not None
        assert trace.response_text == "RAG stands for Retrieval-Augmented Generation."
        assert trace.status == "SUCCESS"
        assert trace.latency_ms > 0

    def test_payload_sanitization(self):
        from src.apps.telemetry.instrumentation.buffer import _sanitize_data, MAX_STRING_BYTES

        giant_string = "A" * (MAX_STRING_BYTES + 500)
        data = {
            "query": "normal query",
            "giant_payload": giant_string,
            "nested": {
                "inner_giant": giant_string,
            },
            "array": [giant_string, 123, True],
        }

        sanitized = _sanitize_data(data)
        assert sanitized["query"] == "normal query"
        assert sanitized["giant_payload"].endswith("... [TRUNCATED]")
        assert len(sanitized["giant_payload"]) < len(giant_string)
        assert sanitized["nested"]["inner_giant"].endswith("... [TRUNCATED]")
        assert sanitized["array"][0].endswith("... [TRUNCATED]")
        assert sanitized["array"][1] == 123

    def test_trace_context_exception_handling(self, monkeypatch):
        from src.apps.projects.models import Project
        from src.apps.telemetry.models import RAGTraceLog
        from src.apps.telemetry.instrumentation.dispatcher import trace_context
        from django.conf import settings

        monkeypatch.setattr(settings, "TELEMETRY_SYNC_WRITES", True, raising=False)

        project = Project.objects.create(
            project_id="test_error_proj",
            display_name="Error Test Project",
            storage_type="local",
        )

        with pytest.raises(ZeroDivisionError):
            with trace_context(project, "session_err_1", "Divide by zero") as ctx:
                _ = 1 / 0

        trace = RAGTraceLog.objects.filter(session_id="session_err_1").first()
        assert trace is not None
        assert trace.status == "ERROR"
        assert "ZeroDivisionError" in trace.error_details

