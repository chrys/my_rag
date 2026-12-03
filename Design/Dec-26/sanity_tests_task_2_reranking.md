# Task 2 Sanity Tests — Post-Retrieval Reranking Pipeline

Use this guide to automatically and manually verify every deliverable from **Task 2 — Post-Retrieval Reranking Pipeline** ([prd_task_2_post_retrieval_reranking_pipeline.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/prd_task_2_post_retrieval_reranking_pipeline.md), [plan_task_2_reranking.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/plan_task_2_reranking.md)) across the test suite, Django/HTMX dashboard, Unfold Admin, Monitor waterfall, Unified Evaluation, and DRF REST API.

---

## 1. Automated Verification Baseline

Run these commands from the repository root (`/Users/chrys/Projects/my_rag`) before and after manual testing:

```bash
# 1. Django system, migration, and OpenAPI YAML integrity
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0
.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]; print('YAML OK')"

# 2. Targeted Task 2 Post-Retrieval Reranking unit tests
DJANGO_ENV=testing .venv/bin/pytest \
  Testing/unit/projects/test_reranking_models.py \
  Testing/unit/projects/test_reranking_ui_admin.py \
  Testing/unit/chat/test_llm_router_rerank_kwargs.py \
  Testing/unit/decisions/test_reranker.py \
  Testing/unit/decisions/test_reranking_integration.py \
  Testing/unit/evaluate/test_reranking_eval.py \
  Testing/unit/telemetry/test_monitor_reranking_span.py \
  Testing/unit/api/test_projects_reranking_api.py -q --tb=short

# 3. Full unit & regression suite
DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short
```

**Expected:** Zero system check issues, zero pending migrations, `YAML OK`, and 100% passing unit + regression tests.

---

## 2. Environment & Server Pre-Flight

1. Ensure `.env` has a valid `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) and PostgreSQL (`pgvector`) is running (`pg_isready`).
2. Optional (for `litellm` local-model reranking): start Ollama locally (`http://localhost:11434`) with a pulled model (e.g., `gemma4:12b-mlx`).
3. Apply migrations (including `projects.0022_project_enable_reranking_and_more`) and start the dev server:
   ```bash
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py runserver
   ```
4. Open the dashboard at `http://127.0.0.1:8000/rag/dashboard/` and Django Unfold Admin at `http://127.0.0.1:8000/rag/admin/`.

---

## 3. Create Project Modal, Parameters Tab & Django Admin

### 3.1 Create Project Modal (`create_project_modal.html`)
1. Click **New Project** in the dashboard to open **Create New Knowledge Project**.
2. With **Postgres RAG** selected:
   - **Verify:** Under Postgres parameters, **Enable Post-Retrieval Reranking** checkbox (`name="enable_reranking"`) appears alongside **Enable Adaptive HyDE** and **Enable Hybrid Search**.
   - Check **Enable Post-Retrieval Reranking** and create the project.
   - Open the newly created project's **Project Parameters** tab and verify **Post-Retrieval Reranking** is checked.
3. Repeat creation with **Website Project** selected and **Enable Post-Retrieval Reranking** checked:
   - **Verify:** Created project persists `storage_type="postgres"` and `enable_reranking=True`.
4. Switch **Storage Engine Backend** to **Google File Search**:
   - **Verify:** `#modal-postgres-params` (including **Enable Post-Retrieval Reranking**) is hidden.

### 3.2 Project Parameters Tab (`parameters.html`)
1. Open **Project Parameters** on a `google` project:
   - **Verify:** The **Post-Retrieval Reranking** section is hidden.
2. Open **Project Parameters** on a `postgres` project (logged in as the non-staff project owner):
   - **Verify:** **Post-Retrieval Reranking** checkbox and collapsible **Tuning Controls (Provider, Initial Top-K, Final Top-N, Min Score)** render.
3. Expand **Tuning Controls** and save valid values (`Provider = LiteLLM JSON Judge`, `Initial Top-K = 20`, `Final Top-N = 6`, `Min Relevance Score = 2.0`), then reload:
   - **Verify:** All five fields persist cleanly.
4. Test **Min Relevance Score = `0.0`** and save:
   - **Verify:** Input displays `0.0` after save/reload (does not fall back to `1.5`).
5. Submit invalid inputs:
   - Set `Initial Top-K = 10`, `Final Top-N = 12` (`top_n > initial_top_k`) and click **Save Parameters**.
   - **Verify:** An amber warning banner appears explaining that Top-N cannot exceed Initial Top-K, and previously saved valid values (`20` / `6`) remain unchanged.
   - Set `Min Relevance Score = 5.0` and click **Save Parameters**.
   - **Verify:** An amber warning banner appears and the previous valid score remains unchanged.

