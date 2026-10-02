# Task List: Production Telemetry & Evaluation Monitor Dashboard (Oct 1)

## Phase 1: Foundation (Telemetry Data Models & Schema)

- [x] **Task 1.1: Initialize `src/apps/telemetry` Application**
  - **Description:** Scaffold the new `telemetry` Django app, define `TelemetryConfig` in `apps.py`, and register `src.apps.telemetry.apps.TelemetryConfig` in `INSTALLED_APPS` inside `settings/base.py`.
  - **Acceptance:** `python manage.py check` executes without configuration or import errors.
  - **Verify:** `python manage.py check`
  - **Files:** `src/apps/telemetry/__init__.py`, `src/apps/telemetry/apps.py`, `src/apps/my_rag_project/settings/base.py`
  - **Scope:** Small (3 files)

- [x] **Task 1.2: Define Telemetry ORM Models (`RAGTraceLog`, `TraceAnnotation`, `AxialTaxonomyTag`)**
  - **Description:** Create the core relational models in `src/apps/telemetry/models.py`: `RAGTraceLog` with JSONB spans and vector embedding fields, `TraceAnnotation` with span-level pointers and open coding text, and `AxialTaxonomyTag` with project-level failure taxonomy.
  - **Acceptance:** Models define required fields, indexes, foreign keys, and string representations per spec.
  - **Verify:** `python manage.py check`
  - **Files:** `src/apps/telemetry/models.py`
  - **Scope:** Small (1 file)

- [x] **Task 1.3: Generate Database Migrations & Default Taxonomy Seeder**
  - **Description:** Run `makemigrations telemetry` to create initial schema migrations. Add a migration or post-migrate signal to seed the 5 default axial taxonomy tags (`hallucinated_tool_arg`, `ignored_system_prompt`, `retrieval_miss`, `infinite_loop_max_turns`, `context_truncation`).
  - **Acceptance:** Migrations apply cleanly on SQLite and PostgreSQL. Default axial tags are created upon project creation or migration.
  - **Verify:** `python manage.py makemigrations telemetry && python manage.py migrate`
  - **Files:** `src/apps/telemetry/migrations/0001_initial.py`, `src/apps/telemetry/models.py`
  - **Scope:** Small (2 files)

- [x] **Task 1.4: Unit Tests for Telemetry Data Models**
  - **Description:** Write comprehensive model unit tests validating field defaults, JSON serialization, cascade deletion with `Project`, and default tag creation.
  - **Acceptance:** All model tests pass cleanly.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_models.py`
  - **Files:** `Testing/unit/telemetry/__init__.py`, `Testing/unit/telemetry/test_models.py`
  - **Scope:** Small (2 files)

### Checkpoint: Foundation
- [x] Schema migrated and all model unit tests pass.

---

## Phase 2: Instrumentation Pipeline & Non-Blocking Persistence

- [x] **Task 2.1: Implement LlamaIndex Span & Event Handlers**
  - **Description:** Implement `LlamaIndexTraceSpanHandler` (subclassing `BaseSpanHandler`) to track hierarchical spans (`AGENT_STEP`, `QUERY`, `RETRIEVAL`, `SYNTHESIS`, `LLM`, `TOOL_CALL`) and `LlamaIndexTraceEventHandler` (subclassing `BaseEventHandler`) to capture payloads, retrieved nodes, tool arguments, and exceptions.
  - **Acceptance:** Handlers accurately calculate duration in milliseconds, parent-child span relationships, and capture input/output payloads.
  - **Verify:** Unit test validating span collection under mock LlamaIndex execution.
  - **Files:** `src/apps/telemetry/instrumentation/__init__.py`, `src/apps/telemetry/instrumentation/span_handler.py`, `src/apps/telemetry/instrumentation/event_handler.py`
  - **Scope:** Medium (3 files)

- [x] **Task 2.2: Implement Asynchronous Persistence Worker & Buffer**
  - **Description:** Create a thread-safe trace buffer and background queue/worker (`buffer.py`) that normalizes, serializes, sanitizes oversized payloads (> 100 KB), and persists `RAGTraceLog` records asynchronously.
  - **Acceptance:** Flushes traces to database in background without blocking calling thread; safely handles serialization exceptions.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_instrumentation.py`
  - **Files:** `src/apps/telemetry/instrumentation/buffer.py`, `src/apps/telemetry/instrumentation/dispatcher.py`
  - **Scope:** Small (2 files)

- [x] **Task 2.3: Instrument Web Chat (SSE) and External REST Chat API**
  - **Description:** Connect the telemetry dispatcher into `chat_stream_view` in `src/apps/chat/views.py` and `chat_api_view`. Register trace start and push completed trace bundle upon stream termination or response delivery.
  - **Acceptance:** Executing a query in Web Chat or REST API creates a complete `RAGTraceLog` in the database with $< 5\text{ ms}$ overhead.
  - **Verify:** Run a mock streaming chat request and verify `RAGTraceLog.objects.count() > 0`.
  - **Files:** `src/apps/chat/views.py`, `src/apps/telemetry/instrumentation/dispatcher.py`
  - **Scope:** Medium (2 files)

