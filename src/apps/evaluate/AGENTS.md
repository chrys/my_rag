# Evaluation Domain (`src/apps/evaluate`)

## Scope & Responsibilities
- Owns RAG retrieval and generation quality benchmarking across three workflows: synthetic QA retrieval recall, automated Ragas evaluation runs (`EvaluationDataset`, `EvaluationRun`, `EvaluationResultMetrics`), manual side-by-side human evaluation (`ManualEvaluationRun`, `ManualEvaluationItem`), and local LLM benchmarking (`LocalLLMEvaluationRun`, `LocalLLMResultMetric`).

## Domain Invariants
- **LlamaIndex Global Settings Override:** Always configure LlamaIndex `Settings.embed_model` and `Settings.llm` explicitly with Google GenAI / Gemini or the project's configured provider inside evaluation services so LlamaIndex never defaults to OpenAI credentials.
- **CSV Upload & Parsing Hygiene:** Support UTF-8 with BOM (`utf-8-sig`), handle both standard QA columns (`question`, `ground_truth`, optional `category`) and table-mode imports cleanly, and validate non-empty rows before creating `EvaluationDataset` items.
- **Non-Blocking Background Execution:** Long-running synthetic QA generation, Ragas metric calculations, and local Ollama LLM benchmark suites execute in background threads (`threading.Thread`) while updating database run states (`PENDING`, `RUNNING`, `SUCCESS`, `FAILED`) and in-memory progress trackers (`QA_GEN_STATUS`) polled by HTMX partials.
- **Safe Vector Store Inspection:** When fetching document nodes directly from PostgreSQL for synthetic question generation, resolve candidate table names via `get_safe_table_name` from `src/apps/documents/services.py` and always close `psycopg2` connections in a `finally` block.

## Service & Module Interfaces
- `models.py`: `EvaluationDataset`, `EvaluationRun`, `EvaluationResultMetrics`, `ManualEvaluationRun`, `ManualEvaluationItem`, `LocalLLMEvaluationRun`, `LocalLLMResultMetric`.
- `eval_services.py`: `SyntheticQAEvaluator`, Ragas evaluation runner, CSV dataset parser, manual evaluation execution helpers, and local LLM evaluation orchestration.
- `views.py`, `admin_views.py`, `api_views.py`: HTMX progress polling views, scorecard dashboards, manual QA workspaces, and DRF ViewSets (`EvaluationDatasetViewSet`, `EvaluationRunViewSet`, `EvaluationResultMetricsViewSet`).

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/evaluate -q --tb=short
```
