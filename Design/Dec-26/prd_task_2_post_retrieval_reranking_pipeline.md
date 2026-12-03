# Product Requirements Document (PRD): Post-Retrieval Reranking Pipeline

| Attribute | Detail |
| :--- | :--- |
| **Task** | Task 2 — Post-Retrieval Reranking Pipeline |
| **Document Status** | Resolved (Spec Interview Complete) — Ready for Implementation |
| **Date** | 2026-12-02 |
| **Target Domain** | `src/apps/projects/`, `src/apps/decisions/`, `src/apps/chat/`, `src/apps/evaluate/`, `src/apps/telemetry/` |
| **Applicable Backends** | PostgreSQL RAG (`storage_type="postgres"`, including Website projects) only |

---

## 1. Objective & Problem Statement

### 1.1 Problem Statement
In `src/apps/decisions/services.py`, `_build_query_engine()` currently invokes `index.as_query_engine(llm=llm, response_mode=mode, similarity_top_k=5)` without any `node_postprocessors`, and the Task 1 Hybrid Search path (`retrieve_postgres_nodes()`) likewise returns `top_k=5` RRF-fused candidates directly to synthesis and CRAG (`2.5`). Bi-encoder vector similarity (and lexical-plus-dense RRF) frequently ranks tangentially similar chunks above the exact answering passage (for example, ranking *Cancellation by Venue* above *Cancellation by Client* in a Terms & Conditions PDF).

### 1.2 Objective
Deliver a **per-project toggleable Post-Retrieval Reranking stage** for PostgreSQL projects that widens initial candidate retrieval (default `rerank_initial_top_k=15`), scores each candidate chunk directly against the clean raw user query in a single batched pass, drops irrelevant noise below a configurable relevance floor (`rerank_min_score=1.5`, with guaranteed top-1 fallback), and forwards only the highest-relevance chunks (`rerank_top_n=5`) to CRAG (`2.5`) and answer synthesis.

### 1.3 Target Users & Business Goals
- **Users:** Project owners and administrators configuring PostgreSQL or Website RAG projects, plus end-users querying chat and evaluation suites.
- **Goals:**
  1. **Improve Top-Rank Precision (MRR@5 & Faithfulness):** Promote exact answering clauses ahead of near-neighbor distractors.
  2. **Reduce Downstream Generation Waste:** Trim low-relevance context chunks before CRAG sufficiency evaluation, answer synthesis, and groundedness verification (`2.6`), and run CRAG before initial synthesis when reranking is enabled to avoid wasted draft synthesis passes.
  3. **Zero-Infrastructure Architecture:** Default to a **single-pass batched Gemini Decisions API (`gemini-decision-1`) reranker** with zero output tokens, paired with a clean provider interface supporting a `litellm` JSON judge fallback using `project.llm_model`.
  4. **Per-Project Enable/Disable Control:** Allow independent toggling per PostgreSQL project so retrieval quality and latency trade-offs can be benchmarked cleanly in **Evaluate → Runs & Scorecards**.

---

## 2. Scope, Tech Stack, Commands, Project Structure & Boundaries

### 2.1 Tech Stack
- **Runtime & Framework:** Python 3.10+ (`.venv`), Django 6.0, Django REST Framework (DRF), HTMX, Pico CSS, Vanilla JS / Alpine.js.
- **RAG & AI Engine:** LlamaIndex (`BaseNodePostprocessor`, `NodeWithScore`, `get_response_synthesizer`), Google Gemini Decisions API (`gemini-decision-1` via `DecisionsAPIClient`), LiteLLM (`src/apps/chat/llm_router.py`), PostgreSQL (`pgvector` + FTS via `retrieve_postgres_nodes()`).
- **Testing:** `pytest` + `pytest-django` under `DJANGO_ENV=testing` (SQLite, mocked external AI/DB calls).

