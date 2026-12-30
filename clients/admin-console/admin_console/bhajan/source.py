"""Bhajan suggestions in the console: where they come from and how one becomes a song.

Elders suggest a bhajan on the elder app's `/sing` page (a name, and an optional note that often
carries a link). The organiser sees the pending ones in the review queue and either declines one
or adds it to an upcoming bhajan session: they choose the lyrics file and the recording from their
own device, and **Add** then does four gateway calls, in this order:

1. `POST /karaoke/songs`: the lyrics, under the name from the suggestion (or as edited);
2. `PUT /karaoke/songs/{id}/audio`: the recording;
3. `POST /karaoke/sessions/{id}/songs`: the song at the end of the chosen session;
4. `POST /karaoke/suggestions/{id}/decide`: the suggestion accepted.

Validation happens before step 1 (`prepare_song`), so a bad file changes nothing. If a later step
fails, the error says which step, and what is already done stays done (the song exists and can be
put in a session from `/sing-admin`).

Same arrangement as the organisation pages (`admin_console/org/source.py`): one protocol, a
gateway source and a sample-data source, chosen by the same environment variables as the
moderation queue, so one setting points the whole console at one gateway.
"""

from __future__ import annotations

import dataclasses
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import PurePath
from typing import Protocol

import httpx
from pydantic import ValidationError

from admin_console.signin import session
from admin_console.source import GatewayQueueSource, SourceError, build_source_from_env
from contracts.chat.karaoke import (
    MAX_SONG_AUDIO_BYTES,
    KaraokeSessionList,
    KaraokeSessionOut,
    SessionSongAdd,
    SessionStatus,
    SongCreate,
    SongOut,
    SuggestionDecision,
    SuggestionList,
    SuggestionOut,
    SuggestionStatus,
)

# What the organiser's device may hand us, by file extension (browsers are unreliable about the
# type of an .m4a or .ogg, so the name decides). The gateway accepts exactly these types.
AUDIO_TYPES_BY_EXTENSION = {
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/mp4",
    ".webm": "audio/webm",
}


class BhajanFileError(ValueError):
    """The chosen files cannot become a song; the message says what to fix."""


@dataclasses.dataclass(frozen=True)
class PreparedSong:
    song: SongCreate
    audio: bytes
    audio_type: str


def prepare_song(title: str, files: list[tuple[str, bytes]]) -> PreparedSong:
    """Check the two chosen files before anything is sent: exactly one lyrics file (.json) and one
    recording. The song takes `title` (the suggestion's name, possibly edited); the lyrics file's
    own title, if any, is ignored. `duration` is accepted for `duration_s`, as `/sing-admin`
    accepts it."""
    lyrics = [(n, b) for n, b in files if PurePath(n).suffix.lower() == ".json"]
    audio = [(n, b) for n, b in files if PurePath(n).suffix.lower() in AUDIO_TYPES_BY_EXTENSION]
    known = {".json", *AUDIO_TYPES_BY_EXTENSION}
    others = [n for n, _ in files if PurePath(n).suffix.lower() not in known]
    if others:
        raise BhajanFileError(
            f"Not a lyrics file or a recording: {', '.join(others)}. Choose one .json lyrics file "
            "and one recording (mp3, m4a, ogg or webm)."
        )
    if len(lyrics) != 1 or len(audio) != 1:
        raise BhajanFileError(
            "Choose two files together: the lyrics file (.json) and the recording "
            f"(mp3, m4a, ogg or webm). Chosen: {len(lyrics)} lyrics, {len(audio)} recording."
        )
    (lyrics_name, lyrics_bytes), (audio_name, audio_bytes) = lyrics[0], audio[0]
    if not audio_bytes:
        raise BhajanFileError(f"The recording {audio_name} is empty.")
    if len(audio_bytes) > MAX_SONG_AUDIO_BYTES:
        raise BhajanFileError(
            f"The recording is {len(audio_bytes) / 1e6:.1f} MB; the limit is "
            f"{MAX_SONG_AUDIO_BYTES / 1e6:.0f} MB."
        )
    try:
        raw = json.loads(lyrics_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BhajanFileError(f"{lyrics_name} is not a readable lyrics file ({exc}).") from exc
    if not isinstance(raw, dict):
        raise BhajanFileError(f"{lyrics_name} should hold one song (a JSON object).")
    if "duration_s" not in raw and "duration" in raw:
        raw["duration_s"] = raw.pop("duration")
    raw.pop("contract_version", None)
    raw["title"] = title.strip()
    try:
        song = SongCreate.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'file'}: {e['msg']}" for e in exc.errors()
        )
        raise BhajanFileError(f"The lyrics file was not accepted: {problems}") from exc
    ext = PurePath(audio_name).suffix.lower()
    return PreparedSong(song=song, audio=audio_bytes, audio_type=AUDIO_TYPES_BY_EXTENSION[ext])


