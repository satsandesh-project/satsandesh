"""The two background jobs of the Pranam Wall (decisions 72 to 74, OPEN_QUESTIONS.md).

**process_pranam** runs transcribe -> pivot -> moderate (app/voice_stages.py, shared with the satsang
questions), storing each result before the next, so a restart repeats nothing. Whatever it finds, the
pranam ends `waiting` for a person: the classifier advises and never decides. It renders nothing,
which would spend speech synthesis on a voice nobody has approved.

**It gives way.** One worker runs every job in order, and one spoken check took 5 to 13 seconds in
the Week 11 gate. So a pranam that starts while a voice message or a satsang question is due puts
itself back for 5 seconds later, as a NEW job (no attempt is used up), for at most 30 minutes.

**render_pranam_words** runs only after a moderator approved "voice and words". It keeps the words
and drops the audio: the wall plays the person's own voice.

A service that is down is retried by the worker. A job that dies for good is noticed when a list is
read (`sweep_dead_pranams`), because app/jobs.py has no hook for it.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from contracts.ai.language import LanguageCode
from contracts.ai.moderation import ModerationDecision
from contracts.ai.render import RenderRequest
from sqlalchemy.orm import Session

from app import pipeline, satsang_questions, voice_stages
from app.ai_client import AiCallError, AiClient
from app.db import pranams as store
from app.db.models import Job
from app.db.models import User as DbUser
from app.db.pranams import Pranam
from app.db.repository import enqueue_job, get_media_object
from app.jobs import PermanentJobError

logger = logging.getLogger(__name__)

JOB_TYPE = "process_pranam"
WORDS_JOB_TYPE = "render_pranam_words"
# What a person is waiting on right now. A pranam waits for a moderator either way.
_SPOKEN_JOBS = (pipeline.JOB_TYPE, satsang_questions.JOB_TYPE)
GIVE_WAY_SECONDS = 5
GIVE_WAY_FOR_MINUTES = 30
# Longer than it may give way for, so one still standing aside is not taken for lost.
STALE_AFTER_MINUTES = 60
_WORD_LANGUAGES = ("te", "hi")
_NOT_CHECKED = "It was not checked by the computer: the job did not finish."


class _Gone(Exception):
    """Withdrawn, or deleted with its author's account (app/erasure.py), while an AI service was
    working: nothing more is asked or written for it."""


def queue_check(db: Session, pranam_id: uuid.UUID) -> None:
    """In the caller's transaction, so a pranam is never saved without its job."""
    enqueue_job(db, job_type=JOB_TYPE, payload={"pranam_id": str(pranam_id)})


def queue_words(db: Session, pranam_id: uuid.UUID) -> None:
    """In the approval's transaction. Only an approval with words needs it."""
    enqueue_job(db, job_type=WORDS_JOB_TYPE, payload={"pranam_id": str(pranam_id)})


def _older_than(db: Session, pranam_id: uuid.UUID, minutes: int) -> bool:
    """By the database's clock, which wrote `created_at`."""
    limit = sa.func.now() - sa.func.make_interval(0, 0, 0, 0, 0, minutes)
    return db.scalar(sa.select(Pranam.created_at < limit).where(Pranam.id == pranam_id))


def _give_way(db: Session, pranam_id: uuid.UUID, payload: dict) -> bool:
    if _older_than(db, pranam_id, GIVE_WAY_FOR_MINUTES):
        return False
    now = datetime.now(UTC)  # the clock the worker claims by
    due = db.scalar(
        sa.select(Job.id)
        .where(Job.job_type.in_(_SPOKEN_JOBS), Job.status == "queued", Job.next_attempt_at <= now)
        .limit(1)
    )
    if due is None:
        return False
    enqueue_job(
        db,
        job_type=JOB_TYPE,
        payload=payload,
        next_attempt_at=now + timedelta(seconds=GIVE_WAY_SECONDS),
    )
    db.commit()
    return True


def handle_process_pranam(session: Session, payload: dict) -> None:
    """The job's handler. Idempotent and resumable."""
    pranam = store.get_pranam(session, uuid.UUID(payload["pranam_id"]))
    if pranam is None or pranam.status != "received":
        return  # gone, withdrawn, or already with a person
    pranam_id = pranam.id
    if _give_way(session, pranam_id, payload):
        return
    client = pipeline._ai_client()
    try:
        found = _check(session, client, pranam_id)
    except _Gone:
        session.rollback()
        return
    except PermanentJobError as exc:
        # No retry can help, and a person can still listen.
        session.rollback()
        found = f"The computer could not check it. {exc}"
    finally:
        client.close()
    # False: withdrawn while the computer was listening. Nothing is written for it.
    if store.finish_checking(session, pranam_id):
        if isinstance(found, str):
            store.add_note(session, pranam_id, found)
        else:
            _add_advice(session, pranam_id, found)
    session.commit()


