"""
Consent and "my data" in the mock chat gateway: the rules of contracts/chat/consent.py and
contracts/chat/mydata.py. It has no translator or voice, so the Telugu and Hindi wording is a
labelled stand-in (`[te] ...`) with a short tone for a voice, and the export lists only what the
mock keeps (the person's profile, agreements, messages and erasure requests). In-memory.

Who is who: `X-Mock-User-Id` (default `mock-user-1`) is the person; `X-Mock-Role: admin` is an
admin. The mock's users are free-form strings, so the ids the contract wants as UUIDs are
derived from them.
"""

import io
import uuid
import zipfile
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from contracts.chat.admin_org import AdminActionKind
from contracts.chat.common import MessageKind
from contracts.chat.consent import (
    CONSENT_TEXT_EN,
    CONSENT_VERSION,
    ConsentAccept,
    ConsentStatusOut,
    ConsentTextOut,
)
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mydata import (
    ERASED_DISPLAY_NAME,
    EXPORT_ARCHIVE_NAME,
    EXPORT_DATA_FILE,
    ErasureDecideIn,
    ErasureDecideOut,
    ErasureImpact,
    ErasureQueueItem,
    ErasureQueueOut,
    ErasureRecord,
    ErasureReport,
    ErasureRequestCreate,
    ErasureRequestOut,
    ErasureStatus,
    ExportConsent,
    ExportMessage,
    ExportProfile,
    MyDataExport,
    recording_name,
)
from contracts.chat.users import UserSettingsOut

router = APIRouter(tags=["consent"])

_NAMESPACE = uuid.UUID("5a7a5a7a-5a7a-4a7a-8a7a-5a7a5a7a5a7a")
_VOICED = ("te", "hi")  # the languages the real service has a voice for
_LANGUAGES = ("te", "hi", "en")
_CONSENT_AUDIO_MS = 800

_consents: dict[str, list[ExportConsent]] = {}  # person -> their agreements, oldest first
_erasures: dict[uuid.UUID, ErasureRecord] = {}
_requested_by: dict[uuid.UUID, str] = {}  # request id -> the person (a string, as the mock has it)
_requester_role: dict[uuid.UUID, str] = {}
_erased: set[str] = set()


def reset() -> None:
    _consents.clear()
    _erasures.clear()
    _requested_by.clear()
    _requester_role.clear()
    _erased.clear()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uid(user: str) -> uuid.UUID:
    try:
        return uuid.UUID(user)
    except ValueError:
        return uuid.uuid5(_NAMESPACE, user)


def _main():
    from contracts.chat.mock import app as main_mock

    return main_mock


def _person(x_mock_user_id: str = Header(default="mock-user-1")) -> str:
    if x_mock_user_id in _erased:
        raise HTTPException(status_code=401, detail="Invalid token")
    return x_mock_user_id


# --- consent -------------------------------------------------------------------------------------


@router.get("/consent", response_model=ConsentTextOut)
def consent_text(
    language: str = Query(default="en", pattern=r"^[a-z]{2,3}$"), _user: str = Depends(_person)
) -> ConsentTextOut:
    shown = language if language in _LANGUAGES else "en"
    text = CONSENT_TEXT_EN if shown == "en" else f"[{shown}] {CONSENT_TEXT_EN}"
    audio_url = None
    if shown in _VOICED:
        media_id = f"mock-consent-{CONSENT_VERSION}-{shown}"
        _main()._media[media_id] = (
            _main()._tone_wav(_CONSENT_AUDIO_MS),
            _main().AudioFormat.WAV_PCM16,
        )
        audio_url = f"/media/{media_id}"
    return ConsentTextOut(
        version=CONSENT_VERSION,
        language=shown,
        in_your_language=shown == language,
        text=text,
        audio_url=audio_url,
    )


def _status(user: str) -> ConsentStatusOut:
    mine = [c for c in _consents.get(user, []) if c.version == CONSENT_VERSION]
    if not mine:
        return ConsentStatusOut(current_version=CONSENT_VERSION, accepted=False)
    first = mine[0]  # the first agreement stands
    return ConsentStatusOut(
        current_version=CONSENT_VERSION,
        accepted=True,
        accepted_version=first.version,
        accepted_language=first.language,
        accepted_at=first.accepted_at,
    )


@router.get("/me/consent", response_model=ConsentStatusOut)
def my_consent(user: str = Depends(_person)) -> ConsentStatusOut:
    return _status(user)


