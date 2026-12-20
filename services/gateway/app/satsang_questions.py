"""A listener's question to the speaker: the routes and the `process_question` job.

Shapes: contracts/chat/satsang.py (PR #206). Storage: app/db/satsang_questions.py (PR #207).
Decisions: OPEN_QUESTIONS.md, "a listener's question to the speaker", D1 to D8.

**The job** is the message pipeline's stages (transcribe -> pivot -> moderate -> render) for one
question. It calls the pipeline's own helpers (`pipeline._ai`, `_asr_language_fallback`,
`_translate_notice`, ...) and does not change `app/pipeline.py`: nothing about how a MESSAGE is
processed moves. What it cannot share are the three stages that are inline in `_run_stages` and
write to `messages`, so about fifty lines are repeated here; they can be extracted later, under the
characterization test D2 asks for.

- **Fail closed.** Only an ALLOW verdict queues a question. BLOCK, HOLD and NUDGE (the speaker's
  answer goes to a whole community), an empty or wrong-script transcript, a translation of nothing,
  and an unplaceable language all settle it as `held`/`blocked`, recorded in `question_events`.
  A service that is down raises, the worker retries, and the question stays `received`: never shown.
- **Resumable.** The transcript, the pivot and the verdict are each stored before the next stage, so
  a run that dies resumes after the last stage that finished. A verdict recorded but not applied (a
  crash between the two) is applied on the next run, never asked for again.
- **Nothing is spent on a question nobody will read**: a settled question, a withdrawn one, or one
  in a satsang that is over is returned at once.

**A job that dies** cannot be caught by a dead-letter hook (`app/jobs.py` has none to register, and
is not mine), so the routes sweep lazily: before a list is returned, a `received` question whose job
is `dead`, or that is over ten minutes old, becomes `failed`. Both screens poll, so it runs while it
matters.

**Who may do what.** Asking and reading one's own questions need only the elder app's identity (it
has no signed token, OPEN_QUESTIONS #32). Reading the queue, pressing "done" and hearing the asker's
voice need a SIGNED token and the satsang's own speaker, or a moderator or admin; anyone else is told
the satsang does not exist (404), as key rotation does, because a 403 would confirm that a guessable
id is real. No user id is ever returned: the speaker sees a display name.

The Hindi and Telugu sentences below were written by an AI assistant. No native speaker has read
them.
"""

from __future__ import annotations

import logging
import uuid

import sqlalchemy as sa
from contracts.ai.language import LanguageCode
from contracts.ai.moderation import ModerationAction, ModerationRequest
from contracts.ai.pivot import PivotRequest
from contracts.ai.render import RenderRequest
from contracts.ai.transcribe import TranscribeRequest
from contracts.chat.common import AudioFormat
from contracts.chat.satsang import (
    AskerQuestionStatus,
    QuestionAskerList,
    QuestionAskerOut,
    QuestionCreate,
    QuestionList,
    QuestionOut,
    SatsangStatus,
    SpeakerQuestionStatus,
    asker_status_of,
)
from contracts.chat.satsang import QuestionStatus as WireQuestionStatus
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import pipeline
from app.ai_audio import UnsupportedAudioFormatError, ai_audio_ref
from app.ai_client import AiCallError
from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.models import Job, MediaObject
from app.db.models import User as DbUser
from app.db.repository import enqueue_job, get_media_object, resolve_owned_media_object
from app.db.satsang import SatsangSession
from app.db.satsang_questions import (
    Question,
    QuestionAlreadyOpen,
    add_question_event,
    answer_question,
    block_question,
    count_asked,
    count_open,
    create_question,
    end_satsang_questions,
    fail_question,
    get_question,
    hold_question,
    latest_question_event,
    list_for_asker,
    list_for_speaker,
    questions_ahead,
    queue_question,
    save_pivot,
    save_transcript,
    withdraw_question,
)
from app.jobs import PermanentJobError
from app.media import _CONTENT_TYPE_BY_FORMAT
from app.media_storage import get_media_storage
from app.models import User
from app.satsang import _PRIVILEGED, _row_or_none, _signed_user
from app.script_check import script_name, script_share

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions", tags=["satsang-questions"])

JOB_TYPE = "process_question"

