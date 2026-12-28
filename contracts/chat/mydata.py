"""My data: see all that is held about you, and ask for it to be erased (DPDP Act 2023, §15).

    GET    /me/export                           the person        -> MyDataExport
    GET    /me/export/archive                   the person        -> a zip file (see below)
    POST   /me/erasure-request                  the person        -> ErasureRequestOut (201)
    GET    /me/erasure-request                  the person        -> ErasureRequestOut (latest)
    DELETE /me/erasure-request                  the person        -> ErasureRequestOut (withdrawn)
    GET    /admin/erasure-requests?status=...   an admin          -> ErasureQueueOut
    POST   /admin/erasure-requests/{id}/decide  an admin          -> ErasureDecideOut

**The archive** is what the person downloads: one zip holding `EXPORT_DATA_FILE` (the same
`MyDataExport`, as JSON) and their voice recordings, one file each, named by `recording_name`. A
voice message's `media_id` in the JSON names its file. The recordings are the ones the person made;
the spoken translations made for readers are not theirs and are left out. A recording that is no
longer stored (old audio is deleted) is simply absent, and the JSON still lists the message.

**Erasing a person** (what `approve` does, in one transaction, then the audio files):

- the account is disabled for good: its token no longer signs in, and the name becomes
  `ERASED_DISPLAY_NAME`, the photo is dropped, and so are its push subscriptions, its invites, its
  claims, its circle memberships and its Thought for the Day deliveries;
- everything the person WROTE or SAID is deleted: the text, the transcript, the English pivot, the
  voice note's audio (file and row) and every rendering and its audio, on every message they sent;
  the same for their satsang questions, their bhajan suggestions and the words of their appeals;
- what stays, because other people or the organisation need it: the bare message rows (who, to
  whom, when, as deleted stubs, so threads and counts hold), the moderation trail (it holds no
  message text), the admin audit log, and every message OTHER people sent to this person (those
  are the senders'; the person simply can no longer read them);
- the audit log is pseudonymised, not deleted: rows keep their action and time, and any name in a
  row's details is replaced. A row never names the erased person again.

What the gateway enforces:

- **the five `/me/...` routes above need a signed token** (403 `NEEDS_SIGN_IN_DETAIL`). With the
  legacy sign-in the id is the token and other members can see ids, so anyone could otherwise
  download a person's data or ask for their erasure. Consent is not affected;
- only the person asks; one request may be pending at a time (409); a request is withdrawn by the
  person only while it is pending;
- only an admin decides, never on their own request (403), and only while it is pending (409);
- a person who is an admin or a moderator cannot be erased until the organisation has taken the role
  away (409), so the organisation cannot lock itself out by accident;
- `approve` is final and has no undo: there is no "restore". The console says so before the click;
- the person is told the outcome on the durable record (`GET /me/erasure-request`) while they still
  have an account: a decline, or a withdrawal. An APPROVAL ends the account, so the person's next
  request with their old token is a 401 `ACCOUNT_REMOVED_DETAIL`. A client says the data was
  removed, and forgets the person, on that detail ONLY: any other 401 or 403 (an expired token,
  a proxy) says nothing about the account;
- the satsang questions the person asked are emptied (the words are replaced, never the row) and a
  question still waiting is withdrawn, so it leaves the speaker's queue.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from contracts.chat.common import VersionedModel
from contracts.chat.consent import ConsentStatusOut
from contracts.chat.renderings import LANGUAGE_PATTERN
from contracts.chat.users import UserSettingsOut

NEEDS_SIGN_IN_DETAIL = "This needs a proper sign-in"
ACCOUNT_REMOVED_DETAIL = "This account was removed"

ERASED_DISPLAY_NAME = "Removed user"
"""What every place that shows a name shows for a person who was erased."""

ERASURE_REASON_MAX = 1000
DECISION_NOTE_MAX = 2000

EXPORT_DATA_FILE = "my-data.json"
EXPORT_ARCHIVE_NAME = "satsandesh-my-data.zip"
_EXTENSIONS = {"webm_opus": "webm", "ogg_opus": "ogg", "wav_pcm16": "wav", "mp3": "mp3"}


def recording_name(media_id: uuid.UUID, audio_format: str) -> str:
    """Where a recording sits inside the archive."""
    return f"recordings/{media_id}.{_EXTENSIONS.get(audio_format, 'audio')}"


class ErasureStatus(str, Enum):
    """`pending` waits for an admin. `completed`: approved, and the data is gone. `declined`: an
    admin said no (the note says why). `withdrawn`: the person changed their mind first."""

    PENDING = "pending"
    COMPLETED = "completed"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


class ErasureRequestCreate(VersionedModel):
    """Request body for `POST /me/erasure-request`. The reason is optional: nobody has to explain
    why they want their own data gone."""

    reason: str | None = Field(default=None, max_length=ERASURE_REASON_MAX)


class ErasureRequestOut(VersionedModel):
    """What the PERSON sees. `decision_note` is the admin's note when they declined, written for
    the person (the console says so where the note is typed)."""

    id: uuid.UUID
    status: ErasureStatus
    reason: str | None = None
    requested_at: datetime
    decided_at: datetime | None = Field(default=None, description="Null while pending.")
    decision_note: str | None = None


class ErasureRecord(BaseModel):
    """One request as the console sees it. Not a wire payload of its own (nested below).

    `user_display_name` is the person's name while the request is pending and
    `ERASED_DISPLAY_NAME` once it is completed. `reason` is cleared when the request completes: it
    is the person's own words, and the person is gone."""

    id: uuid.UUID
    user_id: uuid.UUID
    user_display_name: str
    user_language: str = Field(pattern=LANGUAGE_PATTERN)
    status: ErasureStatus
    reason: str | None = None
    requested_at: datetime
    decided_at: datetime | None = None
    decided_by: uuid.UUID | None = None
    decision_note: str | None = Field(default=None, max_length=DECISION_NOTE_MAX)