@router.post("/me/consent", response_model=ConsentStatusOut, status_code=201)
def accept_consent(body: ConsentAccept, user: str = Depends(_person)) -> ConsentStatusOut:
    if body.version != CONSENT_VERSION:
        raise HTTPException(
            status_code=409, detail="The wording has changed: read the current version first"
        )
    if not _status(user).accepted:
        _consents.setdefault(user, []).append(
            ExportConsent(version=body.version, language=body.language, accepted_at=_now())
        )
    return _status(user)


# --- erasure -------------------------------------------------------------------------------------


def _request_out(record: ErasureRecord) -> ErasureRequestOut:
    return ErasureRequestOut(
        id=record.id,
        status=record.status,
        reason=record.reason,
        requested_at=record.requested_at,
        decided_at=record.decided_at,
        decision_note=record.decision_note,
    )


def _latest(user: str) -> ErasureRecord | None:
    mine = [r for rid, r in _erasures.items() if _requested_by[rid] == user]
    return max(mine, key=lambda r: r.requested_at) if mine else None


def _messages_by(user: str) -> list:
    return [m for batch in _main()._messages.values() for m in batch if m.author_id == user]


@router.post("/me/erasure-request", response_model=ErasureRequestOut, status_code=201)
def ask_to_be_erased(
    body: ErasureRequestCreate,
    user: str = Depends(_person),
    x_mock_role: str | None = Header(default=None),
) -> ErasureRequestOut:
    latest = _latest(user)
    if latest is not None and latest.status is ErasureStatus.PENDING:
        raise HTTPException(status_code=409, detail="You already have a request waiting")
    main = _main()
    record = ErasureRecord(
        id=uuid.uuid4(),
        user_id=_uid(user),
        user_display_name=user,
        user_language=(
            main._settings.get(user) or UserSettingsOut(preferred_language="te", tts_on=True)
        ).preferred_language,
        status=ErasureStatus.PENDING,
        reason=body.reason,
        requested_at=_now(),
    )
    _erasures[record.id] = record
    _requested_by[record.id] = user
    _requester_role[record.id] = (x_mock_role or "elder").lower()
    return _request_out(record)


@router.get("/me/erasure-request", response_model=ErasureRequestOut)
def my_erasure_request(user: str = Depends(_person)) -> ErasureRequestOut:
    latest = _latest(user)
    if latest is None:
        raise HTTPException(status_code=404, detail="You have not asked for this")
    return _request_out(latest)


@router.delete("/me/erasure-request", response_model=ErasureRequestOut)
def withdraw_erasure_request(user: str = Depends(_person)) -> ErasureRequestOut:
    latest = _latest(user)
    if latest is None or latest.status is not ErasureStatus.PENDING:
        raise HTTPException(status_code=409, detail="There is no waiting request to withdraw")
    withdrawn = latest.model_copy(update={"status": ErasureStatus.WITHDRAWN, "decided_at": _now()})
    _erasures[latest.id] = withdrawn
    return _request_out(withdrawn)


def _impact(user: str) -> ErasureImpact:
    mine = _messages_by(user)
    return ErasureImpact(
        messages=len(mine),
        voice_notes=sum(1 for m in mine if m.kind is MessageKind.VOICE),
        questions=0,
        suggestions=0,
        circles=0,
    )


@router.get("/admin/erasure-requests", response_model=ErasureQueueOut)
def erasure_queue(
    status: ErasureStatus = ErasureStatus.PENDING,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    _admin: str = Depends(mock_admin._require_admin),
) -> ErasureQueueOut:
    rows = sorted(
        (r for r in _erasures.values() if r.status is status),
        key=lambda r: (r.requested_at, str(r.id)),
    )
    if cursor is not None:
        try:
            after = uuid.UUID(cursor)
        except ValueError:
            raise HTTPException(status_code=422, detail="Bad cursor") from None
        ids = [r.id for r in rows]
        if after in ids:
            rows = rows[ids.index(after) + 1 :]
    page = rows[:limit]
    items = [
        ErasureQueueItem(
            request=r,
            impact=_impact(_requested_by[r.id])
            if r.status is not ErasureStatus.COMPLETED
            else None,
        )
        for r in page
    ]
    more = len(rows) > limit
    return ErasureQueueOut(items=items, next_cursor=str(page[-1].id) if more and page else None)