### 2.2 Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/projects/ Testing/unit/evaluate/ Testing/unit/api/ Testing/unit/chat/ Testing/unit/telemetry/ -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/regression -q --tb=short
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0
.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]"
.venv/bin/python manage.py runserver
```

### 2.3 In Scope
* **Per-Project Configuration:** Five fields on `Project` (`enable_reranking` default `False`, `reranker_provider`, `rerank_initial_top_k`, `rerank_top_n`, `rerank_min_score`), decoupled from `ProjectDecisionConfig.is_enabled`.
* **Built-in Reranker Providers (`src/apps/decisions/reranker.py`):**
  1. **`decisions` (Default — Zero Output Tokens):** Single batched `DecisionsAPIClient(timeout=8.0).create_decision()` `score` call (`0–4` query-relevance rubric), matching the single-pass batching architecture used by `2.2` Chunk Quality Filtering.
  2. **`litellm` (Fallback / Provider-Agnostic):** Structured JSON relevance scoring via `generate_llm_response()` in `src/apps/chat/llm_router.py` using `project.llm_model` (forcing `disable_thinking=True` on local Gemma/DeepSeek/MLX models), `temperature=0.0`, `timeout=8.0`, and `response_format={"type": "json_object"}` with tolerant JSON extraction fallback.
* **LlamaIndex `BaseNodePostprocessor` Wrapper:** Reusable `ProjectRerankPostprocessor(BaseNodePostprocessor)` and `rerank_chunks()` helper returning non-mutating `NodeWithScore` copies with `node.score` set to clamped `rerank_score` (`0.0–4.0`) and both `original_vector_score` + `rerank_score` preserved in `node.metadata`.
* **Unified Rerank-Enabled Query & Pre-Synthesis CRAG Pipeline (`src/apps/decisions/services.py`):** Route all `enable_reranking=True` queries (both `enable_hybrid_search=False` and `enable_hybrid_search=True`) through `retrieve_postgres_nodes()` → `ProjectRerankPostprocessor` (scored against raw `query`) → **2.5 CRAG** (reranking merged pools on rewrite) → single `get_response_synthesizer()` synthesis, keeping `verified_corrections.md` pinned outside reranking and leaving `_build_query_engine()` untouched when both Hybrid Search and Reranking are `OFF`.
* **Active Unified Evaluation Parity (`src/apps/evaluate/unified_services.py`):** Apply `ProjectRerankPostprocessor` in `retrieve_project_chunks()`, record reranking settings in `build_project_config_snapshot()` (`EvalRun.config_snapshot`), and display a safe `.get()`-backed Rerank status badge in `templates/dashboard/partials/evaluate_run_detail.html`.
* **Telemetry Waterfall Instrumentation & Monitor UI:** Emit `span_type="RERANKING"`, `name="retrieval.rerank"` spans to `RAGTraceLog.spans`, add `.type-reranking` / `.bar-reranking` CSS styling in `static/css/monitor_waterfall.css`, and render `s.name` (fallback `s.span_id`) + `s.details` in `templates/dashboard/partials/monitor_inspector.html`.
* **UI, Modal, Admin & API Controls:** Create Project modal checkbox (`#modal-postgres-params`), owner-editable toggle + collapsible `<details>` tuning controls in `templates/dashboard/partials/parameters.html`, Django Admin fields (`src/apps/projects/admin.py`), DRF `ProjectSerializer` / `ProjectCreateSerializer` / `ProjectUpdateSerializer` under `IsAdminOrProjectReadOnly`, and synchronized OpenAPI YAML specifications.

### 2.4 Out of Scope
* Heavy local PyTorch/CUDA cross-encoder models (`bge-reranker-large`, `ms-marco-MiniLM`) bundled into production `requirements/*.txt`.
* Reranking for `storage_type="google"` (managed server-side by Google File Search) or `storage_type="local"` (blocked in `Project.clean()` as unimplemented).
* Legacy read-only evaluation classes in `src/apps/evaluate/eval_services.py` (`SyntheticQAEvaluator`, etc.; note that `run_decisions_rag_for_evaluation` automatically inherits reranking by delegating to `execute_postgres_rag_with_decisions()`).

### 2.5 Storage-Type Guardrails (Strict `storage_type == "postgres"` Lock)
Mirroring Task 1 Hybrid Search guardrails, when `project.storage_type != "postgres"`:
* **Model & Admin (`Project.clean()`, `Project.save()`, `ProjectAdminForm.clean()`):** Silently coerce `enable_reranking = False` whenever `storage_type != "postgres"`.
* **DRF API (`ProjectCreateSerializer`, `ProjectUpdateSerializer`):** Raise HTTP `400 Bad Request` (`ValidationError`) if `enable_reranking=True` is explicitly submitted for `storage_type != "postgres"`, and coerce `enable_reranking = False` if an existing Postgres project's `storage_type` is changed away from `"postgres"`.
* **Dashboard UI & Create Modal:** Hide Reranking controls whenever `storage_type != "postgres"`.

### 2.6 Project Structure
```text
src/apps/projects/      -> Project fields, clean()/save(), migrations, views, admin, serializers
src/apps/chat/          -> llm_router.py (optional timeout & response_format kwargs on generate_llm_response)
src/apps/decisions/     -> reranker.py (new: RerankConfig, rerank_chunks, ProjectRerankPostprocessor),
                           services.py (unified rerank retrieval, pre-synthesis CRAG + merged-pool rerank, RERANKING span)
src/apps/evaluate/      -> unified_services.py (retrieve_project_chunks, build_project_config_snapshot)
templates/              -> dashboard/partials/parameters.html, create_project_modal.html,
                           evaluate_run_detail.html, monitor_inspector.html
static/css/             -> monitor_waterfall.css (.type-reranking, .bar-reranking)
Documentation/API/      -> external_swagger.yaml, swgger.yaml
Testing/unit/           -> decisions/, projects/, chat/, evaluate/, api/, telemetry/
```

