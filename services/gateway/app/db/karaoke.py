"""The tables for bhajan karaoke sessions (contracts/chat/karaoke.py, app/karaoke.py).

A separate module, not more of app/db/models.py, so the feature owns its storage. The routes import
it, so anything building the schema from `Base.metadata` (the test fixtures) sees these tables.

- `karaoke_songs`: a song's lyrics (JSON, in the contract's `LyricLine` shape) and its recording,
  kept **in the database** (`audio`, a few MB) so it survives a host whose disk is wiped on restart
  and is never in the public repository.
- `karaoke_sessions` and `karaoke_session_songs`: a session and its songs in order. A session's
  status is worked out from the clock; only a cancellation is stored (`cancelled_at`).
- `karaoke_suggestions`: a bhajan someone suggested, and an admin's decision.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, deferred, mapped_column

from app.db.base import Base
from app.id import generate_uuid7

SUGGESTION_STATUSES = ("pending", "accepted", "declined")


class KaraokeSong(Base):
    __tablename__ = "karaoke_songs"
    __table_args__ = (
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 120", name="ck_karaoke_songs_title"),
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="ck_karaoke_songs_language"),
        sa.CheckConstraint("duration_s > 0", name="ck_karaoke_songs_duration"),
        # A recording and its type arrive together, or not at all.
        sa.CheckConstraint(
            "(audio IS NULL) = (audio_type IS NULL)", name="ck_karaoke_songs_audio_and_type"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    language: Mapped[str] = mapped_column(sa.Text, nullable=False)
    duration_s: Mapped[float] = mapped_column(sa.Float, nullable=False)
    lines: Mapped[list] = mapped_column(JSONB, nullable=False)
    # Deferred: a list of songs never loads the recordings.
    audio: Mapped[bytes | None] = deferred(mapped_column(sa.LargeBinary))
    audio_type: Mapped[str | None] = mapped_column(sa.Text)
    created_by: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class KaraokeSession(Base):
    __tablename__ = "karaoke_sessions"
    __table_args__ = (
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 120", name="ck_karaoke_sessions_title"
        ),
        sa.Index("ix_karaoke_sessions_start_at", "start_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    start_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    started_early: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.false()
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class KaraokeSessionSong(Base):
    __tablename__ = "karaoke_session_songs"

    session_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("karaoke_sessions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    # RESTRICT: a song cannot vanish from under a session that plays it.
    song_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("karaoke_songs.id", ondelete="RESTRICT"), nullable=False
    )


class KaraokeSuggestion(Base):
    __tablename__ = "karaoke_suggestions"
    __table_args__ = (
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
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    note: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="pending")
    # CASCADE: a suggestion is the suggester's own data, removed with them.
    suggested_by: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
