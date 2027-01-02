"""The `caption_cards` and `caption_renderings` tables: the speaker's translated cards.

A separate module, like app/db/satsang_questions.py, so the feature owns its storage. Decisions:
OPEN_QUESTIONS.md, "the speaker's translated cards" (W12-0), W12-1 (lifecycle), W12-3 (audio), W12-6
and W12-7 (when a card is visible and for how long), W12-9 (limits). The wire shapes are
contracts/chat/satsang.py (PR #253).

**Two tables, not one.** A card is one row; its languages are rows of their own, because they are
written at different moments by a job that can be killed and resumed, and each needs its own status,
audio and degraded reason. One table would hold the languages in columns or a JSON blob, and "this
language is already made, do not make it again" could not be a guarded UPDATE on one row.

The rules the database holds on its own, so a bug in a route or in the job cannot break them:

- **One card is up at a time per satsang**: a partial unique index over `status = 'shown'`. Showing
  a card first takes the one before it down; two presses racing cannot both win.
- **A status and its times agree**: a card that was never shown has no shown, visible, expiry or
  clear time; a shown card has the first three; a cleared card says when it was cleared.
- **A language is made once**: `finish_rendering` is a guarded `UPDATE ... WHERE status = 'pending'`
  that returns whether it moved anything, so a render job that runs twice, or is resumed after a
  kill, writes each language at most once and never overwrites a finished one.
- **A rendering that says "no audio" has none**, and one that is not a translation has none.

Order is `seq`, an identity column, not `created_at` (a transaction's `now()` is one instant) and not
the id (a UUIDv7's tail is random inside one millisecond: OPEN_QUESTIONS, GATE_WEEK11).

The functions flush but never commit, and ORM objects already loaded are not refreshed by them:
re-read after a move. `CARD_STATUSES` mirrors contracts/chat/satsang.py::CaptionCardStatus.
"""

import uuid
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.id import generate_uuid7

CARD_STATUSES = ("preparing", "ready", "shown", "cleared")
RENDERING_STATUSES = ("pending", "done")
DEGRADED_REASONS = ("text_only", "tts_skipped", "model_fallback", "rate_limited", "render_down")
MAX_CARD_CHARS = 200
_ONE_SHOWN_INDEX = "uq_caption_cards_one_shown"
_WAITING = ("preparing", "ready")


class CaptionCard(Base):
    __tablename__ = "caption_cards"
    __table_args__ = (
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
        # The three times of a shown card come together or not at all.
        sa.CheckConstraint(
            "(shown_at IS NULL) = (visible_at IS NULL) AND (shown_at IS NULL) = (expires_at IS NULL)",
            name="ck_caption_cards_shown_times_together",
        ),
        # A status and its times agree. A card may be cleared without ever having been shown (a draft
        # the speaker discarded), so a cleared card needs `cleared_at` and nothing more.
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
        sa.UniqueConstraint("seq", name="uq_caption_cards_seq"),
        # One card up per satsang, decided by the database.
        sa.Index(
            _ONE_SHOWN_INDEX,
            "session_id",
            unique=True,
            postgresql_where=sa.text("status = 'shown'"),
        ),
        sa.Index("ix_caption_cards_session_seq", "session_id", "seq"),
        sa.Index("ix_caption_cards_author_session", "author_id", "session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    # RESTRICT: a satsang with cards is a record (who said what, when), not something to cascade away.
    session_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("sessions.id", ondelete="RESTRICT"), nullable=False
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    seq: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="preparing")
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    source_language: Mapped[str] = mapped_column(sa.Text, nullable=False)
    # False for a language the pipeline cannot pivot or render: the card goes to everyone as typed (W12-2).
    translatable: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    pivot_text_en: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    shown_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    visible_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    cleared_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class CaptionRendering(Base):
    """One language of one card: what a listener in `language` reads and, when speech was made, its
    audio. The same shape as `satsang_reminder_renderings` and `message_renderings`.

    `translated` says whether `text` really is in `language`: False means it is the card's own words,
    because the translation service was down (`degraded_reason = 'render_down'`). A reader never sees
    a row labelled Telugu that holds English. `audio_media_object_id` is ON DELETE SET NULL for the
    reason the others are: retention sweeps the audio and the words outlive it. `card_id` CASCADEs:
    derived data, meaningless without its card."""

    __tablename__ = "caption_renderings"
    __table_args__ = (
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="ck_caption_renderings_language"),
        sa.CheckConstraint("status IN ('pending', 'done')", name="ck_caption_renderings_status"),
        # Done exactly when there are words, and when it says it finished.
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
    )

    card_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("caption_cards.id", ondelete="CASCADE"),
        primary_key=True,
    )
    language: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="pending")
    text: Mapped[str | None] = mapped_column(sa.Text)
    translated: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    audio_media_object_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)
    model_version_translate: Mapped[str | None] = mapped_column(sa.Text)
    model_version_tts: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


