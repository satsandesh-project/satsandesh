"""add caption_cards and caption_renderings: the speaker's translated cards

Revision ID: c91e5f3a8d42
Revises: 7b2f9d4c1a86
Create Date: 2026-12-23 00:00:00.000000

Decisions: OPEN_QUESTIONS.md, "the speaker's translated cards" (W12-0), W12-1 (lifecycle), W12-3
(audio), W12-6 and W12-7 (visibility), W12-9 (limits). Two tables: a card is one row, and each of its
languages is a row of its own, so a render job that is killed and resumed makes only what is left
(`finish_rendering` is a guarded UPDATE). The database holds on its own that one card is up at a time
per satsang (a partial unique index), that a status and its times agree, and that a rendering that
says "no audio" has none. `seq` is an identity column: newest-first order must not depend on
`created_at` (one transaction's `now()`) or on the id (random inside a millisecond).

Follows 7b2f9d4c1a86 (the Thought for the Day tables), `main`'s head when it was written. Whichever
open migration merges later re-points its `down_revision`; `alembic heads` must print one.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c91e5f3a8d42"
down_revision: str | Sequence[str] | None = "7b2f9d4c1a86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "caption_cards",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("status", sa.Text(), server_default="preparing", nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source_language", sa.Text(), nullable=False),
        sa.Column("translatable", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("pivot_text_en", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("shown_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("visible_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('preparing', 'ready', 'shown', 'cleared')", name="ck_caption_cards_status"
        ),
        sa.CheckConstraint(
            "char_length(text) BETWEEN 1 AND 200", name="ck_caption_cards_text_length"
        ),
        sa.CheckConstraint(
            "source_language ~ '^[a-z]{2,3}$'", name="ck_caption_cards_source_language"
        ),
        sa.CheckConstraint(
            "pivot_text_en IS NULL OR char_length(pivot_text_en) > 0",
            name="ck_caption_cards_pivot_not_empty",
        ),
        sa.CheckConstraint(
            "(shown_at IS NULL) = (visible_at IS NULL) AND (shown_at IS NULL) = (expires_at IS NULL)",
            name="ck_caption_cards_shown_times_together",
        ),
        sa.CheckConstraint(
            "(status IN ('preparing', 'ready') AND shown_at IS NULL AND cleared_at IS NULL) "
            "OR (status = 'shown' AND shown_at IS NOT NULL AND cleared_at IS NULL) "
            "OR (status = 'cleared' AND cleared_at IS NOT NULL)",
            name="ck_caption_cards_status_and_times",
        ),
        sa.CheckConstraint(
            "(visible_at IS NULL OR visible_at >= shown_at) "
            "AND (expires_at IS NULL OR expires_at > visible_at) "
            "AND (cleared_at IS NULL OR shown_at IS NULL OR cleared_at >= shown_at)",
            name="ck_caption_cards_time_order",
        ),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("seq", name="uq_caption_cards_seq"),
    )
    op.create_index(
        "uq_caption_cards_one_shown",
        "caption_cards",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("status = 'shown'"),
    )
    op.create_index("ix_caption_cards_session_seq", "caption_cards", ["session_id", "seq"])
    op.create_index("ix_caption_cards_author_session", "caption_cards", ["author_id", "session_id"])

    op.create_table(
        "caption_renderings",
        sa.Column("card_id", sa.UUID(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("translated", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("audio_media_object_id", sa.UUID(), nullable=True),
        sa.Column("degraded_reason", sa.Text(), nullable=True),
        sa.Column("model_version_translate", sa.Text(), nullable=True),
        sa.Column("model_version_tts", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="ck_caption_renderings_language"),
        sa.CheckConstraint("status IN ('pending', 'done')", name="ck_caption_renderings_status"),
        sa.CheckConstraint(
            "(status = 'done') = (text IS NOT NULL AND char_length(text) > 0)",
            name="ck_caption_renderings_text_iff_done",
        ),
        sa.CheckConstraint(
            "(status = 'done') = (finished_at IS NOT NULL)",
            name="ck_caption_renderings_finished_at_iff_done",
        ),
        sa.CheckConstraint(
            "degraded_reason IS NULL OR degraded_reason IN "
            "('text_only', 'tts_skipped', 'model_fallback', 'rate_limited', 'render_down')",
            name="ck_caption_renderings_degraded_reason",
        ),
        sa.CheckConstraint(
            "degraded_reason IS NULL OR degraded_reason NOT IN ('text_only', 'tts_skipped') "
            "OR audio_media_object_id IS NULL",
            name="ck_caption_renderings_no_audio_reasons",
        ),
        sa.CheckConstraint(
            "translated OR audio_media_object_id IS NULL",
            name="ck_caption_renderings_untranslated_no_audio",
        ),
        sa.CheckConstraint(
            "status <> 'pending' OR (audio_media_object_id IS NULL AND degraded_reason IS NULL)",
            name="ck_caption_renderings_pending_is_bare",
        ),
        sa.ForeignKeyConstraint(
            ["audio_media_object_id"], ["media_objects.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["card_id"], ["caption_cards.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("card_id", "language"),
    )


def downgrade() -> None:
    """Downgrade schema: the renderings first (they reference the cards)."""
    op.drop_table("caption_renderings")
    op.drop_index("ix_caption_cards_author_session", table_name="caption_cards")
    op.drop_index("ix_caption_cards_session_seq", table_name="caption_cards")
    op.drop_index("uq_caption_cards_one_shown", table_name="caption_cards")
    op.drop_table("caption_cards")
