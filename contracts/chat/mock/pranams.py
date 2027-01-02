"""
`/pranams/*` in the mock chat gateway: the Pranam Wall's rules and status codes, as written in
contracts/chat/pranams.py.

There is no pipeline, so the mock stands one in: a pranam is `received` when sent, and the next
read moves it to `waiting`. Markers in the uploaded BYTES pick what the computer "said":
`[unchecked]` (it could not check), `[hold]`, `[block]`; anything else is ALLOW. The transcript and
translations are labelled stand-ins.

Two things differ from the real gateway. The mock's `POST /media` does not record who uploaded, so
it cannot refuse another person's recording. And it never sweeps old audio. In-memory.
"""

import itertools
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from contracts.chat.circles import CircleKind
from contracts.chat.common import MessageKind, MessageStatus
from contracts.chat.messages import MessageOut
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.moderation import ModerationAction, ModerationLabel
from contracts.chat.pranams import (
    ANNOUNCEMENT_DAYS,
    ANNOUNCEMENTS_PER_PAGE,
    LIVE_PRANAM_STATUSES,
    MAX_PRANAM_AUDIO_BYTES,
    MAX_PRANAMS_PER_DAY,
    TILES_PER_PAGE,
    MyPranam,
    MyPranamState,
    PranamAdvice,
    PranamAnnouncement,
    PranamAnnouncementList,
    PranamApprove,
    PranamCreate,
    PranamReasonIn,
    PranamReviewItem,
    PranamReviewList,
    PranamStatus,
    PranamTile,
    PranamWall,
    PranamWords,
    ReviewedAnnouncement,
    ReviewState,
    my_state_of,
)

router = APIRouter(prefix="/pranams", tags=["pranams"])

_LANGUAGES = ("en", "hi", "te")
_MODERATORS = ("moderator", "admin")
_NOT_FOUND = "Not found"

_pranams: dict[str, dict] = {}
_shown_order = itertools.count(1)


def reset() -> None:
    _pranams.clear()


def _stores():
    from contracts.chat.mock import app as main_mock

    return main_mock


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- who is who -------------------------------------------------------------------------------


def _language(user_id: str) -> str:
    settings = _stores()._settings.get(user_id)
    if settings is not None:
        return settings.preferred_language
    user = mock_admin._users.get(user_id)
    return user.preferred_language if user else "te"


def _name(user_id: str) -> str:
    """A name, never an id; the legacy sign-in's placeholder is not a name (decision 80)."""
    user = mock_admin._users.get(user_id)
    return "A devotee" if user is None or user.name == "Test Elder" else user.name


def _circles_of(user_id: str) -> set[str]:
    memberships = _stores()._memberships
    return {cid for cid, rows in memberships.items() if any(m.user_id == user_id for m in rows)}


# --- announcements ----------------------------------------------------------------------------


def _announcements() -> dict[object, list[MessageOut]]:
    """Every announcement of the last 30 days, its per-circle copies together, oldest copy first.

    The real gateway matches copies by author, text and time (decision 76). The mock's copies get
    their own times, so it groups them by the publish request that made them."""
    stores = _stores()
    request_of = {mid: (key[0], key[1]) for key, mid in mock_admin._published.items()}
    since = _now() - timedelta(days=ANNOUNCEMENT_DAYS)
    groups: dict[object, list[MessageOut]] = {}
    for circle in list(stores._circles.values()):
        if circle.kind is not CircleKind.ANNOUNCEMENT:
            continue
        for message in stores._messages.get(("circle", circle.id), []):
            if (
                message.kind is MessageKind.TEXT
                and message.status is MessageStatus.DELIVERED
                and message.created_at >= since
            ):
                groups.setdefault(request_of.get(message.id, message.id), []).append(message)
    for copies in groups.values():
        copies.sort(key=lambda m: stores._message_seq[m.id])
    return groups


def _mine(copies: list[MessageOut], user_id: str) -> list[MessageOut]:
    circles = _circles_of(user_id)
    return [m for m in copies if m.target_id in circles]


def _visible(message_id: str, user_id: str) -> tuple[object, list[MessageOut]]:
    """The announcement this copy belongs to. 404 unless the copy is in one of my circles."""
    for key, copies in _announcements().items():
        if any(m.id == message_id for m in _mine(copies, user_id)):
            return key, copies
    raise HTTPException(status_code=404, detail=_NOT_FOUND)


