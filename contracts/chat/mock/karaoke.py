"""
`/karaoke/*` in the mock chat gateway: what the elder app's bhajan karaoke screens build against
before the real routes exist. In memory; resets on restart.

Same rules as the real gateway, so a client written against this works there:

- Anyone signed in reads sessions, the clock, songs and their audio, and sends suggestions (and
  sees only their own).
- Only a site moderator or admin (`X-Mock-Role: moderator|admin`) adds songs, uploads their audio,
  schedules sessions, starts one now, cancels one and decides suggestions; anyone else gets 403.
- A session's status comes from the clock: scheduled before `start_at`, live while its songs play,
  ended after; only `cancelled` is stored. "Start now" moves `start_at` to a few seconds from now.
- A song with no recording cannot be put in a session (409).
- A song's title, lyrics and length can be replaced (`PUT /karaoke/songs/{id}`), except while a
  session with it is live, or if the new length would bring an ended one back to live (409).
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Request, Response

from contracts.chat.karaoke import (
    MAX_SONG_AUDIO_BYTES,
    MAX_SONGS_PER_SESSION,
    SONG_AUDIO_TYPES,
    KaraokeSessionCreate,
    KaraokeSessionList,
    KaraokeSessionOut,
    ServerTime,
    SessionSong,
    SessionSongAdd,
    SessionStatus,
    SongCreate,
    SongList,
    SongOut,
    SongSummary,
    SongUpdate,
    SuggestionCreate,
    SuggestionDecision,
    SuggestionList,
    SuggestionOut,
    SuggestionStatus,
    session_timeline,
)

router = APIRouter(prefix="/karaoke", tags=["karaoke"])

_ADMIN_ROLES = {"moderator", "admin"}
# "Start now" begins this many seconds ahead, so every phone has time to count down together.
START_NOW_LEAD = timedelta(seconds=5)
# Ended sessions stay listed this long.
RECENT_WINDOW = timedelta(hours=24)

_songs: dict[str, dict] = {}
_audio: dict[str, tuple[str, bytes]] = {}
_sessions: dict[str, dict] = {}
_suggestions: dict[str, dict] = {}


def reset() -> None:
    for store in (_songs, _audio, _sessions, _suggestions):
        store.clear()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_admin(role: str | None) -> None:
    if role not in _ADMIN_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient role")


def _name(user_id: str) -> str:
    from contracts.chat.mock import admin_org as mock_admin

    user = mock_admin._users.get(user_id)
    return user.name if user else user_id


def _summary(row: dict) -> SongSummary:
    return SongSummary(
        id=row["id"],
        title=row["title"],
        language=row["language"],
        duration_s=row["duration_s"],
        has_audio=row["id"] in _audio,
    )


def _song_out(row: dict) -> SongOut:
    return SongOut(
        **_summary(row).model_dump(exclude={"contract_version"}),
        lines=row["lines"],
        audio_url=f"/karaoke/songs/{row['id']}/audio",
        created_at=row["created_at"],
    )


def _session_out(row: dict) -> KaraokeSessionOut:
    songs = [_songs[sid] for sid in row["song_ids"]]
    offsets, total = session_timeline([s["duration_s"] for s in songs])
    now = _now()
    if row["cancelled"]:
        status = SessionStatus.CANCELLED
    elif now < row["start_at"]:
        status = SessionStatus.SCHEDULED
    elif now < row["start_at"] + timedelta(seconds=total):
        status = SessionStatus.LIVE
    else:
        status = SessionStatus.ENDED
    return KaraokeSessionOut(
        id=row["id"],
        title=row["title"],
        start_at=row["start_at"],
        status=status,
        songs=[
            SessionSong(
                song_id=s["id"],
                title=s["title"],
                language=s["language"],
                duration_s=s["duration_s"],
                offset_s=offset,
            )
            for s, offset in zip(songs, offsets, strict=True)
        ],
        total_duration_s=total,
        started_early=row["started_early"],
        server_now=now,
    )


def _session(session_id: str) -> dict:
    row = _sessions.get(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


def _suggestion_out(row: dict) -> SuggestionOut:
    return SuggestionOut(
        id=row["id"],
        title=row["title"],
        note=row["note"],
        status=row["status"],
        suggested_by_name=_name(row["by"]),
        created_at=row["created_at"],
    )


# --- the clock ---------------------------------------------------------------------------------


@router.get("/time", response_model=ServerTime)
def server_time() -> ServerTime:
    return ServerTime(now=_now())


# --- songs -------------------------------------------------------------------------------------


@router.post("/songs", response_model=SongOut, status_code=201)
def add_song(body: SongCreate, x_mock_role: str | None = Header(default=None)) -> SongOut:
    _require_admin(x_mock_role)
    sid = str(uuid.uuid4())
    _songs[sid] = {
        "id": sid,
        "title": body.title,
        "language": body.language,
        "duration_s": body.duration_s,
        "lines": body.lines,
        "created_at": _now(),
    }
    return _song_out(_songs[sid])


@router.put("/songs/{song_id}", response_model=SongOut)
def update_song(
    song_id: str, body: SongUpdate, x_mock_role: str | None = Header(default=None)
) -> SongOut:
    _require_admin(x_mock_role)
    row = _songs.get(song_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    now = _now()
    for session in _sessions.values():
        if song_id not in session["song_ids"]:
            continue
        if _session_out(session).status is SessionStatus.LIVE:
            raise HTTPException(status_code=409, detail="The song is playing in a live session now")
        _, new_total = session_timeline(
            [
                body.duration_s if sid == song_id else _songs[sid]["duration_s"]
                for sid in session["song_ids"]
            ]
        )
        end = session["start_at"] + timedelta(seconds=new_total)
        if not session["cancelled"] and session["start_at"] <= now < end:
            raise HTTPException(
                status_code=409, detail="The new length would restart a session that has ended"
            )
    row.update(title=body.title, duration_s=body.duration_s, lines=body.lines)
    return _song_out(row)


@router.put("/songs/{song_id}/audio", response_model=SongSummary)
async def upload_song_audio(
    song_id: str, request: Request, x_mock_role: str | None = Header(default=None)
) -> SongSummary:
    _require_admin(x_mock_role)
    row = _songs.get(song_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    content_type = request.headers.get("content-type", "").split(";")[0].strip()
    if content_type not in SONG_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported audio type")
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="Empty audio")
    if len(data) > MAX_SONG_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Audio too large")
    _audio[song_id] = (content_type, data)
    return _summary(row)


@router.get("/songs", response_model=SongList)
def list_songs(x_mock_role: str | None = Header(default=None)) -> SongList:
    _require_admin(x_mock_role)
    rows = sorted(_songs.values(), key=lambda r: r["title"].lower())
    return SongList(items=[_summary(r) for r in rows])


@router.get("/songs/{song_id}", response_model=SongOut)
def get_song(song_id: str) -> SongOut:
    row = _songs.get(song_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    return _song_out(row)


@router.get("/songs/{song_id}/audio")
def get_song_audio(song_id: str) -> Response:
    if song_id not in _audio:
        raise HTTPException(status_code=404, detail="No recording for this song")
    content_type, data = _audio[song_id]
    return Response(content=data, media_type=content_type)


# --- sessions ----------------------------------------------------------------------------------


@router.post("/sessions", response_model=KaraokeSessionOut, status_code=201)
def schedule_session(
    body: KaraokeSessionCreate, x_mock_role: str | None = Header(default=None)
) -> KaraokeSessionOut:
    _require_admin(x_mock_role)
    for sid in body.song_ids:
        if sid not in _songs:
            raise HTTPException(status_code=404, detail="Song not found")
        if sid not in _audio:
            raise HTTPException(status_code=409, detail="A song has no recording yet")
    session_id = str(uuid.uuid4())
    _sessions[session_id] = {
        "id": session_id,
        "title": body.title,
        "start_at": body.start_at,
        "song_ids": list(body.song_ids),
        "cancelled": False,
        "started_early": False,
    }
    return _session_out(_sessions[session_id])


@router.get("/sessions", response_model=KaraokeSessionList)
def list_sessions() -> KaraokeSessionList:
    now = _now()
    shown = []
    for row in _sessions.values():
        out = _session_out(row)
        recent_end = out.start_at + timedelta(seconds=out.total_duration_s) + RECENT_WINDOW
        if out.status in (SessionStatus.ENDED, SessionStatus.CANCELLED) and now > recent_end:
            continue
        shown.append(out)
    order = {SessionStatus.LIVE: 0, SessionStatus.SCHEDULED: 1}
    shown.sort(key=lambda o: (order.get(o.status, 2), o.start_at))
    return KaraokeSessionList(items=shown)


@router.get("/sessions/{session_id}", response_model=KaraokeSessionOut)
def get_session(session_id: str) -> KaraokeSessionOut:
    return _session_out(_session(session_id))


@router.post("/sessions/{session_id}/start-now", response_model=KaraokeSessionOut)
def start_now(session_id: str, x_mock_role: str | None = Header(default=None)) -> KaraokeSessionOut:
    _require_admin(x_mock_role)
    row = _session(session_id)
    current = _session_out(row)
    if current.status is not SessionStatus.SCHEDULED:
        raise HTTPException(
            status_code=409, detail=f"a {current.status.value} session cannot start now"
        )
    row["start_at"] = _now() + START_NOW_LEAD
    row["started_early"] = True
    return _session_out(row)


@router.post("/sessions/{session_id}/songs", response_model=KaraokeSessionOut)
def add_song_to_session(
    session_id: str, body: SessionSongAdd, x_mock_role: str | None = Header(default=None)
) -> KaraokeSessionOut:
    _require_admin(x_mock_role)
    row = _session(session_id)
    if body.song_id not in _songs:
        raise HTTPException(status_code=404, detail="Song not found")
    current = _session_out(row)
    if current.status is not SessionStatus.SCHEDULED:
        raise HTTPException(
            status_code=409, detail=f"a {current.status.value} session cannot take new songs"
        )
    if body.song_id not in _audio:
        raise HTTPException(status_code=409, detail="The song has no recording yet")
    if len(row["song_ids"]) >= MAX_SONGS_PER_SESSION:
        raise HTTPException(status_code=409, detail="The session is full")
    row["song_ids"].append(body.song_id)
    return _session_out(row)


@router.post("/sessions/{session_id}/cancel", response_model=KaraokeSessionOut)
def cancel_session(
    session_id: str, x_mock_role: str | None = Header(default=None)
) -> KaraokeSessionOut:
    _require_admin(x_mock_role)
    row = _session(session_id)
    current = _session_out(row)
    if current.status in (SessionStatus.ENDED, SessionStatus.CANCELLED):
        raise HTTPException(
            status_code=409, detail=f"a {current.status.value} session cannot be cancelled"
        )
    row["cancelled"] = True
    return _session_out(row)


# --- suggestions -------------------------------------------------------------------------------


@router.post("/suggestions", response_model=SuggestionOut, status_code=201)
def suggest(
    body: SuggestionCreate, x_mock_user_id: str = Header(default="mock-user-1")
) -> SuggestionOut:
    sid = str(uuid.uuid4())
    _suggestions[sid] = {
        "id": sid,
        "title": body.title,
        "note": body.note,
        "status": SuggestionStatus.PENDING,
        "by": x_mock_user_id,
        "created_at": _now(),
    }
    return _suggestion_out(_suggestions[sid])


@router.get("/suggestions", response_model=SuggestionList)
def list_suggestions(
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_role: str | None = Header(default=None),
) -> SuggestionList:
    rows = list(_suggestions.values())
    if x_mock_role not in _ADMIN_ROLES:
        rows = [r for r in rows if r["by"] == x_mock_user_id]
    rows.sort(key=lambda r: r["created_at"], reverse=True)
    return SuggestionList(items=[_suggestion_out(r) for r in rows])


@router.post("/suggestions/{suggestion_id}/decide", response_model=SuggestionOut)
def decide(
    suggestion_id: str, body: SuggestionDecision, x_mock_role: str | None = Header(default=None)
) -> SuggestionOut:
    _require_admin(x_mock_role)
    row = _suggestions.get(suggestion_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    if row["status"] is not SuggestionStatus.PENDING:
        raise HTTPException(status_code=409, detail="Already decided")
    row["status"] = body.status
    return _suggestion_out(row)
