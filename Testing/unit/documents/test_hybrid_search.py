"""Unit tests for custom weighted RRF retriever and PostgreSQL FTS schema backfill."""

from types import SimpleNamespace
import unicodedata
from unittest.mock import MagicMock

import pytest
from llama_index.core.schema import NodeWithScore, TextNode
from llama_index.core.vector_stores.types import VectorStoreQueryMode

from src.apps.documents.hybrid_search import (
    VALID_FTS_CONFIGS,
    HybridSearchConfig,
    ensure_hybrid_search_schema,
    fuse_rrf_nodes,
    retrieve_postgres_nodes,
    sanitize_sparse_query,
)


def _node(node_id: str, text: str = "chunk", score: float = 0.8) -> NodeWithScore:
    return NodeWithScore(node=TextNode(id_=node_id, text=text, metadata={"source": "doc.pdf"}), score=score)


def test_hybrid_search_config_defaults_and_from_project():
    """HybridSearchConfig safely handles None and reads fields from a Project-like object."""
    default_cfg = HybridSearchConfig.from_project(None)
    assert default_cfg.enabled is False
    assert default_cfg.alpha == 0.5
    assert default_cfg.sparse_top_k == 10
    assert default_cfg.text_search_config == "english"

    proj = SimpleNamespace(
        enable_hybrid_search=True,
        hybrid_search_alpha=0.35,
        hybrid_sparse_top_k=15,
        hybrid_text_search_config="greek",
    )
    cfg = HybridSearchConfig.from_project(proj)
    assert cfg.enabled is True
    assert cfg.alpha == 0.35
    assert cfg.sparse_top_k == 15
    assert cfg.text_search_config == "greek"


def test_sanitize_sparse_query_preserves_tokens_strips_operators_and_caps_terms():
    """sanitize_sparse_query preserves dotted/underscored identifiers, strips tsquery syntax, and caps tokens."""
    assert sanitize_sparse_query("") == ""
    assert sanitize_sparse_query("!!! && || :: () * '") == ""
    assert sanitize_sparse_query("Where is Clause 14.2 & ERR_502: details?") == "Where is Clause 14.2 ERR_502 details"
    assert sanitize_sparse_query(unicodedata.normalize("NFD", "Πάτερ ἡμῶν")) == "Πάτερ ἡμῶν"
    long_query = " ".join(f"tok{i}" for i in range(40))
    tokens = sanitize_sparse_query(long_query, max_terms=24).split()
    assert len(tokens) == 24
    assert tokens[0] == "tok0" and tokens[-1] == "tok23"


def test_fuse_rrf_nodes_weighted_normalization_and_tie_breaker():
    """fuse_rrf_nodes normalizes by (k+1), retains dense metadata, filters <=0, and breaks ties deterministically."""
    dense_orig = _node("a", text="dense payload", score=0.9)
    sparse_dup = NodeWithScore(node=TextNode(id_="a", text="sparse payload", metadata={"source": "alt.pdf"}), score=0.4)
    dense_b = _node("b", text="only dense", score=0.7)
    sparse_c = _node("c", text="only sparse", score=0.95)

    fused = fuse_rrf_nodes([dense_orig, dense_b], [sparse_dup, sparse_c], alpha=0.5, top_k=5, rrf_k=60)
    assert [n.node.node_id for n in fused] == ["a", "b", "c"]
    assert fused[0].node.text == "dense payload"
    assert dense_orig.score == 0.9  # non-mutating
    assert fused[0].score == pytest.approx(61.0 * (0.5 / 61 + 0.5 / 61), abs=1e-9)
    assert fused[1].score == pytest.approx(61.0 * (0.5 / 62), abs=1e-9)
    assert fused[1].score > fused[2].score or (fused[1].score == fused[2].score and fused[1].node.node_id == "b")

    # Zero-weight leg leakage prevented
    dense_only = fuse_rrf_nodes([dense_orig], [sparse_c], alpha=1.0, top_k=5, rrf_k=60)
    assert [n.node.node_id for n in dense_only] == ["a"]


