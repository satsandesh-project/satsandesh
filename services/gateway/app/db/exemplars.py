"""The `exemplars` table and the matching rule. A moderator's "this is not a problem".

Matching is deliberately strict, because the sender chooses the words: a message matches
only if it has exactly the exemplar's words, in order, once case, punctuation and a few
filler words are ignored. There is no near match, since one added word can be an insult or
a request for money, or can reverse the meaning. Emoji and other symbols count as words.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.id import generate_uuid7

_FILLERS = frozenset({"a", "an", "the", "oh", "o", "please", "ji", "dear"})


def _is_punctuation(token: str) -> bool:
    return len(token) == 1 and token != "_" and unicodedata.category(token).startswith("P")


def words(text: str) -> list[str]:
    folded = text.casefold().replace("’", "'")
    found = re.findall(r"[\w']+|[^\w\s']", folded)
    # Punctuation (Unicode category P) is dropped; a symbol or emoji is content.
    return [w for w in found if w not in _FILLERS and not _is_punctuation(w)]


def matches(exemplar: str, text: str) -> bool:
    a = words(exemplar)
    return bool(a) and a == words(text)


class Exemplar(Base):
    __tablename__ = "exemplars"
    __table_args__ = (
        sa.CheckConstraint(
            "label IN ('A_DEVOTIONAL', 'B_ORGANIZATIONAL')", name="ck_exemplars_label"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    label: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    added_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), nullable=False)
    active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.true())
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("messages.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    deactivated_by: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("users.id"))
    deactivated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


def list_exemplars(session: Session, *, active_only: bool = False) -> list[Exemplar]:
    query = select(Exemplar).order_by(Exemplar.created_at.desc(), Exemplar.id.desc())
    if active_only:
        query = query.where(Exemplar.active)
    return list(session.scalars(query))


def find_match(session: Session, text: str) -> Exemplar | None:
    """Read on every check, so a new or deactivated exemplar applies at once."""
    return next(
        (e for e in list_exemplars(session, active_only=True) if matches(e.text, text)), None
    )
