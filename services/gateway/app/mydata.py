"""My data (contracts/chat/mydata.py): the export, asking to be erased, and the admin's queue.

    GET    /me/export                           everything held about the signed-in person
    GET    /me/export/archive                   the same as a zip, with their voice recordings
    POST   /me/erasure-request                  ask (one at a time)
    GET    /me/erasure-request                  their latest
    DELETE /me/erasure-request                  withdraw it while it is pending
    GET    /admin/erasure-requests              an admin's queue
    POST   /admin/erasure-requests/{id}/decide  approve (erases, app/erasure.py) or decline

Approval is final and has no undo. It runs in one transaction with the request's own update and the
audit row, so a failure leaves the person exactly as they were and the request still pending; the
audio files are removed after the commit.
"""

from __future__ import annotations

import tempfile
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime

import anyio
from contracts.chat.mydata import (
    EXPORT_ARCHIVE_NAME,
    EXPORT_DATA_FILE,
    NEEDS_SIGN_IN_DETAIL,
    ErasureDecideIn,
    ErasureDecideOut,
    ErasureQueueItem,
    ErasureQueueOut,
    ErasureRecord,
    ErasureRequestCreate,
    ErasureRequestOut,
    ErasureStatus,
    ExportAppeal,
    ExportConsent,
    ExportMembership,
    ExportMessage,
    ExportProfile,
    ExportQuestion,
    ExportSuggestion,
    MyDataExport,
    recording_name,
)
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin_org import require_admin
from app.auth import bearer, get_current_user
from app.consent import status_for
from app.cursors import decode_cursor, encode_cursor
from app.db.admin_actions import record_admin_action
from app.db.base import get_db
from app.db.karaoke import KaraokeSuggestion
from app.db.models import (
    Appeal,
    Circle,
    Consent,
    ErasureRequest,
    MediaObject,
    Membership,
    Message,
    MessageRendering,
    ThoughtRendering,
)
from app.db.models import User as DbUser
from app.db.satsang import SatsangReminderRendering
from app.db.satsang_questions import Question
from app.erasure import CannotErase, delete_files, erase_user, impact
from app.media_storage import get_media_storage
from app.messages import _parse_uuid
from app.models import User
from app.photos import read_photo
from app.tokens import looks_like_jwt
from app.users import _out as settings_out
from app.users import _row_for
from app.ws import manager

router = APIRouter(tags=["my-data"])
admin_router = APIRouter(prefix="/admin/erasure-requests", tags=["my-data"])

_ONE_PENDING = "uq_erasure_requests_one_pending"


def _signed_in_properly(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    _user: User = Depends(get_current_user),
) -> None:
    """A person's whole data, and asking to erase it, need proof of who is asking. With the
    legacy sign-in (the default AUTH_MODE) a bare id is "that user" and members can see each
    other's ids, so these stay off until the person has a signed token. get_current_user runs
    first, so an erased account is told it was removed rather than told to sign in."""
    if creds is not None and not looks_like_jwt(creds.credentials):
        raise HTTPException(status_code=403, detail=NEEDS_SIGN_IN_DETAIL)


_PROPER_SIGN_IN = [Depends(_signed_in_properly)]


def _request_out(row: ErasureRequest) -> ErasureRequestOut:
    return ErasureRequestOut(
        id=row.id,
        status=ErasureStatus(row.status),
        reason=row.reason,
        requested_at=row.requested_at,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
    )


def _record(row: ErasureRequest, person: DbUser) -> ErasureRecord:
    return ErasureRecord(
        id=row.id,
        user_id=row.user_id,
        user_display_name=person.name,
        user_language=person.preferred_language.split("-")[0].lower(),
        status=ErasureStatus(row.status),
        reason=row.reason,
        requested_at=row.requested_at,
        decided_at=row.decided_at,
        decided_by=row.decided_by,
        decision_note=row.decision_note,
    )


def _latest(db: Session, user_id: uuid.UUID) -> ErasureRequest | None:
    return db.scalar(
        select(ErasureRequest)
        .where(ErasureRequest.user_id == user_id)
        .order_by(ErasureRequest.requested_at.desc(), ErasureRequest.id.desc())
        .limit(1)
    )


# --- the person ----------------------------------------------------------------------------------