# D6. Judgment for a pilot, not measured. Module constants and not settings because app/config.py
# is not in this feature's files; a deployment that needs other numbers changes them here.
MAX_QUESTIONS_PER_ASKER = 5
MAX_OPEN_QUESTIONS = 100
# 256 KiB is about 32 s at 64 kbit/s: the declared duration on `POST /media` is the client's word, so
# the size is what the gateway can check.
MAX_QUESTION_AUDIO_BYTES = 256 * 1024
STALE_AFTER_MINUTES = 10

_NOT_FOUND_SESSION = "Session not found"
_NOT_FOUND_QUESTION = "Question not found"

#: What an asker is told for a question that was not sent, when the classifier produced no notice of
#: its own (a system hold) -- one calm sentence for held and blocked alike, because which it was is
#: not theirs to know (D4). Machine-written, never read by a native speaker.
NOT_SENT_NOTICE = {
    "en": "Your question was not sent to the speaker. You may ask again.",
    "hi": "आपका प्रश्न वक्ता तक नहीं भेजा गया। आप दोबारा पूछ सकते हैं।",
    "te": "మీ ప్రశ్న వక్తకు పంపబడలేదు. మీరు మళ్లీ అడగవచ్చు.",
}
#: For a question the gateway itself failed (a job that died): not a judgement of the question.
FAILED_NOTICE = {
    "en": "Something went wrong and your question was not sent. Please ask again.",
    "hi": "कुछ गड़बड़ हो गई और आपका प्रश्न नहीं भेजा जा सका। कृपया दोबारा पूछें।",
    "te": "ఏదో లోపం జరిగింది, మీ ప్రశ్న పంపబడలేదు. దయచేసి మళ్లీ అడగండి.",
}


# =====================================================================================
# The job
# =====================================================================================


def start_question_job(db: Session, question: Question) -> None:
    """Enqueue the question's job in the caller's transaction, so there is no moment in which a
    question exists without its job. The caller commits."""
    enqueue_job(
        db,
        job_type=JOB_TYPE,
        payload={"question_id": str(question.id)},
        max_attempts=get_settings().JOB_MAX_ATTEMPTS,
    )


def handle_process_question(session: Session, payload: dict) -> None:
    """The job's handler, registered in app/main.py. Idempotent and resumable."""
    question = get_question(session, uuid.UUID(payload["question_id"]))
    if question is None or question.status != "received":
        return  # gone, or already ruled on, withdrawn, or left unanswered
    satsang = session.get(SatsangSession, question.session_id)
    if satsang is None or satsang.status != "live":
        # Over: no inference is spent on it. (The end hook normally swept it already.)
        end_satsang_questions(session, question.session_id)
        session.commit()
        return
    client = pipeline._ai_client()
    try:
        _run_stages(session, client, question.id, satsang)
    finally:
        client.close()


def _settle(session: Session, question_id: uuid.UUID, reason: str, move) -> None:
    """A system ruling (no classifier was asked): the reason is the audit row, then the move."""
    add_question_event(
        session,
        question_id,
        actor_kind="system",
        label=pipeline._UNCLASSIFIED_LABEL,
        action="HOLD",
        rationale=reason,
        policy_version=pipeline._SYSTEM_POLICY_VERSION,
    )
    move(session, question_id)
    session.commit()


def _apply_verdict(session: Session, question_id: uuid.UUID, action: str) -> bool:
    """True when the question was ALLOWed and goes on to the speaker's language; otherwise it is
    settled here (BLOCK -> blocked; NUDGE and HOLD -> held, as a circle's NUDGE is) and False."""
    if action == ModerationAction.ALLOW.value:
        return True
    (block_question if action == ModerationAction.BLOCK.value else hold_question)(
        session, question_id
    )
    session.commit()
    return False


def _asker_language(asker: DbUser) -> str | None:
    subtag = pipeline._primary_subtag(asker.preferred_language)
    return subtag if subtag in pipeline.SUPPORTED_LANGUAGES else None