def _original_language(message: MessageOut) -> str:
    """`MessageOut` has no source language; the one with no rendering is it."""
    missing = [code for code in _LANGUAGES if code not in {r.language for r in message.renderings}]
    return missing[0] if len(missing) == 1 else "und"


def _latest_of(key: object, user_id: str) -> dict | None:
    rows = [p for p in _pranams.values() if p["key"] == key and p["author"] == user_id]
    return rows[-1] if rows else None


#: The gateway's sentences (app/pranams.py). Machine-written, not read by a native speaker.
_NOT_PUT_UP = {
    "en": "Your pranam was not put on the wall. You may send another.",
    "hi": "आपका प्रणाम दीवार पर नहीं लगाया गया। आप दूसरा भेज सकते हैं।",
    "te": "మీ ప్రణామం గోడపై పెట్టబడలేదు. మీరు మరొకటి పంపవచ్చు.",
}


def _my_view(row: dict) -> MyPranam:
    state = my_state_of(row["status"])
    notice, language = None, None
    if state is MyPranamState.NOT_PUT_ON_THE_WALL:
        language = _language(row["author"])
        language = language if language in _NOT_PUT_UP else "en"
        notice = _NOT_PUT_UP[language]
    return MyPranam(
        id=row["id"],
        state=state,
        sent_at=row["sent_at"],
        notice_text=notice,
        notice_language=language,
    )


def _card(key: object, copies: list[MessageOut], user_id: str) -> PranamAnnouncement:
    message = _mine(copies, user_id)[0]
    language = _language(user_id)
    rendering = next((r for r in message.renderings if r.language == language), None)
    latest = _latest_of(key, user_id)
    return PranamAnnouncement(
        message_id=message.id,
        text=rendering.text if rendering else message.text,
        language=language if rendering else _original_language(message),
        translated=rendering is not None,
        audio=rendering.audio if rendering else None,
        published_at=message.created_at,
        my_pranam=_my_view(latest) if latest else None,
    )


# --- pranams ----------------------------------------------------------------------------------


def _settle() -> None:
    """The stand-in pipeline: it advises and never decides (decision 72)."""
    for row in _pranams.values():
        if row["status"] is not PranamStatus.RECEIVED:
            continue
        row["status"] = PranamStatus.WAITING
        data = row["data"]
        if b"[unchecked]" in data:
            continue
        row["transcript"] = f"[{row['source_language']}] (transcript of the pranam)"
        row["english"] = "(the pranam in English)"
        label, action = ModerationLabel.A_DEVOTIONAL, ModerationAction.ALLOW
        if b"[hold]" in data:
            label, action = ModerationLabel.D_DISPUTATIONAL, ModerationAction.HOLD
        if b"[block]" in data:
            label, action = ModerationLabel.E_HARMFUL, ModerationAction.BLOCK
        row["advice"] = PranamAdvice(label=label, action=action, confidence=0.9)


def _seconds(row: dict) -> int:
    return round(row["duration_ms"] / 1000)


def _hears(row: dict, copies: list[MessageOut], user_id: str) -> bool:
    """The author and the listener are both in some circle that got it (decision 76)."""
    shared = _circles_of(user_id) & _circles_of(row["author"])
    return any(m.target_id in shared for m in copies)


def _words(row: dict, language: str) -> PranamWords | None:
    if not row["show_words"]:
        return None
    if language == row["source_language"]:
        return PranamWords(text=row["transcript"], language=language, translated=False)
    english = row["english"]
    text = english if language == "en" else f"[{language}] {english}"
    return PranamWords(text=text, language=language, translated=True)


def _tile(row: dict, user_id: str) -> PranamTile:
    return PranamTile(
        id=row["id"],
        display_name=_name(row["author"]),
        seconds=_seconds(row),
        shown_at=row["shown_at"],
        words=_words(row, _language(user_id)),
        is_mine=row["author"] == user_id,
    )


def _review_item(row: dict, moderator_id: str) -> PranamReviewItem:
    message = row["message"]
    spoken = row["source_language"]
    transcript = row["transcript"]
    return PranamReviewItem(
        id=row["id"],
        state=ReviewState(row["status"].value),
        display_name=_name(row["author"]),
        seconds=_seconds(row),
        sent_at=row["sent_at"],
        shown_at=row["shown_at"],
        words=_words(row, spoken),
        is_mine=row["author"] == moderator_id,
        transcript=transcript,
        transcript_language=spoken if transcript else None,
        english=row["english"],
        advice=row["advice"],
        announcement=ReviewedAnnouncement(
            message_id=message.id,
            text=message.text,
            language=_original_language(message),
            published_at=message.created_at,
        ),
    )


