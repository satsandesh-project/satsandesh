"""`/pranams/*`: the Pranam Wall (decisions 71 to 80). The shapes and status codes are
contracts/chat/pranams.py; the tables app/db/pranams.py; the background jobs app/pranams_job.py.

An elder signs in as the elder app always does. A moderator's routes need a signed token and the
moderator or admin role (`require_moderator`, as the satsang admin routes do).

Three things decide what an elder may see or hear:

- **The announcement counts**: a text message in an `announcement` circle, sent or delivered, not
  deleted, no older than 30 days, and the elder is a member. Anything else is the same 404 as an id
  that does not exist. Responding needs membership only: `can_post_to_circle` would refuse an elder.
- **A person approved the pranam** (`shown`), and its recording still exists.
- **Its author and the listener share a circle that got the announcement** (decision 76).

The author's own pranam is theirs in any state; the card carries it as `my_pranam`. They are never
told why one was not put up, and never what the computer said.

This router's audio routes are the only way to another person's pranam recording:
`user_can_fetch_media` is not widened, so `GET /media/{id}` still refuses it.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from contracts.ai.moderation import ModerationAction, ModerationLabel
from contracts.chat.common import AudioFormat
from contracts.chat.pranams import (
    ANNOUNCEMENT_DAYS,
    ANNOUNCEMENTS_PER_PAGE,
    MAX_PRANAM_AUDIO_BYTES,
    MAX_PRANAMS_PER_DAY,
    TILES_PER_PAGE,
    MyPranam,
    MyPranamState,
    PranamAdvice,
    PranamAnnouncement,
    PranamAnnouncementList,
    PranamApprove,
    PranamCreate,
    PranamReasonIn,
    PranamReviewItem,
    PranamReviewList,
    PranamStatus,
    PranamTile,
    PranamWall,
    PranamWords,
    ReviewedAnnouncement,
    ReviewState,
    my_state_of,
)
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session, aliased

from app import pipeline, pranams_job
from app.auth import get_current_user
from app.db import pranams as store
from app.db.base import get_db
from app.db.models import Circle, MediaObject, Membership, Message
from app.db.models import User as DbUser
from app.db.pranams import Pranam, PranamEvent, PranamWord
from app.db.renderings import renderings_for_wire
from app.db.repository import OUT_STATUSES, resolve_owned_media_object
from app.erasure import REMOVED_TEXT
from app.media import _CONTENT_TYPE_BY_FORMAT
from app.media_storage import get_media_storage
from app.models import User
from app.satsang import require_moderator
from app.satsang_questions import _caller

router = APIRouter(prefix="/pranams", tags=["pranams"])

_NOT_FOUND = HTTPException(status_code=404, detail="Not found")
_REVIEW_LIMIT = 200
#: What an author is told when theirs was not put up, in their language. Never the reason.
#: Machine-written, never read by a native speaker.
NOT_PUT_UP_NOTICE = {
    "en": "Your pranam was not put on the wall. You may send another.",
    "hi": "आपका प्रणाम दीवार पर नहीं लगाया गया। आप दूसरा भेज सकते हैं।",
    "te": "మీ ప్రణామం గోడపై పెట్టబడలేదు. మీరు మరొకటి పంపవచ్చు.",
}


# --- small things -------------------------------------------------------------------------------


def _uuid_or_404(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise _NOT_FOUND from None


def _language_of(user: DbUser) -> str:
    subtag = pipeline._primary_subtag(user.preferred_language)
    return subtag if subtag in pipeline.SUPPORTED_LANGUAGES else "en"


def _display_name(name: str | None) -> str:
    """A name, never an id. "Test Elder" is app/auth.py's placeholder, not a name (D10)."""
    name = (name or "").strip()
    return "A devotee" if name in ("", "Test Elder") else name


def _seconds(pranam: Pranam) -> int:
    return min(15, max(1, round(pranam.duration_ms / 1000)))