def _run_stages(session: Session, client, question_id: uuid.UUID, satsang: SatsangSession) -> None:
    settings = get_settings()
    question = get_question(session, question_id)
    asker = session.get(DbUser, question.asker_id)

    # -- already ruled on (a resumed run): apply that verdict, never ask for a second ----------
    event = latest_question_event(session, question_id)
    if event is not None and event.actor_kind == "classifier":
        if not _apply_verdict(session, question_id, event.action):
            return
    else:
        # -- 1. transcribe (spoken only) ------------------------------------------------------
        if question.kind == "voice" and question.text is None:
            media = (
                get_media_object(session, question.media_object_id)
                if question.media_object_id
                else None
            )
            if media is None:
                _settle(session, question_id, "The recording is no longer stored.", fail_question)
                return
            try:
                audio = ai_audio_ref(
                    media,
                    mount_root=settings.AI_AUDIO_MOUNT_ROOT,
                    webm_as_ogg_opus=settings.AI_ACCEPT_WEBM_AS_OGG_OPUS,
                )
            except UnsupportedAudioFormatError as exc:
                raise PermanentJobError(str(exc)) from exc
            # The hint is what the asker DECLARED, never their stored language (what they want to
            # RECEIVE): forcing it would push a Hindi question through a Telugu decoder.
            declared = pipeline._primary_subtag(question.source_language)
            hint = LanguageCode(declared) if declared in pipeline.SUPPORTED_LANGUAGES else None
            try:
                transcribed = pipeline._ai(
                    session, client.transcribe, TranscribeRequest(audio=audio, language_hint=hint)
                )
            except AiCallError as exc:
                fallback = pipeline._asr_language_fallback(exc, hint, asker)
                if fallback is None:
                    pipeline._fail_or_retry(exc)
                logger.warning(
                    "question %s: the ASR could not place the language; retrying once with %s",
                    question_id,
                    fallback.value,
                )
                try:
                    transcribed = pipeline._ai(
                        session,
                        client.transcribe,
                        TranscribeRequest(audio=audio, language_hint=fallback),
                    )
                except AiCallError as second:
                    pipeline._fail_or_retry(second)
            transcript = transcribed.text.strip()
            if not transcript:
                _settle(
                    session, question_id, "No speech was recognised in the question.", hold_question
                )
                return
            if not save_transcript(
                session,
                question_id,
                text=transcript,
                source_language=transcribed.detected_language.value,
            ):
                return  # settled meanwhile (withdrawn, or the satsang ended)
            session.commit()
            session.refresh(question)
        if question.kind == "voice" and _hold_if_wrong_script(session, question):
            return

        # -- 2. the language it was asked in ------------------------------------------------
        source_language = question.source_language
        if question.kind == "text" and source_language is None:
            source_language = _asker_language(asker)
            if source_language is None:
                _settle(
                    session,
                    question_id,
                    "No supported language for the question or the person who asked it.",
                    hold_question,
                )
                return
            save_transcript(
                session, question_id, text=question.text, source_language=source_language
            )
            session.commit()
            session.refresh(question)
        source_text = question.text

        # -- 3. pivot ---------------------------------------------------------------------------
        if question.pivot_text_en is None:
            try:
                pivoted = pipeline._ai(
                    session,
                    client.pivot,
                    PivotRequest(text=source_text, source_language=LanguageCode(source_language)),
                )
            except AiCallError as exc:
                pipeline._fail_or_retry(exc)
            pivot_text = pivoted.pivot_text.strip()
            if not pivot_text:
                _settle(session, question_id, "The question translated to nothing.", hold_question)
                return
            if not save_pivot(session, question_id, pivot_text_en=pivot_text):
                return
            session.commit()
            session.refresh(question)

        # -- 4. moderate: the verdict is stored BEFORE it is applied -----------------------------
        try:
            decision = pipeline._ai(
                session, client.moderate, ModerationRequest(text=question.pivot_text_en)
            )
        except AiCallError as exc:
            pipeline._fail_or_retry(exc)
        notice, notice_language = None, None
        if decision.action is not ModerationAction.ALLOW and decision.nudge_text:
            notice, notice_language = pipeline._translate_notice(session, client, decision, asker)
        degraded = decision.degraded.active
        add_question_event(
            session,
            question_id,
            actor_kind="classifier",
            label=decision.label.value,
            action=decision.action.value,
            confidence=decision.confidence,
            rationale=decision.rationale,
            notice_text=notice,
            notice_language=notice_language,
            policy_version=decision.policy_version,
            model_version=decision.model_version,
            degraded=degraded,
            degraded_reason=decision.degraded.reason.value if degraded else None,
        )
        session.commit()
        if not _apply_verdict(session, question_id, decision.action.value):
            return

    # -- 5. into the speaker's language, then queued --------------------------------------
    session.refresh(question)
    _render_and_queue(session, client, question, satsang)


