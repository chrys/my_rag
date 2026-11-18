# Spec: In-House RAG Trace Data Model & Instrumentation (Sep 2)

---

## 1. Objective

### Problem Statement & Background Context
The platform currently handles RAG queries across local, PostgreSQL, and Google File Search backends, persisting high-level conversation turns in [`ChatMessage`](file:///Users/chrys/Projects/my_rag/src/apps/chat/models.py#L10) and user ratings in [`ChatFeedback`](file:///Users/chrys/Projects/my_rag/src/apps/chat/models.py#L94). However, the internal execution pipeline of a RAG query (retrieval step, reranking, source chunk retrieval with similarity scores, prompt synthesis, tool calling, and LLM generation) is currently opaque.

When a query produces a suboptimal or hallucinated response, developers and evaluators cannot inspect intermediate steps without reading debug server logs. Furthermore, the upcoming evaluation subsystem ([`Documentation/Project/Evaluation.md`](file:///Users/chrys/Projects/my_rag/Documentation/Project/Evaluation.md)) requires fine-grained access to retrieved context nodes, prompt templates, and latency breakdowns to calculate metrics like Faithfulness, Context Recall, and Answer Relevancy.

This specification establishes **Solution 2: Custom Django Trace Models with Native LlamaIndex Instrumentation Dispatcher**. It provides an in-house, zero-external-dependency tracing framework that captures end-to-end execution trees (Traces & Spans) directly into PostgreSQL, preserving data sovereignty, enabling in-dashboard trace inspection, and introducing negligible ($< 5\text{ ms}$) overhead to user chat requests.

### Target Users & Use Cases
- **RAG Engineer / Developer:** Inspects slow, hallucinated, or failed queries to isolate whether the bottleneck is retrieval (e.g., poor vector similarity, missing chunks), tool execution, or LLM reasoning (e.g., prompt drift, high generation latency).
- **Prompt Engineer:** Compares LLM reasoning performance and token usage across prompt iterations using deterministic prompt hashes in a visual Trace Explorer.
- **Evaluation Subsystem:** Automatically extracts retrieved context chunks, prompts, and tokens from recorded traces to power automated evaluations without re-running queries.
- **Project Administrator / Auditor:** Audits query performance, token consumption, tool executions, and model latency per project over time.

### Core Span Taxonomy & Requirements
The tracing engine must capture the following four primary span categories in a structured hierarchy:

1. **The Root Span:**
   - **Scope:** Wraps the entire lifecycle of a request from user input arrival to final response delivery.
   - **Captured Data:** Initial user input query, total execution latency (`start_time`, `end_time`, `latency_ms`), session/user context, and the **final output state** (`COMPLETED`, `ESCALATED`, `ABORTED`, `FAILED`).
2. **Reasoning Spans:**
   - **Scope:** Tracks the exact interaction with the LLM (e.g., prompt assembly, system instructions, and completion generation).
   - **Captured Data:** Model identifier, temperature/generation hyperparameters, prompt text, response completion, token counts (`prompt_tokens`, `completion_tokens`, `total_tokens`), and a **prompt hash** (a deterministic SHA-256 hash of the exact system prompt, instructions, and prompt template used) to track performance drift across prompt versions.
3. **Tool Execution Spans:**
   - **Scope:** Records tool and function calls invoked by the pipeline or agent (e.g., external search, calculator, custom database query tools).
   - **Captured Data:** Tool/function name, exact payload passed to the tool (`inputs`), deterministic result returned by application code (`outputs`), execution status, and execution duration.
4. **Retrieval Spans:**
   - **Scope:** Logs vector, keyword, or hybrid search operations against the underlying knowledge store (PostgreSQL PGVector, Google File Search, or local index).
   - **Captured Data:** Search query string executed against the vector database, search parameters (top-k, similarity cutoff), and raw chunks returned (node IDs, text chunks, document identifiers, and similarity/distance scores).

### High-Level Goals
1. **Relational Trace Data Model:** Define structured Django models (`QueryTrace` and `TraceSpan`) in PostgreSQL linked to `Project`, `User`, and `ChatMessage`.
2. **Native LlamaIndex Dispatcher Integration:** Subclass LlamaIndex's `llama_index.core.instrumentation.span_handler.BaseSpanHandler` and `BaseEventHandler` to automatically capture `ROOT`, `REASONING`, `TOOL`, and `RETRIEVAL` spans.
3. **Parent-Child Span Hierarchy:** Support nested spans with parent span pointers, execution order, start/end timestamps, duration in milliseconds, inputs, outputs, and token counts.
4. **Deterministic Prompt Version Tracking:** Implement prompt hashing (`prompt_hash`) to correlate reasoning spans with specific prompt revisions.
5. **Zero-Overhead Asynchronous/Deferred Persistence:** Decouple trace recording from the HTTP request cycle using non-blocking execution or `transaction.on_commit` hooks so user response latency is unaffected.
6. **Dedicated Trace Explorer Dashboard:** Provide a full-featured visual inspection UI featuring master-detail split screens, waterfall timeline graphs, prompt version comparisons, and raw chunk/JSON inspectors.

### Out of Scope (Non-Goals)
- Inline, synchronous LLM-as-a-judge metric evaluation inside the user query cycle (metrics evaluation runs asynchronously via the evaluation subsystem).
- Third-party SaaS tracing lock-in (e.g., Confident AI, Langfuse Cloud, Datadog APM).
- Distributed cross-service tracing (e.g., Jaeger/Zipkin over gRPC); this implementation focuses on in-process Django/LlamaIndex execution.

---

## 2. Tech Stack

- **Backend Framework:** Django 5 / 6 + Django REST Framework (DRF)
- **Database:** PostgreSQL (production) / SQLite (in-memory for unit testing)
- **RAG Engine & Instrumentation:** LlamaIndex Core (`llama_index.core.instrumentation`), `llama_index.core.instrumentation.span_handler`, `llama_index.core.instrumentation.event_handler`
- **LLM & Embedding:** Google GenAI (`gemini-3.5-flash-lite`, `gemini-embedding-001`), LiteLLM proxy
- **Serialization & Async:** Python `hashlib`, `dataclasses`, `uuid`, Django `JSONField`, `transaction.on_commit`
- **Frontend / Inspection:** HTMX, Bootstrap 5, Vanilla CSS, Django Templates

---

## 3. Commands

```bash
# Environment setup
source .venv/bin/activate
pip install -r requirements.txt

# Run migrations after model creation
python manage.py makemigrations chat
python manage.py migrate

# Local server execution
python manage.py runserver

# Unit test execution
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat/test_tracing_models.py -v
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat/test_span_handler.py -v
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat/test_trace_views.py -v
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/chat -v

# Regression test execution
DJANGO_ENV=testing .venv/bin/pytest Testing/regression -v

# Run all test suites
DJANGO_ENV=testing .venv/bin/pytest Testing/unit -v
```

---

## 4. Project Structure

```
my_rag/
├── src/
│   ├── apps/
│   │   ├── chat/
│   │   │   ├── models.py             → Added QueryTrace & TraceSpan models
│   │   │   ├── admin.py              → Admin inline display for Traces & Spans
│   │   │   ├── tracing/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── constants.py      → SpanType & OutputState choices
│   │   │   │   ├── utils.py          → Prompt hasher & payload sanitizers
│   │   │   │   ├── handler.py        → LlamaIndex custom SpanHandler & collector
│   │   │   │   ├── manager.py        → Thread-safe trace context manager & async saver
│   │   │   │   └── serializers.py    → Trace/Span serialization helpers
│   │   │   ├── views.py              → Chat query execution + Trace Explorer UI views
│   │   │   └── urls.py               → Trace Explorer & HTMX partial routes
│   │   └── api/
│   │       ├── serializers.py        → DRF serializers for QueryTrace & TraceSpan
│   │       └── views.py              → Read-only ViewSet for QueryTrace inspection
├── templates/
│   ├── chat/
│   │   └── trace_explorer.html       → Trace Explorer main page (master-detail layout)
│   └── partials/
│       ├── trace_list_partial.html   → HTMX table rows for filtered query traces
│       ├── trace_waterfall_partial.html → HTMX waterfall timeline graph for selected trace
│       └── trace_span_detail_modal.html → Slide-out offcanvas/modal for raw chunk & JSON payload
├── Testing/
│   └── unit/
│       └── chat/
│           ├── test_tracing_models.py → Tests for QueryTrace & TraceSpan ORM & CASCADE
│           ├── test_span_handler.py   → Tests for Root, Reasoning, Tool, Retrieval spans
│           ├── test_trace_manager.py  → Tests for async persistence & prompt hashing
│           └── test_trace_views.py    → Tests for Trace Explorer UI endpoints & permissions
└── Design/
    └── Sep-26/
        └── Sep2/
            └── sep2-specs.md          → This specification document
```

---

## 5. Data Models & Architecture

### Database Schema

```
┌─────────────────────────────────────────────────────────────┐
│                        QueryTrace                           │
├─────────────────────────────────────────────────────────────┤
│ id (UUID, PK)                                               │
│ project_id (FK -> Project)                                  │
│ user_id (FK -> User, nullable)                              │
│ chat_message_id (FK -> ChatMessage, nullable)               │
│ session_id (CharField)                                      │
│ query_text (TextField)                                      │
│ response_text (TextField)                                   │
│ output_state ("COMPLETED", "ESCALATED", "ABORTED", "FAILED")│
│ prompt_hash (CharField, indexed: SHA-256 of system prompt)  │
│ latency_ms (PositiveIntegerField)                           │
│ total_tokens (PositiveIntegerField, nullable)               │
│ prompt_tokens (PositiveIntegerField, nullable)              │
│ completion_tokens (PositiveIntegerField, nullable)         │
│ error_message (TextField, blank)                            │
│ metadata (JSONField)                                        │
│ created_at (DateTimeField)                                  │
└──────────────────────────────┬──────────────────────────────┘
                               │ 1
                               │
                               │ *
┌──────────────────────────────┴──────────────────────────────┐
│                        TraceSpan                            │
├─────────────────────────────────────────────────────────────┤
│ id (UUID, PK)                                               │
│ trace_id (FK -> QueryTrace, CASCADE)                        │
│ span_id (CharField: internal uuid string)                  │
│ parent_span_id (CharField, nullable)                        │
│ span_type ("ROOT", "REASONING", "TOOL", "RETRIEVAL", etc.) │
│ name (CharField)                                            │
│ order (PositiveIntegerField: execution sequence)            │
│ start_time (DateTimeField)                                  │
│ end_time (DateTimeField)                                    │
│ latency_ms (PositiveIntegerField)                           │
│ prompt_hash (CharField, blank: for REASONING spans)          │
│ output_state (CharField, blank: for ROOT spans)              │
│ tool_name (CharField, blank: for TOOL spans)                 │
│ inputs (JSONField: payload/arguments/query)                 │
│ outputs (JSONField: result/completion/response)             │
│ source_nodes (JSONField: raw chunks, IDs, scores)          │
│ error (TextField, blank)                                    │
└─────────────────────────────────────────────────────────────┘
```

### Span Type Taxonomy & Payload Contract

| Span Type | Typical Trigger | Key Captured Fields in `inputs` / `outputs` / `source_nodes` |
| :--- | :--- | :--- |
| **`ROOT`** | Request entry $\to$ final HTTP response | `inputs`: User query<br>`outputs`: Final generated text<br>`output_state`: `COMPLETED`, `ESCALATED`, `ABORTED`, `FAILED` |
| **`REASONING`** | LLM generation / chat calls | `prompt_hash`: SHA-256 of system prompt + instructions<br>`inputs`: Full prompt messages, model params (temperature, max_tokens)<br>`outputs`: Raw LLM text, token breakdown (`prompt_tokens`, `completion_tokens`) |
| **`TOOL`** | Tool/Function invocations | `tool_name`: Name of invoked tool/function<br>`inputs`: Exact JSON payload/arguments passed to tool<br>`outputs`: Deterministic result returned by tool execution |
| **`RETRIEVAL`** | Vector/keyword retriever calls | `inputs`: Query string, top-k, similarity cutoff<br>`source_nodes`: List of dicts `[{"node_id": "...", "text": "...", "score": 0.88, "metadata": {...}}]` |

### Prompt Hash Utility
A deterministic helper to compute prompt fingerprints across runs:

```python
import hashlib
import json
from typing import Any


def compute_prompt_hash(system_prompt: str, instructions: str = "", extra_params: dict[str, Any] | None = None) -> str:
    """Compute a deterministic SHA-256 hex digest for prompt version correlation."""
    payload = {
        "system_prompt": (system_prompt or "").strip(),
        "instructions": (instructions or "").strip(),
        "extra_params": extra_params or {},
    }
    serialized = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
```

### Trace Span Handler Pattern

```python
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from llama_index.core.instrumentation.span_handler import BaseSpanHandler


class DjangoTraceSpanHandler(BaseSpanHandler[dict]):
    """Captures LlamaIndex execution spans and organizes them hierarchically."""

    def __init__(self, trace_id: uuid.UUID):
        super().__init__()
        self.trace_id = trace_id
        self.spans: list[dict] = []
        self._order_counter = 0

    def new_span(
        self,
        id_: str,
        bound_args: Any,
        instance: Optional[Any] = None,
        parent_span_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Optional[dict]:
        span_type = self._classify_span_type(id_, instance, kwargs)
        span_data = {
            "span_id": id_,
            "parent_span_id": parent_span_id,
            "span_type": span_type,
            "name": kwargs.get("name", id_),
            "start_time": datetime.now(timezone.utc),
            "inputs": self._sanitize_payload(bound_args),
            "order": self._order_counter,
        }
        self._order_counter += 1
        return span_data

    def prepare_to_exit_span(
        self,
        id_: str,
        bound_args: Any,
        instance: Optional[Any] = None,
        result: Optional[Any] = None,
        **kwargs: Any,
    ) -> Optional[dict]:
        span_data = self.open_spans.get(id_)
        if span_data:
            span_data["end_time"] = datetime.now(timezone.utc)
            span_data["latency_ms"] = int(
                (span_data["end_time"] - span_data["start_time"]).total_seconds() * 1000
            )
            span_data["outputs"] = self._sanitize_payload(result)
            
            # Extract specific fields based on span type
            if span_data["span_type"] == "RETRIEVAL":
                span_data["source_nodes"] = self._extract_source_nodes(result)
            elif span_data["span_type"] == "REASONING":
                span_data["prompt_hash"] = self._extract_prompt_hash(bound_args, instance)
            elif span_data["span_type"] == "TOOL":
                span_data["tool_name"] = kwargs.get("tool_name") or id_

            self.spans.append(span_data)
        return span_data
```

---

## 6. Trace Explorer Screen Requirements (UI/UX)

The **Trace Explorer** is a dedicated project-level observability view (`/rag/projects/<project_id>/traces/`) allowing developers and prompt engineers to visually navigate execution trees, diagnose failed/escalated queries, inspect retrieved chunks, and compare performance between prompt revisions.

### 6.1 Layout Architecture (Master-Detail Split View)
The screen uses a responsive split layout with a fixed or adjustable divider:
- **Header & Metric Summary Strip:** Top-level KPIs summarizing the filtered view:
  - Total Traces recorded in period.
  - Average End-to-End Latency.
  - Error/Escalation Rate (`%`).
  - Active Prompt Versions (`prompt_hash` count).
- **Left Panel (Master: Trace Log Table):** 
  - Paginated list of traces sorted chronologically (`-created_at`).
  - Search and filter controls.
  - Clicking any trace row highlights it and triggers an HTMX swap into the right panel (`hx-get="/rag/traces/<trace_id>/waterfall/" hx-target="#trace-detail-panel"`).
- **Right Panel (Detail: Interactive Execution Waterfall & Span Tree):**
  - Displays the selected trace's full execution graph, timing waterfall bars, and collapsible span inspector cards.

### 6.2 Filter & Search Capabilities
The filter bar above the trace list provides real-time HTMX filtering (`hx-trigger="change, keyup delay:300ms"`):
1. **Prompt Hash Filter:** Dropdown list of distinct prompt hashes used within the project, allowing immediate filtering to compare `Prompt Hash #a8f3b2` vs `Prompt Hash #c19e44`.
2. **Output State Filter:** Quick buttons or dropdown for `ALL`, `COMPLETED` (green), `ESCALATED` (amber), `ABORTED` (gray), and `FAILED` (red).
3. **Latency Threshold:** Dropdown or number input (e.g., `All`, `> 1,000 ms`, `> 3,000 ms`, `> 5,000 ms`) to isolate performance regressions.
4. **Text Search:** Substring search over `query_text` and `response_text`.
5. **Date Range:** Filter by presets (`Last 24 Hours`, `Last 7 Days`, `All Time`).

### 6.3 Trace Log Table (Left Panel Specifications)
Each row in the trace table displays:
- **Status Indicator:** Color-coded pill reflecting `output_state` (`COMPLETED`, `ESCALATED`, `FAILED`).
- **Query Preview:** Truncated text of the initial user query (first 60 characters with tooltip for full text).
- **Prompt Hash Badge:** Truncated 7-character badge (e.g. `#a8f3b2`) linked to prompt filtering.
- **Latency & Tokens:** Total duration formatted (e.g. `1.42s`) and total token count (e.g. `342 toks`).
- **Timestamp:** Relative time (e.g. `2 mins ago`) with absolute datetime on hover.

### 6.4 Waterfall Timeline & Span Execution Tree (Right Panel Specifications)
When a trace is selected, the right panel renders the visual timeline graph:

1. **Root Span Bar (100% baseline width):**
   - Displays overall duration, start/end timestamps, and user ID / session ID.
2. **Nested Child Spans (Indented with proportional Gantt/Waterfall bars):**
   - Each child span's width and horizontal offset are calculated proportionally:
     $$\text{offset} = \frac{\text{span.start} - \text{root.start}}{\text{root.duration}} \times 100\%$$
     $$\text{width} = \max\left(\frac{\text{span.duration}}{\text{root.duration}} \times 100\%, 3\%\right)$$
   - **Visual Color Coding by Span Type:**
     - **`RETRIEVAL` (Blue):** Shows vector store name, search query, number of chunks pulled, and average similarity score.
     - **`TOOL` (Orange):** Shows tool name, execution status, and duration.
     - **`REASONING` (Green):** Shows LLM model name (`gemini-3.5-flash-lite`), prompt hash badge, latency, and prompt/completion token distribution.
3. **Interactive Expansion & Detail Inspector:**
   - Clicking any span bar or accordion header reveals an inline detail card with tabs:
     - **Formatted View:** Clean formatted view of inputs, outputs, or chunks.
     - **Retrieved Chunks View (for Retrieval Spans):** Render each chunk in a collapsible card showing Document Title, Chunk Index, Similarity Score badge (e.g. `0.89`), and full text snippet with copy-to-clipboard button.
     - **Prompt & Reasoning View (for Reasoning Spans):** Displays the exact system prompt used, conversation history, rendered model response, and token breakdown (`Prompt: 210 | Completion: 132 | Total: 342`).
     - **Raw JSON View:** Prettified JSON containing complete `inputs`, `outputs`, and `metadata` for programmatic inspection.

---

## 7. Code Style & Standards

- **Formatting & Syntax:** PEP 8 compliance, 4-space indentation, double quotes `""` for strings, f-strings for string interpolation.
- **Type Annotations:** Explicit type hints on all function and method signatures.
- **Robust Exception Handling:** Tracing must be **fail-silent** relative to the user query; if trace serialization or database writes fail, log a warning and return the LLM response to the user without raising an unhandled exception.
- **Payload Sanitization:** Truncate or omit raw binary embeddings from JSON storage to conserve database memory while retaining node text, similarity scores, and metadata.
- **HTML & HTMX Patterns:** Use semantic HTML5 elements, Bootstrap 5 utility classes, and standard HTMX out-of-band swaps or target replacements for dynamic updates.

---

## 8. Testing Strategy

### Unit Tests (`Testing/unit/chat/`)
1. **Model Integrity & Relationships (`test_tracing_models.py`):**
   - Verify `QueryTrace` creation with valid ForeignKeys to `Project` and `User`.
   - Verify cascading deletion: deleting a `Project` or `QueryTrace` deletes associated `TraceSpan` records.
   - Verify indexing on `prompt_hash`, `(project, -created_at)`, and `session_id`.
2. **Span Type Verification (`test_span_handler.py`):**
   - **Root Span:** Assert capture of initial user query, total latency, and `output_state` (`COMPLETED`, `ESCALATED`, `ABORTED`).
   - **Reasoning Span:** Assert capture of prompt text, generated response, token usage, and correct deterministic `prompt_hash`.
   - **Tool Execution Span:** Mock a tool call; assert that exact input arguments and deterministic output return values are captured.
   - **Retrieval Span:** Mock vector retrieval; assert that executed search query, node IDs, text chunks, and similarity scores are stored in `source_nodes`.
3. **Fail-Safe & Performance (`test_trace_manager.py`):**
   - Simulate database write failure during trace save; assert that the chat query returns cleanly to the user.
   - Measure trace capture latency; assert total tracing overhead is $< 10\text{ ms}$.
4. **Trace Explorer UI & HTMX Endpoints (`test_trace_views.py`):**
   - Test `GET /rag/projects/<project_id>/traces/` returns 200 with trace list for authorized user.
   - Test permission isolation: unauthorized user receives 403 when accessing another user's project traces.
   - Test HTMX filtering by `prompt_hash`, `output_state`, and `min_latency`.
   - Test HTMX waterfall endpoint `/rag/traces/<trace_id>/waterfall/` returns span timeline HTML partial.

### Regression Coverage (`Testing/regression/`)
- Ensure adding tracing does not disrupt existing chat streaming or non-streaming responses across `local`, `google`, and `postgres` backends.

---

## 9. Boundaries & Safety Rules

### Always Do
- Scope trace queries strictly to the authenticated user and project (`_user_can_access_project`).
- Use `transaction.on_commit` or background worker tasks to persist traces after the chat response is finalized.
- Include database indexes on `trace_id`, `prompt_hash`, `(project, -created_at)`, and `span_type` for high-throughput querying.
- Truncate excessively large input payloads ($> 50\text{KB}$) before storing in `JSONField` to prevent database bloat.
- Paginate the Trace Log table (default 25 records per page) to prevent slow queries on projects with thousands of traces.

### Ask First
- Changing the schema of existing `ChatMessage` or `ChatFeedback` tables.
- Introducing external message broker queues (e.g., Redis, Celery) for trace ingestion.
- Modifying LlamaIndex global settings across non-chat modules.

### Never Do
- Never block or crash the chat response cycle if a trace logging step fails.
- Never store raw unhashed API keys, passwords, or authentication bearer tokens in `inputs` or `metadata`.
- Never execute synchronous LLM-as-a-judge evaluation calls inside the user query path.