@router.post(
    "/me/erasure-request",
    response_model=ErasureRequestOut,
    status_code=201,
    dependencies=_PROPER_SIGN_IN,
)
def ask_to_be_erased(
    body: ErasureRequestCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ErasureRequestOut:
    person = _row_for(user, db)
    reason = (body.reason or "").strip() or None
    row = ErasureRequest(user_id=person.id, reason=reason)
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _ONE_PENDING not in str(exc.orig):
            raise
        raise HTTPException(status_code=409, detail="You already have a request waiting") from None
    db.refresh(row)
    return _request_out(row)


@router.get("/me/erasure-request", response_model=ErasureRequestOut, dependencies=_PROPER_SIGN_IN)
def my_erasure_request(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ErasureRequestOut:
    row = _latest(db, _row_for(user, db).id)
    if row is None:
        raise HTTPException(status_code=404, detail="You have not asked for this")
    return _request_out(row)


@router.delete(
    "/me/erasure-request", response_model=ErasureRequestOut, dependencies=_PROPER_SIGN_IN
)
def withdraw_erasure_request(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ErasureRequestOut:
    person = _row_for(user, db)
    row = db.scalar(
        select(ErasureRequest)
        .where(ErasureRequest.user_id == person.id, ErasureRequest.status == "pending")
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status_code=409, detail="There is no waiting request to withdraw")
    row.status = ErasureStatus.WITHDRAWN.value
    row.decided_at = datetime.now(UTC)
    db.commit()
    db.refresh(row)
    return _request_out(row)


NOTES = [
    "Messages other people sent to you are theirs, so they are not in this file.",
    (
        "The translations made of your messages for each reader are copies of the same words, so "
        "they are left out."
    ),
    (
        "The moderation trail and the organisation's audit log are the organisation's records. "
        "They hold no message text."
    ),
]


@router.get("/me/export", response_model=MyDataExport, dependencies=_PROPER_SIGN_IN)
def export_my_data(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> MyDataExport:
    person = _row_for(user, db)
    uid = person.id
    consents = db.scalars(select(Consent).where(Consent.user_id == uid).order_by(Consent.id))
    memberships = db.execute(
        select(Membership, Circle.name)
        .join(Circle, Circle.id == Membership.circle_id)
        .where(Membership.user_id == uid)
        .order_by(Membership.joined_at)
    )
    messages = db.scalars(select(Message).where(Message.author_id == uid).order_by(Message.id))
    appeals = db.scalars(select(Appeal).where(Appeal.appellant_id == uid).order_by(Appeal.id))
    suggestions = db.scalars(
        select(KaraokeSuggestion)
        .where(KaraokeSuggestion.suggested_by == uid)
        .order_by(KaraokeSuggestion.id)
    )
    questions = db.scalars(select(Question).where(Question.asker_id == uid).order_by(Question.id))
    requests = db.scalars(
        select(ErasureRequest).where(ErasureRequest.user_id == uid).order_by(ErasureRequest.id)
    )
    return MyDataExport(
        generated_at=datetime.now(UTC),
        profile=ExportProfile(
            id=uid,
            name=person.name,
            photo=person.photo,
            role=person.role,
            created_at=person.created_at,
            settings=settings_out(db, person),
        ),
        consent=status_for(db, uid),
        consents=[
            ExportConsent(version=c.version, language=c.language, accepted_at=c.accepted_at)
            for c in consents
        ],
        memberships=[
            ExportMembership(
                circle_id=m.circle_id, circle_name=name, role=m.role, joined_at=m.joined_at
            )
            for m, name in memberships
        ],
        messages=[
            ExportMessage(
                id=m.id,
                kind=m.kind,
                status=m.status,
                target_type=m.target_type,
                target_id=m.target_circle_id or m.target_user_id,
                created_at=m.created_at,
                text=m.text,
                transcript=m.transcript,
                transcript_language=m.transcript_language,
                pivot_text_en=m.pivot_text_en,
                media_id=m.media_object_id,
                media_duration_ms=m.media_duration_ms,
                content_deleted=m.purged_at is not None,
            )
            for m in messages
        ],
        appeals=[
            ExportAppeal(
                id=a.id,
                message_id=a.message_id,
                status=a.status,
                reason=a.reason,
                created_at=a.created_at,
                resolved_at=a.resolved_at,
            )
            for a in appeals
        ],
        suggestions=[
            ExportSuggestion(
                id=s.id, title=s.title, note=s.note, status=s.status, created_at=s.created_at
            )
            for s in suggestions
        ],
        questions=[
            ExportQuestion(
                id=q.id,
                session_id=q.session_id,
                kind=q.kind,
                status=q.status,
                text=q.text,
                created_at=q.created_at,
            )
            for q in questions
        ],
        erasure_requests=[_request_out(r) for r in requests],
        notes=NOTES,
    )


# --- the admin -----------------------------------------------------------------------------------


# The archive is kept in memory up to this size, and in a temporary file beyond it.
_ARCHIVE_IN_MEMORY = 10 * 1024 * 1024
_CHUNK = 64 * 1024


def _recordings(db: Session, user_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
    """(id, format) of the audio the person recorded. A spoken translation is stored under the
    message's author too, but it is a machine's voice made for a reader, not their recording."""
    spoken = [
        exists().where(table.audio_media_object_id == MediaObject.id)
        for table in (MessageRendering, ThoughtRendering, SatsangReminderRendering)
    ]
    rows = db.execute(
        select(MediaObject.id, MediaObject.format)
        .where(MediaObject.author_id == user_id, *(~used for used in spoken))
        .order_by(MediaObject.id)
    )
    return [(row.id, row.format) for row in rows]


def _chunks(file) -> Iterator[bytes]:
    with file:
        while chunk := file.read(_CHUNK):
            yield chunk


@router.get("/me/export/archive", response_class=StreamingResponse, dependencies=_PROPER_SIGN_IN)
def export_archive(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> StreamingResponse:
    """What the person downloads: the JSON of `GET /me/export`, their recordings and
    their profile photo, in one zip."""
    data = export_my_data(user, db)
    recordings = _recordings(db, data.profile.id)
    db.commit()  # reading many files can outlast the database's idle limit
    storage = get_media_storage()
    file = tempfile.SpooledTemporaryFile(max_size=_ARCHIVE_IN_MEMORY)  # noqa: SIM115 - _chunks closes it
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr(
            EXPORT_DATA_FILE, data.model_dump_json(indent=2), compress_type=zipfile.ZIP_DEFLATED
        )
        for media_id, audio_format in recordings:  # audio is already compressed: stored as it is
            audio = storage.get(str(media_id))
            if audio is not None:
                archive.writestr(recording_name(media_id, audio_format), audio)
        if data.profile.photo and (picture := read_photo(data.profile.photo)):
            archive.writestr("photo.jpg", picture)
    size = file.tell()
    file.seek(0)
    return StreamingResponse(
        _chunks(file),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{EXPORT_ARCHIVE_NAME}"',
            "Content-Length": str(size),
        },
    )


@admin_router.get("", response_model=ErasureQueueOut)
def erasure_queue(
    status: ErasureStatus = ErasureStatus.PENDING,
    cursor: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ErasureQueueOut:
    stmt = (
        select(ErasureRequest, DbUser)
        .join(DbUser, DbUser.id == ErasureRequest.user_id)
        .where(ErasureRequest.status == status.value)
        .order_by(ErasureRequest.id)
        .limit(limit + 1)
    )
    if cursor is not None:
        stmt = stmt.where(ErasureRequest.id > decode_cursor(cursor))
    rows = list(db.execute(stmt))
    page = rows[:limit]
    items = [
        ErasureQueueItem(
            request=_record(request, person),
            impact=None if request.status == "completed" else impact(db, person.id),
        )
        for request, person in page
    ]
    next_cursor = encode_cursor(page[-1][0].id) if len(rows) > limit else None
    return ErasureQueueOut(items=items, next_cursor=next_cursor)


@admin_router.post("/{request_id}/decide", response_model=ErasureDecideOut)
def decide(
    request_id: str,
    body: ErasureDecideIn,
    admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ErasureDecideOut:
    row = db.scalar(
        select(ErasureRequest)
        .where(ErasureRequest.id == _parse_uuid(request_id, field="request_id"))
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="No such request")
    if row.user_id == admin.id:
        raise HTTPException(status_code=403, detail="An admin cannot decide their own request")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail="This request has already been decided")
    person = db.get(DbUser, row.user_id)
    now = datetime.now(UTC)

    if body.decision == "decline":
        note = (body.note or "").strip()
        if not note:
            raise HTTPException(status_code=422, detail="Say why, for the person to read")
        row.status = ErasureStatus.DECLINED.value
        row.decided_at, row.decided_by, row.decision_note = now, admin.id, note
        record_admin_action(
            db,
            admin_id=admin.id,
            action="erasure.decline",
            target_type="user",
            target_id=row.user_id,
            request_id=str(row.id),
        )
        db.commit()
        db.refresh(row)
        return ErasureDecideOut(request=_record(row, person))

    try:
        report, media_ids, photo_id = erase_user(db, row.user_id, by=admin.id, now=now)
    except CannotErase as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    row.status = ErasureStatus.COMPLETED.value
    row.decided_at, row.decided_by = now, admin.id
    row.reason = None  # the person's own words go with the person
    # Counts only: never a name, a reason, or any content.
    record_admin_action(
        db,
        admin_id=admin.id,
        action="erasure.approve",
        target_type="user",
        target_id=row.user_id,
        request_id=str(row.id),
        **report.model_dump(),
    )
    db.commit()
    # A socket opened before the erasure stays authenticated, so it is closed now that the commit
    # makes a new one impossible. This route runs in a worker thread; the sockets live on the loop.
    anyio.from_thread.run(manager.close_user, str(row.user_id))
    delete_files(media_ids, photo_id)
    db.refresh(row)
    db.refresh(person)
    return ErasureDecideOut(request=_record(row, person), report=report)