### 3.3 Django Unfold Admin (`/rag/admin/projects/project/`)
1. Open a `postgres` project in Django Admin under the **Parameters** tab:
   - **Verify:** `enable_reranking`, `reranker_provider`, `rerank_initial_top_k`, `rerank_top_n`, and `rerank_min_score` are all visible.
2. Attempt to save `rerank_top_n = 10` with `rerank_initial_top_k = 5`:
   - **Verify:** Form validation error on `rerank_top_n`.
3. Open a `google` project, check `enable_reranking`, and save:
   - **Verify:** `enable_reranking` is coerced back to `False` on save.

---

## 4. Live Chat & Pipeline Sanity Tests

Use a `postgres` project indexed with a multi-section document containing near-neighbor sections (for example, a Terms & Conditions PDF with *Cancellation by Venue* and *Cancellation by Client* clauses).

### 4.1 Independent 4-Way Feature Matrix
Test chatting against the project in all four toggle combinations:
1. `Hybrid = OFF`, `Reranking = OFF` → baseline dense retrieval (`_build_query_engine()`).
2. `Hybrid = ON`, `Reranking = OFF` → weighted RRF without reranking (`retrieval.hybrid_search` span only).
3. `Hybrid = OFF`, `Reranking = ON` → widened dense retrieval (`initial_top_k`) + reranker (`retrieval.rerank` span only).
4. `Hybrid = ON`, `Reranking = ON` → widened hybrid retrieval (`initial_top_k`) + reranker (`retrieval.hybrid_search` + `retrieval.rerank` spans).

**Verify:** Every combination completes without errors and returns grounded answers.

### 4.2 Promotion & Provider Parity (`decisions` vs `litellm`)
1. Enable **Post-Retrieval Reranking** with `Provider = decisions`, `Initial Top-K = 15`, `Final Top-N = 5`, `Min Relevance Score = 1.5`.
2. Ask a targeted question matching a near-neighbor clause (e.g., *"What is the fee for cancellation by client?"*):
   - **Verify:** The exact answering chunk (*Cancellation by Client*) is promoted to rank #1 in retrieved sources even when a distractor (*Cancellation by Venue*) had higher initial vector similarity.
3. Switch `Provider = litellm` (using e.g. `gemini/gemini-2.5-flash-lite` or `ollama/gemma4:12b-mlx`) and ask the same question:
   - **Verify:** Structured JSON scoring runs cleanly and promotes the answering passage.
4. Enable **Adaptive HyDE** (`use_hyde = True`) and repeat:
   - **Verify:** Reranking still succeeds accurately (reranker scores against the clean raw user query, not HyDE prose or system prompts).

### 4.3 Decoupled From Decisions API Master Switch
1. Uncheck **Enable Gemini Decisions API for this Project (Master Switch)** (`ProjectDecisionConfig.is_enabled = False`), keeping **Post-Retrieval Reranking** checked (`enable_reranking = True`).
2. Send a chat query:
   - **Verify:** Reranking still executes and emits a `RERANKING` span while Decisions gates (`2.3`–`2.7`) are skipped.

### 4.4 Threshold Top-1 Fallback & Fail-Open Resilience
1. Set `Min Relevance Score = 4.0` (strict floor) and ask a broad question where chunks score `< 4.0`:
   - **Verify:** Chat still receives the single highest-scoring chunk (context is never emptied) and answers without failing.
2. Temporarily test fail-open (e.g., invalid/unreachable LiteLLM model or missing API key for `decisions`):
   - **Verify:** Chat does **not** return HTTP 500; it fails open to the top `rerank_top_n` vector-ranked chunks and records `status="FAIL_OPEN"` in telemetry.

### 4.5 Pre-Synthesis CRAG & Pinned `verified_corrections.md`
1. Enable Decisions Master Switch + **2.5 CRAG Sufficiency Gate** + **Post-Retrieval Reranking**.
2. Ask a query whose initial top-N context triggers a CRAG query rewrite:
   - **Verify (via Monitor trace):** `decisions.crag_sufficiency_gate` runs **before** answer synthesis, and when rewritten, a second `retrieval.rerank` span executes over the merged candidate pool.
3. If the project has a matching entry in `verified_corrections.md`, ask that exact question:
   - **Verify:** The verified correction remains pinned first in retrieved context regardless of `rerank_min_score` or `rerank_top_n`.

---

## 5. Monitor Waterfall & Telemetry Checks

1. Open the project's **Monitor → Queries** subtab after running a reranked chat query.
2. Click the trace row in the inbox to open the **Trace Inspector** waterfall:
   - **Verify:** A cyan **`RERANKING`** badge appears with span label **`retrieval.rerank`** and non-zero duration bar (`.type-reranking`, `.bar-reranking`).
