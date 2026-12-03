# Product Requirements Document (PRD): PostgreSQL Hybrid Search (`pgvector` + Full-Text Search)

| Attribute | Detail |
| :--- | :--- |
| **Task** | Task 1 — PostgreSQL Hybrid Search (`pgvector` + PostgreSQL FTS) |
| **Document Status** | Resolved (EGM Review Complete) — Ready for Implementation |
| **Date** | 2026-12-02 |
| **Target Domain** | `src/apps/projects/`, `src/apps/documents/`, `src/apps/decisions/`, `src/apps/evaluate/` |
| **Applicable Backends** | PostgreSQL RAG (`storage_type="postgres"`, including Website projects) only |

---

## 1. Objective & Problem Statement

### 1.1 Problem Statement
PostgreSQL RAG projects currently rely exclusively on dense semantic vector similarity via LlamaIndex `PGVectorStore` and `gemini-embedding-001` embeddings. Dense embeddings capture conceptual phrasing well, but underperform on exact lexical queries such as numbered Terms & Conditions clauses (e.g., *"Clause 14.2"*), booking references, supplier names, error codes, SKUs, and specific dates.

### 1.2 Objective
Deliver a **per-project toggleable Hybrid Search capability** built inside PostgreSQL using `PGVectorStore` full-text search (`tsvector` + GIN index) combined with dense vector search via a custom **`alpha`-weighted Reciprocal Rank Fusion (RRF)** retriever. The design requires no external search service (no Elasticsearch or OpenSearch) and adds zero ingestion LLM tokens.

### 1.3 Target Users & Business Goals
- **Users:** Project owners and administrators configuring PostgreSQL or Website RAG projects, plus end-users querying chat and evaluation suites.
- **Goals:**
  1. **Improve Lexical & Exact-Match Recall:** Surface exact clause numbers, identifiers, and proper nouns in top-$K$ retrieval while maintaining conceptual semantic recall within acceptable A/B evaluation thresholds in **Evaluate → Runs & Scorecards**.
  2. **Per-Project Enable/Disable Control:** Allow independent toggling per PostgreSQL project for clean A/B benchmarking in **Evaluate → Runs & Scorecards**.
  3. **Zero-Re-Embedding Activation:** Enable Hybrid Search (and switch FTS language dictionaries) on already-indexed PostgreSQL projects via an idempotent schema backfill without re-uploading or re-embedding existing chunks.

---

## 2. Scope, Project Structure & Boundaries

### 2.1 In Scope
* **Per-Project Configuration:** Boolean toggle (`enable_hybrid_search`, default `False`) and tuning parameters (`hybrid_search_alpha`, `hybrid_sparse_top_k`, `hybrid_text_search_config`) persisted on `Project`.
* **Custom Weighted RRF Retriever:** Shared retrieval module running dense (`VectorStoreQueryMode.DEFAULT`) and sparse (`VectorStoreQueryMode.SPARSE`) queries against `PGVectorStore`, fusing ranks with `alpha`-weighted RRF ($k = 60$), and returning normalized top-$K$ nodes.
* **Automatic Idempotent Schema Backfill & Dictionary Rebuild:** PostgreSQL `ALTER TABLE` + non-blocking `CREATE INDEX CONCURRENTLY` GIN index creation when enabling Hybrid Search on an existing `data_<safe_table>` table, plus automatic column/index rebuild when `hybrid_text_search_config` changes on an existing table.
* **Unified Query-Path Integration:** Hybrid Search support across Chat views in `src/apps/chat/views.py` (`chat` and `chat_submit`, which already unconditionally delegate all PostgreSQL queries to `execute_postgres_rag_with_decisions()` — no edits required in `src/apps/chat/` or `src/postgres_rag.py`), Decisions-enhanced retrieval (`execute_postgres_rag_with_decisions`), CRAG broadened retrieval, active Unified Evaluation (`src/apps/evaluate/unified_services.py`), and Telemetry (`RAGTraceLog.spans`).
* **UI, Admin & API Controls:** Controls in the Dashboard **Project Parameters** tab, **Create Project** modal (Postgres/Website checkbox), Django Admin, and DRF `/api/projects/` serializers with synchronized OpenAPI YAML specs.

### 2.2 Out of Scope
* Hybrid search for `storage_type="google"` (managed server-side by Google File Search) or `storage_type="local"`.
* Legacy read-only evaluation module (`src/apps/evaluate/eval_services.py`).
* Third-party search daemons (Elasticsearch, OpenSearch, Meilisearch).
* Automatic per-document language detection (v1 uses a project-level PostgreSQL text search dictionary defaulting to `"english"`).