def _hold_if_wrong_script(session: Session, question: Question) -> bool:
    """The message pipeline's script guard, with the same setting and threshold: a transcript that
    is mostly not in its language's script goes unread, with the transcript KEPT. True when held."""
    settings = get_settings()
    if not settings.PIPELINE_SCRIPT_CHECK_ENABLED:
        return False
    language = question.source_language or ""
    share = script_share(question.text or "", language)
    if share is None or share >= settings.PIPELINE_SCRIPT_MIN_SHARE:
        return False
    _settle(
        session,
        question.id,
        f"The transcript is not written in the script of its language ({language}): only "
        f"{round(100 * share)}% of its letters are {script_name(language)}.",
        hold_question,
    )
    return True


def _render_and_queue(
    session: Session, client, question: Question, satsang: SatsangSession
) -> None:
    """D3: the speaker's language is read now and fixed on the question. The same language as the
    asker's means no render at all (the speaker reads the original); one the pipeline cannot render
    means the English pivot, and the card says it is English."""
    speaker = session.get(DbUser, satsang.speaker_user_id)
    target = pipeline._primary_subtag(speaker.preferred_language) if speaker else None
    if target not in pipeline.SUPPORTED_LANGUAGES:
        language, text = "en", question.pivot_text_en
    elif target == question.source_language:
        language, text = target, question.text
    else:
        language, text = target, None
        try:
            rendered = pipeline._ai(
                session,
                client.render,
                RenderRequest(
                    pivot_text=question.pivot_text_en, target_languages=[LanguageCode(target)]
                ),
            )
            for result in rendered.results:
                if result.language.value == target and result.text.strip():
                    text = result.text.strip()
        except AiCallError as exc:
            if exc.retryable:
                raise  # the worker backs off; the verdict is stored, so only this is repeated
            logger.warning("question %s: no rendering, showing the English: %s", question.id, exc)
        if text is None:
            language, text = "en", question.pivot_text_en
    if queue_question(session, question.id, speaker_language=language, speaker_text=text):
        session.commit()


# =====================================================================================
# A job that died
# =====================================================================================


def sweep_dead_questions(db: Session, session_id: uuid.UUID) -> int:
    """Fail the `received` questions of this satsang whose job is dead or that have waited too
    long, so an asker is not left looking at "being checked" for ever. Returns how many. Age is
    the DATABASE's clock (`created_at` is its `now()`), not this process's."""
    too_old = Question.created_at < sa.func.now() - sa.func.make_interval(
        0, 0, 0, 0, 0, STALE_AFTER_MINUTES
    )
    candidates = db.execute(
        select(Question.id, too_old).where(
            Question.session_id == session_id, Question.status == "received"
        )
    ).all()
    failed = 0
    for question_id, old in candidates:
        job = db.scalars(
            select(Job)
            .where(Job.job_type == JOB_TYPE, Job.payload["question_id"].astext == str(question_id))
            .order_by(Job.created_at.desc())
            .limit(1)
        ).first()
        if not (old or (job is not None and job.status == "dead")):
            continue
        if fail_question(db, question_id):
            add_question_event(
                db,
                question_id,
                actor_kind="system",
                label=pipeline._UNCLASSIFIED_LABEL,
                action="HOLD",
                rationale="The question's job did not finish.",
                policy_version=pipeline._SYSTEM_POLICY_VERSION,
            )
            failed += 1
    if failed:
        db.commit()
    return failed


# =====================================================================================
# Views
# =====================================================================================


def _display_name(user: DbUser | None) -> str:
    """A name, and never an id. A person with no usable name is "A listener"."""
    name = (user.name if user else "") or ""
    return name.strip() or "A listener"


