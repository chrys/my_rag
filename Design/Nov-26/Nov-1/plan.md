# Implementation Plan: Gemini Decisions API Integration (Sprint Nov-1)

## Overview
Integrate the Google Gemini Decisions API (`gemini-decision-1`) into a dedicated Django app (`src/apps/decisions/`) to provide zero-output-token, closed-set structured decision gates across Postgres (`pgvector`) document ingestion (2.1 batch taxonomy tagging, 2.2 chunk density filtering) and RAG chat orchestration (2.7 prompt injection shield, 2.4 ambiguity clarification, 2.3 deterministic metadata filtering, 2.5 Corrective RAG sufficiency gating, and 2.6 pre-flight groundedness verification). Configuration is stored per project in `ProjectDecisionConfig` and exposed in the Dashboard Parameters tab, Django Admin, and DRF API (`/api/projects/<project_id>/decisions-config/`), with execution telemetry spans logged to `src/apps/telemetry/`.

---

## Architecture Decisions
1. **Dedicated App (`src/apps/decisions`):** Isolates `ProjectDecisionConfig`, `DecisionsAPIClient`, decision rubrics, and `ProjectDecisionConfigSerializer` cleanly from `documents`, `chat`, and `projects`, matching the modular `src/apps/telemetry` pattern.
2. **Dual-Transport Decisions Client (`google-genai` SDK + `v1beta` REST Fallback):** Attempts `client.decisions.create(model="gemini-decision-1", ...)` via `google.genai.Client(http_options={"api_version": "v1beta"})` and falls back automatically to `httpx.post("https://generativelanguage.googleapis.com/v1beta/decisions", ...)` with fail-open degradation on missing API key or network failure.
3. **Strict Postgres Backend Scope:** All 7 features run exclusively when `project.storage_type == "postgres"` (or `store_id.startswith(("postgres_", "rag_"))`), leaving `google` (Google File Search) and `local` engines completely untouched.
4. **Dynamic Single-Pass Batching:** Enabled pre-retrieval checks (2.7 + 2.4 + 2.3) are packed dynamically into a single `decisions.create` request per turn (~150ms), and ingestion tagging + chunk density scoring (2.1 + 2.2) share the initial document pass when both are enabled, while preserving per-feature toggles and standalone helper functions.
5. **Buffered SSE Verification for Groundedness (2.6):** For Postgres SSE streaming chat, the synthesized answer is verified (and optionally regenerated once) by the pre-flight groundedness gate *before* SSE token events are emitted to the client, guaranteeing ungrounded responses are never streamed.

---

## Dependency Graph
```text
Task 1: Upgrade google-genai + Scaffold src/apps/decisions & Settings
    │
    ▼
Task 2: ProjectDecisionConfig ORM Model, Migration & Admin
    │
    ▼
Task 3: DecisionsAPIClient (SDK + REST Fallback + Fail-Open)
    │
    ├──► Task 4: Ingestion Decisions (2.1 Tagging + 2.2 Chunk Filter -> documents/)
    │
    ├──► Task 5: Pre-Retrieval Decisions (2.7 Shield + 2.4 Ambiguity + 2.3 Filters)
    │
    └──► Task 6: Post-Retrieval Decisions (2.5 CRAG Gate + 2.6 Groundedness)
             │
             ▼
         Task 7: Postgres Chat Pipeline Integration (chat/views.py + Telemetry Spans)
             │
             ▼
         Task 8: Dashboard UI, DRF Endpoint & Swagger Sync
             │
             ▼
         Task 9: Sanity Playbook (nov-1_sanity_tests.md) & Docs (decisions_api.md)
```

---

## Task List & Phases

### Phase 1: Foundation (App Scaffold, Model, & Client)
- **Task 1:** Upgrade `google-genai`, scaffold `src/apps/decisions/`, add `DECISIONS_CHUNK_QUALITY_THRESHOLD`, update `AGENTS.md` routing.
- **Task 2:** Implement `ProjectDecisionConfig` model, initial migration, signal auto-provisioning, and Django Admin registration (TDD).
- **Task 3:** Implement `DecisionsAPIClient` with `noul`/`choice`/`score` normalization, SDK + REST transport, and fail-open behavior (TDD).

### Checkpoint: Foundation
- `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/test_models.py Testing/unit/decisions/test_client.py -q --tb=short` passes.
- `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass.

### Phase 2: Ingestion & Retrieval Decision Services
- **Task 4:** Implement 2.1 Batch Metadata Tagging & 2.2 Chunk Quality Filtering (`< 2.2` pruned with max-chunk fallback) and wire into `documents/services.py` and `documents/views.py` (TDD).
- **Task 5:** Implement 2.7 Prompt Injection Shield, 2.4 Ambiguity Clarification, 2.3 Deterministic Metadata Filters, and unified `run_pre_retrieval_decisions_gate` (TDD).
- **Task 6:** Implement 2.5 CRAG Sufficiency Gate (1-step rewrite + broadened re-retrieval + optional web fallback) and 2.6 Pre-Flight Groundedness & Citation Check (1-step strict regeneration + safe abstention fallback) (TDD).

### Checkpoint: Decision Services
- `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions Testing/unit/documents -q --tb=short` passes.

### Phase 3: Chat Pipeline, Configuration UI/API, & Documentation
- **Task 7:** Wire `run_pre_retrieval_decisions_gate`, filtered retrieval + fallback, CRAG loop, groundedness check, and telemetry spans into `src/apps/chat/views.py` for Postgres projects (TDD).
- **Task 8:** Expose `ProjectDecisionConfig` (including `is_enabled` master toggle + 7 capability toggles, admin-only via `is_staff`/`is_superuser`) in Project Admin (`"Decisions API"` tab), `ProjectDecisionConfigAdmin` (`list_editable` + bulk actions), Dashboard Parameters UI (`parameters.html`, `projects/views.py`), DRF API (`/api/projects/<id>/decisions-config/`), and OpenAPI Swagger YAML files (TDD).
- **Task 9:** Author `Design/Nov-26/Nov-1/nov-1_sanity_tests.md` and `Documentation/decisions/decisions_api.md`, then execute full unit & regression verification.

### Final Checkpoint
- Full suite (`Testing/unit` and `Testing/regression`) passes with zero regressions.

---

## Risks & Mitigations
| Risk | Impact | Mitigation |
|---|---|---|
| `google-genai` upgrade conflicts with `llama-index-embeddings-google` or `litellm` | High | Verify existing unit suite after upgrade; `DecisionsAPIClient` supports `httpx` REST `v1beta/decisions` natively if SDK lacks `client.decisions`. |
| Missing `GOOGLE_API_KEY` or transient Gemini API 5xx/timeout breaks chat or ingestion | High | Fail-open defaults in `DecisionsAPIClient`: logs warning and allows pipeline to continue cleanly without blocking users. |
| Strict 2.3 metadata filters return 0 chunks for edge-case queries | Med | Automatic unfiltered `PGVectorStore` fallback whenever filtered retrieval yields 0 nodes. |
| Every chunk in a short document scores `< 2.2` during 2.2 filtering | Med | Retain the single highest-scoring chunk as a fallback so valid short uploads still index cleanly. |
| Existing unit tests mock `LlamaIndexIngestionPipeline` or `VectorStoreIndex` rigidly | Med | Keep all new parameters optional/keyword-safe and gate Decisions calls cleanly by `storage_type == "postgres"`. |
