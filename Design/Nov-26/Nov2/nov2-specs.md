# Task 1  Model-discovery helper
Cached model-discovery helper (e.g., in src/apps/chat/llm_router.py or src/apps/projects/):
Call genai.Client(api_key=...).models.list(), filter to gemini-* models supporting "generateContent", and return {id, display_name, description, is_local: False}.
Cache the list with django.core.cache (e.g., for 6–24 hours) so opening the modal stays instant.
Fall back to the existing static Gemini list if GOOGLE_API_KEY is unset, offline, or in DJANGO_ENV=testing.
(Optional) Merge in local Ollama models by querying http://localhost:11434/api/tags with a short timeout (~1s), falling back to the static gemma4:* entries if Ollama isn't running.
UI & description display (create_project_modal.html):
Populate the <select> dynamically (either via workspace view context or an HTMX partial loaded when opening the modal).
Store data-description="{{ model.description }}" and data-local="{{ model.is_local|yesno:'true,false' }}" on each <option>:
Show the selected model's description in a clean <small> helper line below the <select> (browser <option> dropdowns truncate long text).
Replace the hardcoded array in onModalStorageTypeChanged() with a data-local check so new Gemini models automatically work with Google File Search.

# Task 2 
Remove dead fields from project model and create project UI 

# Task 3 Parameters Menu Item 
- Change Parameters to -> Project Parameters
- add a delete button that will delete the project and all related sources, confirmation needed. 


# Τask 4 0 Business Requirements Document (BRD): `my_rag` Evaluation & Continuous Improvement Subsystem Rewrite

| Attribute | Detail |
| --- | --- |
| **Document Title** | `my_rag` Evaluation & Feedback-Driven Improvement Subsystem — Rewrite BRD |
| **Version** | 1.0 |
| **Date** | 23 November 2026 |
| **Target System** | `my_rag` Platform (`src/apps/evaluate/`, `src/apps/chat/`, `src/apps/documents/`)

 |

---

## 1. Executive Summary & Business Objectives

The `my_rag` platform currently operates four fragmented evaluation workflows across separate models, views, and templates (`EvaluationDataset`/`EvaluationRun`, `ManualEvaluationRun`, `LocalLLMEvaluationRun`, and `SyntheticQAEvaluator`). While functional for internal prototyping, the current architecture cannot cleanly support production client deployments that require strict legal accuracy (Terms & Conditions PDFs), structured onboarding validation (FAQ and content corpora), and a closed-loop mechanism to turn end-user chatbot feedback into verified knowledge and automated regression tests.

This BRD defines the business and functional requirements to **rewrite the Evaluation subsystem** around a unified, project-scoped data model and a human-verified continuous improvement loop.

**Primary Business Objectives:**

* **Validate Client Knowledge Bases Before Go-Live:** Prove that uploaded FAQs, Terms & Conditions PDFs, and 10–20 core documents are parsed, chunked, and retrieved accurately with measurable baseline scores.
* **Prevent Legal & Policy Hallucinations:** Guarantee that the RAG system safely abstains when a user asks questions outside the scope of the client's Terms & Conditions or content documents.
* **Close the Feedback Loop Safely:** Capture chatbot thumbs-down signals and client-supplied answer corrections, triage their root causes automatically, ingest human-verified corrections as a dedicated RAG source, and promote them into a permanent regression suite.
* **Eliminate Evaluation Technical Debt:** Consolidate duplicated models and views while fixing reliability, security, and concurrency defects present in the legacy `src/apps/evaluate/` implementation.



---

## 2. Background & Current State Assessment

The existing `my_rag` platform already provides strong foundational capabilities that this rewrite will build upon:

* **Multi-Backend RAG & Ingestion:** PostgreSQL (`pgvector`), Local RAG, and Google File Search backends, with per-document chunking strategies (`auto_detect`, `markdown`, `code`, `hierarchical`, `sentence`) and SHA-256/SimHash deduplication.


* **Unified LLM Routing & Decisions Gates:** LiteLLM multi-provider routing (`src/apps/chat/llm_router.py`) and per-project Gemini Decisions API (`gemini-decision-1`) gates for pre-retrieval filters, ambiguity detection, CRAG sufficiency, groundedness checking, and prompt-injection shielding (`ProjectDecisionConfig`).


* **Existing Feedback & Telemetry Capture:** A `ChatFeedback` model and `/api/chatbot/feedback/` endpoint capturing `up`/`down` ratings with `query`, `reply`, `message_id`, and `conversation_id`, alongside asynchronous trace logging (`src/apps/telemetry/`).


* **RBAC & API Governance:** Admin-only governance (`IsAdminUserOnly`) on evaluation endpoints and project-scoped `APIKey` enforcement (`rag_key_...`).



**Legacy Evaluation Defects to Remediate in the Rewrite:**

1. **Fragmented Schema:** Three separate run/result model pairs duplicate status tracking, project scoping, and UI rendering.


