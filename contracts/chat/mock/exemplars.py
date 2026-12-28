"""Mock of contracts/chat/exemplars.py over the mock moderation queue. In memory."""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from contracts.chat.exemplars import ExemplarCreate, ExemplarList, ExemplarOut, FalseHoldRate
from contracts.chat.moderation import ModerationAction, ModerationActorKind

WINDOW_DAYS = 30

_exemplars: dict[uuid.UUID, ExemplarOut] = {}


def reset() -> None:
    _exemplars.clear()


def build_router(app_module) -> APIRouter:
    """Takes the mock app module, so this file does not import it back."""
    router = APIRouter(prefix="/console/exemplars", tags=["exemplars"])
    moderator = Depends(app_module._require_moderator)

    @router.post("", response_model=ExemplarOut, status_code=201)
    def create(body: ExemplarCreate, who: uuid.UUID = moderator) -> ExemplarOut:
        message = app_module._find_message(str(body.message_id))
        if message is None:
            raise HTTPException(status_code=404, detail="Message not found")
        trail = app_module._events.get(message.id) or []
        if (
            message.status.value != "held"
            or not trail
            or trail[-1].label.value == "E_HARMFUL"
            or not message.text
        ):
            raise HTTPException(status_code=409, detail="This message cannot become an exemplar")
        row = ExemplarOut(
            id=uuid.uuid4(),
            text=f"[en] {message.text}",
            label=body.label,
            added_by=who,
            active=True,
            source_message_id=body.message_id,
            created_at=datetime.now(timezone.utc),
        )
        _exemplars[row.id] = row
        return row

    @router.get("", response_model=ExemplarList)
    def list_all(_who: uuid.UUID = moderator) -> ExemplarList:
        return ExemplarList(items=list(reversed(_exemplars.values())))

    @router.get("/false-hold-rate", response_model=FalseHoldRate)
    def rate(_who: uuid.UUID = moderator) -> FalseHoldRate:
        since = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
        decided = [
            trail[-1].action
            for trail in app_module._events.values()
            if trail[-1].actor_kind is ModerationActorKind.MODERATOR
            and trail[-1].created_at >= since
        ]
        released = sum(1 for action in decided if action is ModerationAction.ALLOW)
        return FalseHoldRate(
            window_days=WINDOW_DAYS,
            reviewed=len(decided),
            released=released,
            rate=released / len(decided) if decided else None,
        )

    @router.post("/{exemplar_id}/deactivate", response_model=ExemplarOut)
    def deactivate(exemplar_id: uuid.UUID, _who: uuid.UUID = moderator) -> ExemplarOut:
        row = _exemplars.get(exemplar_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Exemplar not found")
        _exemplars[exemplar_id] = row.model_copy(update={"active": False})
        return _exemplars[exemplar_id]

    return router
