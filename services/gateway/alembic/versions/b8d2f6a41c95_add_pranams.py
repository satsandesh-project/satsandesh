"""add pranams, pranam_words and pranam_events (the Pranam Wall)

Revision ID: b8d2f6a41c95
Revises: 9c4e7a1b3d52
Create Date: 2026-12-29

The rules these tables hold on their own are described in app/db/pranams.py. An "announcement sent to
several circles" is several `messages` rows with the same author, text and time, so a pranam is filed
under ONE of them (`pranam_announcement_id`), which is what lets a unique index say "one live pranam
per person per announcement".
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8d2f6a41c95"
down_revision: str | Sequence[str] | None = "9c4e7a1b3d52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The copies are matched as app/digest.py::_announcements matches them. The smallest id stands for
# all of them: stable, because every copy is written in one transaction and none is ever hard-deleted.
_ANNOUNCEMENT_ID_FUNCTION = """
CREATE FUNCTION pranam_announcement_id(copy uuid) RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT COALESCE(
        (SELECT m.id
           FROM messages o
           JOIN messages m ON m.author_id = o.author_id AND m.created_at = o.created_at
                AND m.text = o.text AND m.kind = 'text'
           JOIN circles c ON c.id = m.target_circle_id AND c.kind = 'announcement'
          WHERE o.id = copy AND o.kind = 'text'
          ORDER BY m.id
          LIMIT 1),
        copy)
$$
"""

_ROW_FUNCTION = """
CREATE FUNCTION pranams_check_row() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.status <> 'received' THEN
        RAISE EXCEPTION 'a pranam starts as received, not %', NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.message_id <> pranam_announcement_id(NEW.message_id) THEN
        RAISE EXCEPTION 'a pranam is filed under the first copy of its announcement'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

_TRANSITION_FUNCTION = """
CREATE FUNCTION pranams_check_status_transition() RETURNS trigger AS $$
BEGIN
    IF NOT (
        (OLD.status = 'received' AND NEW.status IN ('waiting', 'withdrawn'))
        OR (OLD.status = 'waiting' AND NEW.status IN ('shown', 'declined', 'withdrawn'))
        OR (OLD.status = 'shown' AND NEW.status IN ('removed', 'withdrawn'))
        OR (OLD.status IN ('declined', 'removed') AND NEW.status = 'withdrawn')
    ) THEN
        RAISE EXCEPTION 'illegal pranam status transition: % -> %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

_APPEND_ONLY_FUNCTION = """
CREATE FUNCTION pranam_events_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'TRUNCATE')
       AND current_setting('app.allow_audit_purge', true) = 'on' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'pranam_events is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql
"""


def _timestamp(name: str, *, nullable: bool = False) -> sa.Column:
    default = None if nullable else sa.text("now()")
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=nullable)


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(_ANNOUNCEMENT_ID_FUNCTION)
    op.create_table(
        "pranams",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("client_request_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.Text(), server_default="received", nullable=False),
        sa.Column("media_object_id", sa.UUID(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("transcript", sa.Text(), nullable=True),
        sa.Column("source_language", sa.Text(), nullable=True),
        sa.Column("pivot_text_en", sa.Text(), nullable=True),
        sa.Column("show_words", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _timestamp("created_at"),
        _timestamp("decided_at", nullable=True),
        sa.Column("decided_by", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "status IN ('received', 'waiting', 'shown', 'declined', 'removed', 'withdrawn')",
            name="ck_pranams_status",
        ),
        sa.CheckConstraint("duration_ms BETWEEN 1000 AND 15000", name="ck_pranams_duration"),
        sa.CheckConstraint(
            "source_language IS NULL OR source_language ~ '^[a-z]{2,3}$'",
            name="ck_pranams_source_language",
        ),
        sa.CheckConstraint(
            "status NOT IN ('shown', 'declined', 'removed') OR decided_by IS NOT NULL",
            name="ck_pranams_decided_needs_a_person",
        ),
        sa.CheckConstraint(
            "status NOT IN ('received', 'waiting') OR decided_by IS NULL",
            name="ck_pranams_undecided_has_no_decider",
        ),
        sa.CheckConstraint(
            "(decided_by IS NULL) = (decided_at IS NULL)", name="ck_pranams_decided_together"
        ),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["media_object_id"], ["media_objects.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("author_id", "client_request_id", name="uq_pranams_author_request"),
    )
    op.create_index(
        "uq_pranams_one_live",
        "pranams",
        ["author_id", "message_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('received', 'waiting', 'shown')"),
    )
    op.create_index("ix_pranams_message_status", "pranams", ["message_id", "status"])
    op.create_index("ix_pranams_status_created", "pranams", ["status", "created_at"])
    op.create_index("ix_pranams_author_created", "pranams", ["author_id", "created_at"])
    op.create_index(
        "ix_pranams_media_object_id",
        "pranams",
        ["media_object_id"],
        postgresql_where=sa.text("media_object_id IS NOT NULL"),
    )
    op.execute(_ROW_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_pranams_row BEFORE INSERT OR UPDATE OF message_id ON pranams "
        "FOR EACH ROW EXECUTE FUNCTION pranams_check_row()"
    )
    op.execute(_TRANSITION_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_pranams_status_transition BEFORE UPDATE OF status ON pranams "
        "FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status) "
        "EXECUTE FUNCTION pranams_check_status_transition()"
    )

    op.create_table(
        "pranam_words",
        sa.Column("pranam_id", sa.UUID(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="ck_pranam_words_language"),
        sa.ForeignKeyConstraint(["pranam_id"], ["pranams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("pranam_id", "language"),
    )

    op.create_table(
        "pranam_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("pranam_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("actor_kind", sa.Text(), nullable=False),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("policy_version", sa.Text(), nullable=True),
        sa.Column("model_version", sa.Text(), nullable=True),
        sa.Column("degraded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("degraded_reason", sa.Text(), nullable=True),
        _timestamp("created_at"),
        sa.CheckConstraint(
            "(actor_kind = 'classifier' AND what = 'advised') "
            "OR (actor_kind = 'system' AND what = 'noted') "
            "OR (actor_kind = 'moderator' AND what IN ('approved', 'declined', 'removed'))",
            name="ck_pranam_events_who_what",
        ),
        sa.CheckConstraint(
            "(actor_kind = 'moderator') = (actor_id IS NOT NULL)",
            name="ck_pranam_events_moderator_is_named",
        ),
        sa.CheckConstraint(
            "(what IN ('declined', 'removed')) = (reason IS NOT NULL)",
            name="ck_pranam_events_why",
        ),
        sa.CheckConstraint(
            "reason IS NULL OR reason IN "
            "('unclear', 'not_a_pranam', 'hurtful', 'private_details', 'other')",
            name="ck_pranam_events_reason",
        ),
        sa.CheckConstraint(
            "(actor_kind = 'classifier') = (label IS NOT NULL) "
            "AND (label IS NULL) = (action IS NULL)",
            name="ck_pranam_events_only_classifier_advises",
        ),
        sa.CheckConstraint(
            "label IS NULL OR label IN ('A_DEVOTIONAL', 'B_ORGANIZATIONAL', 'C_PERSONAL', "
            "'D_DISPUTATIONAL', 'E_HARMFUL')",
            name="ck_pranam_events_label",
        ),
        sa.CheckConstraint(
            "action IS NULL OR action IN ('ALLOW', 'NUDGE', 'HOLD', 'BLOCK')",
            name="ck_pranam_events_action",
        ),
        sa.CheckConstraint(
            "actor_kind = 'classifier' OR (confidence IS NULL AND model_version IS NULL "
            "AND NOT degraded AND degraded_reason IS NULL)",
            name="ck_pranam_events_only_classifier_has_model_opinion",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_pranam_events_confidence_range",
        ),
        sa.CheckConstraint(
            "note IS NULL OR length(note) <= 2000", name="ck_pranam_events_note_length"
        ),
        sa.ForeignKeyConstraint(["pranam_id"], ["pranams.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pranam_events_pranam_id_seq", "pranam_events", ["pranam_id", "seq"])
    op.execute(_APPEND_ONLY_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_pranam_events_no_row_change BEFORE UPDATE OR DELETE ON pranam_events "
        "FOR EACH ROW EXECUTE FUNCTION pranam_events_append_only()"
    )
    op.execute(
        "CREATE TRIGGER trg_pranam_events_no_truncate BEFORE TRUNCATE ON pranam_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION pranam_events_append_only()"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("pranam_events")  # takes its two triggers with it
    op.execute("DROP FUNCTION pranam_events_append_only()")
    op.drop_table("pranam_words")
    op.drop_table("pranams")  # takes its two triggers with it
    op.execute("DROP FUNCTION pranams_check_status_transition()")
    op.execute("DROP FUNCTION pranams_check_row()")
    op.execute("DROP FUNCTION pranam_announcement_id(uuid)")