class SongSavedError(SourceError):
    """A later step failed after step 1 had already saved the song. Pressing Add again would save
    it a second time, so the page must not offer that again."""


class BhajanSource(Protocol):
    label: str

    def pending_suggestions(self) -> list[SuggestionOut]: ...

    def upcoming_sessions(self) -> list[KaraokeSessionOut]: ...

    def decline(self, suggestion_id: str) -> None: ...

    def add_to_session(
        self, suggestion_id: str, session_id: str, prepared: PreparedSong
    ) -> KaraokeSessionOut: ...


def _upcoming(sessions: list[KaraokeSessionOut]) -> list[KaraokeSessionOut]:
    return sorted(
        (s for s in sessions if s.status is SessionStatus.SCHEDULED), key=lambda s: s.start_at
    )


class GatewayBhajanSource:
    """The real routes, over HTTP, with the console's token (a signed moderator or admin token).
    `client` lets a test hand in an in-process client, as the other sources do."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float = 30.0,
        headers: dict[str, str] | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.label = f"Gateway — {base_url}"
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}", **(headers or {})}
        self._timeout = timeout_s
        self._client = client

    def _send(self, step: str, method: str, path: str, **kwargs) -> httpx.Response:
        if self._client is not None:
            client, url, extra = self._client, path, {}
        else:
            client, url, extra = httpx, f"{self._base}{path}", {"timeout": self._timeout}
        headers = {**session.gateway_headers(self._headers), **kwargs.pop("headers", {})}
        try:
            response = client.request(method, url, headers=headers, **extra, **kwargs)
        except httpx.TimeoutException as exc:
            raise SourceError(
                f"{step}: the gateway did not answer within {self._timeout:g} s."
            ) from exc
        except httpx.TransportError as exc:
            raise SourceError(
                f"{step}: could not reach the gateway ({type(exc).__name__})."
            ) from exc
        if response.status_code == 401:
            raise SourceError(f"{step}: the gateway did not accept this console's token (401).")
        if response.status_code == 403:
            raise SourceError(
                f"{step}: this account is not a moderator or admin on that gateway (403)."
            )
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            raise SourceError(f"{step}: {detail or f'error {response.status_code}'}")
        return response

    def pending_suggestions(self) -> list[SuggestionOut]:
        got = SuggestionList.model_validate(
            self._send("Loading suggestions", "GET", "/karaoke/suggestions").json()
        )
        return [s for s in got.items if s.status is SuggestionStatus.PENDING]

    def upcoming_sessions(self) -> list[KaraokeSessionOut]:
        got = KaraokeSessionList.model_validate(
            self._send("Loading sessions", "GET", "/karaoke/sessions").json()
        )
        return _upcoming(got.items)

    def decline(self, suggestion_id: str) -> None:
        body = SuggestionDecision(status=SuggestionStatus.DECLINED).model_dump(mode="json")
        self._send("Declining", "POST", f"/karaoke/suggestions/{suggestion_id}/decide", json=body)

    def add_to_session(
        self, suggestion_id: str, session_id: str, prepared: PreparedSong
    ) -> KaraokeSessionOut:
        made = SongOut.model_validate(
            self._send(
                "Step 1 of 4, saving the lyrics",
                "POST",
                "/karaoke/songs",
                json=prepared.song.model_dump(mode="json"),
            ).json()
        )
        try:
            self._send(
                "Step 2 of 4, uploading the recording (the song is saved; add the recording on "
                "/sing-admin if this keeps failing)",
                "PUT",
                f"/karaoke/songs/{made.id}/audio",
                content=prepared.audio,
                headers={"Content-Type": prepared.audio_type},
            )
            session = KaraokeSessionOut.model_validate(
                self._send(
                    "Step 3 of 4, putting it in the session (the song and its recording are saved)",
                    "POST",
                    f"/karaoke/sessions/{session_id}/songs",
                    json=SessionSongAdd(song_id=made.id).model_dump(mode="json"),
                ).json()
            )
            body = SuggestionDecision(status=SuggestionStatus.ACCEPTED).model_dump(mode="json")
            self._send(
                "Step 4 of 4, marking the suggestion accepted (the song is already in the session)",
                "POST",
                f"/karaoke/suggestions/{suggestion_id}/decide",
                json=body,
            )
        except SongSavedError:
            raise
        except SourceError as exc:
            raise SongSavedError(str(exc)) from exc
        return session


class FixtureBhajanSource:
    """Sample data, so the console shows the feature with nothing running (and for tests)."""

    label = "Sample data (not connected to a gateway)"

    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.suggestions: dict[str, SuggestionOut] = {}
        for title, note, name in (
            (
                "Achyutam Keshavam",
                "Please add this one: https://www.youtube.com/watch?v=example",
                "Kamla",
            ),
            ("Om Jai Jagdish Hare", "", "Ramesh"),
        ):
            sid = str(uuid.uuid4())
            self.suggestions[sid] = SuggestionOut(
                id=sid,
                title=title,
                note=note,
                status=SuggestionStatus.PENDING,
                suggested_by_name=name,
                created_at=now - timedelta(hours=3),
            )
        self.sessions: dict[str, KaraokeSessionOut] = {}
        for title, days in (("Sunday evening bhajans", 2), ("Thursday bhajans", 6)):
            sid = str(uuid.uuid4())
            self.sessions[sid] = KaraokeSessionOut(
                id=sid,
                title=title,
                start_at=(now + timedelta(days=days)).replace(
                    hour=13, minute=30, second=0, microsecond=0
                ),
                status=SessionStatus.SCHEDULED,
                songs=[],
                total_duration_s=0,
                server_now=now,
            )
        self.added: list[tuple[str, str]] = []

    def pending_suggestions(self) -> list[SuggestionOut]:
        return [s for s in self.suggestions.values() if s.status is SuggestionStatus.PENDING]

    def upcoming_sessions(self) -> list[KaraokeSessionOut]:
        return _upcoming(list(self.sessions.values()))

    def _decide(self, suggestion_id: str, status: SuggestionStatus) -> None:
        found = self.suggestions.get(suggestion_id)
        if found is None or found.status is not SuggestionStatus.PENDING:
            raise SourceError("That suggestion was already decided or no longer exists.")
        self.suggestions[suggestion_id] = found.model_copy(update={"status": status})

    def decline(self, suggestion_id: str) -> None:
        self._decide(suggestion_id, SuggestionStatus.DECLINED)

    def add_to_session(
        self, suggestion_id: str, session_id: str, prepared: PreparedSong
    ) -> KaraokeSessionOut:
        if session_id not in self.sessions:
            raise SongSavedError("Step 3 of 4, putting it in the session: Session not found")
        self._decide(suggestion_id, SuggestionStatus.ACCEPTED)
        self.added.append((prepared.song.title, session_id))
        return self.sessions[session_id]


def build_bhajan_source_from_env(env: dict[str, str] | None = None) -> BhajanSource:
    """The same environment as the moderation queue (CONSOLE_SOURCE, CONSOLE_GATEWAY_URL,
    CONSOLE_GATEWAY_TOKEN, CONSOLE_GATEWAY_HEADERS), validated the same way. The token is never
    echoed."""
    chosen = build_source_from_env(env)
    if isinstance(chosen, GatewayQueueSource):
        token = chosen._headers["Authorization"].removeprefix("Bearer ")
        extra = {k: v for k, v in chosen._headers.items() if k != "Authorization"}
        return GatewayBhajanSource(chosen._base, token, headers=extra)
    return FixtureBhajanSource()


_source: BhajanSource | None = None


def get_source() -> BhajanSource:
    """Chosen on first use, not at import, so importing the page never fails on a half-set
    environment; replaceable by tests (as `admin_console/org/context.py` does)."""
    global _source
    if _source is None:
        _source = build_bhajan_source_from_env()
    return _source


def set_source(source: BhajanSource | None) -> None:
    global _source
    _source = source


def note_parts(note: str) -> list[tuple[str, bool]]:
    """Split a suggestion's note into (text, is_link) pieces, so a pasted link can be shown as a
    link. Only http and https links count: anything else stays plain text."""
    parts: list[tuple[str, bool]] = []
    last = 0
    for match in _LINK.finditer(note):
        if match.start() > last:
            parts.append((note[last : match.start()], False))
        parts.append((match.group(0), True))
        last = match.end()
    if last < len(note):
        parts.append((note[last:], False))
    return parts


_LINK = re.compile(r"https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]]")
