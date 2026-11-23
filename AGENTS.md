# AGENTS.md

## Tech Stack & Architecture
- **Runtime:** Python 3.10+ (managed in `.venv`; pure-Python Protobuf enforced via `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python`)
- **Framework:** Django 6.0, Django REST Framework (DRF), HTMX, Vanilla JS, Pico/Bootstrap CSS
- **RAG & AI Engine:** LlamaIndex, LiteLLM (multi-provider router: Gemini, OpenAI, Anthropic, local Ollama), Google GenAI (File Search & Embeddings), Ragas
- **Data & Storage:** Multi-backend architecture supporting PostgreSQL (`pgvector`), Google File Search, and local storage; SQLite used in test environments

## Universal Invariants
- **Environment Selection:** Always activate `.venv` or invoke `.venv/bin/` binaries directly. `DJANGO_ENV` selects the settings module (`development`, `testing`, `production`). Always pass `DJANGO_ENV=testing` when executing tests.
- **Secrets & Configuration:** Never hardcode or commit API keys, OAuth secrets, or database credentials. Load secrets from `.env` or `git_ignore/`.
- **Code Formatting:** Use double quotes for strings, f-strings for interpolation, PEP 8 conventions, and type hints with docstrings on non-trivial functions.

## Commands (Quiet CLI Output)
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/<test_file>.py -k "<pattern>" -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/regression -q --tb=short
.venv/bin/python manage.py check -v 0
```

## Routing
Consult the appropriate domain guide before modifying any subsystem:
- **Backend Standards & App Routing:** [src/apps/AGENTS.md](./src/apps/AGENTS.md) — Shared Django/DRF patterns, HTMX conventions, ORM rules, and app-level routing
- **Core Project Config & Admin:** [src/apps/my_rag_project/AGENTS.md](./src/apps/my_rag_project/AGENTS.md) — Settings variants, root URL wiring, and custom Unfold admin views
- **Projects Domain:** [src/apps/projects/AGENTS.md](./src/apps/projects/AGENTS.md) — Project lifecycle, storage backend branching, and `project_id` vs `external_store_id` invariants
- **Documents & Ingestion Domain:** [src/apps/documents/AGENTS.md](./src/apps/documents/AGENTS.md) — Document hygiene, chunking, Obsidian/Calendar/Web sources, and multi-backend vector indexing
- **Chat & Retrieval Domain:** [src/apps/chat/AGENTS.md](./src/apps/chat/AGENTS.md) — Intent routing, Adaptive HyDE, prompt sandboxing, LiteLLM routing, and SSE streaming
- **Evaluation Domain:** [src/apps/evaluate/AGENTS.md](./src/apps/evaluate/AGENTS.md) — Synthetic QA, Ragas automated runs, manual evaluation, and local LLM benchmarking
- **REST API & Governance Domain:** [src/apps/api/AGENTS.md](./src/apps/api/AGENTS.md) — DRF router registration, RBAC permissions, API keys, and mandatory OpenAPI Swagger sync
- **Telemetry & Monitor Domain:** [src/apps/telemetry/AGENTS.md](./src/apps/telemetry/AGENTS.md) — LlamaIndex trace instrumentation, non-blocking persistence, KPI triage, and axial taxonomy coding
- **Gemini Decisions Domain:** [src/apps/decisions/AGENTS.md](./src/apps/decisions/AGENTS.md) — `gemini-decision-1` structured classification, ingestion filtering, pre/post-retrieval gates, and prompt shield
- **Design & Sprint Specs:** [Design/AGENTS.md](./Design/AGENTS.md) — Sprint folder structure, specification-first workflow, and task breakdown conventions
- **Testing & Regression Suite:** [Testing/AGENTS.md](./Testing/AGENTS.md) — Unit vs regression test organization, fixtures, and quiet test execution
