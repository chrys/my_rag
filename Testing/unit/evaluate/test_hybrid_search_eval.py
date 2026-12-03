"""Unit tests for Unified Evaluation Hybrid Search dispatch, snapshots, and run detail UI."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from django.template.loader import render_to_string
from llama_index.core.schema import NodeWithScore, TextNode
from llama_index.core.vector_stores.types import ExactMatchFilter, MetadataFilters

from src.apps.evaluate.unified_services import build_project_config_snapshot, retrieve_project_chunks


def _nws(nid: str, text: str = "sample", score: float = 0.7) -> NodeWithScore:
    return NodeWithScore(node=TextNode(id_=nid, text=text, metadata={"file_name": "manual.pdf"}), score=score)


def test_build_project_config_snapshot_records_hybrid_fields(monkeypatch):
    """Snapshot captures hybrid fields for postgres and sets hybrid_search_enabled=False for non-postgres."""
    common_fields = {
        "llm_model": "gemini/gemini-2.5-flash",
        "response_mode": "compact",
        "use_hyde": False,
        "enable_hybrid_search": True,
        "hybrid_search_alpha": 0.3,
        "hybrid_sparse_top_k": 15,
        "hybrid_text_search_config": "simple",
    }
    pg_proj = SimpleNamespace(storage_type="postgres", **common_fields)
    gfs_proj = SimpleNamespace(storage_type="google", **common_fields)

    monkeypatch.setattr("src.apps.evaluate.unified_services.get_base_project_prompt", lambda p: "sys")
    monkeypatch.setattr("src.apps.evaluate.unified_services.is_decisions_enabled_for_project", lambda p: False)

    pg_snap = build_project_config_snapshot(pg_proj, top_k=5)
    assert pg_snap["hybrid_search_enabled"] is True
    assert pg_snap["hybrid_search_alpha"] == 0.3
    assert pg_snap["hybrid_sparse_top_k"] == 15
    assert pg_snap["hybrid_text_search_config"] == "simple"

    gfs_snap = build_project_config_snapshot(gfs_proj, top_k=5)
    assert gfs_snap["hybrid_search_enabled"] is False


def test_retrieve_project_chunks_uses_retrieve_postgres_nodes_and_fallback(monkeypatch):
    """retrieve_project_chunks passes hybrid store kwargs, invokes retrieve_postgres_nodes, and falls back when dense_hits=0."""
    project = SimpleNamespace(
        project_id="pg_eval_1",
        storage_type="postgres",
        enable_hybrid_search=True,
        hybrid_search_alpha=0.4,
        hybrid_sparse_top_k=12,
        hybrid_text_search_config="english",
    )

    store_calls = []
    monkeypatch.setattr(
        "src.apps.evaluate.unified_services.get_vector_store",
        lambda pid, hybrid_search=None, text_search_config=None: store_calls.append((pid, hybrid_search, text_search_config)) or MagicMock(),
    )
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda **kw: MagicMock())
    monkeypatch.setattr("src.apps.evaluate.unified_services.is_decisions_enabled_for_project", lambda p: True)

    filters = MetadataFilters(filters=[ExactMatchFilter(key="category", value="faq")])
    monkeypatch.setattr(
        "src.apps.decisions.services.build_pre_retrieval_metadata_filters",
        lambda q, project=None: {"metadata_filters": filters},
    )
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections",
        lambda p, q: [],
    )
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks",
        lambda m: [],
    )

    calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        calls.append({"query": query, "filters": filters, "top_k": top_k})
        if filters is not None:
            return [_nws("s_only")], {"dense_hits": 0, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 4.0}
        return [_nws("h1", text="Clause 14.2")], {"dense_hits": 1, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 6.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)

    chunks = retrieve_project_chunks(project, "Clause 14.2", top_k=5)
    assert store_calls == [("pg_eval_1", True, "english")]
    assert len(calls) == 2
    assert calls[0]["filters"] is filters
    assert calls[1]["filters"] is None
    assert chunks[0]["chunk_id"] == "h1"

    # When alpha=0.0 (keyword-only), non-empty sparse hits keep filters without unfiltered fallback
    calls.clear()
    project.hybrid_search_alpha = 0.0
    chunks_sparse = retrieve_project_chunks(project, "Clause 14.2", top_k=5)
    assert len(calls) == 1
    assert calls[0]["filters"] is filters
    assert chunks_sparse[0]["chunk_id"] == "s_only"


def test_evaluate_run_detail_renders_hybrid_badge_and_legacy_snapshots():
    """evaluate_run_detail.html renders Hybrid ON/OFF and safely tolerates legacy snapshots without hybrid keys."""
    base_snapshot = {
        "llm_model": "gemini/gemini-2.5-flash",
        "response_mode": "compact",
        "decisions_enabled": False,
        "top_k": 5,
    }

    def _make_run(run_id: str, **extra_snapshot: object) -> SimpleNamespace:
        return SimpleNamespace(
            id=run_id,
            eval_type="RAG",
            status="COMPLETED",
            error_message="",
            config_snapshot={**base_snapshot, **extra_snapshot},
        )

    run_on = _make_run(
        "11111111-1111-1111-1111-111111111111",
        hybrid_search_enabled=True,
        hybrid_search_alpha=0.4,
        hybrid_sparse_top_k=15,
        hybrid_text_search_config="simple",
    )
    html_on = render_to_string("dashboard/partials/evaluate_run_detail.html", {"run": run_on, "results": []})
    assert "Hybrid:" in html_on and "ON" in html_on and "0.4" in html_on

    run_legacy = _make_run("22222222-2222-2222-2222-222222222222")
    html_legacy = render_to_string("dashboard/partials/evaluate_run_detail.html", {"run": run_legacy, "results": []})
    assert "Hybrid:" in html_legacy and "OFF" in html_legacy

    run_zero_alpha = _make_run(
        "33333333-3333-3333-3333-333333333333",
        hybrid_search_enabled=True,
        hybrid_search_alpha=0.0,
        hybrid_sparse_top_k=10,
        hybrid_text_search_config="english",
    )
    html_zero = render_to_string("dashboard/partials/evaluate_run_detail.html", {"run": run_zero_alpha, "results": []})
    assert "α=0.0" in html_zero