### 2.7 Code Style & Domain Invariants
* Follow PEP 8, double quotes, f-strings, explicit type hints, and docstrings on non-trivial functions.
* Preserve multi-tenant isolation (`project_id` scoping; never expose `external_store_id` in URL paths).
* `execute_postgres_rag_with_decisions()` must preserve `Project.response_mode`, return a LlamaIndex `Response` (`response.source_nodes` consumed by `src/apps/chat/views.py`), preserve `"5432"`/`"psycopg"`/`"ollama"`/`"11434"` `RuntimeError` translation, and pin `verified_corrections.md` chunks outside reranking.
* Mandatory OpenAPI sync: any `Project` serializer field/validation change must update both `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` in the same task.

### 2.8 Testing Strategy
* All tests run offline under `DJANGO_ENV=testing` (in-memory SQLite) with mocked `DecisionsAPIClient`, `litellm.completion`, and `PGVectorStore` / `VectorStoreIndex` boundaries.
* Cover `Project` model/admin validation, `llm_router` `timeout`/`response_format` forwarding, `reranker.py` scoring/clamping/tie-breaking/`<=1` skip/`min_score` fallback/partial scores/`FAIL_OPEN`, `services.py` 4-way feature matrix (`hybrid` x `reranking`) + pre-synthesis CRAG merged-pool reranking + pinned `verified_corrections.md` + `RERANKING` telemetry spans, `unified_services.py` eval parity & snapshot, Monitor waterfall HTML rendering, Dashboard Parameters & Create Modal forms, and DRF API validation.

### 2.9 Boundaries
* **Always do:** Run targeted `pytest`, `Testing/regression`, `manage.py check -v 0`, `makemigrations --check --dry-run -v 0`, and OpenAPI YAML parse checks; clamp and validate all user-supplied bounds; fail open cleanly on upstream reranker errors/timeouts.
* **Ask first:** Changing Django settings files under `src/apps/my_rag_project/settings/`, adding dependencies to `requirements/*.txt`, or adding `Project` fields beyond the five reranking fields defined below.
* **Never do:** Run state-modifying git commands (`git add`/`commit`/`push`), commit secrets outside `.env`/`git_ignore/`, expose `external_store_id` in URL paths, or pass `System Context:` / HyDE prose as the scoring query to the reranker.

### 2.10 Domain Terms
* **Website projects:** Web-crawled projects persisted with `storage_type="postgres"` that share PostgreSQL storage tables and `#modal-postgres-params` controls.
* **`unified_services.py` vs. `eval_services.py`:** `unified_services.py` is the active RAG evaluation runner backing **Evaluate → Runs & Scorecards**; `eval_services.py` is a legacy module whose `run_decisions_rag_for_evaluation` delegates to `execute_postgres_rag_with_decisions()`.
* **`verified_corrections.md`:** Authoritative Q&A override chunks matched per query (`get_matching_verified_corrections`) that are pinned ahead of retrieved context outside reranking.

---

## 3. Functional Requirements

### 3.1 Data Model & Validation (`src/apps/projects/models.py`)
Add the following five fields to `Project`:

| Field Name | Django Field Type | Default | Constraints & Purpose |
| :--- | :--- | :--- | :--- |
| `enable_reranking` | `BooleanField` | `False` | Master per-project switch for Post-Retrieval Reranking. |
| `reranker_provider` | `CharField(max_length=32)` | `"decisions"` | Choices (`RERANKER_PROVIDER_CHOICES`): `decisions` (Gemini Decisions API), `litellm` (LiteLLM JSON judge). |
| `rerank_initial_top_k` | `PositiveIntegerField` | `15` | Initial candidate chunks retrieved before reranking (`3` to `50`). |
| `rerank_top_n` | `PositiveIntegerField` | `5` | Maximum top reranked chunks passed to CRAG/synthesis (`1` to `20`). |
| `rerank_min_score` | `FloatField` | `1.5` | Minimum normalized relevance score (`0.0`–`4.0`) required to keep a chunk (always retains top-1 chunk as fallback). |

* **FR-RRK-01 (Constraint Validation):**
  * `Project.clean()` must raise field-keyed `ValidationError` on invalid values and enforce:
    * `reranker_provider in {"decisions", "litellm"}`
    * `3 <= int(rerank_initial_top_k) <= 50`
    * `1 <= int(rerank_top_n) <= 20`
    * `rerank_top_n <= rerank_initial_top_k`
    * `math.isfinite(float(rerank_min_score))` and `0.0 <= float(rerank_min_score) <= 4.0` (rejecting `NaN`/`Infinity`).
  * Both `Project.clean()` and `Project.save()` must coerce `enable_reranking = False` whenever `storage_type != "postgres"`.
  * DRF `ProjectCreateSerializer` and `ProjectUpdateSerializer` must enforce identical bounds (resolving omitted fields against `self.instance` on partial `PATCH` so cross-field `rerank_top_n <= rerank_initial_top_k` is always enforced), raise HTTP `400` if `enable_reranking=True` is submitted with `storage_type != "postgres"`, and coerce `enable_reranking = False` if `storage_type` changes away from `"postgres"`.
