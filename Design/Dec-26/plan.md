# Implementation Plan: PostgreSQL Hybrid Search (`pgvector` + Full-Text Search)

## Overview
Deliver a per-project, toggleable PostgreSQL Hybrid Search mode combining dense vector similarity (`PGVectorStore` `DEFAULT`) with PostgreSQL native full-text search (`tsvector` + GIN index via `PGVectorStore` `SPARSE`), fused through a normalized `alpha`-weighted Reciprocal Rank Fusion (`k=60`) retriever in `src/apps/documents/hybrid_search.py`. Zero-re-embedding activation on existing PostgreSQL projects is supported via an idempotent save-time schema backfill (`ensure_hybrid_search_schema`) shared across Dashboard UI, Django Admin, and DRF API entry points, alongside Decisions/HyDE/CRAG integration, Unified Evaluation telemetry/snapshots, and synchronized OpenAPI specifications.

## Architecture Decisions
- **Custom Normalized RRF (`HybridSearchConfig` + `fuse_rrf_nodes`):** Bypasses LlamaIndex `PGVectorStore._hybrid_query()` (which ignores `alpha`) by issuing separate dense (`max(top_k*2, 20)`) and sparse (`hybrid_sparse_top_k`) queries, normalizing fused scores by `(k + 1)` to `[0.0, 1.0]`, short-circuiting disabled legs when `alpha == 0.0` or `alpha == 1.0`, and breaking ties deterministically.
- **Clean Query Isolation:** Sparse FTS receives only the sanitized raw user query (stripped of `tsquery` operators, capped at `24` tokens, excluding `System Context:` and HyDE prose), while dense search receives HyDE-augmented queries when `use_hyde=True`.
- **Safe Schema Backfill & Non-Blocking GIN Indexing:** `ensure_hybrid_search_schema()` lowercases `get_safe_table_name(project_id)`, truncates/hashes index names to `<= 63` bytes, runs column `ALTER TABLE` under `pg_advisory_xact_lock`, `connect_timeout=5`, `lock_timeout='5s'`, and `statement_timeout='30s'`, and runs `CREATE INDEX CONCURRENTLY IF NOT EXISTS` outside the transaction block. Initial-enable failures warn non-fatally and fail open to dense retrieval; dictionary-change rebuild failures preserve the prior `hybrid_text_search_config` to avoid Django/Postgres drift.
- **Unified Decision Synthesis & Chat Preservation:** Chat views (`src/apps/chat/views.py`) already delegate PostgreSQL retrieval to `execute_postgres_rag_with_decisions()`, which preserves `Project.response_mode`, LlamaIndex `Response` (`response.source_nodes`), `RuntimeError` messages, Decisions API 2.3 `MetadataFilters` fallback (`not nodes or dense_hits == 0`), CRAG `_broadened_retrieve()`, `verified_corrections.md`, and `_make_decision_span("retrieval.hybrid_search", ...)`.

## Task List

### Phase 1: Foundation (Models, RRF/DDL Module, Vector Store)
- [ ] **Task 1:** Add Hybrid Search fields, validation, and non-Postgres coercion to `Project` + migration + model tests.
- [ ] **Task 2:** Implement `HybridSearchConfig`, `sanitize_sparse_query`, `fuse_rrf_nodes`, `retrieve_postgres_nodes`, and `ensure_hybrid_search_schema` in `src/apps/documents/hybrid_search.py` + unit tests.
- [ ] **Task 3:** Consolidate `LlamaIndexIngestionPipeline.index_document()` onto `get_vector_store()` and wire Hybrid Search defaults in `src/apps/documents/services.py` + tests.

### Checkpoint 1: Foundation
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/documents/ -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass

### Phase 2: Query, Decisions & Evaluation Integration
- [ ] **Task 4:** Wire `retrieve_postgres_nodes()`, `get_response_synthesizer`, Decisions 2.3 fallback, CRAG, and `retrieval.hybrid_search` span into `execute_postgres_rag_with_decisions()` + tests.
- [ ] **Task 5:** Wire Hybrid Search into `retrieve_project_chunks()`, `build_project_config_snapshot()`, and `templates/dashboard/partials/evaluate_run_detail.html` + tests.

### Checkpoint 2: Query & Evaluation
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/evaluate/ -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` passes

### Phase 3: UI, Admin, DRF API & OpenAPI Sync
- [ ] **Task 6:** Implement shared `sync_project_hybrid_schema()` helper (`src/apps/projects/hybrid_services.py`), Parameters UI, Create Modal (postgres/website), views, and Django Admin + tests.
- [ ] **Task 7:** Expose/validate Hybrid Search fields in DRF serializers, override `ProjectViewSet.create()/update()` for `hybrid_search_warning`, sync `Documentation/API/*.yaml` + API tests.

### Checkpoint 3: Full Verification
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
- [ ] OpenAPI YAML parse check passes on `external_swagger.yaml` and `swgger.yaml`
- [ ] `.venv/bin/python manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass

## Risks and Mitigations
| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Schema rewrite / lock wait on existing tables | High | `pg_advisory_xact_lock`, `connect_timeout=5`, `lock_timeout='5s'`, `statement_timeout='30s'`, autocommit `CREATE INDEX CONCURRENTLY`, preserve prior dictionary on rebuild error. |
| Identifier case mismatch vs `PGVectorStore` | High | Lowercase `get_safe_table_name(project_id)` and bound `<safe_table>_idx` to `<= 63` bytes. |
| RRF score scale incompatibility `[0, 0.016]` vs cosine `[0, 1]` | High | Scale RRF score by `(k + 1)` into `[0.0, 1.0]`, skip disabled leg at `alpha=0/1`, filter `score <= 0.0`. |
| DRF `perform_create/update` cannot mutate JSON body | Medium | Override `create()` and `update()` in `ProjectViewSet` to inject `"hybrid_search_warning"` when present. |
