"""Phase 03: separations table (stems cache) and tracks.separation_id.

Revision ID: 0003_separations
Revises: 0002_import_and_markers
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_separations"
down_revision = "0002_import_and_markers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "separations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_track_id",
            sa.String(36),
            sa.ForeignKey("tracks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("model_id", sa.String(64), nullable=False),
        sa.Column("model_version", sa.String(32), nullable=False),
        sa.Column("model_sha256", sa.String(64), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=False),
        sa.Column("cache_key", sa.String(64), nullable=False),
        sa.Column("relative_dir", sa.Text(), nullable=False),
        sa.Column("device", sa.String(16), nullable=False),
        sa.Column("processing_s", sa.Float(), nullable=False),
        sa.Column("output_gain", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_separations_project_id", "separations", ["project_id"])
    op.create_index("ix_separations_cache_key", "separations", ["cache_key"])

    with op.batch_alter_table("tracks") as batch:
        batch.add_column(sa.Column("separation_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_tracks_separation_id", "separations", ["separation_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_tracks_separation_id", ["separation_id"])


def downgrade() -> None:
    with op.batch_alter_table("tracks") as batch:
        batch.drop_index("ix_tracks_separation_id")
        batch.drop_constraint("fk_tracks_separation_id", type_="foreignkey")
        batch.drop_column("separation_id")
    op.drop_index("ix_separations_cache_key", table_name="separations")
    op.drop_index("ix_separations_project_id", table_name="separations")
    op.drop_table("separations")