* **FR-RRK-02 (Decoupled From Decisions Master Switch):** `enable_reranking` can be toggled independently of `ProjectDecisionConfig.is_enabled`. If `reranker_provider == "decisions"` and `GOOGLE_API_KEY` / `GEMINI_API_KEY` is missing, it fails open gracefully (see `NFR-RRK-01`).

### 3.2 Batched Reranking Service & Post-Processor (`src/apps/decisions/reranker.py`, `src/apps/chat/llm_router.py`)
Define `RerankConfig` (frozen dataclass with `@classmethod def from_project(cls, project)`) mirroring `HybridSearchConfig`, `rerank_chunks()`, and `ProjectRerankPostprocessor(BaseNodePostprocessor)`.

* **FR-RRK-03 (0–4 Query-Relevance Rubric — Decisions Provider):**
  * Format `[USER_QUERY]` and labeled candidates `[CHUNK_0] ... [CHUNK_{k-1}]` (each chunk text truncated to `1,500` characters) into a single `DecisionsAPIClient(timeout=8.0).create_decision()` call with `score` questions `chunk_0 ... chunk_{k-1}` on the `0–4` query-relevance rubric:
    * `0`: Completely unrelated to the query.
    * `1`: Mentions related keywords but does not help answer the query.
    * `2`: Partially relevant background or context; insufficient on its own.
    * `3`: Directly relevant and answers part or most of the query.
    * `4`: Authoritative, exact passage that directly and completely answers the query.
* **FR-RRK-04 (LiteLLM Fallback Provider):**
  * Extend `_build_completion_kwargs()` and `generate_llm_response()` in `src/apps/chat/llm_router.py` with optional `timeout: float = 60.0` and `response_format: Optional[Dict[str, Any]] = None` kwargs (defaulting to existing behavior when omitted).
  * When `reranker_provider == "litellm"`, invoke `generate_llm_response()` using `project.llm_model` (forcing `disable_thinking=True` when the model is a local reasoning model such as Gemma/DeepSeek/MLX), `temperature=0.0`, `timeout=8.0`, and `response_format={"type": "json_object"}`, prompting for strict JSON `{"scores": {"0": 3.5, ...}}` on the same `0.0–4.0` scale.
  * Parse JSON tolerantly (stripping markdown code fences and falling back to regex `{...}` extraction if needed).
* **FR-RRK-05 (Scoring Contract, Non-Mutating Nodes & `BaseNodePostprocessor`):**
  * **Short-Circuit Trivial Inputs:** When `len(nodes) <= 1`, skip the provider API call (`status="SKIPPED"`, `latency_ms=0`), returning the input nodes unchanged without network overhead.
  * **Score Parsing & Partial Responses:** Clamp valid finite scores to `[0.0, 4.0]`. If *zero* valid scores are parsed (provider exception, timeout, missing API key, malformed JSON, empty `answers`), trigger `FAIL_OPEN` and return original `nodes[:rerank_top_n]` unchanged. If *at least one* valid score is returned and individual chunk indices are missing or non-numeric, assign those omitted chunks `0.0` so ranking remains deterministic.
  * **Non-Mutating Output Nodes:** Construct new `NodeWithScore` instances with `score = rerank_score` (`0.0–4.0`) and shallow-copied `node` / `metadata` dicts containing both `original_vector_score` (the incoming `float(nws.score or 0.0)`) and `rerank_score`. Never mutate input `NodeWithScore` instances or their metadata dicts in place.
  * **Sorting, Thresholding & Fallback:** Sort descending by `(rerank_score, original_vector_score, -original_index)`. Filter out chunks with `rerank_score < rerank_min_score`; if all candidate chunks fall below `rerank_min_score`, retain the single highest-scoring chunk so context is never emptied. Slice surviving chunks to `rerank_top_n`.
  * **LlamaIndex Wrapper:** Implement `ProjectRerankPostprocessor(BaseNodePostprocessor)` delegating `_postprocess_nodes(nodes, query_bundle)` to `rerank_chunks()` and recording span metadata on the latest run (`last_metadata`) for telemetry emission.

### 3.3 Pipeline Ordering, CRAG & Integration (`src/apps/decisions/services.py`, `src/apps/evaluate/`, `src/apps/telemetry/`)
When `project.enable_reranking` is `True`, execute the PostgreSQL RAG pipeline in the following exact sequence:

```text
User Query
  │
  ▼
[Pre-Retrieval Gate: 2.7 Shield / 2.4 Ambiguity / 2.3 Metadata Filters]
  │
  ▼
[Initial Retrieval: Dense or Hybrid Search (retrieve_postgres_nodes), top_k = rerank_initial_top_k (default 15)]
  │
  ▼
[Post-Retrieval Reranking: Score against raw query → Filter >= rerank_min_score → Keep top_n (default 5)]
  │
  ▼
[2.5 CRAG Sufficiency Gate] ──(if insufficient)──► [Rewrite Query → Retrieve (initial_top_k) → Merge Unique → Rerank Pool → Keep top_n]
  │
  ▼
[Pin verified_corrections.md (outside reranking)] → [Answer Synthesis (LiteLLM)] → [2.6 Groundedness Verification]
```

* **FR-RRK-06 (Unified Rerank Retrieval Path & Clean Query Scoring):**
  * When `enable_reranking=False` and `enable_hybrid_search=False`, keep the existing `_build_query_engine()` path completely unchanged.
  * When `enable_reranking=True` (for **both** `enable_hybrid_search=False` and `enable_hybrid_search=True`), route retrieval through `retrieve_postgres_nodes(index, query, dense_query=dense_query_text, top_k=rerank_cfg.initial_top_k, filters=metadata_filters, config=hybrid_config)` (preserving `2.3` unfiltered fallback whenever `not nodes` or `hybrid_config.enabled and ret_meta.get("dense_hits", 0) == 0`, and emitting `retrieval.hybrid_search` spans when hybrid is enabled), then run `ProjectRerankPostprocessor` passing the **clean raw user `query`** (never `System Context:` or HyDE prose).
* **FR-RRK-07 (Pre-Synthesis CRAG, Merged-Pool Reranking & Pinned Verified Corrections):**
  * When `enable_reranking=True`, execute `2.5` CRAG (`run_corrective_rag_loop`) **before** initial Answer Synthesis so insufficient initial retrieval does not waste an LLM synthesis call prior to rewriting.
  * If CRAG triggers a query rewrite, `_broadened_retrieve(rewritten_q)` fetches up to `rerank_cfg.initial_top_k` candidates (`retrieve_postgres_nodes(..., top_k=rerank_cfg.initial_top_k, filters=None, config=hybrid_config)`), deduplicates and merges them with the initial pre-CRAG chunks, and reranks the merged pool against the **original raw `query`** (`rerank_min_score` + top-1 fallback, trimmed to `rerank_top_n`) **before** CRAG's second sufficiency check and optional web fallback.
  * Keep `verified_corrections.md` chunks (`correction_chunks`) pinned at the front **outside** reranking so authoritative overrides are never scored down, dropped, or truncated by `rerank_top_n`.
  * Synthesize once after CRAG via `get_response_synthesizer(llm=llm, response_mode=mode)` preserving `Project.response_mode`, a LlamaIndex `Response` object (`response.source_nodes` consumed by `src/apps/chat/views.py`), and `"5432"`/`"psycopg"`/`"ollama"`/`"11434"` `RuntimeError` translation. (When `correction_chunks` are present or web fallback adds un-scored chunks, ensure `bot_response` incorporates the final pinned/merged `retrieved_chunks`.)
* **FR-RRK-08 (Telemetry Span Emission & Monitor Waterfall UI):**
  * Emit a waterfall span appended to `decision_spans` / `RAGTraceLog.spans` with `span_type="RERANKING"`, `name="retrieval.rerank"`, `start_time`, `end_time`, `duration_ms`, `status` (`"APPLIED"` | `"SKIPPED"` | `"FAIL_OPEN"`), and `details` containing `provider`, `candidates_in`, `candidates_out`, `dropped_below_threshold`, `top_score`, `latency_ms`, and `status`.
  * Add `.type-reranking` and `.bar-reranking` CSS classes in `static/css/monitor_waterfall.css`, and update `templates/dashboard/partials/monitor_inspector.html` to display `s.name` (falling back to `s.span_id`) in the waterfall row label and render `s.details` cleanly inside the expandable `.span-drawer`.
* **FR-RRK-09 (Unified Evaluation Parity):**
  * In `src/apps/evaluate/unified_services.py`:
    * Update `retrieve_project_chunks(project, query, top_k=5)` so when `project.storage_type == "postgres"` and `project.enable_reranking`:
      1. Retrieve `max(rerank_cfg.initial_top_k, top_k)` candidates via `retrieve_postgres_nodes()` (preserving `2.3` metadata filters + unfiltered fallback).
      2. Rerank candidates using `ProjectRerankPostprocessor` against the raw `query` (applying production `rerank_min_score` + top-1 fallback).
      3. Cap surviving reranked nodes to `min(rerank_cfg.top_n, top_k)`, keeping `verified_corrections.md` prepending outside reranking.
    * Record `reranking_enabled` (`bool`, `False` on non-Postgres projects), `reranker_provider` (`str`), `rerank_initial_top_k` (`int`), `rerank_top_n` (`int`), and `rerank_min_score` (`float`) in `build_project_config_snapshot()` (`EvalRun.config_snapshot`).
  * Update `templates/dashboard/partials/evaluate_run_detail.html` to read snapshot keys safely with defaults for legacy runs and display an inline `<small>` badge (`Rerank: ON (provider=..., k=..., n=..., min=...)` or `Rerank: OFF`).