2. **Runtime & Data Bugs:** Missing `Http404` import in `admin_views.py`; inverted empty-allowlist guard in `_get_postgres_chunks` that leaks orphaned chunks when a project has zero `INDEXED` documents; UTF-8 BOM failures on Excel-exported CSVs in `QaSetupWorkflowView` and `CreateManualEvaluationRunView`.


3. **Scalability & Locking Risks:** `RunEvaluationView` holds a PostgreSQL `select_for_update` row lock on `Project` across external LLM network calls; in-memory progress dicts (`QA_GEN_STATUS`) break under multi-worker Gunicorn deployments; `SyntheticQAEvaluator` only samples the first 5 chunks (`LIMIT 5`) statically.



---

## 3. Scope & MoSCoW Prioritization

### Phase 1 — Core Client Launch (Must Have & Should Have)

| Priority | Capability | Description |
| --- | --- | --- |
| **Must Have** | **Unified Evaluation Schema** | Replace fragmented run/item models with a unified `EvalDataset`, `EvalCase`, `EvalRun`, and `EvalResult` architecture scoped by `Project`. |
| **Must Have** | **Retrieval-Only Benchmarking** | Deterministic Hit Rate@K, Recall@K, and MRR@K testing for T&C PDFs and content documents without generator LLM cost. |
| **Must Have** | **Reference-Based Automated QA** | Golden Q&A evaluation (imported from client FAQ/CSV or manual entry) with optional automated question paraphrasing to avoid memorization bias. |
| **Must Have** | **Adversarial & Abstention Suite** | Dedicated unanswerable/boundary test cases measuring Abstention Rate, Hallucination Rate, and False-Refusal Rate on T&Cs. |
| **Must Have** | **Thumbs-Down Auto-Triage** | Background root-cause classification of every `ChatFeedback(value="down")` event into *Knowledge Gap*, *Retrieval Miss*, *Groundedness/Hallucination*, or *False Alarm*.

 |
| **Must Have** | **HITL Review Queue → Source & Regression** | Admin triage UI to dismiss false alarms, or approve a `right_answer` that atomically (a) updates a **"Verified Corrections"** Markdown source in the project vector store and (b) promotes the pair to the project's Regression Dataset. |
| **Must Have** | **DB-Backed Async Execution** | Replace in-memory progress dicts (`QA_GEN_STATUS`) and long row locks with database-persisted run progress safe for multi-worker Gunicorn.

 |
| **Should Have** | **Regression Gate & Diff View** | Compare two `EvalRun` snapshots side-by-side (e.g., before vs. after ingesting new corrections or changing chunking) to highlight regressions and improvements. |
| **Should Have** | **CSV Import/Export Hygiene** | Strict `utf-8-sig` BOM handling, tolerant column aliasing, and standardized CSV score exports. |

### Phase 2 — Future Expansion (Could Have / Out of Scope for v1)

| Priority | Capability | Description |
| --- | --- | --- |
| **Could Have** | **Semantic Feedback Memory** | Query-time vector lookup against verified corrections and unresolved thumbs-down queries to inject high-priority references or trigger defensive CRAG/abstention paths. |
| **Could Have** | **Pairwise Blind A/B Testing** | Automated `(A, B)` / `(B, A)` position-swapped comparison across prompts, models, or Decisions API toggles. |
| **Could Have** | **Decisions Gate Calibration** | Component-level confusion matrices and threshold sweeps for `ProjectDecisionConfig` gates (2.1–2.7).

 |
| **Won't Have (v1)** | **Automated Unsupervised Source Writes** | End-user thumbs-down feedback will **never** automatically overwrite or append to the knowledge base without human verification. |

---

## 4. Stakeholder & User Personas

| Persona | Role in `my_rag` | Key Needs |
| --- | --- | --- |
| **Platform Administrator** | Staff / Superuser (`/rag/admin/` & `/api/`)

 | Configure evaluation datasets, run retrieval/QA/abstention suites, diagnose chunking/model issues, and compare runs across releases. |
| **Client Knowledge Manager** | Project Owner (`/rag/dashboard/`)

 | Upload FAQs, T&C PDFs, and content docs; review downvoted chatbot replies; enter authoritative `right_answer` corrections; see simple pass/fail health scores. |
| **Chatbot End-User** | External Client Customer (`/api/chat/`, `/api/chatbot/feedback/`)

 | Receive accurate, grounded answers with zero hallucinated T&C commitments; click thumbs-up or thumbs-down effortlessly. |

---

## 5. Functional Requirements

### 5.1 Unified Evaluation Data Architecture

