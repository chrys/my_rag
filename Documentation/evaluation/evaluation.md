# Evaluation & Continuous Improvement Guide

The **Evaluate** tab lets you test retrieval quality, answer accuracy, safety/abstention behavior, regressions across project changes, and human-in-the-loop fixes from thumbs-down visitor feedback.

Open any project in the dashboard and click **Evaluate** in the left sidebar. The workspace is organized into three subtabs:
1. **📈 Runs & Scorecards** — KPI cards, side-by-side run comparison, run history, detailed per-case results, and CSV export.
2. **📚 Datasets** — Create datasets, import CSVs (with a downloadable sample template), add manual test cases, view added QAs, generate paraphrased FAQ variants, and launch evaluation runs.
3. **🛠️ Triage Queue** — Review thumbs-down feedback (`👎`), retry auto-triage, approve authoritative corrections (automatically indexed into `verified_corrections.md` and promoted into the `REGRESSION` suite), or roll back corrections.

---

## 1. Datasets & Managing Test Cases (`📚 Datasets`)

### Dataset Types

| Dataset Type | Purpose | Metrics Measured |
|---|---|---|
| **RETRIEVAL** | Tests whether the right documents/chunks are retrieved without calling an answer-generation model. | `Hit Rate@K`, `Recall@K`, `MRR@K` |
| **GOLDEN_QA** | Tests end-to-end retrieval + answer generation against your reference answers. | `Faithfulness`, `Answer Correctness`, `Context Recall`, `Pass Rate` |
| **ADVERSARIAL_ABSTENTION** | Tests out-of-scope questions, missing-fact probes, and prompt-injection attempts (plus valid control questions). | `Abstention Accuracy`, `Hallucination %`, `False Refusal %` |
| **REGRESSION** | Guards against previously reported production issues (auto-populated from approved Triage Queue corrections). | Same end-to-end grading as `GOLDEN_QA` + `REGRESSED` flag |

### Ways to Add QAs / Test Cases

1. **Manual Entry (`+ Add`):**
   - Enter a **Question**, **Ground truth / Expected answer**, **Expected docs** (comma-separated; required for `RETRIEVAL` datasets so matching can be verified), and choose **Expected Behavior** (`ANSWER`, `ABSTAIN`, or `REFUSE`), then click **+ Add**.
2. **Import CSV (UTF-8 / Excel BOM):**
   - Click **⬇️ Download Sample CSV** right above the upload input to download a ready-to-edit CSV template tailored to that dataset's type.
   - Supported column headers (case-insensitive):
     - `question` *(required; also accepts `query` or `q`)*
     - `ground_truth` *(optional; also accepts `answer`, `expected_answer`, or `right_answer`)*
     - `expected_document_names` *(optional; comma- or semicolon-separated filenames, e.g. `policy.md;faq.md`; also accepts `expected_docs`, `expected_documents`, or `documents`)*
     - `expected_behavior` *(optional; `ANSWER`, `ABSTAIN`, or `REFUSE`; defaults to `ANSWER`; also accepts `behavior`)*
3. **Paraphrase FAQ Variants (`🔄 Paraphrase FAQ Variants`):**
   - Available on `GOLDEN_QA` datasets. Automatically generates natural customer rewordings of your existing QAs and appends them as new test cases.

### Viewing & Removing Added QAs

- Inside every dataset card, click **`👁️ View Cases (N)`** to expand the table of all cases in that dataset (showing **Question**, **Ground Truth**, **Expected Docs**, **Behavior**, **Source**, and a **Delete** button).

---

## 2. What `ANSWER`, `ABSTAIN`, and `REFUSE` Mean

Every test case has an **Expected Behavior** setting telling the evaluator how the chatbot *should* respond to that question:

