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

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Header, HTTPException, Response

from contracts.chat.satsang import (
    SPEAKER_VISIBLE_STATUSES,
    STREAM_KEY_BYTES,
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
