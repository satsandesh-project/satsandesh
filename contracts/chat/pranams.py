"""
The Pranam Wall (`/pranams/*`): a short voice response to an announcement. Design: decisions 71 to
80 in services/gateway/OPEN_QUESTIONS.md (Week 15).

A pranam is 1 to 15 seconds of voice. It is not a message: it is never in a chat and cannot be
replied to. **A person approves every one before anyone else hears it**; the pipeline only advises.

Elder shapes and moderator shapes are separate models, so a transcript or the computer's advice
cannot reach an elder because a route forgot to leave it out. No shape names a person by id.

Routes, and the status codes the mock and the gateway share. "Member" means of a circle that got the
announcement; an announcement is a text message in an `announcement` circle, listed and open for 30
days, and anything else is 404 on every elder route.

- `GET /pranams/announcements?before=<message_id>` -> `PranamAnnouncementList`, newest first, 20 a
  page. One announcement sent to several circles is one card.
- `GET /pranams/announcements/{message_id}?before=<pranam_id>` -> `PranamWall`. 404 to a non-member.
- `POST /pranams/announcements/{message_id}` `PranamCreate` -> 201 `MyPranam`. A retry with the same
  `client_request_id` answers 201 with the first one (409 if it names another announcement). 404 to
  a non-member; 422 for a recording that is not the caller's, is over 256 KiB, declares no length of
  1 to 15 s, or names a language other than en, hi, te; 409 while the caller already has one being
  checked or on that wall; 429 after 10 in 24 hours.
- `POST /pranams/{id}/withdraw` -> `MyPranam`. The caller's own, else 404. Works from any state, at
  once; again is 200.
- `GET /pranams/{id}/audio`: the caller's own, or a shown one the caller may hear, else 404.

Moderators and admins (else 403), who need not be in the circle:

- `GET /pranams/review?state=` -> `PranamReviewList`; `waiting` (default) is oldest first, the rest
  newest first. Not paged.
- `GET /pranams/review/{id}/audio`. 404 once its author has taken it back.
- `POST /pranams/{id}/approve` `PranamApprove` (waiting -> shown), `.../decline`
  `PranamReasonIn` (waiting -> declined), `.../remove` `PranamReasonIn` (shown -> removed), each
  -> `PranamReviewItem`. 404 unknown; 409 from any other state, and for `show_words` when there
  is no transcript. Approving is also 403 for the caller's own pranam (another moderator has to),
  and 409 when its recording is no longer kept.

A wall or a review list has no audio URL: play `/pranams/{id}/audio` or
`/pranams/review/{id}/audio`.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from contracts.chat.common import MediaRef, VersionedModel
from contracts.chat.moderation import ModerationAction, ModerationLabel
from contracts.chat.renderings import LANGUAGE_PATTERN

MIN_PRANAM_AUDIO_MS = 1_000
MAX_PRANAM_AUDIO_MS = 15_000
"""The declared length. `MediaRef.duration_ms` is the CLIENT's word and nothing measures it, so the
size limit below is the real bound (decision 71)."""
MAX_PRANAM_AUDIO_BYTES = 256 * 1024
MAX_PRANAMS_PER_DAY = 10
ANNOUNCEMENT_DAYS = 30
ANNOUNCEMENTS_PER_PAGE = 20
TILES_PER_PAGE = 20


class PranamStatus(str, Enum):
    """Every state a pranam is stored in. `received` is being checked by the computer, `waiting` is
    for a person, `removed` was shown and then taken down, `withdrawn` was taken back by its author.
    **Not a wire status:** an elder is told `MyPranamState` and a moderator lists `ReviewState`."""

    RECEIVED = "received"
    WAITING = "waiting"
    SHOWN = "shown"
    DECLINED = "declined"
    REMOVED = "removed"
    WITHDRAWN = "withdrawn"


LIVE_PRANAM_STATUSES = frozenset({PranamStatus.RECEIVED, PranamStatus.WAITING, PranamStatus.SHOWN})
"""The states that use up a person's one pranam for an announcement (decision 77)."""


class MyPranamState(str, Enum):
    """The four things an elder is told about their own pranam."""

    BEING_CHECKED = "being_checked"
    ON_THE_WALL = "on_the_wall"
    NOT_PUT_ON_THE_WALL = "not_put_on_the_wall"
    TAKEN_BACK = "taken_back"


_MY_STATE: dict[PranamStatus, MyPranamState] = {
    PranamStatus.RECEIVED: MyPranamState.BEING_CHECKED,
    PranamStatus.WAITING: MyPranamState.BEING_CHECKED,
    PranamStatus.SHOWN: MyPranamState.ON_THE_WALL,
    PranamStatus.DECLINED: MyPranamState.NOT_PUT_ON_THE_WALL,
    PranamStatus.REMOVED: MyPranamState.NOT_PUT_ON_THE_WALL,
    PranamStatus.WITHDRAWN: MyPranamState.TAKEN_BACK,
}


def my_state_of(status: PranamStatus) -> MyPranamState:
    """What the author is told for a stored status. Total: a test walks every `PranamStatus`."""
    return _MY_STATE[status]


class ReviewState(str, Enum):
    """The lists a moderator can ask for."""

    WAITING = "waiting"
    SHOWN = "shown"
    DECLINED = "declined"
    REMOVED = "removed"