@router.post("/admin/erasure-requests/{request_id}/decide", response_model=ErasureDecideOut)
def decide_erasure(
    request_id: uuid.UUID,
    body: ErasureDecideIn,
    admin_id: str = Depends(mock_admin._require_admin),
) -> ErasureDecideOut:
    record = _erasures.get(request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="No such request")
    person = _requested_by[request_id]
    if person == admin_id:
        raise HTTPException(status_code=403, detail="An admin cannot decide their own request")
    if record.status is not ErasureStatus.PENDING:
        raise HTTPException(status_code=409, detail="This request has already been decided")
    now = _now()
    if body.decision == "decline":
        if not (body.note or "").strip():
            raise HTTPException(status_code=422, detail="Say why, for the person to read")
        declined = record.model_copy(
            update={
                "status": ErasureStatus.DECLINED,
                "decided_at": now,
                "decided_by": _uid(admin_id),
                "decision_note": body.note.strip(),
            }
        )
        _erasures[request_id] = declined
        mock_admin._log(
            admin_id,
            AdminActionKind.ERASURE_DECLINE,
            "user",
            _uid(person),
            request_id=str(request_id),
        )
        return ErasureDecideOut(request=declined)

    if _requester_role[request_id] in ("admin", "moderator"):
        raise HTTPException(
            status_code=409, detail="Take the person's role away first, then erase them"
        )
    main = _main()
    mine = _messages_by(person)
    for batch in main._messages.values():
        batch[:] = [m for m in batch if m.author_id != person]
    _erased.add(person)
    completed = record.model_copy(
        update={
            "status": ErasureStatus.COMPLETED,
            "decided_at": now,
            "decided_by": _uid(admin_id),
            "user_display_name": ERASED_DISPLAY_NAME,
            "reason": None,
        }
    )
    _erasures[request_id] = completed
    _consents.pop(person, None)
    mock_admin._log(
        admin_id, AdminActionKind.ERASURE_APPROVE, "user", _uid(person), request_id=str(request_id)
    )
    return ErasureDecideOut(
        request=completed,
        report=ErasureReport(
            messages_erased=len(mine),
            media_files_deleted=sum(1 for m in mine if m.kind is MessageKind.VOICE),
            questions_erased=0,
            suggestions_deleted=0,
            appeals_erased=0,
            memberships_removed=0,
            audit_rows_pseudonymised=0,
        ),
    )


# --- the export ----------------------------------------------------------------------------------


@router.get("/me/export", response_model=MyDataExport)
def export_my_data(user: str = Depends(_person)) -> MyDataExport:
    main = _main()
    settings = main._settings.get(user) or UserSettingsOut(preferred_language="te", tts_on=True)
    messages = []
    for m in _messages_by(user):
        media_id = m.media_ref.uri.removeprefix("media:") if m.media_ref is not None else None
        messages.append(
            ExportMessage(
                id=_uid(m.id),
                kind=m.kind.value,
                status=m.status.value,
                target_type=m.target_type.value,
                target_id=_uid(m.target_id),
                created_at=m.created_at,
                text=m.text,
                transcript=m.transcript,
                transcript_language=m.transcript_language,
                media_id=_uid(media_id) if media_id else None,
            )
        )
    latest = _latest(user)
    return MyDataExport(
        generated_at=_now(),
        profile=ExportProfile(
            id=_uid(user),
            name=user,
            role="elder",
            created_at=_now(),
            settings=settings,
        ),
        consent=_status(user),
        consents=list(_consents.get(user, [])),
        messages=messages,
        erasure_requests=[_request_out(latest)] if latest is not None else [],
        notes=[
            "Messages other people sent to you are theirs, so they are not in this file.",
            "The translations made of your messages for each reader are copies of the same "
            "words, so they are left out.",
            "The mock keeps no circles, appeals, suggestions or questions: the real one does.",
        ],
    )


@router.get("/me/export/archive", response_class=Response)
def export_archive(user: str = Depends(_person)) -> Response:
    media = _main()._media
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(EXPORT_DATA_FILE, export_my_data(user).model_dump_json(indent=2))
        refs = {m.media_ref.uri.removeprefix("media:") for m in _messages_by(user) if m.media_ref}
        for media_id in sorted(refs):
            if media_id in media:
                data, audio_format = media[media_id]
                archive.writestr(recording_name(_uid(media_id), audio_format.value), data)
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{EXPORT_ARCHIVE_NAME}"'},
    )
