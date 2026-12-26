"""
Thought for the Day in the mock chat gateway: the rules of
contracts/chat/thoughts.py. It has no translator or voice, so renderings are
labelled stand-ins and carry no audio. No delivery clock or push. In-memory.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.renderings import Rendering, RenderingDegradedReason
from contracts.chat.thoughts import (
    ThoughtCreate,
    ThoughtList,
    ThoughtOut,
    ThoughtSaved,
    ThoughtSettings,
    ThoughtStatus,
    TodayThought,
    TodayThoughtOut,
)

router = APIRouter(tags=["thoughts"])

# The mock keeps no time zones per user: everyone is in India, which has no DST.
_ZONE = timezone(timedelta(hours=5, minutes=30))

_thoughts: dict[date, ThoughtOut] = {}
_settings: dict[str, ThoughtSettings] = {}


def reset() -> None:
    _thoughts.clear()
    _settings.clear()


def today_date() -> date:
    return datetime.now(_ZONE).date()


def _renderings(text: str) -> list[Rendering]:
    return [
        Rendering(language="en", text=text, degraded_reason=RenderingDegradedReason.TEXT_ONLY),
        *(
            Rendering(
                language=language,
                text=f"[{language}] {text}",
                degraded_reason=RenderingDegradedReason.TTS_SKIPPED,
            )
            for language in ("te", "hi")
        ),
    ]


def _by_id(thought_id: str) -> ThoughtOut:
    for thought in _thoughts.values():
        if thought.id == thought_id:
            return thought
    raise HTTPException(status_code=404, detail="Thought not found")


@router.post("/admin/thoughts", response_model=ThoughtSaved, status_code=201)
def save_thought(
    body: ThoughtCreate, admin_id: str = Depends(mock_admin._require_admin)
) -> ThoughtSaved:
    existing = _thoughts.get(body.date)
    if existing is not None and existing.status is ThoughtStatus.PUBLISHED:
        raise HTTPException(status_code=409, detail="That date's thought is already published")
    thought = ThoughtOut(
        id=str(uuid.uuid4()),
        date=body.date,
        text=body.text,
        source_language=body.source_language,
        status=ThoughtStatus.DRAFT,
        renderings=_renderings(body.text),
        created_by=admin_id,
        created_at=datetime.now(timezone.utc),
    )
    _thoughts[body.date] = thought
    return ThoughtSaved(thought=thought)


@router.get("/admin/thoughts", response_model=ThoughtList)
def list_thoughts(
    start: date = Query(alias="from"),
    end: date = Query(alias="to"),
    _admin: str = Depends(mock_admin._require_admin),
) -> ThoughtList:
    return ThoughtList(items=[t for d, t in sorted(_thoughts.items()) if start <= d <= end])


@router.get("/admin/thoughts/{thought_id}", response_model=ThoughtSaved)
def read_thought(thought_id: str, _admin: str = Depends(mock_admin._require_admin)) -> ThoughtSaved:
    return ThoughtSaved(thought=_by_id(thought_id))


@router.post("/admin/thoughts/{thought_id}/publish", response_model=ThoughtSaved)
def publish_thought(
    thought_id: str, _admin: str = Depends(mock_admin._require_admin)
) -> ThoughtSaved:
    thought = _by_id(thought_id)
    if thought.status is ThoughtStatus.DRAFT:  # publishing twice changes nothing
        thought.status = ThoughtStatus.PUBLISHED
        thought.published_at = datetime.now(timezone.utc)
    return ThoughtSaved(thought=thought)


@router.get("/thoughts/today", response_model=TodayThoughtOut)
def today(x_mock_language: str = Header(default="te")) -> TodayThoughtOut:
    thought = _thoughts.get(today_date())
    if thought is None or thought.status is not ThoughtStatus.PUBLISHED:
        return TodayThoughtOut()
    by_language = {r.language: r for r in thought.renderings}
    rendering = by_language.get(x_mock_language)
    return TodayThoughtOut(
        thought=TodayThought(
            id=thought.id,
            date=thought.date,
            rendering=rendering or by_language["en"],
            translated=rendering is not None,
        )
    )


@router.get("/me/thought-settings", response_model=ThoughtSettings)
def get_thought_settings(x_mock_user_id: str = Header(default="mock-user-1")) -> ThoughtSettings:
    return _settings.get(x_mock_user_id) or ThoughtSettings()


@router.put("/me/thought-settings", response_model=ThoughtSettings)
def put_thought_settings(
    body: ThoughtSettings, x_mock_user_id: str = Header(default="mock-user-1")
) -> ThoughtSettings:
    _settings[x_mock_user_id] = body
    return body