def _make_fake_index(
    *,
    dense_nodes: list[NodeWithScore] | None = None,
    sparse_nodes: list[NodeWithScore] | None = None,
    sparse_error: Exception | None = None,
    calls: list | None = None,
):
    """Build a stub index recording retriever calls and returning configured dense/sparse nodes."""

    class _FakeRetriever:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def retrieve(self, q):
            mode = self.kwargs.get("vector_store_query_mode")
            if calls is not None:
                calls.append((mode, self.kwargs, q))
            if mode == VectorStoreQueryMode.SPARSE:
                if sparse_error is not None:
                    raise sparse_error
                return list(sparse_nodes or [])
            return list(dense_nodes or [])

    class _FakeIndex:
        def as_retriever(self, **kwargs):
            return _FakeRetriever(**kwargs)

    return _FakeIndex()


def test_retrieve_postgres_nodes_disabled_calls_dense_only():
    """When disabled or config/project omitted, runs dense-only retriever with similarity_top_k=top_k."""
    calls = []
    index = _make_fake_index(dense_nodes=[_node("d1")], calls=calls)

    nodes, meta = retrieve_postgres_nodes(index, "raw query", dense_query="HyDE text", top_k=5)
    assert len(nodes) == 1
    assert calls[0][1]["vector_store_query_mode"] == VectorStoreQueryMode.DEFAULT
    assert calls[0][1]["similarity_top_k"] == 5
    assert calls[0][2] == "HyDE text"
    assert meta["dense_hits"] == 1
    assert meta["sparse_hits"] == 0
    assert meta["fallback_to_dense"] is False


def test_retrieve_postgres_nodes_hybrid_alpha_extremes_and_empty_sparse():
    """Hybrid retrieval isolates raw query to sparse, skips empty/disabled legs, and obeys top_k."""
    calls = []
    index = _make_fake_index(
        dense_nodes=[_node("d1"), _node("d2")],
        sparse_nodes=[_node("s1")],
        calls=calls,
    )

    # Full hybrid
    cfg = HybridSearchConfig(enabled=True, alpha=0.5, sparse_top_k=12, text_search_config="english")
    nodes, meta = retrieve_postgres_nodes(index, "Clause 14.2!", dense_query="HyDE passage", top_k=2, config=cfg)
    assert len(nodes) == 2
    assert calls[0][0] == VectorStoreQueryMode.DEFAULT
    assert calls[0][1]["similarity_top_k"] == 20  # max(top_k*2, 20)
    assert calls[0][2] == "HyDE passage"
    assert calls[1][0] == VectorStoreQueryMode.SPARSE
    assert calls[1][1]["sparse_top_k"] == 12
    assert calls[1][2] == "Clause 14.2"
    assert meta["dense_hits"] == 2 and meta["sparse_hits"] == 1 and meta["fallback_to_dense"] is False

    # alpha=1.0 skips sparse completely
    calls.clear()
    cfg_dense = HybridSearchConfig(enabled=True, alpha=1.0, sparse_top_k=12)
    nodes, meta = retrieve_postgres_nodes(index, "Clause 14.2", top_k=2, config=cfg_dense)
    assert len(calls) == 1 and calls[0][0] == VectorStoreQueryMode.DEFAULT
    assert meta["sparse_hits"] == 0

    # alpha=0.0 skips dense completely
    calls.clear()
    cfg_sparse = HybridSearchConfig(enabled=True, alpha=0.0, sparse_top_k=12)
    nodes, meta = retrieve_postgres_nodes(index, "Clause 14.2", top_k=2, config=cfg_sparse)
    assert len(calls) == 1 and calls[0][0] == VectorStoreQueryMode.SPARSE
    assert meta["dense_hits"] == 0 and [n.node.node_id for n in nodes] == ["s1"]

    # Punctuation-only query skips sparse without marking fallback_to_dense
    calls.clear()
    nodes, meta = retrieve_postgres_nodes(index, "??!!", dense_query="fallback concept", top_k=2, config=cfg)
    assert len(calls) == 1
    assert meta["sparse_hits"] == 0 and meta["fallback_to_dense"] is False


