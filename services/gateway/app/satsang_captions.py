"""The speaker's translated cards: the routes and the `render_caption` job.

Shapes: contracts/chat/satsang.py (PR #253). Storage: app/db/satsang_captions.py (PR #256). Decisions:
OPEN_QUESTIONS.md, "the speaker's translated cards" (W12-0), W12-1 to W12-9.

**The job** is the pivot (when the card is not English) and then one render call per target language.
Each language is its own call and is committed as it finishes, so one slow or failed language never
blocks the others, and a language that is already made is never made again: `finish_rendering` is a
guarded UPDATE and `pending_languages` is what a restarted job renders. It calls the pipeline's own
helpers (`pipeline._ai`, `_rendering_audio`) and does not change `app/pipeline.py`.

- **A retryable failure** (a service that is down or loading) raises after the other languages were
  tried, so the worker backs off and runs the job again for what is left.
- **A failure that will never work** settles that language with the card's own words and the reason
  `render_down`, so the card still goes out (W12-3).
- **Render never answers.** `app/jobs.py` has no dead-letter hook to register (and is not mine), so the
  views do it: a card whose language is still pending `DEGRADE_AFTER_S` after it was made is READ as
  degraded, with no write. If the translation arrives later, it simply replaces the degraded reading.
  The cost is that nothing in the database says "this language was given up on"; the benefit is that a
  poll never writes.

**The poll writes nothing.** `GET .../captions/current` is one short read (the gateway stalls above 15
requests at once, OPEN_QUESTIONS W12-5): it finds the card that is shown and has not run out of its
lifetime, in the language asked for, and answers 304 to its ETag when nothing a listener should redraw
has changed. An expired card is not cleared by a poll; the next show, clear or end does that.

**Who may do what.** Posting, listing, showing and clearing need a SIGNED token and the satsang's
speaker or an admin (not a moderator): anyone else is 403, an unknown satsang 404 (W12-1). Reading the
current card and its audio need only the elder app's identity (it has no signed token, OPEN_QUESTIONS
#32). No user id is ever returned.

Limits are module constants, as the questions' are, because app/config.py is not in this feature's
files. They are judgment for a pilot, not measurements (W12-9).

The Hindi and Telugu in the views come from the render service; nothing here is written by hand.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import sqlalchemy as sa
from contracts.ai.language import LanguageCode
from contracts.ai.pivot import PivotRequest
from contracts.ai.render import RenderRequest
from contracts.chat.common import AudioFormat
from contracts.chat.satsang import (
    CaptionCardCreate,
    CaptionCardOut,
    CaptionCardPosterList,
    CaptionCardPosterOut,
    CaptionCardStatus,
    CaptionCurrentOut,
    CaptionRenderingOut,
    CaptionRenderingStatus,
    SatsangStatus,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import pipeline
from app.ai_client import AiCallError
from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.db.repository import enqueue_job
from app.db.satsang import SatsangSession
from app.db.satsang_captions import (
    CaptionCard,
    CaptionRendering,
    clear_card,
    count_waiting,
    create_card,
    current_card,
    finish_rendering,
    get_card,
    last_created_at,
    last_shown_at,
    list_cards,
    mark_ready_if_settled,
    pending_languages,
    renderings_of,
    save_pivot,
    show_card,
)
from app.media import _CONTENT_TYPE_BY_FORMAT
from app.media_storage import get_media_storage
from app.models import User
from app.satsang import _row_or_none, _signed_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions", tags=["satsang-captions"])

JOB_TYPE = "render_caption"

# W12-6, W12-7, W12-9. Judgment for a pilot, not measured; the stream's delay is a prediction until
# REHEARSAL step 9 (#175) measures it on a phone. Module constants and not settings because
# app/config.py is not in this feature's files; a deployment that needs other numbers changes them here.
CARD_DELAY_S = 15
CARD_LIFETIME_S = 120
SHOW_INTERVAL_S = 10
CREATE_INTERVAL_S = 5
MAX_WAITING_CARDS = 20
# Three times the longest card's measured two-language render (about 8 s, W12-0), and a listener's
# 15 s hold-back is over before it: a language still pending this long after the card was made is read
# as degraded (the card stays in the speaker's language) until the translation arrives.
DEGRADE_AFTER_S = 45

#: The languages the pipeline renders into. English is the pivot, never rendered (its render is a
#: pass-through), and the card's own language is shown as typed.
RENDERABLE = ("hi", "te")

_NOT_FOUND_SESSION = "Session not found"
_NOT_FOUND_CARD = "Card not found"


def _now() -> datetime:
    return datetime.now(UTC)


# =====================================================================================
# The job
# =====================================================================================


def start_card_job(db: Session, card: CaptionCard) -> None:
    """Enqueue the card's job in the caller's transaction, so there is no moment in which a card
    exists without its job. The caller commits."""
    enqueue_job(
        db,
        job_type=JOB_TYPE,
        payload={"card_id": str(card.id)},
        max_attempts=get_settings().JOB_MAX_ATTEMPTS,
    )


def handle_render_card(session: Session, payload: dict) -> None:
    """The job's handler, registered in app/main.py. Idempotent and resumable."""
    card = get_card(session, uuid.UUID(payload["card_id"]))
    if card is None or card.status == "cleared":
        return  # gone, or taken down: nothing is spent on a card nobody will read
    client = pipeline._ai_client()
    try:
        _run_stages(session, client, card.id)
    finally:
        client.close()