def _names(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    query = sa.select(DbUser.id, DbUser.name).where(DbUser.id.in_(ids))
    return dict(db.execute(query).all())


def _play(db: Session, pranam: Pranam) -> Response:
    media = db.get(MediaObject, pranam.media_object_id) if pranam.media_object_id else None
    data = get_media_storage().get(str(media.id)) if media is not None else None
    if data is None:
        raise _NOT_FOUND
    return Response(content=data, media_type=_CONTENT_TYPE_BY_FORMAT[AudioFormat(media.format)])


# --- which announcements count ------------------------------------------------------------------


def _counts(message: type[Message]) -> tuple:
    """The conditions a copy must meet, to be joined to its circle."""
    oldest = sa.func.now() - sa.func.make_interval(0, 0, 0, ANNOUNCEMENT_DAYS)
    return (
        Circle.kind == "announcement",
        message.kind == "text",
        message.status.in_(OUT_STATUSES),
        message.deleted_at.is_(None),
        message.created_at > oldest,
    )


def _my_copies(caller: DbUser) -> sa.Select:
    """Every copy of an announcement in a circle of the caller's."""
    return (
        sa.select(Message)
        .join(Circle, Circle.id == Message.target_circle_id)
        .join(
            Membership,
            sa.and_(Membership.circle_id == Circle.id, Membership.user_id == caller.id),
        )
        .where(*_counts(Message))
    )


def _announcement_or_404(db: Session, message_id: str, caller: DbUser) -> Message:
    query = _my_copies(caller).where(Message.id == _uuid_or_404(message_id))
    message = db.scalars(query).first()
    if message is None:
        raise _NOT_FOUND
    return message


def _circles_that_got(db: Session, filed_under: uuid.UUID) -> list[uuid.UUID]:
    filed, copy = aliased(Message), aliased(Message)
    query = (
        sa.select(copy.target_circle_id)
        .join(
            filed,
            sa.and_(
                filed.author_id == copy.author_id,
                filed.text == copy.text,
                filed.created_at == copy.created_at,
            ),
        )
        .join(Circle, Circle.id == copy.target_circle_id)
        .where(filed.id == filed_under, *_counts(copy))
    )
    return list(db.scalars(query))


def _may_hear(db: Session, pranam: Pranam, caller: DbUser) -> bool:
    """A shown one, on an announcement that still counts, from someone who shares one of its
    circles with the caller."""
    if pranam.status != "shown":
        return False
    circles = _circles_that_got(db, pranam.message_id)
    theirs, mine = aliased(Membership), aliased(Membership)
    query = (
        sa.select(theirs.circle_id)
        .join(mine, mine.circle_id == theirs.circle_id)
        .where(
            theirs.user_id == pranam.author_id,
            mine.user_id == caller.id,
            theirs.circle_id.in_(circles),
        )
        .limit(1)
    )
    return db.scalar(query) is not None


# --- what an elder sees -------------------------------------------------------------------------


def _my_view(pranam: Pranam, author: DbUser) -> MyPranam:
    state = my_state_of(PranamStatus(pranam.status))
    notice, language = None, None
    if state is MyPranamState.NOT_PUT_ON_THE_WALL:
        language = _language_of(author)
        notice = NOT_PUT_UP_NOTICE[language]
    return MyPranam(
        id=str(pranam.id),
        state=state,
        sent_at=pranam.created_at,
        notice_text=notice,
        notice_language=language,
    )


def _cards(db: Session, copies: list[Message], caller: DbUser) -> list[PranamAnnouncement]:
    """One card for each of `copies`, in order, in a fixed number of queries."""
    if not copies:
        return []
    ids = [message.id for message in copies]
    filed = dict(
        db.execute(
            sa.select(Message.id, sa.func.pranam_announcement_id(Message.id)).where(
                Message.id.in_(ids)
            )
        ).all()
    )
    renderings = renderings_for_wire(db, copies)
    authors = dict(
        db.execute(
            sa.select(DbUser.id, DbUser.preferred_language).where(
                DbUser.id.in_({message.author_id for message in copies})
            )
        ).all()
    )
    latest = db.scalars(
        sa.select(Pranam)
        .distinct(Pranam.message_id)
        .where(Pranam.author_id == caller.id, Pranam.message_id.in_(filed.values()))
        .order_by(Pranam.message_id, Pranam.created_at.desc(), Pranam.id.desc())
    )
    mine = {pranam.message_id: pranam for pranam in latest}

    language = _language_of(caller)
    cards = []
    for message in copies:
        rendered = next(
            (r for r in renderings.get(str(message.id), []) if r.language == language), None
        )
        original = (
            pipeline._primary_subtag(message.source_lang)
            or pipeline._primary_subtag(authors.get(message.author_id))
            or "und"
        )
        pranam = mine.get(filed[message.id])
        cards.append(
            PranamAnnouncement(
                message_id=str(message.id),
                text=rendered.text if rendered else message.text,
                language=language if rendered else original,
                translated=rendered is not None and language != original,
                audio=rendered.audio if rendered else None,
                published_at=message.created_at,
                my_pranam=_my_view(pranam, caller) if pranam else None,
            )
        )
    return cards


def _tiles(db: Session, rows: list[tuple], caller: DbUser) -> list[PranamTile]:
    """A name, the voice's length and, if the moderator said so, its words: in the reader's language
    where the render gave one, else as the author said them."""
    names = _names(db, {pranam.author_id for pranam, _ in rows})
    language = _language_of(caller)
    worded = [pranam.id for pranam, _ in rows if pranam.show_words]
    translations = dict(
        db.execute(
            sa.select(PranamWord.pranam_id, PranamWord.text).where(
                PranamWord.pranam_id.in_(worded), PranamWord.language == language
            )
        ).all()
    )
    tiles = []
    for pranam, shown_at in rows:
        words = None
        if pranam.show_words and pranam.transcript and pranam.source_language:
            said = pranam.source_language
            if pranam.id in translations:
                words = PranamWords(
                    text=translations[pranam.id], language=language, translated=language != said
                )
            else:
                words = PranamWords(text=pranam.transcript, language=said, translated=False)
        tiles.append(
            PranamTile(
                id=str(pranam.id),
                display_name=_display_name(names.get(pranam.author_id)),
                seconds=_seconds(pranam),
                shown_at=shown_at,
                words=words,
                is_mine=pranam.author_id == caller.id,
            )
        )
    return tiles


# /announcements and /review come before anything with an id in that place.


@router.get("/announcements", response_model=PranamAnnouncementList)
def list_announcements(
    before: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PranamAnnouncementList:
    caller = _caller(user, db)
    pranams_job.sweep_dead_pranams(db)
    query = _my_copies(caller).order_by(Message.created_at.desc(), Message.id)
    groups: dict[tuple, list[Message]] = {}
    for message in db.scalars(query):
        groups.setdefault((message.author_id, message.text, message.created_at), []).append(message)
    ordered = list(groups.values())
    if before is not None:
        cursor = _uuid_or_404(before)
        found = next(
            (i for i, copies in enumerate(ordered) if any(m.id == cursor for m in copies)), None
        )
        if found is None:
            raise _NOT_FOUND
        ordered = ordered[found + 1 :]
    page = [copies[0] for copies in ordered[:ANNOUNCEMENTS_PER_PAGE]]
    return PranamAnnouncementList(
        items=_cards(db, page, caller), has_more=len(ordered) > ANNOUNCEMENTS_PER_PAGE
    )


@router.get("/announcements/{message_id}", response_model=PranamWall)
def announcement_wall(
    message_id: str,
    before: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PranamWall:
    caller = _caller(user, db)
    pranams_job.sweep_dead_pranams(db)
    copy = _announcement_or_404(db, message_id, caller)
    filed_under = store.announcement_id(db, copy.id)
    cursor = None
    if before is not None:
        cursor = _uuid_or_404(before)
        last = store.get_pranam(db, cursor)
        if last is None or last.message_id != filed_under:
            raise _NOT_FOUND
    rows = store.list_wall(
        db,
        filed_under,
        reader_id=caller.id,
        circle_ids=_circles_that_got(db, filed_under),
        limit=TILES_PER_PAGE + 1,
        before=cursor,
    )
    return PranamWall(
        announcement=_cards(db, [copy], caller)[0],
        items=_tiles(db, rows[:TILES_PER_PAGE], caller),
        has_more=len(rows) > TILES_PER_PAGE,
    )


@router.post("/announcements/{message_id}", response_model=MyPranam, status_code=201)
def send_pranam(
    message_id: str,
    body: PranamCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MyPranam:
    caller = _caller(user, db)
    copy = _announcement_or_404(db, message_id, caller)
    # One request at a time for each author: the retry and the limits are read, then written.
    db.execute(sa.select(DbUser.id).where(DbUser.id == caller.id).with_for_update(key_share=True))
    filed_under = store.announcement_id(db, copy.id)
    earlier = store.find_by_request(db, caller.id, body.client_request_id)
    if earlier is not None:
        if earlier.message_id != filed_under:
            raise HTTPException(
                status_code=409, detail="that request id was used for another announcement"
            )
        return _my_view(earlier, caller)

    media = resolve_owned_media_object(db, uri=body.media_ref.uri, author_id=caller.id)
    if media is None or media.size_bytes > MAX_PRANAM_AUDIO_BYTES:
        # One answer for "not yours", "not there" and "too big".
        raise HTTPException(
            status_code=422,
            detail="media_ref does not refer to a recording of yours that is short enough",
        )
    named = pipeline._primary_subtag(body.source_lang)
    if named is not None and named not in pipeline.SUPPORTED_LANGUAGES:
        raise HTTPException(status_code=422, detail=f"language {named!r} is not supported")
    stored = pipeline._primary_subtag(caller.preferred_language)
    language = named or (stored if stored in pipeline.SUPPORTED_LANGUAGES else None)

    of_mine = sa.select(sa.func.count()).select_from(Pranam).where(Pranam.author_id == caller.id)
    live = of_mine.where(Pranam.message_id == filed_under, Pranam.status.in_(store.LIVE_STATUSES))
    if db.scalar(live):
        raise HTTPException(status_code=409, detail="you already have a pranam here")
    day_ago = sa.func.now() - sa.func.make_interval(0, 0, 0, 1)
    if db.scalar(of_mine.where(Pranam.created_at > day_ago)) >= MAX_PRANAMS_PER_DAY:
        raise HTTPException(status_code=429, detail="that is all the pranams for today")

    try:
        pranam = store.create_pranam(
            db,
            message_id=copy.id,
            author_id=caller.id,
            client_request_id=body.client_request_id,
            media_object_id=media.id,
            duration_ms=body.media_ref.duration_ms,
            source_language=language,
        )
    except store.PranamAlreadyLive:
        raise HTTPException(status_code=409, detail="you already have a pranam here") from None
    pranams_job.queue_check(db, pranam.id)
    view = _my_view(pranam, caller)
    db.commit()
    return view


# --- what a moderator sees ----------------------------------------------------------------------


def _review_items(db: Session, rows: list[Pranam], caller: DbUser) -> list[PranamReviewItem]:
    """In the order of `rows`, in a fixed number of queries."""
    if not rows:
        return []
    names = _names(db, {pranam.author_id for pranam in rows})
    events = db.scalars(
        sa.select(PranamEvent)
        .where(PranamEvent.pranam_id.in_([pranam.id for pranam in rows]))
        .order_by(PranamEvent.seq)
    )
    advice: dict[uuid.UUID, PranamEvent] = {}
    went_up: dict[uuid.UUID, PranamEvent] = {}
    for event in events:
        if event.what == "advised":
            advice[event.pranam_id] = event  # the last one wins
        elif event.what == "approved":
            went_up[event.pranam_id] = event
    announcements = {
        message.id: (message, author_language)
        for message, author_language in db.execute(
            sa.select(Message, DbUser.preferred_language)
            .join(DbUser, DbUser.id == Message.author_id)
            .where(Message.id.in_({pranam.message_id for pranam in rows}))
        )
    }

    items = []
    for pranam in rows:
        message, author_language = announcements[pranam.message_id]
        said = pranam.source_language if pranam.transcript else None
        state = ReviewState(pranam.status)
        was_shown = state in (ReviewState.SHOWN, ReviewState.REMOVED)
        words = None
        if was_shown and pranam.show_words and pranam.transcript:
            words = PranamWords(text=pranam.transcript, language=said, translated=False)
        ruled = advice.get(pranam.id)
        items.append(
            PranamReviewItem(
                id=str(pranam.id),
                state=state,
                display_name=_display_name(names.get(pranam.author_id)),
                seconds=_seconds(pranam),
                sent_at=pranam.created_at,
                shown_at=went_up[pranam.id].created_at if was_shown else None,
                words=words,
                is_mine=pranam.author_id == caller.id,
                transcript=pranam.transcript,
                transcript_language=said,
                english=pranam.pivot_text_en,
                advice=PranamAdvice(
                    label=ModerationLabel(ruled.label),
                    action=ModerationAction(ruled.action),
                    confidence=ruled.confidence,
                )
                if ruled
                else None,
                announcement=ReviewedAnnouncement(
                    message_id=str(message.id),
                    # empty once its author's account was erased
                    text=message.text or REMOVED_TEXT,
                    language=pipeline._primary_subtag(message.source_lang)
                    or pipeline._primary_subtag(author_language)
                    or "und",
                    published_at=message.created_at,
                ),
            )
        )
    return items


@router.get("/review", response_model=PranamReviewList)
def review_list(
    state: ReviewState = ReviewState.WAITING,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> PranamReviewList:
    """The queue oldest first; the others newest decision first. At most 200."""
    pranams_job.sweep_dead_pranams(db)
    order = (
        (Pranam.created_at, Pranam.id)
        if state is ReviewState.WAITING
        else (Pranam.decided_at.desc(), Pranam.id.desc())
    )
    query = sa.select(Pranam).where(Pranam.status == state.value).order_by(*order)
    rows = list(db.scalars(query.limit(_REVIEW_LIMIT)))
    return PranamReviewList(items=_review_items(db, rows, caller))


def _pranam_or_404(db: Session, pranam_id: str) -> Pranam:
    pranam = store.get_pranam(db, _uuid_or_404(pranam_id))
    if pranam is None:
        raise _NOT_FOUND
    return pranam


@router.get("/review/{pranam_id}/audio")
def review_audio(
    pranam_id: str,
    _moderator: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> Response:
    pranam = _pranam_or_404(db, pranam_id)
    if pranam.status == "withdrawn":
        raise _NOT_FOUND
    return _play(db, pranam)


def _conflict(pranam: Pranam) -> HTTPException:
    return HTTPException(status_code=409, detail=f"this pranam is {pranam.status}")


def _after_move(db: Session, pranam: Pranam, moved: bool, caller: DbUser) -> PranamReviewItem:
    """`moved` False: someone else got there first. They are told where it stands now."""
    if not moved:
        db.rollback()
        db.refresh(pranam)
        raise _conflict(pranam)
    db.commit()
    db.refresh(pranam)
    return _review_items(db, [pranam], caller)[0]


@router.post("/{pranam_id}/approve", response_model=PranamReviewItem)
def approve(
    pranam_id: str,
    body: PranamApprove,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> PranamReviewItem:
    pranam = _pranam_or_404(db, pranam_id)
    if pranam.author_id == caller.id:
        raise HTTPException(status_code=403, detail="someone else has to approve your own pranam")
    if pranam.status != "waiting":
        raise _conflict(pranam)
    if pranam.media_object_id is None:  # swept: it would go up as a tile with nothing to play
        raise HTTPException(status_code=409, detail="the recording is no longer there")
    if body.show_words and not pranam.transcript:
        raise HTTPException(status_code=409, detail="there are no words to show")
    moved = store.approve(db, pranam.id, moderator_id=caller.id, show_words=body.show_words)
    if moved and body.show_words:
        pranams_job.queue_words(db, pranam.id)
    return _after_move(db, pranam, moved, caller)


@router.post("/{pranam_id}/decline", response_model=PranamReviewItem)
def decline(
    pranam_id: str,
    body: PranamReasonIn,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> PranamReviewItem:
    pranam = _pranam_or_404(db, pranam_id)
    moved = store.decline(db, pranam.id, moderator_id=caller.id, reason=body.reason.value)
    return _after_move(db, pranam, moved, caller)


@router.post("/{pranam_id}/remove", response_model=PranamReviewItem)
def remove(
    pranam_id: str,
    body: PranamReasonIn,
    caller: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> PranamReviewItem:
    pranam = _pranam_or_404(db, pranam_id)
    moved = store.remove(db, pranam.id, moderator_id=caller.id, reason=body.reason.value)
    return _after_move(db, pranam, moved, caller)


# --- the author's own ---------------------------------------------------------------------------


@router.post("/{pranam_id}/withdraw", response_model=MyPranam)
def withdraw(
    pranam_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MyPranam:
    """At once, whatever its state. Again changes nothing and answers the same."""
    caller = _caller(user, db)
    pranam = _pranam_or_404(db, pranam_id)
    if pranam.author_id != caller.id:
        raise _NOT_FOUND
    store.withdraw(db, pranam.id)
    db.commit()
    db.refresh(pranam)
    return _my_view(pranam, caller)


@router.get("/{pranam_id}/audio")
def pranam_audio(
    pranam_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """The caller's own, or a shown one they may hear."""
    caller = _caller(user, db)
    pranam = _pranam_or_404(db, pranam_id)
    if pranam.author_id != caller.id and not _may_hear(db, pranam, caller):
        raise _NOT_FOUND
    return _play(db, pranam)
