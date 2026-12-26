"""add library_items and library_files

Revision ID: c4a8e1f7b923
Revises: 7b2f9d4c1a86
Create Date: 2026-12-26

The Curated Sharing Library (contracts/chat/library.py): see app/db/library.py.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c4a8e1f7b923"
down_revision: str | Sequence[str] | None = "7b2f9d4c1a86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "library_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("titles", postgresql.JSONB(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("media_ref", sa.Text(), nullable=True),
        sa.Column(
            "karaoke_song_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("karaoke_songs.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("approved", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("approved_by", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "(kind IN ('image', 'greeting')"
            " AND media_ref IS NOT NULL AND karaoke_song_id IS NULL)"
            " OR (kind = 'bhajan' AND karaoke_song_id IS NOT NULL AND media_ref IS NULL)",
            name="ck_library_items_kind_target",
        ),
    )
    op.create_table(
        "library_files",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("library_files")
    op.drop_table("library_items")
