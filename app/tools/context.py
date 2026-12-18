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

    @property
    def target_student_id(self) -> str:
        """Return the canonical student_id already resolved by check_access."""
        if self.scope.target_student_id is None:
            raise RuntimeError("Target student_id was not resolved by check_access")
        return self.scope.target_student_id

    @property
    def target_session_id(self) -> str:
        """Return the canonical session_id already resolved by check_access."""
        if self.scope.target_session_id is None:
            raise RuntimeError("Target session_id was not resolved by check_access")
        return self.scope.target_session_id
