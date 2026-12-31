"""The `event_render` job: the reminder's Telugu and Hindi words and voice (app/db/events.py).

The shape of `render_missing` in app/thoughts.py (M4's file, not edited or imported):

- one render call for every spoken language still missing; English is the source text, with no audio;
- the transaction ENDS before the slow call (Postgres kills an idle one), then the event is locked
  again and re-checked;
- the job carries `text_version`: if the sentence was edited meanwhile, the result is thrown away
  (the edit enqueued its own job);
- whatever came back is kept, and the job raises while something is missing, so the queue retries;
- a render service that is down changes nothing: the event exists and the admin sees what is missing.
"""

from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

from contracts.ai.language import LanguageCode
from contracts.ai.render import RenderRequest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_client import AiCallError, AiClient
from app.config import get_settings
from app.db import events as store
from app.db.models import Job
from app.db.repository import enqueue_job
from app.jobs import PermanentJobError
from app.pipeline import _rendering_audio

logger = logging.getLogger(__name__)

RENDER_JOB = "event_render"


def _ai_client() -> AiClient:
    return AiClient.from_settings(get_settings())


def enqueue_render(db: Session, event: store.Event) -> None:
    """Ask for this sentence's voices. The caller commits."""
    enqueue_job(
        db,
        job_type=RENDER_JOB,
        payload={"event_id": str(event.id), "text_version": event.text_version},
    )


def render_pending(db: Session, event: store.Event) -> bool:
    """Whether this sentence's voices are still being made: its job is queued (perhaps waiting to
    be retried) or running."""
    job = db.scalar(
        select(Job.id)
        .where(
            Job.job_type == RENDER_JOB,
            Job.status.in_(("queued", "running")),
            Job.payload["event_id"].as_string() == str(event.id),
            Job.payload["text_version"].as_integer() == event.text_version,
        )
        .limit(1)
    )
    return job is not None


def _current(event: store.Event | None, version: int) -> bool:
    return event is not None and event.text_version == version and event.status != "cancelled"


def render_missing(db: Session, event_id: uuid.UUID, text_version: int) -> list[str]:
    """Render what is missing and COMMIT it. Returns the languages still incomplete (none for a job
    that no longer applies)."""
    event = store.get_event(db, event_id)
    if not _current(event, text_version):
        db.commit()
        return []
    wanted = store.missing_audio(db, event_id)
    if not wanted:
        db.commit()
        return []
    text, author = event.reminder_text, SimpleNamespace(author_id=event.created_by)
    db.commit()

    client = _ai_client()
    try:
        response = client.render(
            RenderRequest(pivot_text=text, target_languages=[LanguageCode(c) for c in wanted])
        )
    except AiCallError as exc:
        logger.warning("event %s: render unavailable: %s", event_id, exc)
        return wanted
    finally:
        client.close()

    # Locked, so an edit made while the render ran is seen and two workers do not write at once.
    event = store.get_event(db, event_id, lock=True)
    if not _current(event, text_version):
        db.commit()
        return []
    rows = store.texts(db, event_id)
    for result in response.results:
        language, body = result.language.value, result.text.strip()
        if language not in wanted or not body:
            continue
        audio_id, reason = _rendering_audio(db, author, result)
        row = rows[language]
        row.text, row.audio_media_object_id, row.degraded_reason = body, audio_id, reason
    db.commit()
    return store.missing_audio(db, event_id)


def handle_event_render(session: Session, payload: dict) -> None:
    try:
        event_id = uuid.UUID(str(payload["event_id"]))
        version = int(payload["text_version"])
    except (KeyError, ValueError, TypeError) as exc:
        raise PermanentJobError(f"the job needs event_id and text_version: {payload!r}") from exc
    if still := render_missing(session, event_id, version):
        raise RuntimeError(f"event {event_id}: not fully rendered: {', '.join(still)}")