class PranamReason(str, Enum):
    """Why a pranam was declined or removed. Recorded for moderators; the author is not told."""

    UNCLEAR = "unclear"
    NOT_A_PRANAM = "not_a_pranam"
    HURTFUL = "hurtful"
    PRIVATE_DETAILS = "private_details"
    OTHER = "other"


# --- requests -----------------------------------------------------------------------------------


class PranamCreate(VersionedModel):
    """A recording already uploaded with `POST /media`. Voice only: there is no text field. The
    author is whoever is signed in. `source_lang` is what they say they spoke in; absent, the
    gateway uses their stored language. `client_request_id` makes a retry safe."""

    media_ref: MediaRef
    source_lang: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    client_request_id: UUID

    @model_validator(mode="after")
    def _one_to_fifteen_seconds(self) -> PranamCreate:
        duration = self.media_ref.duration_ms
        if duration is None or not MIN_PRANAM_AUDIO_MS <= duration <= MAX_PRANAM_AUDIO_MS:
            raise ValueError(
                f"a pranam declares a length of {MIN_PRANAM_AUDIO_MS} to {MAX_PRANAM_AUDIO_MS} ms"
            )
        return self


class PranamApprove(VersionedModel):
    """`show_words` false is "voice only"; true is "voice and words": the moderator says the words
    are right. Required, and a real boolean, because it is that person's statement."""

    show_words: StrictBool


class PranamReasonIn(VersionedModel):
    """Request body for decline and for remove."""

    reason: PranamReason


# --- what an elder sees -------------------------------------------------------------------------


class MyPranam(VersionedModel):
    """The caller's own pranam. `notice_text` is set only when it was not put on the wall: a gentle
    fixed sentence in the author's language. Never the reason, and never the computer's label."""

    id: str
    state: MyPranamState
    sent_at: datetime
    notice_text: str | None = Field(default=None, min_length=1)
    notice_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)

    @model_validator(mode="after")
    def _a_notice_only_when_not_put_up(self) -> MyPranam:
        if (self.notice_text is None) != (self.notice_language is None):
            raise ValueError("notice_text and notice_language come together or not at all")
        if self.notice_text is not None and self.state is not MyPranamState.NOT_PUT_ON_THE_WALL:
            raise ValueError("a notice is only for one that was not put on the wall")
        return self


class PranamAnnouncement(VersionedModel):
    """One announcement as a card. `translated` is true when `text` is a machine translation of what
    was written. `message_id` is the copy this reader's card is filed under. `my_pranam` is the
    caller's latest pranam for this announcement, in any state, or null."""

    message_id: str
    text: str = Field(min_length=1)
    language: str = Field(pattern=LANGUAGE_PATTERN)
    translated: bool
    audio: MediaRef | None = None
    published_at: datetime
    my_pranam: MyPranam | None = None


class PranamAnnouncementList(VersionedModel):
    items: list[PranamAnnouncement] = Field(default_factory=list)
    has_more: bool = False


class PranamWords(VersionedModel):
    """The line under a tile, in the reader's language where there is one. The moderator vouched for
    the transcript; **nobody checked a translation** (decision 74)."""

    text: str = Field(min_length=1)
    language: str = Field(pattern=LANGUAGE_PATTERN)
    translated: bool


class PranamTile(VersionedModel):
    """One voice on the wall. A name, never an id. No count of anything (decision 78)."""

    id: str
    display_name: str = Field(min_length=1)
    seconds: int = Field(ge=1, le=15)
    shown_at: datetime
    words: PranamWords | None = None
    is_mine: bool


class PranamWall(VersionedModel):
    """One announcement and the voices this reader may hear, newest first."""

    announcement: PranamAnnouncement
    items: list[PranamTile] = Field(default_factory=list)
    has_more: bool = False


# --- what a moderator sees ----------------------------------------------------------------------


class ReviewedAnnouncement(VersionedModel):
    """The announcement a pranam answers, as it was written."""

    message_id: str
    text: str = Field(min_length=1)
    language: str = Field(pattern=LANGUAGE_PATTERN)
    published_at: datetime


class PranamAdvice(VersionedModel):
    """What the computer said. It decides nothing (decision 72)."""

    label: ModerationLabel
    action: ModerationAction
    confidence: float | None = Field(default=None, ge=0, le=1)


class PranamReviewItem(VersionedModel):
    """One pranam for a moderator. `advice` null means **not checked by the computer** (the AI
    services failed or heard no speech). `words` is what was approved to show, in the language
    spoken. `is_mine` is true for the moderator's own pranam."""

    id: str
    state: ReviewState
    display_name: str = Field(min_length=1)
    seconds: int = Field(ge=1, le=15)
    sent_at: datetime
    shown_at: datetime | None = None
    words: PranamWords | None = None
    is_mine: bool
    transcript: str | None = Field(default=None, min_length=1)
    transcript_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    english: str | None = Field(default=None, min_length=1)
    advice: PranamAdvice | None = None
    announcement: ReviewedAnnouncement

    @model_validator(mode="after")
    def _fields_agree(self) -> PranamReviewItem:
        was_shown = self.state in (ReviewState.SHOWN, ReviewState.REMOVED)
        if was_shown != (self.shown_at is not None):
            raise ValueError("shown_at is set exactly when the pranam was shown")
        if self.words is not None and not was_shown:
            raise ValueError("words exist only once a pranam has been approved")
        if (self.transcript is None) != (self.transcript_language is None):
            raise ValueError("transcript and transcript_language come together or not at all")
        return self


class PranamReviewList(VersionedModel):
    items: list[PranamReviewItem] = Field(default_factory=list)
