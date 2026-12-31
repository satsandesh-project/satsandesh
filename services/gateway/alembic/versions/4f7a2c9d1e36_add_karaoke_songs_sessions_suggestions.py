"""add karaoke: songs (with their recordings), sessions and their songs, suggestions

Revision ID: 4f7a2c9d1e36
Revises: 8e3234dc9fc8
Create Date: 2026-12-07 00:00:00.000000

Bhajan karaoke sessions (contracts/chat/karaoke.py, app/db/karaoke.py). A song's recording is kept
in the database so it survives a host whose disk is wiped on restart.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4f7a2c9d1e36"
down_revision: str | Sequence[str] | None = "8e3234dc9fc8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "karaoke_songs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("duration_s", sa.Float(), nullable=False),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("audio", sa.LargeBinary(), nullable=True),
        sa.Column("audio_type", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 120", name="ck_karaoke_songs_title"),
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="ck_karaoke_songs_language"),
        sa.CheckConstraint("duration_s > 0", name="ck_karaoke_songs_duration"),
        sa.CheckConstraint(
            "(audio IS NULL) = (audio_type IS NULL)", name="ck_karaoke_songs_audio_and_type"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "karaoke_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_early", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 120", name="ck_karaoke_sessions_title"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_karaoke_sessions_start_at", "karaoke_sessions", ["start_at"])
    op.create_table(
        "karaoke_session_songs",
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("song_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["karaoke_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["song_id"], ["karaoke_songs.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("session_id", "position"),
    )
    op.create_table(
        "karaoke_suggestions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("suggested_by", sa.UUID(), nullable=False),
        sa.Column("decided_by", sa.UUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined')", name="ck_karaoke_suggestions_status"
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 120", name="ck_karaoke_suggestions_title"
        ),
        sa.CheckConstraint("char_length(note) <= 500", name="ck_karaoke_suggestions_note"),
        sa.CheckConstraint(
            "(status = 'pending') = (decided_at IS NULL)", name="ck_karaoke_suggestions_decided"
        ),
        sa.ForeignKeyConstraint(["suggested_by"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("karaoke_suggestions")
    op.drop_table("karaoke_session_songs")
    op.drop_index("ix_karaoke_sessions_start_at", table_name="karaoke_sessions")
    op.drop_table("karaoke_sessions")
    op.drop_table("karaoke_songs")
