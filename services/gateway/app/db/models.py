"""SQLAlchemy 2.0 models for docs/SCHEMA_DRAFT.md's `users`, `circles`,
`memberships`, `conversations`, and `messages` tables.

Every column, type, nullability, default, `CHECK`, `UNIQUE`, and FK
`ON DELETE` clause here is meant to match that document exactly, as
resolved by the team's Week 2 schema review. Where a comment cites a
"design question" or index number, it's pointing at the specific section of
`docs/SCHEMA_DRAFT.md` that section of DDL implements, so a future reader
doesn't have to reverse-engineer why a constraint exists.

One FK detail the schema doc left unresolved: `ON DELETE` behavior for
`messages.target_user_id`, `messages.target_circle_id`, and
`conversations.user_a`/`user_b`. All four are set to `RESTRICT` here,
matching the doc's own established pattern for every other FK to `users.id`
(`circles.created_by`, `memberships.user_id`, `messages.author_id`) — the
one exception in the whole schema is `memberships.circle_id`, which
`CASCADE`s because a membership can't outlive its circle.
"""

import uuid
from datetime import date, datetime, time

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.id import generate_uuid7


class User(Base):
    """docs/SCHEMA_DRAFT.md `users` table."""

    __tablename__ = "users"
    __table_args__ = (
        # `users` table, `role` column — the global/site role. Deliberately
        # the same vocabulary as Membership.role's per-circle role below,
        # different scope; see the schema doc's note on that.
        sa.CheckConstraint("role IN ('elder', 'moderator', 'admin')", name="ck_users_role"),
        sa.CheckConstraint("font_scale BETWEEN 100 AND 200", name="ck_users_font_scale"),
        sa.CheckConstraint(
            "thought_delivery_hour BETWEEN 0 AND 23", name="ck_users_thought_delivery_hour"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    photo: Mapped[str | None] = mapped_column(sa.Text)
    preferred_language: Mapped[str] = mapped_column(sa.Text, nullable=False)
    tts_on: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.text("true"))
    role: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'elder'"))
    # The hour (the person's own time zone) at which Thought for the Day is pushed to them.
    thought_delivery_hour: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("7")
    )
    # IANA zone name (e.g. "Asia/Kolkata"), never a UTC offset — design
    # question #4. No DB-level format constraint (Postgres has no built-in
    # domain for it); validate at the application layer later.
    timezone: Mapped[str | None] = mapped_column(sa.Text)
    # Week 3 Phase 7: wall-clock time-of-day only, no UTC offset attached —
    # interpreted against `timezone` above at push-check time (via
    # zoneinfo), not stored pre-converted to UTC, so the window stays
    # correct across DST transitions the same way design question #4
    # already reasons about for `timezone` itself. NULL means "not set by
    # this user yet"; the application-layer quiet-hours check falls back
    # to a fixed default window in that case — not a DB server_default,
    # since "unset" and "explicitly set to the default" are meaningfully
    # different states worth keeping distinguishable.
    quiet_hours_start: Mapped[time | None] = mapped_column(sa.Time)
    quiet_hours_end: Mapped[time | None] = mapped_column(sa.Time)
    # Elder display and notification settings (proposal 7.5). A default for everyone, so a
    # user who never opens the Settings page sees the app exactly as before.
    high_contrast: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.false()
    )
    font_scale: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("100")
    )
    # Low-bandwidth mode (Week 14): the elder app skips pre-downloading audio and shrinks pictures.
    data_saver: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    # Week 15: set when an admin approved the person's request to be erased. The account is then
    # closed for good (app/auth.py refuses its token) and the name and photo are gone
    # (app/erasure.py). The row itself stays: other tables point at it.
    erased_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    notify_direct: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.true()
    )
    notify_circle: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.true()
    )
    notify_announcements: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.true()
    )
    notify_satsang: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.true()
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class Circle(Base):
    """docs/SCHEMA_DRAFT.md `circles` table."""

    __tablename__ = "circles"
    __table_args__ = (
        # 'group' (any member posts) vs 'announcement' (moderator/admin-only
        # posting, everyone reads) -- contracts/chat/circles.py::CircleKind.
        # server_default keeps every pre-existing row a plain group circle,
        # matching its actual behavior before this column existed.
        sa.CheckConstraint("kind IN ('group', 'announcement')", name="ck_circles_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    kind: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'group'"))
    created_by: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class Membership(Base):
    """docs/SCHEMA_DRAFT.md `memberships` table. Composite primary key
    `(circle_id, user_id)`, deliberately no separate `id` column —
    `contracts/chat/circles.py::Membership` has no `id` field on the wire,
    so storage shouldn't invent one the API never exposes."""

    __tablename__ = "memberships"
    __table_args__ = (
        sa.CheckConstraint("role IN ('member', 'moderator', 'admin')", name="ck_memberships_role"),
    )

    circle_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("circles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    role: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'member'"))
    joined_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class Conversation(Base):
    """docs/SCHEMA_DRAFT.md design question #1a, option (ii): a real table
    for DM (two-party) conversation identity, instead of a deterministic
    UUIDv5 hash over the sorted pair. Canonical ordering (`user_a < user_b`)
    is enforced at the DB level so "two different ids for the same pair" is
    structurally impossible, rather than depending on every future writer
    sorting the pair identically forever."""

    __tablename__ = "conversations"
    __table_args__ = (
        sa.CheckConstraint("user_a < user_b", name="ck_conversations_canonical_order"),
        sa.UniqueConstraint("user_a", "user_b", name="uq_conversations_user_pair"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    user_a: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    user_b: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class Message(Base):
    """docs/SCHEMA_DRAFT.md `messages` table."""

    __tablename__ = "messages"
    __table_args__ = (
        # `messages` Indexes #2 / Constraints — the idempotency guarantee
        # contracts/chat/README.md design decision #2 promises.
        sa.UniqueConstraint("author_id", "client_msg_id", name="uq_messages_author_client_msg_id"),
        sa.CheckConstraint("target_type IN ('user', 'circle')", name="ck_messages_target_type"),
        sa.CheckConstraint("kind IN ('text', 'voice')", name="ck_messages_kind"),
        # Week 4 Phase 8: 'sent' and 'cancelled' added for the 30-second
        # undo window (see app/undo.py) — 'sent' marks a message that
        # cleared the window and fanned out for real, 'cancelled' one the
        # author undid within it. Matches contracts/chat/common.py's
        # MessageStatus enum exactly, same as every other value here.
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'held', 'blocked', 'failed', 'sent', 'cancelled')",
            name="ck_messages_status",
        ),
        # `messages` Constraints — mirrors MessageIn's model_validator
        # (contracts/chat/messages.py) at the storage layer, so a write
        # that bypasses the Pydantic boundary can't create a "voice message
        # with no audio" state.
        sa.CheckConstraint(
            "purged_at IS NOT NULL "
            "OR (kind = 'text' AND text IS NOT NULL) "
            "OR (kind = 'voice' AND original_media_ref IS NOT NULL)",
            name="ck_messages_kind_payload",
        ),
        # Week 6: media_format mirrors media_objects.format's own allowed
        # values (ck_media_format) -- nullable because it's only ever set
        # alongside media_object_id, for a voice message whose media_ref
        # resolved to a real, owned media_objects row at write time (see
        # app/db/repository.py::resolve_owned_media_object). A row that
        # predates this validation, or a voice message whose media_ref
        # never resolved, leaves both NULL.
        sa.CheckConstraint(
            "media_format IS NULL OR media_format IN ('webm_opus', 'ogg_opus', 'wav_pcm16', 'mp3')",
            name="ck_messages_media_format",
        ),
        # Week 7: the pipeline's transcript of a voice note, and its language
        # (mirrors contracts/chat/messages.py::MessageOut's rules): both or
        # neither, voice only, non-empty, bare primary-subtag language.
        sa.CheckConstraint(
            "(transcript IS NULL) = (transcript_language IS NULL)",
            name="ck_messages_transcript_pair",
        ),
        sa.CheckConstraint(
            "transcript IS NULL OR kind = 'voice'", name="ck_messages_transcript_voice_only"
        ),
        sa.CheckConstraint(
            "transcript IS NULL OR length(transcript) > 0", name="ck_messages_transcript_nonempty"
        ),
        sa.CheckConstraint(
            "transcript_language IS NULL OR transcript_language ~ '^[a-z]{2,3}$'",
            name="ck_messages_transcript_language",
        ),
        # Week 7 Phase 5: where the message is in the orchestrator pipeline
        # (ORCHESTRATOR_DESIGN.md #1). NULL = no pipeline (the default, every
        # existing row); 'pending' holds delivery back (fan_out_message waits);
        # 'complete'/'failed' release it.
        sa.CheckConstraint(
            "pipeline_state IS NULL OR pipeline_state IN ('pending', 'complete', 'failed')",
            name="ck_messages_pipeline_state",
        ),
        # design question #1, option (b): exactly one of the two target FKs
        # is populated, matching target_type.
        sa.CheckConstraint(
            "num_nonnulls(target_user_id, target_circle_id) = 1",
            name="ck_messages_target_exactly_one",
        ),
        # design question #1a: ties conversation_id to target_circle_id for
        # circle messages, the one case a direct DB-level comparison is
        # possible (no equivalent constraint exists for the DM case — see
        # the schema doc for why conversation_id can't carry a real FK).
        sa.CheckConstraint(
            "target_type <> 'circle' OR conversation_id = target_circle_id",
            name="ck_messages_conversation_id_matches_circle",
        ),
        # `messages` Indexes #3 — partial, backs the sync query. Partial on
        # `deleted_at IS NULL` because design question #2 puts that filter
        # on every list/sync query anyway, so a soft-deleted row's index
        # entry can be dropped for good instead of kept for a filter to
        # discard on every future scan.
        sa.Index(
            "ix_messages_conversation_id_id_not_deleted",
            "conversation_id",
            "id",
            postgresql_where=sa.text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    client_msg_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    target_circle_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("circles.id", ondelete="RESTRICT")
    )
    # The sync/storage grouping key — not the same thing as target_id on
    # the wire. No FK: a single column can't REFERENCES two different
    # tables conditionally on target_type in plain Postgres. Correctness
    # for a DM comes from the service-layer write path (resolve-or-create
    # against `conversations` in the same transaction as the insert), not
    # a declarative constraint — see design question #1a.
    conversation_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(sa.Text, nullable=False)
    text: Mapped[str | None] = mapped_column(sa.Text)
    pivot_text_en: Mapped[str | None] = mapped_column(sa.Text)
    # Week 7: what the ASR heard, in the sender's own language (voice only).
    # Stored while the message is still `pending`, exposed on the wire only
    # once it is out (app/messages.py::message_to_out). See
    # app/db/renderings.py for why writes stop at delivery.
    transcript: Mapped[str | None] = mapped_column(sa.Text)
    transcript_language: Mapped[str | None] = mapped_column(sa.Text)
    pipeline_state: Mapped[str | None] = mapped_column(sa.Text)
    original_media_ref: Mapped[str | None] = mapped_column(sa.Text)
    media_duration_ms: Mapped[int | None] = mapped_column(sa.Integer)
    # Week 6: the real link original_media_ref never had -- see
    # MediaObject's own docstring, which named this exact gap as "separate,
    # later work" when media_objects was first added. ON DELETE SET NULL,
    # not RESTRICT: app/retention.py's sweeper does a real DELETE on an
    # expired media_objects row, and a message that once referenced it must
    # not block that delete (nor should the message itself vanish -- this
    # is the one column that goes NULL, everything else on the row is
    # untouched). That SET NULL is also the read-side signal
    # message_to_out uses to decide whether to return a media_ref at
    # all: NULL here means "no live audio," whether that's because this
    # reference never resolved to begin with or because it did and was
    # later swept -- a client can't tell those two apart from this field
    # alone, and per app/retention.py's own docstring, shouldn't need to:
    # either way there's nothing to play.
    #
    # original_media_ref (above) is deliberately NOT replaced by this --
    # it stays the permanent, unedited record of whatever URI the client
    # actually sent, including for a row where this column is NULL because
    # nothing ever resolved. Nothing here forces the two to agree after
    # the fact.
    media_object_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    media_format: Mapped[str | None] = mapped_column(sa.Text)
    source_lang: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(
        sa.Text, nullable=False, server_default=sa.text("'pending'")
    )
    # Set once at insert to created_at + the current undo-window policy;
    # never mutated afterward. Nothing reads this yet — design question #7,
    # for Week 4. NULL for message types/paths that don't support undo.
    undo_expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    # Appeals and the 72-hour quarantine (app/appeals.py): set by set_message_status when a
    # message becomes held or blocked (72 hours on), cleared when it is released. Past it, with
    # no open appeal, app/quarantine.py purges the content: `purged_at` says so, and the text,
    # transcript, audio and renderings are gone while the row and its moderation trail stay.
    quarantine_until: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    purged_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class MessageDelivery(Base):
    """Per-recipient delivery confirmation for a CIRCLE message -- the
    N-recipient counterpart to `messages.status`'s single-value
    'delivered' transition, which only ever meant one well-defined DM
    recipient (see app/ws.py's `_handle_message_delivered`) and doesn't
    translate to a message with multiple recipients. Raised as an open
    question on PR #16 once circles became a real, working feature (#32):
    what "delivered" even means for N people is a product decision, not
    an implementation one -- the one made here is an aggregate count
    (delivered_count / member_count), not "first confirms" or "all must
    confirm," since a partial count is still genuinely useful information
    and doesn't force the UI to wait on the slowest or laggiest member.

    Deliberately a separate table, not a mutation of `messages.status`:
    that column stays the sender-side pending/sent/cancelled lifecycle
    for every message, circle or DM, unchanged by this feature -- setting
    it to 'delivered' for a circle message would misrepresent a partial
    count as if the message were fully delivered to everyone.

    Composite PK (message_id, user_id): idempotent by construction, same
    reasoning as `messages`'s own client_msg_id uniqueness -- a duplicate
    ack from the same member (a retry, or a second device) hits the PK
    conflict and is a no-op, not a second row or a double count.
    """

    __tablename__ = "message_deliveries"

    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("messages.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    delivered_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class MediaObject(Base):
    """Week 6: a stored voice-note upload -- backs `contracts/chat/media.py`'s
    `MediaUploadOut` and `contracts/chat/common.py`'s `MediaRef.format`
    (see that file for the four allowed values, mirrored here in
    `ck_media_format`). One row per distinct uploaded file; the actual
    bytes live in whatever `app/media_storage.py`'s `MediaStorage`
    interface backs (local disk for now -- see app/media_storage.py's own
    module docstring) at a path derived purely from `id`, never stored as
    a separate column here, so there's exactly one source of truth for
    where a given object's bytes are.

    Referenced by `messages.media_object_id` (Week 6, later phase) --
    `messages.original_media_ref`, this table's precursor, stays a plain
    text URI column regardless, kept as the permanent unedited record of
    whatever a client actually sent, including for a row the FK could
    never resolve. See that column's own comment in `Message` for the
    ON DELETE SET NULL reasoning: a row here being deleted (by
    app/retention.py's sweeper) must never be blocked by, or cascade
    into deleting, a message that once referenced it.

    `(author_id, sha256_hex)` is the idempotency key: the SAME author
    re-uploading the SAME bytes (a retry after a dropped ack -- expected
    to happen constantly on the elder pilot's target networks, same
    reasoning as `messages`'s own `(author_id, client_msg_id)`
    uniqueness) must get back the SAME row, not a second copy. Content-
    hash-based, not a client-supplied key, because `POST /media`
    (contracts/chat/README.md) has no id-like parameter for a client to
    make one up with -- the bytes themselves are the only thing that's
    the same across a retry."""

    __tablename__ = "media_objects"
    __table_args__ = (
        sa.UniqueConstraint("author_id", "sha256_hex", name="uq_media_author_sha256"),
        sa.CheckConstraint(
            "format IN ('webm_opus', 'ogg_opus', 'wav_pcm16', 'mp3')",
            name="ck_media_format",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        # RESTRICT, not CASCADE -- same reasoning as messages.author_id
        # (module docstring): a stored voice note is part of message
        # history, an audit trail that should survive the uploader's own
        # user row being removed, not owned-and-meaningless-without-them
        # the way PushSubscription/Invite are.
        sa.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    format: Mapped[str] = mapped_column(sa.Text, nullable=False)
    sha256_hex: Mapped[str] = mapped_column(sa.Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class PushSubscription(Base):
    """Week 3 Phase 7: one row per browser/device Web Push subscription. A
    user can have several (one per device/browser they've enabled push
    on) — `endpoint` (the browser's own push endpoint URL) is the natural
    dedup key, not `user_id`, since the Push API guarantees an endpoint is
    unique per subscription."""

    __tablename__ = "push_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        # CASCADE, not RESTRICT — a deliberate deviation from this file's
        # dominant FK-to-users.id pattern (see the module docstring: every
        # FK to users.id is RESTRICT except memberships.circle_id, which
        # cascades because a membership can't outlive its circle). A push
        # subscription is the same shape of dependency: it's owned by, and
        # meaningless without, its user — unlike messages.author_id, which
        # RESTRICTs specifically to preserve message history as an audit
        # trail after a user is gone. Confirmed Week 3 Phase 7 Step 0.
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    endpoint: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    p256dh: Mapped[str] = mapped_column(sa.Text, nullable=False)
    auth: Mapped[str] = mapped_column(sa.Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class Invite(Base):
    """Family-assisted QR onboarding invite (see app/onboarding.py's module
    docstring for the full invite -> QR -> activate flow).

    Replaces onboarding._pending, the in-memory dict PR #29's review
    (kpspyolo024) flagged as unsafe: a killed-and-restarted gateway
    silently dropped every pending invite, including ones already handed
    to an elder as a printed/shown QR code. Moving storage here means an
    invite survives a restart, and — since `activate_invite` now consumes
    a row via a single DELETE ... RETURNING rather than a Python dict.pop
    — stays single-use even across multiple gateway instances, which the
    in-memory version could never guarantee to begin with.

    `id` is the invite_id embedded in the signed token (see
    onboarding._issue_invite_token), not a UUID7 like every other table
    here — it's already unique and unguessable by construction (32 random
    bytes via secrets.token_urlsafe), so reusing it as the primary key
    avoids a second lookup key.
    """

    __tablename__ = "invites"

    id: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    phone: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    language: Mapped[str] = mapped_column(sa.Text, nullable=False)
    invited_by: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        # CASCADE, not RESTRICT — same reasoning as PushSubscription.user_id
        # above: an invite is owned by, and meaningless without, the family
        # member who created it, unlike messages.author_id's audit-trail
        # RESTRICT.
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)


class Job(Base):
    """Week 6: a durable, polled job queue -- a table, not
    app/undo.py's `dict[str, asyncio.Task]` (see that file's own
    docstring: in-memory, single-process only, everything pending lost on
    restart or invisible to a second gateway process). A row here
    survives both.

    `status` lifecycle: queued -> running -> done, or queued -> running ->
    queued (retry, under max_attempts) -> ... -> dead (exhausted).
    `claimed_by`/`lease_expires_at` are how a worker takes ownership --
    app/db/repository.py's claim_next_job atomically moves a row from
    queued to running with a single conditional UPDATE ... WHERE ...
    RETURNING (same idiom as set_message_status below), never a
    SELECT ... FOR UPDATE (not used anywhere in this codebase) and
    never a bare `UPDATE ... WHERE id = (SELECT id FROM jobs WHERE
    <condition> LIMIT 1)` -- that subquery form is not safe under
    concurrent claims: Postgres's EvalPlanQual re-check on a lock
    conflict only re-validates the outer `WHERE id = X`, not the
    condition baked into the subquery, so two workers can both match the
    same subquery result before either commits. Keeping the full
    condition (status='queued' OR lease expired) directly in the
    UPDATE's own WHERE clause is what makes the second worker's UPDATE
    affect zero rows once the first one commits.

    `attempts` is incremented by claim_next_job itself, in the same
    committed UPDATE that claims the row -- not by the job handler, and
    not in whatever transaction the handler's own work uses. That's the
    fix for the recurring bug class services/auth/DECISIONS.md D11
    records (services/auth/ doesn't exist in this repo, checked -- the
    bug class is real regardless): a counter incremented inside a
    transaction that then fails is rolled back with it, so a poisoned job
    would retry forever without ever being counted toward
    max_attempts. See tests/test_job_queue.py's
    test_rollback_test_attempts_survives_a_failed_jobs_transaction for the
    regression test proving this.

    `payload` is JSONB, not a second table per job_type -- this queue is
    deliberately generic (any job_type, any JSON-serializable payload),
    matching the wire contract of nothing here being client-facing (no
    contracts/ file defines this shape; it's purely an internal
    implementation detail of app/jobs.py's worker loop)."""

    __tablename__ = "jobs"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'dead')", name="ck_jobs_status"
        ),
        # claim_next_job's candidate SELECT filters on status plus
        # next_attempt_at (the common 'queued' branch) and orders by
        # next_attempt_at -- this index is what keeps that from becoming a
        # full table scan as the queue grows.
        sa.Index("ix_jobs_status_next_attempt_at", "status", "next_attempt_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    job_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'queued'"))
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("0"))
    max_attempts: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("5")
    )
    last_error: Mapped[str | None] = mapped_column(sa.Text)
    claimed_by: Mapped[str | None] = mapped_column(sa.Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    # When this job becomes eligible to be claimed again -- set to now() on
    # enqueue, pushed forward by claim_next_job's backoff calculation each
    # time fail_job records a retryable failure. A queued job whose
    # next_attempt_at is still in the future is deliberately NOT claimed,
    # even though its status is 'queued' -- this is the backoff delay, not
    # a second status value, because "queued but not yet due" and "queued
    # and due" both still mean queued from every other angle (counting,
    # listing, dead-lettering).
    next_attempt_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class ModerationEvent(Base):
    """Week 7: one row of the append-only moderation trail --
    `contracts/chat/moderation.py::ModerationEvent`'s storage (M4's contract,
    issue #65; the table was left to the gateway).

    Append-only for real, not by convention: a trigger (see the migration)
    refuses UPDATE, DELETE and TRUNCATE. A release, a block and a later
    reversal are each a NEW row; `messages.status` is the current state and
    this is the history that explains it. The single deliberate purge path is
    a transaction-local `SET LOCAL app.allow_audit_purge = 'on'` (erasing a
    person's data on request -- the contract's SYSTEM actor kind names that
    case). UPDATE is refused even then.

    The CHECK constraints are the contract's own rules, which it says "the
    gateway enforces, not this model": `actor_id` is set exactly for a
    moderator; a human or system event has no `confidence` or `model_version`
    (reusing 0.0/1.0 for a person would make "the human was certain"
    indistinguishable from "the model said so"); `degraded` is only for a
    classifier that failed closed.

    `degraded_reason` has no counterpart on the wire (the chat contract's
    `degraded` is a bool) -- it keeps WHY the classifier fell back (timeout vs
    unparseable reply) for whoever reads the audit trail, from the AI
    contract's `DegradedMode.reason`.

    `message_id` is RESTRICT, not CASCADE: an audit trail must outlive the
    thing it audits, same reasoning as messages.author_id."""

    __tablename__ = "moderation_events"
    __table_args__ = (
        sa.CheckConstraint(
            "actor_kind IN ('classifier', 'moderator', 'system')",
            name="ck_moderation_events_actor_kind",
        ),
        sa.CheckConstraint(
            "label IN ('A_DEVOTIONAL', 'B_ORGANIZATIONAL', 'C_PERSONAL', "
            "'D_DISPUTATIONAL', 'E_HARMFUL')",
            name="ck_moderation_events_label",
        ),
        sa.CheckConstraint(
            "action IN ('ALLOW', 'NUDGE', 'HOLD', 'BLOCK')",
            name="ck_moderation_events_action",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_moderation_events_confidence_range",
        ),
        sa.CheckConstraint(
            "(actor_kind = 'moderator') = (actor_id IS NOT NULL)",
            name="ck_moderation_events_actor_id_iff_moderator",
        ),
        sa.CheckConstraint(
            "actor_kind = 'classifier' OR (confidence IS NULL AND model_version IS NULL)",
            name="ck_moderation_events_only_classifier_has_model_opinion",
        ),
        sa.CheckConstraint(
            "NOT degraded OR actor_kind = 'classifier'",
            name="ck_moderation_events_degraded_only_classifier",
        ),
        sa.CheckConstraint(
            "degraded_reason IS NULL OR (degraded AND degraded_reason IN "
            "('text_only', 'tts_skipped', 'model_fallback', 'rate_limited'))",
            name="ck_moderation_events_degraded_reason",
        ),
        sa.CheckConstraint(
            "note IS NULL OR length(note) <= 2000", name="ck_moderation_events_note_length"
        ),
        # The trail for one message, oldest first -- the console's audit view
        # and the "latest event" lookup both read it in this order.
        sa.Index("ix_moderation_events_message_id_created_at_id", "message_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("messages.id", ondelete="RESTRICT"), nullable=False
    )
    actor_kind: Mapped[str] = mapped_column(sa.Text, nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    label: Mapped[str] = mapped_column(sa.Text, nullable=False)
    action: Mapped[str] = mapped_column(sa.Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(sa.Float)
    rationale: Mapped[str] = mapped_column(sa.Text, nullable=False)
    note: Mapped[str | None] = mapped_column(sa.Text)
    notice_text: Mapped[str | None] = mapped_column(sa.Text)
    # The language notice_text was written in (see the migration that added it).
    notice_language: Mapped[str | None] = mapped_column(sa.Text)
    policy_version: Mapped[str] = mapped_column(sa.Text, nullable=False)
    model_version: Mapped[str | None] = mapped_column(sa.Text)
    degraded: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class MessageRendering(Base):
    """Week 7: one language's rendering of one message -- the pipeline's
    translated text and, when speech was synthesized, its audio
    (`contracts/chat/renderings.py::Rendering` is the wire shape). A child
    table, per docs/SCHEMA_DRAFT.md design question #5's option (i): there is
    no slot for N per-language results on a flat `messages` row.

    Primary key `(message_id, language)`: one rendering per language, and a
    retried job's re-write of the same stage is an upsert, never a duplicate.

    FIXED AT DELIVERY (M1's answer on #83): app/db/renderings.py only writes
    while the message is `pending`.

    `message_id` CASCADEs -- a rendering is derived data with no meaning
    without its message, and erasing a message must erase what was made from
    it. `audio_media_object_id` is ON DELETE SET NULL for the same reason as
    `messages.media_object_id`: retention sweeps the audio after
    MEDIA_RETENTION_DAYS, and the rendering's words must outlive it (NULL
    there means "no live audio"). The audio's format and duration live on
    the media row, not here -- one source of truth.

    `model_version_*` are audit/eval data (M4's eval harness samples
    renderings per pair); a receiver never sees them, so they are not on the
    wire shape."""

    __tablename__ = "message_renderings"
    __table_args__ = (
        sa.CheckConstraint("length(text) > 0", name="ck_message_renderings_text_nonempty"),
        sa.CheckConstraint("language ~ '^[a-z]{2,3}$'", name="ck_message_renderings_language"),
        sa.CheckConstraint(
            "degraded_reason IS NULL OR degraded_reason IN "
            "('text_only', 'tts_skipped', 'model_fallback', 'rate_limited')",
            name="ck_message_renderings_degraded_reason",
        ),
        # A reason that says "no audio" must not carry audio (the contract's
        # own rule, restated where a raw writer can't bypass it).
        sa.CheckConstraint(
            "degraded_reason IS NULL OR degraded_reason NOT IN ('text_only', 'tts_skipped') "
            "OR audio_media_object_id IS NULL",
            name="ck_message_renderings_no_audio_reasons",
        ),
        # Backs user_can_fetch_media's "which message does this audio belong
        # to" lookup; partial because most renderings have audio but a swept
        # or text-only one has none to look up.
        sa.Index(
            "ix_message_renderings_audio_media_object_id",
            "audio_media_object_id",
            postgresql_where=sa.text("audio_media_object_id IS NOT NULL"),
        ),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("messages.id", ondelete="CASCADE"),
        primary_key=True,
    )
    language: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    audio_media_object_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)
    model_version_translate: Mapped[str | None] = mapped_column(sa.Text)
    model_version_tts: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class Thought(Base):
    """Thought for the Day (contracts/chat/thoughts.py): one per date, draft until published."""

    __tablename__ = "thoughts"
    __table_args__ = (
        sa.CheckConstraint("status IN ('draft', 'published')", name="ck_thoughts_status"),
        sa.UniqueConstraint("date", name="uq_thoughts_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    date: Mapped[date] = mapped_column(sa.Date, nullable=False)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    source_language: Mapped[str] = mapped_column(sa.Text, nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'draft'"))
    created_by: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class ThoughtRendering(Base):
    """A thought in one language, made once and shared by everyone who reads that language."""

    __tablename__ = "thought_renderings"

    thought_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("thoughts.id", ondelete="CASCADE"), primary_key=True
    )
    language: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    audio_media_object_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)


class ThoughtDelivery(Base):
    """One person's copy of one thought, with its own due time. The unique pair is what stops a
    second send."""

    __tablename__ = "thought_deliveries"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'skipped')", name="ck_thought_deliveries_status"
        ),
        sa.UniqueConstraint("user_id", "thought_id", name="uq_thought_deliveries_user_thought"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    thought_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("thoughts.id", ondelete="CASCADE"), nullable=False
    )
    due_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    status: Mapped[str] = mapped_column(
        sa.Text, nullable=False, server_default=sa.text("'pending'")
    )


