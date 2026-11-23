# Telemetry & Monitor Domain (`src/apps/telemetry`)

## Scope & Responsibilities
- Captures end-to-end RAG execution traces (`RAGTraceLog`), hierarchical execution spans, retrieved chunk snapshots, open-coding span annotations (`TraceAnnotation`), and project-scoped failure taxonomies (`AxialTaxonomyTag`).
- Powers the Monitor dashboard inbox, KPI cards, anomaly triage filters, waterfall trace drilldown, and dual-mode semantic query search.

## Domain Invariants
- **Non-Blocking Trace Persistence:** Instrumentation attached to web chat SSE streams and REST chat endpoints (`instrumentation/dispatcher.py`, `buffer.py`) must flush asynchronously in the background with under 5ms overhead and truncate oversized payloads (>100 KB) without ever crashing or blocking user responses.
- **Dual-Mode Semantic Search:** Vector similarity search over `RAGTraceLog.query_embedding` in `TelemetryQueryService` must support both native PostgreSQL `pgvector` cosine distance and SQLite fallback (`icontains` text filter plus NumPy cosine similarity) so all telemetry features pass under `DJANGO_ENV=testing`.
- **Default Axial Taxonomy Seeding:** Every project maintains five default axial failure tags (`hallucinated_tool_arg`, `ignored_system_prompt`, `retrieval_miss`, `infinite_loop_max_turns`, `context_truncation`) seeded automatically via migration/post-creation hooks.
- **Waterfall Span Hierarchy:** `LlamaIndexTraceSpanHandler` and `LlamaIndexTraceEventHandler` capture parent-child span trees (`AGENT_STEP`, `QUERY`, `RETRIEVAL`, `SYNTHESIS`, `LLM`, `TOOL_CALL`) with millisecond durations and exception tracebacks stored in `RAGTraceLog.spans`.

## Service & Module Interfaces
- `models.py`: `RAGTraceLog` (UUID primary key, `trace_id`, `session_id`, 768-dim `query_embedding`, token counters, `latency_ms`, JSON `spans` and `retrieved_chunks`), `AxialTaxonomyTag`, and `TraceAnnotation`.
- `instrumentation/`: `span_handler.py`, `event_handler.py`, `buffer.py`, and `dispatcher.py` for hooking LlamaIndex callbacks and persisting traces asynchronously.
- `services.py`: `TelemetryQueryService` (`get_kpi_metrics`, `filter_traces` with `max_turns`, `exceptions`, and `high_tokens` anomaly presets, session grouping, and semantic search).
- `views.py`: HTMX views for monitor KPIs, trace inbox filtering, trace drilldown waterfall, span inspector, and annotation tagging.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/telemetry -q --tb=short
```
