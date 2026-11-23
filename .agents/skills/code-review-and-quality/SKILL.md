---
name: code-review-and-quality
description: Conducts multi-axis code review. Use before merging any change. Use when reviewing code written by yourself, another agent, or a human. Use when you need to assess code quality across multiple dimensions before it enters the main branch.
---

# Code Review and Quality

## Overview

Multi-dimensional code review with quality gates. Every change gets reviewed before completion — no exceptions. Review covers five axes: correctness, readability, architecture, security, and performance.

**The approval standard:** Approve a change when it improves overall code health, even if it isn't perfect. Don't block a change purely because it isn't written identically to your own style — verify correctness, conventions from `AGENTS.md`, and test coverage.

## When to Use

- Before finalizing any feature or task
- After completing a `Design/<Month-YY>/<Sprint>/todo.md` implementation
- When another agent or human produced code you need to evaluate
- When refactoring existing code in `src/apps/` or `src/`
- After any bug fix (review both the fix and the regression test in `Testing/regression/`)

## The Five-Axis Review

Every review evaluates code across these dimensions:

### 1. Correctness

Does the code do what it claims to do?

- Does it match the spec in `Design/` or task acceptance criteria?
- Are edge cases handled (`None`, empty strings/lists, zero-byte files, SQLite vs PostgreSQL)?
- Are error paths handled with proper HTTP status codes or HTMX error partials?
- Do `Testing/unit/` and `Testing/regression/` pass under `DJANGO_ENV=testing`?
- Are `Project.project_id` vs `Project.external_store_id` boundaries respected?

### 2. Readability & Simplicity

Can another Python/Django engineer (or agent) understand this code without the author explaining it?