### 2.3 Storage-Type Guardrails
* When `project.storage_type != "postgres"`, per-layer enforcement applies consistently:
  * **Model & Admin (`Project.clean()`, `Project.save()`, `ProjectAdminForm.clean()`):** Silently coerce `enable_hybrid_search = False` whenever `storage_type != "postgres"`.
  * **DRF API (`ProjectCreateSerializer`, `ProjectUpdateSerializer`):** Raise HTTP `400 Bad Request` (`ValidationError`) if `enable_hybrid_search=True` is explicitly submitted for `storage_type != "postgres"`, and coerce `enable_hybrid_search = False` if an existing Postgres project's `storage_type` is changed away from `"postgres"`.
  * **Dashboard UI & Create Modal:** Hide Hybrid Search controls whenever `storage_type != "postgres"`.

### 2.4 Project Structure
```text
src/apps/projects/      -> Project fields, clean()/save(), migrations, views, admin, serializers, api_views, shared backfill helper
src/apps/documents/     -> hybrid_search.py (HybridSearchConfig, weighted RRF retriever & schema backfill), services.py (PGVectorStore params)
src/apps/decisions/     -> execute_postgres_rag_with_decisions(), CRAG broadened retrieval, retrieval.hybrid_search span
src/apps/evaluate/      -> unified_services.py (retrieve_project_chunks, build_project_config_snapshot)
templates/              -> dashboard/partials/parameters.html, create_project_modal.html, evaluate_run_detail.html
Documentation/API/      -> external_swagger.yaml, swgger.yaml
Testing/unit/           -> projects/, documents/, decisions/, evaluate/, api/
```

### 2.5 Boundaries
* **Ask first:** Changing Django settings files under `src/apps/my_rag_project/settings/`, adding dependencies to `requirements/*.txt`, or adding `Project` fields beyond the four hybrid search fields defined below.
* **Never do:** Run state-modifying git commands (`git add`/`commit`/`push`), commit secrets outside `.env`, expose `external_store_id` in URL paths, or interpolate raw strings into SQL DDL.

### 2.6 Domain Terms
* **Website projects:** Web-crawled projects persisted with `storage_type="postgres"` that share PostgreSQL storage tables and `#modal-postgres-params` controls.
* **`external_store_id`:** External identifier used by Google File Search stores (`storage_type="google"`).
* **`eval_services.py` vs. `unified_services.py`:** `unified_services.py` is the active RAG evaluation runner backing **Evaluate → Runs & Scorecards**; `eval_services.py` is a legacy read-only module excluded from this feature.
* **Decisions API 2.3 / CRAG / Adaptive HyDE / `verified_corrections.md`:** Pipeline stages inside `src/apps/decisions/services.py` — pre-retrieval `MetadataFilters` (`2.3`, with unfiltered fallback on zero hits), Corrective RAG broadened re-retrieval (`_broadened_retrieve`), query expansion (`use_hyde`, bypassed on `DIRECT_LOOKUP` queries), and authoritative Q&A overrides (`verified_corrections.md`) prepended to retrieved chunks.

---

## 3. Functional Requirements

### 3.1 Data Model & Validation (`src/apps/projects/models.py`)
Add the following four fields to `Project`:

| Field Name | Django Field Type | Default | Constraints & Purpose |
| :--- | :--- | :--- | :--- |
| `enable_hybrid_search` | `BooleanField` | `False` | Master per-project switch for PostgreSQL Hybrid Search. |
| `hybrid_search_alpha` | `FloatField` | `0.5` | Weight between dense semantic rank (`1.0`) and sparse keyword rank (`0.0`) in RRF (`0.0` to `1.0`). |
| `hybrid_sparse_top_k` | `PositiveIntegerField` | `10` | Candidate chunks fetched from PostgreSQL full-text search (`1` to `50`). |
| `hybrid_text_search_config` | `CharField(max_length=32)` | `"english"` | PostgreSQL FTS dictionary from `HYBRID_TEXT_SEARCH_CONFIG_CHOICES`. |

```python
HYBRID_TEXT_SEARCH_CONFIG_CHOICES = [
    ("english", "English"),
    ("simple", "Simple (Language-Agnostic)"),
    ("greek", "Greek"),
    ("spanish", "Spanish"),
]
```

* **FR-HYB-01 (Safe Default):** All existing and newly created projects default to `enable_hybrid_search=False` so existing dense retrieval behavior remains unchanged until explicitly enabled.
* **FR-HYB-02 (Validation):**
  * `Project.clean()` must validate all constraints and raise a field-keyed `ValidationError` dictionary on invalid values:
    * `hybrid_search_alpha` must satisfy `math.isfinite(val)` (rejecting `NaN`/`Infinity`) and `0.0 <= hybrid_search_alpha <= 1.0`.
    * `1 <= hybrid_sparse_top_k <= 50`.
    * `hybrid_text_search_config` strictly within `{"english", "simple", "greek", "spanish"}`.
  * Both `Project.clean()` and `Project.save()` must coerce `enable_hybrid_search = False` whenever `storage_type != "postgres"`.
  * DRF `ProjectCreateSerializer` and `ProjectUpdateSerializer` must enforce the same numeric/choice bounds and raise `ValidationError` (HTTP `400`) if `enable_hybrid_search=True` is submitted with `storage_type != "postgres"` (coercing to `False` if `storage_type` changes away from `"postgres"` on update).

