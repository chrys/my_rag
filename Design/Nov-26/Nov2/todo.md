# Sprint Nov2 Task Checklist (`Design/Nov-26/Nov2`)

## Phase A: Projects Domain & Model Discovery (Tasks 1, 2, 3)

- [x] **Task 1: Cached Model Discovery Helper**
  - **Description:** Implement `discover_available_models()` and `is_valid_gfs_model()` in `src/apps/chat/model_discovery.py` (re-exported in `src/apps/chat/llm_router.py`) with 12h Django cache, `genai.Client.models.list()` filtering (`gemini-*` + `generateContent`), optional Ollama `/api/tags` merge (`1s` timeout), and static fallbacks for offline/unconfigured/`DJANGO_ENV=testing`.
  - **Acceptance:** Unit tests verify cache hit, Gemini model filtering, Ollama merge + timeout fallback, testing/offline fallback, and `is_valid_gfs_model` rules.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat/test_model_discovery.py -q --tb=short`
  - **Files:** `src/apps/chat/model_discovery.py`, `src/apps/chat/llm_router.py`, `Testing/unit/chat/test_model_discovery.py`
  - **Scope:** Small (3 files)

- [x] **Task 2: Project Model Cleanup, Dynamic GFS Validation & Spike Threshold Fields**
  - **Description:** Remove dead `synthesizer` and `document_parsing` fields from `Project`, replace hardcoded GFS model allowlist with `is_valid_gfs_model()`, add `thumbs_down_spike_threshold` (default `20.0`) and `thumbs_down_min_daily_votes` (default `5`) fields, generate migration, and clean admin/serializer/template references.
  - **Acceptance:** Migration applies cleanly, `makemigrations --check --dry-run` is clean, GFS accepts new `gemini-*` models and rejects non-Gemini/local models, and removed fields are gone.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/test_models.py Testing/unit/projects/test_gfs_core.py Testing/unit/projects/test_serializers.py -q --tb=short`
  - **Files:** `src/apps/projects/models.py`, `src/apps/projects/migrations/`, `src/apps/projects/admin.py`, `src/apps/projects/serializers.py`, `templates/admin/chat_workflow.html`
  - **Scope:** Medium (5 files)

- [x] **Task 3: Create Project UI, Project Parameters Rename & Danger Zone Deletion**
  - **Description:** Wire `available_models` into create modal, `project_form.html`, and `parameters.html` with description `<small>` helper and `data-local` GFS check; remove dead `chunking`/`synthesizer`/`document_parsing` inputs; persist `llm_model`/`response_mode`/`use_hyde` in `create_project()`; rename `Parameters` to `Project Parameters`; add editable Monitor spike thresholds and Danger Zone exact-name confirmation deletion modal + hardened `delete_project()` view.
  - **Acceptance:** Create project persists `llm_model`/`response_mode`/`use_hyde` for postgres/website; Project Parameters saves thresholds; deletion requires auth + ownership + exact name confirmation, purges external/vector stores, cascades DB records, and redirects to dashboard.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/test_dashboard_views.py Testing/unit/projects/test_nov2_projects.py -q --tb=short`
  - **Files:** `src/apps/projects/views.py`, `templates/dashboard/base.html`, `templates/dashboard/partials/create_project_modal.html`, `templates/partials/project_form.html`, `templates/dashboard/partials/parameters.html`
  - **Scope:** Medium (5 files)

### Checkpoint: Phase A
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects Testing/unit/chat/test_model_discovery.py -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass

---

## Phase B: Evaluation & Continuous Improvement Subsystem Rewrite (Task 4)

- [x] **Task 4: Fix Legacy Evaluation Defects (Prove-It Regression Suite)**
  - **Description:** Write failing regression tests in `Testing/regression/test_evaluate_legacy_defects.py` and fix: (1) missing `Http404` import in `admin_views.py`, (2) inverted empty-allowlist bug in `_get_postgres_chunks()`, (3) `utf-8-sig` BOM handling in `QaSetupWorkflowView` and `CreateManualEvaluationRunView`, and (4) `select_for_update` lock across external LLM calls in `RunEvaluationView`.
  - **Acceptance:** All 4 regression tests fail before fix and pass after fix without breaking existing evaluate tests.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/regression/test_evaluate_legacy_defects.py Testing/unit/evaluate/test_views_eval.py Testing/unit/evaluate/test_manual_eval.py -q --tb=short`
  - **Files:** `src/apps/evaluate/admin_views.py`, `src/apps/evaluate/eval_services.py`, `Testing/regression/test_evaluate_legacy_defects.py`, `Testing/regression/README.md`
  - **Scope:** Medium (4 files)

