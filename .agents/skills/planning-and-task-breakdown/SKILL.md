---
name: planning-and-task-breakdown
description: Breaks work into ordered tasks. Use when you have a spec or clear requirements and need to break work into implementable tasks. Use when a task feels too large to start, when you need to estimate scope, or when parallel work is possible.
---

# Planning and Task Breakdown

## Overview

Decompose work into small, verifiable tasks with explicit acceptance criteria. Good task breakdown is the difference between an agent that completes work reliably and one that produces a tangled mess. Every task should be small enough to implement, test, and verify in a single focused session.

## When to Use

- You have a spec under `Design/<Month-YY>/<Sprint>/` and need to break it into implementable units
- A task feels too large or vague to start
- Work needs to be parallelized across multiple agents or sessions
- You need to communicate scope to a human
- The implementation order isn't obvious

**When NOT to use:** Single-file changes with obvious scope, or when `todo.md` already contains well-defined tasks.

## The Planning Process

### Step 1: Enter Plan Mode

Before writing any code, operate in read-only mode:

- Read the sprint spec in `Design/<Month-YY>/<Sprint>/` and relevant `AGENTS.md` domain guides
- Identify existing patterns in `src/apps/<domain>/` and `src/`
- Map dependencies between models, services, views/APIs, templates, and OpenAPI docs
- Note risks and unknowns

**Do NOT write code during planning.** Save the plan document to `Design/<Month-YY>/<Sprint>/plan.md` and the task list to `Design/<Month-YY>/<Sprint>/todo.md`.

### Step 2: Identify the Dependency Graph

Map what depends on what:

```
Django Models & Migrations (src/apps/<app>/models.py, migrations/)
    │
    ├── Service Layer & Engines (src/apps/<app>/services.py, src/*.py)
    │       │
    │       ├── DRF Serializers & ViewSets (serializers.py, api_views.py)
    │       │       └── OpenAPI Specs (Documentation/API/external_swagger.yaml, swgger.yaml)
    │       │
    │       └── FBV Dashboard Views & HTMX Partials (views.py, urls.py, templates/)
    │
    └── Unit & Regression Tests (Testing/unit/<app>/, Testing/regression/)
```

Implementation order follows the dependency graph bottom-up: build foundations first.

### Step 3: Slice Vertically

Instead of building all models, then all views, then all templates — build one complete feature path at a time:

**Bad (horizontal slicing):**
```
Task 1: Build all database schemas across 4 apps
Task 2: Build all DRF endpoints
Task 3: Build all HTMX templates
Task 4: Write tests at the end
```

**Good (vertical slicing):**
```
Task 1: Initialize telemetry models & migrations + model unit tests
Task 2: Implement instrumentation handlers & buffer + instrumentation unit tests
Task 3: Build TelemetryQueryService (KPIs & filters) + service unit tests
Task 4: Wire HTMX monitor inbox views & templates + view unit tests
```

Each vertical slice delivers working, testable functionality.

### Step 4: Write Tasks

Each task follows this structure:

```markdown
- [ ] **Task [N]: [Short descriptive title]**
  - **Description:** One concise paragraph explaining what this task accomplishes.
  - **Acceptance:** Specific, testable condition(s) that prove completion.
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/<test_file>.py -q --tb=short`
  - **Files:** `src/apps/<domain>/services.py`, `Testing/unit/<domain>/test_services.py`
  - **Scope:** Small (1-2 files) | Medium (3-5 files)
```

### Step 5: Order and Checkpoint

Arrange tasks so that:

1. Dependencies are satisfied (build foundation first)
2. Each task leaves Django in a working state (`manage.py check -v 0`)
3. Verification checkpoints occur after every 2-3 tasks
4. High-risk tasks are early (fail fast)

Add explicit checkpoints:

```markdown
### Checkpoint: After Tasks 1-3
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/ -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` passes
- [ ] `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` passes
- [ ] Core user flow works end-to-end
```

## Task Sizing Guidelines

