# Task Breakdown: Post-Retrieval Reranking Pipeline (`Task 2`)

*Spec:* [prd_task_2_post_retrieval_reranking_pipeline.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/prd_task_2_post_retrieval_reranking_pipeline.md)
*Plan:* [plan_task_2_reranking.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/plan_task_2_reranking.md)

## Phase 1: Foundation

- [x] **Task 1: Project Reranking Fields, Validation & Migration**
  - **Description:** Add `RERANKER_PROVIDER_CHOICES` and the five reranking fields (`enable_reranking`, `reranker_provider`, `rerank_initial_top_k`, `rerank_top_n`, `rerank_min_score`) to `Project`, enforce field-keyed `ValidationError` bounds (including `rerank_top_n <= rerank_initial_top_k` and finite `0.0..4.0`) in `clean()`, coerce `enable_reranking=False` for non-Postgres in `clean()` and `save()`, and generate migration.
  - **Acceptance:** Default values match spec; invalid provider/bounds/NaN/Inf/`top_n > initial_top_k` raise field-keyed `ValidationError`; `storage_type != "postgres"` coerces `enable_reranking=False` in `clean()` and `save()`; `makemigrations --check --dry-run` passes.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/test_reranking_models.py -q --tb=short`
  - **Files:** `src/apps/projects/models.py`, `src/apps/projects/migrations/*.py`, `Testing/unit/projects/test_reranking_models.py`
  - **Scope:** Small (3 files)

- [x] **Task 2: LiteLLM Router Optional `timeout` & `response_format` Support**
  - **Description:** Extend `_build_completion_kwargs()` and `generate_llm_response()` in `src/apps/chat/llm_router.py` with optional `timeout: float = 60.0` and `response_format: Optional[Dict[str, Any]] = None` kwargs while preserving defaults when omitted.
  - **Acceptance:** Default `timeout=60` and omitted `response_format` remain unchanged; explicit `timeout=8.0` and `response_format={"type": "json_object"}` pass through to `litellm.completion`; `disable_thinking=True` attaches `extra_body={"thinking": False}` on local models.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat/ -q --tb=short`
  - **Files:** `src/apps/chat/llm_router.py`, `Testing/unit/chat/test_llm_router_rerank_kwargs.py`
  - **Scope:** Small (2 files)

- [x] **Task 3: Batched Reranking Service & `ProjectRerankPostprocessor`**
  - **Description:** Create `src/apps/decisions/reranker.py` implementing `RerankConfig`, Decisions (`gemini-decision-1`, `timeout=8.0`) & LiteLLM (`project.llm_model`, JSON mode, `timeout=8.0`) adapters, `rerank_chunks()`, and `ProjectRerankPostprocessor(BaseNodePostprocessor)` with `<= 1` node skip, 1,500-char chunk truncation, non-mutating `NodeWithScore` copies, `min_score` top-1 fallback, partial-score `0.0` handling, and `FAIL_OPEN`.
  - **Acceptance:** Decisions and LiteLLM providers score, sort, tie-break, threshold, fallback, slice, and fail open accurately without mutating input nodes; `<= 1` node skips API calls (`SKIPPED`); `ProjectRerankPostprocessor` works with Pydantic v2 and records `last_metadata`.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_reranker.py -q --tb=short`
  - **Files:** `src/apps/decisions/reranker.py`, `Testing/unit/decisions/test_reranker.py`
  - **Scope:** Small (2 files)

### Checkpoint 1: Foundation
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/chat/ Testing/unit/decisions/ -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass

## Phase 2: Query Pipeline, Evaluation & Monitor Waterfall

- [x] **Task 4: Unified Rerank Retrieval, Pre-Synthesis CRAG & `RERANKING` Span**
  - **Description:** Update `src/apps/decisions/services.py` so `enable_reranking=True` routes both `hybrid=OFF` and `hybrid=ON` through `retrieve_postgres_nodes(top_k=rerank_initial_top_k)` → `ProjectRerankPostprocessor(query_str=query)` → pre-synthesis `2.5 CRAG` (with `post_merge_fn` reranking merged pools against raw `query`) → pinned `verified_corrections.md` → single `get_response_synthesizer()` call, while emitting `RERANKING` spans and leaving `OFF/OFF` `_build_query_engine()` untouched.
  - **Acceptance:** All 4 `(hybrid, reranking)` combinations work independently; raw `query` (never `System Context:` or HyDE) scores chunks; CRAG runs once before synthesis and reranks merged pools on rewrite; `verified_corrections.md` stays pinned outside reranking; `RERANKING` spans record required details.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ -q --tb=short`
  - **Files:** `src/apps/decisions/services.py`, `Testing/unit/decisions/test_reranking_integration.py`
  - **Scope:** Small (2 files)

- [x] **Task 5: Unified Evaluation Parity & Run Detail Badge**
  - **Description:** Integrate `RerankConfig` and `ProjectRerankPostprocessor` into `retrieve_project_chunks()` (fetching `max(initial_top_k, top_k)`, capping at `min(top_n, top_k)`, keeping `verified_corrections.md` pinned) and `build_project_config_snapshot()` in `src/apps/evaluate/unified_services.py`, and add a safe `.get()`-compatible `Rerank:` badge in `templates/dashboard/partials/evaluate_run_detail.html`.
  - **Acceptance:** `retrieve_project_chunks()` applies reranking when enabled and makes zero reranker calls when disabled; `build_project_config_snapshot()` captures all 5 reranking fields; `evaluate_run_detail.html` renders `Rerank: ON/OFF` cleanly including legacy runs.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate/ -q --tb=short`
  - **Files:** `src/apps/evaluate/unified_services.py`, `templates/dashboard/partials/evaluate_run_detail.html`, `Testing/unit/evaluate/test_reranking_eval.py`
  - **Scope:** Medium (3 files)

- [x] **Task 6: Monitor Waterfall Styling & Span Drawer Details**
  - **Description:** Add `.type-reranking` / `.bar-reranking` CSS classes in `static/css/monitor_waterfall.css` and update `templates/dashboard/partials/monitor_inspector.html` to display `s.name` (fallback `s.span_id`) and render `s.details` inside `.span-drawer`.
  - **Acceptance:** Monitor inspector renders `RERANKING` spans with `retrieval.rerank` label and drawer details while preserving legacy span fallback to `span_id`.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/telemetry/ -q --tb=short`
  - **Files:** `static/css/monitor_waterfall.css`, `templates/dashboard/partials/monitor_inspector.html`, `Testing/unit/telemetry/test_monitor_reranking_span.py`
  - **Scope:** Medium (3 files)

### Checkpoint 2: Pipeline, Evaluation & Telemetry
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/evaluate/ Testing/unit/telemetry/ -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` passes

## Phase 3: UI, Admin & API Controls

- [x] **Task 7: Dashboard Parameters Tab, Create Project Modal & Django Admin**
  - **Description:** Expose Reranking toggle and collapsible `<details>` tuning controls in `templates/dashboard/partials/parameters.html`, handle owner POST + cross-field inline validation warnings in `project_parameters_view()`, add `enable_reranking` checkbox in `create_project_modal.html` + `_create_postgres_project_from_post()`, and expose/coerce all 5 fields in `ProjectAdmin` / `ProjectAdminForm`.
  - **Acceptance:** Postgres/Website projects show and persist reranking controls (invalid inputs emit warning banner without saving invalid values); Google projects hide controls and coerce `enable_reranking=False`; Django Admin handles partial posts and non-Postgres coercion.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ -q --tb=short`
  - **Files:** `src/apps/projects/views.py`, `src/apps/projects/admin.py`, `templates/dashboard/partials/parameters.html`, `templates/dashboard/partials/create_project_modal.html`, `Testing/unit/projects/test_reranking_ui_admin.py`
  - **Scope:** Medium (5 files)

- [x] **Task 8: DRF Serializers & OpenAPI YAML Sync**
  - **Description:** Add `RERANKING_FIELDS` and `_RerankingValidationMixin` to `src/apps/projects/serializers.py` across `ProjectSerializer`, `ProjectCreateSerializer`, and `ProjectUpdateSerializer` (including `self.instance` cross-field checks on `PATCH` and HTTP `400` on non-Postgres `enable_reranking=True`), and synchronize `Documentation/API/external_swagger.yaml` & `Documentation/API/swgger.yaml`.
  - **Acceptance:** API CRUD validates all constraints (including partial `PATCH`), rejects non-Postgres `enable_reranking=True` with HTTP `400`, enforces `IsAdminOrProjectReadOnly`, and both OpenAPI YAML files parse cleanly with all 5 fields.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/api/ -q --tb=short`
  - **Files:** `src/apps/projects/serializers.py`, `Documentation/API/external_swagger.yaml`, `Documentation/API/swgger.yaml`, `Testing/unit/api/test_projects_reranking_api.py`
  - **Scope:** Medium (4 files)

## Phase 4: Full Verification

- [x] **Task 9: Full Unit, Regression & System Verification Gate**
  - **Description:** Execute full unit and regression suites, OpenAPI YAML parse check, Django check, and migration dry-run check, then mark all checklist items complete.
  - **Acceptance:** 100% pass across all unit tests, regression tests, OpenAPI YAML parse, `manage.py check -v 0`, and `makemigrations --check --dry-run -v 0`.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short`
  - **Files:** `Design/Dec-26/todo_task_2_reranking.md`, `Design/Dec-26/plan_task_2_reranking.md`
  - **Scope:** Verification
