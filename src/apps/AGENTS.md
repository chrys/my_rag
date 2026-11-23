# Backend Architecture & Shared Django Patterns

## Architectural Boundaries
- **Dual Surface Architecture:** HTML dashboard and HTMX endpoints live under `/rag/`; REST API endpoints live under `/api/` (and legacy `/rag/api/`).
- **Thin Views & Fat Services:** Keep function-based views (`views.py`) and DRF ViewSets (`api_views.py`) focused on request parsing, permission verification, and response rendering. Delegate business logic, LLM orchestration, external API calls, and vector indexing to domain service modules (`services.py`, `eval_services.py`, `llm_router.py`).
- **Source of Truth:** Django ORM models are the authoritative source of truth for projects, documents, prompts, evaluations, and telemetry. Preserve legacy fallbacks to local JSON storage (`src/local_project_storage.py`, `src/prompt_storage.py`) where present unless explicitly tasked with removing migration-era compatibility.

## Shared Conventions
- **Views & HTMX:** Use function-based views decorated with explicit HTTP method constraints (`@require_http_methods`) and authentication guards (`@login_required`) for dashboard routes. Return HTML partials from `templates/dashboard/partials/` or `templates/partials/` for HTMX swap targets. Never introduce frontend JS frameworks or hardcode URLs; use `reverse()` and Django URL template tags.
- **ORM & Query Efficiency:** Use Django ORM exclusively rather than raw SQL (except inside dedicated `psycopg2` vector-table inspection helpers). Prevent N+1 queries using `select_related` and `prefetch_related`.
- **Multi-Tenant Ownership & Isolation:** Always scope project, document, chat, evaluation, and telemetry queries to the authenticated user or allow staff/superuser override. Never expose records across tenant boundaries.
- **Optional Dependencies:** Wrap heavy or optional external integrations (such as `src.google_file_search`) with `LazyModuleProxy` from `src/optional_dependencies.py` so core Django commands and unit tests load cleanly without optional C-extensions.
- **Error Handling:** Catch operational and external provider exceptions at service and view boundaries, log context via module-level `logging.getLogger(__name__)`, and return structured JSON errors for API routes or user-friendly HTMX error partials for dashboard views.

## Verification Commands
```bash
.venv/bin/python manage.py check -v 0
.venv/bin/python manage.py makemigrations --check --dry-run -v 0
```

## Domain App Routing
- **Project Configuration & Root URLs:** [my_rag_project/AGENTS.md](./my_rag_project/AGENTS.md)
- **Projects & Storage Backends:** [projects/AGENTS.md](./projects/AGENTS.md)
- **Documents, Sources & Indexing:** [documents/AGENTS.md](./documents/AGENTS.md)
- **Chat, Prompts & LLM Routing:** [chat/AGENTS.md](./chat/AGENTS.md)
- **Evaluation & Benchmarking:** [evaluate/AGENTS.md](./evaluate/AGENTS.md)
- **REST API, Auth Keys & Swagger:** [api/AGENTS.md](./api/AGENTS.md)
- **Telemetry & Trace Monitoring:** [telemetry/AGENTS.md](./telemetry/AGENTS.md)
- **Gemini Decisions API Gates:** [decisions/AGENTS.md](./decisions/AGENTS.md)
