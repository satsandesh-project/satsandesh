"""The `questions` and `question_events` tables: a listener's question to the speaker.

A separate module, like app/db/satsang.py, so the feature owns its storage. Decisions:
OPEN_QUESTIONS.md, "a listener's question to the speaker", D1 (lifecycle), D4 (its own audit
table), D5 (order), D6 (limits). The wire shapes are contracts/chat/satsang.py (PR #206).

The rules the database holds on its own, so a bug in a route or in the job cannot break them:

- **Order is the database's.** `ticket` is an identity column, assigned by the INSERT: two
  questions arriving in the same instant get two different tickets with no lock and no retry, and
  a writer cannot choose one. It is when the server ACCEPTED the question, not when the pipeline
  finished (a Telugu voice question takes minutes, a typed one seconds).
- **One open question per asker per satsang**: a partial unique index over `received`/`queued`.
- **Only legal moves**: a trigger (the migration creates it) refuses any status change the
  lifecycle does not allow, so a retried job or a late finish cannot move a settled question.
- **A status and its timestamps agree**: `queued_at` is set iff the question was ever cleared,
  `answered_at` iff answered, `closed_at` iff it left received/queued.

`queued_at` is why the speaker can be shown an `unanswered` question only if they had seen it as
queued: a question still `received` when the satsang ends is also `unanswered`, and nobody ruled on
it (D1's correction).

Every move is a guarded `UPDATE ... WHERE status = <expected>` that returns whether it moved
anything, so a stage run twice, or finishing after the satsang ended, writes nothing. The
functions flush but never commit, and ORM objects already loaded are not refreshed by them:
re-read after a move.

`question_events` is append-only (a trigger refuses UPDATE, DELETE and TRUNCATE) and records every
verdict and system hold. `moderation_events` cannot: its `message_id` is NOT NULL and it is M4's
table. There is no moderator actor because nobody reviews a question yet; M4's console reads
messages only, so these rows are recorded and, today, read by nobody.

`QUESTION_STATUSES` mirrors the stored states in contracts/chat/satsang.py::QuestionStatus.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.id import generate_uuid7

QUESTION_STATUSES = (
    "received",
    "queued",
    "answered",
    "unanswered",
    "held",
    "blocked",
    "failed",
    "withdrawn",
)
MAX_TYPED_QUESTION_CHARS = 300
_OPEN = ("received", "queued")
_ONE_OPEN_INDEX = "uq_questions_one_open_per_asker"


class QuestionAlreadyOpen(Exception):
    """The asker already has a `received` or `queued` question in this satsang."""


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('received', 'queued', 'answered', 'unanswered', 'held', 'blocked', "
            "'failed', 'withdrawn')",
            name="ck_questions_status",
        ),
        sa.CheckConstraint("kind IN ('text', 'voice')", name="ck_questions_kind"),
        # A typed question IS its text (1 to 300 characters) and has no audio.
        sa.CheckConstraint(
            "kind <> 'text' OR (text IS NOT NULL AND media_object_id IS NULL "
            "AND char_length(text) BETWEEN 1 AND 300)",
            name="ck_questions_text_kind_shape",
        ),
        # A voice question's text is its transcript: empty until the job writes it, and its
        # length is whatever 20 seconds of speech is, not the typed limit. The audio reference may
        # become NULL when retention sweeps the recording, so it is not required here.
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
        # The speaker's text and the language it is in travel together.
        sa.CheckConstraint(
            "(speaker_language IS NULL) = (speaker_text IS NULL)",
            name="ck_questions_speaker_fields_together",
        ),
        # Fail closed in the schema: nothing reaches the speaker's queue as an empty card.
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
        # Two questions cannot share a place in one satsang.
        sa.UniqueConstraint("session_id", "ticket", name="uq_questions_session_ticket"),
        # One open question per asker per satsang, decided by the database.
        sa.Index(
            _ONE_OPEN_INDEX,
            "session_id",
            "asker_id",
            unique=True,
            postgresql_where=sa.text("status IN ('received', 'queued')"),
        ),
        # The speaker's list: one satsang, by status, in order.
        sa.Index("ix_questions_session_status_ticket", "session_id", "status", "ticket"),
        sa.Index("ix_questions_asker_session", "asker_id", "session_id"),
        sa.Index(
            "ix_questions_media_object_id",
            "media_object_id",
            postgresql_where=sa.text("media_object_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    # RESTRICT: a satsang with questions is a record, not something to cascade away.
    session_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("sessions.id", ondelete="RESTRICT"), nullable=False
    )
    asker_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    ticket: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="received")
    kind: Mapped[str] = mapped_column(sa.Text, nullable=False)
    # Typed text, or a voice question's transcript once the job has written it.
    text: Mapped[str | None] = mapped_column(sa.Text)
    # SET NULL: app/retention.py sweeps recordings; the question and its words outlive the audio.
    media_object_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    source_language: Mapped[str | None] = mapped_column(sa.Text)
    pivot_text_en: Mapped[str | None] = mapped_column(sa.Text)
    # Fixed when the question clears (the speaker's `preferred_language` then), as renderings are.
    speaker_language: Mapped[str | None] = mapped_column(sa.Text)
    speaker_text: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    queued_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    answered_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class QuestionEvent(Base):
    """One row of a question's append-only trail: the same columns as `moderation_events`, minus
    the human actor, with `question_id` in place of `message_id`."""

    __tablename__ = "question_events"
    __table_args__ = (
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
        sa.Index("ix_question_events_question_id_seq", "question_id", "seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("questions.id", ondelete="RESTRICT"), nullable=False
    )
    # The order of the trail. `created_at` is the transaction's start, so a system hold and a
    # verdict written in one transaction share it, and a UUIDv7 is not strictly ordered inside a
    # millisecond: only an identity gives "the latest event" a single answer.
    seq: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), nullable=False)
    actor_kind: Mapped[str] = mapped_column(sa.Text, nullable=False)
    label: Mapped[str] = mapped_column(sa.Text, nullable=False)
    action: Mapped[str] = mapped_column(sa.Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(sa.Float)
    rationale: Mapped[str] = mapped_column(sa.Text, nullable=False)
    note: Mapped[str | None] = mapped_column(sa.Text)
    notice_text: Mapped[str | None] = mapped_column(sa.Text)
    notice_language: Mapped[str | None] = mapped_column(sa.Text)
    policy_version: Mapped[str] = mapped_column(sa.Text, nullable=False)
    model_version: Mapped[str | None] = mapped_column(sa.Text)
    degraded: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


# --- writes --------------------------------------------------------------------------------------


def create_question(
    db: Session,
    *,
    session_id: uuid.UUID,
    asker_id: uuid.UUID,
    kind: str,
    text: str | None = None,
    media_object_id: uuid.UUID | None = None,
    source_language: str | None = None,
) -> Question:
    """Accept a question: status `received`, a ticket from the database. Raises
    `QuestionAlreadyOpen` if the asker has another open one in this satsang (even when two taps
    race: the loser waits for the winner's commit, then is refused). Whether the satsang is live,
    the limits, and that the audio is the asker's are the route's rules, not the schema's."""
    if kind == "voice" and media_object_id is None:
        raise ValueError("a voice question needs its recording")
    question = Question(
        session_id=session_id,
        asker_id=asker_id,
        kind=kind,
        text=text,
        media_object_id=media_object_id,
        source_language=source_language,
    )
    try:
        with db.begin_nested():
            db.add(question)
            db.flush()
    except IntegrityError as exc:
        if getattr(exc.orig.diag, "constraint_name", None) == _ONE_OPEN_INDEX:
            raise QuestionAlreadyOpen() from exc
        raise
    db.refresh(question)  # the ticket and created_at come from the database
    return question


def _guarded(db: Session, question_id: uuid.UUID, expected: tuple[str, ...], **values) -> bool:
    result = db.execute(
        sa.update(Question)
        .where(Question.id == question_id, Question.status.in_(expected))
        .values(**values)
        .returning(Question.id),
        execution_options={"synchronize_session": False},
    )
    return result.first() is not None


def save_transcript(
    db: Session, question_id: uuid.UUID, *, text: str, source_language: str | None
) -> bool:
    """A voice question's transcript, persisted before the next stage; only while `received`."""
    return _guarded(db, question_id, ("received",), text=text, source_language=source_language)


def save_pivot(db: Session, question_id: uuid.UUID, *, pivot_text_en: str) -> bool:
    """The English pivot, persisted before moderation; only while `received`."""
    return _guarded(db, question_id, ("received",), pivot_text_en=pivot_text_en)


def queue_question(
    db: Session, question_id: uuid.UUID, *, speaker_language: str, speaker_text: str
) -> bool:
    """Cleared (ALLOW) and in the speaker's language: `received` -> `queued`."""
    return _guarded(
        db,
        question_id,
        ("received",),
        status="queued",
        speaker_language=speaker_language,
        speaker_text=speaker_text,
        queued_at=sa.func.now(),
    )


def _close_from_received(db: Session, question_id: uuid.UUID, status: str) -> bool:
    return _guarded(db, question_id, ("received",), status=status, closed_at=sa.func.now())


def hold_question(db: Session, question_id: uuid.UUID) -> bool:
    """Not cleared (NUDGE, HOLD, empty, wrong script, a stage down): final, the asker may ask again."""
    return _close_from_received(db, question_id, "held")


def block_question(db: Session, question_id: uuid.UUID) -> bool:
    return _close_from_received(db, question_id, "blocked")


def fail_question(db: Session, question_id: uuid.UUID) -> bool:
    """The job died with no verdict, or the audio was over the limit."""
    return _close_from_received(db, question_id, "failed")


def withdraw_question(db: Session, question_id: uuid.UUID) -> bool:
    return _close_from_received(db, question_id, "withdrawn")


def answer_question(db: Session, question_id: uuid.UUID) -> bool:
    """The speaker pressed "done": `queued` -> `answered`. False if it was not queued (already
    answered, or never cleared), and then nothing changed."""
    return _guarded(
        db,
        question_id,
        ("queued",),
        status="answered",
        answered_at=sa.func.now(),
        closed_at=sa.func.now(),
    )


def end_satsang_questions(db: Session, session_id: uuid.UUID) -> int:
    """The satsang is over: every `received` and `queued` question becomes `unanswered`, in the
    caller's transaction (the one that ends the satsang). Returns how many moved."""
    result = db.execute(
        sa.update(Question)
        .where(Question.session_id == session_id, Question.status.in_(_OPEN))
        .values(status="unanswered", closed_at=sa.func.now())
        .returning(Question.id),
        execution_options={"synchronize_session": False},
    )
    return len(result.all())


def add_question_event(
    db: Session,
    question_id: uuid.UUID,
    *,
    actor_kind: str,
    label: str,
    action: str,
    rationale: str,
    policy_version: str,
    confidence: float | None = None,
    model_version: str | None = None,
    notice_text: str | None = None,
    notice_language: str | None = None,
    degraded: bool = False,
    degraded_reason: str | None = None,
    note: str | None = None,
) -> QuestionEvent:
    """Append one verdict or system hold. Never updated; a later verdict is a new row."""
    event = QuestionEvent(
        question_id=question_id,
        actor_kind=actor_kind,
        label=label,
        action=action,
        rationale=rationale,
        policy_version=policy_version,
        confidence=confidence,
        model_version=model_version,
        notice_text=notice_text,
        notice_language=notice_language,
        degraded=degraded,
        degraded_reason=degraded_reason,
        note=note,
    )
    db.add(event)
    db.flush()
    return event


# --- reads ---------------------------------------------------------------------------------------


def get_question(db: Session, question_id: uuid.UUID) -> Question | None:
    return db.get(Question, question_id)


def list_for_speaker(
    db: Session, session_id: uuid.UUID, *, after_ticket: int | None = None
) -> list[Question]:
    """What the speaker may be shown, in ticket order: cleared questions, answered ones, and
    `unanswered` ones only if they had been cleared (`queued_at` set). Never held, blocked,
    failed, withdrawn, or received."""
    shown = sa.or_(
        Question.status.in_(("queued", "answered")),
        sa.and_(Question.status == "unanswered", Question.queued_at.is_not(None)),
    )
    query = sa.select(Question).where(Question.session_id == session_id, shown)
    if after_ticket is not None:
        query = query.where(Question.ticket > after_ticket)
    return list(db.scalars(query.order_by(Question.ticket)))


def list_for_asker(db: Session, session_id: uuid.UUID, asker_id: uuid.UUID) -> list[Question]:
    """One asker's own questions in this satsang, oldest first."""
    query = sa.select(Question).where(
        Question.session_id == session_id, Question.asker_id == asker_id
    )
    return list(db.scalars(query.order_by(Question.ticket)))


def questions_ahead(db: Session, question: Question) -> int:
    """Cleared questions in the same satsang with an earlier ticket, computed when read."""
    return db.scalar(
        sa.select(sa.func.count())
        .select_from(Question)
        .where(
            Question.session_id == question.session_id,
            Question.status == "queued",
            Question.ticket < question.ticket,
        )
    )


def count_open(db: Session, session_id: uuid.UUID) -> int:
    return db.scalar(
        sa.select(sa.func.count())
        .select_from(Question)
        .where(Question.session_id == session_id, Question.status.in_(_OPEN))
    )


def count_asked(db: Session, session_id: uuid.UUID, asker_id: uuid.UUID) -> int:
    """How many this asker has put to this satsang, for the per-asker limit. A question they took
    back does not count: the contract's mock does not count it, and an asker who changed their mind
    should not be penalised."""
    return db.scalar(
        sa.select(sa.func.count())
        .select_from(Question)
        .where(
            Question.session_id == session_id,
            Question.asker_id == asker_id,
            Question.status != "withdrawn",
        )
    )


def latest_question_event(db: Session, question_id: uuid.UUID) -> QuestionEvent | None:
    return db.scalars(
        sa.select(QuestionEvent)
        .where(QuestionEvent.question_id == question_id)
        .order_by(QuestionEvent.seq.desc())
        .limit(1)
    ).first()