- Are names descriptive and PEP 8 compliant? (Avoid vague `temp`, `data`, `result` without context)
- Are double quotes, f-strings, type hints, and docstrings used per `AGENTS.md`?
- Is control flow shallow with early returns (avoiding deep nested `if/else` blocks)?
- **Could this be done in fewer lines?**
- **Are abstractions earning their complexity?** (Don't generalize until the third use case)
- Would comments help clarify non-obvious intent? (Comment the why, not the what.)
- Are there dead code artifacts: unused imports, `_unused` variables, or `# removed` comments?
- **Is a new conditional bolted onto an unrelated flow?** Push logic into its own helper or service method instead of tangling an existing view.
- **Do repeated conditionals on the same shape appear?** Use a mapping, table, or shared helper.

### 3. Architecture

Does the change fit the `my_rag` system's design?

- Are views (`views.py`, `api_views.py`) thin and business logic placed in `services.py`?
- Are optional heavy dependencies wrapped with `LazyModuleProxy` (`src/optional_dependencies.py`)?
- Does it preserve legacy fallbacks (`src/local_project_storage.py`, `src/prompt_storage.py`) where required?
- Are dependencies flowing cleanly without circular imports across `src/apps/`?
- **Does this refactor reduce complexity or just relocate it?** Prefer restructurings where whole branches disappear.
- **Is feature-specific logic leaking into a shared module?** Keep domain logic in its owning app under `src/apps/<domain>/`.
- **Are type boundaries explicit?** Avoid silent `except Exception: pass` or gratuitous `Any` fallbacks that hide broken invariants.
- **Is OpenAPI documentation synced?** Any API change must update `Documentation/API/external_swagger.yaml` and `Documentation/API/swgger.yaml`.

### 4. Security

Does the change introduce vulnerabilities?

- Is user input validated (DRF serializers, form/hygiene checks, `sanitize_url`, `get_safe_table_name`)?
- Are secrets kept out of code, logs, and version control (use `.env` and `git_ignore/`)?
- Are `@login_required`, `_user_can_access_project`, RBAC permissions (`src/apps/api/permissions.py`), and project-scoped `APIKey` checks enforced?
- Are database queries using Django ORM (or parameterized `psycopg2` queries — never f-string SQL)?
- Are outputs safe against XSS (Django template auto-escaping; never mark untrusted strings with `mark_safe`) and CSRF (`{% csrf_token %}`)?
- Is data from external sources (LLM outputs, crawled HTML, Obsidian files, logs) treated as untrusted?

### 5. Performance

Does the change introduce performance problems?

- Any N+1 ORM query patterns missing `select_related` or `prefetch_related`?
- Any unbounded loops or `.all()` fetches without `.order_by()` / slicing / pagination?
- Any synchronous network/LLM/sync calls inside HTTP request handlers that should run in background threads?
- Any excessive HTMX polling or heavy client DOM updates in `templates/` / `static/js/`?
- Any oversized payloads persisted without truncation (e.g., `RAGTraceLog` 100 KB limit)?

## Structural Remedies

When you flag a structural problem, propose the move — not just the problem:

- **Replace a chain of conditionals** with a dict dispatch or helper function.
- **Collapse duplicate branches** into a single parameterized flow.
- **Separate orchestration from business logic** by moving logic from `views.py` to `services.py`.
- **Move feature-specific logic** out of `src/` shared modules into the owning `src/apps/<domain>/`.
- **Reuse existing canonical helpers** (e.g., `get_safe_table_name`, `compose_rag_prompts`, `normalize_model_id`).
- **Make boundaries explicit** so downstream `None`/type branching disappears.
- **Delete pass-through wrappers** that add indirection without clarifying the interface.
- **Split oversized files** into focused modules when a file grows unwieldy (~1,000+ lines).

## Change Sizing

Small, focused changes are easier to review and safer to deploy:

```
~100 lines changed   → Good. Reviewable in one sitting.
~300 lines changed   → Acceptable if it's a single logical change.
~1000 lines changed  → Too large. Split it.
```

**Watch file size, not just diff size.** When a change materially grows an already-large file (such as `src/apps/projects/views.py` or `src/apps/evaluate/eval_services.py`), decompose or extract helpers first rather than piling more branches on.

**Separate refactoring from feature work.** A change that refactors existing code and adds new behavior should be landed in separate increments.

## Change Descriptions

Every change summary should be clear and standalone:

**First line:** Short, imperative summary (e.g., "Scope APIKey queries to active project").

**Body:** What changed and why, linked to the sprint spec or task in `Design/<Month-YY>/<Sprint>/`, plus verification commands executed.

## Review Process

### Step 1: Understand the Context

Before reading diffs:
```
- What is this change trying to accomplish?
- What spec or task in Design/<Month-YY>/<Sprint>/ does it implement?
- Which src/apps/<domain>/AGENTS.md invariants apply?
```

### Step 2: Review the Tests First

Tests reveal intent and coverage:
```
- Do tests exist in Testing/unit/<domain>/ or Testing/regression/?
- Do they verify behavior (HTTP status, DB state, returned payload) rather than internals?
- Are external providers mocked cleanly so tests run offline under DJANGO_ENV=testing?
- Are edge cases covered?
```

### Step 3: Review the Implementation

Walk through each changed file with the five axes in mind:
```
1. Correctness: Does this code satisfy the tests and spec?
2. Readability: Is it idiomatic Python/Django?
3. Architecture: Does it respect service boundaries and OpenAPI sync?
4. Security: Are tenant scoping, auth, CSRF, and input validation intact?
5. Performance: Any N+1 queries or blocking operations?
```

### Step 4: Categorize Findings

Label every comment with its severity so the author knows what's required vs optional:

| Prefix | Meaning | Author Action |
|--------|---------|---------------|
| *(no prefix)* | Required change | Must address before completion |
| **Critical:** | Blocks completion | Security vulnerability, tenant leak, data loss, broken functionality |
| **Nit:** | Minor, optional | Formatting or naming preference |
| **Optional:** / **Consider:** | Suggestion | Worth considering but not required |
| **FYI** | Informational only | No action needed |

Lead with what matters: correctness, security, and structural regressions first.

### Step 5: Verify the Verification

Check the verification story:
```
- Were unit and regression tests run with DJANGO_ENV=testing .venv/bin/pytest?
- Did .venv/bin/python manage.py check -v 0 pass?
- Did .venv/bin/python manage.py makemigrations --check --dry-run -v 0 pass?
- Were HTMX/UI changes verified in the browser if applicable?
```

## Dead Code Hygiene

After any refactoring or implementation change, check for orphaned code:

1. Identify Python functions, views, URLs, or templates that are now unreachable
2. List them explicitly
3. **Ask before deleting:** "Should I remove these now-unused elements?"

```
DEAD CODE IDENTIFIED:
- _legacy_helper() in src/apps/projects/views.py — replaced by db_utils.test_postgres_connection()
- templates/partials/unused_modal.html — no remaining render() or {% include %} references
→ Safe to remove these?
```

## Honesty in Review

When reviewing code — whether written by you, another agent, or a human:

- **Don't rubber-stamp.** Never claim "LGTM" without inspecting the diff and running checks.
- **Don't soften real issues.** Call out tenant leaks, N+1 queries, or missing Swagger updates directly.
- **Quantify problems when possible.** Note concrete impacts (e.g., "Loops `Document.objects.filter` per project, adding N queries").
- **Focus on code, not people.** Propose concrete structural improvements.

## Dependency Discipline

Before adding or upgrading any Python package in `requirements/`:

1. Does the Python standard library or installed Django/LlamaIndex/LiteLLM stack already solve this?
2. How does it affect `requirements/requirements.txt` vs optional `requirements/requirements-ai.txt`? (Production deploys keep `requirements.txt` lean; wrap optional imports with `LazyModuleProxy`.)
3. Is it compatible with `requirements/constraints.txt` and Python 3.10+ / Protobuf rules?
4. Does it introduce known vulnerabilities (check package advisories and changelogs)?
5. **One dependency change at a time:** Verify the full `pytest` suite passes before and after upgrading a package.

## The Review Checklist

```markdown
## Review: [Change Title]

### Context
- [ ] Change scope matches the spec / Design/<Month-YY>/<Sprint>/todo.md

### Correctness
- [ ] Edge cases and error paths handled
- [ ] Unit tests in Testing/unit/ (and regression tests in Testing/regression/ for bug fixes)

### Readability
- [ ] PEP 8, double quotes, f-strings, type hints, docstrings
- [ ] Shallow control flow, no unnecessary complexity

### Architecture
- [ ] Thin views, logic in services.py
- [ ] Follows domain invariants in src/apps/<domain>/AGENTS.md
- [ ] Documentation/API/external_swagger.yaml & swgger.yaml synced if APIs changed

### Security
- [ ] No secrets in code or logs
- [ ] Auth, RBAC, and tenant ownership checks intact
- [ ] Input validated, parameterized queries/ORM only

### Performance
- [ ] select_related / prefetch_related used where needed
- [ ] No blocking sync calls in request handlers

### Verification
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` and `makemigrations --check --dry-run -v 0` pass
```

## See Also

- [AGENTS.md](../../../AGENTS.md) — Universal invariants and routing
- [src/apps/AGENTS.md](../../../src/apps/AGENTS.md) — Backend architecture standards

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "It works, that's good enough" | Unreadable, insecure, or N+1 code creates debt that compounds. |
| "We'll clean it up later" | Later rarely comes. Require cleanup before finishing the task. |
| "AI-generated code is probably fine" | AI code can look plausible while violating subtle invariants (`project_id` vs `external_store_id`, Swagger sync). |
| "The tests pass, so it's good" | Tests alone don't catch N+1 queries, missing Swagger updates, or architectural drift. |

## Red Flags

- Review that only checks whether `pytest` passes while ignoring security/architecture
- "LGTM" without reading the diff or running verification
- Missing regression tests for bug fixes
- API changes without matching updates in `Documentation/API/`
- Growing an already-large file without decomposing helpers
- Accepting "I'll fix it later" for correctness or security issues

## Verification

After review is complete:

- [ ] All Critical and Required findings are resolved
- [ ] `DJANGO_ENV=testing .venv/bin/pytest Testing/unit Testing/regression -q --tb=short` passes
- [ ] `.venv/bin/python manage.py check -v 0` passes
- [ ] Verification results are documented accurately
