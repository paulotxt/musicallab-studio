"""Phase 02: track playback/peaks paths and original filename; markers table.

Revision ID: 0002_import_and_markers
Revises: 0001_initial
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_import_and_markers"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("tracks") as batch:
        batch.add_column(sa.Column("original_filename", sa.Text(), nullable=True))
        batch.add_column(sa.Column("playback_relative_path", sa.Text(), nullable=True))
        batch.add_column(sa.Column("peaks_relative_path", sa.Text(), nullable=True))

    op.create_table(
        "markers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("time_s", sa.Float(), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("time_s >= 0", name="ck_markers_time"),
    )
    op.create_index("ix_markers_project_time", "markers", ["project_id", "time_s"])


def downgrade() -> None:
    op.drop_index("ix_markers_project_time", table_name="markers")
    op.drop_table("markers")
    with op.batch_alter_table("tracks") as batch:
        batch.drop_column("peaks_relative_path")
        batch.drop_column("playback_relative_path")
        batch.drop_column("original_filename")
