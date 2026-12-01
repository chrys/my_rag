# Spec: Sprint Nov2 (`nov2-specs.md`) — Model Discovery, Project Hygiene & Lifecycle, Evaluation Rewrite, and 3-Tab Monitor Hub

## Objective
Deliver a cohesive set of platform upgrades for `my_rag` spanning project creation/lifecycle hygiene, a rewritten unified evaluation & feedback-driven improvement loop, and an operational 3-tab Monitor dashboard:

1. **Task 1 — Cached Model-Discovery Helper & Dynamic Selector:** Replace hardcoded Gemini/Ollama model lists in the UI and Google File Search validation with a cached (`12h`) model-discovery helper that queries `genai.Client.models.list()` (filtered to `gemini-*` supporting `generateContent`) and optional local Ollama `/api/tags` (`1s` timeout), falling back cleanly to static defaults when offline, unconfigured, or in `DJANGO_ENV=testing`. Display model descriptions in a helper `<small>` line and replace hardcoded local-model checks with `data-local` attributes.
2. **Task 2 — Remove Dead Fields & Fix Project Creation Persistence:** Remove unused `synthesizer` and `document_parsing` fields from `Project` (plus dead `chunking` and `synthesizer` inputs from project creation UI), and properly persist `llm_model`, `response_mode`, and `use_hyde` for `postgres` and `website` projects in `create_project()`.
3. **Task 3 — Project Parameters Rename & Safe Deletion:** Rename sidebar label `Parameters` to `Project Parameters`, add a **Danger Zone** with an exact-name confirmation modal in `parameters.html`, and harden `delete_project()` with `@login_required`, CSRF, `_user_can_access_project` authorization, external vector/store cleanup, DB cascade deletion, and redirect to `/rag/dashboard/`.
4. **Task 4 — Evaluation & Continuous Improvement Subsystem Rewrite (Phase 1):** Consolidate fragmented evaluation workflows into a unified `EvalDataset`, `EvalCase`, `EvalRun`, `EvalResult`, `FeedbackTriage`, and `VerifiedCorrection` schema (keeping legacy models read-only in DB/admin while fixing legacy `Http404`, `_get_postgres_chunks` empty-allowlist, `utf-8-sig` BOM CSV, and `select_for_update` lock defects). Deliver Retrieval-Only Benchmarking, Reference-Based Automated QA + FAQ Paraphrasing, Adversarial & Abstention Evaluation, Regression Suites + Run-over-Run Diffing, UTF-8 CSV Export, Thumbs-Down Auto-Triage (`DecisionsAPIClient`, marking `TRIAGE_FAILED` on failure without LLM fallback), and HITL Correction Ingestion into `verified_corrections.md` + `REGRESSION` dataset promotion, across Dashboard HTMX UI, Unfold Admin Hub, and DRF APIs.
5. **Task 5 — Project Monitor Dashboard v1 (3-Tab Operational Hub):** Upgrade `/rag/projects/<project_id>/monitor/` to a 3-tab HTMX workspace (`Integrations` | `Errors` | `Queries`) preserving trace debugging by linking trace-backed Error and Query rows to the existing Waterfall Trace Drilldown (`telemetry_trace_detail`). Include cached PostgreSQL (`15s`) and Gemini API (`60s`) health cards with `5s` cooldown manual refresh, per-project runtime/ingestion error feeds (sanitized for non-staff), configurable daily thumbs-down spike detection (default `20%`, min `5` votes/day, editable on `Project`), and a paginated (`25/page`) Queries Explorer with timestamp/keyword/feedback/status filters and filtered UTF-8 CSV export.

