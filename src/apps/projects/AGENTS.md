# Projects Domain (`src/apps/projects`)

## Scope & Responsibilities
- Manages `Project` and `SystemPrompt` lifecycles, project-level RAG/LLM parameter configuration, remote PostgreSQL connectivity checks, and workspace dashboard views.
- Coordinates with legacy local project storage (`src/local_project_storage.py`) and Google File Search store creation/deletion (`src/google_file_search.py`).

## Domain Invariants
- **Identifier Separation (`project_id` vs `external_store_id`):** Always use `Project.project_id` as the canonical identifier in URLs, HTMX attributes, frontend templates, and internal lookups. Never use Django database primary keys in routes unless explicitly supporting backward-compatible API lookup.
- **Google Store ID Isolation:** `Project.external_store_id` holds the remote Google File Search resource name (which contains slashes, e.g., `fileSearchStores/...`) and must only be passed to `src/google_file_search.py` client calls—never place `external_store_id` in URL paths.
- **Active Storage Types:** Valid `storage_type` values are `local`, `google`, and `postgres`. Treat any references to `rag` as legacy terminology from earlier migrations.
- **Immutable Post-Index Parameters:** `document_parsing` and `embedding_model` on `Project` are locked once the project has indexed documents or connected external sources (`Project.has_indexed_sources()`).
- **Access Control:** Use `_user_can_access_project(project, user)` and `get_combined_stores(request)` to enforce owner-scoped visibility with staff/superuser override.

## Service & Module Interfaces
- `models.py`: `Project` (stores backend type, retrieval mode `hybrid`/`vector_only`, chunking defaults, `llm_model`, `disable_thinking`, and prompt flags) and `SystemPrompt` (OneToOne project prompt storage).
- `db_utils.py`: `test_postgres_connection()` verifies remote PostgreSQL reachability using `settings.REMOTE_POSTGRES_CONFIG` before creating or querying `postgres` projects.
- `views.py`: Dashboard workspace tabs (`sources`, `chat`, `prompt`, `parameters`, `evaluate`, `monitor`, `api_keys`) and project CRUD endpoints.
- `api_views.py`: `ProjectViewSet` and `SystemPromptViewSet` supporting custom lookup by `pk`, `project_id`, or `external_store_id`.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/projects -q --tb=short
```
