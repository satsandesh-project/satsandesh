"""
The scheduled satsang broadcast (`/sessions*`).

A satsang is a **one-to-many** discourse: the speaker's audio goes out over HLS, which the
proposal chose because it is "extremely robust on 3G/4G, comfortable at 48 kbps" and because
"the 10-20 s latency is irrelevant for a discourse" (proposal §7.4). Sessions are scheduled
ahead, and each user is reminded in their own language.

Three decisions worth knowing before reading the shapes:

- **A satsang is not scoped to a circle.** The proposal describes it as one-to-many to the
  community (§7.4, objective O4) and expects only a handful in a pilot ("two live satsangs",
  §13); circles are the scoping concept for *messages*. So there is no `circle_id` here, and
  the gateway allows **at most one `live` session at a time**, enforced by a partial unique
  index rather than by Python.
- **The stream key is a credential, and no read path can leak it** -- because the database
  never holds it. Only `stream_key_sha256` is stored; the key itself exists in exactly one
  payload, `SatsangSessionCreated`, returned once when a session is created or its key is
  rotated. OPEN_QUESTIONS #25 (the Week 7 read path that returned every message not yet out)
  happened because a read path returned something it held, so the fix here is for it to hold
  nothing. The cost, deliberately accepted: a lost key cannot be shown again, only rotated --
  the same shape as `AdminUserCreated.access_token`, "shown to the admin once ... can be
  re-issued".
- **The key is what authorises going live.** `scheduled -> live` is not a user action: it
  happens when a valid key publishes to the ingest server. That is why it is a credential and
  not a convenience.

Note for anyone reading the proposal alongside this: its §8 data-model sketch has a single
`sessions (type, schedule, lead_queue)` table covering satsang *and* bhajan. The Months 3-4
plan split those into separate features owned by different people, so bhajan floor control
lives in its own `rooms` / `lead_queue` tables and this module covers only the broadcast. There
is deliberately no `type` column: the distinction is which table a row is in.

**Questions** (the last section): an elder asks the speaker something during a live satsang. The
speaker's shapes, the asker's shapes and the stored statuses are separate types on purpose; see
the section's own comment and OPEN_QUESTIONS (Week 11, D1-D8).
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import AwareDatetime, Field, field_validator, model_validator

from contracts.chat.common import MediaRef, VersionedModel
from contracts.chat.renderings import LANGUAGE_PATTERN

MAX_TITLE_LENGTH = 120

STREAM_KEY_BYTES = 32
"""Random bytes behind a stream key (`secrets.token_urlsafe`), as the `invites` table already
does for an onboarding token. 256 bits, so a plain SHA-256 is the right thing to store: this is
a high-entropy token, not a human password, and `on_publish` needs an O(1) lookup by hash."""


class SatsangStatus(str, Enum):
    """`scheduled -> live -> ended`, plus `cancelled` from `scheduled` only.

    `live -> cancelled` is not offered: once a discourse is on the air you end it, you do not
    pretend it never happened. `ended` and `cancelled` are terminal. These four words are also
    the `ck_sessions_status` CHECK, and the partial unique index that permits one `live` row
    keys off this spelling."""

    SCHEDULED = "scheduled"
    LIVE = "live"
    ENDED = "ended"
    CANCELLED = "cancelled"


def _clean_title(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("title must not be blank")
    return value


# --- scheduling a satsang -----------------------------------------------------------------------


class SatsangSessionCreate(VersionedModel):
    """Request body for `POST /sessions`. Moderators and admins only.

    `scheduled_start_at` must carry a timezone. This is the first contract here to require
    that, deliberately: the column is `timestamptz`, so a naive value would be silently assumed
    rather than refused, and a satsang at "seven o'clock" in no particular zone is a reminder
    that fires in the wrong hour."""

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    speaker_user_id: str
    scheduled_start_at: AwareDatetime

    _strip_title = field_validator("title")(_clean_title)


# --- what a moderator or admin sees -------------------------------------------------------------


class SatsangSessionOut(VersionedModel):
    """One session, as the console sees it. **No stream key**: this is the shape every admin
    read returns, and a credential does not belong in a shape that is read often, logged, cached
    and widened later.

    `reminder_sent_at` is a nullable timestamp rather than a boolean so it can answer *when*.
    A boolean cannot survive a crash between sending and committing informatively, and cannot
    show that a reminder went out after the session had already started. It carries no rule
    tying it to `status`, because a reminder going out and the satsang then being cancelled is
    ordinary."""

    id: str
    title: str
    speaker_user_id: str
    speaker_name: str
    scheduled_start_at: datetime
    status: SatsangStatus
    started_at: datetime | None = None
    ended_at: datetime | None = None
    reminder_sent_at: datetime | None = None
    created_by: str
    created_at: datetime

    @model_validator(mode="after")
    def _timestamps_agree_with_status(self) -> SatsangSessionOut:
        """The same coherence the database enforces (`ck_sessions_started_at_iff_started`,
        `ck_sessions_ended_at_iff_ended`, `ck_sessions_end_after_start`), stated once more where
        a client can see it rather than discovering it as a 500."""
        has_started = self.status in (SatsangStatus.LIVE, SatsangStatus.ENDED)
        if has_started != (self.started_at is not None):
            raise ValueError(
                f"status {self.status.value!r} and started_at disagree about whether it began"
            )
        if (self.status is SatsangStatus.ENDED) != (self.ended_at is not None):
            raise ValueError(
                f"status {self.status.value!r} and ended_at disagree about whether it finished"
            )
        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValueError("ended_at is before started_at")
        return self


class SatsangSessionCreated(VersionedModel):
    """Response for `POST /sessions` (201) and for rotating a key.

    **The only payload anywhere that carries the stream key.** Shown once; it cannot be fetched
    again, because the gateway stores only its SHA-256. `ingest_url` is the whole
    `rtmp://host:port/live/<session id>?key=<key>` line. The stream is NAMED by the session id
    and the key travels only as an argument, because the RTMP server names the HLS playlist and
    segments after the stream name: named by the key, every listener's URL would carry the
    speaker's secret (seen on a real nginx-rtmp). The console can offer it as a QR for the speaker's
    broadcasting app instead of asking anyone to type a 43-character credential."""

    session: SatsangSessionOut
    stream_key: str
    ingest_url: str


# --- what an elder sees -------------------------------------------------------------------------


class SatsangSessionPublic(VersionedModel):
    """One session as an elder sees it: a title, who is speaking, when, and whether it is on now.

    Returned in a list by `GET /sessions`, and alone, in **any** status, by `GET /sessions/{id}`
    (signed in; an unknown or malformed id is 404). The single read is how a listener's screen
    learns that the satsang it is playing has `ended` or been `cancelled`: the list never shows an
    ended one, so before it the screen had to infer the end from the satsang's absence (#48).

    The speaker is a **name**, never a row id, and none of our own bookkeeping (who scheduled
    it, when the reminder went out) is an elder's business. This is a separate model rather than
    `SatsangSessionOut` with fields excluded, because "remember to exclude it" is exactly how
    OPEN_QUESTIONS #25 happened."""

    id: str
    title: str
    speaker_name: str
    scheduled_start_at: datetime
    status: SatsangStatus
    # The playlist the join-to-listen screen plays. Present only while the session is live.
    hls_url: str | None = None

    @model_validator(mode="after")
    def _audio_only_while_live(self) -> SatsangSessionPublic:
        """A scheduled or ended session carrying a playlist would send an elder to a stream that
        is not there; a live one without it would give them nothing to play."""
        if (self.status is SatsangStatus.LIVE) != (self.hls_url is not None):
            raise ValueError(
                f"status {self.status.value!r} and hls_url disagree about whether it is on air"
            )
        return self