def test_retrieve_postgres_nodes_sparse_error_fails_open():
    """Sparse query error logs warning, sets fallback_to_dense=True, and returns dense results."""
    index = _make_fake_index(
        dense_nodes=[_node("d1")],
        sparse_error=RuntimeError("column text_search_tsv does not exist"),
    )

    cfg = HybridSearchConfig(enabled=True, alpha=0.5, sparse_top_k=10)
    nodes, meta = retrieve_postgres_nodes(index, "Clause 14.2", top_k=5, config=cfg)
    assert [n.node.node_id for n in nodes] == ["d1"]
    assert meta["fallback_to_dense"] is True
    assert meta["sparse_hits"] == 0


def test_ensure_hybrid_search_schema_rejects_invalid_config():
    """Invalid text_search_config raises ValueError before touching Postgres."""
    assert "english" in VALID_FTS_CONFIGS
    with pytest.raises(ValueError):
        ensure_hybrid_search_schema("proj_1", "klingon")


def test_ensure_hybrid_search_schema_ddl_paths_and_rollback(monkeypatch):
    """Verify noop, created, rebuilt, ensured, identifier lowercasing/63-byte cap, CONCURRENTLY, and error rollback."""
    import psycopg2

    executed = []

    class FakeCursor:
        def __init__(self, responses):
            self._responses = list(responses)

        def execute(self, query, params=None):
            executed.append(str(query))

        def fetchone(self):
            return self._responses.pop(0) if self._responses else None

        def fetchall(self):
            return self._responses.pop(0) if self._responses else []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _make_conn(responses, fail_on_execute=False):
        conn = MagicMock()
        conn.autocommit = False
        cur = FakeCursor(responses)
        if fail_on_execute:
            def _boom(q, params=None):
                raise psycopg2.OperationalError("lock timeout")

            cur.execute = _boom
        conn.cursor.return_value = cur
        return conn

    def _run_schema(responses: list, project_id: str = "myproj", cfg: str = "english") -> tuple[dict, MagicMock]:
        executed.clear()
        conn = _make_conn(responses)
        monkeypatch.setattr("psycopg2.connect", lambda **kw: conn)
        res = ensure_hybrid_search_schema(project_id, cfg)
        conn.close.assert_called_once()
        return res, conn

    # 1. Missing table -> noop
    res1, _ = _run_schema([(False,)], project_id="MyProj_ABC")
    assert res1 == {"status": "noop", "rebuilt": False}

    # 2. Existing table, missing column -> created + autocommit CONCURRENTLY
    res2, conn2 = _run_schema([(True,), None, []], project_id="VeryLongProjectIdentifier_" + "X" * 60, cfg="simple")
    assert res2 == {"status": "created", "rebuilt": True}
    assert conn2.autocommit is True
    joined = " ".join(executed)
    assert "lock_timeout" in joined and "statement_timeout" in joined and "pg_advisory_xact_lock" in joined
    assert "CONCURRENTLY" in joined
    conn2.commit.assert_called()

    # 3. Dictionary mismatch -> rebuilt
    res3, _ = _run_schema([(True,), ("to_tsvector('english'::regconfig, text)",), [("myproj_idx",)]], cfg="greek")
    assert res3 == {"status": "rebuilt", "rebuilt": True}
    assert any("DROP COLUMN" in q or "DROP" in q for q in executed)

    # 4. Matching dictionary + existing GIN index -> noop
    res4, _ = _run_schema([(True,), ("to_tsvector('english'::regconfig, COALESCE(text, ''::text))",), [("myproj_idx",)]])
    assert res4 == {"status": "noop", "rebuilt": False}

    # 5. Matching dictionary + missing GIN index -> ensured
    res5, _ = _run_schema([(True,), ("to_tsvector('english'::regconfig, text)",), []])
    assert res5 == {"status": "ensured", "rebuilt": False}

    # 6. psycopg2 error -> rollback + close + re-raise
    conn6 = _make_conn([], fail_on_execute=True)
    monkeypatch.setattr("psycopg2.connect", lambda **kw: conn6)
    with pytest.raises(psycopg2.Error):
        ensure_hybrid_search_schema("myproj", "english")
    conn6.rollback.assert_called()
    conn6.close.assert_called_once()


