<!-- Written by Euron Code after each task. It is rewritten automatically: put your own rules in
     another file in .euron/rules/. -->

# Learned in this project

- Tests: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m pytest backend/tests -q 2>&1 | Select-O…` works here (passed 28x, last 2026-12-21). Use it to verify changes.
- Tests: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m pytest backend/tests/unit/test_output_v…` works here (passed 5x, last 2026-12-21). Use it to verify changes.
- Tests: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python -m pytest backend/tests/ -q --no-header 2>&1 | Select-Object -Last 5` has failed 2x and never passed; check why before relying on it.
- Tests: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest backend/tests/unit/test_entities.py::TestRoundTrip::t…` has failed 3x and never passed; check why before relying on it.
- Lint / type check: `.venv\Scripts\python.exe -m ruff check backend/app/services/seed_service.py scripts/generate_seed_sql.py backend/app/co…` works here (passed 2x, last 2026-12-19). Use it to verify changes.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m rag.ingest 2>&1; Write-Host "=== ruff =…` works here (passed 1x, last 2026-12-20). Use it to verify changes.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m ruff check backend/app/core/database.py backend/app/main.py …` has failed 2x and never passed; check why before relying on it.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m ruff check memory/ backend/tests/memory/ --output-format con…` has failed 4x and never passed; check why before relying on it.

## Security (Euron Code's quick scan, .euron/security/assessment.md)
- This code base has had: html inserted without escaping (xss) (SEC050). Render text, or sanitise the HTML (DOMPurify / bleach) before inserting it. Do not add more; fix the existing ones when you touch those files.