class SatsangSessionList(VersionedModel):
    """Response for `GET /sessions`: what an elder may see -- the upcoming ones, the one that is
    live, and any that were cancelled after a reminder had already gone out, so nobody arrives
    for a satsang that is off. Typed to the elder-facing shape, so widening the admin shape
    cannot leak through this one."""

    items: list[SatsangSessionPublic] = Field(default_factory=list)


class SatsangSessionAdminList(VersionedModel):
    """Response for the console's own listing. Every status, and still no stream key."""

    items: list[SatsangSessionOut] = Field(default_factory=list)


# --- a listener's question to the speaker --------------------------------------------------------
#
# Designed in OPEN_QUESTIONS (Week 11, D1-D8). Six shapes, split by WHO reads them, because
# "remember to exclude it" is how #25 happened: the speaker's shapes can never hold a question that
# was held or blocked (their status type has no such word), the asker's shapes hold none of the
# speaker's side, and no shape names a person by id -- the speaker sees a DISPLAY NAME. Nothing here
# carries what the classifier thought: a precise reason is a guide to evading it (#18).

MAX_QUESTION_TEXT_LENGTH = 300
"""Typed questions: the fast path (D6), which skips the speech model. Counted after trimming."""

MAX_QUESTION_AUDIO_MS = 30_000
"""The longest spoken question the gateway accepts. The app stops recording at 20 s; this is the
margin above that. `MediaRef.duration_ms` is the CLIENT's word, so refusing a declared overrun here
is a courtesy: the real checks are the upload's size limit and the duration the speech model
reports."""


