"""Export stage (ADR-022): export_history accepts the M4A (AAC) format.

SQLite cannot change a CHECK constraint in place, so the table is rebuilt (create, copy, drop,
rename) with the same columns and index. Nothing references export_history, and
`upgrade_to_head` keeps foreign keys off during migrations, so the copy keeps every row.

Revision ID: 0005_export_m4a
Revises: 0004_track_mix
"""

from __future__ import annotations

from alembic import op

revision = "0005_export_m4a"
down_revision = "0004_track_mix"
branch_labels = None
depends_on = None


def _rebuild(formats: str) -> None:
    op.execute(
        f"""CREATE TABLE export_history_new (
            id VARCHAR(36) NOT NULL,
            project_id VARCHAR(36) NOT NULL,
            export_type VARCHAR(16) NOT NULL,
            format VARCHAR(8) NOT NULL,
            params_json TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            created_at DATETIME NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
            CONSTRAINT ck_export_format CHECK (format IN ({formats}))
        )"""
    )
    op.execute(
        "INSERT INTO export_history_new (id, project_id, export_type, format, params_json, relative_path, created_at) "
        "SELECT id, project_id, export_type, format, params_json, relative_path, created_at FROM export_history"
    )
    op.execute("DROP TABLE export_history")
    op.execute("ALTER TABLE export_history_new RENAME TO export_history")
    op.execute("CREATE INDEX ix_export_history_project_id ON export_history (project_id)")


def upgrade() -> None:
    _rebuild("'wav','flac','mp3','m4a'")


def downgrade() -> None:
    op.execute("DELETE FROM export_history WHERE format = 'm4a'")
    _rebuild("'wav','flac','mp3'")