# --- the elder's routes -----------------------------------------------------------------------


@router.get("/announcements", response_model=PranamAnnouncementList)
def list_announcements(
    before: str | None = Query(default=None),
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> PranamAnnouncementList:
    _settle()
    mine = [
        (key, copies) for key, copies in _announcements().items() if _mine(copies, x_mock_user_id)
    ]
    seq = _stores()._message_seq
    mine.sort(key=lambda pair: seq[_mine(pair[1], x_mock_user_id)[0].id], reverse=True)
    cards = [_card(key, copies, x_mock_user_id) for key, copies in mine]
    if before is not None:
        ids = [card.message_id for card in cards]
        if before not in ids:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        cards = cards[ids.index(before) + 1 :]
    return PranamAnnouncementList(
        items=cards[:ANNOUNCEMENTS_PER_PAGE], has_more=len(cards) > ANNOUNCEMENTS_PER_PAGE
    )


@router.get("/announcements/{message_id}", response_model=PranamWall)
def announcement_wall(
    message_id: str,
    before: str | None = Query(default=None),
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> PranamWall:
    key, copies = _visible(message_id, x_mock_user_id)
    _settle()
    rows = [p for p in _pranams.values() if p["key"] == key and p["shown_order"] is not None]
    rows.sort(key=lambda p: p["shown_order"], reverse=True)
    if before is not None:
        # The cursor may have left the wall since the page was read, so it keeps its place.
        cursor = next((p for p in rows if p["id"] == before), None)
        if cursor is None:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        rows = [p for p in rows if p["shown_order"] < cursor["shown_order"]]
    shown = [
        p for p in rows if p["status"] is PranamStatus.SHOWN and _hears(p, copies, x_mock_user_id)
    ]
    return PranamWall(
        announcement=_card(key, copies, x_mock_user_id),
        items=[_tile(p, x_mock_user_id) for p in shown[:TILES_PER_PAGE]],
        has_more=len(shown) > TILES_PER_PAGE,
    )


@router.post("/announcements/{message_id}", response_model=MyPranam, status_code=201)
def send_pranam(
    message_id: str, body: PranamCreate, x_mock_user_id: str = Header(default="mock-user-1")
) -> MyPranam:
    key, copies = _visible(message_id, x_mock_user_id)
    for row in _pranams.values():
        if row["author"] == x_mock_user_id and row["request_id"] == body.client_request_id:
            if row["key"] != key:
                raise HTTPException(
                    status_code=409, detail="that request id was used for another announcement"
                )
            return _my_view(row)
    media = _stores()._media.get(body.media_ref.uri.removeprefix("media:"))
    if media is None or len(media[0]) > MAX_PRANAM_AUDIO_BYTES:
        raise HTTPException(
            status_code=422,
            detail="media_ref does not refer to a recording of yours that is short enough",
        )
    language = body.source_lang or _language(x_mock_user_id)
    if language not in _LANGUAGES:
        raise HTTPException(status_code=422, detail=f"language {language!r} is not supported")
    if any(
        p["author"] == x_mock_user_id and p["key"] == key and p["status"] in LIVE_PRANAM_STATUSES
        for p in _pranams.values()
    ):
        raise HTTPException(status_code=409, detail="you already have a pranam here")
    day_ago = _now() - timedelta(hours=24)
    sent_today = sum(
        1 for p in _pranams.values() if p["author"] == x_mock_user_id and p["sent_at"] > day_ago
    )
    if sent_today >= MAX_PRANAMS_PER_DAY:
        raise HTTPException(status_code=429, detail="that is all the pranams for today")
    pranam_id = str(uuid.uuid4())
    _pranams[pranam_id] = {
        "id": pranam_id,
        "key": key,
        "message": next(m for m in copies if m.id == message_id),
        "author": x_mock_user_id,
        "request_id": body.client_request_id,
        "status": PranamStatus.RECEIVED,
        "data": media[0],
        "format": media[1],
        "duration_ms": body.media_ref.duration_ms,
        "source_language": language,
        "sent_at": _now(),
        "shown_at": None,
        "shown_order": None,
        "show_words": False,
        "transcript": None,
        "english": None,
        "advice": None,
    }
    return _my_view(_pranams[pranam_id])


@router.post("/{pranam_id}/withdraw", response_model=MyPranam)
def withdraw(pranam_id: str, x_mock_user_id: str = Header(default="mock-user-1")) -> MyPranam:
    row = _pranams.get(pranam_id)
    if row is None or row["author"] != x_mock_user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    row["status"] = PranamStatus.WITHDRAWN
    return _my_view(row)


def _audio(row: dict) -> Response:
    media_type = _stores()._MEDIA_CONTENT_TYPE[row["format"]]
    return Response(content=row["data"], media_type=media_type)


@router.get("/{pranam_id}/audio")
def pranam_audio(pranam_id: str, x_mock_user_id: str = Header(default="mock-user-1")) -> Response:
    """My own, or a shown one I may hear. A moderator reviewing uses `/review/{id}/audio`."""
    row = _pranams.get(pranam_id)
    if row is not None:
        if row["author"] == x_mock_user_id:
            return _audio(row)
        copies = _announcements().get(row["key"], [])
        if (
            row["status"] is PranamStatus.SHOWN
            and _mine(copies, x_mock_user_id)
            and _hears(row, copies, x_mock_user_id)
        ):
            return _audio(row)
    raise HTTPException(status_code=404, detail=_NOT_FOUND)


# --- the moderator's routes -------------------------------------------------------------------


def _moderator(
    x_mock_role: str | None = Header(default=None),
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> str:
    if (x_mock_role or "").lower() not in _MODERATORS:
        raise HTTPException(status_code=403, detail="Insufficient role")
    return x_mock_user_id


def _row(pranam_id: str) -> dict:
    row = _pranams.get(pranam_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return row


def _move(pranam_id: str, expected: PranamStatus, to: PranamStatus) -> dict:
    row = _row(pranam_id)
    if row["status"] is not expected:
        raise HTTPException(status_code=409, detail=f"this pranam is {row['status'].value}")
    row["status"] = to
    return row


@router.get("/review", response_model=PranamReviewList)
def review_list(
    state: ReviewState = ReviewState.WAITING, moderator_id: str = Depends(_moderator)
) -> PranamReviewList:
    _settle()
    rows = [p for p in _pranams.values() if p["status"].value == state.value]
    if state is not ReviewState.WAITING:  # the queue is worked oldest first
        rows.reverse()
    return PranamReviewList(items=[_review_item(p, moderator_id) for p in rows])


@router.get("/review/{pranam_id}/audio")
def review_audio(pranam_id: str, _moderator_id: str = Depends(_moderator)) -> Response:
    row = _row(pranam_id)
    if row["status"] is PranamStatus.WITHDRAWN:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return _audio(row)


@router.post("/{pranam_id}/approve", response_model=PranamReviewItem)
def approve(
    pranam_id: str, body: PranamApprove, moderator_id: str = Depends(_moderator)
) -> PranamReviewItem:
    if _row(pranam_id)["author"] == moderator_id:
        raise HTTPException(status_code=403, detail="someone else has to approve your own pranam")
    if body.show_words and _row(pranam_id)["transcript"] is None:
        raise HTTPException(status_code=409, detail="there are no words to show")
    row = _move(pranam_id, PranamStatus.WAITING, PranamStatus.SHOWN)
    row["show_words"] = body.show_words
    row["shown_at"] = _now()
    row["shown_order"] = next(_shown_order)
    return _review_item(row, moderator_id)


@router.post("/{pranam_id}/decline", response_model=PranamReviewItem)
def decline(
    pranam_id: str, _body: PranamReasonIn, moderator_id: str = Depends(_moderator)
) -> PranamReviewItem:
    return _review_item(_move(pranam_id, PranamStatus.WAITING, PranamStatus.DECLINED), moderator_id)


@router.post("/{pranam_id}/remove", response_model=PranamReviewItem)
def remove(
    pranam_id: str, _body: PranamReasonIn, moderator_id: str = Depends(_moderator)
) -> PranamReviewItem:
    return _review_item(_move(pranam_id, PranamStatus.SHOWN, PranamStatus.REMOVED), moderator_id)
