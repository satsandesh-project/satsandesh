"""
`/sessions*` in the mock chat gateway: what the elder app's satsang screens build against
before the real routes exist.

Same rules as the real gateway, so a client written against this works there: only a moderator
or admin schedules, cancels and ends; the speaker or a moderator may re-key, and anyone else is
told the session does not exist; **at most one session is live at a time**; a
session may go live from 60 minutes before its start and at any time after (a late speaker is
still giving that satsang); and an elder never receives the stream key, the speaker's internal
id, or our bookkeeping.

Two things are faithful to the real server rather than convenient:

- **Going live is not a user action.** `POST /sessions/ingest/publish` is the hook the RTMP
  server itself calls (nginx-rtmp's `on_publish`), carrying the stream NAME (the session id) and
  the key as a separate argument; `.../ingest/done` is `on_publish_done`. The stream is named by
  the session, not the key, because nginx-rtmp names the HLS files after the stream name.
  The key is what authorises going on air, which is why it is a
  credential. An app developer who needs a live session drives these two.
- **The key is returned exactly once**, by create and by rotate. There is no route that reads
  it back, because the real gateway stores only its SHA-256 and could not answer one.

Unlike the real gateway this mock keeps the key in memory in the clear: there is no database to
hash it into, and nothing here is a credential store. In-memory, resets on restart.
"""

import hashlib
import json
import math
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Header, HTTPException, Response

from contracts.chat.satsang import (
    SPEAKER_VISIBLE_STATUSES,
    STREAM_KEY_BYTES,
    CaptionCardCreate,
    CaptionCardOut,
    CaptionCardPosterList,
    CaptionCardPosterOut,
    CaptionCardStatus,
    CaptionCurrentOut,
    CaptionRenderingOut,
    CaptionRenderingStatus,
    QuestionAskerList,
    QuestionAskerOut,
    QuestionCreate,
    QuestionList,
    QuestionOut,
    QuestionStatus,
    SatsangSessionAdminList,
    SatsangSessionCreate,
    SatsangSessionCreated,
    SatsangSessionList,
    SatsangSessionOut,
    SatsangSessionPublic,
    SatsangStatus,
    SpeakerQuestionStatus,
    asker_status_of,
)

router = APIRouter(prefix="/sessions", tags=["satsang"])

_MOD_ROLES = {"moderator", "admin"}
MOCK_INGEST_BASE = "rtmp://localhost:1935/live"
# How early a speaker may start. No late bound: a satsang that begins 40 minutes behind is still
# that satsang, and refusing a live speaker in front of an audience is the worse failure.
GO_LIVE_EARLY_WINDOW = timedelta(minutes=60)
# What an elder is shown: what is coming, what is on now, and what was called off after a
# reminder may already have gone out. Not `ended` -- the archive is a separate feature.
_ELDER_VISIBLE = (SatsangStatus.SCHEDULED, SatsangStatus.LIVE, SatsangStatus.CANCELLED)

_sessions: dict[str, dict] = {}
# session id -> question id -> row. See the questions section at the end of this file.
_questions: dict[str, dict[str, dict]] = {}
_next_ticket = 0
# The real gateway's numbers are settings; these are the pilot's judgment, not measured (D6).
MAX_QUESTIONS_PER_ASKER = 5
MAX_OPEN_QUESTIONS = 100


def reset() -> None:
    global _next_ticket
    _sessions.clear()
    _questions.clear()
    _next_ticket = 0
    _cards.clear()
    _last_card_made.clear()
    _last_card_shown.clear()


def _name(user_id: str) -> str:
    from contracts.chat.mock import admin_org as mock_admin

    user = mock_admin._users.get(user_id)
    return user.name if user else user_id


def _audit(actor_id: str, action: str, row: dict, **details) -> None:
    """One `admin_actions` row, in the admin mock's log, as the real routes write one in the same
    transaction as the change. Never the stream key or the ingest URL: the log is readable by every
    admin, and the key is shown once."""
    from contracts.chat.admin_org import AdminActionKind
    from contracts.chat.mock import admin_org as mock_admin

    mock_admin._log(
        actor_id, AdminActionKind(action), "session", row["id"], title=row["title"], **details
    )


def _require_moderator(site_role: str | None) -> None:
    if (site_role or "").lower() not in _MOD_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient role")


