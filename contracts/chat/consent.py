"""Consent, in the person's own language, as text and as audio (proposal §15; DPDP Act 2023).

Before a new person uses the app they are shown what the community does with their messages and
asked to agree. The wording is plain, it is read AND heard, and the person must act to accept it:
there is no pre-ticked box. The promise is the proposal's own: messages are screened by a program,
a moderator may read them, and private or medical matters should not be shared here.

    GET  /consent?language=te      anyone signed in            -> ConsentTextOut
    GET  /me/consent               the signed-in person        -> ConsentStatusOut
    POST /me/consent               the signed-in person        -> ConsentStatusOut (201)

How the text is made. The consent is written once, in English (`CONSENT_VERSION` names that
wording). The Telugu and Hindi words AND the voice both come from the same translation and speech
service that renders every message, ONCE per version, and are then saved: what a person reads is
exactly what they hear, and it never changes for that version. If the service cannot make them, the
gateway answers with its own hand-written Telugu or Hindi text and no voice (`degraded` is true) and
does not save that answer, so the next request tries again. English has no voice.

What the gateway enforces (the mock does the same):

- the text is the same for everyone, so `GET /consent` needs a sign-in but nothing more;
- a language the service cannot make (not `te`, `hi` or `en`) is answered in English, and
  `in_your_language` says so;
- accepting names the version being accepted. An old version is a 409, so a screen that was open
  while the wording changed cannot record agreement to words the person never saw;
- accepting twice is not an error: the first agreement stands and is returned again, so a retry on
  a weak network cannot fail;
- the record is a new row, never an edit: who, which version, in which language, and when.

Not decided here: whether the API refuses to work until a person has agreed. The elder app shows the
screen on first run and the console can see who has agreed; refusing at the API is a switch for
later, because every person who signed up before this week has not agreed yet.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, model_validator

from contracts.chat.common import VersionedModel
from contracts.chat.renderings import LANGUAGE_PATTERN

CONSENT_VERSION = "2026-12-2"
"""Names the wording. Changing a word means a new version, and everyone is asked again."""

CONSENT_TEXT_EN = (
    "Welcome to SatSandesh. Before you begin, please know four things. "
    "First, a computer program checks every message you send, to keep this community kind and "
    "safe. "
    "Second, some messages may also be read by community moderators, who are trusted people of "
    "your organisation. "
    "Third, please do not share private or medical matters here. Your messages are not private in "
    "the way a sealed letter is. "
    "Fourth, you can ask a person at the organisation to show you your information, or to delete "
    "it. "
    "If you agree, press Agree."
)
"""The wording every other language is made from. About 90 words, so it is quick to hear."""


class ConsentTextOut(VersionedModel):
    """Response body for `GET /consent`: the wording in one language, and its voice.

    `language` is the language `text` is in; `in_your_language` is true when that is the one asked
    for. `audio_url` is a path on this gateway (it needs the person's sign-in like every media
    route), or null: English never has one, and a `degraded` answer has none."""

    version: str
    language: str = Field(pattern=LANGUAGE_PATTERN)
    in_your_language: bool
    text: str = Field(min_length=1)
    audio_url: str | None = None
    degraded: bool = Field(
        default=False,
        description="True when the saved translation could not be made: `text` is then the "
        "gateway's own hand-written text and there is no voice. Nothing is saved for it.",
    )

    @model_validator(mode="after")
    def _no_voice_when_degraded(self) -> ConsentTextOut:
        if self.degraded and self.audio_url is not None:
            raise ValueError("a degraded answer has no voice")
        return self


class ConsentAccept(VersionedModel):
    """Request body for `POST /me/consent`: the version the person was shown, and the language
    they read or heard it in (kept on the record)."""

    version: str = Field(min_length=1, max_length=40)
    language: str = Field(pattern=LANGUAGE_PATTERN)


class ConsentStatusOut(VersionedModel):
    """Whether this person has agreed to the CURRENT wording. `accepted_*` describe their latest
    agreement to the current version, and are null when they have not agreed to it."""

    current_version: str
    accepted: bool
    accepted_version: str | None = None
    accepted_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    accepted_at: datetime | None = None

    @model_validator(mode="after")
    def _fields_agree_with_accepted(self) -> ConsentStatusOut:
        details = (self.accepted_version, self.accepted_language, self.accepted_at)
        if self.accepted and any(d is None for d in details):
            raise ValueError("an agreement says which version, in which language and when")
        if not self.accepted and any(d is not None for d in details):
            raise ValueError("no agreement, so no version, language or time")
        return self