def _hold(session: Session, card_id: uuid.UUID) -> CaptionCard | None:
    """The card, locked until the next commit, or None if it was deleted while the AI services were
    working: its author's account was erased (app/erasure.py). An erasure waits for the lock, so what
    is written under it is deleted too, and nothing is written after one."""
    return session.scalar(
        sa.select(CaptionCard)
        .where(CaptionCard.id == card_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _force_ready(session: Session, card_id: uuid.UUID) -> None:
    """A card whose pivot can never be made is still a card: it goes out as typed."""
    session.execute(
        sa.update(CaptionCard)
        .where(CaptionCard.id == card_id, CaptionCard.status == "preparing")
        .values(status="ready")
    )


def _settle_unmade(session: Session, card: CaptionCard, language: str) -> None:
    """This language will never be made: it carries the card's own words and says why."""
    finish_rendering(
        session,
        card.id,
        language,
        text=card.text,
        translated=False,
        degraded_reason="render_down",
    )


def _run_stages(session: Session, client, card_id: uuid.UUID) -> None:
    card = get_card(session, card_id)

    # -- the English: for every card the pipeline reads that is not already English ------------
    if card.translatable and card.source_language != "en" and card.pivot_text_en is None:
        try:
            pivot = pipeline._ai(
                session,
                client.pivot,
                PivotRequest(text=card.text, source_language=LanguageCode(card.source_language)),
            )
        except AiCallError as exc:
            if exc.retryable:
                raise  # the worker backs off; nothing is rendered without the English
            logger.warning("card %s: no English, it goes out as typed: %s", card_id, exc)
            card = _hold(session, card_id)
            if card is None:
                return
            for language in pending_languages(session, card.id):
                _settle_unmade(session, card, language)
            _force_ready(session, card.id)
            session.commit()
            return
        if _hold(session, card_id) is None:
            return
        save_pivot(session, card_id, pivot.pivot_text)
        session.commit()
        card = _hold(session, card_id)
        if card is None:
            return

    # -- one language at a time, each saved as it finishes ---------------------------------------
    source = card.pivot_text_en or card.text
    retry: AiCallError | None = None
    for language in pending_languages(session, card_id):
        try:
            response = pipeline._ai(
                session,
                client.render,
                RenderRequest(pivot_text=source, target_languages=[LanguageCode(language)]),
            )
        except AiCallError as exc:
            if exc.retryable:
                retry = retry or exc
                continue  # the others are still tried; this one is run again
            logger.warning("card %s: %s cannot be made: %s", card_id, language, exc)
            card = _hold(session, card_id)
            if card is None:
                return
            _settle_unmade(session, card, language)
            session.commit()
            continue
        result = next(
            (r for r in response.results if r.language.value == language and r.text.strip()), None
        )
        card = _hold(session, card_id)
        if card is None:
            return
        if result is None:
            _settle_unmade(session, card, language)
        else:
            audio_id, reason = pipeline._rendering_audio(
                session, SimpleNamespace(author_id=card.author_id), result
            )
            finish_rendering(
                session,
                card.id,
                language,
                text=result.text.strip(),
                translated=True,
                audio_media_object_id=audio_id,
                degraded_reason=reason,
                model_version_translate=result.model_version_translate,
                model_version_tts=result.model_version_tts,
            )
        session.commit()  # this language is now readable
    mark_ready_if_settled(session, card_id)
    session.commit()
    if retry is not None:
        raise retry


# =====================================================================================
# Views
# =====================================================================================


def _stale(card: CaptionCard, now: datetime) -> bool:
    return (now - card.created_at).total_seconds() >= DEGRADE_AFTER_S


def _effective_status(card: CaptionCard, now: datetime) -> CaptionCardStatus:
    """A card still `preparing` once its languages would be read as degraded is READY to show."""
    if card.status == "preparing" and _stale(card, now):
        return CaptionCardStatus.READY
    return CaptionCardStatus(card.status)


def _poster_view(
    card: CaptionCard, rows: list[CaptionRendering], now: datetime
) -> CaptionCardPosterOut:
    renderings = []
    for row in rows:
        if row.status == "pending" and not _stale(card, now):
            renderings.append(
                CaptionRenderingOut(language=row.language, status=CaptionRenderingStatus.PENDING)
            )
        elif row.status == "pending" or not row.translated:  # given up on, or made degraded
            renderings.append(
                CaptionRenderingOut(
                    language=row.language,
                    status=CaptionRenderingStatus.DONE,
                    text=card.text,
                    degraded=True,
                )
            )
        else:
            renderings.append(
                CaptionRenderingOut(
                    language=row.language,
                    status=CaptionRenderingStatus.DONE,
                    text=row.text,
                    degraded=False,
                    has_audio=row.audio_media_object_id is not None,
                )
            )
    return CaptionCardPosterOut(
        id=str(card.id),
        status=_effective_status(card, now),
        text=card.text,
        source_language=card.source_language,
        translatable=card.translatable,
        pivot_text_en=card.pivot_text_en,
        renderings=renderings,
        created_at=card.created_at,
        shown_at=card.shown_at,
        visible_at=card.visible_at,
        expires_at=card.expires_at,
        cleared_at=card.cleared_at,
    )


def _seconds_until(moment: datetime, now: datetime) -> int:
    seconds = (moment - now).total_seconds()
    return max(0, int(seconds) + (1 if seconds % 1 else 0))


def _listener_view(
    card: CaptionCard, rows: dict[str, CaptionRendering], lang: str, now: datetime
) -> CaptionCardOut:
    """The card in the language this listener reads, and honestly in another when that one is not
    ready, is down, or cannot be made (W12-3)."""
    source = card.source_language
    stale = _stale(card, now)
    # A card the speaker took down, or replaced, is still on this listener's screen until the moment
    # the take-down reaches the stream: its end is `cleared_at`, never later than its lifetime.
    ends = card.expires_at if card.cleared_at is None else min(card.expires_at, card.cleared_at)
    base = {
        "id": str(card.id),
        "posted_at": card.shown_at,
        "visible_in_s": _seconds_until(card.visible_at, now),
        "expires_in_s": _seconds_until(ends, now),
    }
    original = {"text": card.text, "language": source, "in_your_language": False}
    waiting = {"translation_pending": not stale, "degraded": stale}

    if lang == source:
        return CaptionCardOut(**base, text=card.text, language=source, in_your_language=True)
    if not card.translatable:
        return CaptionCardOut(**base, **original)
    if lang == "en":
        if card.pivot_text_en:
            return CaptionCardOut(
                **base, text=card.pivot_text_en, language="en", in_your_language=True
            )
        return CaptionCardOut(**base, **original, **waiting)
    row = rows.get(lang)
    if row is None:
        return CaptionCardOut(**base, **original)
    if row.status == "pending":
        return CaptionCardOut(**base, **original, **waiting)
    if not row.translated:
        return CaptionCardOut(**base, **original, degraded=True)
    return CaptionCardOut(
        **base,
        text=row.text,
        language=lang,
        in_your_language=True,
        audio_url=(
            f"/sessions/{card.session_id}/captions/{card.id}/audio/{lang}"
            if row.audio_media_object_id is not None
            else None
        ),
    )


# =====================================================================================
# Routes
# =====================================================================================


def _poster_or_http(db: Session, session_id: str, caller: DbUser) -> SatsangSession:
    """The satsang's speaker or an admin (not a moderator, W12-1). An unknown satsang is a 404,
    anyone else a 403."""
    row = _row_or_none(db, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION)
    if not (caller.role == "admin" or row.speaker_user_id == caller.id):
        raise HTTPException(status_code=403, detail="Insufficient role")
    return row


def _card_of(db: Session, row: SatsangSession, card_id: str) -> CaptionCard:
    try:
        card = get_card(db, uuid.UUID(card_id))
    except ValueError:
        card = None
    if card is None or card.session_id != row.id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_CARD)
    return card


def _view(db: Session, card: CaptionCard, now: datetime) -> CaptionCardPosterOut:
    return _poster_view(card, renderings_of(db, card.id), now)


@router.post("/{session_id}/captions", response_model=CaptionCardPosterOut, status_code=201)
def make_card(
    session_id: str,
    body: CaptionCardCreate,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> CaptionCardPosterOut:
    """Prepared while the satsang is scheduled or live; nothing once it is over (W12-1)."""
    row = _poster_or_http(db, session_id, caller)
    if row.status in ("ended", "cancelled"):
        raise HTTPException(status_code=409, detail="this satsang is over")
    now = _now()
    last = last_created_at(db, row.id, caller.id)
    if last is not None and (now - last).total_seconds() < CREATE_INTERVAL_S:
        raise HTTPException(status_code=429, detail="a card was made a moment ago")
    if count_waiting(db, row.id) >= MAX_WAITING_CARDS:
        raise HTTPException(status_code=409, detail="too many cards are waiting")
    speaker = db.get(DbUser, row.speaker_user_id)
    spoken = pipeline._primary_subtag(speaker.preferred_language) if speaker else None
    source = body.source_language or (spoken if spoken in pipeline.SUPPORTED_LANGUAGES else "en")
    translatable = source in pipeline.SUPPORTED_LANGUAGES
    languages = [lang for lang in RENDERABLE if lang != source] if translatable else []
    card = create_card(
        db,
        session_id=row.id,
        author_id=caller.id,
        text=body.text,
        source_language=source,
        languages=languages,
        translatable=translatable,
        created_at=now,
    )
    if translatable:
        start_card_job(db, card)
    mark_ready_if_settled(db, card.id)  # a card with nothing to make is ready at once
    db.commit()
    db.refresh(card)
    return _view(db, card, now)


@router.get("/{session_id}/captions", response_model=CaptionCardPosterList)
def list_my_cards(
    session_id: str,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> CaptionCardPosterList:
    row = _poster_or_http(db, session_id, caller)
    now = _now()
    return CaptionCardPosterList(
        session_status=SatsangStatus(row.status),
        items=[_view(db, card, now) for card in list_cards(db, row.id)],
    )


@router.post("/{session_id}/captions/{card_id}/show", response_model=CaptionCardPosterOut)
def show(
    session_id: str,
    card_id: str,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> CaptionCardPosterOut:
    """Only while the satsang is live. The card that was up comes down. Visible to listeners after the
    stream's delay, and up for its lifetime from then (W12-6, W12-7)."""
    row = _poster_or_http(db, session_id, caller)
    card = _card_of(db, row, card_id)
    if row.status != "live":
        raise HTTPException(
            status_code=409,
            detail="this satsang is not yet live"
            if row.status == "scheduled"
            else "this satsang is over",
        )
    now = _now()
    if card.status == "cleared":
        raise HTTPException(status_code=409, detail="a cleared card cannot be shown again")
    if card.status != "shown":
        last = last_shown_at(db, row.id)
        if last is not None and (now - last).total_seconds() < SHOW_INTERVAL_S:
            raise HTTPException(status_code=429, detail="a card was shown a moment ago")
        try:
            show_card(db, card.id, now=now, delay_s=CARD_DELAY_S, lifetime_s=CARD_LIFETIME_S)
            db.commit()
        except IntegrityError as exc:
            # Two presses at the same moment both pass the checks above; the database lets only one
            # card be up.
            db.rollback()
            if "uq_caption_cards_one_shown" not in str(exc.orig):
                raise
            raise HTTPException(
                status_code=409, detail="another card was shown at the same moment"
            ) from None
        db.refresh(card)
    return _view(db, card, now)


@router.post("/{session_id}/captions/{card_id}/clear", response_model=CaptionCardPosterOut)
def clear(
    session_id: str,
    card_id: str,
    caller: DbUser = Depends(_signed_user),
    db: Session = Depends(get_db),
) -> CaptionCardPosterOut:
    """Takes a card down at once, or discards one that was never shown. Repeating it changes nothing."""
    row = _poster_or_http(db, session_id, caller)
    card = _card_of(db, row, card_id)
    now = _now()
    if clear_card(db, card.id, now=now, delay_s=CARD_DELAY_S):
        db.commit()
        db.refresh(card)
    return _view(db, card, now)


def _caller_language(db: Session, user: User) -> str:
    try:
        row = db.get(DbUser, uuid.UUID(user.id))
    except ValueError:
        row = None
    language = pipeline._primary_subtag(row.preferred_language) if row else None
    return language or "en"


@router.get("/{session_id}/captions/current", response_model=CaptionCurrentOut)
def current(
    session_id: str,
    response: Response,
    lang: str | None = None,
    if_none_match: str | None = Header(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CaptionCurrentOut | Response:
    """What a listener's poll gets (W12-5): the current card in their language, or none. One short
    read, no write, no call out. The ETag changes when what a listener should show changes (the
    countdown fields do not count: a poll that finds nothing new is a 304 and the page keeps counting)."""
    row = _row_or_none(db, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION)
    language = (lang or "").strip().lower()
    if not (2 <= len(language) <= 3 and language.isalpha()):
        language = _caller_language(db, user)
    now = _now()
    card = current_card(db, row.id, now=now) if row.status == "live" else None
    view = None
    if card is not None:
        rows = {r.language: r for r in renderings_of(db, card.id)}
        view = _listener_view(card, rows, language, now)
    phase = "none" if view is None else ("waiting" if view.visible_in_s > 0 else "visible")
    # `card.status` is in it so that a card the speaker has taken down (it will leave on its own
    # clock) is a change a listener re-reads, though the card itself is the same.
    fingerprint = json.dumps(
        [row.status, phase]
        + (
            []
            if view is None
            else [
                card.status,
                view.model_dump(mode="json", exclude={"visible_in_s", "expires_in_s"}),
            ]
        ),
        sort_keys=True,
    )
    etag = '"' + hashlib.sha256(fingerprint.encode()).hexdigest()[:16] + '"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return CaptionCurrentOut(session_status=SatsangStatus(row.status), card=view)


@router.get("/{session_id}/captions/{card_id}/audio/{lang}")
def card_audio(
    session_id: str,
    card_id: str,
    lang: str,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """The quote's voice, for any signed-in listener, once the card has been shown and only for a
    language that was really rendered with a voice."""
    row = _row_or_none(db, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND_SESSION)
    card = _card_of(db, row, card_id)
    rendering = db.get(CaptionRendering, (card.id, lang))
    media = (
        db.get(MediaObject, rendering.audio_media_object_id)
        if rendering is not None and rendering.audio_media_object_id is not None
        else None
    )
    if card.shown_at is None or rendering is None or not rendering.translated or media is None:
        raise HTTPException(status_code=404, detail="Audio not found")
    data = get_media_storage().get(str(media.id))
    if data is None:
        raise HTTPException(status_code=404, detail="Audio not found")
    return Response(content=data, media_type=_CONTENT_TYPE_BY_FORMAT[AudioFormat(media.format)])