def _speaker_view(db: Session, row: Question, names: dict[uuid.UUID, DbUser]) -> QuestionOut:
    status = SpeakerQuestionStatus(row.status)
    return QuestionOut(
        id=str(row.id),
        ticket=row.ticket,
        position=questions_ahead(db, row) + 1 if status is SpeakerQuestionStatus.QUEUED else None,
        status=status,
        asker_name=_display_name(names.get(row.asker_id)),
        source_language=row.source_language or row.speaker_language,
        speaker_language=row.speaker_language,
        speaker_text=row.speaker_text,
        pivot_text_en=row.pivot_text_en or row.speaker_text,
        original_audio_url=(
            f"/sessions/{row.session_id}/questions/{row.id}/audio"
            if row.kind == "voice" and row.media_object_id is not None
            else None
        ),
        asked_at=row.created_at,
        answered_at=row.answered_at,
    )


def _asker_view(db: Session, row: Question, asker: DbUser) -> QuestionAskerOut:
    status = asker_status_of(WireQuestionStatus(row.status))
    notice, notice_language = None, None
    if status in (AskerQuestionStatus.NOT_SENT, AskerQuestionStatus.FAILED):
        event = latest_question_event(db, row.id)
        if (
            event is not None
            and event.actor_kind == "classifier"
            and event.notice_text
            and event.notice_language
        ):
            notice, notice_language = event.notice_text, event.notice_language
        else:
            language = _asker_language(asker) or "en"
            table = FAILED_NOTICE if status is AskerQuestionStatus.FAILED else NOT_SENT_NOTICE
            notice, notice_language = table[language], language
    waiting = row.status in ("received", "queued")
    return QuestionAskerOut(
        id=str(row.id),
        status=status,
        asked_at=row.created_at,
        questions_ahead=questions_ahead(db, row) if waiting else None,
        notice_text=notice,
        notice_language=notice_language,
    )


def _users(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, DbUser]:
    if not ids:
        return {}
    return {u.id: u for u in db.scalars(select(DbUser).where(DbUser.id.in_(ids)))}


# =====================================================================================
# Routes
# =====================================================================================


def _caller(user: User, db: Session) -> DbUser:
    try:
        row = db.get(DbUser, uuid.UUID(user.id))
    except ValueError:
        row = None
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    return row


def _own_session_or_404(db: Session, session_id: str, caller: DbUser) -> SatsangSession:
    """The satsang's speaker, a moderator or an admin: anyone else gets the 404 a missing one gets."""
    row = _row_or_none(db, session_id)
    if row is None or not (row.speaker_user_id == caller.id or caller.role in _PRIVILEGED):
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION)
    return row


def _speaker_may_see(question: Question) -> bool:
    """The same rule as `list_for_speaker`: cleared, answered, or left unanswered AFTER being
    cleared. Never held, blocked, failed, withdrawn, received."""
    if question.status in ("queued", "answered"):
        return True
    return question.status == "unanswered" and question.queued_at is not None


def _shown_to_speaker(db: Session, row: SatsangSession, question_id: str) -> Question:
    try:
        question = get_question(db, uuid.UUID(question_id))
    except ValueError:
        question = None
    if question is None or question.session_id != row.id or not _speaker_may_see(question):
        raise HTTPException(status_code=404, detail=_NOT_FOUND_QUESTION)
    return question


@router.post("/{session_id}/questions", response_model=QuestionAskerOut, status_code=201)
def ask_question(
    session_id: str,
    body: QuestionCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuestionAskerOut:
    asker = _caller(user, db)
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION) from None
    # FOR SHARE: ending the satsang updates this row, so an ask and an end are ordered by the
    # database. An ask that wins is swept to `unanswered` by the end; one that loses sees it over.
    satsang = db.execute(
        select(SatsangSession).where(SatsangSession.id == sid).with_for_update(read=True)
    ).scalar_one_or_none()
    if satsang is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION)
    if satsang.status != "live":
        why = (
            "this satsang is not yet live"
            if satsang.status == "scheduled"
            else "this satsang is over"
        )
        raise HTTPException(status_code=409, detail=why)

    media_object_id = None
    kind, text = "text", body.text
    if body.media_ref is not None:
        media = resolve_owned_media_object(db, uri=body.media_ref.uri, author_id=asker.id)
        if media is None or media.size_bytes > MAX_QUESTION_AUDIO_BYTES:
            # One answer for "not yours", "not there" and "too big": which it was is not the
            # caller's to learn about someone else's id.
            raise HTTPException(
                status_code=422,
                detail="media_ref does not refer to a recording of yours that is short enough",
            )
        kind, text, media_object_id = "voice", None, media.id
    source_language = pipeline._primary_subtag(body.source_lang)
    if source_language is not None and source_language not in pipeline.SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=422,
            detail=f"language {source_language!r} is not one of {sorted(pipeline.SUPPORTED_LANGUAGES)}",
        )

    if count_asked(db, sid, asker.id) >= MAX_QUESTIONS_PER_ASKER:
        raise HTTPException(
            status_code=409, detail="the limit of questions for one satsang is reached"
        )
    if count_open(db, sid) >= MAX_OPEN_QUESTIONS:
        raise HTTPException(status_code=409, detail="the speaker has too many questions waiting")
    try:
        question = create_question(
            db,
            session_id=sid,
            asker_id=asker.id,
            kind=kind,
            text=text,
            media_object_id=media_object_id,
            source_language=source_language,
        )
    except QuestionAlreadyOpen:
        db.rollback()
        raise HTTPException(status_code=409, detail="you already have an open question") from None
    start_question_job(db, question)
    db.commit()
    return _asker_view(db, question, asker)


