"""Applies Alembic migrations programmatically (no alembic.ini needed, works inside PyInstaller)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


class MigrationIntegrityError(RuntimeError):
    """A migration left rows that violate a foreign key; nothing was committed."""


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def upgrade_to_head(engine: Engine) -> None:
    """Runs pending migrations with foreign keys off, then checks every key before committing.

    SQLite batch migrations rebuild a table (copy, drop, rename). With foreign keys on, dropping the
    old table runs ON DELETE CASCADE on every row that references it — e.g. rebuilding `tracks`
    would delete every separation and stem. `PRAGMA foreign_keys` only works outside a transaction,
    so it is switched off on this connection before the migration transaction starts.
    """
    config = alembic_config()
    heads = set(ScriptDirectory.from_config(config).get_heads())
    with engine.connect() as connection:
        current = set(MigrationContext.configure(connection).get_current_heads())
        connection.commit()
        if current == heads:
            return  # nothing pending: no FK window and no check on a normal start
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            with connection.begin():
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
                violations = connection.exec_driver_sql("PRAGMA foreign_key_check").all()
                if violations:
                    raise MigrationIntegrityError(f"Foreign key violations after migration: {violations[:5]}")
        finally:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
