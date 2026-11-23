# Task List: Gemini Decisions API Integration (Sprint Nov-1)

## Phase 1: Foundation

- [x] **Task 1: Upgrade `google-genai`, Scaffold `src/apps/decisions/`, and Update Settings & Routing**
  - **Description:** Attempt upgrading `google-genai` in `.venv` cleanly without breaking dependencies, scaffold `src/apps/decisions/` (`__init__.py`, `apps.py`, `AGENTS.md`), register `src.apps.decisions.apps.DecisionsConfig` in `INSTALLED_APPS`, configure `DECISIONS_CHUNK_QUALITY_THRESHOLD` (default `2.2`) in `settings/base.py`, and add the app to `AGENTS.md` and `src/apps/AGENTS.md`.
  - **Acceptance:** `.venv/bin/python manage.py check -v 0` passes and `DecisionsConfig` loads cleanly.
  - **Verify:** `.venv/bin/python manage.py check -v 0`
  - **Files:** `src/apps/decisions/__init__.py`, `src/apps/decisions/apps.py`, `src/apps/decisions/AGENTS.md`, `src/apps/my_rag_project/settings/base.py`, `AGENTS.md`, `src/apps/AGENTS.md`
  - **Scope:** Medium

- [x] **Task 2: `ProjectDecisionConfig` Model, Migrations & Admin Registration (TDD)**
  - **Description:** Define `ProjectDecisionConfig` with default taxonomy constants, per-feature toggles/thresholds, `get_for_project(project)` helper, and Postgres auto-provisioning signal; generate migration `0001_initial.py`; register admin in `src/apps/decisions/admin.py`.
  - **Acceptance:** Unit tests verify defaults (`chunk_quality_threshold == 2.2`, etc.), auto-creation, cascade delete, and clean migrations (`makemigrations --check --dry-run -v 0`).
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_models.py -q --tb=short`
  - **Files:** `src/apps/decisions/models.py`, `src/apps/decisions/migrations/0001_initial.py`, `src/apps/decisions/admin.py`, `Testing/unit/decisions/__init__.py`, `Testing/unit/decisions/test_models.py`
  - **Scope:** Medium

- [x] **Task 3: `DecisionsAPIClient` Wrapper (`gemini-decision-1`) (TDD)**
  - **Description:** Implement `DecisionsAPIClient` in `src/apps/decisions/client.py` supporting `client.decisions.create` SDK calls and `https://generativelanguage.googleapis.com/v1beta/decisions` `httpx` REST fallback, normalized `DecisionAnswer`/`DecisionResult` dataclasses for `noul`/`choice`/`score`, latency tracking, and graceful fail-open on missing keys or API errors.
  - **Acceptance:** Unit tests cover SDK path, REST fallback path, all 3 question types (`noul`, `choice`, `score`), and fail-open behavior on error/missing API key.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_client.py -q --tb=short`
  - **Files:** `src/apps/decisions/client.py`, `Testing/unit/decisions/test_client.py`
  - **Scope:** Small

### Checkpoint: Foundation
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_models.py Testing/unit/decisions/test_client.py -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass

---

## Phase 2: Ingestion & Retrieval Decision Services

- [x] **Task 4: Ingestion Decisions (2.1 Batch Metadata Tagging + 2.2 Chunk Quality Filtering) (TDD)**
  - **Description:** Implement `extract_batch_taxonomy_metadata`, `filter_chunks_by_information_density`, and unified `analyze_and_filter_document_chunks` in `src/apps/decisions/services.py`; integrate into `LlamaIndexIngestionPipeline.index_document` (`src/apps/documents/services.py`) and `upload_document` (`src/apps/documents/views.py`) for Postgres projects.
  - **Acceptance:** Single batched Decisions call populates the 4 taxonomy fields on PGVector node metadata and `Document.custom_metadata`, filters out chunks `< 2.2`, and retains the highest-scoring chunk if all chunks score `< 2.2`. Existing document tests remain green.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_ingestion_decisions.py Testing/unit/documents -q --tb=short`
  - **Files:** `src/apps/decisions/services.py`, `src/apps/documents/services.py`, `src/apps/documents/views.py`, `Testing/unit/decisions/test_ingestion_decisions.py`
  - **Scope:** Medium

