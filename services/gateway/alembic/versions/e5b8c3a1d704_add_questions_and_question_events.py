"""add questions and question_events: a listener's question to the speaker

Revision ID: e5b8c3a1d704
Revises: 4f7a2c9d1e36
Create Date: 2026-12-11 00:00:00.000000

Decisions: OPEN_QUESTIONS.md, "a listener's question to the speaker", D1, D4, D5, D6. The
database holds on its own: the order (`ticket` is an identity column, so two questions arriving at
once cannot tie), one open question per asker per satsang (a partial unique index), only legal
status moves (a trigger, as `sessions` has), and that a status and its timestamps agree.

`question_events` is the question's own append-only trail. `moderation_events.message_id` is NOT
NULL and that table is M4's, so it is not widened: nothing in it changes. The purge setting is the
same transaction-local one `moderation_events` honours (`app.allow_audit_purge`), for the same two
reasons: erasing a person's data, and the test fixtures' cleanup.

Table names follow the Week 11 phase 7 brief (`questions`, `question_events`); the design
note D4 called them `satsang_questions` and `satsang_question_events`.

Follows 4f7a2c9d1e36 (M1's karaoke tables, #187), `main`'s head when it was re-pointed; it was written
after 8e3234dc9fc8. #171 (d3a9f1c27b58), #190 (M1) and #196 (M4) add migrations too: whichever
merges later re-points its `down_revision` and prints `alembic heads`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b8c3a1d704"
down_revision: str | Sequence[str] | None = "4f7a2c9d1e36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TRANSITION_FUNCTION = """
CREATE FUNCTION questions_check_status_transition() RETURNS trigger AS $$
BEGIN
    IF NOT (
        (OLD.status = 'received' AND NEW.status IN
            ('queued', 'held', 'blocked', 'failed', 'withdrawn', 'unanswered'))
        OR (OLD.status = 'queued' AND NEW.status IN ('answered', 'unanswered'))
    ) THEN
        RAISE EXCEPTION 'illegal question status transition: % -> %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

