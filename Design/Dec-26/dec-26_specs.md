# Task 1 Monitor (DONE)
- Highlight the tab that is used, currently the Integration tab remains highlighted
- prd task 1 
- prd task 2 


# Task 2 API changes (DONE)

Opened Feedback Triage (Thumbs-Down Triage Queue) and Verified Corrections (Submit Direct Correction, Active Corrections Table, Rollback Correction) endpoints to **Project Owners** with strict per-project ownership isolation, while preserving global access for staff/superusers.

## 1. RBAC & Ownership Isolation
- **`IsAdminOrProjectOwner`** ([`src/apps/api/permissions.py`](file:///Users/chrys/Projects/my_rag/src/apps/api/permissions.py)):
  - Grants authenticated users access at the view level (`has_permission`) and enforces object-level access (`has_object_permission`) to staff/superusers or explicit project owners (`project.user_id is not None and project.user_id == user.id`).
  - Denies unassigned (`project.user_id is None`) and other users' projects for non-admins.
- **`_assert_project_owner_or_admin(user, project)`** ([`src/apps/evaluate/api_views.py`](file:///Users/chrys/Projects/my_rag/src/apps/evaluate/api_views.py)):
  - Shared helper enforcing administrator privileges or `project.user_id == user.id` (raises DRF `PermissionDenied` -> HTTP `403`), rejecting unassigned projects for non-admins.

## 2. Thumbs-Down Triage Queue (`/rag/api/eval-triage/`)
- **`FeedbackTriageViewSet`** ([`src/apps/evaluate/api_views.py`](file:///Users/chrys/Projects/my_rag/src/apps/evaluate/api_views.py)):
  - Switched `permission_classes` from `[IsAdminUserOnly]` to `[IsAdminOrProjectOwner]`.
  - `get_queryset()` scopes non-admin queries with `.filter(project__user=self.request.user)` (supporting optional `?project_id=...`).
  - `perform_create()` and `perform_update()` enforce `_assert_project_owner_or_admin()` on the target `project`.
  - Project owners have full access to `GET` queue items, `POST /rag/api/eval-triage/{id}/approve/` (`201`), and `POST /rag/api/eval-triage/{id}/dismiss/` (`200`) for their own projects, and receive `403`/`404` on other users' or unassigned projects.

## 3. Verified Corrections (`/rag/api/eval-corrections/`)
- **`VerifiedCorrectionViewSet`** ([`src/apps/evaluate/api_views.py`](file:///Users/chrys/Projects/my_rag/src/apps/evaluate/api_views.py)):
  - Switched `permission_classes` from `[IsAdminUserOnly]` to `[IsAdminOrProjectOwner]`.
  - **Active Corrections Table (`GET /rag/api/eval-corrections/`):**
    - `get_queryset()` uses `select_related("project", "approved_by")`, scopes non-admins to `project__user=self.request.user`, filters by optional `?project_id=...`, and adds optional `?is_active=true|1|false|0` filtering.
  - **Submit Direct Correction (`POST /rag/api/eval-corrections/`):**
    - `create()` resolves `project` via `_resolve_project()` (supports both string `project_id` and numeric primary key) and enforces `_assert_project_owner_or_admin(request.user, project)` before calling `approve_and_ingest_correction()`.
  - **Rollback Correction (`POST /rag/api/eval-corrections/{id}/rollback/`):**
    - Uses `self.get_object()` (object-level ownership check via `IsAdminOrProjectOwner`) and calls `rollback_verified_correction()` to deactivate the correction (`is_active=False`, `rolled_back_at` timestamp).
  - **Update & Bulk Endpoints:**
    - Added `perform_update()` ownership verification and updated `bulk_export` / `bulk_import` actions to enforce `_assert_project_owner_or_admin()`.
- **`VerifiedCorrectionSerializer`** ([`src/apps/evaluate/serializers.py`](file:///Users/chrys/Projects/my_rag/src/apps/evaluate/serializers.py)):
  - Added read-only `approved_by_username` (`source="approved_by.username"`, `default=None`).

## 4. OpenAPI Documentation Sync
- Updated both [`Documentation/API/external_swagger.yaml`](file:///Users/chrys/Projects/my_rag/Documentation/API/external_swagger.yaml) and [`Documentation/API/swgger.yaml`](file:///Users/chrys/Projects/my_rag/Documentation/API/swgger.yaml):
  - Documented project-owner + administrator permissions and `403` responses across `/eval-triage/`, `/eval-triage/{id}/approve/`, `/eval-triage/{id}/dismiss/`, `/eval-corrections/`, and `/eval-corrections/{id}/rollback/`.
  - Added `is_active` query parameter documentation to `GET /eval-corrections/`.
  - Updated `VerifiedCorrection` schema with `triage`, `feedback`, `approved_by`, `approved_by_username`, and `rolled_back_at`.

## 5. Verification & Tests
- [`Testing/unit/api/test_rbac_permissions.py`](file:///Users/chrys/Projects/my_rag/Testing/unit/api/test_rbac_permissions.py): Added `TestIsAdminOrProjectOwner` unit tests (unauthenticated `False`, owned project allowed, cross-tenant and unassigned projects denied).
- [`Testing/unit/evaluate/test_unified_api.py`](file:///Users/chrys/Projects/my_rag/Testing/unit/evaluate/test_unified_api.py): Added `test_project_owner_full_access_and_isolation_on_eval_triage` and `test_project_owner_full_access_and_isolation_on_eval_corrections` (covering unauthenticated `403`, owner-scoped list, `?is_active=true`, cross-tenant/unassigned isolation, direct `POST` creation with `approved_by_username`, and `rollback`).
- Verified full suite (`DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` → `822 passed`), OpenAPI YAML parsing, and `.venv/bin/python manage.py check -v 0`.

# Task 3

- Added support for an optional top-level `customer_profile` field (string XML/text or JSON object) on `POST /rag/api/chat/`.
- External integrations (such as VasBot) can send client/booking data separately from `query`, allowing the assistant to use it for answer generation and pass **2.6 Groundedness** checks without keeping XML inside the user query or surfacing it as a document citation.
- Updated both OpenAPI specs ([`Documentation/API/external_swagger.yaml`](file:///Users/chrys/Projects/my_rag/Documentation/API/external_swagger.yaml) and [`Documentation/API/swgger.yaml`](file:///Users/chrys/Projects/my_rag/Documentation/API/swgger.yaml)) to document `customer_profile` on `ChatQueryRequest`.