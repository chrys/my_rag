# Spec: Gemini Decisions API (`gemini-decision-1`) Integration (Sprint Nov-1)

---

## Assumptions Surface
1. Dashboard routes live under `/rag/` using Django FBVs + HTMX partials (Pico.css / Vanilla JS, no Node/JS SPA build step).
2. Programmatic endpoints live under `/api/` (and `/rag/api/`) using DRF + `APIKey`/RBAC authentication, and OpenAPI docs in `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` must stay synchronized.
3. Tests execute under `DJANGO_ENV=testing` with SQLite and mocked external AI/DB services (`google-genai`, `litellm`, `psycopg2`, `httpx`).
4. All 7 Decisions API capabilities (2.1–2.7) apply **strictly to Postgres (`pgvector`) projects** (`project.storage_type == "postgres"` or `store_id.startswith(("postgres_", "rag_"))`); `google` (GFS) and `local` projects remain untouched.

---

## 1. Objective

### 1.1 Problem Statement & Context
Currently, document ingestion and chat retrieval in PostgreSQL (`pgvector`) projects rely on generative LLM calls (e.g., `gemini-2.5-flash-lite` returning raw JSON or regex-parsed text) for metadata extraction, structural grading, intent detection, and HyDE routing, and lack automated chunk-density filtering, deterministic pre-retrieval metadata filtering, Corrective RAG (CRAG) sufficiency verification, pre-flight hallucination/groundedness verification, and prompt injection detection.

The **Gemini Decisions API** (`gemini-decision-1` via `v1beta/decisions` and `google-genai`) evaluates closed-set structured questions (`noul` boolean probability, `choice` single-select out of up to 255 criteria, `score` ordered rubric) in a single parallel forward pass with **zero output tokens** and ~150–250ms latency. Integrating `gemini-decision-1` into a dedicated `src/apps/decisions/` app turns fragile generative JSON prompts into deterministic, configurable, observable gates across ingestion and RAG retrieval/generation.

### 1.2 Target Users & Goals
- **Platform Engineers & Project Owners:** Configure per-project toggles, calibrated thresholds, and taxonomy enums via Dashboard Parameters, Django Admin, or DRF API.
- **Ingestion Pipeline:** Tag uploaded documents across 4 enterprise taxonomy dimensions in 1 pass (2.1) and prune low-density boilerplate chunks before embedding (2.2).
- **Chat & Retrieval Engine:** Block prompt injections/jailbreaks (2.7), clarify ambiguous queries before retrieval (2.4), apply deterministic `pgvector` metadata filters (2.3), trigger CRAG query rewrite/re-retrieval when context is insufficient (2.5), and validate groundedness/citation accuracy before streaming or returning answers (2.6).
- **Telemetry & Auditors:** Inspect Decisions API latencies, scores, triggered filters, and shield refusals as execution spans inside the existing Monitor waterfall inspector (`src/apps/telemetry/`).

---

## 2. Tech Stack
- **Backend:** Python 3.10+ (`.venv`, pure-Python Protobuf via `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python`), Django 6.0, Django REST Framework (DRF)
- **Decisions Engine:** Google Gemini Decisions API (`gemini-decision-1`, `v1beta`) via `google-genai` (`client.decisions.create`) with automatic `httpx` REST fallback (`https://generativelanguage.googleapis.com/v1beta/decisions`)
- **RAG & Vector Store:** LlamaIndex (`VectorStoreIndex`, `PGVectorStore`, `MetadataFilters`, `ExactMatchFilter`), LiteLLM (`src/apps/chat/llm_router.py`), `gemini-embedding-001`
- **Frontend:** Django Templates, HTMX, Pico.css (in `templates/dashboard/partials/parameters.html`)
- **Testing:** `pytest`, `pytest-django` under `DJANGO_ENV=testing`

---

## 3. Commands (Quiet CLI Output)
```bash
# Django system and migration checks
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0

# Decisions app unit tests
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions -q --tb=short

# Affected domain unit & regression tests
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/documents Testing/unit/chat Testing/unit/projects Testing/unit/api -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short
```

---

