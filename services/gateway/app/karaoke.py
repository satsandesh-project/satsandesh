"""Bhajan karaoke sessions (`/karaoke/*`, contracts/chat/karaoke.py).

An admin schedules a session: a start time and songs in order. At the start time it begins by
itself: there is no "play" request, only `start_at` and each song's offset, from which every phone
works out where it is (`GET /karaoke/time` gives them the server's clock). The status is computed
from the clock on every read; only a cancellation is stored. An admin may start a session now (it
begins a few seconds later, so the phones count down together) or cancel it.

Who may do what: adding songs and their recordings, changing a song's lyrics, listing all songs, scheduling, starting early,
cancelling and deciding suggestions need a site moderator or admin with a **signed** token (the same
rule as the satsang routes, `app.satsang.require_moderator`). Reading sessions, songs, recordings and
the clock, and suggesting, need only to be signed in. Nothing here is scoped to a circle.

A recording is kept in the database (`karaoke_songs.audio`) so it survives a host whose disk is
wiped on restart. It is read with the sign-in header like voice notes, so the app fetches it into a
blob URL; a whole song is a few MB.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from contracts.chat.karaoke import (
    MAX_SONG_AUDIO_BYTES,
    MAX_SONGS_PER_SESSION,
    SONG_AUDIO_TYPES,
    KaraokeSessionCreate,
    KaraokeSessionList,
    KaraokeSessionOut,
    LyricLine,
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
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer

from app.auth import bearer, get_current_user
from app.db.base import get_db
from app.db.karaoke import KaraokeSession, KaraokeSessionSong, KaraokeSong, KaraokeSuggestion
from app.db.models import User as DbUser
from app.media import read_body_capped
from app.models import User
from app.satsang import require_moderator
from app.tokens import looks_like_jwt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/karaoke", tags=["karaoke"])

_MOD_ROLES = ("moderator", "admin")
# "Start now" begins this far ahead, so every phone counts down together.
START_NOW_LEAD = timedelta(seconds=5)
# Ended or cancelled sessions stay listed this long.
RECENT_WINDOW = timedelta(hours=24)
_LIST_LIMIT = 50


def _now() -> datetime:
    return datetime.now(UTC)


def _uuid_or_404(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=404, detail=f"{what} not found") from None


def _caller_row(db: Session, user: User) -> DbUser | None:
    try:
        return db.get(DbUser, uuid.UUID(user.id))
    except ValueError:
        return None


# --- mapping -----------------------------------------------------------------------------------


def _summary(row: KaraokeSong) -> SongSummary:
    return SongSummary(
        id=str(row.id),
        title=row.title,
        language=row.language,
        duration_s=row.duration_s,
        has_audio=row.audio_type is not None,
    )


def _song_out(db: Session, row: KaraokeSong) -> SongOut:
    # The recording is cached by browsers for a day (see get_song_audio), so its URL carries a
    # version: a re-uploaded recording gets a new URL instead of a day of the old one. The size is
    # the version: Postgres reads it from the value's header without loading the recording.
    size = db.scalar(select(func.octet_length(KaraokeSong.audio)).where(KaraokeSong.id == row.id))
    return SongOut(
        **_summary(row).model_dump(exclude={"contract_version"}),
        lines=[LyricLine.model_validate(line) for line in row.lines],
        audio_url=f"/karaoke/songs/{row.id}/audio?v={size or 0}",
        created_at=row.created_at,
    )


def _session_songs(db: Session, session_id: uuid.UUID) -> list[KaraokeSong]:
    return list(
        db.execute(
            select(KaraokeSong)
            .join(KaraokeSessionSong, KaraokeSessionSong.song_id == KaraokeSong.id)
            .where(KaraokeSessionSong.session_id == session_id)
            .order_by(KaraokeSessionSong.position)
        ).scalars()
    )


def _status(row: KaraokeSession, total: float, now: datetime) -> SessionStatus:
    if row.cancelled_at is not None:
        return SessionStatus.CANCELLED
    if now < row.start_at:
        return SessionStatus.SCHEDULED
    if now < row.start_at + timedelta(seconds=total):
        return SessionStatus.LIVE
    return SessionStatus.ENDED


def _session_out(
    db: Session, row: KaraokeSession, now: datetime | None = None
) -> KaraokeSessionOut:
    now = now or _now()
    songs = _session_songs(db, row.id)
    offsets, total = session_timeline([s.duration_s for s in songs])
    return KaraokeSessionOut(
        id=str(row.id),
        title=row.title,
        start_at=row.start_at,
        status=_status(row, total, now),
        songs=[
            SessionSong(
                song_id=str(s.id),
                title=s.title,
                language=s.language,
                duration_s=s.duration_s,
                offset_s=offset,
            )
            for s, offset in zip(songs, offsets, strict=True)
        ],
        total_duration_s=total,
        started_early=row.started_early,
        server_now=now,
    )


def _session_row(db: Session, session_id: str, *, lock: bool = False) -> KaraokeSession:
    sid = _uuid_or_404(session_id, "Session")
    stmt = select(KaraokeSession).where(KaraokeSession.id == sid)
    row = db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


def _suggestion_out(row: KaraokeSuggestion, names: dict[uuid.UUID, str]) -> SuggestionOut:
    return SuggestionOut(
        id=str(row.id),
        title=row.title,
        note=row.note,
        status=SuggestionStatus(row.status),
        suggested_by_name=names.get(row.suggested_by, ""),
        created_at=row.created_at,
    )


def _names(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(db.execute(select(DbUser.id, DbUser.name).where(DbUser.id.in_(ids))).all())


# --- the clock ---------------------------------------------------------------------------------


@router.get("/time", response_model=ServerTime)
def server_time() -> ServerTime:
    """Open to anyone: a clock reading reveals nothing, and the player asks it before sign-in
    state matters."""
    return ServerTime(now=_now())


# --- songs -------------------------------------------------------------------------------------


@router.post("/songs", response_model=SongOut, status_code=201)
def add_song(
    body: SongCreate,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> SongOut:
    row = KaraokeSong(
        title=body.title,
        language=body.language,
        duration_s=body.duration_s,
        lines=[line.model_dump(mode="json", exclude={"contract_version"}) for line in body.lines],
        created_by=caller.id,
    )
    db.add(row)
    db.commit()
    logger.info("karaoke song %s added", row.id)
    return _song_out(db, row)


@router.put("/songs/{song_id}", response_model=SongOut)
def update_song(
    song_id: str,
    body: SongUpdate,
    _caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> SongOut:
    """Replace a song's title, lyrics and length. Sessions read the song on every request, so
    the ones that have it pick the change up; a changed length moves the songs after it, which is
    why a song in a live session cannot be changed, and why a longer length that would bring an
    ended session back to live is refused too. The song row is locked so a concurrent edit waits
    for this one."""
    row = db.execute(
        select(KaraokeSong).where(KaraokeSong.id == _uuid_or_404(song_id, "Song")).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    now = _now()
    sessions = db.execute(
        select(KaraokeSession)
        .join(KaraokeSessionSong, KaraokeSessionSong.session_id == KaraokeSession.id)
        .where(
            KaraokeSessionSong.song_id == row.id,
            KaraokeSession.cancelled_at.is_(None),
            KaraokeSession.start_at <= now,
        )
        .distinct()
    ).scalars()
    for session in sessions:
        songs = _session_songs(db, session.id)
        _, total = session_timeline([s.duration_s for s in songs])
        if _status(session, total, now) is SessionStatus.LIVE:
            raise HTTPException(status_code=409, detail="The song is playing in a live session now")
        _, new_total = session_timeline(
            [body.duration_s if s.id == row.id else s.duration_s for s in songs]
        )
        if _status(session, new_total, now) is SessionStatus.LIVE:
            raise HTTPException(
                status_code=409, detail="The new length would restart a session that has ended"
            )
    row.title = body.title
    row.duration_s = body.duration_s
    row.lines = [line.model_dump(mode="json", exclude={"contract_version"}) for line in body.lines]
    db.commit()
    logger.info("karaoke song %s changed", row.id)
    return _song_out(db, row)


@router.put("/songs/{song_id}/audio", response_model=SongSummary)
async def upload_song_audio(
    song_id: str,
    request: Request,
    _caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> SongSummary:
    sid = _uuid_or_404(song_id, "Song")
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in SONG_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported audio type")
    data = await read_body_capped(request, MAX_SONG_AUDIO_BYTES)
    if not data:
        raise HTTPException(status_code=400, detail="Empty audio")
    row = db.get(KaraokeSong, sid)
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    row.audio = data
    row.audio_type = content_type
    db.commit()
    logger.info("karaoke song %s: recording stored (%d bytes)", row.id, len(data))
    return _summary(row)


@router.get("/songs", response_model=SongList)
def list_songs(
    _caller: DbUser = Depends(require_moderator), db: Session = Depends(get_db)
) -> SongList:
    rows = db.execute(select(KaraokeSong).order_by(KaraokeSong.title)).scalars()
    return SongList(items=[_summary(r) for r in rows])


@router.get("/songs/{song_id}", response_model=SongOut)
def get_song(
    song_id: str, _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> SongOut:
    row = db.get(KaraokeSong, _uuid_or_404(song_id, "Song"))
    if row is None:
        raise HTTPException(status_code=404, detail="Song not found")
    return _song_out(db, row)


@router.get("/songs/{song_id}/audio")
def get_song_audio(
    song_id: str, _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    row = db.execute(
        select(KaraokeSong)
        .options(undefer(KaraokeSong.audio))
        .where(KaraokeSong.id == _uuid_or_404(song_id, "Song"))
    ).scalar_one_or_none()
    if row is None or row.audio is None:
        raise HTTPException(status_code=404, detail="No recording for this song")
    return Response(
        content=row.audio,
        media_type=row.audio_type,
        # The same song is played every session: let the browser keep it.
        headers={"Cache-Control": "private, max-age=86400"},
    )


# --- sessions ----------------------------------------------------------------------------------


@router.post("/sessions", response_model=KaraokeSessionOut, status_code=201)
def schedule_session(
    body: KaraokeSessionCreate,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> KaraokeSessionOut:
    song_ids = [_uuid_or_404(s, "Song") for s in body.song_ids]
    found = {
        row.id: row
        for row in db.execute(select(KaraokeSong).where(KaraokeSong.id.in_(song_ids))).scalars()
    }
    for sid in song_ids:
        if sid not in found:
            raise HTTPException(status_code=404, detail="Song not found")
        if found[sid].audio_type is None:
            raise HTTPException(status_code=409, detail="A song has no recording yet")
    row = KaraokeSession(title=body.title, start_at=body.start_at, created_by=caller.id)
    db.add(row)
    db.flush()
    for position, sid in enumerate(song_ids):
        db.add(KaraokeSessionSong(session_id=row.id, position=position, song_id=sid))
    db.commit()
    logger.info("karaoke session %s scheduled with %d songs", row.id, len(song_ids))
    return _session_out(db, row)


@router.get("/sessions", response_model=KaraokeSessionList)
def list_sessions(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> KaraokeSessionList:
    now = _now()
    # A session lasts at most 20 songs of 30 minutes; anything that started earlier than that plus
    # the recent window is over and out of the list, so the query stays bounded.
    horizon = now - RECENT_WINDOW - timedelta(hours=10)
    rows = db.execute(
        select(KaraokeSession)
        .where(KaraokeSession.start_at >= horizon)
        .order_by(KaraokeSession.start_at)
        .limit(_LIST_LIMIT)
    ).scalars()
    shown = []
    for row in rows:
        out = _session_out(db, row, now)
        ended_at = (
            row.cancelled_at
            if row.cancelled_at is not None
            else out.start_at + timedelta(seconds=out.total_duration_s)
        )
        if (
            out.status in (SessionStatus.ENDED, SessionStatus.CANCELLED)
            and now > ended_at + RECENT_WINDOW
        ):
            continue
        shown.append(out)
    order = {SessionStatus.LIVE: 0, SessionStatus.SCHEDULED: 1}
    shown.sort(key=lambda o: (order.get(o.status, 2), o.start_at))
    return KaraokeSessionList(items=shown)


@router.get("/sessions/{session_id}", response_model=KaraokeSessionOut)
def get_session(
    session_id: str, _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> KaraokeSessionOut:
    return _session_out(db, _session_row(db, session_id))


@router.post("/sessions/{session_id}/start-now", response_model=KaraokeSessionOut)
def start_now(
    session_id: str,
    _caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> KaraokeSessionOut:
    row = _session_row(db, session_id, lock=True)
    current = _session_out(db, row)
    if current.status is not SessionStatus.SCHEDULED:
        raise HTTPException(
            status_code=409, detail=f"a {current.status.value} session cannot start now"
        )
    row.start_at = _now() + START_NOW_LEAD
    row.started_early = True
    db.commit()
    logger.info("karaoke session %s started early", row.id)
    return _session_out(db, row)


@router.post("/sessions/{session_id}/songs", response_model=KaraokeSessionOut)
def add_song_to_session(
    session_id: str,
    body: SessionSongAdd,
    _caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> KaraokeSessionOut:
    """Append a song to a session that has not started: how an accepted suggestion gets into the
    next session. The row lock keeps a concurrent start-now or a second add from racing it."""
    row = _session_row(db, session_id, lock=True)
    song = db.get(KaraokeSong, _uuid_or_404(body.song_id, "Song"))
    if song is None:
        raise HTTPException(status_code=404, detail="Song not found")
    current = _session_out(db, row)
    if current.status is not SessionStatus.SCHEDULED:
        raise HTTPException(
            status_code=409, detail=f"a {current.status.value} session cannot take new songs"
        )
    if song.audio_type is None:
        raise HTTPException(status_code=409, detail="The song has no recording yet")
    if len(current.songs) >= MAX_SONGS_PER_SESSION:
        raise HTTPException(status_code=409, detail="The session is full")
    last = db.scalar(
        select(func.max(KaraokeSessionSong.position)).where(KaraokeSessionSong.session_id == row.id)
    )
    db.add(KaraokeSessionSong(session_id=row.id, position=(last or 0) + 1, song_id=song.id))
    db.commit()
    logger.info("karaoke session %s: song %s added", row.id, song.id)
    return _session_out(db, row)


@router.post("/sessions/{session_id}/cancel", response_model=KaraokeSessionOut)
def cancel_session(
    session_id: str,
    _caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> KaraokeSessionOut:
    row = _session_row(db, session_id, lock=True)
    current = _session_out(db, row)
    if current.status in (SessionStatus.ENDED, SessionStatus.CANCELLED):
        raise HTTPException(
            status_code=409, detail=f"a {current.status.value} session cannot be cancelled"
        )
    row.cancelled_at = _now()
    db.commit()
    logger.info("karaoke session %s cancelled", row.id)
    return _session_out(db, row)


# --- suggestions -------------------------------------------------------------------------------


@router.post("/suggestions", response_model=SuggestionOut, status_code=201)
def suggest(
    body: SuggestionCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SuggestionOut:
    caller = _caller_row(db, user)
    if caller is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    row = KaraokeSuggestion(title=body.title, note=body.note, suggested_by=caller.id)
    db.add(row)
    db.commit()
    return _suggestion_out(row, {caller.id: caller.name})


@router.get("/suggestions", response_model=SuggestionList)
def list_suggestions(
    user: User = Depends(get_current_user),
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> SuggestionList:
    """An admin (signed token) sees everyone's; anyone else sees only their own."""
    caller = _caller_row(db, user)
    if caller is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    signed = creds is not None and looks_like_jwt(creds.credentials)
    stmt = select(KaraokeSuggestion).order_by(KaraokeSuggestion.created_at.desc()).limit(200)
    if not (signed and caller.role in _MOD_ROLES):
        stmt = stmt.where(KaraokeSuggestion.suggested_by == caller.id)
    rows = list(db.execute(stmt).scalars())
    names = _names(db, {r.suggested_by for r in rows})
    return SuggestionList(items=[_suggestion_out(r, names) for r in rows])


@router.post("/suggestions/{suggestion_id}/decide", response_model=SuggestionOut)
def decide(
    suggestion_id: str,
    body: SuggestionDecision,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> SuggestionOut:
    row = db.execute(
        select(KaraokeSuggestion)
        .where(KaraokeSuggestion.id == _uuid_or_404(suggestion_id, "Suggestion"))
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    if row.status != SuggestionStatus.PENDING.value:
        raise HTTPException(status_code=409, detail="Already decided")
    row.status = body.status.value
    row.decided_by = caller.id
    row.decided_at = _now()
    db.commit()
    return _suggestion_out(row, _names(db, {row.suggested_by}))
