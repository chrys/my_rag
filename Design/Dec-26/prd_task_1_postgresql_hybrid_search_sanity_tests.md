# Task 1 Sanity Tests — PostgreSQL Hybrid Search (`pgvector` + Full-Text Search)

Use this guide to manually and automatically verify every deliverable from [prd_task_1_postgresql_hybrid_search.md](file:///Users/chrys/Projects/my_rag/Design/Dec-26/prd_task_1_postgresql_hybrid_search.md) across the automated test suite, Django/HTMX dashboard, PostgreSQL schema/GIN index, Chat & Monitor telemetry, Unified Evaluation, Unfold Admin, and DRF APIs.

---

## 1. Automated Verification Baseline

Run these commands from the repository root (`/Users/chrys/Projects/my_rag`) before and after manual testing:

```bash
# 1. Django system, migration, and OpenAPI YAML integrity
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0
.venv/bin/python -c "import yaml; [yaml.safe_load(open(p)) for p in ('Documentation/API/external_swagger.yaml', 'Documentation/API/swgger.yaml')]; print('YAML OK')"

# 2. Targeted Task 1 Hybrid Search unit suites
DJANGO_ENV=testing .venv/bin/pytest \
  Testing/unit/projects/test_hybrid_search_models.py \
  Testing/unit/projects/test_hybrid_search_views.py \
  Testing/unit/documents/test_hybrid_search.py \
  Testing/unit/decisions/test_hybrid_search_integration.py \
  Testing/unit/evaluate/test_hybrid_search_eval.py \
  Testing/unit/api/test_projects_hybrid_search_api.py -q --tb=short

# 3. Full unit & regression suite
DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short
```

**Expected:** Zero check errors, zero pending migrations, `YAML OK`, all targeted Hybrid Search tests passing, and the full unit + regression suite passing.

---

## 2. Environment & Server Pre-Flight

1. Ensure `.env` has a valid `GOOGLE_API_KEY` (or `GEMINI_API_KEY`) and PostgreSQL (`pgvector`) is running and reachable via `REMOTE_POSTGRES_CONFIG`.
2. Apply the new migration (`0021_project_enable_hybrid_search_and_more`) and start the dev server:
   ```bash
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py runserver
   ```
3. Open the dashboard at `http://127.0.0.1:8000/rag/dashboard/` and Django Unfold Admin at `http://127.0.0.1:8000/rag/admin/`.

---

## 3. Create Project Modal (`postgres`, `website`, `google`)

1. Click **New Project** in the dashboard to open **Create New Knowledge Project**.
2. With **Storage Engine Backend** set to **`Postgres RAG`**:
   - **Verify:** Inside `#modal-postgres-params`, **Enable Hybrid Search** checkbox appears alongside **Enable Adaptive HyDE** (unchecked by default).
   - Check **Enable Hybrid Search**, create the project, and open its **Project Parameters** tab.
   - **Verify:** **Hybrid Search (Vector + Keyword)** is checked, with defaults `Alpha = 0.5`, `Sparse Top-K = 10`, `Language Dictionary = English`.
3. Repeat with **Storage Engine Backend** set to **`Website Project`**:
   - **Verify:** **Enable Hybrid Search** is visible inside `#modal-postgres-params` and persists as enabled on the created `storage_type="postgres"` project.
4. Switch **Storage Engine Backend** to **`Google File Search`**:
   - **Verify:** `#modal-postgres-params` (including **Enable Hybrid Search**) is hidden. Create the Google project and open its **Project Parameters** tab.
   - **Verify:** No Hybrid Search section is rendered for the Google project.

---

## 4. Project Parameters Tab & Zero-Re-Embedding Schema Backfill

1. Pick an **already-indexed** PostgreSQL project that currently has `enable_hybrid_search = False` and at least one uploaded document containing exact identifiers (e.g., `"Clause 14.2"`, an error code like `"ERR_502"`, or a SKU/booking reference).
2. Open the project's **Project Parameters** tab:
   - **Verify:** **Hybrid Search (Vector + Keyword)** toggle is unchecked, and clicking **Tuning Controls (Alpha, Sparse Top-K, Language Dictionary)** expands the `<details>` panel with helper text for each field.
3. Check **Hybrid Search (Vector + Keyword)** and click **Save**:
   - **Verify:** Green confirmation banner includes *"Full-text search index ready — no re-embedding required"*.
   - **Verify (in PostgreSQL):** Inspect the project's `data_<safe_table>` table (`\d data_<safe_table>` in `psql`):
     - Column `text_search_tsv` exists as `tsvector GENERATED ALWAYS AS (to_tsvector('english'::regconfig, COALESCE(text, ''::text))) STORED`.
     - GIN index `<safe_table>_idx` exists on `text_search_tsv`.
     - Existing row count and `embedding` vectors are unchanged (zero re-embedding).
4. Expand **Tuning Controls**, change **Language Dictionary** from `English` to `Simple (Language-Agnostic)` (or `Greek`), and click **Save**:
   - **Verify:** Confirmation banner appears and `\d data_<safe_table>` shows `text_search_tsv` rebuilt with the new dictionary (`'simple'::regconfig` / `'greek'::regconfig`) and a single GIN index (no duplicate GIN indexes).
5. Test invalid input handling:
   - Submit an out-of-range value (e.g., `Alpha = 2.5` or `Sparse Top-K = 99`) via dev tools or form edit.
   - **Verify:** An amber warning banner is displayed and the previously saved valid value is preserved.
6. Test non-destructive toggle-off:
   - Uncheck **Hybrid Search (Vector + Keyword)** and click **Save**.
   - **Verify:** Settings save cleanly; `\d data_<safe_table>` confirms `text_search_tsv` and the GIN index remain intact for instant A/B toggle-back.

---

## 5. Chat Retrieval, Exact-Match Recall, HyDE Isolation & Telemetry

1. Re-enable **Hybrid Search (Vector + Keyword)** on the indexed PostgreSQL project (`Alpha = 0.5`, `Sparse Top-K = 10`).
2. **Exact Lexical Query (`alpha = 0.5`):**
   - Ask a specific exact-match question in Chat (e.g., *"What does Clause 14.2 state?"* or *"Explain ERR_502"*).
   - **Verify:** The exact matching chunk is retrieved in the answer/sources without HTTP errors.
3. **Boundary Weights (`alpha = 0.0` and `alpha = 1.0`):**
   - Set `Alpha = 0.0` (pure sparse) and query an exact keyword; verify relevant keyword chunks return cleanly.
   - Set `Alpha = 1.0` (pure dense) and query a conceptual paraphrase; verify dense semantic retrieval returns cleanly with `sparse_hits = 0`.
4. **Punctuation-Only & Special Operator Safety:**
   - Send a query containing PostgreSQL `tsquery` operators or punctuation (e.g., `"Clause 14.2 & (ERR_502 | !test): *"` and `"???!!!"`).
   - **Verify:** No PostgreSQL syntax error or HTTP 500 occurs; punctuation-only queries fall back cleanly to dense results.
5. **Adaptive HyDE + Hybrid Search Interaction:**
   - Enable both **Enable Adaptive HyDE** and **Hybrid Search** on the project and run a query.
   - **Verify:** Response succeeds normally without HyDE prose or `System Context:` breaking sparse FTS.
6. **Monitor Trace Inspector (`RAGTraceLog.spans`):**
   - Open **Monitor → Trace Inspector** for the recent Hybrid Search chat turn.
   - **Verify:** A `retrieval.hybrid_search` span appears in the waterfall with `dense_hits`, `sparse_hits`, `fused_count`, `fallback_to_dense`, and `latency_ms`.

---

## 6. Fail-Open Resilience & Dictionary-Change Rollback

1. **Save-Time Backfill Failure (Postgres Unreachable or Lock Timeout):**
   - Temporarily stop PostgreSQL (or point `REMOTE_POSTGRES_CONFIG` at an unreachable port), then save a **Project Parameters** change enabling Hybrid Search on a Postgres project.
   - **Verify:** `enable_hybrid_search = True` is persisted, an amber warning banner appears, and no HTTP 500 is raised.
   - On an already-enabled project, attempt to change `Language Dictionary` (e.g., `english` → `greek`) while Postgres is unreachable:
   - **Verify:** Amber warning banner appears AND the project's `hybrid_text_search_config` reverts to `"english"` (preventing Django/Postgres dictionary drift).
2. **Query-Time Fail-Open:**
   - With Postgres running, manually drop `text_search_tsv` on a test table (`ALTER TABLE data_<safe_table> DROP COLUMN text_search_tsv;`) while `enable_hybrid_search = True`, then ask a question in Chat.
   - **Verify:** Chat still returns a dense-retrieval answer (no HTTP 500), server logs emit a warning, and the `retrieval.hybrid_search` span records `status = FALLBACK` and `fallback_to_dense = true`.
   - Re-save **Project Parameters** to idempotently restore `text_search_tsv` and the GIN index.

---

## 7. Unified Evaluation & A/B Benchmarking (`Evaluate → Runs & Scorecards`)

1. Open **Evaluate → Runs & Scorecards** on the PostgreSQL project.
2. Run an evaluation with **Hybrid Search OFF**, then enable **Hybrid Search ON** (`Alpha = 0.5`, `Sparse Top-K = 10`, `Language Dictionary = english`) and run a second evaluation on the same dataset.
3. Open **Run Detail** (`evaluate_run_detail.html`) for both runs (plus any older pre-existing run if present):
   - **Verify:** The Hybrid OFF run header displays `Hybrid: OFF`.
   - **Verify:** The Hybrid ON run header displays `Hybrid: ON (α=0.5, k=10, cfg=english)`.
   - **Verify:** Any legacy `EvalRun` created before this feature renders cleanly with `Hybrid: OFF` (no template error).

---

## 8. Django Admin (`ProjectAdmin`)

1. Open `http://127.0.0.1:8000/rag/admin/projects/project/` and edit a PostgreSQL project.
2. Under the **Parameters** tab:
   - **Verify:** `Enable hybrid search`, `Hybrid search alpha`, `Hybrid sparse top k`, and `Hybrid text search config` are all present and editable.
   - Enable Hybrid Search and click **Save**: verify confirmation message appears (or `WARNING` banner if backfill fails).
3. Edit a **Google File Search** project in Admin, check `Enable hybrid search`, and click **Save**:
   - **Verify:** `enable_hybrid_search` is coerced back to `False`.

---

## 9. REST API (`/api/projects/`) & OpenAPI Sync

Replace `<TOKEN>` with a staff/superuser API key or session cookie and `<PROJECT_ID>` with a PostgreSQL project ID:

```bash
# 1. Read project — verify 4 hybrid search fields are present
curl -s -H "Authorization: Api-Key <TOKEN>" \
  http://127.0.0.1:8000/api/projects/<PROJECT_ID>/ | python3 -m json.tool

# 2. Update Postgres project — enable Hybrid Search (expect 200, no hybrid_search_warning on success)
curl -s -X PATCH -H "Authorization: Api-Key <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"enable_hybrid_search": true, "hybrid_search_alpha": 0.4, "hybrid_sparse_top_k": 15, "hybrid_text_search_config": "simple"}' \
  http://127.0.0.1:8000/api/projects/<PROJECT_ID>/ | python3 -m json.tool

# 3. Validation guardrails — expect HTTP 400 Bad Request
curl -i -X PATCH -H "Authorization: Api-Key <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"hybrid_search_alpha": 1.5}' \
  http://127.0.0.1:8000/api/projects/<PROJECT_ID>/

curl -i -X PATCH -H "Authorization: Api-Key <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"enable_hybrid_search": true}' \
  http://127.0.0.1:8000/api/projects/<GOOGLE_PROJECT_ID>/
```

- **Verify:** `GET` and `PATCH` return `enable_hybrid_search`, `hybrid_search_alpha`, `hybrid_sparse_top_k`, and `hybrid_text_search_config`.
- **Verify:** Invalid bounds (`alpha > 1.0`, `sparse_top_k > 50`, invalid dictionary) and `enable_hybrid_search: true` on non-Postgres projects return HTTP `400`.
- **Verify:** If backfill fails during `POST` or `PATCH`, the response returns `201`/`200` with `"hybrid_search_warning"` included in the JSON body (and reverts `hybrid_text_search_config` if a dictionary rebuild failed).
- **Verify:** [external_swagger.yaml](file:///Users/chrys/Projects/my_rag/Documentation/API/external_swagger.yaml) (`Project`) and [swgger.yaml](file:///Users/chrys/Projects/my_rag/Documentation/API/swgger.yaml) (`Project`, `ProjectCreate`, `ProjectUpdate`, and `hybrid_search_warning` write responses) document all fields and parse cleanly.

---

## 10. Final Sign-Off Checklist

- [ ] Automated baseline (`manage.py check`, `makemigrations --check`, OpenAPI YAML check, `pytest Testing/unit Testing/regression`) passes with zero failures.
- [ ] Create Project modal persists `enable_hybrid_search` for Postgres and Website projects and hides it for Google File Search.
- [ ] Existing Postgres project activates Hybrid Search and switches FTS dictionaries without re-embedding.
- [ ] Exact lexical queries (`Clause 14.2`, SKUs, error codes) surface in top-K; `alpha=0.0`/`1.0` and operator/punctuation queries behave safely.
- [ ] Save-time backfill errors warn non-fatally (preserving prior dictionary on rebuild error), and query-time FTS errors fail open to dense retrieval with `retrieval.hybrid_search` trace spans.
- [ ] Unified Evaluation snapshots and `evaluate_run_detail.html` display Hybrid status accurately for new and legacy runs.
- [ ] Django Admin and DRF `/api/projects/` enforce storage-type guardrails and sync cleanly with OpenAPI specs.
