"""
Bhajan karaoke sessions (`/karaoke/*`).

A scheduled sing-along open to everyone signed in, not scoped to a circle. An organiser (a site
moderator or admin) schedules a **session**: a start time and an ordered list of **songs**. At the
start time it begins **by itself** and plays the songs one after another on every phone that
joined; nobody presses play.
An organiser may also **start it now** if the timing went wrong.

Each song is a recording of a lead singer plus its lyrics. Every lyric line is a `lead` line (the
recording sings it) or a `you` line (the music leaves a gap and everyone sings the same words back).
The app fills each line white, word by word, as it is sung. Nobody's voice is sent anywhere: each
person sings at their own phone.

Anyone may **suggest** a bhajan for a future session; an organiser accepts or declines it and, if
accepted, adds the song and puts it in a session. Only organisers (site moderators or admins, with
a signed token) add songs, schedule sessions, start them early, cancel them and decide suggestions.

**Synchronisation without the WebSocket.** A session is a fixed timeline: song N starts at
`start_at + offset_s`. The app asks `GET /karaoke/time` a few times to learn its clock's offset from
the server's, then computes where it is in the timeline every frame. It re-reads the session every
few seconds to notice "start now" or a cancellation. That needs no push and nothing new on the
WebSocket.

**Lyrics are written in the song's own script** (`language`: Devanagari for a Hindi bhajan, Telugu
script for a Telugu one); there is no translation here.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import AwareDatetime, Field, field_validator, model_validator

from contracts.chat.common import VersionedModel

MAX_TITLE_LENGTH = 120
MAX_NOTE_LENGTH = 500
MAX_LINE_LENGTH = 300
MAX_LINES = 400
MAX_SONGS_PER_SESSION = 20
MAX_SONG_SECONDS = 1800
# The gap between one song's end and the next song's start, inside a session.
SONG_GAP_SECONDS = 2
# Audio formats a song may be uploaded as.
SONG_AUDIO_TYPES = ("audio/mpeg", "audio/ogg", "audio/mp4", "audio/webm")
MAX_SONG_AUDIO_BYTES = 15_000_000


def _clean(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


# --- songs ---------------------------------------------------------------------------------------


class LinePhase(str, Enum):
    LEAD = "lead"  # the recording sings this line
    YOU = "you"  # the music leaves a gap and everyone sings it back


class WordTime(VersionedModel):
    """When one word of a line is sung, in seconds from the start of the song."""

    t: float = Field(ge=0)
    e: float = Field(ge=0)

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> WordTime:
        if self.e < self.t:
            raise ValueError("a word cannot end before it starts")
        return self


class LyricLine(VersionedModel):
    """One line of a song. `t` is when it starts (seconds from the start of the song); `end`,
    when it stops being sung (else just before the next line). `words`, if given, has exactly one
    entry per word of `text` (split on spaces) and makes the white fill follow each word; without
    it the fill moves evenly across the line."""

    t: float = Field(ge=0)
    end: float | None = Field(default=None, ge=0)
    phase: LinePhase
    text: str = Field(min_length=1, max_length=MAX_LINE_LENGTH)
    words: list[WordTime] | None = None

    _strip = field_validator("text")(_clean)

    @model_validator(mode="after")
    def _consistent(self) -> LyricLine:
        if self.end is not None and self.end < self.t:
            raise ValueError("a line cannot end before it starts")
        if self.words is not None and len(self.words) != len(self.text.split()):
            raise ValueError("words must have one entry per word of text")
        return self


class _SongBody(VersionedModel):
    """What a song's lyrics and length must satisfy, whether it is new or being changed: lines in
    time order, each starting before `duration_s`. Not checked: a line's `end` or a word's `e` past
    `duration_s`, or word times outside their line; a mistyped timing only makes the white fill
    look wrong, so it is the uploader's to get right."""

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    duration_s: float = Field(gt=0, le=MAX_SONG_SECONDS)
    lines: list[LyricLine] = Field(min_length=1, max_length=MAX_LINES)

    _strip = field_validator("title")(_clean)

    @model_validator(mode="after")
    def _lines_in_order_and_inside_the_song(self) -> _SongBody:
        starts = [line.t for line in self.lines]
        if starts != sorted(starts):
            raise ValueError("lines must be in time order")
        if starts[-1] >= self.duration_s:
            raise ValueError("every line must start before the song ends")
        return self


class SongCreate(_SongBody):
    """The lyrics and facts of a new song, `POST /karaoke/songs`, moderators and admins only. The
    recording follows in a second request, `PUT /karaoke/songs/{id}/audio`, as the raw file with
    its type in `Content-Type` (one of SONG_AUDIO_TYPES, at most MAX_SONG_AUDIO_BYTES), the way
    voice notes are uploaded. A song without its recording cannot be put in a session.

    `language` is the language the bhajan is sung in, and the script its lyrics are written in
    follows it."""

    language: str = Field(pattern=r"^[a-z]{2,3}$")


