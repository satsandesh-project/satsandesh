"""
Voice commands (`POST /voice-command`): "Send a message to Lakshmi", said aloud.

Three steps, and nothing happens until the person says yes:

1. `POST /voice-command` takes a short recording and the person's own contacts, and answers with
   what it understood and a sentence to read aloud (`spoken_text`) -- never an action. It answers
   one of five ways (`VoiceStatus`): `confirm` (one person matched, with a `confirm_token`),
   `choose` (several people matched, e.g. two Lakshmis, each with a `choose_token`), `no_match`,
   `not_understood` (words heard, no command in them) or `try_again` (nothing usable heard, or
   the speech service failed). Every answer has a gentle sentence in the person's language.
2. `POST /voice-command/choose` turns one `choose_token` into the `confirm` answer for that person.
3. `POST /voice-command/confirm` takes the `confirm_token` the person agreed to and answers
   `ready`: the app then records the message and sends it the way a voice note is always sent.

A token is signed, belongs to the person who asked, and lasts `TOKEN_TTL_SECONDS`. The recording
is not kept. The contacts travel with the request because only the phone has them.

Only English, Hindi and Telugu are understood; Tamil and Kannada are not here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from contracts.chat.common import VersionedModel

VoiceLanguage = Literal["te", "hi", "en"]
VoiceStatus = Literal["confirm", "choose", "no_match", "not_understood", "try_again"]
VoiceIntent = Literal["send_message"]
VoiceAudioFormat = Literal["wav_pcm16", "ogg_opus"]

MAX_CONTACTS = 200
MAX_NAME_LENGTH = 80
MAX_AUDIO_BYTES = 1_048_576  # about 30 s of 16 kHz mono WAV
MAX_AUDIO_B64_CHARS = 4 * ((MAX_AUDIO_BYTES + 2) // 3)
TOKEN_TTL_SECONDS = 120
MAX_CHOICES = 5


class VoiceContact(BaseModel):
    """One of the person's own contacts, as their phone has it: the name is whatever they typed,
    in any script."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)


class VoiceCommandIn(VersionedModel):
    """Request body for `POST /voice-command`. The recording is base64 inside the JSON (this API
    has no multipart upload), at most `MAX_AUDIO_BYTES` once decoded. `language` is what the
    speech service is told to expect; left out, the person's saved language is used."""

    audio_b64: str = Field(min_length=1, max_length=MAX_AUDIO_B64_CHARS)
    format: VoiceAudioFormat
    duration_ms: int | None = Field(default=None, ge=0)
    contacts: list[VoiceContact] = Field(max_length=MAX_CONTACTS)
    language: VoiceLanguage | None = None


class VoicePerson(VersionedModel):
    contact_id: str
    name: str


class VoiceChoice(VersionedModel):
    """One of several people a name could mean; `choose_token` picks that person."""

    contact_id: str
    name: str
    choose_token: str = Field(min_length=20, max_length=1000)


class VoiceCommandOut(VersionedModel):
    status: VoiceStatus
    intent: VoiceIntent | None = None
    language: VoiceLanguage
    transcript: str | None = None
    spoken_text: str = Field(min_length=1)
    target: VoicePerson | None = None
    choices: list[VoiceChoice] = Field(default_factory=list)
    confirm_token: str | None = Field(default=None, min_length=20, max_length=1000)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def _shape_matches_status(self) -> VoiceCommandOut:
        if self.status == "confirm":
            if self.intent is None or self.target is None or self.confirm_token is None:
                raise ValueError("a confirm answer needs an intent, a target and a confirm_token")
            if self.choices:
                raise ValueError("a confirm answer has no choices")
            if self.expires_at is None:
                raise ValueError("a confirm answer needs expires_at")
        elif self.status == "choose":
            if not 2 <= len(self.choices) <= MAX_CHOICES:
                raise ValueError(f"a choose answer needs 2 to {MAX_CHOICES} choices")
            if self.target is not None or self.confirm_token is not None:
                raise ValueError("a choose answer has no target and no confirm_token")
            if self.expires_at is None:
                raise ValueError("a choose answer needs expires_at")
        elif self.target is not None or self.choices or self.confirm_token is not None:
            raise ValueError(f"a {self.status} answer carries no target, choices or token")
        return self


class VoiceChooseIn(VersionedModel):
    choose_token: str = Field(min_length=20, max_length=1000)


class VoiceConfirmIn(VersionedModel):
    confirm_token: str = Field(min_length=20, max_length=1000)


class VoiceConfirmOut(VersionedModel):
    """The person said yes. The app now records the message for `target`."""

    status: Literal["ready"] = "ready"
    intent: VoiceIntent
    language: VoiceLanguage
    target: VoicePerson
    spoken_text: str = Field(min_length=1)
