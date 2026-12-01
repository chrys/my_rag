# Sprint Nov2 Sanity Tests

Use this guide to manually and automatically verify every deliverable from Sprint **Nov2** ([spec.md](file:///Users/chrys/Projects/my_rag/Design/Nov-26/Nov2/spec.md)) across the automated test suite, Django/HTMX dashboard, Unfold Admin, DRF APIs, and live `postgres` / `google` / `website` projects.

---

## 1. Automated Verification Baseline

Run these commands from the repository root (`/Users/chrys/Projects/my_rag`) before and after manual testing:

```bash
# 1. Django system, migration, and OpenAPI YAML integrity
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0
.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]; print('YAML OK')"

# 2. Targeted Sprint Nov2 unit & regression suites
DJANGO_ENV=testing .venv/bin/pytest \
  Testing/unit/chat/test_model_discovery.py \
  Testing/unit/projects/test_nov2_projects.py \
  Testing/unit/evaluate/test_unified_models.py \
  Testing/unit/evaluate/test_unified_services.py \
  Testing/unit/evaluate/test_feedback_triage.py \
  Testing/unit/evaluate/test_unified_views.py \
  Testing/unit/evaluate/test_unified_api.py \
  Testing/unit/telemetry/test_monitor_integrations.py \
  Testing/unit/telemetry/test_monitor_errors.py \
  Testing/unit/telemetry/test_monitor_queries.py \
  Testing/regression/test_evaluate_legacy_defects.py -q --tb=short

# 3. Full unit & regression suite
DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short
```

**Expected:** Zero check errors, zero pending migrations, `YAML OK`, and all unit + regression tests passing.

---

## 2. Environment & Server Pre-Flight

1. Ensure `.env` has a valid `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) and PostgreSQL (`pgvector`) is running.
2. Optional (for local model discovery check): start Ollama locally (`http://localhost:11434`) with at least one pulled model (e.g., `gemma4:12b-mlx` or `llama3.2`).
3. Apply migrations and start the server:
   ```bash
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py runserver
   ```
4. Open the dashboard at `http://127.0.0.1:8000/rag/dashboard/` and Django Unfold Admin at `http://127.0.0.1:8000/rag/admin/`.

---

## 3. Task 1 — Cached Model Discovery & Dynamic Selectors

### 3.1 Create Project Modal (`create_project_modal.html`)
1. Click **New Project** in the dashboard to open **Create New Knowledge Project**.
2. Inspect the **Synthesis & Chat Model** `<select>`:
   - **Verify:** Live Gemini models (`gemini-*` supporting `generateContent`) are listed dynamically.
   - **Verify:** If local Ollama is running, local tags appear with `— Local` and `data-local="true"`.
   - **Verify:** Changing the model updates the `<small>` description helper directly beneath the selector.
3. Switch **Storage Engine Backend** to **`Google File Search (Managed Enterprise Cloud Store)`**:
   - **Verify:** Local (`data-local="true"`) models are hidden/disabled and cannot be selected for Google File Search.
   - **Verify:** Any non-local `gemini-*` model (e.g., `gemini-2.5-flash` or `gemini-2.5-pro`) is accepted when creating a Google File Search project.

### 3.2 Django Admin & Project Parameters (`parameters.html`)
1. Open an existing project's **Project Parameters** tab in the dashboard.
2. Focus the **LiteLLM Model Identifier** input (`datalist#discovered-llm-models`):
   - **Verify:** Autocomplete options include discovered Gemini and Ollama models, and typing/selecting a discovered model updates `#param-llm-model-description`.
3. Open **Projects -> Projects** in `/rag/admin/` and check **Chat Workflow** (`/rag/admin/chat-workflow/`):
   - **Verify:** Discovered models populate without errors and no dead fields remain.

---

## 4. Task 2 — Dead Field Removal & Create Persistence

1. Open **Create New Knowledge Project** (`create_project_modal.html`):
   - **Verify:** There are NO `chunking` or `synthesizer` inputs in the modal.
   - **Verify:** When **`Postgres RAG`** or **`Website Project`** is selected, **Response Mode** and **Enable Adaptive HyDE** are visible.
2. Create a **`Postgres RAG`** project with:
   - **Synthesis & Chat Model:** `gemini-2.5-flash` (or another discovered model)
   - **Response Mode:** `refine`
   - **Enable Adaptive HyDE:** checked (`true`)
3. After creation, open the new project's **Project Parameters** tab:
   - **Verify:** `llm_model`, `response_mode = refine`, and `use_hyde = True` were persisted on creation.
4. Repeat for a **`Website Project`** and verify `llm_model`, `response_mode`, and `use_hyde` persist as well.
5. Inspect Django Admin **Projects -> Projects**:
   - **Verify:** `synthesizer` and `document_parsing` no longer exist on `Project`.

---

## 5. Task 3 — Project Parameters Rename & Safe Deletion

### 5.1 Sidebar Rename
1. Inspect the left sidebar navigation in the dashboard.
   - **Verify:** The menu item reads **Project Parameters** (not `Parameters`).

### 5.2 Danger Zone Confirmation & Cleanup
1. Open **Project Parameters** on a disposable test project (e.g., `Delete Me Test`) that has at least one uploaded document or chat message.
2. Scroll to **⚠️ Danger Zone** and click **🗑️ Delete Project**.
3. **Verify Modal Validation:**
   - The **Confirm Delete** button stays disabled while the input is empty or does not match `project.display_name`.
   - Test a mismatched POST directly (e.g. wrong `confirm_name`) and verify deletion is rejected (`400`).
4. Type the exact `project.display_name` and click **Confirm Delete**:
   - **Verify:** You are redirected to `/rag/dashboard/`.
   - **Verify:** The project no longer appears in the sidebar or `/rag/admin/projects/project/`.
   - **Verify:** Associated documents/vector tables/sources are removed.
5. **RBAC Check:** Log in as a second non-staff user who does NOT own another user's project and attempt to POST to `/rag/projects/<other_project_id>/delete/`:
   - **Verify:** Access is denied (`403`/`404`), and the other user's project remains intact.

---

## 6. Task 4 — Evaluation & Continuous Improvement Subsystem

Use a **`postgres`** project with at least 1–2 indexed documents (for example, a short company policy or FAQ Markdown file).

### 6.1 Datasets, CSV Import (with BOM), & FAQ Paraphrasing (`Datasets` Subtab)
1. Open the project's **Evaluate** tab (`/rag/projects/<project_id>/evaluate-tab/`), then click **📚 Datasets**.
2. Expand **➕ Create New Evaluation Dataset** and create:
   - `Core Retrieval` (`RETRIEVAL`)
   - `Core Golden QA` (`GOLDEN_QA`)
   - `T&C Abstention` (`ADVERSARIAL_ABSTENTION`)
3. Save a UTF-8 CSV **with BOM** (`\ufeffquestion,expected_answer,should_abstain`) containing 2–3 questions and upload it via **Import CSV (UTF-8 / Excel BOM)** into `Core Golden QA`:
   - **Verify:** Cases import cleanly with no `\ufeffquestion` key mismatch.
4. On `Core Golden QA`, click **🔄 Paraphrase FAQ Variants**:
   - **Verify:** Paraphrased variant cases are appended to the dataset.
5. Add 1–2 unanswerable/out-of-scope questions (`should_abstain = true`) to `T&C Abstention` and 1–2 retrieval cases (`expected_doc_ids` / `expected_keywords`) to `Core Retrieval`.

### 6.2 Running All Evaluation Suites, Progress, Diffing, & CSV Export (`Runs & Scorecards` Subtab)
1. Click **▶️ Run RETRIEVAL**, **▶️ Run GOLDEN_QA**, and **▶️ Run ADVERSARIAL_ABSTENTION** from **Datasets** (one by one).
2. Switch to **📈 Runs & Scorecards**:
   - **Verify:** Active runs transition `PENDING` -> `RUNNING` -> `SUCCESS` with `processed_cases / total_cases` progress.
   - **Verify:** KPI cards display `Latest Pass Rate`, `Hit Rate@K / MRR@K` + `Recall@K`, `Faithfulness / Correctness` + `Context Recall`, and `Abstention Accuracy` (`Hallucination %` | `False Refusal %`).
3. Click a completed run in **Run History** to inspect per-case `EvalResult` details.
4. Click **Export CSV** on a completed run:
   - **Verify:** Downloads a valid UTF-8 CSV with one row per `EvalResult`.
5. Run `Core Golden QA` a second time, then expand **🔀 Compare Two Evaluation Runs (Side-by-Side Diff)** and click **Compare Runs**:
   - **Verify:** Side-by-side metric deltas and per-case regressions/improvements render cleanly.

### 6.3 Thumbs-Down Auto-Triage & HITL Correction Loop (`Triage Queue` Subtab)
1. Open the **Chat** tab for your project and ask a question whose answer is missing or incomplete in the indexed docs, then click **Thumbs Down (`👎`)** on the bot reply.
2. Open **Evaluate -> 🛠️ Triage Queue**:
   - **Verify:** A `FeedbackTriage` item appears for that query/reply, linked to its trace (if traced), classified into `KNOWLEDGE_GAP`, `RETRIEVAL_MISS`, `GROUNDEDNESS_HALLUCINATION`, or `FALSE_ALARM` (or `TRIAGE_FAILED` if Decisions API was unreachable — verify **Retry Auto-Triage** is available when `PENDING`/`TRIAGE_FAILED`).
3. Test **Direct Client Correction**:
   - Expand **✍️ Submit Client Correction Directly (Query → Right Answer)**, enter a question + authoritative right answer, and click **Approve & Ingest Correction**.
   - **Verify:** A `VerifiedCorrection` is created, `verified_corrections.md` is created/updated and `INDEXED` in **Sources**, and a `PROD_FEEDBACK` case is promoted into the project's `REGRESSION` dataset.
4. Ask that exact corrected question in the **Chat** tab:
   - **Verify:** The chatbot now retrieves and answers using the newly ingested correction.
5. Test **Rollback** (via Unfold Admin or `POST /rag/api/eval-corrections/<id>/rollback/` or triage rollback):
   - **Verify:** The correction is marked rolled back and `verified_corrections.md` re-syncs without the rolled-back entry.

### 6.4 Unfold Admin & Unified DRF APIs
1. Open `/rag/admin/evaluation-workflow/` and `/rag/admin/evaluate/`:
   - **Verify:** Unified models (`EvalDataset`, `EvalCase`, `EvalRun`, `EvalResult`, `FeedbackTriage`, `VerifiedCorrection`) are active, while the 7 legacy evaluation models are **read-only**.
2. Verify unified DRF endpoints (authenticated as staff/admin):
   ```bash
   curl -s -u "<ADMIN_USER>:<PASSWORD>" "http://127.0.0.1:8000/rag/api/eval-datasets/?project_id=<PROJECT_ID>" | python3 -m json.tool
   curl -s -u "<ADMIN_USER>:<PASSWORD>" "http://127.0.0.1:8000/rag/api/eval-runs/?project_id=<PROJECT_ID>" | python3 -m json.tool
   curl -s -u "<ADMIN_USER>:<PASSWORD>" "http://127.0.0.1:8000/rag/api/eval-triage/?project_id=<PROJECT_ID>" | python3 -m json.tool
   curl -s -u "<ADMIN_USER>:<PASSWORD>" "http://127.0.0.1:8000/rag/api/eval-corrections/?project_id=<PROJECT_ID>" | python3 -m json.tool
   ```
   **Expected:** HTTP `200` JSON responses scoped to the project; unauthenticated or non-admin requests are rejected (`401`/`403`).

---

## 7. Task 5 — Project Monitor Dashboard v1 (3-Tab Hub)

Open `/rag/projects/<project_id>/monitor/` (or click **Monitor** in the dashboard).

### 7.1 Tab 1: `🔌 Integrations`
1. **Verify:** PostgreSQL (`pgvector`) and Gemini API health cards render with status badges (`ACTIVE`, `UNCONFIGURED`, `401-403`, `429`, `TIMEOUT`, etc.) and **zero** exposed API keys or DB passwords.
2. Click the manual **Recheck** button once, then immediately click it again within 5 seconds:
   - **Verify:** Live recheck runs cleanly and enforces the 5-second cooldown without errors.

### 7.2 Tab 2: `🚨 Errors & Spikes`
1. **Thresholds in Project Parameters:** Open **Project Parameters**, set `Monitor Spike Threshold (%)` (default `20.0`) and `Monitor Min Daily Votes` (default `5`), and save.
2. Return to **Monitor -> 🚨 Errors & Spikes**:
   - **Verify:** KPI strip shows project-isolated counts (no cross-project leakage).
   - **Verify:** Failed ingestion `Document` rows and error `RAGTraceLog` rows appear in the feed.
   - **Verify:** Click a trace-backed row's trace link and confirm it opens the **Waterfall Trace Drilldown** (`telemetry_trace_detail`).
   - **Verify (Staff vs Non-Staff):** Log in as a non-staff project owner and confirm raw Python tracebacks are sanitized/hidden.
3. **Daily Thumbs-Down Spike Banner:** If a UTC day has `>= thumbs_down_min_daily_votes` total votes and `> thumbs_down_spike_threshold`% thumbs-down, confirm the spike alert banner displays for that day.

### 7.3 Tab 3: `💬 Queries`
1. Switch to **💬 Queries**.
2. **Verify Filters & Pagination:**
   - Test date presets (`24h`, `7d`, `30d`, `All`) and a custom date range.
   - Filter by keyword, feedback (`up` / `down`), and status.
   - Confirm pagination renders cleanly (`25` rows per page).
3. Click a query row's detail/trace link:
   - **Verify:** Opens the query detail modal and links trace-backed rows to the **Waterfall Trace Drilldown**.
4. Apply a narrow filter (e.g., feedback = `down` or a keyword) and click **Export CSV**:
   - **Verify:** Downloaded UTF-8 CSV contains **only** the rows matching the active filter.