- [x] **Task 5: Pre-Retrieval Decisions (2.7 Shield + 2.4 Ambiguity + 2.3 Metadata Filters) (TDD)**
  - **Description:** Implement `evaluate_prompt_injection_shield` (4 `noul` primitives), `evaluate_query_ambiguity` (0–4 `score`), `build_pre_retrieval_metadata_filters` (`choice` with `"any"` + confidence `>= 0.60` -> LlamaIndex `MetadataFilters`), and unified `run_pre_retrieval_decisions_gate` combining enabled checks in 1 call.
  - **Acceptance:** Unit tests verify each primitive independently, dynamic batching respects toggles on `ProjectDecisionConfig`, injections `>= 0.70` block, ambiguity `< 1.5` returns clarification, and filters translate cleanly to LlamaIndex `MetadataFilters`.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_pre_retrieval_decisions.py -q --tb=short`
  - **Files:** `src/apps/decisions/services.py`, `Testing/unit/decisions/test_pre_retrieval_decisions.py`
  - **Scope:** Small

- [x] **Task 6: Post-Retrieval Decisions (2.5 CRAG Sufficiency Gate + 2.6 Pre-Flight Groundedness) (TDD)**
  - **Description:** Implement `evaluate_crag_context_sufficiency`, `run_corrective_rag_loop` (1-step LLM query rewrite + broadened PGVector re-retrieval + optional web search fallback), `evaluate_answer_groundedness` (`is_grounded` `noul` + `citation_accuracy` `score`), and `verify_or_regenerate_answer` (1 strict-grounding regeneration + safe abstention fallback).
  - **Acceptance:** Unit tests verify CRAG triggers rewrite/re-retrieval when `< 0.70`, optional web fallback when enabled, groundedness passes when `>= 0.70` and citation `>= 2.0`, regenerates once on failure, and abstains safely if regeneration still fails.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_post_retrieval_decisions.py -q --tb=short`
  - **Files:** `src/apps/decisions/services.py`, `Testing/unit/decisions/test_post_retrieval_decisions.py`
  - **Scope:** Small

### Checkpoint: Decision Services
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions Testing/unit/documents -q --tb=short` passes

---

## Phase 3: Chat Integration, Config UI/API, & Documentation

- [x] **Task 7: Postgres Chat Pipeline Integration + Telemetry Spans (TDD)**
  - **Description:** Implement orchestration helper `execute_postgres_rag_with_decisions` and wire it into `chat` (JSON & SSE) and `chat_submit` (HTMX) in `src/apps/chat/views.py` strictly for Postgres projects, including unfiltered PGVector fallback on 0 filtered hits, buffered pre-flight groundedness verification before SSE streaming, and Decisions execution spans in `enqueue_trace`.
  - **Acceptance:** End-to-end chat unit tests confirm 2.7 refusal, 2.4 clarification, 2.3 filtered retrieval + fallback, 2.5 CRAG loop, 2.6 groundedness regeneration/streaming buffer, telemetry spans, and zero impact on `google`/`local` projects.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_chat_integration.py Testing/unit/chat -q --tb=short`
  - **Files:** `src/apps/decisions/services.py`, `src/apps/chat/views.py`, `Testing/unit/decisions/test_chat_integration.py`
  - **Scope:** Medium

- [x] **Task 8: Dashboard Parameters UI, Admin Tabs, DRF Endpoint & OpenAPI Swagger Sync (TDD)**
  - **Description:** Create `ProjectDecisionConfigSerializer` in `src/apps/decisions/serializers.py`, add `is_enabled` master toggle (migration `0002_projectdecisionconfig_is_enabled.py`), expose `"Decisions API"` tab in `ProjectAdmin` (`src/apps/projects/admin.py`) and inline `list_editable` + bulk actions in `ProjectDecisionConfigAdmin` (`src/apps/decisions/admin.py`), restrict toggling to admin users (`is_staff`/`is_superuser`) across `decisions-config` action (`src/apps/projects/api_views.py`), `project_parameters_view` (`src/apps/projects/views.py`), and `templates/dashboard/partials/parameters.html`, and sync `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.
  - **Acceptance:** Admin users can toggle `is_enabled` and all 7 capabilities in Django Admin, Dashboard Parameters, and `/api/projects/<project_id>/decisions-config/`; non-admin users receive 403 on the API and read-only status in Dashboard Parameters; `is_enabled=False` short-circuits all 7 capabilities.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_config_views_and_api.py Testing/unit/projects Testing/unit/api -q --tb=short`
  - **Files:** `src/apps/decisions/models.py`, `src/apps/decisions/migrations/0002_projectdecisionconfig_is_enabled.py`, `src/apps/decisions/admin.py`, `src/apps/decisions/serializers.py`, `src/apps/projects/admin.py`, `src/apps/projects/api_views.py`, `src/apps/projects/views.py`, `templates/dashboard/partials/parameters.html`, `Documentation/API/external_swagger.yaml`, `Documentation/API/swgger.yaml`, `Testing/unit/decisions/test_config_views_and_api.py`
  - **Scope:** Medium

- [x] **Task 9: Sanity Playbook, Full Feature Documentation & Final Regression Verification**
  - **Description:** Create `Design/Nov-26/Nov-1/nov-1_sanity_tests.md` with step-by-step sanity tests, write comprehensive documentation in `Documentation/decisions/decisions_api.md`, and run all checks and full unit/regression test suites.
  - **Acceptance:** Documentation covers all 7 features, schemas, endpoints, and telemetry; `manage.py check -v 0`, `makemigrations --check --dry-run -v 0`, `Testing/unit`, and `Testing/regression` all pass.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short`
  - **Files:** `Design/Nov-26/Nov-1/nov-1_sanity_tests.md`, `Documentation/decisions/decisions_api.md`
  - **Scope:** Small

### Final Checkpoint
- [x] `.venv/bin/python manage.py check -v 0` passes
- [x] `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` passes
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
- [x] All checkboxes in `Design/Nov-26/Nov-1/todo.md` updated