_APPEND_ONLY_FUNCTION = """
CREATE FUNCTION question_events_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE')
       AND current_setting('app.allow_audit_purge', true) = 'on' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'question_events is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "questions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("asker_id", sa.UUID(), nullable=False),
        sa.Column("ticket", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("status", sa.Text(), server_default="received", nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("media_object_id", sa.UUID(), nullable=True),
        sa.Column("source_language", sa.Text(), nullable=True),
        sa.Column("pivot_text_en", sa.Text(), nullable=True),
        sa.Column("speaker_language", sa.Text(), nullable=True),
        sa.Column("speaker_text", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('received', 'queued', 'answered', 'unanswered', 'held', 'blocked', "
            "'failed', 'withdrawn')",
            name="ck_questions_status",
        ),
        sa.CheckConstraint("kind IN ('text', 'voice')", name="ck_questions_kind"),
        sa.CheckConstraint(
            "kind <> 'text' OR (text IS NOT NULL AND media_object_id IS NULL "
            "AND char_length(text) BETWEEN 1 AND 300)",
            name="ck_questions_text_kind_shape",
        ),
        sa.CheckConstraint(
            "kind <> 'voice' OR text IS NULL OR char_length(text) BETWEEN 1 AND 2000",
            name="ck_questions_voice_text_length",
        ),
        sa.CheckConstraint(
            "source_language IS NULL OR source_language ~ '^[a-z]{2,3}$'",
            name="ck_questions_source_language",
        ),
        sa.CheckConstraint(
            "speaker_language IS NULL OR speaker_language ~ '^[a-z]{2,3}$'",
            name="ck_questions_speaker_language",
        ),
        sa.CheckConstraint(
            "(speaker_language IS NULL) = (speaker_text IS NULL)",
            name="ck_questions_speaker_fields_together",
        ),
        sa.CheckConstraint(
            "status NOT IN ('queued', 'answered') OR speaker_text IS NOT NULL",
            name="ck_questions_queued_needs_speaker_text",
        ),
        sa.CheckConstraint(
            "(status NOT IN ('queued', 'answered') OR queued_at IS NOT NULL) AND "
            "(status NOT IN ('received', 'held', 'blocked', 'failed', 'withdrawn') "
            "OR queued_at IS NULL)",
            name="ck_questions_queued_at",
        ),
        sa.CheckConstraint(
            "(status = 'answered') = (answered_at IS NOT NULL)",
            name="ck_questions_answered_at_iff_answered",
        ),
        sa.CheckConstraint(
            "(status NOT IN ('received', 'queued')) = (closed_at IS NOT NULL)",
            name="ck_questions_closed_at_iff_settled",
        ),
        sa.CheckConstraint(
            "(queued_at IS NULL OR queued_at >= created_at) "
            "AND (closed_at IS NULL OR closed_at >= created_at) "
            "AND (answered_at IS NULL OR queued_at IS NULL OR answered_at >= queued_at)",
            name="ck_questions_time_order",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["asker_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["media_object_id"], ["media_objects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "ticket", name="uq_questions_session_ticket"),
    )
    op.create_index(
        "uq_questions_one_open_per_asker",
        "questions",
        ["session_id", "asker_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('received', 'queued')"),
    )
    op.create_index(
        "ix_questions_session_status_ticket", "questions", ["session_id", "status", "ticket"]
    )
    op.create_index("ix_questions_asker_session", "questions", ["asker_id", "session_id"])
    op.create_index(
        "ix_questions_media_object_id",
        "questions",
        ["media_object_id"],
        postgresql_where=sa.text("media_object_id IS NOT NULL"),
    )
    op.execute(_TRANSITION_FUNCTION)
    op.execute(
        """
        CREATE TRIGGER trg_questions_status_transition
        BEFORE UPDATE OF status ON questions
        FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
        EXECUTE FUNCTION questions_check_status_transition()
        """
    )

    op.create_table(
        "question_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("question_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("actor_kind", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("notice_text", sa.Text(), nullable=True),
        sa.Column("notice_language", sa.Text(), nullable=True),
        sa.Column("policy_version", sa.Text(), nullable=False),
        sa.Column("model_version", sa.Text(), nullable=True),
        sa.Column("degraded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("degraded_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "actor_kind IN ('classifier', 'system')", name="ck_question_events_actor_kind"
        ),
        sa.CheckConstraint(
            "label IN ('A_DEVOTIONAL', 'B_ORGANIZATIONAL', 'C_PERSONAL', "
            "'D_DISPUTATIONAL', 'E_HARMFUL')",
            name="ck_question_events_label",
        ),
        sa.CheckConstraint(
            "action IN ('ALLOW', 'NUDGE', 'HOLD', 'BLOCK')", name="ck_question_events_action"
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_question_events_confidence_range",
        ),
        sa.CheckConstraint(
            "actor_kind = 'classifier' OR (confidence IS NULL AND model_version IS NULL)",
            name="ck_question_events_only_classifier_has_model_opinion",
        ),
        sa.CheckConstraint(
            "NOT degraded OR actor_kind = 'classifier'",
            name="ck_question_events_degraded_only_classifier",
        ),
        sa.CheckConstraint(
            "degraded_reason IS NULL OR (degraded AND degraded_reason IN "
            "('text_only', 'tts_skipped', 'model_fallback', 'rate_limited'))",
            name="ck_question_events_degraded_reason",
        ),
        sa.CheckConstraint(
            "note IS NULL OR length(note) <= 2000", name="ck_question_events_note_length"
        ),
        sa.ForeignKeyConstraint(["question_id"], ["questions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_question_events_question_id_seq", "question_events", ["question_id", "seq"])
    op.execute(_APPEND_ONLY_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_question_events_no_row_change "
        "BEFORE UPDATE OR DELETE ON question_events "
        "FOR EACH ROW EXECUTE FUNCTION question_events_append_only()"
    )
    op.execute(
        "CREATE TRIGGER trg_question_events_no_truncate "
        "BEFORE TRUNCATE ON question_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION question_events_append_only()"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TRIGGER trg_question_events_no_truncate ON question_events")
    op.execute("DROP TRIGGER trg_question_events_no_row_change ON question_events")
    op.execute("DROP FUNCTION question_events_append_only()")
    op.drop_table("question_events")
    op.drop_table("questions")  # takes the status trigger with it
    op.execute("DROP FUNCTION questions_check_status_transition()")
