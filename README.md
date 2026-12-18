# Alcovia SDE Intern Take-Home

Take-home assignment for the SDE Intern (AI Agents & Internal Systems) role at Alcovia.

- [ASSIGNMENT.md](ASSIGNMENT.md): the brief. Start here.
- `data/`: the dataset you build on (read-only).

Do not open pull requests against this repo. Build in your own repository and send us the link.

## SQLite Data Layer (SQLAlchemy 2.x)

Targets Python 3.12+ (tested on Python `3.13.5` in `.venv`).

### Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
```

### Run the Loader

```powershell
.\.venv\Scripts\python.exe -m app.db.load
```

This validates and normalises the canonical JSON files in `data/` with Pydantic v2, loads them into `build/alcovia.db` via SQLAlchemy 2.x declarative models in a single transaction, and writes a summary report to `build/load_report.txt`.

### Run Tests and Static Checks

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy --strict app tests
```