### 3.4 UI, Create Modal, Admin & API Controls
* **FR-RRK-10 (Dashboard Parameters Tab, Create Modal & Django Admin):**
  * **Project Parameters (`templates/dashboard/partials/parameters.html`, `src/apps/projects/views.py`):** Whenever `project.storage_type == "postgres"`, render a **"Post-Retrieval Reranking"** checkbox (`name="enable_reranking"`) and a collapsible `<details>` tuning panel containing `reranker_provider` (`<select>`), `rerank_initial_top_k` (`<input type="number" min="3" max="50">`), `rerank_top_n` (`<input type="number" min="1" max="20">`), and `rerank_min_score` (`<input type="number" min="0" max="4" step="0.1">`) with valid-range helper text, editable by project owners and staff. Reject invalid POST inputs (out-of-range numbers, `NaN`/`Inf`, invalid provider, or `rerank_top_n > rerank_initial_top_k`) cleanly via an inline amber warning banner without persisting the invalid values.
  * **Create Project Modal (`templates/dashboard/partials/create_project_modal.html`, `src/apps/projects/views.py`):** Inside `#modal-postgres-params`, render an **Enable Post-Retrieval Reranking** checkbox (`name="enable_reranking"`) alongside **Enable Adaptive HyDE** and **Enable Hybrid Search**, and persist it across both `postgres` and `website` branches in `_create_postgres_project_from_post()`.
  * **Django Admin (`src/apps/projects/admin.py`):** Expose all five fields under `ProjectAdmin.fieldsets["Parameters"]`, make tuning fields optional in `ProjectAdminForm.__init__`/`clean()` with instance defaults (preventing missing-field form errors on partial admin posts), and coerce `enable_reranking = False` whenever `storage_type != "postgres"`.
* **FR-RRK-11 (REST API & OpenAPI Sync):**
  * Expose and validate all five fields on `ProjectSerializer`, `ProjectCreateSerializer`, and `ProjectUpdateSerializer` (`/api/projects/`, `/api/projects/<id>/`) governed by `IsAdminOrProjectReadOnly`.
  * Synchronize `Documentation/API/external_swagger.yaml` (`components.schemas.Project`) and `Documentation/API/swgger.yaml` (`Project`, `ProjectCreate`, `ProjectUpdate`) in the same task.

---

## 4. Non-Functional Requirements

* **NFR-RRK-01 (Fail-Open Resilience):** If the reranker API times out (`> 8.0s`), raises an exception, lacks an API key, returns malformed JSON, or yields zero valid scores, log a warning via `logging.getLogger(__name__)`, emit a `FAIL_OPEN` telemetry span, and return the original vector-ranked `nodes[:rerank_top_n]` unchanged—never crashing chat or evaluation.
* **NFR-RRK-02 (Latency & Payload Budget):**
  * Decisions API reranking over 15 chunks must execute in **1 single HTTP request** with **0 output tokens** and target **< 400ms** added latency in staging/production (monitored via `retrieval.rerank` `latency_ms`).
  * Truncate individual chunk text sent to the reranker to `1,500` characters per chunk to keep request payloads bounded.
* **NFR-RRK-03 (Multi-Tenant Safety):** Reranking operates strictly on already tenant-isolated chunks retrieved for the authenticated user's `project_id`.
* **NFR-RRK-04 (Offline Testing):** Full unit test coverage under `DJANGO_ENV=testing` mocking `DecisionsAPIClient`, `litellm.completion`, and `PGVectorStore`.

---

## 5. Success Criteria

