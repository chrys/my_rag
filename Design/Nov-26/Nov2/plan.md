# Implementation Plan: Sprint Nov2 (`Design/Nov-26/Nov2`)

## Overview
Implement Sprint Nov2 in three dependency-ordered vertical phases: (A) Projects & Model Discovery (Tasks 1–3 plus per-project Monitor spike thresholds), (B) Evaluation & Continuous Improvement Subsystem Rewrite Phase 1 (Task 4), and (C) Project Monitor Dashboard v1 3-Tab Hub (Task 5). Every slice follows Test-Driven Development (RED -> GREEN -> REFACTOR) and leaves Django check, migrations, and unit/regression suites green.

## Architecture Decisions
1. **Model Discovery Module (`src/apps/chat/model_discovery.py`):** Isolate Gemini/Ollama discovery and Django `cache` (`12h` TTL) from `llm_router.py` runtime completion logic, re-exporting `discover_available_models` and `is_valid_gfs_model` from `llm_router.py` for clean imports.
2. **Legacy Evaluation Preservation:** Add the six unified models (`EvalDataset`, `EvalCase`, `EvalRun`, `EvalResult`, `FeedbackTriage`, `VerifiedCorrection`) alongside existing legacy tables (kept read-only in Django Admin) so existing migrations/history stay intact while all Dashboard, Unfold Admin, and new DRF endpoints move to the unified engine.
3. **Decisions API First for Evaluation Gates & Triage:** Use `DecisionsAPIClient` (`gemini-decision-1`) for thumbs-down triage, faithfulness/groundedness, and adversarial abstention; use `llm_router.py` for answer correctness, context recall, and FAQ paraphrasing. If Decisions API fails during thumbs-down triage, persist `triage_status="TRIAGE_FAILED"` for human review instead of falling back to `llm_router.py`.
4. **Monitor Integration with Existing Telemetry:** Upgrade `/rag/projects/<project_id>/monitor/` to the 3-Tab HTMX Hub (`Integrations` | `Errors` | `Queries`) while keeping existing `telemetry_inbox` and `telemetry_trace_detail` routes intact and linking trace-backed Errors/Queries directly to `telemetry_trace_detail`.
5. **SQLite-Safe Async Boundaries:** Provide synchronous core functions (`execute_eval_run_sync`, `triage_feedback_sync`) invoked by thin background thread wrappers in production and bypassed/invoked deterministically in `DJANGO_ENV=testing` to avoid SQLite thread-lock contention.

## Task List

### Phase A: Projects Domain & Model Discovery (Tasks 1, 2, 3 + Spike Threshold Fields)
- [ ] Task 1: Cached Model Discovery Helper (`src/apps/chat/model_discovery.py` + `llm_router.py` + unit tests)
- [ ] Task 2: Project Model Cleanup, GFS Validation Relaxation & Spike Threshold Fields (`src/apps/projects/models.py`, migration, `admin.py`, `serializers.py`)
- [ ] Task 3: Create Project Modal/Form, Project Parameters Rename & Danger Zone Deletion (`src/apps/projects/views.py`, `templates/`)

### Checkpoint: Phase A
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects Testing/unit/chat/test_model_discovery.py -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass

### Phase B: Evaluation & Continuous Improvement Subsystem Rewrite (Task 4)
- [ ] Task 4: Legacy Evaluation Defect Fixes + Prove-It Regression Tests (`Testing/regression/test_evaluate_legacy_defects.py`)
- [ ] Task 5: Unified Evaluation Schema & Admin Registration (`src/apps/evaluate/models.py`, migration, `admin.py`)
- [ ] Task 6: Core Unified Evaluation Engines (`src/apps/evaluate/unified_services.py` — Retrieval, Golden QA + Paraphrasing, Adversarial Abstention, Regression + Diff, CSV Export)
- [ ] Task 7: Thumbs-Down Auto-Triage, `verified_corrections.md` Ingestion & Regression Promotion (`src/apps/evaluate/feedback_triage_services.py`, `src/apps/chat/views.py` hook)
- [ ] Task 8: Unified Evaluate Dashboard UI, Unfold Admin Hub, DRF Endpoints & Swagger Sync

### Checkpoint: Phase B
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate Testing/regression/test_evaluate_legacy_defects.py Testing/unit/api -q --tb=short` passes
- [ ] `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` are synced and pass `test_swagger_api_endpoints.py`
- [ ] `.venv/bin/python manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass

### Phase C: Project Monitor Dashboard v1 — 3-Tab Hub (Task 5)
- [ ] Task 9: Monitor 3-Tab Shell & Tab 1 Integrations Health (`src/apps/telemetry/monitor_services.py`, `views.py`, `urls.py`, `monitor.html`, `monitor_integrations.html`)
- [ ] Task 10: Monitor Tab 2 Per-Project Errors & Daily Thumbs-Down Spike Detector
- [ ] Task 11: Monitor Tab 3 Queries Explorer, Detail Drawer/Waterfall Link & Filtered CSV Export

### Final Checkpoint
- [ ] Full `Testing/unit` and `Testing/regression` pass under `DJANGO_ENV=testing`
- [ ] `manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass

## Risks and Mitigations
| Risk | Impact | Mitigation |
| --- | --- | --- |
| Existing project tests reference `synthesizer`, `document_parsing`, or static GFS allowlist | Medium | Inspect and update affected assertions in `Testing/unit/projects/` alongside Slice A2/A3 |
| SQLite lock errors from daemon threads in tests | High | Gate auto-background threads cleanly in `DJANGO_ENV=testing` and test sync core services directly |
| Swagger schema validation failure on new DRF routes | Medium | Run `Testing/unit/api/test_swagger_api_endpoints.py` immediately after updating both YAML files |
| `TruncDate` timezone quirks on SQLite | Medium | Normalize UTC day keys cleanly in Python/ORM and cover boundary timestamps in unit tests |