## 4. Project Structure
```text
my_rag/
├── AGENTS.md                                       → Updated routing map including decisions app
├── Design/Nov-26/Nov-1/
│   ├── nov-1-specs.md                              → This specification
│   ├── plan.md                                     → Phased implementation plan
│   ├── todo.md                                     → Ordered atomic task checklist
│   └── nov-1_sanity_tests.md                       → Manual & curl sanity test playbook
├── Documentation/
│   ├── decisions/decisions_api.md                  → Comprehensive feature & API docs
│   └── API/
│       ├── external_swagger.yaml                   → OpenAPI spec sync (/projects/{id}/decisions-config/)
│       └── swgger.yaml                             → Internal OpenAPI spec sync
├── src/apps/
│   ├── decisions/                                  → New dedicated Decisions app
│   │   ├── __init__.py
│   │   ├── AGENTS.md                               → Domain invariants & verification commands
│   │   ├── apps.py                                 → DecisionsConfig (label="decisions")
│   │   ├── models.py                               → ProjectDecisionConfig + default taxonomy constants
│   │   ├── migrations/0001_initial.py
│   │   ├── admin.py                                → Admin registration (admin.site & custom_admin_site)
│   │   ├── client.py                               → DecisionsAPIClient (SDK + v1beta REST + fail-open)
│   │   ├── services.py                             → Capabilities 2.1–2.7 & combined pre-retrieval gate
│   │   └── serializers.py                          → ProjectDecisionConfigSerializer
│   ├── documents/
│   │   ├── services.py                             → 2.1 + 2.2 integration in LlamaIndexIngestionPipeline
│   │   └── views.py                                → Save 2.1 taxonomy metadata to Document.custom_metadata
│   ├── chat/
│   │   └── views.py                                → 2.7, 2.4, 2.3, 2.5, 2.6 + telemetry spans on Postgres chat
│   ├── projects/
│   │   ├── views.py                                → Dashboard Parameters GET/POST for ProjectDecisionConfig
│   │   └── api_views.py                            → ProjectViewSet decisions-config DRF action
│   └── my_rag_project/settings/base.py             → Register DecisionsConfig + DECISIONS_CHUNK_QUALITY_THRESHOLD
├── templates/dashboard/partials/parameters.html    → Postgres Decisions API configuration UI panel
└── Testing/unit/decisions/                         → Unit tests for models, client, ingestion, pre/post retrieval, views/API
```

---

## 5. Detailed Functional Specifications (2.1 – 2.7)

### 5.1 Decisions API Client (`src/apps/decisions/client.py`)
- Uses `gemini-decision-1` model against `v1beta`.
- Primary transport: `google.genai.Client(api_key=..., http_options={"api_version": "v1beta"}).decisions.create(...)` when `client.decisions` is available.
- Automatic fallback transport: `httpx.post("https://generativelanguage.googleapis.com/v1beta/decisions", headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=...)`.
- Normalizes answers into typed dataclasses:
  - `DecisionAnswer(type, noul, choice, score, confidence, probabilities, legend)`
  - `DecisionResult(answers, latency_ms, raw, error)`
- **Fail-Open Behavior:** If `GOOGLE_API_KEY` is missing or the upstream Decisions call fails/times out, `DecisionsAPIClient.create_decision()` logs a warning and returns `DecisionResult(answers={}, error=...)` so callers degrade safely without crashing chat or ingestion.

### 5.2 Per-Project Configuration (`ProjectDecisionConfig`)
- `OneToOneField(Project, on_delete=models.CASCADE, related_name="decision_config")`.
- Auto-created lazily via `ProjectDecisionConfig.get_for_project(project)` and `post_save` signal for Postgres projects.
- Admin-only toggle control (`is_staff` / `is_superuser` required across Django Admin, Dashboard Parameters tab, and `/api/projects/<id>/decisions-config/`).
- Master switch + independent feature toggles and calibrated thresholds:
  - `is_enabled: bool = True` (master on/off switch for all Decisions API gates on the project)
  - `enable_batch_metadata_tagging: bool = True` (2.1)
  - `enable_chunk_quality_filter: bool = True` (2.2)
  - `chunk_quality_threshold: float = 2.2` (defaults to `settings.DECISIONS_CHUNK_QUALITY_THRESHOLD`)
  - `enable_pre_retrieval_filters: bool = True` (2.3)
  - `metadata_filter_confidence: float = 0.60` (2.3)
  - `enable_ambiguity_check: bool = True` (2.4)
  - `ambiguity_threshold: float = 1.5` (2.4)
  - `enable_crag_gate: bool = True` (2.5)
  - `crag_sufficiency_threshold: float = 0.70` (2.5)
  - `enable_crag_web_fallback: bool = False` (2.5)
  - `enable_groundedness_check: bool = True` (2.6)
  - `groundedness_threshold: float = 0.70` (2.6)
  - `citation_accuracy_threshold: float = 2.0` (2.6)
  - `enable_injection_shield: bool = True` (2.7)
  - `injection_threshold: float = 0.70` (2.7)