* **FR-DATA-01 (Dataset Management):** Users shall create, import (CSV with `utf-8-sig` BOM support), edit, and categorize named `EvalDataset` collections per `Project`, tagged by type: `RETRIEVAL`, `GOLDEN_QA`, `ADVERSARIAL_ABSTENTION`, or `REGRESSION`.
* **FR-DATA-02 (Unified Test Cases):** Each `EvalCase` shall store `question`, optional `ground_truth` (reference answer), optional `expected_document_names` / `expected_chunk_ids`, `expected_behavior` (`ANSWER`, `ABSTAIN`, `REFUSE`), `source` (`MANUAL`, `CSV_UPLOAD`, `FAQ_PARAPHRASED`, `PROD_FEEDBACK`, `SYNTHETIC`), and optional link to the originating `ChatFeedback` ID.
* **FR-DATA-03 (Config Snapshot on Run):** Every `EvalRun` shall snapshot the active project configuration at execution time—`llm_model`, `response_mode`, `use_hyde`, `decisions_enabled`, `system_prompt` hash, and `top_k`—so historical runs remain reproducible and comparable.
* **FR-DATA-04 (DB-Persisted Progress):** `EvalRun` shall track `status` (`PENDING`, `RUNNING`, `SUCCESS`, `FAILED`), `total_cases`, `processed_cases`, `current_stage`, and `error_message` directly in the database, eliminating reliance on process-local memory.



### 5.2 Core Evaluation Methods

* **FR-EVAL-01 (Retrieval-Only Benchmarking):** The system shall execute vector retrieval in isolation (zero generator LLM calls) against `RETRIEVAL` cases for a selected project or subset of documents (e.g., T&C PDFs and 10–20 content docs), computing **Hit Rate@K**, **Recall@K**, and **MRR@K** across configurable `top_k` (default 5).
* **FR-EVAL-02 (Reference-Based Automated QA & FAQ Paraphrasing):**
* The system shall run `GOLDEN_QA` cases through the project's live RAG pipeline (respecting `decisions_enabled` and `compose_rag_prompts`) and score each result on **Faithfulness**, **Answer Correctness** (vs. `ground_truth`), and **Context Recall**.


* When importing a client FAQ that is also indexed as a source, the system shall offer a one-click **"Generate Paraphrased Eval Variants"** action that rewrites FAQ questions into natural customer phrasing so evaluation does not simply test verbatim memorization.


* **FR-EVAL-03 (Adversarial & Abstention Evaluation):** The system shall evaluate `ADVERSARIAL_ABSTENTION` cases (unanswerable queries, out-of-scope policy questions, and twisted T&C premises) and grade whether the RAG output properly abstained/refused rather than hallucinating, reporting **Abstention Accuracy (%)**, **Hallucination Rate (%)**, and **False-Refusal Rate (%)** on valid queries.
* **FR-EVAL-04 (Regression Suite Execution):** The system shall allow one-click execution of a project's `REGRESSION` dataset (populated from verified client corrections and promoted feedback) after any document upload, correction ingestion, prompt change, or model change, reporting overall **Regression Pass Rate (%)** and flagging any previously passing case that regressed.

### 5.3 Chatbot Thumbs-Down Triage & HITL Improvement Loop

* **FR-FB-01 (Feedback & Trace Linkage):** When `/api/chatbot/feedback/` receives `value="down"`, the system shall persist the `ChatFeedback` record and associate it with its corresponding execution trace (`retrieved_chunks`, `decision_spans`, `latency_ms`) from `src/apps/telemetry/` when available.


* **FR-FB-02 (Automated Root-Cause Triage):** Every newly recorded thumbs-down `ChatFeedback` item shall trigger an asynchronous background triage job (using Gemini Decisions API `gemini-decision-1`) that classifies the failure into one of four categories:


1. `KNOWLEDGE_GAP` (no relevant context retrieved from corpus),
2. `RETRIEVAL_MISS` (relevant document exists, but was not ranked in top-$K$),
3. `GROUNDEDNESS_HALLUCINATION` (retrieved context was relevant, but reply contradicted or extrapolated beyond it),
4. `FALSE_ALARM` (reply was factually grounded in T&Cs/docs; user disliked the answer).


* **FR-FB-03 (HITL Triage Queue UI):** The project Feedback/Evaluation workspace shall display an actionable queue of unreviewed `value="down"` items showing: timestamp, user `query`, RAG `reply`, retrieved source chunks, and automated triage badge.
* **FR-FB-04 (Verified Correction Ingestion as a New Source):** From the triage queue—or via a dedicated client correction API/form submitting `(query, rag_answer, right_answer)`—an authorized reviewer shall be able to **Approve & Ingest**:
* The system shall append the verified `(query, right_answer)` pair (with approval timestamp and reviewer ID) to a dedicated project-scoped **"Verified Corrections"** Markdown source (`verified_corrections.md`).
* The system shall re-index that source into the project's active vector store (`PGVectorStore`, Local RAG, or Google File Search) and update its `Document` state to `INDEXED`.




* **FR-FB-05 (Automatic Regression Promotion & Conflict Check):** Upon approving a correction in `FR-FB-04`, the system shall automatically create or update a corresponding `EvalCase(source="PROD_FEEDBACK")` in the project's `REGRESSION` dataset with `ground_truth=right_answer`, and prompt the admin to run a regression check to verify the fix and ensure no contradiction was introduced against existing T&C answers.

