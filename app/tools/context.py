"""Shared runtime context passed to every tool handler."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session as OrmSession

from app.access import CallerScope


@dataclass(frozen=True)
class ToolContext:
    """Per-request database session, caller scope, and runtime paths."""

    db: OrmSession
    scope: CallerScope
    data_dir: Path
    actions_log_path: Path
