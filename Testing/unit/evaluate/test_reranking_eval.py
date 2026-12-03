"""Unit tests for Task 5: Unified Evaluation reranking parity, snapshots, and run detail badge."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from django.template.loader import render_to_string
from llama_index.core.schema import NodeWithScore, TextNode
from llama_index.core.vector_stores.types import ExactMatchFilter, MetadataFilters

from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.evaluate.unified_services import build_project_config_snapshot, retrieve_project_chunks


def _nws(nid: str, text: str = "sample", score: float = 0.7) -> NodeWithScore:
    return NodeWithScore(node=TextNode(id_=nid, text=text, metadata={"file_name": "manual.pdf"}), score=score)


def test_build_project_config_snapshot_records_reranking_fields(monkeypatch):
    """Snapshot captures reranking fields for postgres and sets reranking_enabled=False for non-postgres."""
    common_fields = {
        "llm_model": "gemini/gemini-2.5-flash",
        "response_mode": "compact",
        "use_hyde": False,
        "enable_hybrid_search": False,
        "enable_reranking": True,
        "reranker_provider": "litellm",
        "rerank_initial_top_k": 20,
        "rerank_top_n": 4,
        "rerank_min_score": 2.0,
    }
    pg_proj = SimpleNamespace(storage_type="postgres", **common_fields)
    gfs_proj = SimpleNamespace(storage_type="google", **common_fields)

    monkeypatch.setattr("src.apps.evaluate.unified_services.get_base_project_prompt", lambda p: "sys")
    monkeypatch.setattr("src.apps.evaluate.unified_services.is_decisions_enabled_for_project", lambda p: False)

    pg_snap = build_project_config_snapshot(pg_proj, top_k=5)
    assert pg_snap["reranking_enabled"] is True
    assert pg_snap["reranker_provider"] == "litellm"
    assert pg_snap["rerank_initial_top_k"] == 20
    assert pg_snap["rerank_top_n"] == 4
    assert pg_snap["rerank_min_score"] == 2.0

    gfs_snap = build_project_config_snapshot(gfs_proj, top_k=5)
    assert gfs_snap["reranking_enabled"] is False


def test_retrieve_project_chunks_applies_reranking_caps_at_min_top_n_top_k_and_pins_corrections(monkeypatch):
    """retrieve_project_chunks fetches max(initial_top_k, top_k), reranks, caps at min(top_n, top_k), and pins corrections."""
    project = SimpleNamespace(
        project_id="pg_eval_rrk",
        storage_type="postgres",
        enable_hybrid_search=False,
        enable_reranking=True,
        reranker_provider="decisions",
        rerank_initial_top_k=15,
        rerank_top_n=4,
        rerank_min_score=1.5,
        llm_model="gemini/gemini-2.5-flash-lite",
    )

    monkeypatch.setattr("src.apps.evaluate.unified_services.get_vector_store", lambda pid, **kw: MagicMock())
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda **kw: MagicMock())
    monkeypatch.setattr("src.apps.evaluate.unified_services.is_decisions_enabled_for_project", lambda p: True)

    filters = MetadataFilters(filters=[ExactMatchFilter(key="category", value="faq")])
    monkeypatch.setattr(
        "src.apps.decisions.services.build_pre_retrieval_metadata_filters",
        lambda q, project=None: {"metadata_filters": filters},
    )

    retrieve_calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        retrieve_calls.append({"top_k": top_k, "filters": filters})
        if filters is not None:
            return [], {"dense_hits": 0, "sparse_hits": 0, "fused_count": 0, "fallback_to_dense": False, "latency_ms": 1.0}
        return [
            _nws("c0", "Distractor 0", score=0.95),
            _nws("c1", "Exact answer", score=0.70),
            _nws("c2", "Useful support", score=0.80),
            _nws("c3", "Extra context", score=0.75),
        ], {"dense_hits": 4, "sparse_hits": 0, "fused_count": 4, "fallback_to_dense": False, "latency_ms": 2.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections",
        lambda p, q: [{"id": 1}],
    )
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks",
        lambda m: [{"source": "verified_corrections.md", "text": "Pinned answer", "chunk_id": "corr_1", "score": 1.0}],
    )

    class FakeClient:
        def create_decision(self, input_data, questions):
            return DecisionResult(
                answers={
                    "chunk_0": DecisionAnswer(type="score", score=1.0),  # dropped (< 1.5)
                    "chunk_1": DecisionAnswer(type="score", score=4.0),
                    "chunk_2": DecisionAnswer(type="score", score=3.0),
                    "chunk_3": DecisionAnswer(type="score", score=2.5),
                }
            )

    monkeypatch.setattr("src.apps.decisions.reranker.DecisionsAPIClient", lambda **kw: FakeClient())

    # eval top_k=3 < rerank_top_n=4 -> capped to 3 total after pinning verified_corrections
    chunks = retrieve_project_chunks(project, "Exact answer?", top_k=3)
    assert len(retrieve_calls) == 2
    assert retrieve_calls[0]["top_k"] == 15
    assert retrieve_calls[1]["top_k"] == 15
    assert retrieve_calls[1]["filters"] is None
    assert [c["chunk_id"] for c in chunks] == ["corr_1", "c1", "c2"]


def test_retrieve_project_chunks_skips_reranker_when_disabled(monkeypatch):
    """When enable_reranking=False, zero reranker calls are made."""
    project = SimpleNamespace(
        project_id="pg_eval_off",
        storage_type="postgres",
        enable_hybrid_search=False,
        enable_reranking=False,
    )

    monkeypatch.setattr("src.apps.evaluate.unified_services.get_vector_store", lambda pid, **kw: MagicMock())
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda **kw: MagicMock())
    monkeypatch.setattr("src.apps.evaluate.unified_services.is_decisions_enabled_for_project", lambda p: False)
    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.retrieve_postgres_nodes",
        lambda index, query, **kw: ([_nws("d1")], {"dense_hits": 1}),
    )
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections", lambda p, q: [])
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks", lambda m: [])

    rerank_called = []
    monkeypatch.setattr(
        "src.apps.decisions.reranker.rerank_chunks",
        lambda *a, **kw: rerank_called.append(True) or ([], {}),
    )

    chunks = retrieve_project_chunks(project, "Query?", top_k=5)
    assert [c["chunk_id"] for c in chunks] == ["d1"]
    assert rerank_called == []


def test_evaluate_run_detail_renders_rerank_badge_and_legacy_snapshots():
    """evaluate_run_detail.html renders Rerank ON/OFF and safely tolerates legacy snapshots."""
    base_snapshot = {
        "llm_model": "gemini/gemini-2.5-flash",
        "response_mode": "compact",
        "decisions_enabled": False,
        "top_k": 5,
    }

    def _make_run(run_id: str, **extra: object) -> SimpleNamespace:
        return SimpleNamespace(
            id=run_id,
            eval_type="RAG",
            status="COMPLETED",
            error_message="",
            config_snapshot={**base_snapshot, **extra},
        )

    run_on = _make_run(
        "11111111-1111-1111-1111-111111111111",
        reranking_enabled=True,
        reranker_provider="litellm",
        rerank_initial_top_k=20,
        rerank_top_n=4,
        rerank_min_score=2.0,
    )
    html_on = render_to_string("dashboard/partials/evaluate_run_detail.html", {"run": run_on, "results": []})
    assert "Rerank:" in html_on and "ON" in html_on and "litellm" in html_on and "k=20" in html_on and "n=4" in html_on

    run_legacy = _make_run("22222222-2222-2222-2222-222222222222")
    html_legacy = render_to_string("dashboard/partials/evaluate_run_detail.html", {"run": run_legacy, "results": []})
    assert "Rerank:" in html_legacy and "OFF" in html_legacy
