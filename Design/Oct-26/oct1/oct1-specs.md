# Spec: Production Telemetry & Evaluation Monitor Dashboard (Oct 1)

---

## 1. Objective

### 1.1 Problem Statement & Context
The current RAG platform executes multi-turn conversations and document retrieval across multiple backends (Local, PostgreSQL, Google File Search). While conversational message text is stored in [`ChatMessage`](file:///Users/chrys/Projects/my_rag/src/apps/chat/models.py#L10) and ratings in [`ChatFeedback`](file:///Users/chrys/Projects/my_rag/src/apps/chat/models.py#L94), the internal multi-step execution loop—model reasoning, query reformulation, vector retrieval node scores, tool invocation payloads, token expenditure, and error states—is not captured. 

When a query fails, hallucinates, or times out, developers cannot diagnose the failure without manually inspecting server stdout/stderr logs. Furthermore, the **`5. Monitor`** tab in the project workspace is currently an empty placeholder card.

### 1.2 Target Users & Primary Use Cases
* **RAG & ML Engineers:** Triage execution failures (tool exceptions, infinite turn loops, token ceiling breaches), inspect intermediate model reasoning, and compare model inputs against raw retrieved context chunks.
* **Evaluation & Annotation Engineers:** Perform Open and Axial qualitative coding directly on production traces, pinpointing the exact first-failure turn and labeling failure modes (e.g., `hallucinated_tool_arg`, `retrieval_miss`).
* **System Auditors:** Monitor project health via aggregate KPI metrics (Error rate, P95 latency, average token burn).

### 1.3 High-Level Goals
1. **Zero-Overhead In-House Telemetry:** Capture multi-turn execution traces without third-party SaaS dependencies or external telemetry vendor lock-in.
2. **Native LlamaIndex Instrumentation:** Use LlamaIndex's native `llama_index.core.instrumentation` dispatcher to intercept spans (`AGENT_STEP`, `QUERY`, `RETRIEVAL`, `SYNTHESIS`, `LLM`, `TOOL_CALL`) across both SSE web chat and external REST APIs.
3. **Optimized Relational & Vector Persistence:** Store traces in PostgreSQL with `JSONB` for deep span/chunk queries and `pgvector` for semantic query triage, with graceful SQLite fallback for local development.
4. **Interactive Monitor Dashboard:** Transform `/rag/projects/<store_id>/monitor/` into an **Inbox Table View with Drilldown**:
   * Top-level KPI summary cards.
   * Triage inbox with anomaly filters, session grouping, and semantic query search.
   * Two-pane drilldown view: Left pane is a Vanilla JS & CSS interactive Waterfall Trace Inspector; Right pane is the Annotation Engine for Open & Axial coding.

---

## 2. Tech Stack

* **Backend:** Python 3.11+, Django 5+, Django REST Framework (DRF)
* **Database & Search:** PostgreSQL 15+ with `pgvector` extension (production); SQLite with fallback text/in-memory cosine search (local dev/tests)
* **RAG Orchestration & Telemetry:** `llama-index-core` (`llama_index.core.instrumentation.span_handler`, `llama_index.core.instrumentation.event_handler`)
* **Frontend:** Django Templates, HTMX, Pico.css, Vanilla JavaScript & CSS for the interactive waterfall timeline (zero Node.js or npm build dependencies)
* **Testing:** `pytest`, `pytest-django`, Django Test Client

---

## 3. Commands

```bash
# Activate virtual environment
source .venv/bin/activate

# Apply telemetry database migrations
python manage.py makemigrations telemetry
python manage.py migrate

# Run local development server
python manage.py runserver

# Run telemetry unit tests
python manage.py test Testing/unit/telemetry/ -v 2
# Or with pytest
DJANGO_ENV=testing pytest Testing/unit/telemetry/ -v

# Run full project regression test suite
DJANGO_ENV=testing pytest Testing/unit -v
```

---

## 4. Project Structure

```
my_rag/
├── src/
│   └── apps/
│       ├── telemetry/                    → Dedicated Telemetry application
│       │   ├── __init__.py
│       │   ├── apps.py                   → TelemetryConfig
│       │   ├── models.py                 → RAGTraceLog, TraceAnnotation, AxialTaxonomyTag
│       │   ├── admin.py                  → Django Admin registration
│       │   ├── instrumentation/
│       │   │   ├── __init__.py
│       │   │   ├── dispatcher.py         → LlamaIndex instrumentation hook & dispatcher setup
│       │   │   ├── span_handler.py       → Custom BaseSpanHandler for hierarchical spans
│       │   │   ├── event_handler.py      → Custom BaseEventHandler for discrete payloads
│       │   │   └── buffer.py             → Non-blocking asynchronous trace buffer & writer
│       │   ├── services.py               → Filtering, KPI calculation, pgvector semantic search
│       │   ├── views.py                  → HTMX partial endpoints for Inbox, Inspector & Annotations
│       │   └── urls.py                   → Telemetry URL routing
│       └── projects/
│           └── views.py                  → Updated project_monitor_view delegating to telemetry
├── templates/
│   └── dashboard/
│       └── partials/
│           ├── monitor.html              → Main monitor container (loads inbox or drilldown via HTMX)
│           ├── monitor_kpis.html         → Top-level KPI metric cards
│           ├── monitor_inbox.html        → Filter bar, session groups & trace table
│           ├── monitor_inspector.html    → Left pane: Waterfall timeline & context viewer
│           └── monitor_annotation.html   → Right pane: Span-level tagging & axial taxonomy form
├── static/
│   ├── css/
│   │   └── monitor_waterfall.css         → Lightweight styling for waterfall bars & payload viewer
│   └── js/
│       └── monitor_waterfall.js          → Client-side interactivity for span expansion & timing tooltips
├── Testing/
│   └── unit/
│       └── telemetry/
│           ├── __init__.py
│           ├── test_models.py            → ORM tests for RAGTraceLog, TraceAnnotation, AxialTaxonomyTag
│           ├── test_instrumentation.py   → Tests for span handler, event handler, and async worker
│           ├── test_services.py          → Tests for KPI aggregation, filters, and pgvector fallback
│           └── test_views.py             → Tests for HTMX partial views, permissions, and CRUD
└── Design/
    └── Oct-26/
        └── oct1/
            └── oct1-specs.md             → This specification document
```

---

## 5. Detailed Architecture & Functional Specifications

### 5.1 Telemetry Stack & Ingestion Pipeline

```
 [User Chat Query / REST API Request]
                │
                ▼
      [LlamaIndex Pipeline]
                │ (Instrumented via native Dispatcher)
  ┌─────────────┴────────────────┐
  │                              │
  ▼                              ▼
[Custom BaseSpanHandler]   [Custom BaseEventHandler]
(Hierarchical timing:      (Payloads: prompts, reasoning,
 Query, Retrieval, LLM,     nodes, tool args/returns,
 Tool Calls)                token counts, exceptions)
  │                              │
  └─────────────┬────────────────┘
                ▼
    [Async Persistence Worker] (Non-blocking background thread)
                │
                ▼
  [PostgreSQL: rag_trace_logs] (JSONB spans + pgvector embedding)
```

#### 5.1.1 Target Pathways
* **Web Chat (`chat_stream_view`):** Captures live SSE streaming conversations, maintaining parent `session_id` and recording per-turn execution details upon completion of streaming.
* **External REST API (`chat_api_view`):** Captures programmatic API queries, attributing traces to the calling `APIKey` and `Project`.

#### 5.1.2 LlamaIndex Native Instrumentation Hook
* **Unified Dispatcher (`llama_index.core.instrumentation.get_dispatcher`):** Intercepts execution lifecycle without monkey-patching core LlamaIndex abstractions.
* **Span Handler:** Subclasses `BaseSpanHandler` to track span hierarchy:
  * `span_id`, `parent_span_id`, `span_type` (`QUERY`, `RETRIEVAL`, `SYNTHESIS`, `LLM`, `TOOL_CALL`), `start_time`, `end_time`, `duration_ms`, `status`.
* **Event Handler:** Subclasses `BaseEventHandler` to capture payload data:
  * Context nodes retrieved (chunk ID, document name, text excerpt, similarity score).
  * Tool execution details (tool name, serialized input arguments, output payload, exception stack traces).
  * Token expenditure (prompt tokens, completion tokens, total tokens).

#### 5.1.3 Non-Blocking Asynchronous Persistence
* Traces are collected in a thread-local execution context.
* On query completion, the completed trace bundle is pushed to an asynchronous task / background worker thread.
* User response streaming latency is unaffected ($< 5\text{ ms}$ overhead to queue the trace).

---

### 5.2 Relational Database Schemas

#### 5.2.1 `RAGTraceLog` Model (`rag_trace_logs`)
| Column | Type | Constraints / Description |
| :--- | :--- | :--- |
| `id` | `UUIDField` | Primary Key, `default=uuid.uuid4`. |
| `project` | `ForeignKey(Project)` | On delete CASCADE, indexed. |
| `session_id` | `CharField(100)` | Session key for multi-turn grouping, indexed. |
| `trace_id` | `CharField(100)` | Unique trace execution identifier, indexed. |
| `user_query` | `TextField` | Original user prompt. |
| `query_embedding` | `VectorField(768/3072)` / `JSONField` | `pgvector` embedding for semantic search; JSON fallback on SQLite. |
| `response_text` | `TextField` | Assistant generated final response. |
| `status` | `CharField(20)` | `SUCCESS`, `ERROR`, `MAX_TURNS_EXCEEDED`, `TIMED_OUT`. |
| `turn_count` | `IntegerField` | Number of agent turns executed (default 1). |
| `total_tokens` | `IntegerField` | Total tokens consumed. |
| `prompt_tokens` | `IntegerField` | Prompt/input tokens. |
| `completion_tokens`| `IntegerField` | Generated completion tokens. |
| `latency_ms` | `IntegerField` | End-to-end execution time in milliseconds. |
| `error_details` | `TextField` | Exception traceback and error string (blank if success). |
| `spans` | `JSONField` | Hierarchical JSON tree of spans for waterfall visualization. |
| `retrieved_chunks` | `JSONField` | Array of retrieved context chunks with text, source, and scores. |
| `created_at` | `DateTimeField` | Auto now add, indexed. |

* **Indexes:**
  * B-tree index on `(project, -created_at)`
  * B-tree index on `(session_id, created_at)`
  * B-tree index on `(status)`
  * GIN index on `spans` (`jsonb_path_ops`) in PostgreSQL
  * HNSW vector index on `query_embedding` (cosine distance) in PostgreSQL

#### 5.2.2 `TraceAnnotation` Model (`trace_annotations`)
| Column | Type | Constraints / Description |
| :--- | :--- | :--- |
| `id` | `UUIDField` | Primary Key, `default=uuid.uuid4`. |
| `trace` | `ForeignKey(RAGTraceLog)` | On delete CASCADE, related_name=`annotations`. |
| `span_id` | `CharField(100)` | Specific turn or span annotated (first-failure point). |
| `reviewer` | `ForeignKey(User)` | User who recorded the annotation (null=True). |
| `open_coding_notes` | `TextField` | Plain-language description of the failure mechanism. |
| `axial_tags` | `JSONField` | Array of selected failure mode tag strings. |
| `created_at` | `DateTimeField` | Auto now add. |
| `updated_at` | `DateTimeField` | Auto now. |

#### 5.2.3 `AxialTaxonomyTag` Model (`axial_taxonomy_tags`)
| Column | Type | Constraints / Description |
| :--- | :--- | :--- |
| `id` | `UUIDField` | Primary Key, `default=uuid.uuid4`. |
| `project` | `ForeignKey(Project)` | Project scope (allows per-project customization). |
| `name` | `CharField(100)` | Machine tag name (e.g. `hallucinated_tool_arg`). |
| `label` | `CharField(150)` | Human-readable label (e.g. "Hallucinated Tool Argument"). |
| `description` | `TextField` | Explanation of the failure condition. |
| `is_default` | `BooleanField` | True for seeded tags, False for user-added tags. |
| `created_at` | `DateTimeField` | Auto now add. |

* **Default Seed Tags:**
  * `hallucinated_tool_arg`: Model fabricated an argument or passed invalid types.
  * `ignored_system_prompt`: Model violated explicit system instructions or constraints.
  * `retrieval_miss`: Retrieval failed to find relevant context chunks present in the database.
  * `infinite_loop_max_turns`: Agent repeatedly invoked tools until hitting turn limits.
  * `context_truncation`: Relevant context was dropped due to token window limits.

---

### 5.3 The Dashboard: Inbox & Triage View

The main container in `templates/dashboard/partials/monitor.html` renders:
1. **Top KPI Summary Bar:**
   * **Total Traces:** Cumulative query volume in the selected timeframe.
   * **Anomaly / Error Rate (%):** Proportion of traces where `status != 'SUCCESS'`.
   * **P95 Latency:** 95th-percentile response time.
   * **Avg Tokens per Turn:** Mean token consumption across reasoning and generation.
2. **Filter & Search Bar:**
   * **Anomaly Toggles:** Quick filters for `Errors Only`, `Max Turns Exceeded`, and `High Token Count (> Threshold)`.
   * **Semantic Search Input:** Natural language search bar that vectorizes the search query and performs cosine distance filtering (`query_embedding <=> query_vec < threshold`) to find semantically similar past queries.
   * **Status & Date Range Pickers:** Filter by status and date bounds.
3. **Session & Trace Table:**
   * Chronological list with expandable session grouping (`session_id`).
   * Columns: Timestamp, Session ID, User Query Preview, Turn Count, Latency, Status Badge, Token Count, Actions.
   * Clicking a trace row triggers an HTMX `hx-get` that replaces the table with the **Two-Pane Drilldown View**.

---

### 5.4 The Trace Inspector (Context Visualisation)

Occupies the left pane of the drilldown view:
* **Waterfall Span Timeline:**
  * Visual horizontal bar chart built with Vanilla JS & CSS.
  * Color-coded span types:
    * 🟣 Query Root
    * 🔵 Retrieval / Vector Search
    * 🟢 LLM Reasoning & Generation
    * 🟠 Tool Execution & Output
  * Clicking any span displays its execution duration, start/end timestamps, and input/output payload.
* **Raw Context Reconstruction:**
  * Collapsible accordion displaying all retrieved chunks injected into the prompt.
  * Shows document filename, chunk index, vector similarity score, and complete chunk text.
* **Payload Syntax Highlighting:**
  * Monospaced, highlighted formatting for JSON tool call inputs and outputs.
  * Immediate visual cues for argument schema errors or null return values.

---

### 5.5 The Annotation Engine (Open & Axial Coding)

Occupies the right pane of the drilldown view:
* **Span-Level Failure Anchor:** Dropdown or click-to-select interface to associate the annotation with a specific span/turn (the exact "first-failure" point in the loop).
* **Open Coding Textarea:** Multi-line text field for qualitative explanation of the failure mechanism.
* **Axial Coding Multi-Select:**
  * Badges for active axial failure tags.
  * Inline "+ Add New Tag" button that opens an input to define a new failure mode on the fly, immediately persisted to `AxialTaxonomyTag`.
* **Save / Update Annotation Button:** Asynchronously submits the annotation via HTMX without full-page refresh, marking the trace as "Annotated" in the Inbox.
* **"Back to Inbox" Navigation:** Top navigation button to return directly to the filtered inbox table.

---

## 6. Code Style & Concrete Conventions

### 6.1 Coding Standards
* Python code follows PEP 8, formatted cleanly with type hints (`typing.Optional`, `typing.List`, `typing.Dict`, `typing.Any`).
* Django ORM calls use `select_related` and `prefetch_related` on foreign keys to prevent N+1 queries.
* Defensive programming: Telemetry recording failures must **never** raise unhandled exceptions into the user chat flow; errors must be logged cleanly and swallowed.

### 6.2 Example Implementation Snippets

#### 6.2.1 Custom LlamaIndex Span Handler
```python
from typing import Any, Optional
from llama_index.core.instrumentation.span_handler import BaseSpanHandler
from llama_index.core.instrumentation.span import SimpleSpan
import time
import uuid

class LlamaIndexTraceSpanHandler(BaseSpanHandler[SimpleSpan]):
    """Captures hierarchical execution spans for RAG telemetry."""

    def __init__(self) -> None:
        super().__init__()
        self.spans: list[dict[str, Any]] = []

    def new_span(
        self,
        id_: str,
        bound_args: Any,
        instance: Optional[Any] = None,
        parent_span_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Optional[SimpleSpan]:
        span = SimpleSpan(
            id_=id_,
            parent_id=parent_span_id,
            start_time=time.time(),
        )
        return span

    def prepare_to_exit_span(
        self,
        id_: str,
        bound_args: Any,
        instance: Optional[Any] = None,
        result: Optional[Any] = None,
        **kwargs: Any,
    ) -> Optional[SimpleSpan]:
        span = self.open_spans.get(id_)
        if span:
            span.end_time = time.time()
            duration_ms = int((span.end_time - span.start_time) * 1000)
            self.spans.append({
                "span_id": span.id_,
                "parent_id": span.parent_id,
                "duration_ms": duration_ms,
                "status": "SUCCESS" if not kwargs.get("exception") else "ERROR",
            })
        return span
```

#### 6.2.2 Relational Model Definition
```python
import uuid
from django.db import models
from src.apps.projects.models import Project

class RAGTraceLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="traces")
    session_id = models.CharField(max_length=100, db_index=True)
    trace_id = models.CharField(max_length=100, unique=True, db_index=True)
    user_query = models.TextField()
    response_text = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, default="SUCCESS", db_index=True)
    turn_count = models.IntegerField(default=1)
    total_tokens = models.IntegerField(default=0)
    latency_ms = models.IntegerField(default=0)
    error_details = models.TextField(blank=True, default="")
    spans = models.JSONField(default=list, blank=True)
    retrieved_chunks = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "-created_at"]),
            models.Index(fields=["session_id", "created_at"]),
        ]
```

---

## 7. Testing Strategy

### 7.1 Test Organization
* **Unit Tests (`Testing/unit/telemetry/`):**
  * `test_models.py`: Validates model creation, default values, cascading deletion, and JSON field serialization.
  * `test_instrumentation.py`: Tests `LlamaIndexTraceSpanHandler` and event listeners under mock query execution, ensuring span hierarchy and duration calculation are exact.
  * `test_services.py`: Tests KPI calculation math, anomaly filter predicates, and semantic search (including SQLite fallback logic).
  * `test_views.py`: Tests all HTMX partial endpoints (`GET` inbox, `GET` trace detail, `POST` annotation, `POST` axial tag creation), checking permissions and status codes.
* **Integration Tests:**
  * End-to-end chat flow: Submitting a query via `chat_stream_view` results in a fully persisted `RAGTraceLog` with spans.

### 7.2 Edge Cases to Validate
1. **Oversized Payloads:** Queries generating large outputs or tool responses (> 500 KB) must be safely sanitized without breaking JSON serialization.
2. **Abrupt Streaming Disconnection:** Client aborting SSE connection mid-stream must still persist partial spans and record `TIMED_OUT` or `ABORTED` status.
3. **Database Unavailable:** Failure to connect to PostgreSQL during trace persistence must log a warning and not crash the user's active chat session.
4. **Empty Context Retrieval:** Queries that return zero vector nodes must record an empty `retrieved_chunks` list without throwing null pointer exceptions.

---

## 8. Boundaries

### 8.1 Always Do
* Run test suites before and after making schema changes (`python manage.py test Testing/unit/telemetry/`).
* Scope all trace queries and annotations strictly to `request.project` for multi-tenant isolation.
* Wrap all asynchronous trace logging in defensive try/except blocks so telemetric recording failures never disrupt user chat inference.
* Ensure UI conforms to the existing Pico.css theme and responsive breakpoints (desktop split-view, mobile stacked layout).

### 8.2 Ask First
* Altering existing core models in `src/apps/chat/models.py` or `src/apps/projects/models.py`.
* Introducing any external third-party telemetry package or cloud service dependency.
* Modifying production database indexes or connection pooling parameters.

### 8.3 Never Do
* Never block or slow down user-facing streaming responses to perform synchronous trace serialization or database writes.
* Never commit secrets, API keys, or raw user authentication credentials into trace payloads.
* Never hardcode PostgreSQL-specific SQL syntax without providing a SQLite fallback for local developer workstations and CI tests.

---

## 9. Success Criteria

- [ ] **Data Ingestion:** Executing a query in Web Chat or via REST API automatically generates an asynchronous `RAGTraceLog` entry containing spans, tokens, latency, and retrieved chunks.
- [ ] **KPI Bar:** The Monitor dashboard renders 4 responsive KPI cards displaying accurate aggregate metrics for the active project.
- [ ] **Inbox Triage:** Anomaly quick-filters (`Errors`, `Max Turns`, `High Tokens`) and semantic search filter the trace table accurately.
- [ ] **Trace Inspector:** Clicking a trace opens the split-view with an interactive, colored Waterfall Span timeline and collapsible raw context chunk viewer.
- [ ] **Annotation Engine:** Engineers can select a failure turn, write open coding notes, select/create axial failure tags, and save annotations via HTMX without page reloads.
- [ ] **Test Coverage:** All unit tests in `Testing/unit/telemetry/` pass cleanly in both SQLite and PostgreSQL test environments.
