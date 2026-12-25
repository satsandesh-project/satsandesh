"""Consent, as text and as audio (contracts/chat/consent.py): the routes and the saved wording.

    GET  /consent?language=te         the wording and its voice
    GET  /consent/audio/{language}    the voice (a signed-in request, like every media route)
    GET  /me/consent                  whether this person has agreed to the current wording
    POST /me/consent                  agree

**How a language is made.** The English wording lives in the contract (`CONSENT_TEXT_EN`). The first
time someone asks for Telugu or Hindi, the translation and speech service renders it, and the text
AND the voice are saved together in `consent_texts` and never change for that version: what a
person read is what they heard, and it is what they agreed to. English has no voice and is not
saved (the contract holds it).

Nothing is saved unless BOTH came back. A text with no voice would be fixed for good, and "hears
the consent in Telugu" is the point of the feature, so a half result is treated as a failure: the
person is shown this module's own hand-written text with no voice (`degraded`), nothing is saved, and
the next request tries again, after a short pause so a service that is down is not asked once per
person (the same cool-down Thought for the Day uses).

The hand-written Telugu and Hindi below are the fallback only. They are NOT read by a native
speaker yet, and neither is the service's translation: both need that reading before the pilot.

The voice is a file in the media store under its own key, not a `media_objects` row: it belongs to
no one, so erasing a person (app/erasure.py) can never delete it. Each render writes to a key of its
own, and a render that lost a race for the row deletes its file, so the saved text and the saved
voice can never be from two different runs.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

from contracts.ai.language import LanguageCode
from contracts.ai.render import RenderRequest
from contracts.chat.common import AudioFormat
from contracts.chat.consent import (
    CONSENT_TEXT_EN,
    CONSENT_VERSION,
    ConsentAccept,
    ConsentStatusOut,
    ConsentTextOut,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai_client import AiCallError, AiClient
from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.models import Consent, ConsentText
from app.media import _CONTENT_TYPE_BY_FORMAT
from app.media_storage import get_media_storage
from app.models import User
from app.transcode import compress_voice
from app.users import _row_for

logger = logging.getLogger(__name__)

router = APIRouter(tags=["consent"])

LANGUAGES = ("te", "hi", "en")
VOICED = ("te", "hi")
RENDER_COOLDOWN = timedelta(minutes=2)

# Hand-written, not machine-made, and not yet read by a native speaker. Shown only when the service
# cannot make the saved version; the contract's English is the master of all of them.
FALLBACK_TEXT = {
    "te": (
        "సత్సందేశానికి స్వాగతం. మీరు ప్రారంభించే ముందు, దయచేసి నాలుగు విషయాలు తెలుసుకోండి. "
        "మొదటిది, ఈ సమూహం దయగా, సురక్షితంగా ఉండేలా, మీరు పంపే ప్రతి సందేశాన్ని ఒక కంప్యూటర్ "
        "ప్రోగ్రామ్ పరిశీలిస్తుంది. "
        "రెండవది, కొన్ని సందేశాలను మీ సంస్థకు చెందిన నమ్మకమైన మోడరేటర్లు కూడా చదవవచ్చు. "
        "మూడవది, దయచేసి వ్యక్తిగత విషయాలను లేదా ఆరోగ్య విషయాలను ఇక్కడ పంచుకోకండి. "
        "మూసిన ఉత్తరంలా సందేశాలు రహస్యం కావు. "
        "నాల్గవది, సెట్టింగ్స్‌లోని “నా సమాచారం” లో మీ సమాచారాన్ని ఎప్పుడైనా చూడవచ్చు, "
        "లేదా దానిని తొలగించమని అడగవచ్చు. "
        "మీరు అంగీకరిస్తే, “అంగీకరిస్తున్నాను” నొక్కండి."
    ),
    "hi": (
        "सत्संदेश में आपका स्वागत है। शुरू करने से पहले, कृपया चार बातें जान लें। "
        "पहली, इस समुदाय को दयालु और सुरक्षित रखने के लिए, आपके भेजे हर संदेश को एक कंप्यूटर "
        "प्रोग्राम जाँचता है। "
        "दूसरी, कुछ संदेश आपके संगठन के भरोसेमंद मॉडरेटर भी पढ़ सकते हैं। "
        "तीसरी, कृपया निजी या स्वास्थ्य संबंधी बातें यहाँ साझा न करें। "
        "संदेश बंद चिट्ठी की तरह गुप्त नहीं होते। "
        "चौथी, आप सेटिंग्स में “मेरा डेटा” में अपनी जानकारी कभी भी देख सकते हैं, "
        "या उसे हटाने के लिए कह सकते हैं। "
        "यदि आप सहमत हैं, तो “मैं सहमत हूँ” दबाएँ।"
    ),
}

_render_failed_at: dict[str, datetime] = {}


def _now() -> datetime:
    return datetime.now(UTC)


def _ai_client() -> AiClient:
    return AiClient.from_settings(get_settings())


def audio_path(language: str) -> str:
    return f"/consent/audio/{language}"


def _out(row: ConsentText, *, asked: str) -> ConsentTextOut:
    return ConsentTextOut(
        version=row.version,
        language=row.language,
        in_your_language=row.language == asked,
        text=row.text,
        audio_url=audio_path(row.language) if row.audio_key else None,
    )


def _fallback(language: str, *, asked: str) -> ConsentTextOut:
    return ConsentTextOut(
        version=CONSENT_VERSION,
        language=language,
        in_your_language=language == asked,
        text=FALLBACK_TEXT[language],
        degraded=True,
    )


def _saved(db: Session, language: str) -> ConsentText | None:
    return db.get(ConsentText, (CONSENT_VERSION, language))


def _read_render_audio(result) -> tuple[bytes, str] | None:
    """The render service's output file, by NAME, from AI_RENDER_AUDIO_ROOT (the service reports a
    path on its own disk), compressed like every voice (app/transcode.py). None when absent."""
    settings = get_settings()
    root, uri = settings.AI_RENDER_AUDIO_ROOT, result.audio.uri
    if not root or not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme not in ("file", ""):
        return None
    name = PurePosixPath(unquote(parsed.path)).name
    path = Path(root) / name if name else None
    try:
        if path is None or not path.is_file():
            return None
        size = path.stat().st_size
        if size == 0 or size > settings.MEDIA_MAX_UPLOAD_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    stored_format = result.audio.format.value
    compressed = compress_voice(data, stored_format, target="webm_opus")
    if compressed is not None:
        return compressed.data, compressed.format
    return data, stored_format


def _render(db: Session, language: str) -> ConsentText | None:
    """Make and save one language, or None (and a note of the failure) if the service could not.
    The transaction is ended before the slow call: Postgres kills an idle one."""
    db.commit()
    client = _ai_client()
    try:
        response = client.render(
            RenderRequest(pivot_text=CONSENT_TEXT_EN, target_languages=[LanguageCode(language)])
        )
    except AiCallError as exc:
        _render_failed_at[language] = _now()
        logger.warning("consent %s: render unavailable: %s", language, exc)
        return None
    finally:
        client.close()

    result = next((r for r in response.results if r.language.value == language), None)
    body = result.text.strip() if result is not None else ""
    voice = _read_render_audio(result) if body else None
    if not body or voice is None:
        _render_failed_at[language] = _now()
        logger.warning("consent %s: render gave no text or no voice; nothing saved", language)
        return None

    data, audio_format = voice
    key = f"consent-{CONSENT_VERSION}-{language}-{hashlib.sha256(data).hexdigest()[:16]}-{uuid.uuid4().hex[:8]}"
    storage = get_media_storage()
    storage.put(key, data)
    try:
        inserted = db.execute(
            insert(ConsentText)
            .values(
                version=CONSENT_VERSION,
                language=language,
                text=body,
                audio_key=key,
                audio_format=audio_format,
            )
            .on_conflict_do_nothing(index_elements=["version", "language"])
            .returning(ConsentText.language)
        ).first()
        db.commit()
    except Exception:
        storage.delete(key)
        raise
    if inserted is None:  # another request saved first: its text and voice stand, not ours
        storage.delete(key)
    return _saved(db, language)


def consent_text(db: Session, language: str) -> ConsentTextOut:
    shown = language if language in LANGUAGES else "en"
    if shown == "en":
        return ConsentTextOut(
            version=CONSENT_VERSION,
            language="en",
            in_your_language=language == "en",
            text=CONSENT_TEXT_EN,
        )
    row = _saved(db, shown)
    if row is not None:
        return _out(row, asked=language)
    failed_at = _render_failed_at.get(shown)
    cooling = failed_at is not None and _now() - failed_at < RENDER_COOLDOWN
    if not cooling:
        row = _render(db, shown)
        if row is not None:
            return _out(row, asked=language)
    return _fallback(shown, asked=language)


def _primary(language: str) -> str:
    return language.split("-")[0].lower()


@router.get("/consent", response_model=ConsentTextOut)
def get_consent(
    language: str = Query(default="en", pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]+)*$"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConsentTextOut:
    return consent_text(db, _primary(language))


@router.get("/consent/audio/{language}")
def get_consent_audio(
    language: str,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    row = _saved(db, _primary(language))
    if row is None or not row.audio_key or row.audio_format is None:
        raise HTTPException(status_code=404, detail="No voice for this language")
    data = get_media_storage().get(row.audio_key)
    if data is None:
        raise HTTPException(status_code=500, detail="the saved voice is missing")
    return Response(content=data, media_type=_CONTENT_TYPE_BY_FORMAT[AudioFormat(row.audio_format)])


def status_for(db: Session, user_id: uuid.UUID) -> ConsentStatusOut:
    row = db.scalar(
        select(Consent).where(Consent.user_id == user_id, Consent.version == CONSENT_VERSION)
    )
    if row is None:
        return ConsentStatusOut(current_version=CONSENT_VERSION, accepted=False)
    return ConsentStatusOut(
        current_version=CONSENT_VERSION,
        accepted=True,
        accepted_version=row.version,
        accepted_language=row.language,
        accepted_at=row.accepted_at,
    )


@router.get("/me/consent", response_model=ConsentStatusOut)
def my_consent(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ConsentStatusOut:
    return status_for(db, _row_for(user, db).id)


@router.post("/me/consent", response_model=ConsentStatusOut, status_code=201)
def accept_consent(
    body: ConsentAccept, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ConsentStatusOut:
    if body.version != CONSENT_VERSION:
        raise HTTPException(
            status_code=409, detail="The wording has changed: read the current version first"
        )
    person = _row_for(user, db)
    # ON CONFLICT: a retry, or two taps at once, lands on the first agreement and changes nothing.
    db.execute(
        insert(Consent)
        .values(user_id=person.id, version=body.version, language=body.language)
        .on_conflict_do_nothing(constraint="uq_consents_user_version")
    )
    db.commit()
    return status_for(db, person.id)