- [x] **Task 2.4: Unit Tests for Instrumentation & Persistence**
  - **Description:** Write unit tests verifying span hierarchy, exception capture, payload truncation, and thread-safe persistence under simulated chat requests.
  - **Acceptance:** All instrumentation unit tests pass cleanly.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_instrumentation.py`
  - **Files:** `Testing/unit/telemetry/test_instrumentation.py`
  - **Scope:** Small (1 file)

### Checkpoint: Instrumentation
- [x] Chat queries automatically capture traces with zero user-facing latency impact.

---

## Phase 3: Triage Services & The Inbox Dashboard

- [x] **Task 3.1: Build Telemetry Query Service (KPIs & Anomaly Filters)**
  - **Description:** Implement `TelemetryQueryService` in `src/apps/telemetry/services.py` to calculate aggregate KPIs (Total Traces, Error Rate %, P95 Latency, Avg Tokens) and filter traces by anomaly flags (`max_turns`, `has_exception`, `high_tokens`), status, date range, and `session_id`.
  - **Acceptance:** KPI math is mathematically accurate; filters return correctly scoped querysets for the active project.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_services.py`
  - **Files:** `src/apps/telemetry/services.py`
  - **Scope:** Small (1 file)

- [x] **Task 3.2: Implement Dual-Mode Semantic Query Search**
  - **Description:** Implement vector similarity search over historical queries: uses native `pgvector` cosine similarity (`<=>`) on PostgreSQL, and falls back to SQL `icontains` text matching + numpy cosine similarity on SQLite.
  - **Acceptance:** Semantic search returns relevant traces in order of cosine similarity without throwing errors on either PostgreSQL or SQLite.
  - **Verify:** Unit test exercising semantic search with mocked query embeddings.
  - **Files:** `src/apps/telemetry/services.py`
  - **Scope:** Small (1 file)

- [x] **Task 3.3: Implement Monitor Inbox HTMX Views & Templates**
  - **Description:** Create `templates/dashboard/partials/monitor_kpis.html` and `monitor_inbox.html`. Update `project_monitor_view` in `src/apps/projects/views.py` (and `src/apps/telemetry/views.py`) to render the KPI cards, filter controls, session-grouped trace table, and handle HTMX filter updates.
  - **Acceptance:** Monitor tab loads KPI cards and trace table; filter controls update table via HTMX without full page refresh.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_views.py`
  - **Files:** `src/apps/telemetry/views.py`, `src/apps/telemetry/urls.py`, `templates/dashboard/partials/monitor.html`, `templates/dashboard/partials/monitor_kpis.html`, `templates/dashboard/partials/monitor_inbox.html`
  - **Scope:** Medium (5 files)

- [x] **Task 3.4: Unit Tests for Triage Services & Inbox Endpoints**
  - **Description:** Write unit tests for KPI aggregation, anomaly filtering, semantic search fallback, and HTMX inbox view rendering.
  - **Acceptance:** All service and inbox view tests pass.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_services.py Testing/unit/telemetry/test_views.py`
  - **Files:** `Testing/unit/telemetry/test_services.py`, `Testing/unit/telemetry/test_views.py`
  - **Scope:** Small (2 files)

### Checkpoint: Inbox & Triage
- [x] Inbox displays live KPI metrics, session groupings, and filters traces seamlessly via HTMX.

---

## Phase 4: The Trace Inspector (Context Visualisation)

- [ ] **Task 4.1: Develop Vanilla JS & CSS Waterfall Timeline Component**
  - **Description:** Build `static/css/monitor_waterfall.css` and `static/js/monitor_waterfall.js`. Render horizontal proportional timeline bars for spans (`Query`, `Retrieval`, `LLM`, `Tool`), with interactive duration badges and expand/collapse details.
  - **Acceptance:** Timelines render correctly without third-party JS libraries; span clicking toggles input/output details.
  - **Verify:** Manual browser inspection and CSS/JS lint check.
  - **Files:** `static/css/monitor_waterfall.css`, `static/js/monitor_waterfall.js`
  - **Scope:** Small (2 files)

- [ ] **Task 4.2: Build Trace Inspector HTMX View & Waterfall Template**
  - **Description:** Create `templates/dashboard/partials/monitor_inspector.html` and view endpoint `GET /projects/<store_id>/telemetry/traces/<trace_id>/`. Render the left pane containing execution summary, waterfall timeline, and syntax-highlighted tool call JSON.
  - **Acceptance:** Endpoint returns rendered inspector partial with serialized span data and tool payloads.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_views.py -k test_trace_inspector_view`
  - **Files:** `src/apps/telemetry/views.py`, `templates/dashboard/partials/monitor_inspector.html`
  - **Scope:** Small (2 files)

- [ ] **Task 4.3: Build Raw Context Reconstruction Component**
  - **Description:** In `monitor_inspector.html`, add a collapsible accordion displaying exact retrieved chunks: document name, chunk index, vector similarity score, and formatted text body.
  - **Acceptance:** Raw chunks display cleanly with visual score indicators; empty context states are handled gracefully.
  - **Verify:** Check trace inspector view with mock traces having retrieved chunks.
  - **Files:** `templates/dashboard/partials/monitor_inspector.html`
  - **Scope:** Small (1 file)

- [ ] **Task 4.4: Wire Drilldown & "Back to Inbox" Navigation**
  - **Description:** Connect row click in `monitor_inbox.html` via `hx-get` to load the two-pane drilldown container, and wire the "Back to Inbox" button to restore the inbox table with active filters intact.
  - **Acceptance:** Clicking any trace transitions smoothly to the drilldown view; clicking "Back to Inbox" returns to the list view.
  - **Verify:** Browser walkthrough of navigation flow.
  - **Files:** `templates/dashboard/partials/monitor.html`, `templates/dashboard/partials/monitor_inbox.html`
  - **Scope:** Small (2 files)

### Checkpoint: Trace Inspector
- [ ] Users can drill down into any trace, inspect the visual waterfall timeline, review tool arguments, and see raw context chunks.

---

## Phase 5: The Annotation Engine (Open & Axial Coding Interface)

- [ ] **Task 5.1: Build Annotation Engine Template (`monitor_annotation.html`)**
  - **Description:** Create the right pane of the drilldown view with a span-level failure turn dropdown, open coding notes textarea, axial tag multi-select badges, and an inline "+ Add Tag" button.
  - **Acceptance:** Form populates existing annotations if previously saved; displays active axial tags for the project.
  - **Verify:** Check rendered drilldown view with and without existing annotations.
  - **Files:** `templates/dashboard/partials/monitor_annotation.html`
  - **Scope:** Small (1 file)

- [ ] **Task 5.2: Implement Annotation Submission HTMX Endpoint**
  - **Description:** Implement `POST /projects/<store_id>/telemetry/traces/<trace_id>/annotate/` in `src/apps/telemetry/views.py`. Creates or updates `TraceAnnotation` and returns a success badge update via HTMX.
  - **Acceptance:** Annotations are persisted to the database; UI updates without a full page refresh.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_views.py -k test_save_annotation`
  - **Files:** `src/apps/telemetry/views.py`, `templates/dashboard/partials/monitor_annotation.html`
  - **Scope:** Small (2 files)

- [ ] **Task 5.3: Implement Dynamic Axial Taxonomy Manager Endpoint**
  - **Description:** Implement `POST /projects/<store_id>/telemetry/taxonomy/create/` to allow engineers to add new project-scoped axial failure tags dynamically from the UI.
  - **Acceptance:** New tag is saved to `AxialTaxonomyTag` and immediately selected in the multi-select dropdown.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_views.py -k test_create_taxonomy_tag`
  - **Files:** `src/apps/telemetry/views.py`, `templates/dashboard/partials/monitor_annotation.html`
  - **Scope:** Small (2 files)

- [ ] **Task 5.4: Unit Tests for Annotation & Taxonomy Management**
  - **Description:** Write unit tests for annotation create/update, span-level validation, multi-tenant project isolation, and dynamic taxonomy creation.
  - **Acceptance:** All annotation and taxonomy tests pass.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_views.py`
  - **Files:** `Testing/unit/telemetry/test_views.py`
  - **Scope:** Small (1 file)

### Checkpoint: Annotation Engine
- [ ] Engineers can attach span-level failure points, record open coding descriptions, and select or create axial failure tags seamlessly via HTMX.

---

## Phase 6: End-to-End Integration, Regression & Polish

- [ ] **Task 6.1: End-to-End Integration Test Suite**
  - **Description:** Write end-to-end integration test simulating a multi-turn chat interaction, verifying trace log generation, inbox filtering, waterfall visualization payload, and annotation persistence.
  - **Acceptance:** End-to-end test passes without failures.
  - **Verify:** `python manage.py test Testing/unit/telemetry/`
  - **Files:** `Testing/unit/telemetry/test_e2e.py`
  - **Scope:** Small (1 file)

- [ ] **Task 6.2: Validate Edge Cases & Error Boundaries**
  - **Description:** Test oversized tool outputs (> 100 KB), aborted SSE client streams, empty retrieved contexts, and unhandled tool exceptions to verify graceful fallback and correct status flags.
  - **Acceptance:** System handles all edge cases without unhandled exceptions or data corruption.
  - **Verify:** `python manage.py test Testing/unit/telemetry/test_instrumentation.py`
  - **Files:** `Testing/unit/telemetry/test_instrumentation.py`
  - **Scope:** Small (1 file)

- [ ] **Task 6.3: UI/UX Theme Polish & Final Regression Run**
  - **Description:** Verify responsive split-view behavior on desktop and mobile, test dark and light mode styling in Pico.css, and execute the full test suite to guarantee zero regressions.
  - **Acceptance:** All tests pass across the entire workspace; UI operates cleanly.
  - **Verify:** `python manage.py test`
  - **Files:** `templates/dashboard/partials/monitor.html`, `static/css/monitor_waterfall.css`
  - **Scope:** Small (2 files)

### Final Checkpoint: Complete
- [ ] Full task list completed, all acceptance criteria satisfied, zero regressions.
