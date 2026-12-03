# Task Breakdown: PostgreSQL Hybrid Search (`Task 1`)

*Spec:* [prd_task_1_postgresql_hybrid_search.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/prd_task_1_postgresql_hybrid_search.md)
*Plan:* [plan.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/plan.md)

## Phase 1: Foundation

- [x] **Task 1: Project Model Fields, Validation & Migration**
  - **Description:** Add `enable_hybrid_search`, `hybrid_search_alpha`, `hybrid_sparse_top_k`, and `hybrid_text_search_config` (`HYBRID_TEXT_SEARCH_CONFIG_CHOICES`) to `Project`, enforce field-keyed `ValidationError` bounds (rejecting `NaN`/`Infinity`) in `clean()`, coerce `enable_hybrid_search = False` for non-Postgres in `clean()` and `save()`, and generate Django migration.
  - **Acceptance:** Default field values match spec; invalid alpha/sparse_top_k/config raise field-keyed `ValidationError`; `storage_type != "postgres"` coerces `enable_hybrid_search=False` in both `clean()` and `save()`; `makemigrations --check --dry-run` passes.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/test_hybrid_search_models.py -q --tb=short`
  - **Files:** `src/apps/projects/models.py`, `src/apps/projects/migrations/*.py`, `Testing/unit/projects/test_hybrid_search_models.py`
  - **Scope:** Small (3 files)

- [x] **Task 2: Custom Weighted RRF Retriever & Schema DDL Module**
  - **Description:** Create `src/apps/documents/hybrid_search.py` with `VALID_FTS_CONFIGS`, `HybridSearchConfig`, `sanitize_sparse_query()`, `fuse_rrf_nodes()`, `retrieve_postgres_nodes()`, and `ensure_hybrid_search_schema()` using normalized `[0.0, 1.0]` RRF scores, 63-byte lowercase GIN index names, `pg_advisory_xact_lock`, `lock_timeout='5s'`, `statement_timeout='30s'`, `CREATE INDEX CONCURRENTLY`, and fail-open dense fallback.
  - **Acceptance:** RRF fusion, tie-breaking, zero-weight short-circuiting, operator stripping + 24-term cap, DDL states (`noop`, `created`, `rebuilt`, `ensured`), and sparse error fail-open pass all mocked unit tests.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/documents/test_hybrid_search.py -q --tb=short`
  - **Files:** `src/apps/documents/hybrid_search.py`, `Testing/unit/documents/test_hybrid_search.py`
  - **Scope:** Small (2 files)

- [x] **Task 3: Vector Store Provisioning & Ingestion Consolidation**
  - **Description:** Update `get_vector_store(project_id, hybrid_search=None, text_search_config=None)` with `Project` resolution, missing-project defaults, and `VALID_FTS_CONFIGS` validation; refactor `LlamaIndexIngestionPipeline.index_document()` to query `Project` first and delegate store creation to `get_vector_store()`.
  - **Acceptance:** `get_vector_store()` passes `hybrid_search` (and `text_search_config` when enabled) to `PGVectorStore.from_params()`; `index_document()` reuses `get_vector_store()`.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/documents/test_hybrid_search.py -q --tb=short`
  - **Files:** `src/apps/documents/services.py`, `Testing/unit/documents/test_hybrid_search.py`
  - **Scope:** Small (2 files)

### Checkpoint 1: Foundation
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/documents/ -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` passes
- [x] `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` passes

## Phase 2: Query, Decisions & Evaluation Integration

- [x] **Task 4: Decisions & Chat RAG Execution Integration**
  - **Description:** Wire `HybridSearchConfig`, `get_vector_store()` hybrid params, and `retrieve_postgres_nodes()` into `execute_postgres_rag_with_decisions()` for `enable_hybrid_search=True` (keeping `_build_query_engine()` when `False`), preserving `get_response_synthesizer` (`Response` + `response_mode`), `RuntimeError` translation, Decisions 2.3 fallback (`not nodes or dense_hits == 0`), CRAG `_broadened_retrieve()`, `verified_corrections.md`, and `_make_decision_span("retrieval.hybrid_search", ...)`.
  - **Acceptance:** HyDE/system prompt never enter sparse retrieval; `Response` with `source_nodes` and telemetry span emitted accurately; dense-only projects unchanged.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_hybrid_search_integration.py -q --tb=short`
  - **Files:** `src/apps/decisions/services.py`, `Testing/unit/decisions/test_hybrid_search_integration.py`
  - **Scope:** Small (2 files)

- [x] **Task 5: Unified Evaluation Dispatch, Config Snapshot & Run Detail Badge**
  - **Description:** Update `retrieve_project_chunks()` to pass hybrid kwargs to `get_vector_store()` and call `retrieve_postgres_nodes()` preserving filter fallback, record all four hybrid config fields in `build_project_config_snapshot()`, and display `Hybrid: ON / OFF` safely in `templates/dashboard/partials/evaluate_run_detail.html`.
  - **Acceptance:** Evaluation retrieval uses weighted RRF when enabled; snapshot records hybrid config (`False` for non-Postgres); `evaluate_run_detail.html` renders current and legacy runs cleanly.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate/test_hybrid_search_eval.py -q --tb=short`
  - **Files:** `src/apps/evaluate/unified_services.py`, `templates/dashboard/partials/evaluate_run_detail.html`, `Testing/unit/evaluate/test_hybrid_search_eval.py`
  - **Scope:** Small (3 files)

### Checkpoint 2: Query & Evaluation
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/evaluate/ -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` passes

## Phase 3: UI, Admin, REST API & OpenAPI Sync

- [x] **Task 6: Shared Backfill Helper, Dashboard UI, Create Modal & Django Admin**
  - **Description:** Create `src/apps/projects/hybrid_services.py` (`sync_project_hybrid_schema()` retaining prior config on rebuild failure), add Postgres/Website Hybrid Search controls + amber warning banner to `parameters.html` and `create_project_modal.html`, parse/validate across `project_parameters_view` and both `postgres`/`website` branches of `create_project()`, and wire `ProjectAdmin`.
  - **Acceptance:** UI controls visible only for Postgres/Website projects; create modal persists toggle; backfill confirmation/warning banners and Admin `messages.WARNING` render as specified; dictionary change rollback on DDL failure works.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ -q --tb=short`
  - **Files:** `src/apps/projects/hybrid_services.py`, `src/apps/projects/views.py`, `src/apps/projects/admin.py`, `templates/dashboard/partials/parameters.html`, `templates/dashboard/partials/create_project_modal.html`, `Testing/unit/projects/test_hybrid_search_views.py`
  - **Scope:** Medium (6 files)

- [x] **Task 7: DRF Serializers, `ProjectViewSet` Warning Payload & OpenAPI Sync**
  - **Description:** Add and validate all four Hybrid Search fields across `ProjectSerializer`, `ProjectCreateSerializer`, and `ProjectUpdateSerializer` (HTTP `400` if enabled on non-Postgres), override `ProjectViewSet.create()` and `update()` to invoke `sync_project_hybrid_schema()` and inject `"hybrid_search_warning"` on failure, and update `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.
  - **Acceptance:** Serializer bounds and non-Postgres 400 validation pass; API create/update return `"hybrid_search_warning"` only on DDL failure and revert dictionary on rebuild failure; OpenAPI YAML files parse cleanly.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/api/test_projects_hybrid_search_api.py -q --tb=short`
  - **Files:** `src/apps/projects/serializers.py`, `src/apps/projects/api_views.py`, `Documentation/API/external_swagger.yaml`, `Documentation/API/swgger.yaml`, `Testing/unit/api/test_projects_hybrid_search_api.py`
  - **Scope:** Medium (5 files)

### Checkpoint 3: Full Verification
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
- [x] `.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]"` passes
- [x] `.venv/bin/python manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass
