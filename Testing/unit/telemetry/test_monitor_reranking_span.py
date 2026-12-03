"""Unit tests for Task 6: Monitor waterfall rendering for RERANKING spans and details."""

from pathlib import Path
from types import SimpleNamespace

from django.template.loader import render_to_string


def test_monitor_inspector_renders_reranking_span_name_and_details():
    """monitor_inspector.html renders RERANKING badge, s.name, s.details, and falls back to s.span_id for legacy spans."""
    rerank_span = {
        "span_id": "dec_rerank_1234",
        "span_type": "RERANKING",
        "name": "retrieval.rerank",
        "start_time": 100.0,
        "end_time": 100.14,
        "duration_ms": 140,
        "status": "APPLIED",
        "details": {
            "provider": "decisions",
            "candidates_in": 15,
            "candidates_out": 5,
            "dropped_below_threshold": 3,
            "top_score": 3.8,
            "latency_ms": 140.0,
            "status": "APPLIED",
        },
    }
    legacy_span = {
        "span_id": "span_legacy_999",
        "span_type": "RETRIEVAL",
        "start_time": 100.0,
        "end_time": 100.05,
        "duration_ms": 50,
        "status": "SUCCESS",
    }
    trace = SimpleNamespace(
        trace_id="trace_abc",
        status="SUCCESS",
        latency_ms=300,
        turn_count=1,
        total_tokens=100,
        prompt_tokens=60,
        completion_tokens=40,
        session_id="sess_123456",
        user_query="Cancellation fee?",
        response_text="10%",
        error_details="",
    )

    html = render_to_string(
        "dashboard/partials/monitor_inspector.html",
        {
            "trace": trace,
            "spans": [rerank_span, legacy_span],
            "retrieved_chunks": [],
        },
    )

    assert "type-reranking" in html
    assert "bar-reranking" in html
    assert "retrieval.rerank" in html
    assert "provider" in html
    assert "candidates_in" in html
    assert "15" in html
    assert "span_legacy_999" in html


def test_monitor_waterfall_css_defines_reranking_classes():
    """static/css/monitor_waterfall.css defines .type-reranking and .bar-reranking."""
    css_path = Path(__file__).resolve().parents[3] / "static" / "css" / "monitor_waterfall.css"
    css_text = css_path.read_text(encoding="utf-8")
    assert ".type-reranking" in css_text
    assert ".bar-reranking" in css_text