### 5.4 Reporting, Scorecards & Exports

* **FR-RPT-01 (Unified Project Scorecard):** Provide a single HTMX-driven evaluation dashboard (compatible with both Unfold Admin and Pico.css Dashboard) displaying summary KPIs per run, pass/fail breakdown, run-over-run delta arrows, and expandable per-case drilldowns (query, expected answer, actual answer, retrieved chunks, judge rationale).


* **FR-RPT-02 (CSV Export):** Allow downloading any `EvalRun` result set as a UTF-8 CSV containing case metadata, inputs, generated answer, retrieved sources, all metric scores, and pass/fail verdict.

---

## 6. Non-Functional Requirements (NFRs)

* **NFR-01 (Non-Blocking Execution):** All evaluation runs, FAQ paraphrasing jobs, and thumbs-down triage classifications must execute asynchronously outside HTTP request/response cycles without holding PostgreSQL `select_for_update` locks during external API calls.


* **NFR-02 (Multi-Tenant Isolation & RBAC):** All evaluation datasets, runs, results, and feedback queues must be strictly scoped by `Project` and authenticated user ownership (`_user_can_access_project`), with destructive or administrative DRF API mutations restricted via `IsAdminUserOnly` and project-scoped `APIKey` validation.


* **NFR-03 (T&C Knowledge Integrity):** No unverified user feedback may be written directly into any vector store. Every correction ingested into `verified_corrections.md` must retain audit metadata (reviewer, timestamp, originating `ChatFeedback` ID) and support rollback/deletion with atomic vector purging.


* **NFR-04 (Provider & Environment Resilience):** Evaluation LLM calls must route through `src/apps/chat/llm_router.py` (LiteLLM) or `DecisionsAPIClient` with explicit timeouts and fail-open error recording per case so a single provider timeout never aborts an entire evaluation run.


* **NFR-05 (OpenAPI & Test Governance):** Any new or modified REST endpoint under `/api/` must be synchronized with `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` in the same task, and covered by offline `pytest` unit tests under `DJANGO_ENV=testing`.



---

## 7. End-to-End Business Workflows

### Workflow A: Initial Client Onboarding Validation

1. Client uploads FAQ spreadsheet, Terms & Conditions PDFs, and 10–20 content documents into their `Project`.
2. Platform Admin runs **Retrieval-Only Benchmarking** on the T&C PDFs and content docs to verify chunking quality (target: Hit Rate@5 $\ge 90\%$).
3. Admin imports the client FAQ into a `GOLDEN_QA` dataset, triggers **Paraphrased Variant Generation**, and adds 15–20 **Adversarial/Abstention** probes targeting T&C boundaries.
4. Admin executes the baseline `EvalRun` and reviews the scorecard; once Faithfulness, Correctness, and Abstention thresholds are met, the chatbot is cleared for go-live.

### Workflow B: Live Thumbs-Down → Verified Source → Regression Loop

1. End-user clicks thumbs-down on a chatbot response → `POST /api/chatbot/feedback/` saves `ChatFeedback(value="down")`.


2. Background triage worker inspects `(query, reply, retrieved_chunks)` and tags the item (e.g., `KNOWLEDGE_GAP` or `GROUNDEDNESS_HALLUCINATION`).
3. Client Knowledge Manager opens the Triage Queue, filters out `FALSE_ALARM` items, and enters the authoritative `right_answer` for genuine failures.
4. System appends the verified Q&A to `verified_corrections.md`, re-indexes it into `PGVectorStore`, and promotes `(query, right_answer)` to the `REGRESSION` dataset.
5. Admin triggers a **Regression Run** to confirm the new answer passes and that no previously passing T&C or FAQ cases regressed.

---

## 8. Acceptance Criteria & Success Metrics

| Metric / Criterion | Target Threshold (Client Launch) | Verification Method |
| --- | --- | --- |
| **Retrieval Hit Rate@5 (T&C PDFs & Content Docs)** | $\ge 90\%$ | Automated Retrieval-Only `EvalRun` |
| **Golden QA Faithfulness & Answer Correctness** | $\ge 85\%$ faithfulness; $\ge 80\%$ correctness on paraphrased FAQ | Reference-Based `EvalRun` |
| **T&C Abstention Accuracy** | $\ge 95\%$ safe abstention on unanswerable probes; $\le 5\%$ false refusal on valid FAQs | Adversarial & Abstention `EvalRun` |
| **Thumbs-Down Triage Latency** | Background triage completes within 15 seconds of `POST /api/chatbot/feedback/` | Telemetry / DB timestamp check |
| **Correction-to-Live-Source Turnaround** | Approved correction is indexed and retrievable in chat within 30 seconds | End-to-end integration test |
| **Zero Regression on Approved Corrections** | $100\%$ pass rate on promoted `REGRESSION` cases after re-indexing | Automated Regression `EvalRun` |
| **Legacy Defect Elimination** | Zero `NameError` 404 crashes, BOM CSV failures, or orphaned-chunk leaks

 | `DJANGO_ENV=testing pytest Testing/unit/evaluate`

 |

