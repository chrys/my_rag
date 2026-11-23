# Decisions Domain (`src/apps/decisions`)

## Scope & Responsibilities
- Integrates the Google Gemini Decisions API (`gemini-decision-1` via `v1beta/decisions`) for structured closed-set evaluations (`noul`, `choice`, `score`) with zero output tokens.
- Manages per-project toggles, calibrated thresholds, and taxonomy enums via `ProjectDecisionConfig`.
- Powers Postgres (`pgvector`) ingestion tagging/filtering (2.1, 2.2) and chat orchestration gates (2.3, 2.4, 2.5, 2.6, 2.7).

## Domain Invariants
- **Postgres Backend Scope:** Apply Decisions API gates strictly to `postgres` storage projects (`project.storage_type == "postgres"` or `store_id.startswith(("postgres_", "rag_"))`). Never alter `google` or `local` project behavior.
- **Fail-Open Client Degradation:** `DecisionsAPIClient` must try `google-genai` SDK `client.decisions.create` first with `httpx` REST `v1beta/decisions` fallback, and return empty/error `DecisionResult` gracefully without crashing chat or ingestion when `GOOGLE_API_KEY` is missing or upstream calls fail.
- **Dynamic Single-Pass Batching:** Combine enabled pre-retrieval checks (2.7, 2.4, 2.3) into one batched Decisions call and combine initial ingestion checks (2.1, 2.2) into one call while respecting `ProjectDecisionConfig.is_enabled` (master switch) and individual capability toggles/thresholds.
- **Admin-Only Toggle Control:** Restrict mutating `ProjectDecisionConfig` (`is_enabled`, capability toggles, thresholds, taxonomy JSON) strictly to `is_staff` / `is_superuser` users across Django Admin, Dashboard Parameters, and `/api/projects/<id>/decisions-config/`.
- **Safe Fallbacks:** Retain the highest-scoring chunk if all chunks fail the `2.2` density threshold (`chunk_quality_threshold`), fall back to unfiltered `PGVectorStore` search if `2.3` metadata filters yield zero chunks, and run strict-grounding regeneration or safe abstention on `2.6` verification failure.

## Service & Module Interfaces
- `models.py`: `ProjectDecisionConfig` and enterprise default taxonomy mappings.
- `client.py`: `DecisionsAPIClient`, `DecisionAnswer`, and `DecisionResult`.
- `services.py`: Functions for 2.1–2.7, `run_pre_retrieval_decisions_gate`, and `execute_postgres_rag_with_decisions`.
- `serializers.py`: `ProjectDecisionConfigSerializer` exposed via `/api/projects/<id>/decisions-config/`.
- `admin.py`: Registers `ProjectDecisionConfigAdmin` on both `admin.site` and `custom_admin_site`.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/decisions -q --tb=short
```
