"""The `pranams`, `pranam_words` and `pranam_events` tables: a voice response to an announcement.

A separate module, like app/db/satsang_questions.py, so the feature owns its storage. Decisions 71
to 80 (OPEN_QUESTIONS.md, "the Pranam Wall"). The wire shapes are contracts/chat/pranams.py.

The rules the database holds on its own, so a bug in a route or in a job cannot break them:

- **Shown means a person said so.** `decided_by` is required in `shown`, `declined` and `removed`,
  and a new row is always `received`. No code path, and no hand-typed UPDATE, can put a voice on
  the wall without naming who approved it (D2).
- **Only legal moves** (a trigger). From any state the author may withdraw.
- **One live pranam per person per announcement** (a partial unique index). An announcement sent to
  several circles is several messages, so a pranam is filed under one of them: the SQL function
  `pranam_announcement_id`, which a second trigger enforces.
- **One row per `client_request_id` per author**, so a phone that retries gets the same pranam.

`pranam_events` is append-only (a trigger refuses UPDATE, DELETE and TRUNCATE): the classifier's
advice, system notes, and each moderator decision with who, what and why.

Every move is a guarded `UPDATE ... WHERE status = <expected>` that returns whether it moved
anything, so two moderators acting together cannot both win, and a job finishing after its pranam
was withdrawn writes nothing. A decision and its event are written together. The functions flush
but never commit, and ORM objects already loaded are not refreshed by them: re-read after a move.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.db.models import Membership
from app.id import generate_uuid7

PRANAM_STATUSES = ("received", "waiting", "shown", "declined", "removed", "withdrawn")
LIVE_STATUSES = ("received", "waiting", "shown")
_WITHDRAWABLE = ("received", "waiting", "shown", "declined", "removed")
_ONE_LIVE_INDEX = "uq_pranams_one_live"
_REQUEST_CONSTRAINT = "uq_pranams_author_request"


class PranamAlreadyLive(Exception):
    """The author already has a pranam being checked, or on the wall, for this announcement."""


class PranamRequestUsed(Exception):
    """The author has already used this `client_request_id`."""


class Pranam(Base):
    """The rules on this table are written out in its migration (b8d2f6a41c95)."""

    __tablename__ = "pranams"
    __table_args__ = (
        sa.UniqueConstraint("author_id", "client_request_id", name=_REQUEST_CONSTRAINT),
        sa.Index(
            _ONE_LIVE_INDEX,
            "author_id",
            "message_id",
            unique=True,
            postgresql_where=sa.text("status IN ('received', 'waiting', 'shown')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("messages.id", ondelete="RESTRICT"), nullable=False
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    client_request_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="received")
    # SET NULL: app/retention.py sweeps recordings, and the tile then leaves the wall (D9).
    media_object_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    # The phone's word for the length (D1): the gateway also caps the bytes.
    duration_ms: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    # What the phone declared until the job replaces it with what was heard.
    transcript: Mapped[str | None] = mapped_column(sa.Text)
    source_language: Mapped[str | None] = mapped_column(sa.Text)
    pivot_text_en: Mapped[str | None] = mapped_column(sa.Text)
    show_words: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    # The latest decision. When a tile went up is the `approved` event's own time.
    decided_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")
    )


class PranamWord(Base):
    """The words under a tile, one row a language, written only after an approval with words."""

    __tablename__ = "pranam_words"

    pranam_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("pranams.id", ondelete="CASCADE"), primary_key=True
    )
    language: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PranamEvent(Base):
    """One row of a pranam's append-only trail. `actor_kind` says which columns mean something:
    a `classifier` `advised` (label, action, confidence, versions), the `system` `noted` (note), a
    `moderator` `approved`, `declined` or `removed` (actor_id, and reason for the last two)."""

    __tablename__ = "pranam_events"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    pranam_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("pranams.id", ondelete="RESTRICT"), nullable=False
    )
    # The order of the trail: two rows written in one transaction share `created_at`.
    seq: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), nullable=False)
    actor_kind: Mapped[str] = mapped_column(sa.Text, nullable=False)
    what: Mapped[str] = mapped_column(sa.Text, nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    reason: Mapped[str | None] = mapped_column(sa.Text)
    note: Mapped[str | None] = mapped_column(sa.Text)
    label: Mapped[str | None] = mapped_column(sa.Text)
    action: Mapped[str | None] = mapped_column(sa.Text)
    confidence: Mapped[float | None] = mapped_column(sa.Float)
    rationale: Mapped[str | None] = mapped_column(sa.Text)
    policy_version: Mapped[str | None] = mapped_column(sa.Text)
    model_version: Mapped[str | None] = mapped_column(sa.Text)
    degraded: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


# --- writes --------------------------------------------------------------------------------------


def announcement_id(db: Session, message_id: uuid.UUID) -> uuid.UUID:
    """The one message a pranam for this announcement is filed under, whichever copy was named."""
    return db.scalar(sa.select(sa.func.pranam_announcement_id(message_id, type_=PGUUID)))


def create_pranam(
    db: Session,
    *,
    message_id: uuid.UUID,
    author_id: uuid.UUID,
    client_request_id: uuid.UUID,
    media_object_id: uuid.UUID,
    duration_ms: int,
    source_language: str | None = None,
) -> Pranam:
    """Accept a pranam: status `received`. Raises `PranamAlreadyLive` or `PranamRequestUsed`, also
    when two taps race. Whether the caller may respond to this message, the daily limit and that
    the recording is theirs are the route's rules, not the schema's."""
    pranam = Pranam(
        message_id=announcement_id(db, message_id),
        author_id=author_id,
        client_request_id=client_request_id,
        media_object_id=media_object_id,
        duration_ms=duration_ms,
        source_language=source_language,
    )
    try:
        with db.begin_nested():
            db.add(pranam)
            db.flush()
    except IntegrityError as exc:
        name = getattr(exc.orig.diag, "constraint_name", None)
        if name == _ONE_LIVE_INDEX:
            raise PranamAlreadyLive() from exc
        if name == _REQUEST_CONSTRAINT:
            raise PranamRequestUsed() from exc
        raise
    db.refresh(pranam)  # status and created_at come from the database
    return pranam


def _guarded(db: Session, pranam_id: uuid.UUID, expected: tuple[str, ...], **values) -> bool:
    result = db.execute(
        sa.update(Pranam)
        .where(Pranam.id == pranam_id, Pranam.status.in_(expected))
        .values(**values)
        .returning(Pranam.id),
        execution_options={"synchronize_session": False},
    )
    return result.first() is not None


def save_transcript(
    db: Session, pranam_id: uuid.UUID, *, transcript: str, source_language: str | None
) -> bool:
    """What was heard, persisted before the next stage; only while `received`."""
    values = {"transcript": transcript, "source_language": source_language}
    return _guarded(db, pranam_id, ("received",), **values)


def save_pivot(db: Session, pranam_id: uuid.UUID, *, pivot_text_en: str) -> bool:
    """The English, persisted before moderation; only while `received`."""
    return _guarded(db, pranam_id, ("received",), pivot_text_en=pivot_text_en)


def finish_checking(db: Session, pranam_id: uuid.UUID) -> bool:
    """The computer is done, whatever it found: `received` -> `waiting` for a person."""
    return _guarded(db, pranam_id, ("received",), status="waiting")


def withdraw(db: Session, pranam_id: uuid.UUID) -> bool:
    """The author takes it back, from any state. False if it already was."""
    return _guarded(db, pranam_id, _WITHDRAWABLE, status="withdrawn")


def _decide(
    db: Session,
    pranam_id: uuid.UUID,
    expected: str,
    *,
    status: str,
    what: str,
    moderator_id: uuid.UUID,
    reason: str | None = None,
    **values,
) -> bool:
    """A moderator's move and its trail row, in the caller's transaction. When two act together,
    the second finds the status already changed and nothing is written for them."""
    moved = _guarded(
        db,
        pranam_id,
        (expected,),
        status=status,
        decided_by=moderator_id,
        decided_at=sa.func.now(),
        **values,
    )
    if moved:
        _add_event(
            db, pranam_id, actor_kind="moderator", what=what, actor_id=moderator_id, reason=reason
        )
    return moved


def approve(
    db: Session, pranam_id: uuid.UUID, *, moderator_id: uuid.UUID, show_words: bool
) -> bool:
    return _decide(
        db,
        pranam_id,
        "waiting",
        status="shown",
        what="approved",
        moderator_id=moderator_id,
        show_words=show_words,
    )


def decline(db: Session, pranam_id: uuid.UUID, *, moderator_id: uuid.UUID, reason: str) -> bool:
    return _decide(
        db,
        pranam_id,
        "waiting",
        status="declined",
        what="declined",
        moderator_id=moderator_id,
        reason=reason,
    )


def remove(db: Session, pranam_id: uuid.UUID, *, moderator_id: uuid.UUID, reason: str) -> bool:
    return _decide(
        db,
        pranam_id,
        "shown",
        status="removed",
        what="removed",
        moderator_id=moderator_id,
        reason=reason,
    )


def _add_event(db: Session, pranam_id: uuid.UUID, **values) -> PranamEvent:
    event = PranamEvent(pranam_id=pranam_id, **values)
    db.add(event)
    db.flush()
    return event


def add_advice(
    db: Session,
    pranam_id: uuid.UUID,
    *,
    label: str,
    action: str,
    confidence: float,
    rationale: str,
    policy_version: str,
    model_version: str | None,
    degraded: bool = False,
    degraded_reason: str | None = None,
) -> PranamEvent:
    """What the classifier thinks. It moves nothing: a person decides (D2)."""
    return _add_event(
        db,
        pranam_id,
        actor_kind="classifier",
        what="advised",
        label=label,
        action=action,
        confidence=confidence,
        rationale=rationale,
        policy_version=policy_version,
        model_version=model_version,
        degraded=degraded,
        degraded_reason=degraded_reason,
    )


def add_note(db: Session, pranam_id: uuid.UUID, note: str) -> PranamEvent:
    """Why the computer could not check it, or could only check part of it."""
    return _add_event(db, pranam_id, actor_kind="system", what="noted", note=note[:2000])


def hold_shown_with_words(db: Session, pranam_id: uuid.UUID) -> bool:
    """Whether its words may still be written. True locks the row until the caller commits, so it
    cannot be taken down, withdrawn or erased in between."""
    held = sa.select(Pranam.id).where(
        Pranam.id == pranam_id, Pranam.status == "shown", Pranam.show_words
    )
    return db.scalar(held.with_for_update()) is not None


def save_word(db: Session, pranam_id: uuid.UUID, language: str, text: str) -> None:
    """The words in one language. Written again by a repeated job, never added twice."""
    insert = pg_insert(PranamWord).values(pranam_id=pranam_id, language=language, text=text)
    db.execute(
        insert.on_conflict_do_update(
            index_elements=["pranam_id", "language"], set_={"text": insert.excluded.text}
        )
    )


# --- reads ---------------------------------------------------------------------------------------


def get_pranam(db: Session, pranam_id: uuid.UUID) -> Pranam | None:
    return db.get(Pranam, pranam_id)


def find_by_request(
    db: Session, author_id: uuid.UUID, client_request_id: uuid.UUID
) -> Pranam | None:
    return db.scalars(
        sa.select(Pranam).where(
            Pranam.author_id == author_id, Pranam.client_request_id == client_request_id
        )
    ).first()


def events_of(db: Session, pranam_id: uuid.UUID) -> list[PranamEvent]:
    query = sa.select(PranamEvent).where(PranamEvent.pranam_id == pranam_id)
    return list(db.scalars(query.order_by(PranamEvent.seq)))


def words_of(db: Session, pranam_id: uuid.UUID) -> dict[str, str]:
    query = sa.select(PranamWord.language, PranamWord.text)
    return dict(db.execute(query.where(PranamWord.pranam_id == pranam_id)).all())


def list_wall(
    db: Session,
    announcement: uuid.UUID,
    *,
    reader_id: uuid.UUID,
    circle_ids: list[uuid.UUID],
    limit: int,
    before: uuid.UUID | None = None,
) -> list[tuple[Pranam, datetime]]:
    """The tiles of one wall with when each went up, the last approved first, in one query.
    `announcement` is the filing id and `circle_ids` the circles that got it. Only `shown` ones
    whose recording still exists, from authors who share one of those circles with the reader
    (decision 76). `before` is the last tile of the previous page."""
    theirs = sa.orm.aliased(Membership)
    mine = sa.orm.aliased(Membership)
    shares_a_circle = sa.exists(
        sa.select(theirs.circle_id)
        .join(mine, mine.circle_id == theirs.circle_id)
        .where(
            theirs.user_id == Pranam.author_id,
            mine.user_id == reader_id,
            theirs.circle_id.in_(circle_ids),
        )
    )
    # Exactly one `approved` row per tile: nothing returns to `waiting` once decided.
    up = sa.tuple_(PranamEvent.created_at, Pranam.id)
    query = (
        sa.select(Pranam, PranamEvent.created_at)
        .join(
            PranamEvent,
            sa.and_(PranamEvent.pranam_id == Pranam.id, PranamEvent.what == "approved"),
        )
        .where(
            Pranam.message_id == announcement,
            Pranam.status == "shown",
            Pranam.media_object_id.is_not(None),
            shares_a_circle,
        )
        .order_by(PranamEvent.created_at.desc(), Pranam.id.desc())
        .limit(limit)
    )
    if before is not None:
        cursor = (
            sa.select(PranamEvent.created_at, PranamEvent.pranam_id)
            .where(PranamEvent.pranam_id == before, PranamEvent.what == "approved")
            .scalar_subquery()
        )
        query = query.where(up < cursor)
    return [(row, shown_at) for row, shown_at in db.execute(query).all()]