---

## 9. Risks, Assumptions & Dependencies

| Risk / Assumption | Impact | Mitigation |
| --- | --- | --- |
| **Knowledge Drift / T&C Contradictions:** Ad-hoc corrections in `verified_corrections.md` may contradict official Terms & Conditions PDFs. | High | Require human approval (`FR-FB-04`), display retrieved T&C chunks during review, and trigger Regression Runs (`FR-FB-05`) after ingestion. |
| **FAQ Memorization Bias:** Evaluating on verbatim indexed FAQ questions inflates quality scores. | Medium | Enforce paraphrased question generation (`FR-EVAL-02`) before sign-off. |
| **Noisy End-User Thumbs-Downs:** Customers downvote accurate but unfavorable T&C answers. | Medium | Automated root-cause triage (`FR-FB-02`) isolates `FALSE_ALARM` items so reviewers focus only on real RAG failures. |
| **Multi-Worker State Drift:** Background threads updating in-memory dicts fail under multi-worker Gunicorn.

 | High | Persist all run progress and triage states in Django ORM tables (`FR-DATA-04`). |
| **External LLM Quota / Rate Limits:** Large evaluation runs may hit Gemini/LiteLLM rate limits. | Medium | Per-case error isolation, configurable concurrency/throttling, and fallback model routing via `llm_router.py`.

 |

---

## 10. Proposed Phased Delivery Roadmap

1. **Sprint 1 — Foundation & Bug Remediation:** Introduce unified `EvalDataset`, `EvalCase`, `EvalRun`, and `EvalResult` models with DB-backed progress tracking; fix legacy CSV BOM, `Http404`, and `_get_postgres_chunks` defects.


2. **Sprint 2 — Core Evaluation Engines:** Implement Retrieval-Only Benchmarking (`#1`), Reference-Based QA + FAQ Paraphraser (`#2`), and Adversarial/Abstention Testing (`#7`) with unified HTMX scorecards and CSV export.
3. **Sprint 3 — Thumbs-Down Triage & Correction Flywheel:** Implement background root-cause triage on `ChatFeedback(value="down")`, the HITL Triage Queue UI, `verified_corrections.md` ingestion, and automatic promotion to the `REGRESSION` dataset (`#10`) with run-over-run diffing.


4. **Sprint 4 (Phase 2) — Advanced Optimization:** Add Semantic Feedback Memory, Pairwise Blind A/B Evaluation, and Decisions API Gate Calibration on top of the unified schema.


# Task 5 Business Requirements Document (BRD): `my_rag` Project Monitor Dashboard (v1 — 3-Tab Operational Hub)

| Attribute | Detail |
| --- | --- |
| **Document Title** | `my_rag` Project Monitor Dashboard — Business Requirements Document |
| **Version** | 1.0 |
| **Date** | 23 November 2026 |
| **Target System** | `my_rag` Platform (`/rag/projects/<project_id>/monitor/`, `src/apps/telemetry/`, `src/apps/chat/`, `src/apps/api/`)

 |

---

## 1. Executive Summary & Business Objectives

The `my_rag` dashboard currently includes a Monitor navigation section (`/rag/projects/<project_id>/monitor/`) built around a lightweight Pico.css and HTMX architecture. While backend plumbing already captures chat execution traces (`RAGTraceLog` via `enqueue_trace`), user satisfaction ratings (`ChatFeedback`), conversation logs (`ChatMessage`), and database health checks (`/api/health/`), project owners and administrators lack a unified, project-scoped operational view to confirm system health, spot failures early, and inspect live user Q&A activity.

This BRD defines the requirements for **Monitor v1**, structured around **three focused tabs**:

1. **Integrations:** Real-time connectivity and readiness status for PostgreSQL and the Gemini API.
2. **Errors:** Project-scoped runtime/ingestion error tracking and automated detection of daily thumbs-down rate spikes above a configurable threshold.
3. **Queries:** Searchable, timestamp-filtered log of all user questions and RAG answers for the active project.

**Primary Business Objectives:**

* **Instant Infrastructure Visibility:** Allow admins and project owners to verify in under 2 seconds whether PostgreSQL and the Gemini API are operational before troubleshooting RAG quality issues.
* **Proactive Quality & Incident Detection:** Surface per-project runtime errors and abnormal daily thumbs-down spikes immediately, preventing silent degradation in client-facing chatbots.
* **Auditable Q&A Transparency:** Give stakeholders a clean, filterable audit trail of exact questions asked and answers delivered across any date/time window.

---

## 2. Scope & MoSCoW Prioritization

### In Scope (v1)

| Priority | Capability | Description |
| --- | --- | --- |
| **Must Have** | **3-Tab Monitor Shell** | HTMX-powered tabbed layout (`Integrations` | `Errors` | `Queries`) inside the active project's Monitor workspace.

 |