def _row(session_id: str) -> dict:
    row = _sessions.get(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


def _admin_view(row: dict) -> SatsangSessionOut:
    return SatsangSessionOut(
        id=row["id"],
        title=row["title"],
        speaker_user_id=row["speaker_user_id"],
        speaker_name=_name(row["speaker_user_id"]),
        scheduled_start_at=row["scheduled_start_at"],
        status=row["status"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        reminder_sent_at=row["reminder_sent_at"],
        created_by=row["created_by"],
        created_at=row["created_at"],
    )


def _elder_view(row: dict) -> SatsangSessionPublic:
    live = row["status"] is SatsangStatus.LIVE
    return SatsangSessionPublic(
        id=row["id"],
        title=row["title"],
        speaker_name=_name(row["speaker_user_id"]),
        scheduled_start_at=row["scheduled_start_at"],
        status=row["status"],
        hls_url=f"/hls/{row['id']}.m3u8" if live else None,
    )


def _created(row: dict) -> SatsangSessionCreated:
    """The only shape that carries the key -- create and rotate, nothing else."""
    return SatsangSessionCreated(
        session=_admin_view(row),
        stream_key=row["stream_key"],
        ingest_url=f"{MOCK_INGEST_BASE}/{row['id']}?key={row['stream_key']}",
    )


@router.post("", response_model=SatsangSessionCreated, status_code=201)
def schedule_session(
    body: SatsangSessionCreate,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> SatsangSessionCreated:
    _require_moderator(x_mock_role)
    session_id = str(uuid.uuid4())
    _sessions[session_id] = {
        "id": session_id,
        "title": body.title,
        "speaker_user_id": body.speaker_user_id,
        "scheduled_start_at": body.scheduled_start_at,
        "status": SatsangStatus.SCHEDULED,
        "stream_key": secrets.token_urlsafe(STREAM_KEY_BYTES),
        "started_at": None,
        "ended_at": None,
        "reminder_sent_at": None,
        "created_by": x_mock_user_id,
        "created_at": datetime.now(timezone.utc),
    }
    row = _sessions[session_id]
    _audit(
        x_mock_user_id,
        "session.create",
        row,
        speaker_user_id=row["speaker_user_id"],
        scheduled_start_at=row["scheduled_start_at"].isoformat(),
    )
    return _created(row)


@router.get("", response_model=SatsangSessionList)
def list_sessions() -> SatsangSessionList:
    """What an elder sees. Soonest first, so the one that is on now or next is at the top."""
    rows = [r for r in _sessions.values() if r["status"] in _ELDER_VISIBLE]
    rows.sort(key=lambda r: r["scheduled_start_at"])
    return SatsangSessionList(items=[_elder_view(r) for r in rows])


@router.get("/manage", response_model=SatsangSessionAdminList)
def list_sessions_for_console(
    x_mock_role: str | None = Header(default=None),
) -> SatsangSessionAdminList:
    """Every status, newest first -- and still no stream key."""
    _require_moderator(x_mock_role)
    rows = sorted(_sessions.values(), key=lambda r: r["created_at"], reverse=True)
    return SatsangSessionAdminList(items=[_admin_view(r) for r in rows])


@router.get("/{session_id}", response_model=SatsangSessionPublic)
def get_session(session_id: str) -> SatsangSessionPublic:
    """One satsang as an elder sees it, in ANY status (the list leaves out `ended`): how the listen
    screen learns that the satsang it is playing has ended or been called off, instead of guessing
    from its absence in the list. Declared after `/manage`, so that path keeps its own route. An
    unknown or malformed id is 404."""
    return _elder_view(_row(session_id))


@router.post("/{session_id}/cancel", response_model=SatsangSessionOut)
def cancel_session(
    session_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> SatsangSessionOut:
    """Only from `scheduled`. A live satsang is ended, not cancelled."""
    _require_moderator(x_mock_role)
    row = _row(session_id)
    if row["status"] is not SatsangStatus.SCHEDULED:
        raise HTTPException(
            status_code=409, detail=f"a {row['status'].value} satsang cannot be cancelled"
        )
    row["status"] = SatsangStatus.CANCELLED
    # Whether a reminder had gone out: the difference between "nobody noticed" and "people were
    # told to come".
    _audit(x_mock_user_id, "session.cancel", row, reminder_sent=row["reminder_sent_at"] is not None)
    return _admin_view(row)


@router.post("/{session_id}/end", response_model=SatsangSessionOut)
def end_session(
    session_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> SatsangSessionOut:
    """A moderator ends a live satsang by hand: the speaker's phone died and the end-of-stream hook
    never came, or someone has to be cut off. Only from `live`; one that never went on the air is
    cancelled, not ended."""
    _require_moderator(x_mock_role)
    row = _row(session_id)
    if row["status"] is not SatsangStatus.LIVE:
        raise HTTPException(
            status_code=409, detail=f"a {row['status'].value} satsang cannot be ended"
        )
    row["status"] = SatsangStatus.ENDED
    row["ended_at"] = datetime.now(timezone.utc)
    _leave_questions_unanswered(session_id)
    _clear_cards(session_id)
    # Only a person ending it is audited; the RTMP server's own end-of-stream hook below is not.
    _audit(x_mock_user_id, "session.end", row)
    return _admin_view(row)


@router.post("/{session_id}/key", response_model=SatsangSessionCreated)
def rotate_stream_key(
    session_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> SatsangSessionCreated:
    """A new key, shown once; the old one stops working at once. That is how a leaked key is dealt
    with, and the only way to recover one nobody wrote down. Open to the satsang's speaker and to a
    moderator; anyone else gets the 404 a missing session gets, body and all (a 403 would confirm
    that a guessable id is real). Not while live: the running stream's end-of-stream hook would then
    carry a key nobody recognises."""
    row = _sessions.get(session_id)
    is_moderator = (x_mock_role or "").lower() in _MOD_ROLES
    if row is None or not (is_moderator or row["speaker_user_id"] == x_mock_user_id):
        raise HTTPException(status_code=404, detail="Session not found")
    if row["status"] is not SatsangStatus.SCHEDULED:
        raise HTTPException(
            status_code=409, detail=f"a {row['status'].value} satsang cannot be re-keyed"
        )
    row["stream_key"] = secrets.token_urlsafe(STREAM_KEY_BYTES)
    _audit(
        x_mock_user_id,
        "session.rotate_key",
        row,
        by="moderator" if is_moderator else "speaker",
    )
    return _created(row)


# --- the ingest hooks: what the RTMP server calls, not what a person taps ----------------------


def _by_name_and_key(name: str, key: str) -> dict:
    """The stream NAME is the session id and the key comes as a separate argument -- what
    nginx-rtmp actually sends for rtmp://host/live/<session id>?key=<key>."""
    row = _sessions.get(name)
    # 403 and not 404, and the same 403 for a wrong session or a wrong key: a caller must not learn
    # whether some session exists, or which half of the pair was wrong.
    if row is None or not key or not secrets.compare_digest(row["stream_key"], key):
        raise HTTPException(status_code=403, detail="unknown stream key")
    return row


@router.post("/ingest/publish", response_model=SatsangSessionOut)
def on_publish(name: str = Body(...), key: str = Body(...)) -> SatsangSessionOut:
    """nginx-rtmp's `on_publish`: a valid key has started pushing audio, so that session is live.

    Refuses if another satsang is already live (the real gateway has a partial unique index for
    this), or if the session is not `scheduled`, or if it is more than an hour early."""
    row = _by_name_and_key(name, key)
    if row["status"] is not SatsangStatus.SCHEDULED:
        raise HTTPException(status_code=409, detail=f"this satsang is {row['status'].value}")
    if any(r["status"] is SatsangStatus.LIVE for r in _sessions.values()):
        raise HTTPException(status_code=409, detail="another satsang is already live")
    now = datetime.now(timezone.utc)
    if now < row["scheduled_start_at"] - GO_LIVE_EARLY_WINDOW:
        raise HTTPException(status_code=409, detail="too early for this satsang")
    row["status"] = SatsangStatus.LIVE
    row["started_at"] = now
    return _admin_view(row)


@router.post("/ingest/done", response_model=SatsangSessionOut)
def on_publish_done(name: str = Body(...), key: str = Body(...)) -> SatsangSessionOut:
    """nginx-rtmp's `on_publish_done`: the speaker stopped, so the session has ended."""
    row = _by_name_and_key(name, key)
    if row["status"] is not SatsangStatus.LIVE:
        raise HTTPException(status_code=409, detail=f"this satsang is {row['status'].value}")
    row["status"] = SatsangStatus.ENDED
    row["ended_at"] = datetime.now(timezone.utc)
    _leave_questions_unanswered(row["id"])
    _clear_cards(row["id"])
    return _admin_view(row)


# --- a listener's question to the speaker (Week 11 design, D1-D8) ------------------------------
#
# There is no pipeline here, so the mock stands one in, deterministically: a question is `received`
# when it is asked, and the first read of the satsang's questions afterwards settles every received
# one -- `queued`, or `held`, `blocked` or `failed` when its text (or, for a spoken one, its media
# uri) contains `[held]`, `[blocked]` or `[failed]` (`held`, `blocked`, `failed` for a uri). That is
# the only way a client can see every state without a model.

_MARKERS = (
    ("held", QuestionStatus.HELD),
    ("blocked", QuestionStatus.BLOCKED),
    ("failed", QuestionStatus.FAILED),
)
_NOT_SENT_NOTICE = "Your question was not sent to the speaker. You may ask again."
_FAILED_NOTICE = "Something went wrong and your question could not be sent. Please ask again."
_OPEN = (QuestionStatus.RECEIVED, QuestionStatus.QUEUED)
_MOCK_AUDIO = b"mock original audio of a question"


def _live_session(session_id: str) -> dict:
    """The satsang a question is asked in: it must exist, and be on the air (409 otherwise)."""
    row = _row(session_id)
    if row["status"] is SatsangStatus.LIVE:
        return row
    if row["status"] is SatsangStatus.SCHEDULED:
        raise HTTPException(status_code=409, detail="this satsang is not yet live")
    raise HTTPException(status_code=409, detail="this satsang is over")


def _is_speaker(session: dict, user_id: str, role: str | None) -> bool:
    return (role or "").lower() in _MOD_ROLES or session["speaker_user_id"] == user_id


def _require_speaker(session_id: str, user_id: str, role: str | None) -> dict:
    """The speaker's or a moderator's routes: anyone else gets the 404 a missing satsang gets,
    body and all (a 403 would confirm that a guessable id is real), as key rotation does."""
    row = _sessions.get(session_id)
    if row is None or not _is_speaker(row, user_id, role):
        raise HTTPException(status_code=404, detail="Session not found")
    return row


def _questions_of(session_id: str) -> dict[str, dict]:
    return _questions.setdefault(session_id, {})


def _marker(question: dict) -> QuestionStatus:
    text = (question["text"] or "").lower()
    uri = (question["media_ref"].uri if question["media_ref"] else "").lower()
    for word, status in _MARKERS:
        if f"[{word}]" in text or word in uri:
            return status
    return QuestionStatus.QUEUED


def _settle(session_id: str) -> None:
    """The pipeline finishing, between two polls: every `received` question gets its verdict."""
    for question in _questions_of(session_id).values():
        if question["status"] is QuestionStatus.RECEIVED:
            question["status"] = _marker(question)
            if question["status"] is QuestionStatus.QUEUED:
                question["queued_at"] = datetime.now(timezone.utc)


def _leave_questions_unanswered(session_id: str) -> None:
    """The satsang is over: whatever was still open is `unanswered`. A question that never got a
    verdict becomes unanswered for its asker too -- but `queued_at` stays empty, and the speaker is
    shown an unanswered question only if it had been queued, so one nobody ruled on is never
    read."""
    for question in _questions_of(session_id).values():
        if question["status"] in _OPEN:
            question["status"] = QuestionStatus.UNANSWERED


def _asker_name(user_id: str) -> str:
    """A display name, and never the id: the name is `A listener` when the mock does not know it."""
    from contracts.chat.mock import admin_org as mock_admin

    user = mock_admin._users.get(user_id)
    return user.name if user else "A listener"


def _ahead_of(session_id: str, question: dict) -> int:
    return sum(
        1
        for other in _questions_of(session_id).values()
        if other["status"] is QuestionStatus.QUEUED and other["ticket"] < question["ticket"]
    )


def _asker_view(session_id: str, question: dict) -> QuestionAskerOut:
    status = question["status"]
    notice = None
    if status in (QuestionStatus.HELD, QuestionStatus.BLOCKED):
        notice = _NOT_SENT_NOTICE  # one sentence for both: which it was is not the asker's to know
    elif status is QuestionStatus.FAILED:
        notice = _FAILED_NOTICE
    return QuestionAskerOut(
        id=question["id"],
        status=asker_status_of(status),
        asked_at=question["asked_at"],
        questions_ahead=_ahead_of(session_id, question) if status in _OPEN else None,
        notice_text=notice,
        notice_language="en" if notice else None,
    )


def _speaker_sees(question: dict) -> bool:
    if question["status"] not in SPEAKER_VISIBLE_STATUSES:
        return False
    return question["status"] is not QuestionStatus.UNANSWERED or question["queued_at"] is not None


def _speaker_view(session_id: str, question: dict) -> QuestionOut:
    status = SpeakerQuestionStatus(question["status"].value)
    queued = [
        q
        for q in _questions_of(session_id).values()
        if q["status"] is QuestionStatus.QUEUED and q["ticket"] <= question["ticket"]
    ]
    text = question["text"] or "(a spoken question: the mock has no speech model)"
    return QuestionOut(
        id=question["id"],
        ticket=question["ticket"],
        position=len(queued) if status is SpeakerQuestionStatus.QUEUED else None,
        status=status,
        asker_name=_asker_name(question["asker_id"]),
        source_language=question["source_lang"] or "en",
        speaker_language="en",
        speaker_text=text,
        pivot_text_en=text,
        original_audio_url=(
            f"/sessions/{session_id}/questions/{question['id']}/audio"
            if question["media_ref"]
            else None
        ),
        asked_at=question["asked_at"],
        answered_at=question["answered_at"],
    )


@router.post("/{session_id}/questions", response_model=QuestionAskerOut, status_code=201)
def ask_question(
    session_id: str,
    body: QuestionCreate,
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> QuestionAskerOut:
    """Only while the satsang is live. One open question per asker; a few per satsang; a fixed
    number open at once. The asker is the signed-in person, never a field of the body."""
    global _next_ticket
    _live_session(session_id)
    _settle(session_id)
    questions = _questions_of(session_id)
    mine = [q for q in questions.values() if q["asker_id"] == x_mock_user_id]
    if any(q["status"] in _OPEN for q in mine):
        raise HTTPException(status_code=409, detail="you already have an open question")
    if sum(q["status"] is not QuestionStatus.WITHDRAWN for q in mine) >= MAX_QUESTIONS_PER_ASKER:
        raise HTTPException(
            status_code=409, detail="the limit of questions for one satsang is reached"
        )
    if sum(q["status"] in _OPEN for q in questions.values()) >= MAX_OPEN_QUESTIONS:
        raise HTTPException(status_code=409, detail="the speaker has too many questions waiting")
    _next_ticket += 1
    question = {
        "id": f"q-{uuid.uuid4()}",
        "ticket": _next_ticket,
        "asker_id": x_mock_user_id,
        "status": QuestionStatus.RECEIVED,
        "text": body.text,
        "media_ref": body.media_ref,
        "source_lang": body.source_lang,
        "asked_at": datetime.now(timezone.utc),
        "queued_at": None,
        "answered_at": None,
    }
    questions[question["id"]] = question
    return _asker_view(session_id, question)


@router.get("/{session_id}/questions/mine", response_model=QuestionAskerList)
def my_questions(
    session_id: str, x_mock_user_id: str = Header(default="mock-user-1")
) -> QuestionAskerList:
    """The signed-in person's own questions in this satsang, oldest first."""
    _row(session_id)
    _settle(session_id)
    mine = [q for q in _questions_of(session_id).values() if q["asker_id"] == x_mock_user_id]
    mine.sort(key=lambda q: q["ticket"])
    return QuestionAskerList(items=[_asker_view(session_id, q) for q in mine])


@router.get("/{session_id}/questions", response_model=QuestionList)
def question_queue(
    session_id: str,
    since: int = 0,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> QuestionList:
    """The speaker's queue, oldest ticket first, from `since` onwards. Only what a speaker may be
    shown: a question that was held, blocked, failed or withdrawn is not in it."""
    session = _require_speaker(session_id, x_mock_user_id, x_mock_role)
    _settle(session_id)
    shown = [
        q for q in _questions_of(session_id).values() if _speaker_sees(q) and q["ticket"] > since
    ]
    shown.sort(key=lambda q: q["ticket"])
    return QuestionList(
        session_status=session["status"], items=[_speaker_view(session_id, q) for q in shown]
    )


def _queued_question(session_id: str, question_id: str, user_id: str, role: str | None) -> dict:
    _require_speaker(session_id, user_id, role)
    _settle(session_id)
    question = _questions_of(session_id).get(question_id)
    if question is None or not _speaker_sees(question):
        raise HTTPException(status_code=404, detail="Question not found")
    return question


@router.post("/{session_id}/questions/{question_id}/answered", response_model=QuestionOut)
def answer_question(
    session_id: str,
    question_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> QuestionOut:
    """The speaker has read it: "done". Moves a `queued` question to `answered`; pressing it again
    returns the same answer unchanged (a retry after a dropped ack is not an error). Any other
    state cannot be answered (409)."""
    question = _queued_question(session_id, question_id, x_mock_user_id, x_mock_role)
    if question["status"] is QuestionStatus.ANSWERED:
        return _speaker_view(session_id, question)
    if question["status"] is not QuestionStatus.QUEUED:
        raise HTTPException(
            status_code=409, detail=f"a {question['status'].value} question cannot be answered"
        )
    question["status"] = QuestionStatus.ANSWERED
    question["answered_at"] = datetime.now(timezone.utc)
    return _speaker_view(session_id, question)


@router.get("/{session_id}/questions/{question_id}/audio")
def question_audio(
    session_id: str,
    question_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> Response:
    """The asker's own voice, for the speaker (and moderators) only, and only for a question the
    speaker may be shown at all: the audio of a held question is as unreadable as its text."""
    question = _queued_question(session_id, question_id, x_mock_user_id, x_mock_role)
    if not question["media_ref"]:
        raise HTTPException(status_code=404, detail="Question not found")
    return Response(content=_MOCK_AUDIO, media_type="audio/webm")


@router.post("/{session_id}/questions/{question_id}/withdraw", response_model=QuestionAskerOut)
def withdraw_question(
    session_id: str,
    question_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> QuestionAskerOut:
    """The asker takes it back -- only while it is `received`, before any verdict. Anyone else gets
    the 404 an unknown question gets."""
    _row(session_id)
    question = _questions_of(session_id).get(question_id)
    if question is None or question["asker_id"] != x_mock_user_id:
        raise HTTPException(status_code=404, detail="Question not found")
    if question["status"] is not QuestionStatus.RECEIVED:
        raise HTTPException(
            status_code=409,
            detail=f"a {asker_status_of(question['status']).value} question cannot be withdrawn",
        )
    question["status"] = QuestionStatus.WITHDRAWN
    return _asker_view(session_id, question)


# --- the speaker's translated cards (OPEN_QUESTIONS, Week 12, W12-1 to W12-9)
# -----------------------
#
# The same rules the real routes will have, in memory. There are no models, so they are stood in
# deterministically: the English of a non-English card is `[en] <text>`, a translation is
# `[hi] <text>` (made from the English when the card is not English), `[slow]` in the text makes the
# renderings arrive one poll late, and `[render down]` makes them degraded. The clock is `_now`,
# which
# tests move. The numbers are the design's settings (judgment for a pilot, not measured).

CARD_DELAY_S = 15
CARD_LIFETIME_S = 120
SHOW_INTERVAL_S = 10
CREATE_INTERVAL_S = 5
MAX_WAITING_CARDS = 20
_CARD_LANGUAGES = ("hi", "te")  # what the pipeline can render; `en` is the pivot, never rendered
_MOCK_CARD_AUDIO = b"mock audio of a card"

# session id -> card id -> row
_cards: dict[str, dict[str, dict]] = {}
_last_card_made: dict[tuple[str, str], datetime] = {}
_last_card_shown: dict[str, datetime] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cards_of(session_id: str) -> dict[str, dict]:
    return _cards.setdefault(session_id, {})


def _require_card_poster(session_id: str, user_id: str, role: str | None) -> dict:
    """The satsang's speaker or an admin (not a moderator: a card is the speaker's own words,
    W12-1).
    An unknown satsang is a 404; anyone else a 403."""
    row = _row(session_id)
    if (role or "").lower() != "admin" and row["speaker_user_id"] != user_id:
        raise HTTPException(status_code=403, detail="Insufficient role")
    return row


def _card_pivot(card: dict) -> str | None:
    """The English of a card: none for an English card or one the pipeline cannot read."""
    return f"[en] {card['text']}" if card["source"] in _CARD_LANGUAGES else None


def _translatable(card: dict) -> bool:
    return card["source"] == "en" or card["source"] in _CARD_LANGUAGES


def _rendered_languages(card: dict) -> list[str]:
    if not _translatable(card):
        return []
    return [lang for lang in _CARD_LANGUAGES if lang != card["source"]]


def _rendering_state(card: dict) -> str:
    """`pending` until the mock's pipeline has settled the card enough times; `[slow]` takes two."""
    needed = 2 if "[slow]" in card["text"].lower() else 1
    return "done" if card["settled"] >= needed else "pending"


def _settle_cards(session_id: str) -> None:
    """The pipeline finishing, between two reads: every card that is not yet cleared moves on."""
    now = _now()
    for card in _cards_of(session_id).values():
        if card["status"] is CaptionCardStatus.CLEARED:
            continue
        card["settled"] += 1
        if card["status"] is CaptionCardStatus.SHOWN and now >= card["expires_at"]:
            card["status"] = CaptionCardStatus.CLEARED
            card["cleared_at"] = card["expires_at"]
        elif card["status"] is CaptionCardStatus.PREPARING and _rendering_state(card) == "done":
            card["status"] = CaptionCardStatus.READY


def _rendering_text(card: dict, language: str) -> str:
    if "[render down]" in card["text"].lower():
        return card["text"]  # render is down: the card's own words
    return f"[{language}] {_card_pivot(card) or card['text']}"


def _poster_view(card: dict) -> CaptionCardPosterOut:
    done = _rendering_state(card) == "done"
    down = "[render down]" in card["text"].lower()
    renderings = [
        CaptionRenderingOut(
            language=lang,
            status=CaptionRenderingStatus.DONE if done else CaptionRenderingStatus.PENDING,
            text=_rendering_text(card, lang) if done else None,
            degraded=down and done,
            has_audio=done and not down,
        )
        for lang in _rendered_languages(card)
    ]
    return CaptionCardPosterOut(
        id=card["id"],
        status=card["status"],
        text=card["text"],
        source_language=card["source"],
        translatable=_translatable(card),
        pivot_text_en=_card_pivot(card),
        renderings=renderings,
        created_at=card["created_at"],
        shown_at=card["shown_at"],
        visible_at=card["visible_at"],
        expires_at=card["expires_at"],
        cleared_at=card["cleared_at"],
    )


def _ends(card: dict) -> datetime:
    """When the card comes off listeners' screens: its lifetime, or the moment its take-down (or its
    replacement) reaches the stream, whichever is first."""
    cleared = card["cleared_at"]
    return card["expires_at"] if cleared is None else min(card["expires_at"], cleared)


def _current_card(session_id: str) -> dict | None:
    """The card on listeners' screens now, or the next to be. A card the speaker took down or
    replaced stays until its end (the stream's delay), and while it is leaving it comes first."""
    now = _now()
    live = [
        c for c in _cards_of(session_id).values() if c["shown_at"] is not None and _ends(c) > now
    ]
    return min(live, key=lambda c: c["visible_at"]) if live else None


def _seconds_until(moment: datetime) -> int:
    return max(0, math.ceil((moment - _now()).total_seconds()))


def _listener_view(session_id: str, card: dict, lang: str) -> CaptionCardOut:
    """The card in the language this listener reads, and honestly in another when that one is not
    ready, is down, or cannot be made (W12-3)."""
    source = card["source"]
    base = dict(
        id=card["id"],
        posted_at=card["shown_at"],
        visible_in_s=_seconds_until(card["visible_at"]),
        expires_in_s=_seconds_until(_ends(card)),
    )
    original = dict(text=card["text"], language=source, in_your_language=False)
    if lang == source:
        return CaptionCardOut(**base, text=card["text"], language=source, in_your_language=True)
    if not _translatable(card):
        return CaptionCardOut(**base, **original)
    if lang == "en":
        return CaptionCardOut(**base, text=_card_pivot(card), language="en", in_your_language=True)
    if lang in _rendered_languages(card):
        if _rendering_state(card) == "pending":
            return CaptionCardOut(**base, **original, translation_pending=True)
        if "[render down]" in card["text"].lower():
            return CaptionCardOut(**base, **original, degraded=True)
        return CaptionCardOut(
            **base,
            text=_rendering_text(card, lang),
            language=lang,
            in_your_language=True,
            audio_url=f"/sessions/{session_id}/captions/{card['id']}/audio/{lang}",
        )
    return CaptionCardOut(**base, **original)


def _clear_cards(session_id: str) -> None:
    """The satsang is over: whatever card is up comes down, in the same breath (W12-1)."""
    now = _now()
    for card in _cards_of(session_id).values():
        if card["status"] is CaptionCardStatus.SHOWN:
            card["status"] = CaptionCardStatus.CLEARED
            card["cleared_at"] = now


@router.post("/{session_id}/captions", response_model=CaptionCardPosterOut, status_code=201)
def make_card(
    session_id: str,
    body: CaptionCardCreate,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> CaptionCardPosterOut:
    """Prepared while the satsang is scheduled or live; nothing once it is over (W12-1)."""
    session = _require_card_poster(session_id, x_mock_user_id, x_mock_role)
    if session["status"] in (SatsangStatus.ENDED, SatsangStatus.CANCELLED):
        raise HTTPException(status_code=409, detail="this satsang is over")
    _settle_cards(session_id)
    now = _now()
    last = _last_card_made.get((session_id, x_mock_user_id))
    if last is not None and (now - last).total_seconds() < CREATE_INTERVAL_S:
        raise HTTPException(status_code=429, detail="a card was made a moment ago")
    waiting = [
        c
        for c in _cards_of(session_id).values()
        if c["status"] in (CaptionCardStatus.PREPARING, CaptionCardStatus.READY)
    ]
    if len(waiting) >= MAX_WAITING_CARDS:
        raise HTTPException(status_code=409, detail="too many cards are waiting")
    card = {
        "id": f"cap-{uuid.uuid4()}",
        "text": body.text,
        "source": body.source_language or "en",
        "status": CaptionCardStatus.PREPARING,
        "created_at": now,
        "shown_at": None,
        "visible_at": None,
        "expires_at": None,
        "cleared_at": None,
        "settled": 0,
    }
    _cards_of(session_id)[card["id"]] = card
    _last_card_made[(session_id, x_mock_user_id)] = now
    return _poster_view(card)


@router.get("/{session_id}/captions", response_model=CaptionCardPosterList)
def list_cards(
    session_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> CaptionCardPosterList:
    session = _require_card_poster(session_id, x_mock_user_id, x_mock_role)
    _settle_cards(session_id)
    cards = sorted(_cards_of(session_id).values(), key=lambda c: c["created_at"], reverse=True)
    return CaptionCardPosterList(
        session_status=session["status"], items=[_poster_view(c) for c in cards]
    )


def _card_or_404(session_id: str, card_id: str) -> dict:
    card = _cards_of(session_id).get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


@router.post("/{session_id}/captions/{card_id}/show", response_model=CaptionCardPosterOut)
def show_card(
    session_id: str,
    card_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> CaptionCardPosterOut:
    """Only while the satsang is live. The card that was up comes down. Visible to listeners after
    the
    stream's delay, and up for its lifetime from then."""
    session = _require_card_poster(session_id, x_mock_user_id, x_mock_role)
    card = _card_or_404(session_id, card_id)
    if session["status"] is not SatsangStatus.LIVE:
        raise HTTPException(
            status_code=409,
            detail="this satsang is not yet live"
            if session["status"] is SatsangStatus.SCHEDULED
            else "this satsang is over",
        )
    if card["status"] is CaptionCardStatus.SHOWN:
        return _poster_view(card)
    if card["status"] is CaptionCardStatus.CLEARED:
        raise HTTPException(status_code=409, detail="a cleared card cannot be shown again")
    now = _now()
    last = _last_card_shown.get(session_id)
    if last is not None and (now - last).total_seconds() < SHOW_INTERVAL_S:
        raise HTTPException(status_code=429, detail="a card was shown a moment ago")
    visible = now + timedelta(seconds=CARD_DELAY_S)
    for other in _cards_of(session_id).values():
        if other["status"] is CaptionCardStatus.SHOWN:
            other["status"] = CaptionCardStatus.CLEARED
            other["cleared_at"] = min(other["expires_at"], visible)  # when the new one appears
    card["status"] = CaptionCardStatus.SHOWN
    card["shown_at"] = now
    card["visible_at"] = visible
    card["expires_at"] = card["visible_at"] + timedelta(seconds=CARD_LIFETIME_S)
    _last_card_shown[session_id] = now
    return _poster_view(card)


@router.post("/{session_id}/captions/{card_id}/clear", response_model=CaptionCardPosterOut)
def clear_card(
    session_id: str,
    card_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> CaptionCardPosterOut:
    """Takes a card down (off listeners' screens a stream's delay later, like the show), or discards
    one that was never shown. Repeating it changes nothing."""
    _require_card_poster(session_id, x_mock_user_id, x_mock_role)
    card = _card_or_404(session_id, card_id)
    if card["status"] is not CaptionCardStatus.CLEARED:
        now = _now()
        leaves = now
        if card["status"] is CaptionCardStatus.SHOWN:
            leaves = min(now + timedelta(seconds=CARD_DELAY_S), card["expires_at"])
        card["status"] = CaptionCardStatus.CLEARED
        card["cleared_at"] = leaves
    return _poster_view(card)


@router.get("/{session_id}/captions/current", response_model=CaptionCurrentOut)
def current_card(
    session_id: str,
    response: Response,
    lang: str = "en",
    if_none_match: str | None = Header(default=None),
) -> CaptionCurrentOut | Response:
    """What a listener's poll gets (W12-5): the current card in their language, or none, with an
    ETag
    that changes when what they should show changes (the countdown fields do not count, so a poll
    that finds nothing new is a 304 and the page keeps counting)."""
    session = _row(session_id)
    _settle_cards(session_id)
    card = _current_card(session_id) if session["status"] is SatsangStatus.LIVE else None
    view = _listener_view(session_id, card, lang) if card is not None else None
    phase = "none" if view is None else ("waiting" if view.visible_in_s > 0 else "visible")
    fingerprint = json.dumps(
        [session["status"].value, phase]
        + (
            []
            if view is None
            else [
                card["status"].value,
                view.model_dump(mode="json", exclude={"visible_in_s", "expires_in_s"}),
            ]
        ),
        sort_keys=True,
    )
    etag = '"' + hashlib.sha256(fingerprint.encode()).hexdigest()[:16] + '"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return CaptionCurrentOut(session_status=session["status"], card=view)


@router.get("/{session_id}/captions/{card_id}/audio/{lang}")
def card_audio(session_id: str, card_id: str, lang: str) -> Response:
    """The quote's voice, for any signed-in listener, once the card has been shown and only for a
    language that was really rendered."""
    _row(session_id)
    _settle_cards(session_id)
    card = _card_or_404(session_id, card_id)
    if (
        card["shown_at"] is None
        or lang not in _rendered_languages(card)
        or _rendering_state(card) != "done"
        or "[render down]" in card["text"].lower()
    ):
        raise HTTPException(status_code=404, detail="Audio not found")
    return Response(content=_MOCK_CARD_AUDIO, media_type="audio/wav")
