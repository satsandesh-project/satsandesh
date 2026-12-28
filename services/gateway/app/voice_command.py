"""POST /voice-command, /voice-command/choose, /voice-command/confirm (contracts/chat/voice.py).

"Send a message to Lakshmi", said aloud. Nothing is done until the person says yes:

1. `/voice-command` listens and answers with a sentence to read aloud. It never acts.
2. `/voice-command/choose` (only when two people matched) picks one, and answers with the same
   kind of sentence.
3. `/voice-command/confirm` takes the token the person agreed to and answers `ready`. The app
   then records the message and sends it the way a voice note is always sent (POST /messages),
   so this feature adds no way to send that skips the normal checks.

Tokens are signed with the gateway's secret (HMAC-SHA256), belong to the person who asked, name
one contact, and expire after `TOKEN_TTL_SECONDS`. There is no table: a token the gateway did
not sign, or one for another person, or one of the wrong kind, is refused with 410.

The recording is written to the media store for the speech service to open and deleted straight
after, success or not. It is never kept. The speech service is told to expect the person's saved
language (or the one the app names); the three languages are the only ones it understands.

Every failure of the listening step becomes a gentle sentence to read aloud (`try_again`), never
an error page: an elder who cannot read an error needs to hear what to do.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from contracts.ai.language import LanguageCode
from contracts.ai.transcribe import TranscribeRequest
from contracts.chat.voice import (
    MAX_AUDIO_BYTES,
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
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.ai_audio import UnsupportedAudioFormatError, ai_audio_ref
from app.ai_client import AiCallError, AiClient
from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.models import User as DbUser
from app.media_storage import get_media_storage
from app.models import User
from app.voice_intents import parse
from app.voice_match import match

logger = logging.getLogger(__name__)

router = APIRouter(tags=["voice"])

LANGUAGES = ("te", "hi", "en")
INTENT = "send_message"
RATE_LIMIT_CALLS = 20
RATE_LIMIT_WINDOW_S = 60
GONE = "That has expired. Please ask again."

# What the phone reads aloud. {name} is a contact's name exactly as the person saved it. Written by
# an AI assistant; the Telugu and Hindi have not been read by a native speaker.
SPOKEN = {
    "confirm": {
        "en": "Send a message to {name}?",
        "hi": "{name} को संदेश भेजें?",
        "te": "{name} కి సందేశం పంపాలా?",
    },
    "choose": {
        "en": "I found more than one. Which one? {names}",
        "hi": "एक से ज़्यादा मिले। कौन सा? {names}",
        "te": "ఒకటి కంటే ఎక్కువ దొరికాయి. ఏది? {names}",
    },
    "no_match": {
        "en": "I could not find that name. Please say it again, slowly.",
        "hi": "वह नाम नहीं मिला। कृपया धीरे से फिर बोलिए।",
        "te": "ఆ పేరు కనబడలేదు. దయచేసి నెమ్మదిగా మళ్ళీ చెప్పండి.",
    },
    "not_understood": {
        "en": "I did not understand. You can say: send a message to, and a name.",
        "hi": "मैं समझ नहीं पाया। आप कह सकते हैं: लक्ष्मी को संदेश भेजो।",
        "te": "నాకు అర్థం కాలేదు. మీరు ఇలా చెప్పవచ్చు: లక్ష్మికి సందేశం పంపు.",
    },
    "try_again": {
        "en": "I could not hear you. Please press and speak again.",
        "hi": "मैं सुन नहीं पाया। कृपया दबाकर फिर बोलिए।",
        "te": "నాకు వినిపించలేదు. దయచేసి నొక్కి మళ్ళీ మాట్లాడండి.",
    },
    "ready": {
        "en": "Now say your message for {name}.",
        "hi": "अब {name} के लिए अपना संदेश बोलिए।",
        "te": "ఇప్పుడు {name} కోసం మీ సందేశం చెప్పండి.",
    },
}


def spoken(kind: str, language: str, **names: str) -> str:
    return SPOKEN[kind][language if language in LANGUAGES else "en"].format(**names)


# --- tokens -----------------------------------------------------------------------------------
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(body: str) -> str:
    key = get_settings().JWT_SECRET.encode()
    return _b64(hmac.new(key, b"voice-command-v1." + body.encode(), hashlib.sha256).digest())


def issue_token(kind: str, user_id: str, contact_id: str, name: str, language: str):
    """A signed token for `kind` ("choose" or "confirm") and its expiry."""
    expires = datetime.now(UTC) + timedelta(seconds=TOKEN_TTL_SECONDS)
    payload = {
        "k": kind,
        "u": user_id,
        "c": contact_id,
        "n": name,
        "l": language,
        "e": int(expires.timestamp()),
        "j": uuid.uuid4().hex[:12],
    }
    body = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())
    return f"{body}.{_signature(body)}", expires


def read_token(token: str, kind: str, user_id: str) -> dict:
    """The payload of a token this gateway signed, for this person, of this kind, still in date.
    Anything else is 410: a forged, foreign, wrong-kind or old token all look the same."""
    try:
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, _signature(body)):
            raise ValueError("bad signature")
        payload = json.loads(_unb64(body))
        if payload["k"] != kind or payload["u"] != user_id or payload["e"] <= time.time():
            raise ValueError("not for this")
    except (ValueError, KeyError, TypeError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=410, detail=GONE) from exc
    return payload


# --- a limit on how often one person may ask --------------------------------------------------
_recent: dict[str, deque[float]] = defaultdict(deque)


def _rate_limit(user_id: str) -> None:
    now = time.monotonic()
    calls = _recent[user_id]
    while calls and now - calls[0] > RATE_LIMIT_WINDOW_S:
        calls.popleft()
    if len(calls) >= RATE_LIMIT_CALLS:
        raise HTTPException(status_code=429, detail="Please wait a moment and try again.")
    calls.append(now)


# --- listening --------------------------------------------------------------------------------
def _transcribe(data: bytes, fmt: str, duration_ms: int | None, language: str) -> str | None:
    """What was said, or None when the speech service could not say. The recording exists in the
    media store only for the length of this call."""
    settings = get_settings()
    storage = get_media_storage()
    media_id = uuid.uuid4()
    storage.put(str(media_id), data)
    try:
        audio = ai_audio_ref(
            SimpleNamespace(id=media_id, format=fmt, duration_ms=duration_ms),
            mount_root=settings.AI_AUDIO_MOUNT_ROOT,
            webm_as_ogg_opus=settings.AI_ACCEPT_WEBM_AS_OGG_OPUS,
        )
        client = AiClient.from_settings(settings)
        try:
            heard = client.transcribe(
                TranscribeRequest(audio=audio, language_hint=LanguageCode(language))
            )
        finally:
            client.close()
        return heard.text.strip() or None
    except (AiCallError, UnsupportedAudioFormatError, ValueError, OSError) as exc:
        logger.warning("voice command: could not transcribe (%s: %s)", type(exc).__name__, exc)
        return None
    finally:
        storage.delete(str(media_id))


def _language(requested: str | None, db_user: DbUser | None) -> str:
    if requested in LANGUAGES:
        return requested
    saved = (db_user.preferred_language if db_user else "") or ""
    primary = saved.split("-")[0].lower()
    return primary if primary in LANGUAGES else "en"


def _answer(status: str, language: str, transcript: str | None = None) -> VoiceCommandOut:
    return VoiceCommandOut(
        status=status,
        language=language,
        transcript=transcript,
        spoken_text=spoken(status, language),
    )


def _confirmation(
    user_id: str, contact_id: str, name: str, language: str, transcript: str | None
) -> VoiceCommandOut:
    token, expires = issue_token("confirm", user_id, contact_id, name, language)
    return VoiceCommandOut(
        status="confirm",
        intent=INTENT,
        language=language,
        transcript=transcript,
        spoken_text=spoken("confirm", language, name=name),
        target=VoicePerson(contact_id=contact_id, name=name),
        confirm_token=token,
        expires_at=expires,
    )


@router.post("/voice-command", response_model=VoiceCommandOut)
def voice_command(
    body: VoiceCommandIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VoiceCommandOut:
    _rate_limit(user.id)
    try:
        audio = base64.b64decode(body.audio_b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="the recording is not valid base64") from None
    if not audio or len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=422, detail="the recording is empty or too long")
    language = _language(body.language, db.get(DbUser, uuid.UUID(user.id)))
    db.rollback()  # no transaction open while the speech service is slow

    transcript = _transcribe(audio, body.format, body.duration_ms, language)
    if not transcript:
        return _answer("try_again", language)
    intent = parse(transcript)
    if intent.kind is None or not intent.name:
        return _answer("not_understood", language, transcript)

    contacts = [(c.id, c.name) for c in body.contacts]
    best = max(
        (match(variant, contacts, limit=MAX_CHOICES) for variant in intent.name_variants),
        key=lambda m: m.people[0].score if m.people else 0.0,
    )
    if not best.people:
        return _answer("no_match", language, transcript)
    if not best.ambiguous:
        person = best.people[0]
        return _confirmation(user.id, person.contact_id, person.name, language, transcript)

    choices, expires = [], datetime.now(UTC)
    for person in best.people:
        token, expires = issue_token("choose", user.id, person.contact_id, person.name, language)
        choices.append(
            VoiceChoice(contact_id=person.contact_id, name=person.name, choose_token=token)
        )
    return VoiceCommandOut(
        status="choose",
        intent=INTENT,
        language=language,
        transcript=transcript,
        spoken_text=spoken("choose", language, names=", ".join(c.name for c in choices)),
        choices=choices,
        expires_at=expires,
    )


@router.post("/voice-command/choose", response_model=VoiceCommandOut)
def choose(body: VoiceChooseIn, user: User = Depends(get_current_user)) -> VoiceCommandOut:
    payload = read_token(body.choose_token, "choose", user.id)
    return _confirmation(user.id, payload["c"], payload["n"], payload["l"], None)


@router.post("/voice-command/confirm", response_model=VoiceConfirmOut)
def confirm(body: VoiceConfirmIn, user: User = Depends(get_current_user)) -> VoiceConfirmOut:
    payload = read_token(body.confirm_token, "confirm", user.id)
    return VoiceConfirmOut(
        intent=INTENT,
        language=payload["l"],
        target=VoicePerson(contact_id=payload["c"], name=payload["n"]),
        spoken_text=spoken("ready", payload["l"], name=payload["n"]),
    )