class QuestionStatus(str, Enum):
    """Every state a question can be in, as stored (D1): `received -> queued -> answered`, and the
    exits. Terminal: `answered`, `unanswered` (the satsang ended first), `held` (any verdict but
    ALLOW, an empty or wrong-script transcript), `blocked`, `failed` (the job died with no verdict,
    or the audio was too long) and `withdrawn` (the asker took it back while `received`).

    **Not a wire status.** No payload below carries this enum: the speaker is shown
    `SpeakerQuestionStatus` and the asker `AskerQuestionStatus`, each a narrower type, so which
    states may reach whom is held by the types rather than by a route remembering."""

    RECEIVED = "received"
    QUEUED = "queued"
    ANSWERED = "answered"
    UNANSWERED = "unanswered"
    HELD = "held"
    BLOCKED = "blocked"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"


class SpeakerQuestionStatus(str, Enum):
    """The only states a speaker is ever shown (D1, fail-closed moderation): waiting, done, and left
    unanswered because the satsang ended. A question that was held, blocked, failed or withdrawn is
    not representable here, so no route can send one to the speaker by mistake."""

    QUEUED = "queued"
    ANSWERED = "answered"
    UNANSWERED = "unanswered"


SPEAKER_VISIBLE_STATUSES = frozenset(
    {QuestionStatus.QUEUED, QuestionStatus.ANSWERED, QuestionStatus.UNANSWERED}
)
"""The stored statuses a speaker may be shown: what a route filters on, and the same three words as
`SpeakerQuestionStatus` (a test pins them together)."""


class AskerQuestionStatus(str, Enum):
    """What the person who asked is told. `held` and `blocked` are one word, `not_sent` (D4, reusing
    #18): which of the two it was is a precise reason, and a precise reason is a guide to evading
    the classifier. `failed` stays its own, because it is the gateway's failure and not a judgement
    of the question, and the asker should ask again without wondering what they did wrong."""

    RECEIVED = "received"
    QUEUED = "queued"
    ANSWERED = "answered"
    UNANSWERED = "unanswered"
    NOT_SENT = "not_sent"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"


_ASKER_VIEW: dict[QuestionStatus, AskerQuestionStatus] = {
    QuestionStatus.RECEIVED: AskerQuestionStatus.RECEIVED,
    QuestionStatus.QUEUED: AskerQuestionStatus.QUEUED,
    QuestionStatus.ANSWERED: AskerQuestionStatus.ANSWERED,
    QuestionStatus.UNANSWERED: AskerQuestionStatus.UNANSWERED,
    QuestionStatus.HELD: AskerQuestionStatus.NOT_SENT,
    QuestionStatus.BLOCKED: AskerQuestionStatus.NOT_SENT,
    QuestionStatus.FAILED: AskerQuestionStatus.FAILED,
    QuestionStatus.WITHDRAWN: AskerQuestionStatus.WITHDRAWN,
}


def asker_status_of(status: QuestionStatus) -> AskerQuestionStatus:
    """The status word the asker is shown for a stored one. Total: a test walks every
    `QuestionStatus`, so a state added later cannot reach an asker unmapped."""
    return _ASKER_VIEW[status]


