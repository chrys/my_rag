# Implementation Plan: Post-Retrieval Reranking Pipeline (`Task 2`)

## Overview
Deliver a per-project toggleable Post-Retrieval Reranking stage for PostgreSQL RAG projects (`storage_type="postgres"`, including Website projects) that widens initial retrieval (`rerank_initial_top_k=15`), scores candidate chunks directly against the clean raw user query in a single batched pass, drops noise below `rerank_min_score` (with guaranteed top-1 fallback), and passes up to `rerank_top_n` chunks into pre-synthesis Corrective RAG (`2.5 CRAG`) and answer synthesis. Default inference uses the zero-output-token Gemini Decisions API (`gemini-decision-1`), paired with a `litellm` JSON judge fallback powered by `project.llm_model`.

## Architecture Decisions
- **Strict PostgreSQL Lock (`storage_type == "postgres"`):** Mirrors Task 1 Hybrid Search guardrails across model/Admin coercion (`enable_reranking=False`), DRF HTTP `400` validation, and hidden UI controls.
- **Non-Mutating Reranker & `BaseNodePostprocessor` (`src/apps/decisions/reranker.py`):** `rerank_chunks()` and `ProjectRerankPostprocessor(BaseNodePostprocessor)` construct new `NodeWithScore` copies with clamped `rerank_score` (`0.0–4.0`) on `node.score` and `original_vector_score` + `rerank_score` in copied `node.metadata`. Inputs with `<= 1` node skip provider calls (`SKIPPED`); partial responses assign `0.0` to omitted indices; zero valid scores/errors/8s timeouts fail open (`FAIL_OPEN`) to `nodes[:rerank_top_n]`.
- **LiteLLM Fallback Extensions (`src/apps/chat/llm_router.py`):** Extend `_build_completion_kwargs()` and `generate_llm_response()` with optional `timeout: float = 60.0` and `response_format: Optional[Dict[str, Any]] = None` kwargs so the `litellm` reranker calls `project.llm_model` at `temperature=0.0`, `timeout=8.0`, JSON mode, and forced `disable_thinking=True` on local Gemma/DeepSeek/MLX models.
- **Unified Rerank Path & Pre-Synthesis CRAG (`src/apps/decisions/services.py`):** When `enable_reranking=True` (whether `enable_hybrid_search` is `False` or `True`), route retrieval through `retrieve_postgres_nodes()` → `ProjectRerankPostprocessor(query_str=raw_query)` → **2.5 CRAG** (with merged-pool reranking on rewrite before second sufficiency evaluation) → pinned `verified_corrections.md` → single `get_response_synthesizer()` synthesis. When both Hybrid Search and Reranking are `OFF`, `_build_query_engine()` remains untouched.
- **Unified Evaluation & Monitor Waterfall Parity:** Wire reranking into `retrieve_project_chunks()` (capped at `min(rerank_top_n, top_k)`), `build_project_config_snapshot()`, `evaluate_run_detail.html`, `RAGTraceLog.spans` (`span_type="RERANKING"`, `name="retrieval.rerank"`), `monitor_waterfall.css`, and `monitor_inspector.html`.

## Task List

### Phase 1: Foundation (Model, LLM Router & Reranker)
- [x] **Task 1:** Add Reranking fields, validation, and non-Postgres coercion to `Project` + migration + model tests.
- [x] **Task 2:** Add optional `timeout` and `response_format` kwargs to `src/apps/chat/llm_router.py` + unit tests.
- [x] **Task 3:** Implement `RerankConfig`, `rerank_chunks()`, and `ProjectRerankPostprocessor` in `src/apps/decisions/reranker.py` + unit tests.

### Checkpoint 1: Foundation
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects/ Testing/unit/chat/ Testing/unit/decisions/ -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass

### Phase 2: Query Pipeline, Evaluation & Monitor Waterfall
- [x] **Task 4:** Wire unified reranking retrieval, pre-synthesis CRAG merged-pool reranking, pinned `verified_corrections.md`, and `RERANKING` spans in `src/apps/decisions/services.py` + integration tests.
- [x] **Task 5:** Wire reranking parity and config snapshot into `src/apps/evaluate/unified_services.py` and `templates/dashboard/partials/evaluate_run_detail.html` + unit tests.
- [x] **Task 6:** Add `.type-reranking` / `.bar-reranking` CSS and render `s.name` + `s.details` in `templates/dashboard/partials/monitor_inspector.html` + unit tests.

### Checkpoint 2: Pipeline, Evaluation & Telemetry
- [x] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions/ Testing/unit/evaluate/ Testing/unit/telemetry/ -q --tb=short` passes
- [x] `.venv/bin/python manage.py check -v 0` passes

### Phase 3: UI, Admin, REST API & OpenAPI Sync
- [x] **Task 7:** Expose Reranking controls in `parameters.html`, `create_project_modal.html`, `src/apps/projects/views.py`, and `src/apps/projects/admin.py` + unit tests.
- [x] **Task 8:** Expose & validate Reranking fields in `src/apps/projects/serializers.py` and sync `Documentation/API/external_swagger.yaml` & `Documentation/API/swgger.yaml` + API tests.

### Phase 4: Full Verification Gate
- [x] **Task 9:** Run full unit, regression, OpenAPI YAML parse, Django check, and migration dry-run gates.

## Risks and Mitigations
| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| Added query latency from reranking + CRAG | Medium | Single-pass zero-output-token `gemini-decision-1`, `<=1` skip, pre-synthesis CRAG (saves wasted synthesis), 1,500-char chunk truncation, 8s timeout. |
| Pydantic v2 `BaseNodePostprocessor` attribute restrictions | Medium | Use `ConfigDict(arbitrary_types_allowed=True)` and `PrivateAttr` for `_client` and `_last_metadata`. |
| Partial `PATCH` bypassing cross-field `top_n <= initial_top_k` | Medium | Resolve omitted fields against `self.instance` in `_RerankingValidationMixin.validate()`. |
| Malformed JSON or thinking tokens from local LiteLLM models | Medium | Force `disable_thinking=True` on local models, use `response_format={"type": "json_object"}` + regex extraction, fail open on 0 valid scores. |
