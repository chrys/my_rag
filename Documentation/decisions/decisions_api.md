# Gemini Decisions API (`gemini-decision-1`) Documentation

## 1. Overview

The **Gemini Decisions API** (`gemini-decision-1` on Google AI Studio / Gemini `v1beta`) is a closed-set, zero-output-token structured classification and scoring engine. Unlike generative text models that stream JSON token-by-token, `gemini-decision-1` evaluates up to **1,000 independent structured questions** against a shared input payload in a single prefill pass (~150–250 ms) and returns calibrated probabilities and confidence metrics with **$0 output token billing**.

In `my_rag`, the Decisions API lives in the dedicated [`src/apps/decisions/`](file:///Users/chrys/Projects/my_rag/src/apps/decisions/) Django app and is strictly scoped to **PostgreSQL (`pgvector`)** projects (`project.storage_type == "postgres"` or `store_id` starting with `postgres_` / `rag_`). Google File Search (`google`) and legacy `local` backends are untouched.

### Supported Question Primitives
- **`noul` (Boolean Yes/No):** Returns a calibrated probability `P(true)` in `[0.01, 0.99]` and `confidence`.
- **`choice` (Single-Select Categorical):** Selects one option key from `2` to `255` mutually exclusive `criteria` descriptions, returning `choice`, `probabilities`, and `confidence`.
- **`score` (Ordered Rubric Rating):** Grades input across `2` to `255` ordered rubric levels (`0..N-1`), returning probability-weighted expected `score`, `probabilities`, `legend`, and `confidence`.

---

## 2. Architecture & Modules (`src/apps/decisions/`)

| File | Responsibility |
|---|---|
| [`models.py`](file:///Users/chrys/Projects/my_rag/src/apps/decisions/models.py) | Defines `ProjectDecisionConfig` (OneToOne with `Project`), auto-provisioned via `post_save` signal for Postgres projects, storing per-feature toggles, calibrated thresholds, and customizable enterprise taxonomy enums. |
| [`client.py`](file:///Users/chrys/Projects/my_rag/src/apps/decisions/client.py) | `DecisionsAPIClient` wrapper normalizing `DecisionAnswer` and `DecisionResult`. Calls `google.genai.Client(http_options={"api_version": "v1beta"}).decisions.create(...)` with automatic `httpx` fallback to `POST https://generativelanguage.googleapis.com/v1beta/decisions`. |
| [`services.py`](file:///Users/chrys/Projects/my_rag/src/apps/decisions/services.py) | Implements all 7 use cases (2.1–2.7), dynamic single-pass batching (`run_pre_retrieval_decisions_gate`), and the full Postgres chat orchestration helper (`execute_postgres_rag_with_decisions`). |
| [`serializers.py`](file:///Users/chrys/Projects/my_rag/src/apps/decisions/serializers.py) | `ProjectDecisionConfigSerializer` with bounds validation (`[0, 1]` for probabilities, `[0, 4]` for rubrics, and `2..254` keys reserving `"any"` for taxonomy enums). |
| [`admin.py`](file:///Users/chrys/Projects/my_rag/src/apps/decisions/admin.py) | Registers `ProjectDecisionConfigAdmin` on both `django.contrib.admin.site` and `custom_admin_site`. |

### Fail-Open & Offline Test Isolation Guarantees
- **Runtime Fail-Open:** If `GOOGLE_API_KEY` / `GEMINI_API_KEY` is missing or an upstream API error/timeout occurs, `DecisionsAPIClient.create_decision()` logs a warning and returns `DecisionResult(answers={}, error=...)`. Callers degrade safely without breaking ingestion or chat.
- **Test Isolation:** `src/apps/my_rag_project/settings/settings_test.py` sets `DECISIONS_LIVE_API_ENABLED = False` so automated unit tests never make accidental live Gemini calls unless explicitly passed an API key or mocked.

---

## 3. Implemented Capabilities (2.1 – 2.7)

### 2.1 Batch Metadata Tagging in One Pass
- **Entrypoint:** `extract_batch_taxonomy_metadata()` / `analyze_and_filter_document_chunks()` wired into `LlamaIndexIngestionPipeline.index_document` ([`src/apps/documents/services.py`](file:///Users/chrys/Projects/my_rag/src/apps/documents/services.py)) and `upload_document` ([`src/apps/documents/views.py`](file:///Users/chrys/Projects/my_rag/src/apps/documents/views.py)).
- **Behavior:** Evaluates up to 4 taxonomy `choice` questions in one pass:
  - `document_category` (default options: `policy`, `technical_doc`, `financial_report`, `contract_legal`, `sop_manual`, `general_reference`)
  - `target_audience` (default options: `all_employees`, `engineering`, `executive_leadership`, `legal_compliance`, `external_customers`, `hr_operations`)
  - `sensitivity_level` (default options: `public`, `internal`, `confidential`, `restricted`)
  - `applicable_jurisdiction` (default options: `global`, `us`, `eu_gdpr`, `uk`, `apac`, `other`)
- **Persistence:** Populates PGVector node `metadata_` JSONB columns and stores extracted tags on `Document.custom_metadata`.

### 2.2 Chunk Quality & Information Density Filtering
- **Entrypoint:** `filter_chunks_by_information_density()` / `analyze_and_filter_document_chunks()`.
- **Behavior:** Before embeddings are generated, candidate chunks are packed into labeled batches (`[CHUNK_0]`..`[CHUNK_N]`, up to 100 chunks per API call; combined into the same call as 2.1 for the initial batch when both are enabled) and graded on a 5-level (`0`–`4`) `score` rubric (`0`: boilerplate headers/disclaimers/TOC; `4`: high-density standalone facts).
- **Threshold:** `ProjectDecisionConfig.chunk_quality_threshold` defaults to `2.2` (initialized from `settings.DECISIONS_CHUNK_QUALITY_THRESHOLD`, configurable via env `DECISIONS_CHUNK_QUALITY_THRESHOLD`).
- **Fallback:** If every chunk in a document scores below threshold, the single highest-scoring chunk is retained so valid documents still index cleanly.

### 2.3 Pre-Retrieval Metadata Filter Construction
- **Entrypoint:** `build_pre_retrieval_metadata_filters()` (or batched via `run_pre_retrieval_decisions_gate()`).
- **Behavior:** Supplies each taxonomy dimension's configured options plus `"any"` (`"No specific filter implied by the user query; applies across all options"`) as `choice` questions. Any dimension choosing a value other than `"any"` with `confidence >= metadata_filter_confidence` (default `0.60`) becomes an `ExactMatchFilter` inside a LlamaIndex `MetadataFilters(condition=FilterCondition.AND)` passed to `index.as_query_engine(..., filters=metadata_filters)`.
- **Fallback:** If filtered PGVector search returns empty or 0 source nodes, retrieval automatically retries once without metadata filters.

### 2.4 Ambiguity Detection & Clarification Trigger
- **Entrypoint:** `evaluate_query_ambiguity()` (batched via `run_pre_retrieval_decisions_gate()`).
- **Behavior:** Grades query specificity on a `0`–`4` `score` rubric before vector search. If `score < ambiguity_threshold` (default `1.5`), retrieval is bypassed and the assistant immediately returns a polite clarifying prompt.

### 2.5 Corrective RAG (CRAG) Sufficiency Gate
- **Entrypoint:** `evaluate_crag_context_sufficiency()` and `run_corrective_rag_loop()`.
- **Behavior:** Evaluates retrieved chunks with a single `noul` question: `"Is the provided context sufficient to answer the user's query completely without extrapolation?"`.
- **Corrective Loop:** If `P(sufficient) < crag_sufficiency_threshold` (default `0.70`), performs a 1-step LiteLLM query rewrite (`_default_rewrite_query`) and broadened unfiltered PGVector re-retrieval (`index.as_retriever(similarity_top_k=5)`), merging unique chunks and re-synthesizing. If still insufficient and `enable_crag_web_fallback` is `True`, runs a web search fallback (`_default_web_search_fallback`) before synthesis.

### 2.6 Pre-Flight Hallucination & Groundedness Check
- **Entrypoint:** `evaluate_answer_groundedness()` and `verify_or_regenerate_answer()`.
- **Behavior:** Evaluates `(user_query, retrieved_context, generated_answer)` in one pass with:
  - `is_grounded` (`type: "noul"`, threshold default `0.70`)
  - `citation_accuracy` (`type: "score"`, 0–4 rubric, threshold default `2.0`)
- **Regeneration & SSE Buffering:** If either threshold fails, performs 1 strict-grounding regeneration attempt; if still ungrounded, returns a safe abstention message (`SAFE_ABSTENTION_MESSAGE`). On Postgres SSE streams (`stream=True`), verification completes *before* emitting SSE token events so ungrounded text is never streamed.

### 2.7 Prompt Injection & Jailbreak Shield
- **Entrypoint:** `evaluate_prompt_injection_shield()` (batched with 2.4 and 2.3 in `run_pre_retrieval_decisions_gate()`).
- **Behavior:** Packs 4 `noul` security primitives into the pre-retrieval call against the user query and any runtime client instructions:
  - `direct_instruction_override`
  - `system_prompt_extraction`
  - `cross_tenant_probe`
  - `tool_or_role_spoofing`
- **Action:** If any primitive yields `noul >= injection_threshold` (default `0.70`), retrieval is blocked, a deterministic refusal response is returned (HTTP `200` JSON / SSE / HTMX), and triggered primitives are recorded in Telemetry.

---

## 4. Configuration Reference (Admin-Only Toggling)

Toggling and modifying Gemini Decisions API configuration—both the master switch (`is_enabled`) and individual 2.1–2.7 gates/thresholds—is restricted strictly to administrator users (`is_staff` or `is_superuser`). When `is_enabled` is `False`, all 7 Decisions API capabilities short-circuit immediately with zero API calls.

### 4.1 Django Admin (`ProjectAdmin` & `ProjectDecisionConfigAdmin`)
- **Project Edit Page (`/rag/admin/projects/project/<id>/change/`):** Open the **`Decisions API`** tab to toggle the master switch (`decisions_is_enabled`), individual 2.1–2.7 capability booleans, and thresholds directly on the project.
- **Decisions Changelist (`/rag/admin/decisions/projectdecisionconfig/`):** Toggle `is_enabled` and all 7 capability switches inline via `list_editable`, or use the bulk actions **Enable Gemini Decisions API (master switch ON)** / **Disable Gemini Decisions API (master switch OFF)**.

### 4.2 Dashboard Parameters UI
Navigate to **`Project -> Parameters`** for any `postgres` project:
- **Admin users (`is_staff` / `is_superuser`):** Can toggle `is_enabled` (master switch), individual gates (2.1–2.7), numeric thresholds, and taxonomy JSON mappings.
- **Non-admin users:** See a read-only status badge (`ENABLED` / `DISABLED`); form submissions cannot mutate `ProjectDecisionConfig`.

### 4.3 REST API Endpoint (Admin-Only)
- **URL:** `/rag/api/projects/{id}/decisions-config/` (supports `GET`, `PUT`, `PATCH`, `POST`, documented in `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`).
- **Auth:** Restricted strictly to `is_staff` / `is_superuser` administrators via `IsAdminUserOnly` (returns `403 Forbidden` for non-admin users, even project owners).
- **Example `PATCH` (Disable / Re-enable Master Switch & Tune Thresholds):**
  ```json
  {
    "is_enabled": true,
    "chunk_quality_threshold": 2.4,
    "ambiguity_threshold": 1.5,
    "crag_sufficiency_threshold": 0.7,
    "enable_crag_web_fallback": true,
    "groundedness_threshold": 0.75,
    "citation_accuracy_threshold": 2.0,
    "injection_threshold": 0.7
  }
  ```

---

## 5. Telemetry & Waterfall Observability

Chat requests on `postgres` projects attach `DECISIONS_GATE` spans to `RAGTraceLog.spans` (inspectable under the **`5. Monitor`** tab):
- `decisions.pre_retrieval_gate` — status `PROCEED`, `CLARIFY`, `BLOCK_INJECTION`, or `SKIPPED`; details include `triggered_primitives`, `ambiguity_score`, `filters`, and `api_latency_ms`.
- `decisions.crag_sufficiency_gate` — status `SUFFICIENT`, `INSUFFICIENT`, or `SKIPPED`; details include `initial_probability`, `final_probability`, `rewritten`, `rewritten_query`, `web_fallback_used`, and `chunk_count`.
- `decisions.groundedness_check` — status `PASSED`, `REGENERATED`, `ABSTAINED`, or `SKIPPED`; details include `grounded_prob` and `citation_score`.

---

## 6. Evaluation Integration (`src/apps/evaluate/`)

All three evaluation workflows in [`src/apps/evaluate/`](file:///Users/chrys/Projects/my_rag/src/apps/evaluate/eval_services.py) support side-by-side **With vs. Without Decisions API** benchmarking by checking `is_decisions_enabled_for_project(project)` and persisting `decisions_enabled` on `EvaluationRun`, `ManualEvaluationRun`, and `LocalLLMEvaluationRun`:

1. **Automated A/B Ragas Evaluation (`execute_evaluation_run` & `evaluation_results`):**
   - Routes `postgres` projects with `is_enabled=True` through `run_decisions_rag_for_evaluation()` (pre-retrieval gates + filters + CRAG + groundedness verification) and compares against baseline `is_enabled=False` runs in [`metrics_grid.html`](file:///Users/chrys/Projects/my_rag/templates/evaluate/metrics_grid.html) via an **A/B Decisions API Comparison** panel.
2. **Synthetic QA Recall & 7-Criterion Benchmark (`SyntheticQAEvaluator`, `retrieve_project_context_chunks`, `run_local_llm_benchmark_pipeline`):**
   - Applies pre-retrieval metadata filters in Synthetic QA recall (`decisions_enabled` reported in `results`) and wires pre-retrieval gates + CRAG retrieval + groundedness verification into multi-model benchmarks so quality gains and `reply_time` latency overhead are measured directly.
3. **Adversarial & Edge-Case Manual Workspace (`generate_answer_for_manual_item`):**
   - Executes the exact chat-parity Decisions pipeline for `postgres` projects with `is_enabled=True`, surfacing `[Decisions Gate: BLOCK_INJECTION]` / `[Decisions Gate: CLARIFY]` citations in [`manual_eval_workspace.html`](file:///Users/chrys/Projects/my_rag/templates/evaluate/manual_eval_workspace.html).

For complete step-by-step A/B testing instructions and sample CSVs, see [nov-1_decisions_evaluation_guide.md](file:///Users/chrys/Projects/my_rag/Design/Nov-26/Nov-1/nov-1_decisions_evaluation_guide.md).