### 3.2 Vector Store Provisioning, Backfill & Dictionary Rebuild (`src/apps/documents/services.py`, `src/apps/documents/hybrid_search.py`)
* **FR-HYB-03 (Store Initialization):** Refactor `LlamaIndexIngestionPipeline.index_document()` to query `Project` prior to store instantiation and delegate to `get_vector_store(self.project_id, hybrid_search=..., text_search_config=...)` rather than calling `PGVectorStore.from_params(...)` directly. Update `get_vector_store(project_id, hybrid_search=None, text_search_config=None)` to:
  * Resolve `hybrid_search` and `text_search_config` from `Project` when `None` (defaulting to `hybrid_search=False`, `text_search_config="english"` if no matching `Project` row exists).
  * Validate `text_search_config in VALID_FTS_CONFIGS` (raising `ValueError` otherwise).
  * Pass `hybrid_search=bool(hybrid_search)` (and `text_search_config=text_search_config` when `hybrid_search=True`) into `PGVectorStore.from_params(...)`. `index_document()` does not execute DDL backfill directly.
* **FR-HYB-04 (Idempotent Schema Backfill & Dictionary Change Detection):** Implement `ensure_hybrid_search_schema(project_id: str, text_search_config: str) -> Dict[str, Any]` which:
  1. Validates `text_search_config` against `VALID_FTS_CONFIGS` (`ValueError` if invalid) and normalizes identifiers: `safe_table = get_safe_table_name(project_id).lower()`, `table_name = f"data_{safe_table}"`, and deterministic `idx_name = f"{safe_table}_idx"` (truncated/hashed deterministically to `<= 63` bytes).
  2. Connects using `settings.REMOTE_POSTGRES_CONFIG` with `connect_timeout=5`.
  3. Checks `information_schema.tables` for `table_name` in `current_schema()`. If absent (no documents uploaded), returns `{"status": "noop", "rebuilt": False}`.
  4. Queries `pg_attribute` / `pg_attrdef` (`pg_get_expr`) or `information_schema.columns` for column `text_search_tsv` and its generation expression, matching `f"'{text_search_config}'::regconfig"` or `f"'{text_search_config}'"` case-insensitively (treating `NULL` / non-generated columns as a mismatch), and inspects `pg_indexes` for existing GIN indexes on `text_search_tsv` to avoid creating duplicate GIN indexes.
  5. Executes column DDL in a transaction guarded by `pg_advisory_xact_lock(hashtext(table_name))`, `SET LOCAL lock_timeout = '5s'`, and `SET LOCAL statement_timeout = '30s'`:
     * **Missing column:** Adds `text_search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('<config>', COALESCE(text, ''))) STORED`, commits column DDL, and runs `CREATE INDEX CONCURRENTLY IF NOT EXISTS <idx_name> ON <table_name> USING GIN (text_search_tsv)` outside the transaction block (autocommit), returning `{"status": "created", "rebuilt": True}`.
     * **Existing column with different/non-generated dictionary:** Drops existing GIN index(es) on `text_search_tsv`, runs `ALTER TABLE <table_name> DROP COLUMN text_search_tsv` + `ADD COLUMN ... STORED` with `<config>`, commits, and creates `<idx_name>` via `CREATE INDEX CONCURRENTLY IF NOT EXISTS`, returning `{"status": "rebuilt", "rebuilt": True}`.
     * **Existing column with matching dictionary:** If a GIN index on `text_search_tsv` already exists, returns `{"status": "noop", "rebuilt": False}` without altering rows; if missing, creates it via `CREATE INDEX CONCURRENTLY IF NOT EXISTS` and returns `{"status": "ensured", "rebuilt": False}`.
  6. Rolls back on `psycopg2.Error`, closes the connection in `finally`, re-raises the DB error, and leaves existing chunk embeddings untouched.
* **FR-HYB-05 (Non-Destructive Toggle Off):** Setting `enable_hybrid_search=False` switches queries back to dense vector search immediately without dropping `text_search_tsv` or its GIN index, enabling instant toggle-back for A/B comparisons.

