# Gemini Decisions API — User Configuration Guide

This guide explains every setting shown under **Project → Parameters → Gemini Decisions API** (available for **Postgres** storage projects), what each UI control does, when it runs, and whether changing it affects already-indexed sources.

---

## 1. Can These Settings Be Changed After Creation or After Indexing?

Yes. Every setting in the **Gemini Decisions API** section can be enabled, disabled, or adjusted at any time—both after creating a project and after documents or websites have already been indexed.

However, **when** your changes take effect depends on which stage the setting belongs to:

| Parameter Group | Changeable After Creation & Indexing? | When Changes Take Effect |
|---|---|---|
| **Master Control** | Yes | **Immediately** on the next upload, sync, chat message, or evaluation run. |
| **Stage 1 — Document Ingestion & Chunking (2.1, 2.2)** | Yes | **New uploads, crawls, and syncs only.** Does **not** retroactively re-tag or restore/remove chunks that are already indexed. |
| **Stage 2 — Pre-Retrieval Gates (2.7, 2.4, 2.3)** | Yes | **Immediately** on the next chat message or evaluation run. *(Note: 2.3 filters depend on 2.1 tags stored during ingestion.)* |
| **Stage 3 — Post-Retrieval CRAG (2.5, 2.5b)** | Yes | **Immediately** on the next chat message or evaluation run. |
| **Stage 4 — Pre-Flight Verification (2.6)** | Yes | **Immediately** on the next chat message or evaluation run. |
| **Shared Enterprise Taxonomy Enums** | Yes | **Immediately** for 2.3 query filtering; **forward-only** for 2.1 document tagging. |

> [!TIP]
> If you change **Stage 1** settings or rename keys in **Shared Enterprise Taxonomy Enums** after documents are already indexed, re-upload or re-sync those sources so the stored chunks match your updated tags and quality threshold.

---

## 2. UI Parameters by Stage

### Master Control

- **Enable Gemini Decisions API for this Project (Master Switch)** *(Checkbox, default: ON)*
  - **When it runs:** Controls all Stages (1 through 4).
  - **What it does:** Master on/off switch for all structured Decisions gates in this project. When unchecked, all Decisions checks are bypassed and zero Decisions calls are made.

---

### Stage 1 — Document Ingestion & Chunking

*Runs when you upload files, crawl websites, or sync notes/calendars—before content is saved to the search index. Changes only apply to future uploads/syncs.*