def test_ensure_hybrid_search_schema_commits_before_autocommit_on_ensured(monkeypatch):
    """ensure_hybrid_search_schema ends the implicit SELECT transaction before enabling autocommit on ensured."""
    import psycopg2

    class StrictTxConn:
        def __init__(self):
            self._autocommit = False
            self.in_tx = False
            self.closed = False
            self._responses = [(True,), ("to_tsvector('english'::regconfig, text)",), []]

        @property
        def autocommit(self):
            return self._autocommit

        @autocommit.setter
        def autocommit(self, value: bool):
            if value and self.in_tx:
                raise psycopg2.ProgrammingError("set_session cannot be used inside a transaction")
            self._autocommit = value

        def commit(self):
            self.in_tx = False

        def rollback(self):
            self.in_tx = False

        def close(self):
            self.closed = True

        def cursor(self):
            outer = self

            class _Cur:
                def execute(self, query, params=None):
                    if not outer._autocommit:
                        outer.in_tx = True

                def fetchone(self):
                    return outer._responses.pop(0) if outer._responses else None

                def fetchall(self):
                    return outer._responses.pop(0) if outer._responses else []

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            return _Cur()

    strict_conn = StrictTxConn()
    monkeypatch.setattr("psycopg2.connect", lambda **kw: strict_conn)
    res = ensure_hybrid_search_schema("myproj", "english")
    assert res == {"status": "ensured", "rebuilt": False}
    assert strict_conn.autocommit is True
    assert strict_conn.closed is True


@pytest.mark.django_db
def test_get_vector_store_resolves_project_and_validates_config(monkeypatch):
    """get_vector_store resolves defaults from Project, handles missing Project, and passes hybrid kwargs."""
    from src.apps.projects.models import Project
    from src.apps.documents.services import get_vector_store

    Project.objects.create(
        project_id="pg_hyb_store_1",
        display_name="Hybrid Store",
        storage_type="postgres",
        enable_hybrid_search=True,
        hybrid_text_search_config="greek",
    )

    captured = []
    monkeypatch.setattr(
        "src.apps.documents.services.PGVectorStore.from_params",
        lambda **kw: captured.append(kw) or MagicMock(),
    )

    # Resolves from Project when None
    get_vector_store("pg_hyb_store_1")
    assert captured[-1]["hybrid_search"] is True
    assert captured[-1]["text_search_config"] == "greek"

    # Explicit override False omits or overrides hybrid_search
    get_vector_store("pg_hyb_store_1", hybrid_search=False)
    assert captured[-1]["hybrid_search"] is False

    # Missing Project defaults cleanly
    get_vector_store("pg_does_not_exist")
    assert captured[-1]["hybrid_search"] is False

    # Invalid FTS config raises ValueError
    with pytest.raises(ValueError):
        get_vector_store("pg_hyb_store_1", hybrid_search=True, text_search_config="klingon")


@pytest.mark.django_db
def test_index_document_delegates_to_get_vector_store(monkeypatch, tmp_path):
    """LlamaIndexIngestionPipeline.index_document delegates store creation to get_vector_store."""
    from src.apps.projects.models import Project
    from src.apps.documents.services import LlamaIndexIngestionPipeline

    Project.objects.create(
        project_id="pg_idx_delegate",
        display_name="Index Delegate",
        storage_type="postgres",
        enable_hybrid_search=True,
        hybrid_text_search_config="spanish",
    )
    sample = tmp_path / "doc.txt"
    sample.write_text("Clause 14.2 sample text.", encoding="utf-8")

    called = []
    fake_store = MagicMock()

    def _fake_get_vector_store(project_id, hybrid_search=None, text_search_config=None):
        called.append((project_id, hybrid_search, text_search_config))
        return fake_store

    monkeypatch.setattr("src.apps.documents.services.get_vector_store", _fake_get_vector_store)
    monkeypatch.setattr("src.apps.documents.services.GeminiEmbedding", lambda **kw: MagicMock())
    monkeypatch.setattr("src.apps.decisions.services.analyze_and_filter_document_chunks", lambda nodes, project=None: (nodes, {}, {}))
    monkeypatch.setattr("llama_index.core.VectorStoreIndex.from_documents", lambda *a, **kw: MagicMock())

    pipeline = LlamaIndexIngestionPipeline(project_id="pg_idx_delegate")
    pipeline.index_document(str(sample))

    assert called == [("pg_idx_delegate", True, "spanish")]
