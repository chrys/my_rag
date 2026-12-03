"""PostgreSQL Hybrid Search schema backfill and custom weighted RRF retriever."""

from dataclasses import dataclass
import hashlib
import logging
import math
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from llama_index.core.schema import NodeWithScore
from llama_index.core.vector_stores.types import MetadataFilters, VectorStoreQueryMode

logger = logging.getLogger(__name__)

VALID_FTS_CONFIGS = {"english", "simple", "greek", "spanish"}


@dataclass(frozen=True)
class HybridSearchConfig:
    """Decoupled configuration snapshot passed to PostgreSQL retrieval helpers."""

    enabled: bool = False
    alpha: float = 0.5
    sparse_top_k: int = 10
    text_search_config: str = "english"

    @classmethod
    def from_project(cls, project: Any) -> "HybridSearchConfig":
        """Build configuration from a Project instance, or disabled defaults when None."""
        if project is None:
            return cls(enabled=False)

        raw_alpha = getattr(project, "hybrid_search_alpha", 0.5)
        try:
            alpha = float(raw_alpha)
        except (TypeError, ValueError):
            alpha = 0.5
        if not math.isfinite(alpha):
            alpha = 0.5
        alpha = max(0.0, min(1.0, alpha))

        raw_sparse_k = getattr(project, "hybrid_sparse_top_k", 10)
        try:
            sparse_top_k = max(1, min(50, int(raw_sparse_k)))
        except (TypeError, ValueError):
            sparse_top_k = 10

        raw_cfg = getattr(project, "hybrid_text_search_config", "english") or "english"
        text_search_config = raw_cfg if raw_cfg in VALID_FTS_CONFIGS else "english"

        return cls(
            enabled=bool(getattr(project, "enable_hybrid_search", False)),
            alpha=alpha,
            sparse_top_k=sparse_top_k,
            text_search_config=text_search_config,
        )


def sanitize_sparse_query(query: str, max_terms: int = 24) -> str:
    """Strip tsquery operators, preserve dotted/underscored tokens, and cap terms."""
    if not query or not isinstance(query, str):
        return ""
    query = unicodedata.normalize("NFC", query)
    cleaned = re.sub(r"(?!\b\.\b)\W+", " ", query).strip()
    if not cleaned:
        return ""
    tokens: List[str] = []
    for raw_tok in cleaned.split():
        tok = raw_tok.strip(".")
        if tok and any(ch.isalnum() for ch in tok):
            tokens.append(tok)
            if len(tokens) >= max_terms:
                break
    return " ".join(tokens)


def _extract_node_id(node_with_score: NodeWithScore) -> str:
    """Extract canonical node ID from a NodeWithScore instance."""
    inner = getattr(node_with_score, "node", None)
    node_id = getattr(inner, "node_id", None) or getattr(node_with_score, "node_id", None)
    return str(node_id or "")


def fuse_rrf_nodes(
    dense_nodes: List[NodeWithScore],
    sparse_nodes: List[NodeWithScore],
    *,
    alpha: float = 0.5,
    top_k: int = 5,
    rrf_k: int = 60,
) -> List[NodeWithScore]:
    """Fuse dense and sparse candidate nodes via normalized alpha-weighted RRF."""
    dense_weight = float(alpha)
    sparse_weight = 1.0 - dense_weight
    scale = float(rrf_k + 1)

    dense_ranks: Dict[str, int] = {}
    sparse_ranks: Dict[str, int] = {}
    payloads: Dict[str, NodeWithScore] = {}

    for rank, nws in enumerate(dense_nodes, start=1):
        nid = _extract_node_id(nws)
        if not nid or nid in dense_ranks:
            continue
        dense_ranks[nid] = rank
        payloads[nid] = nws

    for rank, nws in enumerate(sparse_nodes, start=1):
        nid = _extract_node_id(nws)
        if not nid or nid in sparse_ranks:
            continue
        sparse_ranks[nid] = rank
        if nid not in payloads:
            payloads[nid] = nws

    scored: List[Tuple[Tuple[float, int, int, str], NodeWithScore]] = []
    inf_rank = 10**9
    for nid, nws in payloads.items():
        d_rank = dense_ranks.get(nid)
        s_rank = sparse_ranks.get(nid)
        raw_score = 0.0
        if d_rank is not None and dense_weight > 0.0:
            raw_score += dense_weight / (rrf_k + d_rank)
        if s_rank is not None and sparse_weight > 0.0:
            raw_score += sparse_weight / (rrf_k + s_rank)

        final_score = scale * raw_score
        if final_score <= 0.0:
            continue

        fused_node = NodeWithScore(node=nws.node, score=final_score)
        sort_key = (
            -final_score,
            d_rank if d_rank is not None else inf_rank,
            s_rank if s_rank is not None else inf_rank,
            nid,
        )
        scored.append((sort_key, fused_node))

    scored.sort(key=lambda pair: pair[0])
    return [pair[1] for pair in scored[:top_k]]


