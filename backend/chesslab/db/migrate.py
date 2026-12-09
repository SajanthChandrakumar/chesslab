"""Programmatic Alembic migration runner for CLI and tests."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine


def _build_alembic_config(database_url: str) -> Config:
    migrations_dir = Path(__file__).resolve().parent / "migrations"
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations_dir))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def upgrade_database(database_url: str, *, revision: str = "head") -> None:
    """Apply Alembic migrations up to `revision` for the given database URL."""
    cfg = _build_alembic_config(database_url)
    command.upgrade(cfg, revision)


def upgrade_connection(engine: Engine, *, revision: str = "head") -> None:
    """Apply Alembic migrations directly on an existing SQLAlchemy Engine."""
    cfg = _build_alembic_config(str(engine.url))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)


def downgrade_database(database_url: str, *, revision: str = "base") -> None:
    """Downgrade Alembic migrations (primarily for migration round-trip testing)."""
    cfg = _build_alembic_config(database_url)
    command.downgrade(cfg, revision)
