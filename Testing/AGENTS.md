# Testing & Verification Guide (`Testing/`)

## Directory Layout
- **Directory Casing:** All tests reside under `Testing/` (capital `T`), never `Tests/` or `tests/`.
- **Unit Tests (`Testing/unit/`):** Organized by domain mirroring `src/apps/` (`admin/`, `api/`, `chat/`, `documents/`, `evaluate/`, `projects/`, `telemetry/`) plus top-level integration checks (`test_rag_auth_urls.py`, `test_optional_dependency_imports.py`, `test_convert_to_md.py`).
- **Regression Tests (`Testing/regression/`):** Dedicated tests reproducing and guarding against previously fixed production bugs, documented in `Testing/regression/README.md`.

## Testing Invariants
- **Mandatory Test Coverage:** Every new feature or behavior change requires unit test coverage under `Testing/unit/<domain>/`. Every bug fix requires a regression test under `Testing/regression/` and an entry in `Testing/regression/README.md`.
- **Environment Isolation:** Always run tests with `DJANGO_ENV=testing` so Django uses the test settings variant and in-memory SQLite database without external Sentry reporting.
- **Workspace Temp Directory:** `Testing/unit/conftest.py` redirects Python `tempfile.tempdir` to `./tmp_test_dir` inside the workspace and enforces pure-Python Protobuf (`PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python`) for Python 3.14 compatibility. Never override `tempfile.tempdir` to system paths outside the workspace.
- **Mock External Providers:** Unit tests must mock external network calls (Google File Search API, Gemini/LiteLLM completions, remote PostgreSQL `psycopg2` connections, Google Calendar OAuth, and external HTTP crawling) so the test suite runs deterministically offline.
- **Quiet Output:** Always pass `-q --tb=short` (or `--tb=no`) to `pytest` to preserve context window tokens.

## Commands (Quiet CLI Output)
```bash
DJANGO_ENV=testing .venv/bin/pytest Testing/unit -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/regression -q --tb=short
DJANGO_ENV=testing .venv/bin/pytest Testing/unit/<domain>/<test_file>.py -k "<pattern>" -q --tb=short
```
