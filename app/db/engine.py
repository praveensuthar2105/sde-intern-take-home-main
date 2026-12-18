"""SQLAlchemy engine and session factory configuration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker

from app.config import DB_PATH


def get_session_factory(db_path: Path = DB_PATH) -> sessionmaker[OrmSession]:
    """Create a SQLite engine with foreign keys enabled and return a session factory."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{db_path}")

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_conn: sqlite3.Connection, _record: object) -> None:
        # Disable sqlite3 implicit autocommit so DDL participates in BEGIN/ROLLBACK.
        dbapi_conn.isolation_level = None
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _begin_transaction(conn: Connection) -> None:
        conn.exec_driver_sql("BEGIN")

    # expire_on_commit=False keeps attributes readable after commit() during response serialisation.
    return sessionmaker(bind=engine, expire_on_commit=False)


def dispose_session_factory(factory: sessionmaker[OrmSession]) -> None:
    """Dispose the Engine bound to a session factory."""
    bind = factory.kw.get("bind")
    if isinstance(bind, Engine):
        bind.dispose()