def _add_advice(session: Session, pranam_id: uuid.UUID, decision: ModerationDecision) -> None:
    store.add_advice(
        session,
        pranam_id,
        label=decision.label.value,
        action=decision.action.value,
        confidence=decision.confidence,
        rationale=decision.rationale,
        policy_version=decision.policy_version,
        model_version=decision.model_version,
        degraded=decision.degraded.active,
        degraded_reason=decision.degraded.reason.value if decision.degraded.active else None,
    )


def _being_checked(session: Session, pranam_id: uuid.UUID) -> Pranam:
    """The pranam as it is now, or `_Gone` if it is not being checked any more."""
    pranam = session.scalar(
        sa.select(Pranam)
        .where(Pranam.id == pranam_id, Pranam.status == "received")
        .execution_options(populate_existing=True)
    )
    if pranam is None:
        raise _Gone
    return pranam


def _check(session: Session, client: AiClient, pranam_id: uuid.UUID) -> str | ModerationDecision:
    """The stages. Returns the classifier's advice, or why it could not be checked; the caller
    writes either one together with the move to `waiting`."""
    pranam = _being_checked(session, pranam_id)
    if pranam.transcript is None:
        media = (
            get_media_object(session, pranam.media_object_id) if pranam.media_object_id else None
        )
        if media is None:
            return "The recording is no longer there."
        heard = voice_stages.transcribe(
            session,
            client,
            media,
            declared_language=pranam.source_language,
            speaker=session.get(DbUser, pranam.author_id),
            subject=f"pranam {pranam_id}",
        )
        if not heard.text.strip():
            return "No speech was heard."
        store.save_transcript(
            session,
            pranam_id,
            transcript=heard.text.strip(),
            source_language=heard.detected_language.value,
        )
        session.commit()
        pranam = _being_checked(session, pranam_id)

    wrong = voice_stages.wrong_script_reason(pranam.transcript, pranam.source_language or "")
    if wrong is not None:
        return wrong

    if pranam.pivot_text_en is None:
        if pranam.source_language not in pipeline.SUPPORTED_LANGUAGES:
            return "Its language is not one the computer can translate."
        english = voice_stages.pivot(session, client, pranam.transcript, pranam.source_language)
        if not english:
            return "What was heard translated to nothing."
        store.save_pivot(session, pranam_id, pivot_text_en=english)
        session.commit()
        pranam = _being_checked(session, pranam_id)

    return voice_stages.moderate(session, client, pranam.pivot_text_en)


def handle_render_pranam_words(session: Session, payload: dict) -> None:
    """The author's language from the transcript and English from the pivot are stored first, so a
    render that fails still leaves a tile something to show."""
    pranam = store.get_pranam(session, uuid.UUID(payload["pranam_id"]))
    if pranam is None or not store.hold_shown_with_words(session, pranam.id):
        return
    pranam_id, source, english = pranam.id, pranam.source_language, pranam.pivot_text_en
    if pranam.transcript and source:
        store.save_word(session, pranam_id, source, pranam.transcript)
    if english and source != "en":
        store.save_word(session, pranam_id, "en", english)
    session.commit()
    if not english:
        return

    have = store.words_of(session, pranam_id)
    missing = [language for language in _WORD_LANGUAGES if language not in have]
    if not missing:
        return
    client = pipeline._ai_client()
    try:
        rendered = pipeline._ai(
            session,
            client.render,
            RenderRequest(
                pivot_text=english,
                target_languages=[LanguageCode(language) for language in missing],
            ),
        )
    except AiCallError as exc:
        pipeline._fail_or_retry(exc)
    finally:
        client.close()
    if not store.hold_shown_with_words(session, pranam_id):
        return  # taken down, withdrawn or erased while it was being translated
    for result in rendered.results:
        # The audio is left where the render service wrote it: the wall plays the real voice.
        if result.language.value in missing and result.text.strip():
            store.save_word(session, pranam_id, result.language.value, result.text.strip())
    session.commit()


def sweep_dead_pranams(db: Session) -> int:
    """Send to a person, marked not checked, every `received` pranam whose job is dead or that has
    waited too long. Returns how many. Two queries when there is nothing to move."""
    limit = sa.func.now() - sa.func.make_interval(0, 0, 0, 0, 0, STALE_AFTER_MINUTES)
    waiting = db.execute(
        sa.select(Pranam.id, Pranam.created_at < limit).where(Pranam.status == "received")
    ).all()
    if not waiting:
        return 0
    of_pranam = Job.payload["pranam_id"].astext
    latest = dict(
        db.execute(
            sa.select(of_pranam, Job.status)
            .where(Job.job_type == JOB_TYPE, of_pranam.in_([str(row_id) for row_id, _ in waiting]))
            .order_by(Job.created_at)  # the last one wins
        ).all()
    )
    moved = 0
    for pranam_id, too_old in waiting:
        if not (too_old or latest.get(str(pranam_id)) == "dead"):
            continue
        if store.finish_checking(db, pranam_id):
            store.add_note(db, pranam_id, _NOT_CHECKED)
            moved += 1
    if moved:
        db.commit()
    return moved
