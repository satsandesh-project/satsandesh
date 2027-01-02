import re
from enum import Enum

from pydantic import BaseModel, Field, field_validator

CONTRACTS_VERSION = "0.37.0"
"""
Schema-shape version for everything in contracts/chat/. Mirrors
contracts/ai/common.CONTRACTS_VERSION in purpose — bump when any field is
added, renamed, retyped, or removed on a payload here, so a downstream
consumer can tell which shape it is looking at. The two version strings are
independent counters: contracts/ai/ and contracts/chat/ are owned and
evolved on different schedules by different people, so pinning them to one
number would force one package's churn onto the other for no shared benefit.

0.29.0 -> 0.30.0 (Week 15): new payloads for consent and "my data" (contracts/chat/consent.py,
`/consent`, `/me/consent`; contracts/chat/mydata.py, `/me/export`, `/me/erasure-request`,
`/admin/erasure-requests*`). Two new `AdminActionKind` values, `erasure.approve` and
`erasure.decline` (target_type "user"). No existing payload changed.

0.28.1 -> 0.29.0 (Week 14): `UserSettingsOut.data_saver` and `UserSettingsUpdate.data_saver` (the
low-bandwidth switch; false by default, so an older payload still parses).

0.28.0 -> 0.28.1: ModerationQueueItem gained `quarantine_until` (optional; an older payload still
parses), so the console shows the real time left.

0.35.0 -> 0.37.0: new payloads for the well-being check-in and japa counter
(contracts/chat/checkin.py, `/checkin*`, `/japa*`). No existing payload changed. 0.36.0 is taken
by an open PR (#298, the seva board).

0.28.0 -> 0.35.0 (Week 15): new payloads for the Pranam Wall (contracts/chat/pranams.py,
`/pranams/*`). No existing payload changed. 0.28.1 to 0.34.0 are taken by open PRs.

0.27.0 -> 0.28.0 (Week 13): new payloads for appeals and the 72-hour quarantine
(contracts/chat/appeals.py, `/messages/{id}/appeal`, `/moderation/appeals*`). MessageOut gained
`quarantine_until` and `appeal_status` (author-only, optional; an older payload still parses).

0.11.0 -> 0.12.0 (Week 11): new payloads for bhajan karaoke sessions
(contracts/chat/karaoke.py, `/karaoke/*`). No existing payload changed.

0.10.0 -> 0.11.0 (Week 9): four new `AdminActionKind` values for the satsang
broadcast -- `session.create`, `session.cancel`, `session.rotate_key`,
`session.end` -- and "session" as an `AdminActionOut.target_type`. No existing
payload changed.

0.9.0 -> 0.10.0 (Week 9): new payloads for the scheduled satsang broadcast
(contracts/chat/satsang.py, `/sessions*`). No existing payload changed.

0.8.0 -> 0.9.0 (Week 9): new payloads for bhajan rooms with floor control
(contracts/chat/rooms.py, `/rooms/*`). No existing payload changed.

0.7.0 -> 0.8.0 (Week 9): new payloads for the single-use sign-in claim
(contracts/chat/claims.py, `POST /onboarding/claim`; contracts/chat/admin_org.py
`AdminClaimOut`, `POST /admin/users/{id}/claim`) and one new `AdminActionKind`
value, `user.issue_claim`. No existing payload changed.

0.6.0 -> 0.7.0 (Week 9): new payloads for the organisation admin routes
(contracts/chat/admin_org.py, `/admin/*`). No existing payload changed.

0.5.0 -> 0.6.0 (Week 7): answers to the three questions issue #65 asked of
M4. MessageOut gained `moderation_notice`/`moderation_notice_language`
(author-only) and MessageStatusOut gained `notice_text`/`notice_language`,
so a nudged, held or blocked sender is actually told -- previously
ModerationReviewOut.notice_sent could only ever be false, because nothing
carried a notice. ModerationQueueItem gained `transcript`/
`transcript_language`. All additive and optional; an older payload without
them still parses.

0.1.0 -> 0.2.0 (Week 6): MediaRef gained a required `format` field and a
constrained `uri` shape, and MessageOut gained `media_ref` — see
DECISIONS.md #13-#15 and OPEN_QUESTIONS.md #1 (now closed). No agreed
semver policy yet (OPEN_QUESTIONS.md #6) — this is a visible bump for a
real shape change, not a claim about major-vs-minor.

0.2.0 -> 0.3.0 (Week 7): MessageOut gained `renderings` (additive, defaults
to empty, so an older payload still parses) — see contracts/chat/renderings.py
and DECISIONS.md #16.

0.3.0 -> 0.4.0 (Week 7): MessageOut gained `transcript` / `transcript_language`
(additive, default null) — see DECISIONS.md #17.

0.4.0 -> 0.5.0 (Week 7): new payloads for `GET/PATCH /me/settings`
(contracts/chat/users.py). No existing payload changed.
0.12.0 -> 0.16.0: exemplars (contracts/chat/exemplars.py). 0.13-0.15 are taken by open PRs.

0.16.0 -> 0.17.0: display and notification fields on /me/settings.

0.17.0 -> 0.18.0: GET /admin/metrics (contracts/chat/metrics.py).

0.18.0 -> 0.21.0: REMOVED the bhajan rooms payloads (contracts/chat/rooms.py, `/rooms/*`,
added in 0.9.0). Bhajan karaoke sessions (0.12.0) replace the live rooms; no client ever
shipped against `/rooms/*`. No other payload changed. 0.19-0.20 are taken by open PRs.

0.21.0 -> 0.22.0: new payloads for circle invites (contracts/chat/invites.py,
`/admin/circles/{id}/invites`, `POST /circles/invites/redeem`). No existing
payload changed.

0.22.0 -> 0.23.0: new payloads for Thought for the Day (contracts/chat/thoughts.py).
No existing payload changed.

0.23.0 -> 0.24.0 (Week 11): new payload `SongUpdate` for `PUT /karaoke/songs/{id}` (an
organiser changes a song's title, lyrics and length after it was added). `SongCreate` now
shares its rules through a base class; its shape did not change. No other payload changed.

0.24.0 -> 0.25.0 (Week 11): new payloads for a listener's question to the speaker during a live
satsang (contracts/chat/satsang.py, `/sessions/{id}/questions*`): `QuestionCreate`, `QuestionOut`,
`QuestionList`, `QuestionAskerOut`, `QuestionAskerList` and their status types. No existing payload
changed. 0.27.0 is taken by the weekly digest (#233), 0.26.0 by voice commands (#238).

0.25.0 -> 0.26.0: new payloads for voice commands (contracts/chat/voice.py, `/voice-command*`).
No existing payload changed. 0.27.0 is taken
by the weekly digest (#233); a version never goes back.

0.26.0 -> 0.27.0: GET /admin/digest, a PDF (contracts/chat/digest.py). No existing payload
changed; its models are a query and the content the PDF is built from, not JSON responses.

0.27.0 -> 0.31.0 (Week 13): new payloads for setting an elder up from a family member's phone
(contracts/chat/family.py, `POST /onboarding/family`, `.../{id}/photo`, `.../{id}/claim`) and for
photos and the people you may see (contracts/chat/people.py, `/people`, `/people/photo/{id}`,
`/me/photo`). No existing payload changed. 0.28.0 to 0.30.0 are taken by open PRs (#253 and #264
both claim 0.28.0; #268 and #272 0.29.0; #273 0.30.0): whichever of them merges after this
renumbers.

0.28.0 -> 0.33.0 (Week 12): new payloads for the speaker's translated cards
(contracts/chat/satsang.py, `/sessions/{id}/captions*`): `CaptionCardCreate`,
`CaptionCardPosterOut`, `CaptionCardPosterList`, `CaptionCardOut`, `CaptionCurrentOut`,
`CaptionRenderingOut` and their status types. No existing payload changed. This was written as
0.28.0, which #264 (appeals) took first; 0.29.0 (#268), 0.30.0 (#273), 0.31.0 (#285) and 0.32.0
(festival events) are claimed by open work, so it takes the next number after those.
"""


