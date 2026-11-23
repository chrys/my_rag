---
name: spec-driven-development
description: Creates specs before coding. Use when starting a new project, feature, or significant change and no specification exists yet. Use when requirements are unclear, ambiguous, or only exist as a vague idea.
---

# Spec-Driven Development

## Overview

Write a structured specification before writing any code. The spec is the shared source of truth between you and the human engineer — it defines what we're building, why, and how we'll know it's done. Code without a spec is guessing.

## When to Use

- Starting a new sprint feature or subsystem
- Requirements are ambiguous or incomplete
- The change touches multiple files or Django apps under `src/apps/`
- You're about to make an architectural or schema decision
- The task would take more than 30 minutes to implement

**When NOT to use:** Single-line fixes, typo corrections, or changes where requirements are unambiguous and self-contained.

## The Gated Workflow

Spec-driven development has four phases. Do not advance to the next phase until the current one is validated.

```
SPECIFY ──→ PLAN ──→ TASKS ──→ IMPLEMENT
   │          │        │          │
   ▼          ▼        ▼          ▼
 Human      Human    Human      Human
 reviews    reviews  reviews    reviews
```

### Phase 1: Specify

Start with a high-level vision. Ask clarifying questions until requirements are concrete.

**Surface assumptions immediately.** Before writing any spec content, list what you're assuming:

```
ASSUMPTIONS I'M MAKING:
1. Dashboard routes live under /rag/ using Django FBVs + HTMX partials (not a JS SPA)
2. Programmatic endpoints live under /api/ using DRF + APIKey/RBAC authentication
3. Tests run under DJANGO_ENV=testing with SQLite and mocked external AI/DB services
4. Active storage backends remain local, google, and postgres
→ Correct me now or I'll proceed with these.
```

Don't silently fill in ambiguous requirements. The spec's entire purpose is to surface misunderstandings *before* code gets written.

**Write a spec document covering these six core areas:**

1. **Objective** — What are we building and why? Who is the user? What does success look like?

2. **Commands** — Full executable Python/Django commands with quiet flags:
   ```bash
   DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/ -q --tb=short
   DJANGO_ENV=testing .venv/bin/pytest Testing/regression -q --tb=short
   .venv/bin/python manage.py check -v 0
   .venv/bin/python manage.py runserver
   ```

3. **Project Structure** — Where source code, templates, tests, and docs live:
   ```
   src/apps/          → Domain Django apps (projects, documents, chat, evaluate, api, telemetry, my_rag_project)
   src/               → Shared RAG & storage engines (postgres_rag.py, local_rag.py, google_file_search.py)
   templates/         → Django HTML templates and HTMX partials (dashboard/partials/, partials/)
   static/            → Vanilla JS (static/js/) and CSS (static/css/)
   Testing/unit/      → Pytest unit tests organized by domain
   Testing/regression/→ Regression tests for previously fixed bugs
   Design/            → Sprint specs, plans, and todo lists (Design/<Month-YY>/<Sprint>/)
   Documentation/API/ → OpenAPI Swagger specifications (external_swagger.yaml, swgger.yaml)
   ```

4. **Code Style** — Python/Django conventions: double quotes, f-strings, PEP 8, type hints + docstrings on non-trivial functions, thin views (`views.py`) delegating to fat services (`services.py`).

5. **Testing Strategy** — `pytest` + `pytest-django` with `DJANGO_ENV=testing`, unit tests in `Testing/unit/<domain>/`, regression tests in `Testing/regression/`, mocking external AI/DB/OAuth boundaries.

6. **Boundaries** — Three-tier system:
   - **Always do:** Run `pytest` and `manage.py check -v 0`, scope queries to the authenticated user, sync `Documentation/API/` when APIs change
   - **Ask first:** Django schema migrations on core models, adding dependencies to `requirements/*.txt`, changing `src/apps/my_rag_project/settings/`
   - **Never do:** Run state-modifying git commands (`git add`/`commit`/`push`), commit secrets outside `.env`/`git_ignore/`, expose `external_store_id` in URL paths

**Spec template:**