| Size | Files | Scope | Example in `my_rag` |
|------|-------|-------|---------|
| **XS** | 1 | Single function or config change | Add a URL sanitization rule in `web_crawler_services.py` |
| **S** | 1-2 | One service method or model + test | Add anomaly filter to `TelemetryQueryService` + unit test |
| **M** | 3-5 | One vertical feature slice | New HTMX modal view + partial template + URL + unit test |
| **L** | 5-8 | Multi-component feature | New external connector (model + sync service + view + tests) |
| **XL** | 8+ | **Too large — break it down further** | — |

If a task is L or larger, break it into smaller S/M tasks. An agent performs best on S and M tasks.

**When to break a task down further:**
- It would take more than one focused session
- You cannot describe the acceptance criteria in 3 or fewer bullet points
- It touches two or more independent Django apps (e.g., `documents` and `evaluate`) without clear boundaries
- You find yourself writing "and" in the task title (a sign it is two tasks)

## Output Files

- **Plan document:** Save to `Design/<Month-YY>/<Sprint>/plan.md` (same sprint folder as the spec).
- **Task list:** Save to `Design/<Month-YY>/<Sprint>/todo.md` (same sprint folder as the spec).

Refer to [Design/AGENTS.md](../../../Design/AGENTS.md) for sprint folder naming and artifact conventions.

## Plan Document Template

```markdown
# Implementation Plan: [Feature/Project Name]

## Overview
[One paragraph summary of what we're building]

## Architecture Decisions
- [Key decision 1 and rationale]
- [Key decision 2 and rationale]

## Task List

### Phase 1: Foundation
- [ ] Task 1: ...
- [ ] Task 2: ...

### Checkpoint: Foundation
- [ ] Migrations apply cleanly and `manage.py check -v 0` passes

### Phase 2: Core Features
- [ ] Task 3: ...
- [ ] Task 4: ...

### Checkpoint: Core Features
- [ ] End-to-end flow works and `Documentation/API/` is synced if APIs changed

### Phase 3: Polish & Regression Guard
- [ ] Task 5: ...

## Risks and Mitigations
| Risk | Impact | Mitigation |
|------|--------|------------|
| [Risk] | [High/Med/Low] | [Strategy] |

## Open Questions
- [Question needing human input]
```

## Parallelization Opportunities

When multiple agents or sessions are available:

- **Safe to parallelize:** Independent app slices (e.g., `Testing/unit/telemetry/` tests while `templates/dashboard/partials/` are authored against fixed context keys), documentation updates
- **Must be sequential:** Django `migrations/`, `src/apps/my_rag_project/settings/`, shared `src/apps/api/api_urls.py` registrations
- **Needs coordination:** Features spanning DRF API endpoints and `Documentation/API/` OpenAPI YAML specs (freeze the contract first, then parallelize)

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "I'll figure it out as I go" | That's how you end up with tangled views and rework. 10 minutes of planning saves hours. |
| "The tasks are obvious" | Write them down in `todo.md` anyway. Explicit tasks surface hidden model/URL/Swagger dependencies. |
| "Planning is overhead" | Planning is the task. Implementation without a plan is just typing. |
| "I can hold it all in my head" | Context windows are finite. Written plans in `Design/` survive session boundaries and compaction. |

## Red Flags

- Starting implementation without a written `todo.md` task list
- Tasks that say "implement the feature" without acceptance criteria
- No `pytest` or `manage.py check` verification steps in the plan
- All tasks are XL-sized
- No checkpoints between phases
- Dependency order (models -> services -> views/API -> templates/Swagger) isn't considered

## Verification

Before starting implementation, confirm:

- [ ] Every task has acceptance criteria
- [ ] Every task has a Python/pytest verification step
- [ ] Task dependencies are identified and ordered correctly
- [ ] No task touches more than ~5 files
- [ ] Checkpoints exist between major phases
- [ ] Plan and tasks are saved under `Design/<Month-YY>/<Sprint>/` and approved by the human