class ErasureImpact(BaseModel):
    """What approving would delete, counted now, so the admin decides knowing the size of it.
    Counts only: no text, so the console never reads the person's messages to decide."""

    messages: int = Field(ge=0, description="Messages they sent that still hold content.")
    voice_notes: int = Field(ge=0, description="Their voice notes, and each one's audio.")
    questions: int = Field(ge=0, description="Satsang questions they asked.")
    suggestions: int = Field(ge=0, description="Bhajan suggestions they made.")
    circles: int = Field(ge=0, description="Circles they belong to.")


class ErasureReport(BaseModel):
    """What an approval actually removed. Counts, never content."""

    messages_erased: int = Field(ge=0)
    media_files_deleted: int = Field(ge=0)
    questions_erased: int = Field(ge=0)
    suggestions_deleted: int = Field(ge=0)
    appeals_erased: int = Field(ge=0)
    memberships_removed: int = Field(ge=0)
    audit_rows_pseudonymised: int = Field(ge=0)


class ErasureQueueItem(BaseModel):
    request: ErasureRecord
    impact: ErasureImpact | None = Field(
        default=None, description="Null once completed: there is nothing left to count."
    )


class ErasureQueueOut(VersionedModel):
    """Response body for `GET /admin/erasure-requests`, oldest first, cursor-paginated."""

    items: list[ErasureQueueItem]
    next_cursor: str | None = Field(
        default=None, description="Opaque. Absent when this is the last page."
    )


class ErasureDecideIn(VersionedModel):
    """Request body for `POST /admin/erasure-requests/{id}/decide`."""

    decision: Literal["approve", "decline"]
    note: str | None = Field(
        default=None,
        max_length=DECISION_NOTE_MAX,
        description="For `decline`: required, and shown to the person (so write it for them). "
        "For `approve`: ignored.",
    )


class ErasureDecideOut(VersionedModel):
    """Response body for a decision: the request as it now stands, and for an approval what was
    removed (null for a decline)."""

    request: ErasureRecord
    report: ErasureReport | None = None


# --- the export ----------------------------------------------------------------------------------


class ExportProfile(BaseModel):
    id: uuid.UUID
    name: str
    photo: str | None = None
    role: str
    created_at: datetime
    settings: UserSettingsOut


class ExportConsent(BaseModel):
    version: str
    language: str = Field(pattern=LANGUAGE_PATTERN)
    accepted_at: datetime


class ExportMembership(BaseModel):
    circle_id: uuid.UUID
    circle_name: str
    role: str
    joined_at: datetime


class ExportMessage(BaseModel):
    """A message the person SENT. `text` is null for a voice note (see `transcript`) and for one
    whose content was deleted (`content_deleted`, e.g. a held message after 72 hours)."""

    id: uuid.UUID
    kind: str
    status: str
    target_type: str
    target_id: uuid.UUID
    created_at: datetime
    text: str | None = None
    transcript: str | None = None
    transcript_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    pivot_text_en: str | None = None
    media_id: uuid.UUID | None = Field(
        default=None, description="The voice note, fetched with `GET /media/{id}`."
    )
    media_duration_ms: int | None = None
    content_deleted: bool = False


class ExportAppeal(BaseModel):
    id: uuid.UUID
    message_id: uuid.UUID
    status: str
    reason: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class ExportSuggestion(BaseModel):
    id: uuid.UUID
    title: str
    note: str
    status: str
    created_at: datetime


class ExportQuestion(BaseModel):
    id: uuid.UUID
    session_id: uuid.UUID
    kind: str
    status: str
    text: str | None = None
    created_at: datetime


class MyDataExport(VersionedModel):
    """Response body for `GET /me/export`: everything held about the person, as JSON, so they (or
    a family member) can keep a copy. It is only ever the signed-in person's own.

    `notes` says in plain words what is not here and why, so the file cannot be read as complete
    when it is not: messages other people sent to the person are theirs (the senders'); the
    machine translations of the person's messages, made for each reader, are copies of the same
    words and are left out; the moderation trail and the admin audit log are the organisation's
    records and hold no message text."""

    generated_at: datetime
    profile: ExportProfile
    consent: ConsentStatusOut
    consents: list[ExportConsent] = Field(default_factory=list)
    memberships: list[ExportMembership] = Field(default_factory=list)
    messages: list[ExportMessage] = Field(default_factory=list)
    appeals: list[ExportAppeal] = Field(default_factory=list)
    suggestions: list[ExportSuggestion] = Field(default_factory=list)
    questions: list[ExportQuestion] = Field(default_factory=list)
    erasure_requests: list[ErasureRequestOut] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