def _run_retriever(
    index: Any,
    query_str: str,
    *,
    mode: VectorStoreQueryMode,
    top_k_param_name: str,
    k_value: int,
    filters: Optional[MetadataFilters],
) -> List[NodeWithScore]:
    """Execute a single LlamaIndex VectorStoreIndex retriever call."""
    kwargs: Dict[str, Any] = {
        "vector_store_query_mode": mode,
        top_k_param_name: k_value,
    }
    if filters is not None:
        kwargs["filters"] = filters
    retriever = index.as_retriever(**kwargs)
    return list(retriever.retrieve(query_str) or [])


def retrieve_postgres_nodes(
    index: Any,
    query: str,
    *,
    dense_query: Optional[str] = None,
    top_k: int = 5,
    filters: Optional[MetadataFilters] = None,
    config: Optional[HybridSearchConfig] = None,
    project: Any = None,
) -> Tuple[List[NodeWithScore], Dict[str, Any]]:
    """Retrieve PostgreSQL nodes via dense-only or weighted RRF hybrid search with fail-open."""
    cfg = config if config is not None else HybridSearchConfig.from_project(project)
    t0 = time.monotonic()
    dense_q = dense_query or query
    dense_nodes: List[NodeWithScore] = []
    sparse_nodes: List[NodeWithScore] = []

    def _retrieve_dense(k_val: int) -> List[NodeWithScore]:
        return _run_retriever(
            index,
            dense_q,
            mode=VectorStoreQueryMode.DEFAULT,
            top_k_param_name="similarity_top_k",
            k_value=k_val,
            filters=filters,
        )

    def _build_meta(result_nodes: List[NodeWithScore], *, fallback: bool) -> Dict[str, Any]:
        return {
            "dense_hits": len(dense_nodes),
            "sparse_hits": len(sparse_nodes),
            "fused_count": len(result_nodes),
            "fallback_to_dense": fallback,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }

    if not cfg.enabled:
        dense_nodes = _retrieve_dense(top_k)
        result_nodes = dense_nodes[:top_k]
        return result_nodes, _build_meta(result_nodes, fallback=False)

    alpha = cfg.alpha
    fallback_to_dense = False

    if alpha > 0.0:
        dense_nodes = _retrieve_dense(max(top_k * 2, 20))

    if alpha < 1.0:
        sanitized = sanitize_sparse_query(query)
        if sanitized:
            try:
                sparse_nodes = _run_retriever(
                    index,
                    sanitized,
                    mode=VectorStoreQueryMode.SPARSE,
                    top_k_param_name="sparse_top_k",
                    k_value=cfg.sparse_top_k,
                    filters=filters,
                )
            except Exception as exc:
                logger.warning("Hybrid sparse FTS failed; falling back to dense retrieval: %s", exc)
                fallback_to_dense = True
                sparse_nodes = []
                if alpha == 0.0:
                    dense_nodes = _retrieve_dense(top_k)
                    result_nodes = dense_nodes[:top_k]
                    return result_nodes, _build_meta(result_nodes, fallback=True)

    fused_nodes = fuse_rrf_nodes(dense_nodes, sparse_nodes, alpha=alpha, top_k=top_k, rrf_k=60)
    return fused_nodes, _build_meta(fused_nodes, fallback=fallback_to_dense)


def _build_bounded_index_name(safe_table: str) -> str:
    """Build deterministic <=63-byte GIN index name aligned with PGVectorStore."""
    candidate = f"{safe_table}_idx"
    if len(candidate.encode("utf-8")) <= 63:
        return candidate
    digest = hashlib.md5(safe_table.encode("utf-8")).hexdigest()[:8]
    return f"{safe_table[:50]}_{digest}_idx"[:63]