- [x] **Task 5: Unified Evaluation Schema & Admin Registration**
  - **Description:** Add `EvalDataset`, `EvalCase`, `EvalRun`, `EvalResult`, `FeedbackTriage`, and `VerifiedCorrection` to `src/apps/evaluate/models.py` with migration, register them in `src/apps/evaluate/admin.py`, and set legacy evaluation models read-only in Admin.
  - **Acceptance:** Migration creates cleanly, all 6 unified models support project scoping, config snapshots, DB progress tracking, and cascade relationships.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate/test_unified_models.py -q --tb=short`
  - **Files:** `src/apps/evaluate/models.py`, `src/apps/evaluate/migrations/`, `src/apps/evaluate/admin.py`, `Testing/unit/evaluate/test_unified_models.py`
  - **Scope:** Medium (4 files)

- [x] **Task 6: Core Unified Evaluation Engines (`unified_services.py`)**
  - **Description:** Implement `parse_eval_csv` (`utf-8-sig`), `run_retrieval_eval` (Hit Rate@K, Recall@K, MRR@K), `run_golden_qa_eval` (`DecisionsAPIClient` faithfulness + `llm_router` answer correctness/context recall), `paraphrase_dataset_cases`, `run_adversarial_eval` (`DecisionsAPIClient` abstention/hallucination/false-refusal), `run_regression_eval`, `compare_eval_runs`, `export_eval_run_csv`, and DB-backed `execute_eval_run_sync` / `start_async_eval_run`.
  - **Acceptance:** All 4 evaluation modes, FAQ paraphrasing, run diffing, CSV export, and DB-backed per-case error-isolated execution pass offline unit tests.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate/test_unified_services.py -q --tb=short`
  - **Files:** `src/apps/evaluate/unified_services.py`, `Testing/unit/evaluate/test_unified_services.py`
  - **Scope:** Small (2 files)