3. Click the `retrieval.rerank` span row to expand its drawer:
   - **Verify:** The drawer displays `provider`, `candidates_in`, `candidates_out`, `dropped_below_threshold`, `top_score`, `latency_ms`, and `status` (`APPLIED`, `SKIPPED`, or `FAIL_OPEN`).
4. Open an older historical trace created before Task 2:
   - **Verify:** Legacy spans without `name` or `details` still render cleanly using `span_id`.

---

## 6. Unified Evaluation A/B Parity (`Evaluate → Runs & Scorecards`)

1. Open **Evaluate → Runs & Scorecards** on the test `postgres` project with a Retrieval or Golden QA dataset.
2. Run an evaluation with **Post-Retrieval Reranking = OFF**, then open the run detail view:
   - **Verify:** Header metadata displays `Rerank: OFF`.
3. Enable **Post-Retrieval Reranking = ON** (`Initial Top-K = 15`, `Final Top-N = 5`), run the same dataset again, and open the run detail view:
   - **Verify:** Header metadata displays `Rerank: ON (provider=..., k=15, n=5, min=1.5)`.
   - **Verify:** Compare Hit@K / MRR / Faithfulness against the baseline run.
4. Open any legacy `EvalRun` created before Task 2:
   - **Verify:** Renders cleanly with `Rerank: OFF` and zero template errors.

---

## 7. DRF REST API & OpenAPI Checks

Replace `<ADMIN_TOKEN>`, `<OWNER_TOKEN>`, and `<PG_PROJECT_ID>` with valid credentials/IDs:

```bash
# 1. GET project includes all 5 reranking fields
curl -s -H "Authorization: Bearer <ADMIN_TOKEN>" \
  http://127.0.0.1:8000/rag/api/projects/<PG_PROJECT_ID>/ | jq '{enable_reranking, reranker_provider, rerank_initial_top_k, rerank_top_n, rerank_min_score}'

# 2. POST google project with enable_reranking=true -> HTTP 400
curl -i -X POST -H "Authorization: Bearer <ADMIN_TOKEN>" -H "Content-Type: application/json" \
  -d '{"project_id":"gfs_rrk_test","display_name":"GFS RRK","storage_type":"google","enable_reranking":true}' \
  http://127.0.0.1:8000/rag/api/projects/

# 3. Partial PATCH violating rerank_top_n <= rerank_initial_top_k -> HTTP 400
curl -i -X PATCH -H "Authorization: Bearer <ADMIN_TOKEN>" -H "Content-Type: application/json" \
  -d '{"rerank_top_n":20}' \
  http://127.0.0.1:8000/rag/api/projects/<PG_PROJECT_ID>/

# 4. Valid PATCH as admin -> HTTP 200
curl -i -X PATCH -H "Authorization: Bearer <ADMIN_TOKEN>" -H "Content-Type: application/json" \
  -d '{"enable_reranking":true,"reranker_provider":"decisions","rerank_initial_top_k":15,"rerank_top_n":5,"rerank_min_score":1.5}' \
  http://127.0.0.1:8000/rag/api/projects/<PG_PROJECT_ID>/

# 5. Non-staff owner PATCH -> HTTP 403 Forbidden
curl -i -X PATCH -H "Authorization: Bearer <OWNER_TOKEN>" -H "Content-Type: application/json" \
  -d '{"enable_reranking":false}' \
  http://127.0.0.1:8000/rag/api/projects/<PG_PROJECT_ID>/
```

---

## 8. Sign-Off Checklist

| Area | Check | Status |
| :--- | :--- | :---: |
| Automated Suite | `Testing/unit` + `Testing/regression` + `check` + `makemigrations --check` + YAML parse pass | [ ] |
| Create Modal & Parameters UI | Postgres/Website toggle persists; Google hidden; owner save + invalid input warnings work | [ ] |
| Django Admin | All 5 fields editable in Parameters tab; invalid bounds rejected; Google coerced `False` | [ ] |
| Live Retrieval & Promotion | 4-way matrix (`Hybrid` x `Reranking`) works; `decisions` & `litellm` promote exact passages | [ ] |
| Edge Cases & CRAG | `min_score` top-1 fallback, `FAIL_OPEN`, pre-synthesis CRAG merged rerank, pinned corrections | [ ] |
| Monitor & Evaluation | `RERANKING` span + `details` in waterfall; `Rerank: ON/OFF` badge in Run Detail | [ ] |
| DRF API & OpenAPI | `400` on Google/cross-field `PATCH`, `403` on non-staff, `external_swagger.yaml` & `swgger.yaml` synced | [ ] |
