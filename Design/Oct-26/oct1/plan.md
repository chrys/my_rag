# Implementation Plan: Production Telemetry & Evaluation Monitor Dashboard (Oct 1)

## Overview
This plan establishes a zero-overhead, production-grade telemetry stack and an interactive evaluation dashboard within the existing project workspace (**`5. Monitor`** tab at `/rag/projects/<store_id>/monitor/`). The system captures hierarchical LlamaIndex execution spans and payloads into PostgreSQL (`rag_trace_logs`), exposes an Inbox table with KPI metrics and semantic triage, and provides a two-pane drilldown view featuring an interactive Waterfall Trace Inspector (Vanilla JS/CSS) and an Annotation Engine (Open and Axial qualitative coding).

---

## Architectural Decisions & Invariants
1. **Dedicated Django App (`src/apps/telemetry`):** Decouples telemetry data models, instrumentation hooks, services, and HTMX views from legacy chat code, keeping models modular and isolated.
2. **Native LlamaIndex Dispatcher:** Intercepts spans and payloads via `llama_index.core.instrumentation` (`BaseSpanHandler`, `BaseEventHandler`) rather than monkey-patching query engines.
3. **Non-Blocking Persistence:** Asynchronous worker / queue persists trace bundles in a background thread to maintain $< 5\text{ ms}$ overhead on user-facing streaming chat.
4. **Dual Database Search Engine:** Employs native `pgvector` cosine similarity (`<=>`) in PostgreSQL with automatic fallback to SQL `icontains` and in-memory numpy cosine similarity under SQLite for local development and test runners.
5. **No Build Pipeline Frontend:** Uses Vanilla JS, CSS, and Pico.css paired with HTMX for responsive, interactive waterfall timelines and real-time annotation updates without Node.js/npm dependencies.

---

## Dependency Graph

```
Phase 1: Foundation (Telemetry Data Models & Schema)
       │
       ▼
Phase 2: Instrumentation Pipeline & Non-Blocking Persistence
       │
       ▼
Phase 3: Triage Services & The Inbox Dashboard (KPIs & Filters)
       │
       ▼
Phase 4: Trace Inspector (Waterfall Timeline & Raw Context)
       │
       ▼
Phase 5: Annotation Engine (Open & Axial Coding Interface)
       │
       ▼
Phase 6: End-to-End Integration & Verification
```

---

## Implementation Phases

### Phase 1: Foundation (Telemetry App & Data Models)
* **Goal:** Create the `telemetry` Django app, define models (`RAGTraceLog`, `TraceAnnotation`, `AxialTaxonomyTag`), configure migrations and indexes, and seed default axial taxonomy tags.
* **Tasks:**
  - Task 1.1: Initialize `src/apps/telemetry` and register in `INSTALLED_APPS`.
  - Task 1.2: Define `RAGTraceLog`, `TraceAnnotation`, and `AxialTaxonomyTag` models with PostgreSQL `JSONB` and vector fields.
  - Task 1.3: Generate and execute migrations; create default axial taxonomy seeds.
  - Task 1.4: Unit tests for ORM models, default fields, and cascading deletion.
* **Checkpoint:** Models migrate cleanly; unit tests pass in `Testing/unit/telemetry/test_models.py`.

### Phase 2: Instrumentation Pipeline & Non-Blocking Persistence
* **Goal:** Implement LlamaIndex native span/event handlers, thread-safe buffering, and non-blocking background persistence hooks into Web Chat (SSE) and REST APIs.
* **Tasks:**
  - Task 2.1: Implement `LlamaIndexTraceSpanHandler` and `LlamaIndexTraceEventHandler`.
  - Task 2.2: Implement non-blocking asynchronous trace buffer and background persistence worker.
  - Task 2.3: Instrument `chat_stream_view` (SSE) and `chat_api_view` (REST) to capture end-to-end queries.
  - Task 2.4: Unit tests for span hierarchy, duration calculation, and async serialization.
* **Checkpoint:** Mock queries generate complete, valid `RAGTraceLog` records with hierarchical spans in `< 5ms` execution time overhead.

