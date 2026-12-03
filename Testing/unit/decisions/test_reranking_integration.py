"""Unit tests for Task 4: Post-Retrieval Reranking integration, pre-synthesis CRAG, and RERANKING spans."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from llama_index.core.base.response.schema import Response
from llama_index.core.schema import NodeWithScore, TextNode
from llama_index.core.vector_stores.types import ExactMatchFilter, MetadataFilters

from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.decisions.services import execute_postgres_rag_with_decisions


def _make_node(nid: str, text: str, score: float = 0.80, source: str = "terms.pdf") -> NodeWithScore:
    return NodeWithScore(node=TextNode(id_=nid, text=text, metadata={"source": source}), score=score)


def _make_project(**overrides: object) -> SimpleNamespace:
    attrs: dict[str, object] = {
        "project_id": "pg_rrk_test",
        "storage_type": "postgres",
        "enable_hybrid_search": False,
        "hybrid_search_alpha": 0.5,
        "hybrid_sparse_top_k": 10,
        "hybrid_text_search_config": "english",
        "enable_reranking": True,
        "reranker_provider": "decisions",
        "rerank_initial_top_k": 15,
        "rerank_top_n": 3,
        "rerank_min_score": 1.5,
        "llm_model": "gemini/gemini-2.5-flash-lite",
        "disable_thinking": False,
        "response_mode": "compact",
        "use_hyde": False,
    }
    attrs.update(overrides)
    return SimpleNamespace(**attrs)


def _patch_common(monkeypatch, *, corrections=None, decision_cfg=None):
    monkeypatch.setattr("src.apps.documents.services.get_vector_store", lambda sid, **kw: MagicMock())
    monkeypatch.setattr("llama_index.embeddings.google.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_vector_store", lambda vs, embed_model=None: MagicMock())
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.get_matching_verified_corrections",
        lambda p, q: corrections or [],
    )
    monkeypatch.setattr(
        "src.apps.evaluate.feedback_triage_services.build_verified_correction_chunks",
        lambda matched: (
            [{"source": "verified_corrections.md", "text": "Authoritative verified override", "score": 1.0}]
            if matched
            else []
        ),
    )
    cfg = decision_cfg or SimpleNamespace(
        is_enabled=False,
        enable_crag_gate=False,
        enable_groundedness_check=False,
        enable_crag_web_fallback=False,
        crag_sufficiency_threshold=0.70,
    )
    monkeypatch.setattr("src.apps.decisions.services._resolve_config", lambda config=None, project=None: config or cfg)


def test_matrix_off_on_dense_reranking_scores_raw_query_even_with_hyde(monkeypatch):
    """OFF/ON: dense retrieve_postgres_nodes uses rerank_initial_top_k, reranker sees clean raw query, emits RERANKING span."""
    project = _make_project(
        enable_hybrid_search=False,
        enable_reranking=True,
        use_hyde=True,
        response_mode="tree_summarize",
        rerank_initial_top_k=12,
        rerank_top_n=2,
    )
    _patch_common(monkeypatch)
    monkeypatch.setattr(
        "src.apps.chat.services.generate_adaptive_hyde_passage",
        lambda q, **kw: "HyDE hypothetical text.",
    )

    retrieve_calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        retrieve_calls.append({"query": query, "dense_query": dense_query, "top_k": top_k, "enabled": config.enabled})
        return [
            _make_node("c0", "Venue cancellation", score=0.92),
            _make_node("c1", "Client cancellation exact clause", score=0.68),
            _make_node("c2", "Parking info", score=0.85),
        ], {"dense_hits": 3, "sparse_hits": 0, "fused_count": 3, "fallback_to_dense": False, "latency_ms": 4.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)

    rerank_inputs = []

    class FakeClient:
        def create_decision(self, input_data, questions):
            rerank_inputs.append(input_data)
            return DecisionResult(
                answers={
                    "chunk_0": DecisionAnswer(type="score", score=1.0),
                    "chunk_1": DecisionAnswer(type="score", score=4.0),
                    "chunk_2": DecisionAnswer(type="score", score=2.0),
                },
                latency_ms=42,
            )

    synth_calls = []

    class FakeSynth:
        def synthesize(self, query_str, nodes=None):
            synth_calls.append((query_str, [n.node.node_id for n in (nodes or [])]))
            return Response(response="Client cancellation policy applies.", source_nodes=nodes or [])

    monkeypatch.setattr(
        "llama_index.core.response_synthesizers.get_response_synthesizer",
        lambda llm=None, response_mode="compact": synth_calls.append(("mode", response_mode)) or FakeSynth(),
    )

    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_rrk_test",
        query="Client cancellation fee?",
        effective_query="Client cancellation fee?",
        effective_system_prompt="Secret System Guardrail",
        client=FakeClient(),
    )

    assert len(retrieve_calls) == 1
    assert retrieve_calls[0]["top_k"] == 12
    assert retrieve_calls[0]["enabled"] is False
    assert "HyDE hypothetical text." in retrieve_calls[0]["dense_query"]

    assert len(rerank_inputs) == 1
    assert "[USER_QUERY]\nClient cancellation fee?" in rerank_inputs[0]
    assert "Secret System Guardrail" not in rerank_inputs[0]
    assert "HyDE hypothetical text." not in rerank_inputs[0]

    assert synth_calls[0] == ("mode", "tree_summarize")
    assert synth_calls[1][1] == ["c1", "c2"]
    assert res["bot_response"] == "Client cancellation policy applies."

    rerank_spans = [s for s in res["decision_spans"] if s.get("span_type") == "RERANKING"]
    assert len(rerank_spans) == 1
    assert rerank_spans[0]["name"] == "retrieval.rerank"
    assert rerank_spans[0]["status"] == "APPLIED"
    assert rerank_spans[0]["details"]["candidates_in"] == 3
    assert rerank_spans[0]["details"]["candidates_out"] == 2
    assert rerank_spans[0]["details"]["dropped_below_threshold"] == 1


def test_matrix_on_on_hybrid_and_reranking_with_unfiltered_fallback(monkeypatch):
    """ON/ON: runs hybrid retrieval with 2.3 fallback, reranks, and emits both hybrid and RERANKING spans."""
    project = _make_project(enable_hybrid_search=True, enable_reranking=True, rerank_initial_top_k=10, rerank_top_n=2)
    _patch_common(monkeypatch)

    filters = MetadataFilters(filters=[ExactMatchFilter(key="document_category", value="policy")])
    retrieve_calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        retrieve_calls.append({"filters": filters, "top_k": top_k, "enabled": config.enabled})
        if filters is not None:
            return [_make_node("s_only", "Sparse only")], {"dense_hits": 0, "sparse_hits": 1, "fused_count": 1, "fallback_to_dense": False, "latency_ms": 3.0}
        return [
            _make_node("h0", "Distractor", score=0.9),
            _make_node("h1", "Exact Clause", score=0.7),
        ], {"dense_hits": 2, "sparse_hits": 1, "fused_count": 2, "fallback_to_dense": False, "latency_ms": 5.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)

    class FakeClient:
        def create_decision(self, input_data, questions):
            return DecisionResult(
                answers={
                    "chunk_0": DecisionAnswer(type="score", score=1.0),
                    "chunk_1": DecisionAnswer(type="score", score=3.8),
                }
            )

    class FakeSynth:
        def synthesize(self, query_str, nodes=None):
            return Response(response="Hybrid reranked answer", source_nodes=nodes or [])

    monkeypatch.setattr("llama_index.core.response_synthesizers.get_response_synthesizer", lambda **kw: FakeSynth())

    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_rrk_test",
        query="Exact Clause",
        effective_query="Exact Clause",
        effective_system_prompt="System",
        gate_result={"metadata_filters": filters},
        client=FakeClient(),
    )

    assert len(retrieve_calls) == 2
    assert retrieve_calls[0]["filters"] is filters
    assert retrieve_calls[1]["filters"] is None
    assert retrieve_calls[1]["top_k"] == 10
    assert [c["text"] for c in res["retrieved_chunks"]] == ["Exact Clause"]
    assert any(s.get("name") == "retrieval.hybrid_search" for s in res["decision_spans"])
    assert any(s.get("name") == "retrieval.rerank" and s.get("span_type") == "RERANKING" for s in res["decision_spans"])


def test_pre_synthesis_crag_reranks_merged_pool_and_synthesizes_once(monkeypatch):
    """When reranking=ON and CRAG rewrites, CRAG runs before synthesis, reranks merged pool, and synthesizes once."""
    cfg = SimpleNamespace(
        is_enabled=True,
        enable_crag_gate=True,
        enable_groundedness_check=False,
        enable_crag_web_fallback=False,
        crag_sufficiency_threshold=0.70,
    )
    project = _make_project(enable_reranking=True, rerank_initial_top_k=10, rerank_top_n=2, rerank_min_score=1.5)
    _patch_common(monkeypatch, decision_cfg=cfg)

    retrieve_calls = []

    def _fake_retrieve(index, query, *, dense_query=None, top_k=5, filters=None, config=None, project=None):
        retrieve_calls.append({"query": query, "top_k": top_k})
        if len(retrieve_calls) == 1:
            return [
                _make_node("init0", "Initial weak chunk A", score=0.8),
                _make_node("init1", "Initial weak chunk B", score=0.7),
            ], {"dense_hits": 2, "sparse_hits": 0, "fused_count": 2, "fallback_to_dense": False, "latency_ms": 3.0}
        return [
            _make_node("crag0", "Rescued exact SLA is 15 minutes", score=0.65),
            _make_node("crag1", "Extra distractor", score=0.9),
        ], {"dense_hits": 2, "sparse_hits": 0, "fused_count": 2, "fallback_to_dense": False, "latency_ms": 4.0}

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _fake_retrieve)
    monkeypatch.setattr(
        "src.apps.decisions.services._default_rewrite_query",
        lambda q, **kw: "Sev-1 SLA response time minutes",
    )

    class FakeClient:
        def __init__(self):
            self.calls = []

        def create_decision(self, input_data, questions):
            self.calls.append((input_data, set(questions.keys())))
            # Call 1: initial rerank (2 chunks) -> init0=2.0, init1=1.8
            if len(self.calls) == 1:
                return DecisionResult(
                    answers={
                        "chunk_0": DecisionAnswer(type="score", score=2.0),
                        "chunk_1": DecisionAnswer(type="score", score=1.8),
                    }
                )
            # Call 2: CRAG initial sufficiency -> 0.30 (insufficient)
            if len(self.calls) == 2:
                return DecisionResult(answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.30, confidence=0.7)})
            # Call 3: merged-pool rerank against raw original query -> rescued crag0 scores 4.0!
            if len(self.calls) == 3:
                assert "[USER_QUERY]\nWhat is Sev-1 SLA?" in input_data
                return DecisionResult(
                    answers={
                        "chunk_0": DecisionAnswer(type="score", score=1.6),
                        "chunk_1": DecisionAnswer(type="score", score=1.0),
                        "chunk_2": DecisionAnswer(type="score", score=4.0),  # crag0
                        "chunk_3": DecisionAnswer(type="score", score=0.5),
                    }
                )
            # Call 4: CRAG post-merge sufficiency -> 0.95 (sufficient)
            return DecisionResult(answers={"is_sufficient": DecisionAnswer(type="noul", noul=0.95, confidence=0.95)})

    client = FakeClient()
    synth_count = []

    class FakeSynth:
        def synthesize(self, query_str, nodes=None):
            synth_count.append([n.node.get_content() for n in (nodes or [])])
            return Response(response="SLA is 15 minutes.", source_nodes=nodes or [])

    monkeypatch.setattr("llama_index.core.response_synthesizers.get_response_synthesizer", lambda **kw: FakeSynth())

    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_rrk_test",
        query="What is Sev-1 SLA?",
        effective_query="What is Sev-1 SLA?",
        effective_system_prompt="System",
        client=client,
    )

    assert len(synth_count) == 1  # Synthesized ONLY ONCE after CRAG!
    assert synth_count[0][0] == "Rescued exact SLA is 15 minutes"
    assert res["bot_response"] == "SLA is 15 minutes."
    assert len([s for s in res["decision_spans"] if s.get("span_type") == "RERANKING"]) == 2


def test_verified_corrections_pinned_outside_reranking_and_fail_open_synthesis(monkeypatch):
    """verified_corrections.md stays pinned outside reranking; reranker FAIL_OPEN still synthesizes top_n."""
    project = _make_project(enable_reranking=True, rerank_top_n=2)
    _patch_common(monkeypatch, corrections=[{"id": 1}])

    monkeypatch.setattr(
        "src.apps.documents.hybrid_search.retrieve_postgres_nodes",
        lambda index, query, **kw: (
            [
                _make_node("v0", "Doc chunk 0", score=0.95),
                _make_node("v1", "Doc chunk 1", score=0.85),
                _make_node("v2", "Doc chunk 2", score=0.75),
            ],
            {"dense_hits": 3, "sparse_hits": 0, "fused_count": 3, "fallback_to_dense": False, "latency_ms": 2.0},
        ),
    )

    class FailOpenClient:
        def create_decision(self, input_data, questions):
            assert "Authoritative verified override" not in input_data
            return DecisionResult(answers={}, error="Decisions API timeout")

    gen_calls = []
    monkeypatch.setattr(
        "src.apps.chat.llm_router.generate_llm_response",
        lambda **kw: gen_calls.append(kw["prompt"]) or "Correction-grounded answer",
    )

    res = execute_postgres_rag_with_decisions(
        project=project,
        store_id="pg_rrk_test",
        query="What is the rule?",
        effective_query="What is the rule?",
        effective_system_prompt="System",
        client=FailOpenClient(),
    )

    assert res["bot_response"] == "Correction-grounded answer"
    assert res["retrieved_chunks"][0]["source"] == "verified_corrections.md"
    assert len(res["retrieved_chunks"]) == 3  # 1 pinned correction + 2 fail-open chunks
    rerank_spans = [s for s in res["decision_spans"] if s.get("span_type") == "RERANKING"]
    assert len(rerank_spans) == 1
    assert rerank_spans[0]["status"] == "FAIL_OPEN"


def test_rerank_retrieval_translates_postgres_runtime_error(monkeypatch):
    """Postgres connection errors during rerank retrieval still translate to user-facing RuntimeError."""
    project = _make_project(enable_reranking=True)
    _patch_common(monkeypatch)

    def _boom(*args, **kwargs):
        raise RuntimeError("psycopg2.OperationalError: connection to server at localhost, port 5432 failed")

    monkeypatch.setattr("src.apps.documents.hybrid_search.retrieve_postgres_nodes", _boom)

    with pytest.raises(RuntimeError, match="PostgreSQL database connection failure"):
        execute_postgres_rag_with_decisions(
            project=project,
            store_id="pg_rrk_test",
            query="Test",
            effective_query="Test",
            effective_system_prompt="System",
        )