def _generation_expr_matches(expr: Optional[str], text_search_config: str) -> bool:
    """Check whether PostgreSQL's stored generation expression matches the expected dictionary."""
    if not expr:
        return False
    normalized = expr.lower()
    cfg = text_search_config.lower()
    return f"'{cfg}'::regconfig" in normalized or f"'{cfg}'" in normalized


def _create_gin_index_concurrently(conn: Any, cur: Any, idx_name: str, table_name: str) -> None:
    """Create GIN index outside the DDL transaction using CREATE INDEX CONCURRENTLY."""
    from psycopg2 import sql

    if not getattr(conn, "autocommit", False):
        conn.commit()
    conn.autocommit = True
    cur.execute(
        sql.SQL("CREATE INDEX CONCURRENTLY IF NOT EXISTS {idx} ON {tbl} USING GIN (text_search_tsv)").format(
            idx=sql.Identifier(idx_name),
            tbl=sql.Identifier(table_name),
        )
    )


def ensure_hybrid_search_schema(project_id: str, text_search_config: str) -> Dict[str, Any]:
    """Ensure tsvector generated column and GIN index exist with the requested dictionary."""
    if text_search_config not in VALID_FTS_CONFIGS:
        raise ValueError(f"Unsupported FTS config: {text_search_config!r}")

    import psycopg2
    from psycopg2 import sql
    from src.apps.documents.services import get_safe_table_name

    safe_table = get_safe_table_name(project_id).lower()
    table_name = f"data_{safe_table}"
    idx_name = _build_bounded_index_name(safe_table)
    pg_cfg = getattr(settings, "REMOTE_POSTGRES_CONFIG", {})

    conn = psycopg2.connect(
        dbname=pg_cfg.get("NAME", "postgres"),
        user=pg_cfg.get("USER", "postgres"),
        password=pg_cfg.get("PASSWORD", ""),
        host=pg_cfg.get("HOST", "localhost"),
        port=pg_cfg.get("PORT", "5432"),
        connect_timeout=5,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = %s)",
                (table_name,),
            )
            exists_row = cur.fetchone()
            if not exists_row or not exists_row[0]:
                return {"status": "noop", "rebuilt": False}

            cur.execute(
                """
                SELECT pg_get_expr(d.adbin, d.adrelid)
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                WHERE n.nspname = current_schema()
                  AND c.relname = %s
                  AND a.attname = 'text_search_tsv'
                  AND NOT a.attisdropped
                """,
                (table_name,),
            )
            col_row = cur.fetchone()

            cur.execute(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = current_schema()
                  AND tablename = %s
                  AND indexdef ILIKE '%%USING gin%%'
                  AND indexdef ILIKE '%%text_search_tsv%%'
                """,
                (table_name,),
            )
            gin_indexes = [row[0] for row in (cur.fetchall() or []) if row]

            if col_row is not None and _generation_expr_matches(col_row[0], text_search_config):
                if gin_indexes:
                    return {"status": "noop", "rebuilt": False}
                _create_gin_index_concurrently(conn, cur, idx_name, table_name)
                return {"status": "ensured", "rebuilt": False}

            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (table_name,))
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '30s'")

            if col_row is None:
                if_not_exists = "IF NOT EXISTS "
                status = "created"
            else:
                for target_idx in dict.fromkeys([*gin_indexes, idx_name]):
                    cur.execute(sql.SQL("DROP INDEX IF EXISTS {idx}").format(idx=sql.Identifier(target_idx)))
                cur.execute(sql.SQL("ALTER TABLE {tbl} DROP COLUMN IF EXISTS text_search_tsv").format(tbl=sql.Identifier(table_name)))
                if_not_exists = ""
                status = "rebuilt"

            cur.execute(
                sql.SQL(
                    f"ALTER TABLE {{tbl}} ADD COLUMN {if_not_exists}text_search_tsv tsvector "
                    "GENERATED ALWAYS AS (to_tsvector({cfg}, COALESCE(text, ''))) STORED"
                ).format(tbl=sql.Identifier(table_name), cfg=sql.Literal(text_search_config))
            )
            conn.commit()
            _create_gin_index_concurrently(conn, cur, idx_name, table_name)
            return {"status": status, "rebuilt": True}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
