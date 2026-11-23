# Core Project Configuration (`src/apps/my_rag_project`)

## Scope & Responsibilities
- Owns Django settings packages (`settings/base.py`, `settings/development.py`, `settings/testing.py`, `settings/production.py`), root URL dispatch (`urls.py`), WSGI/ASGI entrypoints, and custom admin portal views (`admin.py`).

## Architectural Invariants
- **Environment Dispatch:** `settings/__init__.py` dynamically loads the active configuration module based on `DJANGO_ENV` (`development` default, `testing` for in-memory/test SQLite and disabled Sentry, `production` for live deployment).
- **Protobuf & Python Compatibility:** `settings/base.py` enforces pure-Python Protobuf execution and typing polyfills before loading third-party packages; never remove or reorder the top-of-file environment overrides.
- **Root URL Prefixes:** All web dashboard, authentication, and custom admin routes mount under `/rag/`. Direct `/` redirects to `/rag/`. Custom error handlers (`handler403`, `handler404`, `handler500`) return JSON error payloads.
- **Admin Surfaces:** Both standard Django Admin (`/rag/admin/`) and custom admin workflows (`/rag/unfold/`) are wired through `custom_admin_site` and `CustomLoginView` in `admin.py`.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/admin Testing/unit/test_rag_auth_urls.py -q --tb=short
```
