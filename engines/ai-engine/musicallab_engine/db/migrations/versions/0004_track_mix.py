"""Phase 04: mixer channel state on tracks (gain_db, pan, muted, soloed).

Plain `ALTER TABLE ADD COLUMN` (constant default + column CHECK) instead of a batch rebuild: the
table and its rows stay in place, so nothing that references `tracks` (separations, stems) is
touched. See also `upgrade_to_head`, which keeps foreign keys off during any migration.

Revision ID: 0004_track_mix
Revises: 0003_separations
"""

from __future__ import annotations

from alembic import op

revision = "0004_track_mix"
down_revision = "0003_separations"
branch_labels = None
depends_on = None

COLUMNS = (
    "gain_db FLOAT NOT NULL DEFAULT 0 CONSTRAINT ck_tracks_gain_db CHECK (gain_db BETWEEN -60.0 AND 6.0)",
    "pan FLOAT NOT NULL DEFAULT 0 CONSTRAINT ck_tracks_pan CHECK (pan BETWEEN -1 AND 1)",
    "muted BOOLEAN NOT NULL DEFAULT 0",
    "soloed BOOLEAN NOT NULL DEFAULT 0",
)


def upgrade() -> None:
    for column in COLUMNS:
        op.execute(f"ALTER TABLE tracks ADD COLUMN {column}")


def downgrade() -> None:
    for name in ("soloed", "muted", "pan", "gain_db"):
        op.execute(f"ALTER TABLE tracks DROP COLUMN {name}")
