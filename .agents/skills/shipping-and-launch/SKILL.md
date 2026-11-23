---
name: shipping-and-launch
description: Prepares production launches. Use when preparing to deploy to production. Use when you need a pre-launch checklist, when setting up monitoring, when planning a staged rollout, or when you need a rollback strategy.
---

# Shipping and Launch

## Overview

Ship with confidence. The goal is not just to deploy `my_rag` — it's to deploy safely, with telemetry and error monitoring in place, a rollback plan ready, and clear verification. Every release should be reversible, observable, and verified via `./deploy.sh --dry-run` before pushing to production.

## When to Use

- Deploying a feature to production via `./deploy.sh` and `myVPS3`
- Releasing a significant change to users
- Migrating Django schemas or PostgreSQL (`pgvector`) data
- Updating `live_configuration/` systemd/nginx settings
- Any deployment that carries risk (all of them)

## The Pre-Launch Checklist

### Code Quality

- [ ] All unit and regression tests pass: `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short`
- [ ] Django system check passes: `.venv/bin/python manage.py check -v 0`
- [ ] No ungenerated migrations: `.venv/bin/python manage.py makemigrations --check --dry-run -v 0`
- [ ] Deployment dry-run passes: `./deploy.sh --dry-run`
- [ ] Code reviewed against `code-review-and-quality`
- [ ] No leftover `print()` debugging statements in `src/` or `src/apps/` (use `logging.getLogger(__name__)`)
- [ ] Error handling covers external AI/DB/OAuth failure modes

### Security

- [ ] No secrets in code or git (API keys, OAuth client JSONs stay in `.env` and `git_ignore/`)
- [ ] Python dependencies reviewed across `requirements/requirements.txt`, `requirements/requirements-ai.txt`, and `requirements/requirements-prod.txt`
- [ ] Input validation and DRF serializer checks on all user-facing endpoints
- [ ] `@login_required`, `_user_can_access_project`, and RBAC (`IsAdminUserOnly`, `IsAdminOrProjectReadOnly`, project-scoped `APIKey`) verified
- [ ] `{% csrf_token %}` present on HTML forms; `SECRET_KEY` and `HEALTH_CHECK_KEY` configured in production `.env`
- [ ] `ALLOWED_HOSTS` and `CORS_ALLOWED_ORIGINS` locked down in `src/apps/my_rag_project/settings/production.py`

### Performance

- [ ] No N+1 ORM queries in critical paths (`select_related` / `prefetch_related`)
- [ ] Long-running sync/eval/telemetry tasks execute in background threads without blocking HTTP workers
- [ ] PostgreSQL (`pgvector`) indexes and connection timeouts configured properly
- [ ] Static assets collected cleanly via `manage.py collectstatic` / `WhiteNoise`
- [ ] No large unbounded querysets on dashboard or monitor inbox views

### Accessibility & Frontend

- [ ] Keyboard navigation and focus states work for modals in `templates/partials/` and `templates/dashboard/partials/`
- [ ] Form errors display cleanly via HTMX error containers
- [ ] Vanilla JS in `static/js/` produces zero browser console errors

### Infrastructure

- [ ] Production environment variables (`DJANGO_ENV=production`, `SECRET_KEY`, `HEALTH_CHECK_KEY`, DB credentials, provider keys) verified
- [ ] Django migrations ready to apply cleanly (`.venv/bin/python manage.py migrate`)
- [ ] Systemd services and nginx configs in `live_configuration/` (`rag-dashboard.service`, `rag-api-dashboard.service`, `fasolaki.com`) verified
- [ ] Gunicorn settings (`src/rag-api-gunicorn.conf.py`) and worker limits verified
- [ ] `logs/django.log` and Sentry/Bugsink reporting active (`DJANGO_ENV=production`)
- [ ] `/api/ping/` and `/api/health/` respond `200` with `HEALTH_CHECK_KEY`

### Documentation

- [ ] `README.md` updated with any new setup requirements
- [ ] `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` synced with all API changes
- [ ] Sprint changelog written under `Design/<Month-YY>/<Sprint>/`
- [ ] `Testing/regression/README.md` updated for any bug fixes

## Feature Flag Strategy

Ship risky features behind settings/environment flags to decouple deployment from release:

```python
import os
from django.conf import settings


def is_new_pipeline_enabled(user) -> bool:
    """Enable new behavior only when explicitly toggled or for staff testing."""
    global_flag = getattr(settings, "ENABLE_NEW_RAG_PIPELINE", os.getenv("ENABLE_NEW_RAG_PIPELINE") == "true")
    return bool(global_flag or getattr(user, "is_staff", False))
```

**Feature flag lifecycle:**

```
1. DEPLOY with flag OFF     → Code is in production but inactive
2. ENABLE for staff/beta    → Internal verification in production (/rag/)
3. ENABLE globally          → Full rollout after telemetry looks clean
4. MONITOR                  → Watch telemetry KPIs, error rate, and P95 latency
5. CLEAN UP                 → Remove flag and dead code path after stable rollout
```

**Rules:**
- Every feature flag has an owner and cleanup target
- Don't nest feature flags (creates exponential combinations)
- Test both flag states (`True` and `False`) in `Testing/unit/`

## Staged Rollout

### The Rollout Sequence