# --- making and reading ---------------------------------------------------------------------------------


def create_card(
    db: Session,
    *,
    session_id: uuid.UUID,
    author_id: uuid.UUID,
    text: str,
    source_language: str,
    languages: tuple[str, ...] | list[str] = (),
    translatable: bool = True,
    created_at: datetime | None = None,
) -> CaptionCard:
    """A card as `preparing`, with a `pending` row for each language it is to be rendered into.
    `created_at` is the caller's clock; absent, the database's `now()` applies."""
    card = CaptionCard(
        session_id=session_id,
        author_id=author_id,
        text=text,
        source_language=source_language,
        translatable=translatable,
    )
    if created_at is not None:
        card.created_at = created_at
    db.add(card)
    db.flush()
    for language in languages:
        db.add(CaptionRendering(card_id=card.id, language=language))
    db.flush()
    return card


def get_card(db: Session, card_id: uuid.UUID) -> CaptionCard | None:
    return db.get(CaptionCard, card_id)


def list_cards(db: Session, session_id: uuid.UUID) -> list[CaptionCard]:
    """Newest first, by `seq`."""
    return list(
        db.scalars(
            sa.select(CaptionCard)
            .where(CaptionCard.session_id == session_id)
            .order_by(CaptionCard.seq.desc())
        )
    )


def renderings_of(db: Session, card_id: uuid.UUID) -> list[CaptionRendering]:
    return list(
        db.scalars(
            sa.select(CaptionRendering)
            .where(CaptionRendering.card_id == card_id)
            .order_by(CaptionRendering.language)
        )
    )


def pending_languages(db: Session, card_id: uuid.UUID) -> list[str]:
    """What a render job has left to make, which is also what a restarted job makes."""
    return list(
        db.scalars(
            sa.select(CaptionRendering.language)
            .where(CaptionRendering.card_id == card_id, CaptionRendering.status == "pending")
            .order_by(CaptionRendering.language)
        )
    )


def current_card(db: Session, session_id: uuid.UUID, *, now: datetime) -> CaptionCard | None:
    """The card that is on listeners' screens now, or is next to be: one that was shown and whose end
    (its lifetime, or the moment its take-down reaches the stream, whichever is first) has not come.

    A card the speaker has taken down or replaced is still current until that end: listeners are
    hearing the speaker a stream's delay late, so the take-down is held back like the show was.
    When one card is leaving and the next is on its way, the one leaving comes first."""
    ends = sa.func.least(
        CaptionCard.expires_at, sa.func.coalesce(CaptionCard.cleared_at, CaptionCard.expires_at)
    )
    return db.scalars(
        sa.select(CaptionCard)
        .where(
            CaptionCard.session_id == session_id,
            CaptionCard.shown_at.is_not(None),
            ends > now,
        )
        .order_by(CaptionCard.visible_at, CaptionCard.seq)
    ).first()


def count_waiting(db: Session, session_id: uuid.UUID) -> int:
    """Cards the speaker has made and not yet shown or cleared (the limit W12-9 counts)."""
    return db.scalar(
        sa.select(sa.func.count())
        .select_from(CaptionCard)
        .where(CaptionCard.session_id == session_id, CaptionCard.status.in_(_WAITING))
    )


def last_created_at(db: Session, session_id: uuid.UUID, author_id: uuid.UUID) -> datetime | None:
    return db.scalar(
        sa.select(sa.func.max(CaptionCard.created_at)).where(
            CaptionCard.session_id == session_id, CaptionCard.author_id == author_id
        )
    )


def last_shown_at(db: Session, session_id: uuid.UUID) -> datetime | None:
    return db.scalar(
        sa.select(sa.func.max(CaptionCard.shown_at)).where(CaptionCard.session_id == session_id)
    )


# --- the moves: each a guarded UPDATE that says whether it moved anything -------------------------------------


def save_pivot(db: Session, card_id: uuid.UUID, text: str) -> bool:
    """The English the renderings are made from, written once."""
    moved = db.execute(
        sa.update(CaptionCard)
        .where(CaptionCard.id == card_id, CaptionCard.pivot_text_en.is_(None))
        .values(pivot_text_en=text)
    ).rowcount
    db.flush()
    return moved == 1


def finish_rendering(
    db: Session,
    card_id: uuid.UUID,
    language: str,
    *,
    text: str,
    translated: bool = True,
    audio_media_object_id: uuid.UUID | None = None,
    degraded_reason: str | None = None,
    model_version_translate: str | None = None,
    model_version_tts: str | None = None,
) -> bool:
    """One language is made. `False` when it was already made, or the card has no such language:
    the render job calls this for what `pending_languages` returned, so a second run writes nothing."""
    moved = db.execute(
        sa.update(CaptionRendering)
        .where(
            CaptionRendering.card_id == card_id,
            CaptionRendering.language == language,
            CaptionRendering.status == "pending",
        )
        .values(
            status="done",
            text=text,
            translated=translated,
            audio_media_object_id=audio_media_object_id,
            degraded_reason=degraded_reason,
            model_version_translate=model_version_translate,
            model_version_tts=model_version_tts,
            finished_at=sa.func.now(),
        )
    ).rowcount
    db.flush()
    return moved == 1


