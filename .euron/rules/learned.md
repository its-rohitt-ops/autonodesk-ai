<!-- Written by Euron Code after each task. It is rewritten automatically: put your own rules in
     another file in .euron/rules/. -->

# Learned in this project

- Tests: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m pytest backend/tests -q 2>&1 | Select-O…` works here (passed 38x, last 2026-12-23). Use it to verify changes.
- Tests: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest "backend/tests/workflow/test_graph_run.py::TestRunApi…` works here (passed 7x, last 2026-12-22). Use it to verify changes.
- Tests: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m pytest "backend/tests/workflow/test_nod…` has failed 2x and never passed; check why before relying on it.
- Tests: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m pytest backend/tests -q --no-header -p …` has failed 2x and never passed; check why before relying on it.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; $env:PYTHONPATH="."; .venv\Scripts\python.exe -m ruff check backend/app/services/workflo…` works here (passed 2x, last 2026-12-22). Use it to verify changes.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m ruff check agents/nodes/resolution.py agents/nodes/__init__.…` works here (passed 2x, last 2026-12-21). Use it to verify changes.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m ruff check backend/app/core/database.py backend/app/main.py …` has failed 2x and never passed; check why before relying on it.
- Lint / type check: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m ruff check memory/ backend/tests/memory/ --output-format con…` has failed 4x and never passed; check why before relying on it.
- Build: `$env:PATH = "D:\agentic_projects\autonodesk-ai\tools\node-v22.24.0-win-x64;$env:PATH"; Set-Location D:\agentic_projects…` works here (passed 3x, last 2026-12-23). Use it to verify changes.
- Build: `$env:PATH = "D:\agentic_projects\autonodesk-ai\tools\node-v22.24.0-win-x64;" + $env:PATH; npm run build 2>&1 | Select-O…` works here (passed 1x, last 2026-12-23). Use it to verify changes.

## Security (Euron Code's quick scan, .euron/security/assessment.md)
- This code base has had: html inserted without escaping (xss) (SEC050). Render text, or sanitise the HTML (DOMPurify / bleach) before inserting it. Do not add more; fix the existing ones when you touch those files.
