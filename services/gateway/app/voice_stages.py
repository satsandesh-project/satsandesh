"""The AI stages a short voice clip or typed line goes through before a person sees it: transcribe,
translate to English, moderate, and the wrong-script check.

Shared by the satsang questions' job (app/satsang_questions.py) and the pranams' job
(app/pranams_job.py). It stores nothing: each caller writes a stage's result into its own tables
before asking for the next, which is what makes its job resumable. It calls the message pipeline's
own helpers and changes nothing about how a MESSAGE is processed (app/pipeline.py).

A service that is down raises `AiCallError`, so the worker retries; a failure no retry can fix raises
`PermanentJobError`.
"""

from __future__ import annotations

import logging

from contracts.ai.language import LanguageCode
from contracts.ai.moderation import ModerationDecision, ModerationRequest
from contracts.ai.pivot import PivotRequest
from contracts.ai.transcribe import TranscribeRequest, TranscribeResponse
from sqlalchemy.orm import Session

from app import pipeline
from app.ai_audio import UnsupportedAudioFormatError, ai_audio_ref
from app.ai_client import AiCallError, AiClient
from app.config import get_settings
from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.jobs import PermanentJobError
from app.script_check import script_name, script_share

logger = logging.getLogger(__name__)


def transcribe(
    session: Session,
    client: AiClient,
    media: MediaObject,
    *,
    declared_language: str | None,
    speaker: DbUser,
    subject: str,
) -> TranscribeResponse:
    """The words of a recording. The hint is what the person DECLARED, never their stored language
    (what they want to RECEIVE): forcing it would push a Hindi clip through a Telugu decoder. Their
    stored language is tried once, only if the service could not place an undeclared one. `subject`
    names the thing in the log, for example "question <id>"."""
    settings = get_settings()
    try:
        audio = ai_audio_ref(
            media,
            mount_root=settings.AI_AUDIO_MOUNT_ROOT,
            webm_as_ogg_opus=settings.AI_ACCEPT_WEBM_AS_OGG_OPUS,
        )
    except UnsupportedAudioFormatError as exc:
        raise PermanentJobError(str(exc)) from exc
    declared = pipeline._primary_subtag(declared_language)
    hint = LanguageCode(declared) if declared in pipeline.SUPPORTED_LANGUAGES else None
    try:
        return pipeline._ai(
            session, client.transcribe, TranscribeRequest(audio=audio, language_hint=hint)
        )
    except AiCallError as exc:
        fallback = pipeline._asr_language_fallback(exc, hint, speaker)
        if fallback is None:
            pipeline._fail_or_retry(exc)
        logger.warning(
            "%s: the ASR could not place the language; retrying once with %s",
            subject,
            fallback.value,
        )
        try:
            return pipeline._ai(
                session,
                client.transcribe,
                TranscribeRequest(audio=audio, language_hint=fallback),
            )
        except AiCallError as second:
            pipeline._fail_or_retry(second)


def pivot(session: Session, client: AiClient, text: str, source_language: str) -> str:
    """The English of `text`, stripped. Empty when it translated to nothing."""
    try:
        pivoted = pipeline._ai(
            session,
            client.pivot,
            PivotRequest(text=text, source_language=LanguageCode(source_language)),
        )
    except AiCallError as exc:
        pipeline._fail_or_retry(exc)
    return pivoted.pivot_text.strip()


def moderate(session: Session, client: AiClient, text_en: str) -> ModerationDecision:
    """The classifier's ruling on the English. Storing and acting on it are the caller's."""
    try:
        return pipeline._ai(session, client.moderate, ModerationRequest(text=text_en))
    except AiCallError as exc:
        pipeline._fail_or_retry(exc)


def wrong_script_reason(text: str, language: str) -> str | None:
    """Why this transcript should not be trusted: it is mostly not written in its language's script,
    by the message pipeline's setting and threshold. None when it is fine or the check is off."""
    settings = get_settings()
    if not settings.PIPELINE_SCRIPT_CHECK_ENABLED:
        return None
    share = script_share(text, language)
    if share is None or share >= settings.PIPELINE_SCRIPT_MIN_SHARE:
        return None
    return (
        f"The transcript is not written in the script of its language ({language}): only "
        f"{round(100 * share)}% of its letters are {script_name(language)}."
    )