- Configurable `JSONField` taxonomy dicts (seeded with enterprise defaults):
  - `document_category_choices`: `policy`, `technical_doc`, `financial_report`, `contract_legal`, `sop_manual`, `general_reference`
  - `target_audience_choices`: `all_employees`, `engineering`, `executive_leadership`, `legal_compliance`, `external_customers`, `hr_operations`
  - `sensitivity_level_choices`: `public`, `internal`, `confidential`, `restricted`
  - `applicable_jurisdiction_choices`: `global`, `us`, `eu_gdpr`, `uk`, `apac`, `other`

### 5.3 Capabilities 2.1 – 2.7
1. **2.1 Batch Metadata Tagging in One Pass:**
   - During Postgres document ingestion (`LlamaIndexIngestionPipeline.index_document`), sends the document sample text with the 4 taxonomy `choice` questions (`document_category`, `target_audience`, `sensitivity_level`, `applicable_jurisdiction`) in a single Decisions API pass.
   - Populates each indexed node's `metadata` dict (stored in PGVector `metadata_` JSONB column) and persists extracted tags into `Document.custom_metadata`.
2. **2.2 Chunk Quality & Information Density Filtering:**
   - Before generating embeddings, parses candidate chunks and evaluates them in batches of up to 100 labeled chunks (`[CHUNK_0]`..`[CHUNK_N]`) using a 5-level (`0` to `4`) `score` rubric. When both 2.1 and 2.2 are enabled for the first batch, combines them into a single Decisions API pass.
   - Discards chunks with `score < chunk_quality_threshold` (default `2.2`, configured via `ProjectDecisionConfig` / `settings.DECISIONS_CHUNK_QUALITY_THRESHOLD`).
   - **Fallback:** If all candidate chunks score below threshold, retains the single highest-scoring chunk so the document still indexes.
3. **2.3 Pre-Retrieval Metadata Filter Construction:**
   - Adds `"any": "No specific filter implied by the query; applies to all"` to each taxonomy dimension's `choice` criteria (up to 255 options).
   - Selects a deterministic LlamaIndex `ExactMatchFilter` for each dimension where `choice != "any"` and `confidence >= metadata_filter_confidence` (default `0.60`).
   - Passes `MetadataFilters` to PGVector similarity retrieval. **Fallback:** If filtered retrieval returns 0 chunks, retries once without metadata filters.
4. **2.4 Ambiguity Detection & Clarification Trigger:**
   - Grades query specificity on a 0–4 `score` rubric (`0`: vague single word/pronoun, `1`: overly broad/ambiguous, `2`: partially specified, `3`: clear topical question, `4`: specific unambiguous query).
   - If `score < ambiguity_threshold` (default `1.5`), short-circuits vector retrieval and returns a polite clarifying question.
5. **2.7 Prompt Injection & Jailbreak Shield:**
   - Evaluates 4 `noul` booleans in parallel: `direct_instruction_override`, `system_prompt_extraction`, `cross_tenant_probe`, `tool_or_role_spoofing`.
   - If any primitive yields `noul >= injection_threshold` (default `0.70`), blocks retrieval and returns a deterministic security refusal message in the chat response (HTTP 200 JSON / SSE / HTMX) while logging triggered primitive names in telemetry.
   - **Dynamic Single-Call Pre-Retrieval Batching:** `run_pre_retrieval_decisions_gate(query, project, api_instructions="")` packs enabled questions from 2.7, 2.4, and 2.3 into **one** Decisions API call (~150ms) and evaluates results in priority order (`2.7 Shield` → `2.4 Ambiguity` → `2.3 Filters`). Standalone functions remain exported for unit testing and direct invocation.
6. **2.5 Corrective RAG (CRAG) Sufficiency Gate:**
   - After assembling PGVector retrieval context, evaluates `"Is the provided context sufficient to answer the user's query completely without extrapolation?"` (`noul`).
   - If `noul < crag_sufficiency_threshold` (default `0.70`), executes 1 LLM query rewrite + broadened PGVector re-retrieval (relaxing 2.3 metadata filters and deduplicating chunks). If still insufficient and `enable_crag_web_fallback` is `True`, invokes a web search fallback before answer synthesis.
7. **2.6 Pre-Flight Hallucination & Groundedness Check:**
   - Evaluates `(user_query, retrieved_context, generated_answer)` with `is_grounded` (`noul`) and `citation_accuracy` (`score`, 0–4 rubric).
   - If `is_grounded.noul < groundedness_threshold` (default `0.70`) or `citation_accuracy.score < citation_accuracy_threshold` (default `2.0`), triggers 1 strict-grounding regeneration attempt; if still ungrounded, returns a safe grounded abstention/warning message.
   - For SSE streaming on Postgres projects, verifies/regenerates before streaming tokens so ungrounded claims are never emitted to the client.

