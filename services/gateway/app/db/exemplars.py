"""The `exemplars` table and the matching rule. A moderator's "this is not a problem".

Matching is deliberately strict, because a loose match would wave through a message that
only looks like an approved one: the words must be the same after case, punctuation and
filler words are ignored, or (from four words up) differ only by a few added or missing
words, never a replaced one, with the same negations.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from difflib import SequenceMatcher

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.id import generate_uuid7

_FILLERS = frozenset({"a", "an", "the", "oh", "o", "please", "ji", "dear"})
_NEGATIONS = frozenset({"not", "no", "never", "don't", "dont", "cannot", "can't", "won't"})
_MIN_RATIO = 0.9
_MIN_WORDS_FOR_NEAR = 4


def words(text: str) -> list[str]:
    found = re.findall(r"[\w']+", text.casefold().replace("’", "'"))
    return [w for w in found if w not in _FILLERS]


def matches(exemplar: str, text: str) -> bool:
    a, b = words(exemplar), words(text)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) < _MIN_WORDS_FOR_NEAR:
        return False
    if sorted(w for w in a if w in _NEGATIONS) != sorted(w for w in b if w in _NEGATIONS):
        return False
    matcher = SequenceMatcher(a=a, b=b, autojunk=False)
    if any(op[0] == "replace" for op in matcher.get_opcodes()):
        return False
    return matcher.ratio() >= _MIN_RATIO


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