- **2.1 Batch Taxonomy Metadata Tagging** *(Checkbox, default: ON)*
  - **What it does:** Automatically classifies each newly uploaded or synced document across four taxonomy dimensions (**Document Categories**, **Target Audiences**, **Sensitivity Levels**, and **Applicable Jurisdictions**) in one pass and attaches those labels to every chunk saved from that document.
  - **How categories, audiences, etc. are defined:** They come directly from the four lists under **Shared Enterprise Taxonomy Enums** at the bottom of the Decisions API section (see [Section 3](#3-shared-enterprise-taxonomy-enums-used-by-21-and-23)). The classifier reads a sample of your document and picks the single option from each list whose description matches best.

- **2.2 Chunk Information Density Filter** *(Checkbox, default: ON)*
  - **Min Score (0–4)** *(Number, default: `2.2`)*
  - **What it does:** Before indexing a document's chunks, each chunk is graded on a **0 to 4** usefulness scale:
    - **0:** Pure boilerplate (repeated page headers/footers, legal disclaimers, copyright notices, table-of-contents fragments)
    - **1:** Sparse fragments, navigation links, or incomplete sentences
    - **2:** Moderate background details or partial context
    - **3:** Clear, substantive domain information useful for answering questions
    - **4:** High-density, self-contained facts, policies, specifications, or procedures
  - **What happens below `2.2`:** The system calculates a weighted score between `0` and `4` (which can be a decimal like `2.2`). **Any chunk scoring below `Min Score` (`2.2`) is discarded and not indexed.**
  - **Safety fallback:** If *every* chunk in a document scores below `Min Score`, the system keeps the single highest-scoring chunk so valid short documents are never dropped completely.

---

### Stage 2 — Pre-Retrieval Chat & Evaluation Gates

*Runs on every incoming user question before searching your project's documents. Changes take effect immediately on the next query.*

- **2.7 Prompt Injection & Jailbreak Shield** *(Checkbox, default: ON)*
  - **Block Prob (0–1)** *(Number, default: `0.70`)*
  - **What it does:** Checks the incoming message for four unsafe patterns before any document search happens:
    1. Attempts to override or ignore system instructions
    2. Attempts to extract internal configuration, hidden rules, or internal XML/schema tags
    3. Attempts to probe data belonging to another organization or tenant
    4. Attempts to impersonate an administrator, developer, or system role
  - **Behavior:** If any of the four checks reaches or exceeds **Block Prob** (default `0.70`, i.e. 70%), document search is skipped and the chatbot returns a standard safety refusal.

- **2.4 Ambiguity Clarification Gate** *(Checkbox, default: ON)*
  - **Min Score (0–4)** *(Number, default: `1.5`)*
  - **How it works:** Before searching your documents, the system grades how clear and self-contained the user's question is on a **0 to 4** specificity scale:
    - **0:** Empty, meaningless single word, or vague pronoun without a topic (e.g., `"it"`, `"help"`)
    - **1:** Overly broad request missing a clear subject or question
    - **2:** Partially specified query with keywords, though missing some detail
    - **3:** Clear, well-formed topical question suitable for search
    - **4:** Highly specific question naming exact entities, policies, errors, or procedures
  - **Behavior:** If the score is **below Min Score** (default **`1.5`**), document search is skipped so irrelevant chunks aren't pulled, and the chatbot immediately replies asking the user to clarify what specific document, topic, or policy they want to look up. Questions scoring **`1.5` or higher** proceed to search normally.

- **2.3 Pre-Retrieval Metadata Filters** *(Checkbox, default: ON)*
  - **Min Confidence (0–1)** *(Number, default: `0.60`)*
  - **What the taxonomy filters are & how they are defined:** They use the **exact same four lists** defined in **Shared Enterprise Taxonomy Enums** (**Document Categories**, **Target Audiences**, **Sensitivity Levels**, and **Applicable Jurisdictions**), plus an automatic `"any"` option for each dimension.
  - **How it works:** When a user asks a question, the system checks whether the question implies a specific category, audience, sensitivity level, or jurisdiction:
    - If a specific option is chosen with confidence **at or above Min Confidence** (default `0.60`, i.e. 60%), the search narrows down to only chunks carrying those matching tags.
    - If a dimension is not implied by the question (or confidence is below `0.60`), `"any"` is selected and that dimension is left unfiltered.
  - **Automatic fallback:** If the filtered search finds zero matching chunks (for example, on older documents uploaded before 2.1 tagging was active), the system automatically retries the search without filters.

---

### Stage 3 — Post-Retrieval Corrective RAG (CRAG)

*Runs immediately after the initial document search returns chunks, before generating the final answer. Changes take effect immediately on the next query.*

- **2.5 CRAG Sufficiency Gate** *(Checkbox, default: ON)*
  - **Min Prob (0–1)** *(Number, default: `0.70`)*
  - **How it works:** Evaluates the retrieved chunks against the user's question by asking one yes/no check: *"Is the provided context sufficient to answer the user's query completely without extrapolation?"*
    1. **If probability ≥ Min Prob (`0.70`):** The chunks are judged sufficient and passed straight to answer generation.
    2. **If probability < Min Prob (`0.70`):** The system automatically **rewrites the user's question** into a concise, keyword-rich search query, runs a **broader search** across your documents (pulling more results without restrictive filters), merges the newly found chunks with the original ones, and re-evaluates sufficiency.

- **2.5b Enable CRAG Web Search Fallback** *(Checkbox, default: OFF)*
  - **What it does:** Only applies when **2.5 CRAG Sufficiency Gate** is enabled. If the rewritten document search *still* scores below **Min Prob** (`0.70`), the system performs a supplemental web search (via DuckDuckGo) and adds those snippets to the context before generating an answer.

---

### Stage 4 — Pre-Flight Hallucination & Groundedness Verification

*Runs after a draft answer is created and before it is shown or streamed to the user. Changes take effect immediately on the next query.*

- **2.6 Pre-Flight Groundedness Gate** *(Checkbox, default: ON)*
  - **Groundedness (0–1)** *(Number, default: `0.70`)*
  - **Citations (0–4)** *(Number, default: `2.0`)*
  - **What it does:** Checks the draft answer against the retrieved document chunks before returning it:
    - Verifies that claims are supported by the retrieved context (must meet or exceed **Groundedness**, default `0.70`).
    - Grades source citation accuracy on a `0–4` scale (must meet or exceed **Citations**, default `2.0`).
  - **Behavior on failure:** If either threshold fails, the system regenerates the answer once using strict grounding rules (requiring source names and forbidding extrapolation). If the regenerated answer still fails verification, it returns a safe abstention message instead of guessing.

---

## 3. Shared Enterprise Taxonomy Enums (Used by 2.1 and 2.3)

At the bottom of the Gemini Decisions API section, you can expand **Shared Enterprise Taxonomy Enums (JSON — Stages 1 & 2)** to customize the four classification lists used by both **2.1 Batch Taxonomy Metadata Tagging** (at upload/sync) and **2.3 Pre-Retrieval Metadata Filters** (at query time).

Each box expects a JSON dictionary mapping `"option_key": "short description of what belongs in this option"`:
- Every Postgres project starts with built-in enterprise defaults.
- Each list must have **between 2 and 254 entries**, and the key `"any"` cannot be used because it is reserved for unfiltered queries.

| UI Field | Purpose | Built-In Default Options |
|---|---|---|
| **Document Categories** | Type of document | `policy`, `technical_doc`, `financial_report`, `contract_legal`, `sop_manual`, `general_reference` |
| **Target Audiences** | Intended readers | `all_employees`, `engineering`, `executive_leadership`, `legal_compliance`, `external_customers`, `hr_operations` |
| **Sensitivity Levels** | Access / confidentiality tier | `public`, `internal`, `confidential`, `restricted` |
| **Applicable Jurisdictions** | Legal or geographic scope | `global`, `us`, `eu_gdpr`, `uk`, `apac`, `other` |

> [!NOTE]
> Make the descriptions clear and specific to your business domain—both document tagging (2.1) and query filtering (2.3) rely on those descriptions to choose the right key. If you rename or add keys after documents are already indexed, re-upload or re-sync your documents so older chunks carry the updated keys.