```markdown
# Spec: [Feature Name]

## Objective
[What we're building and why. User stories or acceptance criteria.]

## Tech Stack
[Django 6.0, DRF, HTMX, LlamaIndex, LiteLLM, PostgreSQL/pgvector, etc.]

## Commands
[Quiet pytest and manage.py commands]

## Project Structure
[Affected files under src/apps/, src/, templates/, Testing/, Documentation/]

## Code Style & Invariants
[Relevant rules from AGENTS.md and src/apps/<domain>/AGENTS.md]

## Testing Strategy
[Unit tests in Testing/unit/<domain>/, regression tests, mocked boundaries]

## Boundaries
- Always: [...]
- Ask first: [...]
- Never: [...]

## Success Criteria
[How we'll know this is done — specific, testable conditions]

## Open Questions
[Anything unresolved that needs human input]
```

**Reframe instructions as success criteria.** When receiving vague requirements, translate them into concrete conditions:

```
REQUIREMENT: "Make the Monitor dashboard faster"

REFRAMED SUCCESS CRITERIA:
- Monitor inbox query executes in < 50ms on 10k RAGTraceLog rows without N+1 queries
- Telemetry trace capture adds < 5ms overhead to SSE chat responses
- HTMX filter updates re-render only #monitor-inbox-table without full page reload
→ Are these the right targets?
```

### Phase 2: Plan

With the validated spec, generate a technical implementation plan:

1. Identify the major Django models, services, views/APIs, and templates and their dependencies
2. Determine the implementation order (foundation first)
3. Note risks and mitigation strategies
4. Identify what can be built in parallel vs. what must be sequential
5. Define verification checkpoints between phases

> Follow `planning-and-task-breakdown` for dependency-graph mapping and vertical-slicing mechanics.
>
> **Output convention:** Save the spec, `plan.md`, and `todo.md` in the active sprint folder under `Design/<Month-YY>/<Sprint>/` (per `Design/AGENTS.md` and `.agents/workflows/plan-task.md`).

### Phase 3: Tasks

Break the plan into discrete, implementable tasks in `todo.md`:

- Each task should be completable in a single focused session
- Each task has explicit acceptance criteria
- Each task includes a Python/pytest verification command
- Tasks are ordered by dependency, not by perceived importance
- No task should require changing more than ~5 files

**Task template:**
```markdown
- [ ] **Task [N]: [Short descriptive title]**
  - **Description:** [What this task accomplishes]
  - **Acceptance:** [What must be true when done]
  - **Verify:** `DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/<test_file>.py -q --tb=short`
  - **Files:** [Which files under src/apps/, templates/, Testing/ will be touched]
```

### Phase 4: Implement

Execute tasks one at a time following `.agents/skills/incremental-implementation/SKILL.md` (`incremental-implementation`) and `.agents/skills/test-driven-development/SKILL.md` (`test-driven-development`). Load only the relevant domain `AGENTS.md` guide and spec sections for the active task to preserve context window.

## Keeping the Spec Alive

The spec is a living document, not a one-time artifact:

- **Update when decisions change** — If the Django model or API contract changes, update the spec in `Design/<Month-YY>/<Sprint>/` first, then implement.
- **Update when scope changes** — Features added or cut should be reflected in the spec and `todo.md`.
- **Sync API specs** — Keep `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml` aligned with code changes.

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "This is simple, I don't need a spec" | Simple tasks don't need *long* specs, but they still need acceptance criteria. |
| "I'll write the spec after I code it" | That's documentation, not specification. Clarity must come *before* code. |
| "The spec will slow us down" | A 15-minute spec prevents hours of rework across views, models, and tests. |
| "Requirements will change anyway" | That's why the spec in `Design/` is a living document. |
| "The user knows what they want" | Even clear requests have implicit assumptions. Surface them early. |

## Red Flags

- Starting to write code without any written requirements
- Asking "should I just start building?" before clarifying what "done" means
- Implementing features not mentioned in any spec or `todo.md`
- Making schema or API architectural decisions without documenting them
- Skipping the spec because "it's obvious what to build"

## Verification

Before proceeding to implementation, confirm:

- [ ] The spec covers all six core areas
- [ ] The human has reviewed and approved the spec
- [ ] Success criteria are specific and testable with `pytest` / `manage.py check`
- [ ] Boundaries (Always/Ask First/Never) are defined
- [ ] The spec is saved under `Design/<Month-YY>/<Sprint>/`