### Decisions Log (from `/grill-me`)
- **Scope:** Full Phase 1 for Task 4 (Unified schema, Retrieval/QA/Abstention/Regression engines, Thumbs-Down auto-triage + HITL queue -> `verified_corrections.md` + diff view + CSV export) alongside Tasks 1–3 and all 3 slices of Task 5.
- **Model Discovery Scope:** Gemini + Ollama `/api/tags` (`1s` timeout, `12h` cache), wired into `create_project_modal.html`, `templates/partials/project_form.html`, and `parameters.html` (datalist + description helper); GFS validation accepts any non-local `gemini-*` model.
- **Dead Fields Scope:** Remove `synthesizer` and `document_parsing` from `Project`; remove `chunking` and `synthesizer` from creation UI; keep `description` on `Project`; persist `llm_model`, `response_mode`, and `use_hyde` in `create_project()`.
- **Delete Project UX & RBAC:** Danger Zone in Project Parameters with typed exact `display_name` confirmation modal; permitted for project owner and `is_staff`/`is_superuser`.
- **Legacy Evaluation Migration:** Clean-slate unified models + migrated Dashboard Evaluate tab, Unfold Admin Eval Hub, and new DRF endpoints (`/api/eval-datasets/`, `/api/eval-cases/`, `/api/eval-runs/`, `/api/eval-results/`, `/api/eval-triage/`, `/api/eval-corrections/`). Keep legacy 7 models read-only in DB/admin so existing migrations/history stay safe.
- **Scoring & Triage Strategy:** Use `DecisionsAPIClient` (`gemini-decision-1`) wherever possible (thumbs-down triage, faithfulness/groundedness, adversarial abstention); use `llm_router.py` for answer correctness, context recall, and FAQ paraphrasing. If Decisions API fails during thumbs-down triage, set `triage_status="TRIAGE_FAILED"` for manual review (no `llm_router.py` fallback).
- **Monitor Integration:** Replace Monitor view with the 3-Tab Hub (`Integrations` | `Errors` | `Queries`) and link trace-backed Error and Query rows to `telemetry_trace_detail`. Store spike threshold (`20.0%`) and min daily votes (`5`) per `Project` (editable in Project Parameters) with global setting fallbacks.

---

## Tech Stack
- **Backend:** Python 3.10+ (`.venv`), Django 6.0, Django REST Framework (DRF), `django-unfold`
- **Frontend:** Django Templates, HTMX 1.9, Alpine.js, Pico.css v2 (`static/css/pico.custom.css`)
- **AI / RAG:** `google-genai` (`Models` & `gemini-decision-1`), `litellm` (`src/apps/chat/llm_router.py`), LlamaIndex (`PGVectorStore`), Google File Search (`src/google_file_search.py`), Local Ollama (`http://localhost:11434/api/tags`)
- **Storage & Testing:** PostgreSQL (`pgvector`) + SQLite in `DJANGO_ENV=testing`, `pytest` + `pytest-django`

---

## Commands
```bash
# Django system & migration checks
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0

# Targeted domain test suites (quiet)
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat/test_model_discovery.py -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/telemetry -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/api -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/regression -q --tb=short

# Full verification
DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short
```

---

## Project Structure
- `src/apps/chat/model_discovery.py` (new), `src/apps/chat/llm_router.py`, `src/apps/chat/views.py`
- `src/apps/projects/models.py`, `admin.py`, `serializers.py`, `views.py`, `migrations/`
- `src/apps/evaluate/models.py`, `admin.py`, `admin_views.py`, `eval_services.py`, `unified_services.py` (new), `feedback_triage_services.py` (new), `serializers.py`, `api_views.py`, `views.py`, `urls.py`, `migrations/`
- `src/apps/telemetry/monitor_services.py` (new), `views.py`, `urls.py`
- `src/apps/api/api_urls.py`
- `templates/dashboard/base.html`, `templates/dashboard/partials/create_project_modal.html`, `parameters.html`, `evaluate*.html`, `monitor*.html`
- `templates/partials/project_form.html`, `templates/admin/chat_workflow.html`, `templates/admin/evaluation_workflow.html`
- `Documentation/API/external_swagger.yaml`, `Documentation/API/swgger.yaml`
- `Testing/unit/chat/`, `Testing/unit/projects/`, `Testing/unit/evaluate/`, `Testing/unit/telemetry/`, `Testing/regression/`

---

## Code Style & Invariants
- Use double quotes, f-strings, PEP 8 conventions, type hints, and concise docstrings on new functions/classes.
- Keep views thin (`views.py`) and domain logic in dedicated service modules (`model_discovery.py`, `unified_services.py`, `feedback_triage_services.py`, `monitor_services.py`).
- Enforce `Project.project_id` as the canonical URL identifier (never expose `external_store_id` in URL paths).
- Enforce `@login_required` + `_user_can_access_project` on dashboard/HTMX views, and `IsAdminUserOnly` + project-scoped `APIKey` validation on administrative DRF ViewSets.
- Never use `mark_safe` on untrusted user queries, LLM replies, or error details; rely on Django template auto-escaping.
- Never hold PostgreSQL `select_for_update` locks across external network/LLM calls.
- Sync `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` in the same sprint whenever REST endpoints change.

