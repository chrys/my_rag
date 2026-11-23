# REST API & Governance Domain (`src/apps/api`)

## Scope & Responsibilities
- Centralizes DRF router registration (`api_urls.py`), programmatic `APIKey` authentication and `APIUsage` auditing (`models.py`), role-based access control permissions (`permissions.py`), and health/connectivity endpoints (`api_views.py`).

## Domain Invariants
- **Mandatory OpenAPI Documentation Sync:** Whenever any API endpoint, URL route, request/response serializer, query parameter, authentication method, or status code is added or modified across `src/apps/api/`, `src/apps/chat/`, `src/apps/documents/`, `src/apps/projects/`, or `src/apps/evaluate/`, you MUST immediately update both `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` in the same task.
- **API Key Scoping & Security:** Programmatic keys use the `rag_key_` prefix generated via `APIKey.generate_key()`. A project-scoped `APIKey` (`APIKey.project` set) must only authorize requests targeting that specific project; never allow cross-project access with a project-scoped token.
- **RBAC Enforcement:** Use `IsAdminUserOnly` and `IsAdminOrProjectReadOnly` in `permissions.py` to restrict destructive or administrative API mutations to staff and superuser accounts while preserving scoped read/query access.
- **Dotted Filename Route Ordering:** In `api_urls.py`, the explicit `re_path` for `documents/(?P<document_id>[^/]+\.[^/]+)$` must always precede `include(router.urls)` so DRF format-suffix splitting does not corrupt document filenames containing dots.
- **Health Check Protection:** `ping_view` (`/api/ping/`) and `health_view` (`/api/health/`) validate `settings.HEALTH_CHECK_KEY` before returning system and database diagnostics.

## Service & Module Interfaces
- `models.py`: `APIKey` (user and optional project foreign keys, `rag_key_` token generator, active flag, `last_used_at`) and `APIUsage` (endpoint, HTTP method, status code, latency, IP, user agent).
- `permissions.py`: `IsAdminUserOnly` and `IsAdminOrProjectReadOnly`.
- `api_urls.py`: Unified DRF `DefaultRouter` registering `projects`, `prompts`, `documents`, `messages`, `datasets`, `results`, `runs`, `keys`, and `usage`.
- `api_views.py`: `APIKeyViewSet`, `APIUsageViewSet`, `ping_view`, and `health_view`.

## Verification Commands
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/api -q --tb=short
```