### Phase 3: Triage Services & The Inbox Dashboard
* **Goal:** Implement KPI aggregation, anomaly filtering, session grouping, and semantic query search, wiring them into the Inbox view of the Monitor tab.
* **Tasks:**
  - Task 3.1: Build `TelemetryQueryService` for KPI cards (Total Traces, Error Rate %, P95 Latency, Avg Tokens) and anomaly filter queries.
  - Task 3.2: Implement semantic search with `pgvector` cosine similarity and SQLite fallback.
  - Task 3.3: Create HTMX views and templates for KPI summary cards (`monitor_kpis.html`) and trace inbox table (`monitor_inbox.html`).
  - Task 3.4: Unit tests for KPI calculations, anomaly predicates, and semantic search.
* **Checkpoint:** Navigating to `/rag/projects/<store_id>/monitor/` renders live KPI metrics and the interactive Inbox table with functional filtering.

### Phase 4: The Trace Inspector (Context Visualisation)
* **Goal:** Implement the left pane of the drilldown view featuring an interactive Waterfall Span timeline, raw context chunks viewer, and syntax-highlighted JSON payload inspector.
* **Tasks:**
  - Task 4.1: Build Vanilla JS & CSS waterfall timeline component (`monitor_waterfall.js`, `monitor_waterfall.css`).
  - Task 4.2: Build `monitor_inspector.html` partial rendering hierarchical span bars, timings, and tool arguments/outputs.
  - Task 4.3: Add raw context reconstruction accordion displaying retrieved document chunks and similarity scores.
  - Task 4.4: Wire HTMX drilldown navigation to switch seamlessly between Inbox and Inspector.
* **Checkpoint:** Clicking a trace in the Inbox loads the Waterfall Inspector with accurate duration bars, tool payloads, and raw context chunks.

### Phase 5: The Annotation Engine (Open & Axial Coding Interface)
* **Goal:** Implement the right pane of the drilldown view, allowing engineers to attach span-level failure anchors, record open coding descriptions, and manage axial taxonomy tags.
* **Tasks:**
  - Task 5.1: Build `monitor_annotation.html` partial with span-level selector, open coding notes textarea, and axial multi-select dropdown.
  - Task 5.2: Implement HTMX endpoint for saving/updating annotations without full page reloads (`POST /telemetry/traces/<trace_id>/annotate/`).
  - Task 5.3: Implement inline dynamic axial taxonomy creation (`POST /telemetry/taxonomy/create/`).
  - Task 5.4: Unit tests for annotation persistence, span-level associations, and taxonomy CRUD.
* **Checkpoint:** Reviewers can annotate a specific turn, select/create axial tags, save without page reloads, and see the trace marked as "Annotated" in the Inbox.

### Phase 6: End-to-End Integration, Regression & Polish
* **Goal:** Ensure seamless integration across the entire application, verify responsive layouts, and validate zero regressions in existing chat and evaluation suites.
* **Tasks:**
  - Task 6.1: End-to-end integration test: submit chat query -> verify trace log created -> verify inbox row -> inspect waterfall -> save annotation.
  - Task 6.2: Validate edge cases (oversized payloads, aborted SSE connections, empty retrieval contexts).
  - Task 6.3: Polish responsive styling (desktop side-by-side split, mobile stacked layout) and update project documentation.
* **Final Checkpoint:** All unit and regression tests pass; monitor dashboard operates smoothly in dark and light modes.

---

## Risks & Mitigations
| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Telemetry write latency slows down live SSE chat stream | High | Capture spans in thread-local memory; flush asynchronously via a background task worker upon stream completion. |
| Ingestion failure crashes user chat session | High | Wrap telemetry collection in defensive try/except blocks; swallow telemetry errors with warnings so user chat is never disrupted. |
| `pgvector` syntax incompatibility on local SQLite dev | Med | Build dual-mode search service: native SQL cosine operator (`<=>`) on PostgreSQL; fallback to `icontains` + numpy cosine on SQLite. |
| Very large prompts/tool outputs bloat `JSONB` fields | Med | Sanitize and truncate individual payload values exceeding 100 KB before serialization. |
