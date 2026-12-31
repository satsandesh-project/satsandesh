"""Mock of contracts/chat/voice.py, so the app can be built before the real routes exist.

It cannot hear. The transcript comes from the `X-Mock-Transcript` header (default: a message to
the first contact), and the person is whoever's name contains, or is contained in, the words after
"to" (case-insensitive). Tokens are
random, in memory and not checked for who asked. Nothing is sent anywhere."""

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException

from contracts.chat.voice import (
    MAX_CHOICES,
    TOKEN_TTL_SECONDS,
    VoiceChoice,
    VoiceChooseIn,
    VoiceCommandIn,
    VoiceCommandOut,
    VoiceConfirmIn,
    VoiceConfirmOut,
    VoicePerson,
)

router = APIRouter(tags=["voice"])

_tokens: dict[
    str, tuple[str, str, str, str, datetime]
] = {}  # token -> kind, id, name, lang, expiry


def reset() -> None:
    _tokens.clear()


def _token(kind: str, contact_id: str, name: str, language: str) -> tuple[str, datetime]:
    expires = datetime.now(timezone.utc) + timedelta(seconds=TOKEN_TTL_SECONDS)
    token = secrets.token_urlsafe(24)
    _tokens[token] = (kind, contact_id, name, language, expires)
    return token, expires


def _take(token: str, kind: str) -> tuple[str, str, str]:
    entry = _tokens.get(token)
    if entry is None or entry[0] != kind or entry[4] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="That has expired. Please ask again.")
    return entry[1], entry[2], entry[3]


def _confirm(person: VoicePerson, language: str, heard: str | None) -> VoiceCommandOut:
    token, expires = _token("confirm", person.contact_id, person.name, language)
    return VoiceCommandOut(
        status="confirm",
        intent="send_message",
        language=language,
        transcript=heard,
        spoken_text=f"Send a message to {person.name}?",
        target=person,
        confirm_token=token,
        expires_at=expires,
    )


@router.post("/voice-command", response_model=VoiceCommandOut)
def voice_command(
    body: VoiceCommandIn, x_mock_transcript: str | None = Header(default=None)
) -> VoiceCommandOut:
    language = body.language or "en"
    heard = x_mock_transcript
    if heard is None and body.contacts:
        heard = f"send a message to {body.contacts[0].name}"
    if not (heard or "").strip():
        return VoiceCommandOut(
            status="try_again",
            language=language,
            spoken_text="I did not hear you. Please try again.",
        )
    low = heard.casefold()
    if "send" not in low and "message" not in low:
        return VoiceCommandOut(
            status="not_understood",
            language=language,
            transcript=heard,
            spoken_text="Please say, send a message to, and a name.",
        )
    spoken = low.rsplit(" to ", 1)[-1].strip()
    found = [c for c in body.contacts if spoken in c.name.casefold() or c.name.casefold() in spoken]
    if not found:
        return VoiceCommandOut(
            status="no_match",
            language=language,
            transcript=heard,
            spoken_text="I could not find that name. Please say it again.",
        )
    if len(found) == 1:
        return _confirm(VoicePerson(contact_id=found[0].id, name=found[0].name), language, heard)
    choices = []
    expires = datetime.now(timezone.utc)
    for contact in found[:MAX_CHOICES]:
        token, expires = _token("choose", contact.id, contact.name, language)
        choices.append(VoiceChoice(contact_id=contact.id, name=contact.name, choose_token=token))
    return VoiceCommandOut(
        status="choose",
        intent="send_message",
        language=language,
        transcript=heard,
        spoken_text="Which one? " + ", ".join(c.name for c in choices),
        choices=choices,
        expires_at=expires,
    )


@router.post("/voice-command/choose", response_model=VoiceCommandOut)
def choose(body: VoiceChooseIn) -> VoiceCommandOut:
    contact_id, name, language = _take(body.choose_token, "choose")
    return _confirm(VoicePerson(contact_id=contact_id, name=name), language, None)


@router.post("/voice-command/confirm", response_model=VoiceConfirmOut)
def confirm(body: VoiceConfirmIn) -> VoiceConfirmOut:
    contact_id, name, language = _take(body.confirm_token, "confirm")
    return VoiceConfirmOut(
        intent="send_message",
        language=language,
        target=VoicePerson(contact_id=contact_id, name=name),
        spoken_text=f"Say your message for {name}.",
    )