---

## Testing Strategy
- Write failing `pytest` tests first (RED -> GREEN -> REFACTOR) under `Testing/unit/<domain>/` and `Testing/regression/` (Prove-It pattern for legacy defects).
- Always pass `DJANGO_ENV=testing` so SQLite is used and external probes (`genai.Client`, `httpx`, `litellm`, `DecisionsAPIClient`, `psycopg2`, vector stores) are cleanly mocked at boundaries.
- Provide deterministic synchronous entrypoints (`execute_eval_run_sync`, `triage_feedback_sync`) so tests verify end-to-end persistence without SQLite thread-lock flakiness.

---

## Boundaries
- **Always:** Run `pytest` with `DJANGO_ENV=testing`, `manage.py check -v 0`, and `makemigrations --check --dry-run -v 0`; scope all queries by `Project` and user ownership; update OpenAPI specs when `/api/` changes.
- **Ask First:** Adding new PyPI dependencies to `requirements/*.txt` or modifying `src/apps/my_rag_project/settings/`.
- **Never:** Run state-modifying git commands (`git add`/`commit`/`push`), hardcode or log API keys/DB credentials, expose raw stack traces to non-staff users, or allow unverified end-user feedback to write automatically to vector stores.

---

## Success Criteria
1. **Model Discovery:** `discover_available_models()` caches results for 12h, filters `genai.Client.models.list()` to `gemini-*` + `generateContent`, merges Ollama `/api/tags` (`1s` timeout), falls back cleanly in `DJANGO_ENV=testing`/offline, updates create modal/form + parameters UI with description `<small>` text, and `Project.clean()`/`create_project()` accept any non-local `gemini-*` model for GFS.
2. **Project Cleanup & Deletion:** `synthesizer` and `document_parsing` removed cleanly via migration; `create_project()` persists `llm_model`, `response_mode`, and `use_hyde`; sidebar says `Project Parameters`; Danger Zone typed-name confirmation deletes project, cleans up external store/artifacts, and redirects to `/rag/dashboard/` with ownership enforcement.
3. **Evaluation Rewrite (Phase 1):**
   - Legacy defects eliminated and covered by regression tests (`Http404`, `_get_postgres_chunks` empty allowlist, BOM CSVs, no `select_for_update` lock).
   - Unified models (`EvalDataset`, `EvalCase`, `EvalRun`, `EvalResult`, `FeedbackTriage`, `VerifiedCorrection`) + DB-persisted run progress (`PENDING`/`RUNNING`/`SUCCESS`/`FAILED`, `processed_cases`/`total_cases`).
   - Retrieval-Only (`Hit Rate@K`, `Recall@K`, `MRR@K`), Golden QA + FAQ Paraphrasing, Adversarial Abstention (`Abstention Accuracy %`, `Hallucination Rate %`, `False-Refusal Rate %`), Regression Suite + Run Diffing, and UTF-8 CSV export all pass offline unit tests.
   - `ChatFeedback(value="down")` creates `FeedbackTriage` and links trace context; `triage_feedback_sync` classifies via `DecisionsAPIClient` into the 4 categories or marks `TRIAGE_FAILED` without LLM fallback; approving a correction atomically updates `verified_corrections.md` in the vector store (`Document.state="INDEXED"`) and promotes an `EvalCase(source="PROD_FEEDBACK")` into the project `REGRESSION` dataset; rollback purges vectors cleanly.
   - New DRF endpoints synchronized in `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.
4. **Monitor 3-Tab Hub:**
   - Tab 1 (`Integrations`): Cached Postgres (`15s`) and Gemini (`60s`) health cards with `5s` manual recheck cooldown, distinguishing `ACTIVE`/`UNCONFIGURED`/`401-403`/`429`/`TIMEOUT` without leaking keys.
   - Tab 2 (`Errors`): Project-isolated KPIs, runtime/ingestion error feed (staff-only tracebacks), and daily thumbs-down spike detector (`> 20%` default and `>= 5` votes/day default, configurable per project in Project Parameters).
   - Tab 3 (`Queries`): Paginated (`25/page`) Q&A explorer (`RAGTraceLog` primary + `ChatMessage` fallback), timestamp presets + custom range, keyword/feedback/status filters, detail modal + Waterfall link, and exact filtered UTF-8 CSV export.