def mark_ready_if_settled(db: Session, card_id: uuid.UUID) -> bool:
    """`preparing` -> `ready` once no language is pending and the English exists where it is needed
    (a card the pipeline can read that is not already English). `False` if it was not `preparing`."""
    pending = (
        sa.select(sa.literal(1))
        .select_from(CaptionRendering)
        .where(CaptionRendering.card_id == CaptionCard.id, CaptionRendering.status == "pending")
        .exists()
    )
    needs_no_pivot = sa.or_(
        CaptionCard.translatable.is_(False),
        CaptionCard.source_language == "en",
        CaptionCard.pivot_text_en.is_not(None),
    )
    moved = db.execute(
        sa.update(CaptionCard)
        .where(
            CaptionCard.id == card_id, CaptionCard.status == "preparing", ~pending, needs_no_pivot
        )
        .values(status="ready")
    ).rowcount
    db.flush()
    return moved == 1


def show_card(
    db: Session, card_id: uuid.UUID, *, now: datetime, delay_s: float, lifetime_s: float
) -> bool:
    """Put a card up: the one that was up is marked cleared first (so the unique index is never tripped
    by the move itself), then this one gets its three times. `False`, and nothing touched, if the card
    is not `preparing` or `ready` (shown already, or cleared).

    The old card is not taken off listeners' screens now but when this one appears on them
    (`visible_at`), or when its own lifetime ends if that is sooner: they are still hearing what it
    went with."""
    row = db.execute(
        sa.select(CaptionCard.session_id, CaptionCard.status)
        .where(CaptionCard.id == card_id)
        .with_for_update()
    ).first()
    if row is None or row.status not in _WAITING:
        return False
    visible = now + timedelta(seconds=delay_s)
    db.execute(
        sa.update(CaptionCard)
        .where(CaptionCard.session_id == row.session_id, CaptionCard.status == "shown")
        .values(status="cleared", cleared_at=sa.func.least(CaptionCard.expires_at, visible))
    )
    moved = db.execute(
        sa.update(CaptionCard)
        .where(CaptionCard.id == card_id, CaptionCard.status.in_(_WAITING))
        .values(
            status="shown",
            shown_at=now,
            visible_at=visible,
            expires_at=visible + timedelta(seconds=lifetime_s),
        )
    ).rowcount
    db.flush()
    return moved == 1


def clear_card(db: Session, card_id: uuid.UUID, *, now: datetime, delay_s: float = 0) -> bool:
    """Take a card down, or discard one that was never shown. `False` if it was already cleared.

    A card that was shown comes off listeners' screens `delay_s` after the speaker took it down (never
    later than its own lifetime), because they hear the speaker that much late; its `cleared_at` is
    that moment. A draft that was never shown has nothing on any screen and is gone at once."""
    row = db.execute(
        sa.select(CaptionCard.status, CaptionCard.shown_at, CaptionCard.expires_at)
        .where(CaptionCard.id == card_id)
        .with_for_update()
    ).first()
    if row is None or row.status == "cleared":
        return False
    leaves = now
    if row.status == "shown":
        leaves = min(now + timedelta(seconds=delay_s), row.expires_at)
    moved = db.execute(
        sa.update(CaptionCard)
        .where(CaptionCard.id == card_id, CaptionCard.status != "cleared")
        .values(status="cleared", cleared_at=leaves)
    ).rowcount
    db.flush()
    return moved == 1


def clear_shown_cards(db: Session, session_id: uuid.UUID, *, now: datetime) -> int:
    """The satsang is over: whatever card is up comes down, in the same transaction as the end."""
    moved = db.execute(
        sa.update(CaptionCard)
        .where(CaptionCard.session_id == session_id, CaptionCard.status == "shown")
        .values(status="cleared", cleared_at=now)
    ).rowcount
    db.flush()
    return moved


def expire_due_cards(db: Session, session_id: uuid.UUID, *, now: datetime) -> int:
    """Cards whose lifetime ran out come down, with the moment they ran out as their clear time."""
    moved = db.execute(
        sa.update(CaptionCard)
        .where(
            CaptionCard.session_id == session_id,
            CaptionCard.status == "shown",
            CaptionCard.expires_at <= now,
        )
        .values(status="cleared", cleared_at=CaptionCard.expires_at)
    ).rowcount
    db.flush()
    return moved