1. **Single-Pass Reranking & Score Replacement:** With `enable_reranking=True`, a query retrieves `rerank_initial_top_k` candidates, executes **1** batched reranker call against the clean raw `query`, constructs non-mutating `NodeWithScore` copies with clamped `rerank_score` on `node.score` + `original_vector_score` in `metadata`, promotes the highest-scoring chunk to rank #1, and passes at most `rerank_top_n` chunks downstream.
2. **Trivial Input Skip & Partial Score Determinism:** Inputs with `<= 1` node skip provider calls (`status="SKIPPED"`). Partial provider responses assign `0.0` to omitted indices; zero valid scores trigger `FAIL_OPEN`.
3. **Minimum Score Fallback:** When all candidate chunks score below `rerank_min_score`, the reranker retains the single highest-scoring chunk instead of returning an empty context list.
4. **Pre-Synthesis CRAG & Pinned Corrections:** With `enable_reranking=True` and CRAG enabled, CRAG evaluates post-rerank chunks **before** initial synthesis; on rewrite, the merged pool is reranked against raw `query` and trimmed to `rerank_top_n`; `verified_corrections.md` chunks remain pinned outside reranking.
5. **Clean Toggle-Off:** With `enable_reranking=False`, zero reranker calls are made and existing dense (`_build_query_engine()`) and hybrid (`retrieve_postgres_nodes()`) behavior is preserved.
6. **Fail-Open Safety:** When `DecisionsAPIClient` or `litellm` errors, times out (`8s`), or returns malformed output, the pipeline fails open to `nodes[:rerank_top_n]` and records `status="FAIL_OPEN"` in the `RERANKING` telemetry span.
7. **Validation & Backend Lock:** Invalid bounds (including `rerank_top_n > rerank_initial_top_k` and `NaN`/`Inf` `rerank_min_score`) are rejected cleanly across `Project.clean()`, Parameters UI (inline warning without saving invalid values), Django Admin, and DRF API; non-Postgres projects coerce `enable_reranking=False` in model/Admin saves and return HTTP `400` in DRF when `enable_reranking=True` is submitted.
8. **Unified Evaluation & Monitor Parity:** `retrieve_project_chunks()` applies reranking capped at `min(rerank_top_n, top_k)`, `EvalRun.config_snapshot` records reranking settings (rendered safely in `evaluate_run_detail.html`), and `monitor_inspector.html` + `monitor_waterfall.css` render `RERANKING` spans and `s.details`.
9. **Independent Feature Matrix & Verification Gate:** All four combinations of `(enable_hybrid_search, enable_reranking)` (`OFF/OFF`, `ON/OFF`, `OFF/ON`, `ON/ON`) work independently, and all verification commands in Section 2.2 pass 100%.

---

## 6. Risks, Limits & Mitigations

| Risk / Limit | Impact | Mitigation |
| :--- | :--- | :--- |
| **Added Query Latency:** Adding a reranking hop on top of pre-retrieval gates, CRAG, and groundedness checks increases total latency. | Medium | Run single-pass zero-output-token `gemini-decision-1` batching, skip `<= 1` candidate inputs, run CRAG before initial synthesis when reranking is ON, truncate snippets to 1,500 chars, and surface latency in Monitor waterfall. |
| **CRAG Merged-Pool Batch Size:** Initial `rerank_initial_top_k` (max 50) + CRAG broadened retrieval (max 50) could reach 100 chunks, though default `15 + 15 = 30` stays well within `MAX_CHUNKS_PER_BATCH=100`. | Low | Enforce `rerank_initial_top_k <= 50` so deduplicated merged pools never exceed `MAX_CHUNKS_PER_BATCH=100`, keeping CRAG reranking single-pass. |
| **Over-Aggressive Thresholding:** Setting `rerank_min_score` too high could drop supporting multi-hop context. | Medium | Default to a conservative `1.5` (`0–4` scale) and enforce a guaranteed top-1 retention fallback. |
| **LiteLLM Malformed JSON / Thinking Overhead:** Local reasoning models or non-JSON responses could break parsing or blow the 8s timeout. | Medium | Force `disable_thinking=True` for local Gemma/DeepSeek/MLX models, pass `timeout=8.0` and `response_format={"type": "json_object"}`, parse fences tolerantly, and fail open on 0 valid scores. |
| **Streaming SSE Proxy Timeout:** Combined pre-retrieval + reranking + CRAG + groundedness may approach proxy timeouts on slow queries. | Low | Enforce strict `8.0s` timeout on both reranker providers with instant fail-open to vector order. |

---

## 7. Detailed Implementation Plan

### Target File Allowlist
* **Models, Admin, Views, Serializers, Migrations:** `src/apps/projects/models.py`, `src/apps/projects/migrations/*.py`, `src/apps/projects/admin.py`, `src/apps/projects/views.py`, `src/apps/projects/serializers.py`
* **LLM Router & Decisions Reranker:** `src/apps/chat/llm_router.py`, `src/apps/decisions/reranker.py` *(new)*, `src/apps/decisions/services.py`
* **Unified Evaluation:** `src/apps/evaluate/unified_services.py`
* **Templates, CSS & OpenAPI:** `templates/dashboard/partials/parameters.html`, `templates/dashboard/partials/create_project_modal.html`, `templates/dashboard/partials/evaluate_run_detail.html`, `templates/dashboard/partials/monitor_inspector.html`, `static/css/monitor_waterfall.css`, `Documentation/API/external_swagger.yaml`, `Documentation/API/swgger.yaml`
* **Unit Tests:** `Testing/unit/projects/`, `Testing/unit/chat/`, `Testing/unit/decisions/`, `Testing/unit/evaluate/`, `Testing/unit/api/`, `Testing/unit/telemetry/`

### Phase 1: Model Schema, LLM Router Extensions & Reranker Service
1. **Model & Migration (`src/apps/projects/models.py`, `src/apps/projects/migrations/*.py`):**
   * Add `RERANKER_PROVIDER_CHOICES` and the 5 reranking fields to `Project`.
   * Enforce field-keyed `ValidationError` bounds (`rerank_min_score` finite in `[0.0, 4.0]`, `3 <= rerank_initial_top_k <= 50`, `1 <= rerank_top_n <= 20`, `rerank_top_n <= rerank_initial_top_k`, valid `reranker_provider`) in `clean()`, and coerce `enable_reranking = False` when `storage_type != "postgres"` in both `clean()` and `save()`.
   * Generate migration (`.venv/bin/python manage.py makemigrations projects`).
