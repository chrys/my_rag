# Design & Sprint Specifications (`Design/`)

## Directory Structure & Naming Conventions
- Sprint artifacts are organized chronologically by month and sprint sub-folder under `Design/<Month-YY>/<Sprint>/` (for example, `Design/Oct-26/oct1/` or `Design/Nov-26/`).
- Standard artifact files within a sprint directory:
  - `<sprint>-specs.md` or `<sprint>-prd.md`: Requirements, domain invariants, data model schemas, and acceptance criteria.
  - `plan.md`: Technical design, architectural trade-offs, and staged implementation sequence.
  - `todo.md`: Ordered checklist of small, independently verifiable implementation tasks with target files and verification commands.
  - `findings.md` / `<sprint>-errorlog.md`: Root-cause debugging notes and investigation logs.
  - `<sprint>-changelog.md` / `walkthrough.md`: Post-implementation summary of landed changes and verification results.

## Workflow Invariants
- **Spec Before Code:** For new features or ambiguous requirements, establish or update the sprint specification before modifying application code.
- **Task Breakdown:** Decompose specs into ordered, atomic tasks in `todo.md` where each task specifies its target files, acceptance criteria, and a quiet verification command.
- **Incremental Delivery:** Land changes one task at a time, running the task's targeted unit or regression tests and updating task checkboxes in `todo.md` as each step passes.
- **Historical Context Only:** Older sprint folders record point-in-time designs (including legacy Flask or `rag` storage terminology). Always defer to active `AGENTS.md` files and current Django models in `src/apps/` when historical sprint notes conflict with current architecture.
