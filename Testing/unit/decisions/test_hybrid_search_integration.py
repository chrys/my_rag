"""Unit tests for Decisions & Chat PostgreSQL Hybrid Search integration."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from llama_index.core.base.response.schema import Response
from llama_index.core.schema import NodeWithScore, TextNode
from llama_index.core.vector_stores.types import ExactMatchFilter, MetadataFilters

from src.apps.decisions.services import execute_postgres_rag_with_decisions


def _make_node(nid: str, text: str = "Clause 14.2 content", score: float = 0.85) -> NodeWithScore:
    return NodeWithScore(node=TextNode(id_=nid, text=text, metadata={"source": "terms.pdf"}), score=score)


def _make_project(**overrides: object) -> SimpleNamespace:
    """Build a Postgres Project stub with sensible defaults."""
    attrs: dict[str, object] = {
        "storage_type": "postgres",
        "enable_hybrid_search": False,
        "hybrid_text_search_config": "english",
        "llm_model": "gemini/gemini-2.5-flash-lite",
        "disable_thinking": False,
        "response_mode": "compact",
        "use_hyde": False,
    }
    attrs.update(overrides)
    return SimpleNamespace(**attrs)


def test_execute_postgres_rag_disabled_keeps_query_engine_path(monkeypatch):
    """When enable_hybrid_search=False, existing _build_query_engine flow runs untouched."""
    project = _make_project(project_id="pg_dec_off")

    store_calls = []
    monkeypatch.setattr(
        "src.apps.documents.services.get_vector_store",
        lambda sid, hybrid_search=None, text_search_config=None: store_calls.append((sid, hybrid_search, text_search_config)) or MagicMock(),
    )
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda vs, embed_model=None: MagicMock())
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections", lambda p, q: [])
    monkeypatch.setattr("src.apps.decisions.services._resolve_config", lambda project=None: SimpleNamespace(is_enabled=False))

    fake_resp = Response(response="Dense answer", source_nodes=[_make_node("d1")])
    fake_engine = MagicMock()
    fake_engine.query.return_value = fake_resp
    monkeypatch.setattr("src.apps.decisions.services._build_query_engine", lambda idx, llm, mode, filters: fake_engine)

    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_dec_off",
        query="What is payment terms?",
        effective_query="What is payment terms?",
        effective_system_prompt="Be concise.",
    )

    assert store_calls == [("pg_dec_off", None, None)]
    assert res["bot_response"] == "Dense answer"
    assert res["response"] is fake_resp
    assert not any(s.get("name") == "retrieval.hybrid_search" for s in res["decision_spans"])


def test_execute_postgres_rag_hybrid_hyde_isolation_synthesis_fallback_crag_and_span(monkeypatch):
    """When enable_hybrid_search=True: isolates sparse query, falls back when dense_hits=0, runs CRAG hybrid, preserves response_mode & span."""
    project = _make_project(
        project_id="pg_dec_on",
        enable_hybrid_search=True,
        hybrid_search_alpha=0.5,
        hybrid_sparse_top_k=10,
        response_mode="refine",
        use_hyde=True,
    )

    monkeypatch.setattr("src.apps.documents.services.get_vector_store", lambda sid, **kw: MagicMock())
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda vs, embed_model=None: MagicMock())
    monkeypatch.setattr(
        "src.apps.chat.services.generate_adaptive_hyde_passage",
        lambda q, **kw: "Hypothetical passage about Clause 14.2.",
    )
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections",
        lambda p, q: [{"id": 1}],
    )
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks",
        lambda matched: [{"source": "verified_corrections.md", "text": "Corrected Clause 14.2", "score": 1.0}],
    )
    monkeypatch.setattr(
        "src.apps.chat.llm_router.generate_llm_response",
        lambda **kw: "Verified hybrid answer",
    )
    monkeypatch.setattr(
        "src.apps.decisions.services._resolve_config",
        lambda project=None: SimpleNamespace(is_enabled=True, enable_crag_gate=True, enable_groundedness_check=False),
    )

    retrieve_calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        retrieve_calls.append({"query": query, "dense_query": dense_query, "filters": filters, "top_k": top_k})
        if filters is not None:
            # 0 dense hits with 1 sparse hit must still trigger unfiltered fallback
            return [_make_node("s_only")], {"dense_hits": 0, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 5.0}
        return [_make_node("h1")], {"dense_hits": 1, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 8.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)

    synth_calls = []

    class FakeSynthesizer:
        def synthesize(self, query_str, nodes=None):
            synth_calls.append((query_str, nodes))
            return Response(response="Synthesized hybrid reply", source_nodes=nodes or [])

    def _fake_get_synthesizer(llm=None, response_mode="compact"):
        synth_calls.append(("mode", response_mode))
        return FakeSynthesizer()

    monkeypatch.setattr("llama_index.core.response_synthesizers.get_response_synthesizer", _fake_get_synthesizer)

    def _fake_crag(*, query, chunks, retrieve_fn, **kw):
        broadened = retrieve_fn("Clause 14.2 rewritten")
        return {
            "span": {"name": "decisions.crag_sufficiency_gate", "status": "PASSED"},
            "rewritten": False,
            "chunks": broadened,
        }

    monkeypatch.setattr("src.apps.decisions.services.run_corrective_rag_loop", _fake_crag)

    filters = MetadataFilters(filters=[ExactMatchFilter(key="category", value="legal")])
    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_dec_on",
        query="Clause 14.2",
        effective_query="Clause 14.2 expanded",
        effective_system_prompt="SECRET_SYSTEM_PROMPT",
        gate_result={"metadata_filters": filters},
    )

    # 3 calls: filtered (dense_hits=0) -> unfiltered fallback -> CRAG broadened
    assert len(retrieve_calls) == 3
    assert retrieve_calls[0]["query"] == "Clause 14.2"
    assert "SECRET_SYSTEM_PROMPT" not in retrieve_calls[0]["query"]
    assert "Hypothetical passage" not in retrieve_calls[0]["query"]
    assert "Hypothetical passage" in retrieve_calls[0]["dense_query"]
    assert retrieve_calls[0]["filters"] is filters
    assert retrieve_calls[1]["filters"] is None
    assert retrieve_calls[2]["query"] == "Clause 14.2 rewritten"
    assert synth_calls == []
    assert isinstance(res["response"], Response)
    assert res["bot_response"] == "Verified hybrid answer"
    assert res["retrieved_chunks"][0]["source"] == "verified_corrections.md"
    hybrid_spans = [s for s in res["decision_spans"] if s.get("name") == "retrieval.hybrid_search"]
    assert len(hybrid_spans) == 3


def test_execute_postgres_rag_alpha_zero_preserves_metadata_filters(monkeypatch):
    """When alpha=0.0 (keyword-only), non-empty sparse hits with dense_hits=0 keep metadata filters."""
    project = _make_project(
        project_id="pg_dec_sparse_only",
        enable_hybrid_search=True,
        hybrid_search_alpha=0.0,
        hybrid_sparse_top_k=10,
    )

    monkeypatch.setattr("src.apps.documents.services.get_vector_store", lambda sid, **kw: MagicMock())
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda vs, embed_model=None: MagicMock())
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections", lambda p, q: [])
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks", lambda m: [])
    monkeypatch.setattr(
        "src.apps.decisions.services._resolve_config",
        lambda project=None: SimpleNamespace(is_enabled=False, enable_crag_gate=False, enable_groundedness_check=False),
    )

    retrieve_calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        retrieve_calls.append({"filters": filters})
        return [_make_node("s1")], {"dense_hits": 0, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 3.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)

    class _FakeSynth:
        def synthesize(self, query_str, nodes=None):
            return Response(response="Sparse filtered answer", source_nodes=nodes or [])

    monkeypatch.setattr("llama_index.core.response_synthesizers.get_response_synthesizer", lambda **kw: _FakeSynth())

    filters = MetadataFilters(filters=[ExactMatchFilter(key="category", value="legal")])
    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_dec_sparse_only",
        query="Clause 14.2",
        effective_query="Clause 14.2",
        effective_system_prompt="Be concise.",
        gate_result={"metadata_filters": filters},
    )

    assert len(retrieve_calls) == 1
    assert retrieve_calls[0]["filters"] is filters
    assert res["bot_response"] == "Sparse filtered answer"


def test_execute_postgres_rag_hybrid_preserves_response_mode_without_pinned_chunks(monkeypatch):
    """When enable_hybrid_search=True and no pinned chunks exist, get_response_synthesizer uses project.response_mode."""
    project = _make_project(
        project_id="pg_dec_mode",
        enable_hybrid_search=True,
        response_mode="refine",
    )

    monkeypatch.setattr("src.apps.documents.services.get_vector_store", lambda sid, **kw: MagicMock())
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda vs, embed_model=None: MagicMock())
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections", lambda p, q: [])
    monkeypatch.setattr("src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks", lambda m: [])
    monkeypatch.setattr(
        "src.apps.decisions.services._resolve_config",
        lambda project=None: SimpleNamespace(is_enabled=False, enable_crag_gate=False, enable_groundedness_check=False),
    )
    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.retrieve_postgres_nodes",
        lambda index, query, **kw: ([_make_node("h1")], {"dense_hits": 1, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 5.0}),
    )

    synth_calls = []

    class FakeSynthesizer:
        def synthesize(self, query_str, nodes=None):
            synth_calls.append((query_str, nodes))
            return Response(response="Synthesized hybrid reply", source_nodes=nodes or [])

    def _fake_get_synthesizer(llm=None, response_mode="compact"):
        synth_calls.append(("mode", response_mode))
        return FakeSynthesizer()

    monkeypatch.setattr("llama_index.core.response_synthesizers.get_response_synthesizer", _fake_get_synthesizer)

    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_dec_mode",
        query="Clause 14.2",
        effective_query="Clause 14.2",
        effective_system_prompt="Be concise.",
    )

    assert ("mode", "refine") in synth_calls
    assert res["bot_response"] == "Synthesized hybrid reply"