2. **LiteLLM Router Timeout & JSON Mode (`src/apps/chat/llm_router.py`):**
   * Add optional `timeout: float = 60.0` and `response_format: Optional[Dict[str, Any]] = None` parameters to `_build_completion_kwargs()` and `generate_llm_response()`, preserving existing defaults.
3. **Reranker Module (`src/apps/decisions/reranker.py`):**
   * Implement `RerankConfig` (`from_project`), Decisions & LiteLLM provider adapters (`timeout=8.0`, `1,500`-char chunk truncation, `disable_thinking=True` for local models), `rerank_chunks()`, and `ProjectRerankPostprocessor(BaseNodePostprocessor)` with `<= 1` skip, score clamping, non-mutating `NodeWithScore` copies, `min_score` + top-1 fallback, `top_n` slicing, and `FAIL_OPEN` handling.
* **Phase 1 Verification Checkpoint:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/chat/ Testing/unit/decisions/ -q --tb=short` and `.venv/bin/python manage.py check -v 0`.

### Phase 2: Query Pipeline, Pre-Synthesis CRAG, Unified Evaluation & Monitor Waterfall
4. **Decisions & Chat RAG Execution (`src/apps/decisions/services.py`):**
   * Keep `_build_query_engine()` untouched when `enable_hybrid_search=False` and `enable_reranking=False`.
   * When `enable_reranking=True`, route retrieval through `retrieve_postgres_nodes(top_k=rerank_cfg.initial_top_k)` (preserving `2.3` unfiltered fallback) → `ProjectRerankPostprocessor` (against raw `query`) → **2.5 CRAG** (with broadened `retrieve_postgres_nodes()` + unique merge + merged-pool rerank against raw `query` before second sufficiency check) → pinned `verified_corrections.md` → single `get_response_synthesizer()` synthesis (`Response.source_nodes` and `RuntimeError` translation preserved).
   * Emit `span_type="RERANKING"`, `name="retrieval.rerank"` spans to `decision_spans`.
5. **Unified Evaluation (`src/apps/evaluate/unified_services.py`, `templates/dashboard/partials/evaluate_run_detail.html`):**
   * Apply reranking in `retrieve_project_chunks()` (retrieving `max(initial_top_k, top_k)` candidates, capping output to `min(top_n, top_k)`, keeping `verified_corrections.md` pinned outside reranking).
   * Record reranking fields in `build_project_config_snapshot()` and display the safe Rerank badge in `templates/dashboard/partials/evaluate_run_detail.html`.
6. **Monitor Waterfall Display (`static/css/monitor_waterfall.css`, `templates/dashboard/partials/monitor_inspector.html`):**
   * Add `.type-reranking` / `.bar-reranking` CSS rules and update `monitor_inspector.html` to render `s.name` (fallback `s.span_id`) and `s.details` in the drawer.
* **Phase 2 Verification Checkpoint:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/evaluate/ Testing/unit/telemetry/ -q --tb=short` and `.venv/bin/python manage.py check -v 0`.

### Phase 3: UI, Create Modal, Django Admin, REST API & OpenAPI Sync
7. **Dashboard Parameters Tab, Create Modal & Django Admin (`src/apps/projects/views.py`, `admin.py`, `templates/dashboard/partials/`):**
   * Add Reranking toggle + collapsible `<details>` controls + inline validation warnings (without saving invalid values) to `parameters.html` and `project_parameters_view()` for `storage_type == "postgres"`.
   * Add `enable_reranking` checkbox to `#modal-postgres-params` in `create_project_modal.html` and persist it in `_create_postgres_project_from_post()` across both `postgres` and `website` branches.
   * Expose all five fields in `ProjectAdmin.fieldsets["Parameters"]` and `ProjectAdminForm.clean()` (with instance defaults + non-Postgres coercion).
8. **DRF API & OpenAPI (`src/apps/projects/serializers.py`, `Documentation/API/`):**
   * Expose and validate all five fields on `ProjectSerializer`, `ProjectCreateSerializer`, and `ProjectUpdateSerializer` (including `self.instance` fallback on `PATCH` and HTTP `400` on non-Postgres `enable_reranking=True`).
   * Synchronize `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.
* **Phase 3 Verification Checkpoint:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/api/ -q --tb=short` and OpenAPI YAML parse check.

### Phase 4: Full Verification Gate
9. Run all Section 2.2 commands (`Testing/unit`, `Testing/regression`, `manage.py check -v 0`, `makemigrations --check --dry-run -v 0`, and OpenAPI YAML parse check) and confirm 100% pass.
