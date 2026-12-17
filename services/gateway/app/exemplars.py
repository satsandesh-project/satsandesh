"""Exemplars: `/console/exemplars` (contracts/chat/exemplars.py) and the check the pipeline
runs on each verdict.

The classifier service is not changed. `apply_exemplars` looks at its verdict and, for a
HOLD or NUDGE whose text matches an active exemplar, turns it into ALLOW, keeping the
model's label and saying in the rationale what it had decided. It never touches a verdict
of harmful (E) or a failure hold.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from contracts.ai.moderation import ModerationAction, ModerationDecision, ModerationLabel
from contracts.chat.exemplars import (
    ExemplarCreate,
    ExemplarList,
    ExemplarOut,
    FalseHoldRate,
)
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.exemplars import Exemplar, find_match, list_exemplars, words
from app.db.models import ModerationEvent
from app.db.models import User as DbUser
from app.db.repository import get_message_by_id
from app.moderation import require_moderator

router = APIRouter(prefix="/console/exemplars", tags=["exemplars"])

WINDOW_DAYS = 30
_HELD = ("HOLD", "NUDGE")


def apply_exemplars(
    session: Session, decision: ModerationDecision, text: str
) -> ModerationDecision:
    if (
        decision.action not in (ModerationAction.HOLD, ModerationAction.NUDGE)
        or decision.degraded.active
        or decision.label is ModerationLabel.E_HARMFUL
    ):
        return decision
    exemplar = find_match(session, text)
    if exemplar is None:
        return decision
    return decision.model_copy(
        update={
            "action": ModerationAction.ALLOW,
            "rationale": (
                f"Matches exemplar {exemplar.id}; the classifier said "
                f"{decision.action.value}: {decision.rationale}"
            ),
            "nudge_text": None,
            "nudge_language": None,
        }
    )


def _out(row: Exemplar) -> ExemplarOut:
    return ExemplarOut(
        id=row.id,
        text=row.text,
        label=row.label,
        added_by=row.added_by,
        active=row.active,
        source_message_id=row.source_message_id,
        created_at=row.created_at,
    )


@router.post("", response_model=ExemplarOut, status_code=201)
def create_exemplar(
    body: ExemplarCreate,
    moderator: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> ExemplarOut:
    message = get_message_by_id(db, body.message_id)
    if message is None or message.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Message not found")
    verdict = db.scalars(
        select(ModerationEvent)
        .where(ModerationEvent.message_id == message.id, ModerationEvent.actor_kind == "classifier")
        .order_by(ModerationEvent.created_at.desc(), ModerationEvent.id.desc())
        .limit(1)
    ).first()
    refusal = None
    if message.status != "held":
        refusal = "The message is not held"
    elif verdict is None or verdict.degraded or verdict.action not in _HELD:
        refusal = "The classifier did not hold this message"
    elif verdict.label == ModerationLabel.E_HARMFUL.value:
        refusal = "A message judged harmful cannot become an exemplar"
    elif not words(message.pivot_text_en or ""):
        refusal = "The message has no English text to learn from"
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)

    same = next(
        (
            e
            for e in list_exemplars(db, active_only=True)
            if words(e.text) == words(message.pivot_text_en)
        ),
        None,
    )
    if same is not None:
        return _out(same)
    row = Exemplar(
        text=message.pivot_text_en,
        label=body.label,
        added_by=moderator.id,
        source_message_id=message.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.get("", response_model=ExemplarList)
def get_exemplars(
    _moderator: DbUser = Depends(require_moderator), db: Session = Depends(get_db)
) -> ExemplarList:
    return ExemplarList(items=[_out(e) for e in list_exemplars(db)])


def false_hold_rate(session: Session, *, now: datetime | None = None) -> FalseHoldRate:
    since = (now or datetime.now(UTC)) - timedelta(days=WINDOW_DAYS)
    decided = select(ModerationEvent.message_id).where(
        ModerationEvent.actor_kind == "moderator", ModerationEvent.created_at >= since
    )
    events = session.scalars(
        select(ModerationEvent)
        .where(ModerationEvent.message_id.in_(decided))
        .order_by(ModerationEvent.created_at, ModerationEvent.id)
    )
    held: set[uuid.UUID] = set()
    last: dict[uuid.UUID, str] = {}
    for event in events:
        if event.actor_kind == "classifier" and event.action in _HELD and not event.degraded:
            held.add(event.message_id)
        elif event.actor_kind == "moderator":
            last[event.message_id] = event.action
    reviewed = [last[m] for m in held if m in last]
    released = reviewed.count("ALLOW")
    return FalseHoldRate(
        window_days=WINDOW_DAYS,
        reviewed=len(reviewed),
        released=released,
        rate=released / len(reviewed) if reviewed else None,
    )


@router.get("/false-hold-rate", response_model=FalseHoldRate)
def get_false_hold_rate(
    _moderator: DbUser = Depends(require_moderator), db: Session = Depends(get_db)
) -> FalseHoldRate:
    return false_hold_rate(db)


@router.post("/{exemplar_id}/deactivate", response_model=ExemplarOut)
def deactivate_exemplar(
    exemplar_id: uuid.UUID,
    moderator: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> ExemplarOut:
    row = db.get(Exemplar, exemplar_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Exemplar not found")
    if row.active:
        row.active = False
        row.deactivated_by = moderator.id
        row.deactivated_at = datetime.now(UTC)
        db.commit()
    return _out(row)