class VersionedModel(BaseModel):
    """Base for every chat payload that travels over the wire on its own —
    HTTP request/response bodies and WS frame `data` payloads. Nested value
    objects (MediaRef) don't get their own stamp; see DECISIONS.md, same
    reasoning as contracts/ai/common.py's VersionedModel."""

    contract_version: str = CONTRACTS_VERSION


class TargetType(str, Enum):
    """Discriminant for the polymorphic (target_type, target_id) pair used
    everywhere a message needs to say who/what it's addressed to. See
    DECISIONS.md #1 for why this is a type+id pair rather than two nullable
    columns."""

    USER = "user"
    CIRCLE = "circle"


class MessageKind(str, Enum):
    TEXT = "text"
    VOICE = "voice"


class MessageStatus(str, Enum):
    """Chat-level delivery lifecycle, not a moderation label — see
    DECISIONS.md #6 for why this is a separate enum from anything in
    contracts/ai/moderation.py.

    SENT and CANCELLED restored here after being lost when PR #18 swapped
    the active gateway and reverted this file to an older state along
    with it -- see docs/OWNERSHIP.md and docs/BACKBONE_DECISION_BRIEF.md.
    Both are real states services/gateway/app/messages.py and app/undo.py
    already assume: PENDING -> SENT happens when app/undo.py's 30-second
    window elapses and the message actually fans out (see
    schedule_fan_out); PENDING -> CANCELLED is the undo path itself. The
    Postgres CHECK constraint on messages.status (migration
    ee7195a99a19) already includes both values -- this enum not matching
    the DB is exactly the kind of drift that made the app crash with an
    AttributeError deep inside a background task, silently, per M1's
    report."""

    PENDING = "pending"
    SENT = "sent"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    HELD = "held"
    BLOCKED = "blocked"
    FAILED = "failed"