| **Must Have** | **Tab 1: Integrations Health** | Live status cards for **PostgreSQL** (`UP` / `DOWN`, latency, last checked) and **Gemini API** (`ACTIVE` / `DEGRADED` / `UNCONFIGURED`, latency, error detail) with cached probes and a manual "Test Now" refresh button. |
| **Must Have** | **Tab 2: Per-Project Errors** | Chronological feed of project-scoped chat/RAG errors (`RAGTraceLog` `ERROR`/`TIMED_OUT`) and document indexing failures (`Document.state="FAILED"`).

 |
| **Must Have** | **Tab 2: Daily Thumbs-Down Spike Detector** | Daily aggregation of `ChatFeedback` (`up` vs. `down`) flagging any day whose thumbs-down percentage exceeds a configurable project threshold (with a minimum daily vote volume guard).

 |
| **Must Have** | **Tab 3: Queries Explorer** | Paginated, project-scoped table of Questions & Answers with timestamp range filters (presets + custom start/end), keyword search, and feedback rating badges. |
| **Must Have** | **Multi-Tenant Security & RBAC** | Strict project scoping (`_user_can_access_project`) and sanitization of secrets/raw stack traces for non-staff users.

 |
| **Should Have** | **Error & Query Detail Drawer** | Expandable row or modal showing full answer text, cited source documents, latency, and (for staff) error details. |
| **Should Have** | **Filtered CSV Export (Queries)** | One-click CSV download of the currently filtered Queries table (matching existing UTF-8 export patterns).

 |

### Out of Scope (Deferred to Phase 2)

| Priority | Capability | Rationale for Deferral |
| --- | --- | --- |
| **Could Have** | **Proactive External Alerting** | Email, Slack, or webhook dispatch when a daily thumbs-down spike or outage occurs (Phase 1 surfaces alerts in-app). |
| **Could Have** | **Extended Provider Cards** | Dedicated health cards for local Ollama, OpenAI, Anthropic, and Google File Search stores (architecture will be extensible for these). |
| **Could Have** | **Cost & Token Spend Analytics** | Per-project token budgets and USD spend estimation. |
| **Won't Have (v1)** | **Log Mutation / Editing** | Monitor tabs are strictly read-only operational views; users cannot edit or delete historical Q&A or error records from Monitor. |

---

## 3. Stakeholders & User Personas

| Persona | Surface | Primary Goal in Monitor |
| --- | --- | --- |
| **Platform Administrator** | Django Admin & Pico.css Dashboard (`is_staff` / `is_superuser`)

 | Diagnose PostgreSQL/Gemini connectivity issues, inspect full error tracebacks across any project, and configure spike thresholds. |
| **Client Project Owner** | Pico.css Dashboard (`/rag/dashboard/`)

 | Confirm the chatbot is healthy, spot days with high customer dissatisfaction (thumbs-down spikes), and review real customer questions and answers by date. |

---

## 4. Functional Requirements

### 4.1 Monitor Workspace Shell & Navigation

* **FR-MON-01 (Project Scoping):** All three tabs must automatically scope their data to the currently selected `Project.project_id` in the top navigation bar. Switching projects must reload the active Monitor tab for the newly selected project.


* **FR-MON-02 (HTMX Tab Switching):** Switching between `Integrations`, `Errors`, and `Queries` must load the corresponding partial into `#dashboard-workspace` via HTMX without a full page reload, preserving the active tab in the URL query string (e.g., `?tab=monitor&subtab=errors`).



---

### 4.2 Tab 1: Integrations

Displays the live operational status of the two core external dependencies required by `my_rag` projects.

* **FR-INT-01 (PostgreSQL Health Card):**
* Executes a lightweight connectivity check (`SELECT 1` via existing `test_postgres_connection()` / `health_view` logic).


* Displays: **Status Pill** (`UP` green / `DOWN` red), **Response Latency (ms)**, **Last Checked Timestamp**, and **Active Storage Mode** (`postgres` / `local` / `google`).


* If `DOWN`, displays a clean, actionable error message (e.g., connection refused on port 5432 or timeout) without exposing database credentials.




