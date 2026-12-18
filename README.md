# Alcovia AI Assistant Tool Layer

HTTP tool-layer service exposing eight tools (`POST /tools/<name>`), tool discovery (`GET /tools`), and reset (`POST /reset`) backed by SQLite (SQLAlchemy 2.x declarative models), Pydantic v2, and FastAPI. Targets Python 3.12+ (tested on Python `3.13.5` in `.venv`).

## Setup & Run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --workers 1 --port 8000
```

Alternatively, run `.\.venv\Scripts\python.exe -m app.main` (which starts single-worker Uvicorn on `0.0.0.0` using the `PORT` env var, defaulting to `8000`; Uvicorn's CLI uses `--port <port>` instead of `PORT`). Base URL: `http://127.0.0.1:8000`. Data paths resolve from `PROJECT_ROOT` in `app/config.py`, so any working directory (`app/`, parent folder) loads `data/` correctly as long as `--app-dir <repo_root>` or `PYTHONPATH=<repo_root>` lets Python import `app`. Lifespan startup seeds SQLite automatically.

## Tests & Static Checks

Install dev dependencies with `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`, then run:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy --strict app tests
```

## Data Findings

- `meta.json` sets `"now"` to `2026-12-21T10:00:00+05:30` (used for all clock checks).
- `students.json` (15): `ST011` has `" aarav khanna"` (normalised to `"Aarav Khanna"`); `ST013` is `paused`; `ST005`/`ST006` share parent `P004` with different coaches; `ST008` has two parents (`P006`, `P007`).
- `sessions.json` (69 -> 68 unique): duplicate `S057` removed; `S007`/`S008` use UTC `Z`; `S006` is past-dated `scheduled` and is returned under `status="past"` with its recorded `"scheduled"` status intact (unconfirmed outcome); `S010` stores prompt-injection text verbatim in coach-only `internal_note`; `S012` has a family-sensitive `internal_note`; `S068` is scheduled on `2027-01-03`.
- `progress_logs.json` (57): `L010` uses `"st003"`; `L006`/`L023`/`L042` use day-first `DD/MM/YYYY`; `L057` contradicts `ST002-G1-M2` (`done`)—`get_roadmap` returns the recorded `"done"` status unchanged and flags the discrepancy in a separate `conflicts` list.
- `roadmaps.json` (14): `ST015` has no roadmap yet.
- `faqs.json` (24): superseded pairs (`F002`/`F017`, `F003`/`F018`) and coach-only internal entries (`F020`, `F021`).

## Assumptions & Decisions

- **Winter break:** `2026-12-30` to `2027-01-03` IST **inclusive**—moving any session onto `30 Dec`–`3 Jan` is refused (`400`), while `S068` (currently on `3 Jan`) can be moved to a date outside the break (`2027-01-04` onward).
- **Reschedule rules:** `12h` notice is measured from original session start (`S007` refused). The monthly cap of `3` per student per IST calendar month uses `actions_log.jsonl` as its source of truth, counts only successful `reschedule_session` entries by their IST action timestamp (not target session date), and is shared across teen, parent, and coach callers. `new_datetime` missing an offset returns `422 needs_clarification`; malformed datetimes return `400 invalid_request`.
- **Paused students (`ST013`):** Reads, `escalate_to_coach`, and `log_feedback` are allowed; `reschedule_session` is refused (`400`).
- **Teen escalations & parent feedback:** `escalate_to_coach` and `log_feedback` accept any in-scope caller (teens for themselves, linked parents for their child, assigned coaches for assigned students). `log_feedback` stores raw text (including `<script>`/HTML) verbatim without rendering HTML; any future UI displaying logs must escape on output.
- **Coach-only fields (`list_sessions`, `reschedule_session`, `get_progress`):** Coach callers receive `mentor_id` and `internal_note` on session responses (including `reschedule_session`) and `logged_by` on `get_progress`; parent and teen responses omit them.
- **FAQ search & deduplication (`REQ-5.5.3`):** Duplicate questions return only the newest `updated_at` entry (`F017`, `F018`). Multi-term queries require every non-stopword term to match (filtering `_STOPWORDS` in `app/tools/search_faqs.py`: `a, an, are, can, do, does, for, how, i, if, in, is, my, of, on, the, there, to, what, when, where, with`, falling back to all tokens if none remain), so `"retention discount"` returns `[]` to families rather than guessing `F015`.
- **Storage, IDs & reset:** `app/db/tables.py` defines `escalations` (`T-XXXX`) and `feedback` (`FB-XXXX`) SQLite tables alongside `actions_log.jsonl`. `POST /reset` reloads `data/*.json`, truncates `escalations` and `feedback`, and deletes `actions_log.jsonl`; calling `load_all` without `POST /reset` does not clear reschedule history in `actions_log.jsonl`.
- **Dates & access:** Legacy `DD/MM/YYYY` dates in source JSON (`L006`, `L023`, `L042`) are parsed day-first on load; `get_progress` API request filters require strict `YYYY-MM-DD` (`12/12/2026` returns `400`). Known callers get `403 forbidden` for out-of-scope targets and `404 not_found` for missing targets (verified in `tests/test_privacy.py` not to leak names, phones, emails, or statuses); access checks run before argument validation.

## Documented Deviations from `sample_calls.json` & Known Limits

1. **Deviations from `sample_calls.json`:** `get_roadmap` includes `conflicts` on `ST002` (flagging `L057`) and `message` with `goals: []` on `ST015`; coach responses include `mentor_id`/`internal_note` (`list_sessions`, `reschedule_session`) and `logged_by` (`get_progress`), all omitted for families; `POST /reset` also reports `"student_parents": 16` alongside the core table counts so association-table reset is verified.
2. **Known limits:** The service must run with a single worker (`--workers 1`); concurrent requests across multiple OS processes are not coordinated by `threading.RLock` for `actions_log.jsonl`, monthly reschedule caps, or `T-XXXX`/`FB-XXXX` IDs. `ctx.db.commit()` runs before `append_action_log()`, so an I/O failure appending `actions_log.jsonl` after commit can leave SQLite updated without a matching log line.
