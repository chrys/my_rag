---
name: incremental-implementation
description: Delivers changes incrementally. Use when implementing any feature or change that touches more than one file. Use when you're about to write a large amount of code at once, or when a task feels too big to land in one step.
---

# Incremental Implementation

## Overview

Build in thin vertical slices — implement one piece, test it with `pytest`, verify Django checks pass, then expand. Avoid implementing an entire feature in one pass. Each increment should leave the system in a working, testable state.

## When to Use

- Implementing any multi-file change across `src/apps/`, `src/`, `templates/`, or `Testing/`
- Building a new feature from a `Design/<Month-YY>/<Sprint>/todo.md` breakdown
- Refactoring existing views or services
- Any time you're tempted to write more than ~100 lines before running `pytest`

**When NOT to use:** Single-file, single-function changes where the scope is already minimal.

## The Increment Cycle

```
┌──────────────────────────────────────────┐
│                                          │
│   Implement ──→ Test (pytest) ──→ Verify │
│       ▲                              │   │
│       └────── Update todo.md ◄───────┘   │
│                  │                       │
│                  ▼                       │
│              Next slice                  │
│                                          │
└──────────────────────────────────────────┘
```

For each slice:

1. **Implement** the smallest complete piece of functionality
2. **Test** — write/run unit tests in `Testing/unit/<domain>/`
3. **Verify** — confirm `pytest`, `manage.py check -v 0`, and `makemigrations --check --dry-run -v 0` pass
4. **Record progress** — mark the task complete in the active `Design/<Month-YY>/<Sprint>/todo.md` (leave git commits/pushes to the user, per `AGENTS.md`)
5. **Move to the next slice** — carry forward, don't restart

## Slicing Strategies

### Vertical Slices (Preferred)

Build one complete path through the Django stack:

```
Slice 1: Create project record (Model + Service + View + Testing/unit/projects/ test)
    → Tests pass, project creation works end-to-end

Slice 2: List & scope projects (Query scoping + HTMX partial + test)
    → Tests pass, tenant-isolated project list renders

Slice 3: DRF API endpoint & OpenAPI sync (Serializer + ViewSet + Documentation/API/*.yaml + test)
    → Tests pass, API and Swagger stay in sync
```

Each slice delivers working end-to-end functionality.

### Contract-First Slicing

When API endpoints and UI/clients evolve in parallel:

```
Slice 0: Define the API contract (DRF serializer fields + Documentation/API/external_swagger.yaml & swgger.yaml)
Slice 1a: Implement backend ViewSet and permissions against the contract + Testing/unit/api/ tests
Slice 1b: Implement HTMX dashboard partial or vanilla JS caller in templates/ / static/js/
Slice 2: Integrate and verify end-to-end
```

### Risk-First Slicing

Tackle the riskiest or most uncertain piece first:

```
Slice 1: Prove remote PGVectorStore connection & schema check (db_utils.py / services.py)
Slice 2: Build document chunking & vector ingestion pipeline
Slice 3: Add dashboard UI modal and progress feedback
```

If Slice 1 fails, you discover it before investing in Slices 2 and 3.

## Implementation Rules

### Rule 0: Simplicity First

Before writing any code, ask: "What is the simplest thing that could work?"

After writing code, review it against these checks:
- Can this be done in fewer lines?
- Are these abstractions earning their complexity?
- Would a staff Python/Django engineer say "why didn't you just..."?
- Am I building for hypothetical future requirements, or the current task?

```
SIMPLICITY CHECK:
✗ Generic EventBus with middleware pipeline for one notification
✓ Simple service function call in src/apps/<app>/services.py

✗ Abstract factory hierarchy for two similar serializers
✓ Explicit DRF serializers reusing a small shared validation helper

✗ Custom JS framework wrapper for one modal refresh
✓ Standard HTMX hx-get / hx-post partial swap in templates/dashboard/partials/
```

Three similar lines of Python is better than a premature abstraction. Implement the naive, obviously-correct version first. Optimize only after correctness is proven with tests.

### Rule 0.5: Scope Discipline

Touch only what the task requires.

Do NOT:
- "Clean up" code adjacent to your change
- Refactor imports in files you're not modifying
- Remove comments you don't fully understand
- Add features not in the spec because they "seem useful"
- Modernize syntax in files you're only reading

If you notice something worth improving outside your task scope, note it — don't fix it:

```
NOTICED BUT NOT TOUCHING:
- src/apps/documents/services.py has an unused import (unrelated to this task)
- src/apps/projects/views.py could extract a shared error partial helper (separate task)
→ Want me to add tasks for these?
```

### Rule 1: One Thing at a Time

Each increment changes one logical thing. Don't mix concerns:

**Bad:** One pass that adds a new telemetry view, refactors `chat/views.py`, and rewrites `settings/base.py`.

**Good:** Separate increments — one focused slice at a time, verified before moving on.

### Rule 2: Keep It Runnable

After each increment, `.venv/bin/python manage.py check -v 0` and existing `pytest` suites must pass. Don't leave migrations broken or imports crashing between slices.

### Rule 3: Feature Flags for Incomplete Features

If a feature isn't ready for users yet, gate it safely behind a setting or boolean flag:

```python
import os
from django.conf import settings


def is_feature_enabled() -> bool:
    """Return whether the work-in-progress feature is enabled."""
    return bool(getattr(settings, "ENABLE_EXPERIMENTAL_HYDE", os.getenv("ENABLE_EXPERIMENTAL_HYDE") == "true"))
```

This keeps partial increments safe without exposing incomplete workflows.

### Rule 4: Safe Defaults

New Python functions and model fields should default to safe, conservative behavior:

```python
def query_project_documents(
    project: Project,
    query: str,
    use_hyde: bool = False,
    limit: int = 10,
) -> list[dict]:
    """Retrieve matching chunks with bounded results and opt-in HyDE."""
    ...
```

### Rule 5: Rollback-Friendly

Each increment should be independently reversible:

- Additive changes (new service functions, new templates, new test files) are easy to revert
- Modifications to existing views/models should be minimal and focused
- Django migrations must be clean, reversible, and verified with `makemigrations --check --dry-run`
- Avoid deleting legacy fallback paths (e.g., `src/local_project_storage.py`, `src/prompt_storage.py`) in the same step as unrelated feature work

## Working with Agents

When directing an agent to implement incrementally:

```
"Let's implement Task 3 from Design/Nov-26/todo.md.

Start with just the model/service change in src/apps/<domain>/ and its unit test in Testing/unit/<domain>/.
Don't touch templates/ yet — we'll do that in the next increment.

After implementing, run:
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/ -q --tb=short
and .venv/bin/python manage.py check -v 0"
```

Be explicit about what's in scope and what's NOT in scope for each increment.

## Increment Checklist

After each increment, verify:

- [ ] The change does one thing and does it completely
- [ ] Targeted and existing tests pass: `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/ -q --tb=short`
- [ ] Regression tests pass: `DJANGO_ENV=testing .venv/bin/pytest Testing/regression -q --tb=short`
- [ ] Django check passes: `.venv/bin/python manage.py check -v 0`
- [ ] No missing migrations: `.venv/bin/python manage.py makemigrations --check --dry-run -v 0`
- [ ] OpenAPI specs in `Documentation/API/` are updated if any API routes or schemas changed
- [ ] The new functionality works as expected and `todo.md` checkbox is updated

**Note:** Run each verification command after a change that could affect it. After a successful run, don't repeat the same command unless the code has changed since.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "I'll test it all at the end" | Bugs compound. A bug in Slice 1 makes Slices 2-5 wrong. Test each slice. |
| "It's faster to do it all at once" | It *feels* faster until something breaks across 500 changed lines. |
| "This refactor is small enough to include" | Refactors mixed with features make both harder to review and debug. Separate them. |
| "Let me run pytest again just to be sure" | After a clean run, repeating the same command adds nothing unless code changed since. |

## Red Flags

- More than 100 lines of Python written without running `pytest`
- Multiple unrelated changes across several `src/apps/` domains in a single increment
- "Let me just quickly add this too" scope expansion
- Skipping `pytest` or `manage.py check` to move faster
- Broken migrations or failing checks between increments
- Building abstractions before the third use case demands it
- Touching files outside the task scope "while I'm here"
- Running the same check/test command twice in a row without any intervening code change

## Verification

After completing all increments for a task:

- [ ] Each increment was individually tested with `pytest`
- [ ] Full unit and regression suites pass: `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short`
- [ ] `.venv/bin/python manage.py check -v 0` and `.venv/bin/python manage.py makemigrations --check --dry-run -v 0` pass
- [ ] The feature works end-to-end as specified in `Design/<Month-YY>/<Sprint>/`
- [ ] Active `todo.md` checkboxes reflect completed work