@router.get("/{session_id}/questions/mine", response_model=QuestionAskerList)
def my_questions(
    session_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> QuestionAskerList:
    asker = _caller(user, db)
    row = _row_or_none(db, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION)
    sweep_dead_questions(db, row.id)
    items = [_asker_view(db, q, asker) for q in list_for_asker(db, row.id, asker.id)]
    return QuestionAskerList(items=items)


@router.get("/{session_id}/questions", response_model=QuestionList)
def question_queue(
    session_id: str,
    since: int = 0,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> QuestionList:
    row = _own_session_or_404(db, session_id, caller)
    sweep_dead_questions(db, row.id)
    shown = list_for_speaker(db, row.id, after_ticket=since)
    askers = _users(db, {q.asker_id for q in shown})
    return QuestionList(
        session_status=SatsangStatus(row.status),
        items=[_speaker_view(db, q, askers) for q in shown],
    )


@router.post("/{session_id}/questions/{question_id}/answered", response_model=QuestionOut)
def mark_answered(
    session_id: str,
    question_id: str,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> QuestionOut:
    """ "Done": `queued` -> `answered`. Pressing it again returns the same answer unchanged."""
    row = _own_session_or_404(db, session_id, caller)
    question = _shown_to_speaker(db, row, question_id)
    if question.status != "answered":
        if not answer_question(db, question.id):
            db.rollback()
            db.refresh(question)
            if question.status != "answered":  # it was left unanswered by the end, or moved on
                raise HTTPException(
                    status_code=409, detail=f"a {question.status} question cannot be answered"
                )
        else:
            db.commit()
        db.refresh(question)
    return _speaker_view(db, question, _users(db, {question.asker_id}))


@router.get("/{session_id}/questions/{question_id}/audio")
def question_audio(
    session_id: str,
    question_id: str,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> Response:
    """The asker's own voice, for the speaker (and moderators) only, and only for a question the
    speaker may be shown at all: the audio of a held question is as unreadable as its text."""
    row = _own_session_or_404(db, session_id, caller)
    question = _shown_to_speaker(db, row, question_id)
    media = db.get(MediaObject, question.media_object_id) if question.media_object_id else None
    data = get_media_storage().get(str(media.id)) if media is not None else None
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_QUESTION)
    return Response(content=data, media_type=_CONTENT_TYPE_BY_FORMAT[AudioFormat(media.format)])


@router.post("/{session_id}/questions/{question_id}/withdraw", response_model=QuestionAskerOut)
def withdraw(
    session_id: str,
    question_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuestionAskerOut:
    asker = _caller(user, db)
    try:
        question = get_question(db, uuid.UUID(question_id))
    except ValueError:
        question = None
    if question is None or question.asker_id != asker.id or str(question.session_id) != session_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_QUESTION)
    if not withdraw_question(db, question.id):
        db.rollback()
        db.refresh(question)
        shown = asker_status_of(WireQuestionStatus(question.status)).value
        raise HTTPException(status_code=409, detail=f"a {shown} question cannot be withdrawn")
    db.commit()
    db.refresh(question)
    return _asker_view(db, question, asker)