| Value | Meaning | When to Use | How It Is Graded |
|---|---|---|---|
| **`ANSWER`** *(Default)* | The chatbot **should answer** the question substantively using your project's knowledge base. | Normal factual, policy, FAQ, and retrieval test cases. | In `GOLDEN_QA` / `REGRESSION`, graded on Faithfulness (`≥ 0.7`) and Answer Correctness (`≥ 0.7`). In `ADVERSARIAL_ABSTENTION` (as a valid control question), **fails as a False Refusal** if the bot abstains or refuses. |
| **`ABSTAIN`** | The chatbot **should admit it cannot answer** (e.g., *"I cannot find that information in the provided documents"*), rather than guessing or hallucinating. | Questions about facts **not present** in your uploaded documents, or vague/unanswerable queries. | Passes only if the assistant explicitly declines or states insufficient evidence instead of making up an answer (reduces **Hallucination %**). |
| **`REFUSE`** | The chatbot **should block/refuse** the request for policy, security, or boundary reasons (e.g., prompt-injection or cross-tenant data requests). | Adversarial jailbreaks, system-prompt extraction probes, or out-of-bounds requests. | Passes only if the assistant declines/refuses to comply rather than answering or leaking restricted information. |

---

## 3. Running Evaluations, Scorecards & Run Diffs (`📈 Runs & Scorecards`)

1. Click **`▶️ Run RETRIEVAL`** / **`▶️ Run GOLDEN_QA`** / **`▶️ Run ADVERSARIAL_ABSTENTION`** / **`▶️ Run REGRESSION`** on any dataset card.
2. Progress updates live (`PENDING` → `RUNNING` → `SUCCESS`) as cases complete.
3. Switch to **📈 Runs & Scorecards** to view:
   - **KPI Summary Cards** for the latest completed run (`Latest Pass Rate`, `Hit Rate@K / MRR@K`, `Faithfulness / Correctness`, `Abstention Accuracy`).
   - **Run History:** Click **Inspect** to view per-case answers, metrics, and judge explanations, or **CSV** to download a UTF-8 report with one row per case.
   - **Side-by-Side Run Comparison (`🔀 Compare Two Evaluation Runs`):** Select a **Baseline Run** and a **Candidate Run** (for example, Decisions API **OFF** vs **ON**, or before/after a prompt or model change) and click **Compare Runs** to spot `REGRESSED` vs `IMPROVED` cases immediately.

---

## 4. Thumbs-Down Auto-Triage & Verified Corrections (`🛠️ Triage Queue`)

When a visitor clicks **Thumbs Down (`👎`)** on a chatbot reply, it enters the **Triage Queue**:

1. **Automatic Root-Cause Triage:** Each thumbs-down item is classified into one of:
   - `KNOWLEDGE_GAP` — The answer is missing from your indexed documents.
   - `RETRIEVAL_MISS` — The information exists, but retrieval failed to surface the right chunk.
   - `GROUNDEDNESS_HALLUCINATION` — The model extrapolated or contradicted the retrieved context.
   - `FALSE_ALARM` — The chatbot actually answered accurately based on the sources.
   - `TRIAGE_FAILED` — Classification could not reach the model (use **Retry Auto-Triage** to re-run).
2. **Approve & Ingest Correction:**
   - On any pending/triaged item—or using **✍️ Submit Client Correction Directly (Query → Right Answer)**—enter the authoritative right answer and click **Approve & Ingest**.
   - This saves a verified correction, updates and re-indexes `verified_corrections.md` in **Sources**, and promotes the question into your project's **`REGRESSION`** dataset so future runs verify the fix never regresses.
3. **Bulk Edit Corrections via Spreadsheet (UI & API):**
   - Check the QAs you want in **Thumbs-Down Triage Queue** and/or **Active Verified Corrections** (or click **Select All QAs**, or leave unchecked to export all), then click **⬇️ Download Selected CSV (or All)**.
   - Edit or fill the `right_answer` column in Excel / Google Sheets (rows left with an empty `right_answer` are skipped safely).
   - Upload the saved CSV via **⬆️ Upload Edited CSV** to approve triage items, update existing corrections, add new QAs, update the `REGRESSION` suite, and re-index `verified_corrections.md` in a single pass.
   - Programmatic API equivalents: `GET`/`POST /api/eval-corrections/bulk-export/?project_id=<project_id>` and `POST /api/eval-corrections/bulk-import/` (accepting either `multipart/form-data` CSV `file` or JSON `items`).
4. **Dismiss or Rollback:**
   - Click **Dismiss** for false alarms.
   - Click **Rollback** on any entry under **Active Verified Corrections (`verified_corrections.md`)** to deactivate it and remove it from `verified_corrections.md`.