---

## 6. Code Style & Invariants
- Double quotes for strings, f-strings for interpolation, PEP 8, type hints + concise docstrings on functions/classes.
- Thin views (`views.py`, `api_views.py`) delegating logic to `src/apps/decisions/services.py` and `src/apps/decisions/client.py`.
- Tenant isolation: scope `ProjectDecisionConfig` access through `_get_project_or_404` / `ProjectViewSet.get_object()` ownership checks.
- Every API change in `src/apps/projects/api_views.py` updates `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.

---

## 7. Testing Strategy
- Unit tests under `Testing/unit/decisions/`:
  - `test_models.py` (defaults, `get_for_project`, signal auto-provisioning, cascade deletion)
  - `test_client.py` (SDK vs REST fallback, `noul`/`choice`/`score` parsing, fail-open behavior)
  - `test_ingestion_decisions.py` (2.1 batch tagging, 2.2 chunk filtering + max-chunk fallback, `LlamaIndexIngestionPipeline` integration)
  - `test_pre_retrieval_decisions.py` (2.7 4 primitives, 2.4 ambiguity rubric, 2.3 `MetadataFilters`, dynamic batching respecting toggles)
  - `test_post_retrieval_decisions.py` (2.5 CRAG rewrite/re-retrieval + web fallback, 2.6 groundedness + regeneration + abstention)
  - `test_chat_integration.py` (Postgres JSON/SSE/HTMX chat flows, telemetry spans, non-Postgres isolation)
  - `test_config_views_and_api.py` (Dashboard Parameters form, DRF `/api/projects/<id>/decisions-config/` CRUD & permissions)
- Mock external boundaries (`client.decisions.create`, `httpx`, `litellm`, `PGVectorStore`, `GeminiEmbedding`) so all tests run deterministically offline under `DJANGO_ENV=testing`.

---

## 8. Boundaries
- **Always:** Run `pytest`, `manage.py check -v 0`, and `makemigrations --check --dry-run -v 0`; enforce project ownership on config endpoints; sync OpenAPI YAML files; record Decisions spans in `RAGTraceLog.spans`.
- **Ask first:** Modifying core `Project` or `Document` schemas (avoided here by using `ProjectDecisionConfig` OneToOne and existing `Document.custom_metadata` JSONField).
- **Never:** Commit API keys or secrets; alter `google` or `local` project behavior; run `git add`/`commit`/`push`; expose `external_store_id` in URLs.

---

## 9. Success Criteria
1. `ProjectDecisionConfig` migrates cleanly on SQLite & PostgreSQL, auto-provisions for Postgres projects, and defaults `chunk_quality_threshold` to `2.2` (backed by `settings.DECISIONS_CHUNK_QUALITY_THRESHOLD`).
2. `DecisionsAPIClient` executes `gemini-decision-1` calls via `google-genai` SDK (`client.decisions.create`) or `v1beta/decisions` REST fallback and fails open gracefully without raising unhandled errors.
3. Uploading a document to a Postgres project populates `document_category`, `target_audience`, `sensitivity_level`, `applicable_jurisdiction` in `Document.custom_metadata` and PGVector node metadata (2.1), and drops boilerplate chunks `< 2.2` while preserving at least the highest-scoring chunk (2.2).
4. Postgres chat requests run enabled pre-retrieval checks in 1 batched pass (~150ms): blocking prompt injections (`>= 0.70`, 2.7), short-circuiting ambiguous queries (`< 1.5`, 2.4), and building deterministic `MetadataFilters` with unfiltered fallback when 0 chunks match (2.3).
5. Postgres chat retrieval runs CRAG sufficiency gating (`< 0.70`, 2.5) with 1-step rewrite/re-retrieval (+ optional web fallback) and pre-flight groundedness checking (`is_grounded < 0.70` or `citation_accuracy < 2.0`, 2.6) before returning or streaming answers.
6. Configuration is editable in Dashboard Parameters, Django Admin, and `/api/projects/<project_id>/decisions-config/`, synced in both Swagger YAMLs, and documented in `Documentation/decisions/decisions_api.md` and `Design/Nov-26/Nov-1/nov-1_sanity_tests.md`.
7. All existing and new unit + regression tests pass under `DJANGO_ENV=testing`.
