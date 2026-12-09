"""SQLAlchemy engine and session management with strict SQLite WAL PRAGMAs."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database)
        db_path.parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(
    database_url: str,
    *,
    busy_timeout_ms: int = 5000,
    echo: bool = False,
) -> Engine:
    """Create a SQLAlchemy Engine configured for SQLite WAL mode and FK enforcement."""
    _ensure_sqlite_parent_dir(database_url)
    is_memory = make_url(database_url).database in (None, "", ":memory:")

    engine = create_engine(
        database_url,
        echo=echo,
        future=True,
        connect_args={
            "timeout": max(1.0, busy_timeout_ms / 1000.0),
            "isolation_level": None,  # explicit SQLite BEGIN / BEGIN IMMEDIATE control
        },
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            if not is_memory:
                cursor.execute("PRAGMA journal_mode = WAL;")
            cursor.execute("PRAGMA synchronous = NORMAL;")
            cursor.execute("PRAGMA foreign_keys = ON;")
            cursor.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
            cursor.execute("PRAGMA temp_store = MEMORY;")
        finally:
            cursor.close()

    @event.listens_for(engine, "begin")
    def _do_begin(conn: Any) -> None:
        mode = conn.info.get("sqlite_begin_mode", "DEFERRED")
        if mode == "IMMEDIATE":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.exec_driver_sql("BEGIN")

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured SQLAlchemy Session factory."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def begin_immediate(engine: Engine) -> Iterator[Session]:
    """Open an atomic SQLite write transaction using BEGIN IMMEDIATE.

    Prevents DEFERRED read-to-write lock upgrade deadlocks under concurrent access.
    Commits atomically on normal exit and rolls back completely on any exception.
    """
    with engine.connect() as conn:
        conn.info["sqlite_begin_mode"] = "IMMEDIATE"
        try:
            with Session(bind=conn, autoflush=False, expire_on_commit=False) as session:
                with session.begin():
                    yield session
        finally:
            conn.info.pop("sqlite_begin_mode", None)


def get_sqlite_pragmas(engine: Engine) -> dict[str, Any]:
    """Inspect active SQLite PRAGMAs for diagnostics and tests."""
    with engine.connect() as conn:
        journal_mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
        foreign_keys = conn.execute(text("PRAGMA foreign_keys;")).scalar()
        synchronous = conn.execute(text("PRAGMA synchronous;")).scalar()
        busy_timeout = conn.execute(text("PRAGMA busy_timeout;")).scalar()
    return {
        "journal_mode": journal_mode,
        "foreign_keys": foreign_keys,
        "synchronous": synchronous,
        "busy_timeout": busy_timeout,
    }