class SongUpdate(_SongBody):
    """`PUT /karaoke/songs/{id}`, moderators and admins only: replace a song's title, lyrics and
    length, all three at once (the organiser re-timed it, or fixed a word). The language and the
    recording stay; a new recording still goes to `PUT /karaoke/songs/{id}/audio`. Answers the
    song as `SongOut`.

    Every session that has the song plays the new lyrics from then on, and a changed length moves
    the songs after it in those sessions. So it is refused with 409 while a session with the song
    is live (its timeline is fixed then), and when the new length would make a session that has
    ended live again; 404 for an unknown song."""


class SongSummary(VersionedModel):
    """A song in a list: no lyrics. `has_audio` is false until its recording is uploaded."""

    id: str
    title: str
    language: str
    duration_s: float
    has_audio: bool = False


class SongOut(SongSummary):
    """A song with its lyrics, for the player (`GET /karaoke/songs/{id}`). The recording is at
    `audio_url`, fetched with the same sign-in."""

    lines: list[LyricLine]
    audio_url: str
    created_at: datetime


class SongList(VersionedModel):
    """`GET /karaoke/songs`: every song, for an organiser building a session."""

    items: list[SongSummary] = Field(default_factory=list)


# --- sessions ------------------------------------------------------------------------------------


class SessionStatus(str, Enum):
    """Derived from the clock, not stored, except `cancelled`: a session is `scheduled` before its
    start, `live` while its songs play, `ended` after the last one."""

    SCHEDULED = "scheduled"
    LIVE = "live"
    ENDED = "ended"
    CANCELLED = "cancelled"


class KaraokeSessionCreate(VersionedModel):
    """`POST /karaoke/sessions`, moderators and admins only. `start_at` must carry a time zone;
    the songs play in the order given."""

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    start_at: AwareDatetime
    song_ids: list[str] = Field(min_length=1, max_length=MAX_SONGS_PER_SESSION)

    _strip = field_validator("title")(_clean)


class SessionSongAdd(VersionedModel):
    """`POST /karaoke/sessions/{id}/songs`, moderators and admins only: add a song to the END of a
    session that has not started yet (`scheduled`). The song must have its recording, and a
    session holds at most MAX_SONGS_PER_SESSION. Answers the session as `KaraokeSessionOut`. This
    is how an accepted suggestion reaches the next session: the organiser adds the song (lyrics,
    then recording) and puts it in a session that is already scheduled.

    Refused with 409 once the session is live, ended or cancelled (its timeline is fixed then),
    when the song has no recording, or when the session is full; 404 for an unknown session or
    song."""

    song_id: str = Field(min_length=1)


class SessionSong(VersionedModel):
    """A song's place in a session's timeline: it starts `offset_s` seconds after `start_at`."""

    song_id: str
    title: str
    language: str
    duration_s: float
    offset_s: float = Field(ge=0)


class KaraokeSessionOut(VersionedModel):
    """One session, as everyone sees it. `server_now` lets the app check its clock against the
    gateway's on every read. `started_early` says an organiser pressed "start now"."""

    id: str
    title: str
    start_at: datetime
    status: SessionStatus
    songs: list[SessionSong]
    total_duration_s: float
    started_early: bool = False
    server_now: datetime


class KaraokeSessionList(VersionedModel):
    """`GET /karaoke/sessions`: what is live, what is coming, and what ended in the last day,
    live first, then soonest first."""

    items: list[KaraokeSessionOut] = Field(default_factory=list)


class ServerTime(VersionedModel):
    """`GET /karaoke/time`: the gateway's clock, to work out the app's offset from it."""

    now: datetime


# --- suggestions ---------------------------------------------------------------------------------


class SuggestionStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"


class SuggestionCreate(VersionedModel):
    """`POST /karaoke/suggestions`: anyone signed in suggests a bhajan for a future session."""

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    note: str = Field(default="", max_length=MAX_NOTE_LENGTH)

    _strip = field_validator("title")(_clean)


class SuggestionOut(VersionedModel):
    id: str
    title: str
    note: str
    status: SuggestionStatus
    suggested_by_name: str
    created_at: datetime


class SuggestionList(VersionedModel):
    """`GET /karaoke/suggestions`: moderators and admins see everyone's; anyone else sees only
    their own."""

    items: list[SuggestionOut] = Field(default_factory=list)


class SuggestionDecision(VersionedModel):
    """`POST /karaoke/suggestions/{id}/decide`, moderators and admins only: accept or decline a
    pending one."""

    status: SuggestionStatus

    @field_validator("status")
    @classmethod
    def _a_decision(cls, value: SuggestionStatus) -> SuggestionStatus:
        if value is SuggestionStatus.PENDING:
            raise ValueError("a decision is accepted or declined")
        return value


def session_timeline(durations: list[float]) -> tuple[list[float], float]:
    """The offset of each song in a session and the session's total length: songs back to back
    with SONG_GAP_SECONDS between them. One rule, used by the gateway and the mock alike."""
    offsets, t = [], 0.0
    for i, duration in enumerate(durations):
        offsets.append(t)
        t += duration + (SONG_GAP_SECONDS if i < len(durations) - 1 else 0)
    return offsets, t