class QuestionCreate(VersionedModel):
    """Request body for `POST /sessions/{id}/questions`, only while that satsang is live (else 409).

    Exactly one of `text` and `media_ref`: a typed question skips the speech model (D6) and a spoken
    one is the audio already uploaded with `POST /media`. `source_lang` is what the asker says they
    wrote or spoke in; absent, the gateway uses their stored language, as it does for a message.
    The asker is whoever is signed in -- never a field here. One open question per asker at a time
    (409 for a second), and a fixed few per satsang."""

    text: str | None = Field(default=None, min_length=1, max_length=MAX_QUESTION_TEXT_LENGTH)
    media_ref: MediaRef | None = None
    source_lang: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)

    @field_validator("text", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _one_way_of_asking(self) -> QuestionCreate:
        if (self.text is None) == (self.media_ref is None):
            raise ValueError("exactly one of text and media_ref is required")
        duration = self.media_ref.duration_ms if self.media_ref is not None else None
        if duration is not None and duration > MAX_QUESTION_AUDIO_MS:
            raise ValueError(
                f"the recording is too long ({duration} ms; at most {MAX_QUESTION_AUDIO_MS} ms)"
            )
        return self


class QuestionOut(VersionedModel):
    """One question as the SPEAKER sees it (`GET /sessions/{id}/questions`, and the reply to
    "done").

    A name, never an id: `asker_name` is the display name, and nothing here says who asked beyond
    it. `speaker_text` is the question in the speaker's own language (the original, when asker and
    speaker share one: no translation was made), `pivot_text_en` the English it was ruled on, and
    `original_audio_url` -- `/sessions/{id}/questions/{question_id}/audio`, speaker and moderators
    only -- the asker's own voice, or null for a typed question.

    Order (D5) is the time the asker FINISHED asking, as the server saw it, not when the pipeline
    finished: `ticket` is that order, a counter the database assigns, and the cursor for `?since=`.
    `position` is the 1-based place among the questions still waiting, so it exists exactly while
    the question is `queued` and moves up as others are answered. `asked_at` lets the screen say
    "about 2 minutes ago", which matters because a question takes a minute or more to arrive
    (D7)."""

    id: str
    ticket: int = Field(ge=1)
    position: int | None = Field(default=None, ge=1)
    status: SpeakerQuestionStatus
    asker_name: str
    source_language: str = Field(pattern=LANGUAGE_PATTERN)
    speaker_language: str = Field(pattern=LANGUAGE_PATTERN)
    speaker_text: str = Field(min_length=1)
    pivot_text_en: str
    original_audio_url: str | None = None
    asked_at: datetime
    answered_at: datetime | None = None

    @model_validator(mode="after")
    def _place_and_answer_time_agree_with_status(self) -> QuestionOut:
        if (self.status is SpeakerQuestionStatus.QUEUED) != (self.position is not None):
            raise ValueError("position is set exactly when the question is queued")
        if (self.status is SpeakerQuestionStatus.ANSWERED) != (self.answered_at is not None):
            raise ValueError("answered_at is set exactly when the question is answered")
        return self


class QuestionList(VersionedModel):
    """Response for the speaker's queue: oldest ticket first, only what `SpeakerQuestionStatus` can
    say. `session_status` tells the screen whether the satsang is still on, because the questions
    that were left over when it ended come back as `unanswered`. Typed to the speaker's shape, so
    widening the asker's cannot leak through this list."""

    session_status: SatsangStatus
    items: list[QuestionOut] = Field(default_factory=list)


class QuestionAskerOut(VersionedModel):
    """One question as the person who ASKED it sees it: its status and, when it was not sent, why in
    words -- and nothing of the speaker's side (no text of either language, no name, no audio, no
    place in the queue, no ticket).

    `questions_ahead` is how many questions will be read before this one, for a question still
    waiting (D5). `notice_text` / `notice_language` are the asker's notice (D4, reusing #18): the
    classifier's notice translated into their language, or the gateway's own fixed sentence for a
    hold the classifier did not make, so a question that was not sent is never silent. Both or
    neither, and only for `not_sent` and `failed`; absent when none could be produced, which is said
    as absent and never filled in with a sentence that was not shown."""

    id: str
    status: AskerQuestionStatus
    asked_at: datetime
    questions_ahead: int | None = Field(default=None, ge=0)
    notice_text: str | None = Field(default=None, min_length=1)
    notice_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)

    @model_validator(mode="after")
    def _only_what_applies_to_this_status(self) -> QuestionAskerOut:
        if (self.notice_text is None) != (self.notice_language is None):
            raise ValueError("notice_text and notice_language come together or not at all")
        has_notice = self.notice_text is not None
        if has_notice and self.status not in (
            AskerQuestionStatus.NOT_SENT,
            AskerQuestionStatus.FAILED,
        ):
            raise ValueError("a notice is only for a question that was not sent or that failed")
        waiting = self.status in (AskerQuestionStatus.RECEIVED, AskerQuestionStatus.QUEUED)
        if self.questions_ahead is not None and not waiting:
            raise ValueError("questions_ahead is only for a question that is still waiting")
        return self


class QuestionAskerList(VersionedModel):
    """Response for `GET /sessions/{id}/questions/mine`: the signed-in person's own questions in
    this satsang, oldest first. Typed to the asker's shape."""

    items: list[QuestionAskerOut] = Field(default_factory=list)