### 3.3 Custom Weighted RRF Retriever & Query-Path Integration (`src/apps/documents/hybrid_search.py`, `src/apps/decisions/services.py`, `src/apps/evaluate/unified_services.py`)
* **FR-HYB-06 (Custom `alpha`-Weighted RRF Fusion):**
  * Installed `llama-index-vector-stores-postgres` (`PGVectorStore._hybrid_query()`) logs `"postgres hybrid search does not support alpha parameter."` and concatenates `dense_results + sparse_results` without RRF.
  * Decouple retrieval config via a `HybridSearchConfig` dataclass (`enabled: bool`, `alpha: float = 0.5`, `sparse_top_k: int = 10`, `text_search_config: str = "english"`, plus `@classmethod def from_project(cls, project)`) inside `src/apps/documents/hybrid_search.py`.
  * Bypass built-in `hybrid` mode and implement:
    1. `sanitize_sparse_query(query: str, max_terms: int = 24) -> str`: strips `tsquery` metacharacters (`&`, `|`, `!`, `:`, `*`, `(`, `)`, `'`, `\`), preserves dotted/underscored identifiers (e.g., `14.2`, `ERR_502`), caps output to at most `max_terms` space-separated tokens, and returns `""` when empty/punctuation-only (leaving `|` OR-joining to `PGVectorStore._build_sparse_query()`).
    2. `fuse_rrf_nodes(dense_nodes: List[NodeWithScore], sparse_nodes: List[NodeWithScore], *, alpha: float = 0.5, top_k: int = 5, rrf_k: int = 60) -> List[NodeWithScore]`: computes 1-based rank fusion keyed by `getattr(n.node, "node_id", None) or getattr(n, "node_id", None)`:
       $$\text{score}(d) = (k + 1) \cdot \left(\frac{\alpha}{k + r_{\text{dense}}(d)} + \frac{1 - \alpha}{k + r_{\text{sparse}}(d)}\right)$$
       (omitting absent terms, scaling scores to `[0.0, 1.0]` for downstream cosine-range compatibility), retains dense `NodeWithScore` metadata first on duplicates, constructs new non-mutating `NodeWithScore` instances, excludes any candidate with `score <= 0.0` (preventing zero-weight leg leakage at `alpha=0.0`/`1.0`), and breaks score ties deterministically by `(dense_rank_or_inf, sparse_rank_or_inf, node_id)`.
    3. `retrieve_postgres_nodes(index: Any, query: str, *, dense_query: Optional[str] = None, top_k: int = 5, filters: Optional[MetadataFilters] = None, config: Optional[HybridSearchConfig] = None, project: Optional[Project] = None) -> Tuple[List[NodeWithScore], Dict[str, Any]]`:
       * Resolve effective config from `config`, else `HybridSearchConfig.from_project(project)` if `project` is provided, else disabled dense-only default (`enabled=False`).
       * When `enabled` is `False`, execute `index.as_retriever(vector_store_query_mode=VectorStoreQueryMode.DEFAULT, similarity_top_k=top_k, filters=filters)` using `dense_query or query`.
       * When `enabled` is `True`:
         * If `alpha > 0.0`, execute dense retrieval with `dense_query or query` (`VectorStoreQueryMode.DEFAULT`, `similarity_top_k=max(top_k * 2, 20)`, `filters=filters`). Skip dense retrieval when `alpha == 0.0`.
         * If `alpha < 1.0`, sanitize `query` with `sanitize_sparse_query(query)`. If empty `""`, skip sparse retrieval (`sparse_hits=0`, `fallback_to_dense=False`). Otherwise execute `index.as_retriever(vector_store_query_mode=VectorStoreQueryMode.SPARSE, sparse_top_k=cfg.sparse_top_k, filters=filters)` passing the sanitized string. Skip sparse retrieval when `alpha == 1.0`.
         * Fuse results via `fuse_rrf_nodes(...)` and return `(nodes[:top_k], metadata)` where `metadata` is `{"dense_hits": int, "sparse_hits": int, "fused_count": int, "fallback_to_dense": bool, "latency_ms": float}`.
* **FR-HYB-07 (Query Pipeline, Decisions API 2.3, HyDE & Synthesis Integration):**
  * Both `execute_postgres_rag_with_decisions()` (`src/apps/decisions/services.py`) and `retrieve_project_chunks()` (`src/apps/evaluate/unified_services.py`) must pass `hybrid_search=getattr(project, "enable_hybrid_search", None)` and `text_search_config=getattr(project, "hybrid_text_search_config", None)` to `get_vector_store()`.
  * In `execute_postgres_rag_with_decisions()` (synchronous execution path):
    * When `enable_hybrid_search=False`: keep existing `_build_query_engine()` flow unchanged.
    * When `enable_hybrid_search=True`: construct `dense_query = f"Query: {effective_query}\n\nReference Context: {hyde_passage}"` if `use_hyde` produces a non-empty `hyde_passage` (bypassed on `DIRECT_LOOKUP`), else `effective_query`; pass raw `query` (never `System Context: ...` or HyDE prose) to sparse retrieval; trigger unfiltered fallback (`filters=None`) when `not nodes or metadata["dense_hits"] == 0`; synthesize responses via `llama_index.core.response_synthesizers.get_response_synthesizer(llm=llm, response_mode=mode)` preserving `Project.response_mode` (`compact`, `refine`, `tree_summarize`), a LlamaIndex `Response` object (`response.source_nodes` consumed by `src/apps/chat/views.py`), and `"5432"`/`"psycopg"`/`"ollama"`/`"11434"` `RuntimeError` translation; preserve CRAG `_broadened_retrieve(rewritten_q)` via `retrieve_postgres_nodes(..., dense_query=rewritten_q, top_k=5, filters=None, config=cfg)` and post-retrieval `verified_corrections.md` prepending.
* **FR-HYB-08 (Unified Evaluation & Telemetry Parity):**
  * Wire `retrieve_postgres_nodes()` into `retrieve_project_chunks()` (`src/apps/evaluate/unified_services.py`), preserving `build_pre_retrieval_metadata_filters()` + unfiltered fallback (`not nodes or meta["dense_hits"] == 0`).
  * Record `hybrid_search_enabled` (`bool`, `False` on non-Postgres projects), `hybrid_search_alpha` (`float`), `hybrid_sparse_top_k` (`int`), and `hybrid_text_search_config` (`str`) in `build_project_config_snapshot()` (`EvalRun.config_snapshot`). Update `templates/dashboard/partials/evaluate_run_detail.html` to read snapshot keys via `.get()` for backward compatibility with legacy runs and display an inline `<small>` badge (`Hybrid: ON (α=..., k=..., cfg=...)` or `Hybrid: OFF`).
  * Append a `retrieval.hybrid_search` span to `decision_spans` / `RAGTraceLog.spans` via `_make_decision_span("retrieval.hybrid_search", ...)` (producing `span_id`, `span_type`, `start_time`, `end_time`, `duration_ms`, `status`, and `details`) whenever `enable_hybrid_search=True` executes (including unfiltered fallback and CRAG calls).

### 3.4 UI, Admin & API Controls
* **FR-HYB-09 (Dashboard Parameters Tab, Create Modal & Django Admin):**
  * **Project Parameters (`templates/dashboard/partials/parameters.html`):** Whenever `project.storage_type == "postgres"` (covering Postgres and Website projects), render a **"Hybrid Search (Vector + Keyword)"** checkbox (`name="enable_hybrid_search"`), an HTML `<details>` collapsible panel containing `hybrid_search_alpha` (`<input type="number" min="0" max="1" step="0.05">`), `hybrid_sparse_top_k` (`<input type="number" min="1" max="50">`), and `hybrid_text_search_config` (`<select>` with helper text explaining each field's valid range and retrieval effect), plus an amber warning banner rendering `{% if hybrid_search_warning %}`. Reject invalid POST numeric/choice inputs cleanly via inline error/warning feedback in `project_parameters_view`.
  * **Create Project Modal (`templates/dashboard/partials/create_project_modal.html`, `src/apps/projects/views.py`):** Inside `#modal-postgres-params`, render an **Enable Hybrid Search** checkbox (`name="enable_hybrid_search"`) alongside **Enable Adaptive HyDE**, and persist it across both `storage_type == "postgres"` and `storage_type == "website"` branches of `create_project()`.
  * **Django Admin (`src/apps/projects/admin.py`):** Expose the four fields under `ProjectAdmin.fieldsets` (`"Parameters"`), enforce non-Postgres coercion in `ProjectAdminForm.clean()`, and call `sync_project_hybrid_schema()` inside `ProjectAdmin.save_model()`, surfacing failures via `self.message_user(request, warning, level=messages.WARNING)`.
* **FR-HYB-10 (Save-Time Backfill Failure Behavior):**
  * Centralize save-time schema preparation in `sync_project_hybrid_schema(project, previous_config=None) -> Optional[str]` inside `src/apps/projects/` and invoke it across `project_parameters_view`, `create_project()`, `ProjectAdmin.save_model()`, and `ProjectViewSet.create()`/`update()` whenever `enable_hybrid_search=True`.
  * On success with `status in {"created", "rebuilt", "ensured"}`, display confirmation (*"Full-text search index ready — no re-embedding required"*).
  * If backfill fails (e.g., `lock_timeout = '5s'`, `statement_timeout`, or Postgres unreachable):
    * **Initial enable:** Persist `enable_hybrid_search=True` and return a non-fatal warning (`hybrid_search_warning`), relying on query-time fail-open to dense retrieval (`NFR-HYB-01`).
    * **Dictionary change on existing table:** Preserve the previous `hybrid_text_search_config` value in Django rather than committing an unbacked dictionary change that diverges from `text_search_tsv`, and return `hybrid_search_warning`.
* **FR-HYB-11 (REST API & OpenAPI Sync):**
  * Expose and validate all four fields on `ProjectSerializer`, `ProjectCreateSerializer`, and `ProjectUpdateSerializer` (`/api/projects/`, `/api/projects/<id>/`) governed by `IsAdminOrProjectReadOnly`.
  * Override `ProjectViewSet.create()` and `ProjectViewSet.update()` (covering `PUT`/`PATCH`) in `src/apps/projects/api_views.py` to invoke `sync_project_hybrid_schema()` after saving and include `"hybrid_search_warning": warning` in `response.data` only when a warning is returned.
  * Update `Documentation/API/external_swagger.yaml` (`components.schemas.Project`) and `Documentation/API/swgger.yaml` (`Project`, `ProjectCreate`, `ProjectUpdate`, and optional `hybrid_search_warning` on `POST /projects/` and `PUT`/`PATCH /projects/{id}/` responses) in the same task.

---

## 4. Non-Functional Requirements

* **NFR-HYB-01 (Fail-Open Resilience):** If sparse FTS query execution fails at query time (e.g., missing `text_search_tsv` column, `to_tsquery` error, or temporary lock), log a warning via `logging.getLogger(__name__)`, record `fallback_to_dense=True` in the `retrieval.hybrid_search` span, and return dense retrieval results without raising an unhandled exception or returning HTTP 500.
* **NFR-HYB-02 (Staging Latency Target):** With the GIN index in place, PostgreSQL sparse query + in-memory RRF merge targets **< 30ms** overhead at P95 on tables up to 100k chunks, monitored in staging/production telemetry via `retrieval.hybrid_search` (`latency_ms`) rather than offline mocked unit tests.
* **NFR-HYB-03 (SQL Injection & DoS Prevention):** Table names must come strictly from `get_safe_table_name(project_id).lower()`, FTS dictionaries from `VALID_FTS_CONFIGS`, SQL identifiers/literals formatted with `psycopg2.sql.Identifier` / `psycopg2.sql.Literal`, and `sanitize_sparse_query()` capped at `max_terms=24`.
* **NFR-HYB-04 (Offline Testing):** All unit tests must run under `DJANGO_ENV=testing` (in-memory SQLite) with mocked `psycopg2` and `PGVectorStore` boundaries.

---

## 5. Success Criteria

1. **Weighted RRF Accuracy:** With `enable_hybrid_search=True`, `retrieve_postgres_nodes()` fuses dense and sparse ranks via `alpha`-weighted RRF ($k=60$, normalized scores in `[0.0, 1.0]`, zero-weight legs skipped) and surfaces exact lexical matches in top-$K$ without exceeding `top_k` results.
2. **Sparse Query Cleanliness:** System prompts and HyDE prose never enter sparse `to_tsquery` execution.
3. **Existing Project Backfill & Dictionary Rebuild:** Enabling `enable_hybrid_search=True` on an already-indexed Postgres project adds `text_search_tsv` + GIN index (`CONCURRENTLY`) without re-embedding; changing `hybrid_text_search_config` rebuilds `text_search_tsv` + GIN index (or retains the prior config on DDL failure).
4. **Instant Toggle-Off:** Disabling `enable_hybrid_search` reverts queries to dense-only search without deleting indexed rows or FTS columns.
5. **Backend Lock:** Non-Postgres projects (`google`, `local`) coerce `enable_hybrid_search=False` in model/Admin saves and reject `enable_hybrid_search=True` in DRF create/update payloads with HTTP 400.
6. **Fail-Open Safety:** Save-time schema errors surface a non-fatal warning (`hybrid_search_warning`), and query-time FTS errors fall back to dense retrieval with zero unhandled exceptions or HTTP 500s.
7. **Evaluation & Telemetry Parity:** `EvalRun.config_snapshot` stores `hybrid_search_enabled`, `hybrid_search_alpha`, `hybrid_sparse_top_k`, and `hybrid_text_search_config` (displayed in Run Detail with `.get()` fallback), and `RAGTraceLog.spans` records `retrieval.hybrid_search` via `_make_decision_span()`.
8. **Verification Gate:** All unit tests, regression tests, OpenAPI YAML parse checks, and `.venv/bin/python manage.py check -v 0` pass.

---

## 6. Risks, Limits & Mitigations

| Risk / Limit | Impact | Mitigation |
| :--- | :--- | :--- |
| **Schema Rewrite & Lock on Large Tables (Scale Limit):** `ALTER TABLE ... ADD/DROP COLUMN ... STORED` rewrites the table while holding `ACCESS EXCLUSIVE` for the column update duration, after which `CREATE INDEX` without `CONCURRENTLY` would block writes. Targeted scale ceiling is 100k chunks (~30–80% extra disk/WAL for `STORED` `tsvector` + GIN). | High | Serialize DDL with `pg_advisory_xact_lock`, set `connect_timeout=5`, `SET LOCAL lock_timeout = '5s'`, and `SET LOCAL statement_timeout = '30s'` for column DDL, then execute `CREATE INDEX CONCURRENTLY IF NOT EXISTS` outside the transaction. Retain prior `hybrid_text_search_config` if a dictionary rebuild fails. |
| **Dictionary Mismatch (Non-English Docs):** Using `"english"` stemming on Greek or mixed-language content reduces FTS recall. | Medium | Expose `hybrid_text_search_config` (`english`, `simple`, `greek`, `spanish`) and rebuild `text_search_tsv` when changed. |
| **Metadata Filter + Sparse OR-Match Dilution:** Strict `2.3` metadata filters yielding 0 dense hits can still match incidental common words via OR `to_tsquery`, preventing zero-hit fallback; very long queries risk bitmap-scan CPU spikes. | Medium | Trigger unfiltered fallback whenever `not nodes or dense_hits == 0`, and cap `sanitize_sparse_query()` to `max_terms=24` tokens. |
| **SQL Injection Surface in Dynamic DDL:** Dynamic table/dictionary names in raw `psycopg2` DDL pose injection risk if unchecked. | High | Derive tables solely from `get_safe_table_name(project_id).lower()`, allowlist dictionaries via `VALID_FTS_CONFIGS`, and bind identifiers/literals via `psycopg2.sql.Identifier` / `Literal`. |
| **LlamaIndex `PGVectorStore` Built-In Hybrid Limitation:** Built-in `vector_store_query_mode="hybrid"` ignores `alpha` and returns concatenated dense + sparse lists. | High | Bypass `_hybrid_query` and execute separate `DEFAULT` + `SPARSE` retrievals fused via custom normalized `alpha`-weighted RRF truncated to `top_k`. |

---

## Detailed Implementation Plan

### Target File Allowlist
* **Models, Admin, Views, API, Migrations:** `src/apps/projects/models.py`, `src/apps/projects/migrations/*.py`, `src/apps/projects/admin.py`, `src/apps/projects/views.py`, `src/apps/projects/serializers.py`, `src/apps/projects/api_views.py`
* **Documents & Retrieval:** `src/apps/documents/hybrid_search.py` (new), `src/apps/documents/services.py`
* **Decisions & Evaluation:** `src/apps/decisions/services.py`, `src/apps/evaluate/unified_services.py`
* **Templates & OpenAPI:** `templates/dashboard/partials/parameters.html`, `templates/dashboard/partials/create_project_modal.html`, `templates/dashboard/partials/evaluate_run_detail.html`, `Documentation/API/external_swagger.yaml`, `Documentation/API/swgger.yaml`
* **Unit Tests:** `Testing/unit/projects/test_hybrid_search_models.py`, `Testing/unit/documents/test_hybrid_search.py`, `Testing/unit/decisions/test_hybrid_search_integration.py`, `Testing/unit/evaluate/test_hybrid_search_eval.py`, `Testing/unit/api/test_projects_hybrid_search_api.py`

### Coding & Verification Standards
* Follow PEP 8, double quotes, f-strings, explicit type hints and docstrings on non-trivial functions, and configure LlamaIndex `Settings.embed_model` and `Settings.llm` explicitly.
* OpenAPI YAML check: `.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]"`

### Phase 1: Model, Schema Backfill & Custom Weighted RRF Retriever
1. **Model & Migration (`src/apps/projects/models.py`, `src/apps/projects/migrations/*.py`):**
   * Add `enable_hybrid_search`, `hybrid_search_alpha`, `hybrid_sparse_top_k`, and `hybrid_text_search_config` (`HYBRID_TEXT_SEARCH_CONFIG_CHOICES`) on `Project`.
   * Enforce field-keyed `ValidationError` bounds (including rejecting `NaN`/`Infinity`) and coerce `enable_hybrid_search = False` when `storage_type != "postgres"` in both `Project.clean()` and `Project.save()`.
   * Create Django migration (`.venv/bin/python manage.py makemigrations projects`).
2. **Hybrid Retrieval & DDL Module (`src/apps/documents/hybrid_search.py`):**
   * Define `VALID_FTS_CONFIGS = {"english", "simple", "greek", "spanish"}` and `HybridSearchConfig` dataclass (`from_project`).
   * Implement `ensure_hybrid_search_schema(project_id, text_search_config)` using `get_safe_table_name(project_id).lower()`, 63-byte-bounded `<safe_table>_idx`, `connect_timeout=5`, `pg_advisory_xact_lock`, `SET LOCAL lock_timeout = '5s'`, `SET LOCAL statement_timeout = '30s'`, `current_schema()`, `generation_expression` `::regconfig` check, `pg_indexes` inspection, `CREATE INDEX CONCURRENTLY IF NOT EXISTS` in autocommit, full status dicts (`noop`/`created`/`rebuilt`/`ensured`), and `finally` cleanup.
   * Implement `sanitize_sparse_query(query, max_terms=24) -> str`, `fuse_rrf_nodes(...) -> List[NodeWithScore]` (normalized `[0.0, 1.0]`, deterministic tie-breaker, drop `<= 0.0`), and `retrieve_postgres_nodes(...) -> Tuple[List[NodeWithScore], Dict[str, Any]]` with `alpha` short-circuiting and fail-open fallback.
3. **Vector Store Provisioning (`src/apps/documents/services.py`):**
   * Update `get_vector_store(project_id, hybrid_search=None, text_search_config=None)` (missing-`Project` defaults `False`/`"english"`, validates `VALID_FTS_CONFIGS`) and refactor `LlamaIndexIngestionPipeline.index_document()` to resolve `Project` first and call `get_vector_store(...)`.
* **Phase 1 Verification Checkpoint:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/documents/ -q --tb=short` and `.venv/bin/python manage.py check -v 0`.

### Phase 2: Query, Decisions, Unified Evaluation & Telemetry Integration
4. **Decisions & Chat RAG Execution (`src/apps/decisions/services.py`):**
   * Keep `_build_query_engine()` when `enable_hybrid_search=False`; when `True`, pass `HybridSearchConfig` + `retrieve_postgres_nodes()` inside `execute_postgres_rag_with_decisions()` so dense retrieval receives `hyde_passage` / `effective_query` and sparse retrieval receives only sanitized raw `query`.
   * Synthesize via `get_response_synthesizer(llm=llm, response_mode=mode)` returning a LlamaIndex `Response` (`response.source_nodes` preserved for `src/apps/chat/views.py`), preserve `"5432"/"psycopg"/"ollama"/"11434"` `RuntimeError` translation, preserve Decisions API 2.3 `MetadataFilters` + unfiltered fallback (`not nodes or dense_hits == 0`), route CRAG `_broadened_retrieve(rewritten_q)` through `retrieve_postgres_nodes()`, preserve `verified_corrections.md` prepending, and append `_make_decision_span("retrieval.hybrid_search", ...)` to `decision_spans`.
5. **Unified Evaluation (`src/apps/evaluate/unified_services.py`, `templates/dashboard/partials/evaluate_run_detail.html`):**
   * Update `retrieve_project_chunks()` to pass hybrid kwargs to `get_vector_store()`, preserve `build_pre_retrieval_metadata_filters()` + unfiltered fallback (`not nodes or dense_hits == 0`), and call `retrieve_postgres_nodes()`.
   * Add `hybrid_search_enabled`, `hybrid_search_alpha`, `hybrid_sparse_top_k`, and `hybrid_text_search_config` to `build_project_config_snapshot()`, and display the Hybrid Search status badge safely via `.get()` in `templates/dashboard/partials/evaluate_run_detail.html`.
* **Phase 2 Verification Checkpoint:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/evaluate/ -q --tb=short` and `.venv/bin/python manage.py check -v 0`.

### Phase 3: UI, Admin, REST API & OpenAPI Sync
6. **Shared Helper, Dashboard UI & Django Admin (`src/apps/projects/`, `templates/dashboard/partials/`):**
   * Add shared `sync_project_hybrid_schema(project, previous_config=None) -> Optional[str]` helper (preserving previous `hybrid_text_search_config` if dictionary rebuild fails).
   * Add Hybrid Search toggle + `<details>` tuning controls (`Alpha`, `Sparse Top-K`, `Language Dictionary` with valid-range helper text) + amber `hybrid_search_warning` banner to `templates/dashboard/partials/parameters.html` (rendered whenever `storage_type == "postgres"`).
   * Add **Enable Hybrid Search** checkbox inside `#modal-postgres-params` in `templates/dashboard/partials/create_project_modal.html` and persist it across both `postgres` and `website` branches of `create_project()` (`src/apps/projects/views.py`).
   * Call `sync_project_hybrid_schema()` on save when `enable_hybrid_search=True` in `project_parameters_view`, `create_project()`, and `ProjectAdmin.save_model()` (`src/apps/projects/admin.py`, with `ProjectAdmin.fieldsets["Parameters"]`, `ProjectAdminForm.clean()`, and `messages.WARNING`).
7. **DRF API & OpenAPI (`src/apps/projects/serializers.py`, `src/apps/projects/api_views.py`, `Documentation/API/`):**
   * Expose and validate all four fields across `ProjectSerializer`, `ProjectCreateSerializer`, and `ProjectUpdateSerializer` (`HTTP 400` on `enable_hybrid_search=True` for non-Postgres).
   * Override `ProjectViewSet.create()` and `ProjectViewSet.update()` to invoke `sync_project_hybrid_schema()` and inject `"hybrid_search_warning"` into `response.data` on backfill failure.
   * Update `Documentation/API/external_swagger.yaml` (`components.schemas.Project`) and `Documentation/API/swgger.yaml` (`Project`, `ProjectCreate`, `ProjectUpdate`, and optional `hybrid_search_warning` write response field).
* **Phase 3 Verification Checkpoint:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/api/ -q --tb=short` and OpenAPI YAML parse check.

### Phase 4: Full Verification
8. **Unit, Regression & Check Suite:**
   * Implement tests covering all Section 4 / Phases 1–3 scenarios across `Testing/unit/projects/test_hybrid_search_models.py`, `Testing/unit/documents/test_hybrid_search.py`, `Testing/unit/decisions/test_hybrid_search_integration.py`, `Testing/unit/evaluate/test_hybrid_search_eval.py`, and `Testing/unit/api/test_projects_hybrid_search_api.py`.
   * Run:
     * `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short`
     * `.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]"`
     * `.venv/bin/python manage.py check -v 0`