class AudioFormat(str, Enum):
    """Deliberately a separate enum from contracts.ai.common.AudioFormat, not
    an import of it — same reasoning as MessageStatus vs
    contracts.ai.moderation.ModerationAction (DECISIONS.md #6), on top of
    DECISIONS.md #5's blanket "no import" rule. Values match
    contracts.ai.common.AudioFormat's three one-for-one (WAV_PCM16, OGG_OPUS,
    MP3), plus WEBM_OPUS, which contracts/ai/ does not have yet: it's what a
    browser's MediaRecorder actually produces in Chrome/Edge
    (`audio/webm;codecs=opus`), not the Ogg container contracts/ai/'s ASR
    service currently expects. See OPEN_QUESTIONS.md #9 for the open,
    cross-lane question this leaves — whether contracts/ai/ eventually gains
    its own WEBM_OPUS value, or whether a transcode step normalizes it before
    the AI pipeline ever sees it."""

    WEBM_OPUS = "webm_opus"
    OGG_OPUS = "ogg_opus"
    WAV_PCM16 = "wav_pcm16"
    MP3 = "mp3"


_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:\S+$")


def validate_media_uri(value: str) -> str:
    """Shared by MediaRef (below) and MediaUploadOut (media.py) so the two
    don't drift into checking the shape differently -- both describe the
    same "where does the audio live" concept, one as a value nested in a
    message, the other as a fresh upload response. See MediaRef's own
    docstring for what this does and does not constrain."""
    if not _URI_SCHEME_RE.match(value):
        raise ValueError(
            "uri must be a scheme-qualified URI (e.g. 'media:<id>', "
            "'s3://bucket/key') -- a bare filename or path doesn't say "
            "where a stored artifact actually lives"
        )
    return value


class MediaRef(BaseModel):
    """A reference to stored media, never embedded bytes — same reasoning as
    contracts/ai/common.AudioRef, but deliberately not that type. See
    DECISIONS.md #5 for why contracts/chat/ does not import contracts/ai/.

    `uri` is constrained to a scheme-qualified shape (`<scheme>:...`) rather
    than left a bare string — see DECISIONS.md #13 for why this doesn't pick
    a specific scheme (no hostname, bucket, or local-path shape baked in) and
    what "media:<id>", this package's own indirection scheme, means.
    `format` is required, not inferred from the bytes — same "declared, not
    sniffed" philosophy as contracts.ai.common.AudioRef.format and
    MessageIn.kind; see DECISIONS.md #14."""

    uri: str
    format: AudioFormat
    duration_ms: int | None = Field(default=None, ge=0)

    @field_validator("uri")
    @classmethod
    def _uri_must_be_scheme_qualified(cls, value: str) -> str:
        return validate_media_uri(value)