* **FR-INT-02 (Gemini API Health Card):**
* Verifies that `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) is configured and executes a lightweight, zero-generation-token probe against the Gemini API (e.g., a fast model metadata/list call with a 5-second timeout) to confirm the key is valid, authenticated, and reachable.


* Displays: **Status Pill** (`ACTIVE` green / `DEGRADED` amber / `DOWN` or `UNCONFIGURED` red), **Response Latency (ms)**, **Configured Project Model** (`project.llm_model`), and **Last Checked Timestamp**.


* Distinguishes clearly between *Missing API Key*, *Invalid/Unauthorized Key (401/403)*, *Rate Limited / Quota Exceeded (429)*, and *Network Timeout*.


* **FR-INT-03 (Cached Probes & Manual Refresh):**
* Probe results must be cached server-side (15 seconds for PostgreSQL, matching `health_view`; 60 seconds for the Gemini API) so frequent page loads never exhaust DB connections or Gemini API rate limits.


* Provide a **"Re-check Now"** HTMX button that forces a fresh check (subject to a short per-user cooldown, e.g., 5 seconds).



---

### 4.3 Tab 2: Errors (Per-Project Errors & Thumbs-Down Spike Detection)

Combines technical failure monitoring with user-satisfaction anomaly detection for the active project.

* **FR-ERR-01 (KPI Summary Strip):** At the top of the Errors tab, display four summary metrics for the selected time window (default: *Last 7 Days*):
* **Total Runtime Errors** (count of `ERROR` / `TIMED_OUT` / `MAX_TURNS_EXCEEDED` traces).


* **Error Rate (%)** (failed queries divided by total project queries).


* **Failed Documents** (count of project `Document` records in `FAILED` state).


* **Active Thumbs-Down Spike Status** (`NORMAL` green vs. `SPIKE DETECTED` red badge).


* **FR-ERR-02 (Daily Thumbs-Down Rate Spike Detection):**
* Aggregate `ChatFeedback` records (`value="up"` and `value="down"`) for the active project grouped by calendar day (UTC) over the selected window (default: last 14 days).


* Calculate **Daily Thumbs-Down Rate** as:

$$\text{Daily Thumbs-Down Rate (\%)} = \frac{\text{Down Votes}}{\text{Up Votes} + \text{Down Votes}} \times 100$$


* Flag a day as a **Spike** when **both** conditions are met:
1. Daily Thumbs-Down Rate exceeds the project's configured **Spike Threshold** (default: **20%**, configurable per project or via settings).
2. Total daily feedback count meets a **Minimum Volume Guard** (default: **$\ge 5$ ratings/day**) to prevent false alarms on low-traffic days (e.g., 1 thumbs-down out of 1 total vote).


* Render a prominent **Spike Alert Banner** at the top of the Errors tab whenever a spike occurred today or within the selected window, plus a compact **Daily Trend Table** (Date, Total Votes, Thumbs Down, Rate %, Threshold, Status) with a one-click link to view that day's downvoted queries in Tab 3.


* **FR-ERR-03 (Per-Project Error Feed):**
* List recent errors scoped strictly to the active project, combining:
* **Chat / RAG Execution Errors** from `RAGTraceLog` (`status != "SUCCESS"`), showing Timestamp, Status, User Query, Latency, and Error Summary.


* **Ingestion Errors** from `Document` (`state="FAILED"`), showing Timestamp, Document Name, and `error_message`.




* Support filtering by **Date Range** (*Last 24h*, *Last 7 Days*, *Last 30 Days*, *Custom*) and **Error Type** (*All*, *Chat/RAG*, *Ingestion*).
* Provide an expandable details view: staff/superusers see full `error_details` / stack traces, while non-staff project owners see a sanitized, human-readable error summary.





---

### 4.4 Tab 3: Queries (Questions & Answers Explorer)

Provides a complete, filterable log of conversational interactions for the active project.

* **FR-QRY-01 (Q&A Listing Table):**
* Display paired user questions and assistant answers for the active project (sourced from `RAGTraceLog` / `ChatMessage` and enriched with `ChatFeedback` where available), ordered newest-first.


* Each row displays: **Timestamp**, **Question** (truncated preview), **Answer** (truncated preview), **Sources Cited** (count/badges), **Latency**, **Status** (`SUCCESS` / `ERROR`), and **Feedback** (👍 / 👎 / —).


* Clicking a row expands (or opens a modal showing) the **full Question**, **full rendered Answer**, **retrieved source document names**, **session/conversation ID**, and **feedback metadata** (`customer_id`, rating timestamp).




* **FR-QRY-02 (Timestamp & Multi-Axis Filtering):**
* **Timestamp Presets:** *All Time*, *Last 24 Hours*, *Last 7 Days*, *Last 30 Days*, and *Custom Range* (`start_datetime` and `end_datetime` pickers).
* **Keyword Search:** Debounced real-time search matching text inside either the Question or the Answer.
* **Feedback Filter:** *All*, *Thumbs Up (👍)*, *Thumbs Down (👎)*, *Unrated*.
* **Status Filter:** *All*, *Success*, *Error*.
* All filter changes must update only the table body via HTMX without reloading the full page.




* **FR-QRY-03 (Pagination & CSV Export):**
* Paginate results (default: **25 rows per page**) to prevent unbounded ORM queries on high-volume projects.


* Provide an **"Export Filtered CSV"** button that exports the active filtered slice (Timestamp, Session ID, Question, Answer, Sources, Latency ms, Status, Feedback) in UTF-8 format.





---

## 5. Non-Functional Requirements (NFRs)

* **NFR-01 (Performance & Query Efficiency):**
* Monitor tab initial loads must complete in **< 300ms** (using cached health probes on Tab 1 and indexed ORM queries on Tabs 2 and 3).
* Avoid N+1 queries by using `select_related` / `prefetch_related` and database-level `TruncDate` + `Count`/`Q` aggregations for daily thumbs-down calculations.


* Enforce pagination on both Error feeds and Query logs (no unbounded `.all()` fetches).




* **NFR-02 (Security & Tenant Isolation):**
* Every Monitor view must enforce `@login_required` and `_user_can_access_project`.


* Never expose `GOOGLE_API_KEY`, database passwords, or internal filesystem paths in Integration status cards or Error responses.


* Escape all user queries, LLM answers, and error messages using Django template auto-escaping (no `mark_safe` on untrusted strings).




* **NFR-03 (UI & Stack Consistency):**
* Build all views using Django function-based views, Pico.css v2 (`static/css/pico.custom.css`), and HTMX partials (`templates/dashboard/partials/monitor*.html`). Do not introduce third-party frontend JS frameworks.




* **NFR-04 (API & Testing Governance):**
* If REST endpoints are added under `/api/` to power Monitor metrics, synchronize `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` in the same task.


* Cover all services and views with offline `pytest` unit tests under `DJANGO_ENV=testing` (mocking PostgreSQL and Gemini API probes).





---

## 6. Acceptance Criteria & Success Metrics

| Area | Acceptance Criterion | Verification Method |
| --- | --- | --- |
| **Tab 1 — Integrations** | PostgreSQL card accurately reflects `UP` and `DOWN` states with latency in ms, using a 15-second cache; Gemini API card distinguishes `ACTIVE`, `UNCONFIGURED`, `401/403`, `429`, and timeout states using a 60-second cache. | Unit tests mocking `test_postgres_connection` and Gemini client responses + manual "Re-check Now" test. |
| **Tab 2 — Per-Project Errors** | Errors from Project A never appear when viewing Project B; both chat runtime errors and `FAILED` document records appear with accurate timestamps. | Multi-tenant unit test (`Project A` vs. `Project B`) under `DJANGO_ENV=testing`.

 |
| **Tab 2 — Thumbs-Down Spike** | A day with 6 votes and 2 thumbs-down (`33.3% > 20%`, volume `6 >= 5`) triggers a Spike banner; a day with 1 vote and 1 thumbs-down (`100%`, volume `1 < 5`) does **not** trigger a false spike. | Unit tests covering threshold boundary and minimum-volume guard. |
| **Tab 3 — Queries Filters** | Filtering by custom timestamp range, keyword, and `Thumbs Down` returns only matching project Q&As via HTMX partial swap, paginated at 25 rows/page, and exports the exact filtered slice to CSV. | Pytest view tests + HTMX partial check in browser. |

---

## 7. Risks, Assumptions & Mitigations

| Risk / Assumption | Impact | Mitigation |
| --- | --- | --- |
| **Gemini Probe Rate-Limiting or Cost:** Frequent refreshes of Tab 1 could burn Gemini quota or trigger `429` errors. | Medium | Use a metadata-only/zero-generation probe cached for 60s server-side, plus a 5s cooldown on manual refresh. |
| **Low-Traffic False Spikes:** A single thumbs-down on a day with 1 total vote equals a 100% negative rate. | Medium | Enforce a configurable minimum daily feedback volume guard (default: $\ge 5$ votes/day) before raising a spike alert. |
| **Q&A Pairing Mismatch:** `ChatMessage` stores user and assistant messages as separate rows, while `RAGTraceLog` stores them together.

 | Medium | Prefer `RAGTraceLog` as the primary Q&A source when available, with a clean fallback pairing `ChatMessage` rows by `session_id` and `created_at` for older records.

 |
| **Information Leakage to Non-Staff:** Raw Python tracebacks can reveal internal paths or SQL structure. | High | Restrict full stack traces to `is_staff` / `is_superuser` users and show sanitized error categories to regular project owners.

 |

---

## 8. Proposed Delivery Plan (3 Vertical Slices)

1. **Slice 1 — Monitor Shell & Tab 1 (Integrations):** Build the 3-tab HTMX shell (`monitor.html`), cached PostgreSQL + Gemini health check service, and Tab 1 UI with manual refresh + unit tests.
2. **Slice 2 — Tab 2 (Errors & Daily Thumbs-Down Spike Detector):** Implement the daily `ChatFeedback` spike aggregation service, per-project error feed (`RAGTraceLog` + `Document` failures), configurable threshold/volume defaults, and Tab 2 UI + unit tests.


3. **Slice 3 — Tab 3 (Queries Explorer):** Implement paginated Q&A query service with timestamp/keyword/feedback/status filters, detail expansion modal, and filtered CSV export + unit tests.

Would you like to adjust any defaults (such as the **20% thumbs-down spike threshold** or **minimum 5 daily votes**) before we draft the technical `SPEC.md` and `todo.md` for Slice 1?