```
1. LOCAL DRY RUN
   └── Run DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short
   └── Run ./deploy.sh --dry-run (verifies clean git status and tests)

2. DEPLOY to production (user executes ./deploy.sh after committing)
   └── Verify /api/ping/ and /api/health/ return 200
   └── Check logs/django.log and Sentry/Bugsink (no new errors)

3. STAFF VERIFICATION
   └── Verify critical flows in /rag/ (project load, document upload, chat SSE, monitor inbox)
   └── Inspect RAGTraceLog KPIs in Telemetry Monitor

4. FULL MONITORING WINDOW
   └── Watch error rate, P95 latency, and Gunicorn worker stability
   └── Keep rollback steps ready
```

### Rollout Decision Thresholds

| Metric | Advance (green) | Hold and investigate (yellow) | Roll back (red) |
|--------|-----------------|-------------------------------|-----------------|
| Error rate (`RAGTraceLog` / HTTP 5xx) | Within 10% of baseline | 10-100% above baseline | >2x baseline |
| P95 latency | Within 20% of baseline | 20-50% above baseline | >50% above baseline |
| Client JS / HTMX errors | No new error types | Isolated non-blocking warnings | Broken core flow |

### When to Roll Back

Roll back immediately if:
- Error rate increases by more than 2x baseline
- P95 latency increases by more than 50%
- Data integrity or tenant isolation issues are detected
- Security vulnerability or broken auth is discovered

## Monitoring and Observability

### What to Monitor

```
Application metrics (src/apps/telemetry/ & logs/django.log):
├── Error rate (HTTP 5xx, RAGTraceLog status=ERROR / TIMED_OUT / MAX_TURNS_EXCEEDED)
├── Response time (P50, P95 latency_ms)
├── Token consumption (total_tokens, avg_tokens_per_turn)
└── API usage logs (APIUsage status_code & response_time_ms)

Infrastructure metrics:
├── Gunicorn worker health (rag-dashboard.service, rag-api-dashboard.service)
├── Remote PostgreSQL (pgvector) connectivity and connection timeouts
├── Disk space (rag_data/, logs/)
└── External provider errors (Google File Search, LiteLLM/Gemini, Ollama)
```

### Error Reporting

```python
import logging
from django.http import JsonResponse

logger = logging.getLogger(__name__)


def custom_error_500(request) -> JsonResponse:
    """Return structured 500 JSON without leaking internal tracebacks."""
    logger.exception("Unhandled server error on %s %s", request.method, request.path)
    return JsonResponse({"error": "Internal Server Error"}, status=500)
```

### Post-Launch Verification

In the first hour after launch:

```
1. Check /api/ping/ and /api/health/ return 200
2. Check Sentry/Bugsink and logs/django.log for new tracebacks
3. Check Telemetry Monitor KPIs (error rate and P95 latency)
4. Smoke-test login, project switching, document query, and chat SSE stream
5. Confirm rollback steps are clear
```

## Rollback Strategy

Every deployment needs a rollback plan before it happens:

```markdown
## Rollback Plan for [Feature/Release]

### Trigger Conditions
- Error rate > 2x baseline or broken auth/SSE stream
- P95 latency > [X]ms
- Migration or PostgreSQL connectivity errors

### Rollback Steps
1. Disable feature flag in production `.env` and restart Gunicorn (if flagged)
   OR
1. User reverts the commit and re-deploys the previous known-good revision via `./deploy.sh`
2. Verify rollback via `/api/health/`, `logs/django.log`, and Telemetry Monitor
3. Notify stakeholders of rollback

### Database Considerations
- Reversible Django migration: `.venv/bin/python manage.py migrate <app_label> <previous_migration>`
- Data inserted by new feature: [preserved / cleaned up]
```

## See Also

- [AGENTS.md](../../../AGENTS.md) — Universal invariants and read-only git rules
- [src/apps/api/AGENTS.md](../../../src/apps/api/AGENTS.md) — API governance, health checks, and OpenAPI sync
- [deploy.sh](../../../deploy.sh) — Project deployment script

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "It passes in SQLite testing, it'll work in production" | Production uses `DJANGO_ENV=production` and PostgreSQL (`pgvector`). Verify checks, migrations, and config. |
| "We can skip tests with `--skip-tests` to save time" | Skipping tests ships regressions directly to `myVPS3`. Always run the suite first. |
| "Monitoring is overhead" | Without `RAGTraceLog` and `logs/django.log` checks, users find production errors before you do. |
| "Rolling back is admitting failure" | Rolling back is responsible engineering. Leaving a broken release live is the failure. |

## Red Flags

- Deploying without a rollback plan or reversible migration path
- Modifying production configuration by memory instead of updating `live_configuration/` / settings
- Ignoring `Documentation/API/` Swagger sync before shipping API changes
- Leaving `DEBUG=True` or test credentials in production `.env`
- Not checking `/api/health/` and `logs/django.log` after deploy

## Verification

Before deploying:

- [ ] Pre-launch checklist completed (all sections green)
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass
- [ ] Rollback plan and migration reversal path documented

After deploying:

- [ ] `/api/ping/` and `/api/health/` return 200
- [ ] Error rate in `logs/django.log` / Sentry / Telemetry Monitor is normal
- [ ] Latency is normal
- [ ] Critical user flows work end-to-end