class Appeal(Base):
    """A sender's one appeal of a held or blocked message (contracts/chat/appeals.py). One per
    message, whatever its outcome (the unique constraint); open until a moderator or admin
    resolves it. The moderator's identity and note live here and are never sent to the sender."""

    __tablename__ = "appeals"
    __table_args__ = (
        sa.CheckConstraint("status IN ('open', 'upheld', 'overturned')", name="ck_appeals_status"),
        sa.CheckConstraint("length(reason) BETWEEN 1 AND 1000", name="ck_appeals_reason_length"),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL) "
            "AND (status = 'open') = (resolved_by IS NULL)",
            name="ck_appeals_resolved_iff_not_open",
        ),
        sa.UniqueConstraint("message_id", name="uq_appeals_message_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("messages.id", ondelete="RESTRICT"), nullable=False
    )
    appellant_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    reason: Mapped[str] = mapped_column(sa.Text, nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'open'"))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    resolution_note: Mapped[str | None] = mapped_column(sa.Text)
    outcome_notice: Mapped[str | None] = mapped_column(sa.Text)
    outcome_notice_language: Mapped[str | None] = mapped_column(sa.Text)


class Consent(Base):
    """One person's agreement to one version of the consent wording (contracts/chat/consent.py).
    A new row is never an edit: who, which version, in which language, and when. One per person
    per version, so a retried accept lands on the same row."""

    __tablename__ = "consents"
    __table_args__ = (sa.UniqueConstraint("user_id", "version", name="uq_consents_user_version"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[str] = mapped_column(sa.Text, nullable=False)
    language: Mapped[str] = mapped_column(sa.Text, nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class ConsentText(Base):
    """The saved wording of one consent version in one language, and where its voice is. Made once
    by the translation and speech service (app/consent.py) and never changed: what a person read
    when they agreed must stay what it was. The voice is a file in the media store under
    `audio_key`, not a `media_objects` row, because it belongs to nobody: erasing a person must
    never delete it."""

    __tablename__ = "consent_texts"

    version: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    language: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    audio_key: Mapped[str | None] = mapped_column(sa.Text)
    audio_format: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class ErasureRequest(Base):
    """A person's request to have their data erased (contracts/chat/mydata.py). One pending request
    per person (the partial unique index); an admin approves or declines it."""

    __tablename__ = "erasure_requests"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'declined', 'withdrawn')",
            name="ck_erasure_requests_status",
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (decided_at IS NULL)", name="ck_erasure_requests_decided"
        ),
        sa.Index(
            "uq_erasure_requests_one_pending",
            "user_id",
            unique=True,
            postgresql_where=sa.text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        sa.Text, nullable=False, server_default=sa.text("'pending'")
    )
    # The person's own words; cleared when the request completes (the person is gone).
    reason: Mapped[str | None] = mapped_column(sa.Text)
    requested_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    decided_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    # For a decline: written for the person to read.
    decision_note: Mapped[str | None] = mapped_column(sa.Text)
