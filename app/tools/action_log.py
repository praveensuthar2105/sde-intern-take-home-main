"""Append-only JSONL action log helpers with process-level locking."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import IST

ACTION_LOCK = threading.RLock()


def read_action_log(log_path: Path) -> list[dict[str, Any]]:
    """Read all logged action records from actions_log.jsonl."""
    with ACTION_LOCK:
        if not log_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in log_path.read_text(encoding="utf-8").splitlines():
            cleaned = line.strip()
            if cleaned:
                entries.append(json.loads(cleaned))
        return entries


def append_action_log(log_path: Path, entry: dict[str, Any]) -> None:
    """Append a single JSON line for a successful action."""
    with ACTION_LOCK:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def count_monthly_reschedules(
    log_path: Path, student_id: str, year: int, month: int
) -> int:
    """Count successful reschedules for a student in the given IST calendar month."""
    count = 0
    for entry in read_action_log(log_path):
        if entry.get("tool") != "reschedule_session":
            continue
        if entry.get("student_id") != student_id:
            continue
        ts_raw = entry.get("timestamp")
        if not isinstance(ts_raw, str):
            continue
        ts_ist = datetime.fromisoformat(ts_raw).astimezone(IST)
        if ts_ist.year == year and ts_ist.month == month:
            count += 1
    return count