- [x] **Task 7: Thumbs-Down Auto-Triage, `verified_corrections.md` & Regression Promotion**
  - **Description:** Implement `feedback_triage_services.py` (`link_feedback_to_trace`, `create_and_enqueue_triage`, `triage_feedback_sync` using `DecisionsAPIClient` with `TRIAGE_FAILED` on error and no LLM fallback, `approve_and_ingest_correction` updating `verified_corrections.md` + `Document` + `REGRESSION` `EvalCase`, `dismiss_feedback_triage`, and `rollback_verified_correction`) and hook into `chatbot_feedback` in `src/apps/chat/views.py`.
  - **Acceptance:** Downvoted feedback creates & links `FeedbackTriage`, classifies all 4 categories or marks `TRIAGE_FAILED` cleanly, approves & indexes `verified_corrections.md` while promoting `PROD_FEEDBACK` `EvalCase`, and rolls back cleanly.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate/test_feedback_triage.py -q --tb=short`
  - **Files:** `src/apps/evaluate/feedback_triage_services.py`, `src/apps/chat/views.py`, `Testing/unit/evaluate/test_feedback_triage.py`
  - **Scope:** Small (3 files)

- [x] **Task 8: Unified Evaluate UI, Unfold Admin Hub, DRF APIs & Swagger Sync**
  - **Description:** Build HTMX Evaluate workspace (`Runs & Diff`, `Datasets & CSV/Paraphrase`, `Triage Queue & Corrections`) in `src/apps/evaluate/views.py`, `urls.py`, `src/apps/projects/views.py`, and `templates/dashboard/partials/evaluate*.html`; update `EvaluationWorkflowView` in `admin_views.py` / `evaluation_workflow.html`; expose DRF ViewSets in `api_views.py`/`serializers.py`/`api_urls.py`; sync `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.
  - **Acceptance:** Dashboard Evaluate tab and Unfold Admin Hub use unified runs/datasets/triage, RBAC & project scoping enforced, DRF endpoints return expected payloads, and Swagger validation tests pass.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate/test_unified_views.py Testing/unit/evaluate/test_unified_api.py Testing/unit/api/test_swagger_api_endpoints.py -q --tb=short`
  - **Files:** `src/apps/evaluate/views.py`, `src/apps/evaluate/urls.py`, `src/apps/evaluate/serializers.py`, `src/apps/evaluate/api_views.py`, `src/apps/api/api_urls.py`, `src/apps/evaluate/admin_views.py`, `src/apps/projects/views.py`, `templates/dashboard/partials/evaluate*.html`, `templates/admin/evaluation_workflow.html`, `Documentation/API/*.yaml`
  - **Scope:** Medium (split across UI & API increments, <=5 files per increment)

### Checkpoint: Phase B
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate Testing/regression/test_evaluate_legacy_defects.py Testing/unit/api -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass

---

## Phase C: Project Monitor Dashboard v1 — 3-Tab Hub (Task 5)

- [x] **Task 9: Monitor 3-Tab Shell & Tab 1 Integrations Health**
  - **Description:** Create `IntegrationHealthService` in `src/apps/telemetry/monitor_services.py` (15s cached Postgres check, 60s cached zero-token Gemini metadata probe, 5s per-user manual recheck cooldown, zero credential leakage), build 3-tab HTMX shell (`monitor.html`, `monitor_integrations.html`), and wire `project_monitor_view` + `monitor_integrations_view`.
  - **Acceptance:** Tab switching updates URL (`?tab=monitor&subtab=...`) via HTMX; Postgres `UP`/`DOWN` and Gemini `ACTIVE`/`UNCONFIGURED`/`DEGRADED`/`DOWN` states and caching work as specified.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/telemetry/test_monitor_integrations.py -q --tb=short`
  - **Files:** `src/apps/telemetry/monitor_services.py`, `src/apps/telemetry/views.py`, `src/apps/telemetry/urls.py`, `src/apps/projects/views.py`, `templates/dashboard/partials/monitor.html`, `templates/dashboard/partials/monitor_integrations.html`
  - **Scope:** Medium (split service+test first, then views+templates)

- [x] **Task 10: Monitor Tab 2 Per-Project Errors & Daily Thumbs-Down Spike Detector**
  - **Description:** Implement `MonitorErrorService` in `src/apps/telemetry/monitor_services.py` (KPI strip, `TruncDate` UTC daily `ChatFeedback` spike aggregation using `project.thumbs_down_spike_threshold` & `project.thumbs_down_min_daily_votes`, combined `RAGTraceLog` + `Document(state="FAILED")` feed with staff-only tracebacks and Waterfall links), wire `monitor_errors_view` + `templates/dashboard/partials/monitor_errors.html`.
  - **Acceptance:** Strict project isolation, `2/6 (33.3% > 20%, 6 >= 5)` triggers spike while `1/1 (100%, 1 < 5)` does not, non-staff never sees raw Python tracebacks, and daily spike row links to Tab 3 filtered to that day's thumbs-down queries.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/telemetry/test_monitor_errors.py -q --tb=short`
  - **Files:** `src/apps/telemetry/monitor_services.py`, `src/apps/telemetry/views.py`, `src/apps/telemetry/urls.py`, `templates/dashboard/partials/monitor_errors.html`
  - **Scope:** Medium (4 files)

- [x] **Task 11: Monitor Tab 3 Queries Explorer, Detail Drawer & Filtered CSV Export**
  - **Description:** Implement `MonitorQueryService` in `src/apps/telemetry/monitor_services.py` (prefer `RAGTraceLog`, bulk-join `ChatFeedback`, fallback to paired `ChatMessage` rows, timestamp presets + custom range, keyword/feedback/status filters, 25/page pagination, UTF-8 CSV export), wire `monitor_queries_view` + `monitor_queries_export_csv_view` and templates `monitor_queries.html` + `monitor_queries_table.html` with detail modal & Waterfall Inspector link.
  - **Acceptance:** Filtering swaps only table body via HTMX, paginates at 25/page, auto-escapes untrusted HTML, links trace-backed rows to `telemetry_trace_detail`, and exports the exact filtered slice as UTF-8 CSV.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/telemetry/test_monitor_queries.py Testing/unit/telemetry/test_views.py -q --tb=short`
  - **Files:** `src/apps/telemetry/monitor_services.py`, `src/apps/telemetry/views.py`, `src/apps/telemetry/urls.py`, `templates/dashboard/partials/monitor_queries.html`, `templates/dashboard/partials/monitor_queries_table.html`
  - **Scope:** Medium (5 files)

### Final Verification Checkpoint
- [x] `.venv/bin/python manage.py check -v 0` passes
- [x] `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` passes
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
