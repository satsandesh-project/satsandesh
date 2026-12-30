"""Repository layer: plain functions between routes and the database.

No FastAPI imports here — every function takes a `Session` as its first
argument rather than opening its own, so the caller (a route or a test)
owns the transaction boundary and this module stays testable without HTTP.
"""

import uuid
from datetime import UTC, datetime, timedelta

from contracts.chat.appeals import QUARANTINE
from sqlalchemy import and_, delete, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.events import Event, EventText, today_in_india
from app.db.models import (
    Appeal,
    Circle,
    Conversation,
    Job,
    MediaObject,
    Membership,
    Message,
    MessageDelivery,
    MessageRendering,
    PushSubscription,
    Thought,
    ThoughtRendering,
    User,
)

# Exact names Alembic generated for the two UNIQUE constraints this module
# recovers from (alembic/versions/8761697bd6bb_initial_schema_users_circles_.py,
# matching the UniqueConstraint(name=...) args in app/db/models.py) — verified
# against the migration, not guessed, since a mismatch here would silently
# swallow every IntegrityError instead of just the expected ones.
_UQ_CONVERSATIONS_USER_PAIR = "uq_conversations_user_pair"
_UQ_MESSAGES_AUTHOR_CLIENT_MSG_ID = "uq_messages_author_client_msg_id"
# Postgres's own default naming for an unnamed composite PRIMARY KEY
# (message_deliveries has no separate UniqueConstraint(name=...) to give
# it a chosen name — the PK itself is the uniqueness guard) — verified
# against the migration that creates it, not guessed.
_PK_MESSAGE_DELIVERIES = "message_deliveries_pkey"
# Same default-naming reasoning, for users' own single-column PK — this is
# the exact constraint name Postgres reported when reproducing the
# concurrent-provisioning race live (two requests racing to provision the
# same fresh token's users row).
_PK_USERS = "users_pkey"
# Week 6: verified against
# alembic/versions/59e01551d1f1_add_media_objects_table_for_voice_note_.py's
# UniqueConstraint(name=...) arg, same as every other _UQ_*/_PK_* constant
# above.
_UQ_MEDIA_AUTHOR_SHA256 = "uq_media_author_sha256"


def _violated_constraint_name(exc: IntegrityError) -> str | None:
    """The Postgres constraint name the DBAPI error names, via psycopg2's
    libpq-backed diagnostics — None if unavailable, handled defensively
    rather than assumed always present."""
    diag = getattr(exc.orig, "diag", None)
    return diag.constraint_name if diag is not None else None


def _get_or_create_conversation(
    session: Session, user_a_id: uuid.UUID, user_b_id: uuid.UUID
) -> Conversation:
    """Resolve a DM's conversation row, canonically ordering the pair to
    match the `CHECK (user_a < user_b)` constraint (docs/SCHEMA_DRAFT.md
    design question #1a) — so Alice-to-Bob and Bob-to-Alice always resolve
    to the same row regardless of who's sending."""
    low, high = sorted([user_a_id, user_b_id])

    existing = session.execute(
        select(Conversation).where(Conversation.user_a == low, Conversation.user_b == high)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    conversation = Conversation(user_a=low, user_b=high)
    try:
        # A SAVEPOINT (begin_nested), not a plain flush: a bare
        # session.rollback() on IntegrityError would roll back the whole
        # transaction, including whatever else the caller already flushed
        # this session (e.g. the users this conversation references). The
        # nested transaction scopes the rollback to just this insert.
        with session.begin_nested():
            session.add(conversation)
            session.flush()
    except IntegrityError as exc:
        # Two concurrent first-messages between the same pair both miss the
        # SELECT above and both try to insert — one wins, the other hits
        # the UNIQUE (user_a, user_b) constraint. The nested transaction
        # above already rolled back just this insert; re-select the row
        # the winner created instead of surfacing a 500 to the caller.
        # Only treat *that specific* constraint as "expected": any other
        # IntegrityError here (a FK violation because a user was deleted
        # mid-request, say) is a real failure, not a race to recover from.
        if _violated_constraint_name(exc) != _UQ_CONVERSATIONS_USER_PAIR:
            raise
        conversation = session.execute(
            select(Conversation).where(Conversation.user_a == low, Conversation.user_b == high)
        ).scalar_one()
    return conversation


def find_conversation_id(
    session: Session, user_a_id: uuid.UUID, user_b_id: uuid.UUID
) -> uuid.UUID | None:
    """Read-only counterpart to _get_or_create_conversation: the DM's
    conversation id if this pair has ever exchanged a message, None if
    not. Used by the sync/read path (GET /messages), which must not
    create a conversations row as a side effect of a read the way the
    write path's get-or-create legitimately does."""
    low, high = sorted([user_a_id, user_b_id])
    existing = session.execute(
        select(Conversation).where(Conversation.user_a == low, Conversation.user_b == high)
    ).scalar_one_or_none()
    return existing.id if existing is not None else None


def _create_message_impl(
    session: Session,
    *,
    author_id: uuid.UUID,
    target_type: str,
    target_user_id: uuid.UUID | None = None,
    target_circle_id: uuid.UUID | None = None,
    kind: str,
    text: str | None = None,
    original_media_ref: str | None = None,
    media_duration_ms: int | None = None,
    media_object_id: uuid.UUID | None = None,
    media_format: str | None = None,
    source_lang: str | None = None,
    client_msg_id: uuid.UUID,
    undo_expires_at: datetime | None = None,
) -> tuple[Message, bool]:
    """The real create-or-recover logic, returning whether *this call*
    performed the fresh INSERT (`True`) or recovered an existing row via
    the idempotency SAVEPOINT-recovery path below (`False`). That boolean
    is decided in exactly one place — inside the same try/except that does
    the recovery — so it's an atomic fact about what this call did, not a
    separate check that could race against the insert. `create_message`
    and `create_message_with_created_flag` below are both thin wrappers
    over this; the flag exists only because a caller pushing real-time
    notifications (app/ws.py) needs to know whether to announce a message
    as new (a genuine first insert) or stay silent (an idempotent retry) —
    HTTP's POST /messages doesn't care either way, since it returns the
    same AckOut regardless."""
    if target_type == "circle":
        conversation_id = target_circle_id
    else:
        # Same ForeignKeyViolation as app/auth.py's user_from_token stub
        # (get_or_create_user's own docstring), just triggered from the
        # other side of a DM: _get_or_create_conversation's Conversation
        # row and this Message row both FK target_user_id to users.id, and
        # nothing has provisioned that row if the *target* has never
        # authenticated (only the sender is guaranteed a row, via that
        # same auth-side fix) — reachable the moment Alice messages a
        # UUID Bob has never used to log in. Provisioned here, the one
        # place both send paths (HTTP's POST /messages and WS's
        # message.send) funnel through, rather than duplicated at each
        # call site.
        get_or_create_user(
            session,
            user_id=target_user_id,
            name="Test Elder",
            preferred_language="te",
            role="elder",
        )
        conversation_id = _get_or_create_conversation(session, author_id, target_user_id).id

    message = Message(
        author_id=author_id,
        target_type=target_type,
        target_user_id=target_user_id,
        target_circle_id=target_circle_id,
        conversation_id=conversation_id,
        kind=kind,
        text=text,
        original_media_ref=original_media_ref,
        media_duration_ms=media_duration_ms,
        media_object_id=media_object_id,
        media_format=media_format,
        source_lang=source_lang,
        client_msg_id=client_msg_id,
        # Week 4 Phase 8: set by both send paths to now + settings.
        # UNDO_WINDOW_SECONDS; left NULL by any caller that doesn't pass it
        # (there are none left, but the default keeps this optional rather
        # than forcing every existing call site to compute a timestamp it
        # doesn't otherwise need).
        undo_expires_at=undo_expires_at,
    )
    created = True
    try:
        # Idempotency has to be try/insert-then-catch, not check-then-insert:
        # a check-then-insert has a race window between the SELECT and the
        # INSERT where two concurrent retries of the same (author_id,
        # client_msg_id) can both pass the check and both insert — exactly
        # the concurrent-retry scenario this UNIQUE constraint exists to
        # guard against. Catching the IntegrityError and re-selecting is
        # race-free because the database, not app code, arbitrates the
        # conflict. A SAVEPOINT (begin_nested), not a plain flush: a bare
        # session.rollback() would undo the whole transaction, including
        # whatever else this session already flushed (e.g. the
        # get-or-create conversation insert above), not just this insert.
        with session.begin_nested():
            session.add(message)
            session.flush()
    except IntegrityError as exc:
        # Only treat *that specific* constraint as an idempotent retry: any
        # other IntegrityError here (e.g. a dangling target FK, or one of
        # the CHECK constraints in app/db/models.py) is a real validation
        # failure that must surface, not get misreported as "duplicate".
        if _violated_constraint_name(exc) != _UQ_MESSAGES_AUTHOR_CLIENT_MSG_ID:
            raise
        message = session.execute(
            select(Message).where(
                Message.author_id == author_id, Message.client_msg_id == client_msg_id
            )
        ).scalar_one()
        created = False
    return message, created


def create_message(
    session: Session,
    *,
    author_id: uuid.UUID,
    target_type: str,
    target_user_id: uuid.UUID | None = None,
    target_circle_id: uuid.UUID | None = None,
    kind: str,
    text: str | None = None,
    original_media_ref: str | None = None,
    media_duration_ms: int | None = None,
    media_object_id: uuid.UUID | None = None,
    media_format: str | None = None,
    source_lang: str | None = None,
    client_msg_id: uuid.UUID,
    undo_expires_at: datetime | None = None,
) -> Message:
    message, _created = _create_message_impl(
        session,
        author_id=author_id,
        target_type=target_type,
        target_user_id=target_user_id,
        target_circle_id=target_circle_id,
        kind=kind,
        text=text,
        original_media_ref=original_media_ref,
        media_duration_ms=media_duration_ms,
        media_object_id=media_object_id,
        media_format=media_format,
        source_lang=source_lang,
        client_msg_id=client_msg_id,
        undo_expires_at=undo_expires_at,
    )
    return message


def create_message_with_created_flag(
    session: Session,
    *,
    author_id: uuid.UUID,
    target_type: str,
    target_user_id: uuid.UUID | None = None,
    target_circle_id: uuid.UUID | None = None,
    kind: str,
    text: str | None = None,
    original_media_ref: str | None = None,
    media_duration_ms: int | None = None,
    media_object_id: uuid.UUID | None = None,
    media_format: str | None = None,
    source_lang: str | None = None,
    client_msg_id: uuid.UUID,
    undo_expires_at: datetime | None = None,
) -> tuple[Message, bool]:
    """Same as create_message, but also reports whether this call actually
    performed the insert — see _create_message_impl's docstring. Used by
    app/ws.py to decide whether a `message.send` is a genuine first send
    (fan out `message.new`) or an idempotent retry (stay silent), without
    a separate existence check that would race against the insert it's
    supposed to be checking."""
    return _create_message_impl(
        session,
        author_id=author_id,
        target_type=target_type,
        target_user_id=target_user_id,
        target_circle_id=target_circle_id,
        kind=kind,
        text=text,
        original_media_ref=original_media_ref,
        media_duration_ms=media_duration_ms,
        media_object_id=media_object_id,
        media_format=media_format,
        source_lang=source_lang,
        client_msg_id=client_msg_id,
        undo_expires_at=undo_expires_at,
    )


def get_messages_since(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    since_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[Message]:
    # deleted_at IS NULL matches the partial index's own WHERE clause
    # (ix_messages_conversation_id_id_not_deleted) exactly, so Postgres can
    # use it directly instead of falling back to a full index/table scan —
    # this predicate is required for correctness, not optional just because
    # the index also carries it.
    query = select(Message).where(
        Message.conversation_id == conversation_id, Message.deleted_at.is_(None)
    )
    if since_id is not None:
        query = query.where(Message.id > since_id)
    query = query.order_by(Message.id).limit(limit)
    return list(session.execute(query).scalars().all())


# A message is "out" -- visible to anyone but its author -- only once delivered.
OUT_STATUSES = ("sent", "delivered")


def get_visible_messages_since(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    viewer_id: uuid.UUID,
    since_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[Message]:
    """`get_messages_since`, as seen by `viewer_id`: this is what a READ route
    must use. The author sees their own messages in every status (their screen
    shows "Sending...", "Cancelled", "Held"); everyone else sees only the ones
    that are OUT (`sent`/`delivered`).

    The plain `get_messages_since` returned every message in the conversation
    whatever its status, so a recipient who synced read a message still inside
    its undo window, one a moderator had held, one blocked, one the sender had
    cancelled -- text and audio reference included. That broke the security
    checklist's "undo really unsends: the message is gone from receivers'
    clients" and left held/blocked messages protected only by the fan-out, not
    by the read path.

    The visibility filter is in the query, BEFORE the limit: a hidden row must
    not leave a short page that looks like the end of history."""
    query = select(Message).where(
        Message.conversation_id == conversation_id,
        Message.deleted_at.is_(None),
        or_(Message.author_id == viewer_id, Message.status.in_(OUT_STATUSES)),
    )
    if since_id is not None:
        query = query.where(Message.id > since_id)
    query = query.order_by(Message.id).limit(limit)
    return list(session.execute(query).scalars().all())


def get_message_by_id(session: Session, message_id: uuid.UUID) -> Message | None:
    return session.get(Message, message_id)


def set_message_status(
    session: Session, message_id: uuid.UUID, *, new_status: str, expected: str
) -> bool:
    """Atomically set `messages.status` to `new_status`, but only if it's
    currently `expected` — a WHERE clause, not fetch-then-update, so a
    concurrent transition (e.g. app/undo.py's scheduled fan-out and a
    DELETE /messages/{id} undo racing each other) can't have both sides
    read the old status and both believe they won. Returns True if this
    call performed the transition, False if the row was already in some
    other state.

    The one place a message becomes held or blocked, so also the one place the 72-hour quarantine
    (contracts/chat/appeals.py) starts: `quarantine_until` is set when the new status is `held` or
    `blocked`, and cleared for any other status (a release, a delivery).

    A purged message (its content deleted) never changes status again: the purge leaves the status
    as it was, so without this a release waiting on the row would deliver an empty message."""
    quarantine = func.now() + QUARANTINE if new_status in ("held", "blocked") else None
    result = session.execute(
        update(Message)
        .where(Message.id == message_id, Message.status == expected, Message.purged_at.is_(None))
        .values(status=new_status, quarantine_until=quarantine)
    )
    session.flush()
    return result.rowcount > 0


def record_circle_delivery(session: Session, *, message_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Records that user_id has confirmed delivery of a circle message.
    Returns True if this call recorded a genuinely new confirmation,
    False if user_id had already confirmed (a retry, or a second device
    acking the same message) -- the caller (app/ws.py's
    _handle_message_delivered) uses this to decide whether to push an
    updated delivered_count to the sender, so a duplicate ack doesn't
    look like real progress.

    Same SAVEPOINT-recovery pattern as create_message's own idempotency
    (_create_message_impl): try the insert, catch the composite-PK
    conflict specifically, treat only that as "already recorded" -- any
    other IntegrityError (e.g. message_id or user_id no longer exists)
    is a real failure that must surface, not get silently swallowed."""
    delivery = MessageDelivery(message_id=message_id, user_id=user_id)
    try:
        with session.begin_nested():
            session.add(delivery)
            session.flush()
    except IntegrityError as exc:
        if _violated_constraint_name(exc) != _PK_MESSAGE_DELIVERIES:
            raise
        return False
    return True


def count_circle_deliveries(session: Session, *, message_id: uuid.UUID) -> int:
    return session.execute(
        select(func.count())
        .select_from(MessageDelivery)
        .where(MessageDelivery.message_id == message_id)
    ).scalar_one()


def get_or_create_user(
    session: Session,
    *,
    user_id: uuid.UUID,
    name: str,
    preferred_language: str,
    role: str,
    commit_new: bool = False,
) -> User:
    """Provisions a `users` row for a token-derived id if one doesn't exist
    yet. app/auth.py's user_from_token stub (its "Week 3 Phase 7 widening")
    fabricates a wire-layer User purely from the token -- a UUID-shaped
    token becomes that user's real per-user id with no corresponding DB
    row ever inserted. That's fine for routes that only read `user.id`,
    but anything with a FK to `users.id` (circles.created_by,
    memberships.user_id, messages.author_id, ...) hits a ForeignKeyViolation
    the first time a fresh token is actually used to write -- reproduced via
    POST /circles 500ing with exactly that constraint violation. Called
    from user_from_token itself so both call sites (HTTP's get_current_user
    and app/ws.py) are covered from the one place, matching that stub's own
    "single swap point" reasoning."""
    existing = session.get(User, user_id)
    if existing is not None:
        return existing
    user = User(id=user_id, name=name, preferred_language=preferred_language, role=role)
    try:
        # Same SAVEPOINT-recovery pattern as _get_or_create_conversation
        # above: two requests racing on the same brand-new token (e.g. a
        # WS connect and an HTTP request arriving together on first use)
        # can both miss the session.get above and both try to insert —
        # one wins, the other hits users_pkey. Recover by re-reading the
        # winner's row instead of surfacing a 500 for a race that isn't
        # actually a problem.
        with session.begin_nested():
            session.add(user)
            session.flush()
    except IntegrityError as exc:
        if _violated_constraint_name(exc) != _PK_USERS:
            raise
        session.expunge(user)
        user = session.execute(select(User).where(User.id == user_id)).scalar_one()
    else:
        if commit_new:
            # The authentication path asks for this (app/auth.py). Left uncommitted until the
            # request ends, a second request for the same brand-new token does not hit the
            # IntegrityError above: its INSERT WAITS on this uncommitted row. get_current_user and
            # the WebSocket route are `async def` and run this blocking call on the event loop, and
            # finishing this request's transaction needs that same loop, so the waiting INSERT
            # blocks the very thing it waits for. Only Postgres's statement timeout (15 s) ended
            # it, and a new browser sends a dozen requests at once: staging froze for minutes on
            # 2026-10-12. Committed, the second request simply finds the row. Not the default:
            # _create_message_impl provisions a DM's target in the middle of creating a message,
            # which must stay one transaction.
            session.commit()
    return user


def create_circle(
    session: Session, *, name: str, created_by: uuid.UUID, kind: str = "group"
) -> Circle:
    circle = Circle(name=name, created_by=created_by, kind=kind)
    session.add(circle)
    session.flush()
    return circle


def get_circle(session: Session, circle_id: uuid.UUID) -> Circle | None:
    """The circle row itself, or None if circle_id doesn't exist -- lets a
    caller (e.g. the self-join route) return a clean 404 for a bad id
    instead of letting a doomed add_member() surface as a raw FK-violation
    IntegrityError."""
    return session.get(Circle, circle_id)


def add_member(
    session: Session, *, circle_id: uuid.UUID, user_id: uuid.UUID, role: str = "member"
) -> Membership:
    membership = Membership(circle_id=circle_id, user_id=user_id, role=role)
    session.add(membership)
    session.flush()
    return membership


def is_circle_member(session: Session, *, circle_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether user_id has a memberships row for circle_id, any role — the
    authorization check every circle-scoped route needs (posting to a
    circle, syncing a circle's messages, adding a new member)."""
    existing = session.execute(
        select(Membership).where(Membership.circle_id == circle_id, Membership.user_id == user_id)
    ).scalar_one_or_none()
    return existing is not None


def can_post_to_circle(session: Session, *, circle_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Authorization for *posting* to a circle -- distinct from
    is_circle_member, which gates reading/syncing and stays open to any
    member regardless of kind. A 'group' circle behaves exactly as before
    this function existed: any member may post. An 'announcement' circle
    (contracts/chat/circles.py::CircleKind) is one-to-many by design --
    proposal Section 7.1's "elders mostly consume" -- so only a moderator
    or admin member may post; other members can still read via
    is_circle_member, unaffected.

    False for a nonexistent circle_id or a non-member, same as
    is_circle_member would return for those cases -- the caller (a 403 at
    the route) doesn't need to distinguish "not found" from "not
    authorized" here, matching the existing not-a-member error message."""
    circle = session.get(Circle, circle_id)
    if circle is None:
        return False
    membership = get_membership(session, circle_id=circle_id, user_id=user_id)
    if membership is None:
        return False
    if circle.kind == "announcement":
        return membership.role in ("moderator", "admin")
    return True


def get_membership(
    session: Session, *, circle_id: uuid.UUID, user_id: uuid.UUID
) -> Membership | None:
    """Like is_circle_member, but returns the row itself -- for callers
    that need the caller's own ROLE, not just membership (e.g. whether
    they're privileged enough to grant an elevated role to someone else),
    which a bool can't answer. is_circle_member is left as-is rather than
    rebuilt on top of this, since most call sites only need the bool and
    fetching a row they then discard would be a needless field to keep in
    sync if Membership ever grows heavier columns."""
    return session.execute(
        select(Membership).where(Membership.circle_id == circle_id, Membership.user_id == user_id)
    ).scalar_one_or_none()


def list_circles_for_user(session: Session, *, user_id: uuid.UUID) -> list[Circle]:
    query = (
        select(Circle)
        .join(Membership, Membership.circle_id == Circle.id)
        .where(Membership.user_id == user_id)
    )
    return list(session.execute(query).scalars().all())


def list_member_ids_for_circle(session: Session, *, circle_id: uuid.UUID) -> list[uuid.UUID]:
    """All member user ids for a circle — the fan-out target list a WS
    `message.send` to a circle needs (app/ws.py), the mirror image of
    list_circles_for_user above (circles for a user, not members of a
    circle)."""
    return list(
        session.execute(select(Membership.user_id).where(Membership.circle_id == circle_id))
        .scalars()
        .all()
    )


def upsert_push_subscription(
    session: Session, *, user_id: uuid.UUID, endpoint: str, p256dh: str, auth: str
) -> PushSubscription:
    """Create a subscription row for `endpoint`, or, if one already exists
    (the Push API guarantees `endpoint` is unique per subscription), update it
    in place: its keys, which a browser may rotate, and its owner. One browser
    has one subscription, so when a second person signs in on a phone it must
    stop carrying the first person's notifications."""
    existing = session.execute(
        select(PushSubscription).where(PushSubscription.endpoint == endpoint)
    ).scalar_one_or_none()
    if existing is not None:
        existing.user_id = user_id
        existing.p256dh = p256dh
        existing.auth = auth
        session.flush()
        return existing

    subscription = PushSubscription(user_id=user_id, endpoint=endpoint, p256dh=p256dh, auth=auth)
    session.add(subscription)
    session.flush()
    return subscription


def delete_push_subscription(session: Session, *, endpoint: str, user_id: uuid.UUID) -> None:
    """Scoped delete: only removes a subscription that's both this
    `endpoint` and owned by this `user_id`. A no-op, not an error, when
    nothing matches — whether because the endpoint was never subscribed,
    already removed (e.g. app/push.py's own 404/410 cleanup), or belongs
    to someone else entirely."""
    session.execute(
        delete(PushSubscription).where(
            PushSubscription.endpoint == endpoint, PushSubscription.user_id == user_id
        )
    )
    session.flush()


def list_push_subscriptions_for_user(
    session: Session, *, user_id: uuid.UUID
) -> list[PushSubscription]:
    return list(
        session.execute(select(PushSubscription).where(PushSubscription.user_id == user_id))
        .scalars()
        .all()
    )


def find_media_object(
    session: Session, *, author_id: uuid.UUID, sha256_hex: str
) -> MediaObject | None:
    """Idempotency lookup for a media upload -- same author, same content
    hash. Read-only counterpart used both to let app/media.py short-circuit
    a retry BEFORE writing anything to storage (the overwhelmingly common
    case -- a client on a flaky network retries sequentially, not truly
    concurrently with itself, so this fast path avoids a redundant file
    write on nearly every retry) and, on the rare genuine race, to recover
    the winner's row after create_media_object's own insert below lost to
    the UNIQUE (author_id, sha256_hex) constraint."""
    return session.execute(
        select(MediaObject).where(
            MediaObject.author_id == author_id, MediaObject.sha256_hex == sha256_hex
        )
    ).scalar_one_or_none()


def create_media_object(
    session: Session,
    *,
    media_id: uuid.UUID,
    author_id: uuid.UUID,
    format: str,
    sha256_hex: str,
    size_bytes: int,
    duration_ms: int | None = None,
) -> tuple[MediaObject, bool]:
    """Insert a media row for bytes app/media.py has ALREADY written to
    storage at media_id -- this function only ever touches the database,
    same "no FastAPI, no I/O beyond the session" rule as every other
    function in this module (the actual filesystem write happens in
    app/media.py, not here, deliberately -- see its own module docstring
    for why the orchestration lives at the route layer rather than mixed
    into this DB-only one, the same split app/onboarding.py's invite/QR
    flow already uses for its own DB-plus-non-DB concern).

    Returns (row, True) if this call performed the insert, (row, False) if
    a concurrent identical upload from the same author won the race --
    app/media.py uses the flag to know whether it must delete the file it
    just wrote (it lost) or keep it (it won). Same SAVEPOINT-recovery
    pattern as create_message's own idempotency (_create_message_impl):
    try the insert, catch the UNIQUE (author_id, sha256_hex) conflict
    specifically, re-select the winner; any other IntegrityError is a real
    failure, not a race to recover from, and is re-raised so app/media.py's
    caller can clean up the file it wrote before propagating it."""
    media = MediaObject(
        id=media_id,
        author_id=author_id,
        format=format,
        sha256_hex=sha256_hex,
        size_bytes=size_bytes,
        duration_ms=duration_ms,
    )
    try:
        with session.begin_nested():
            session.add(media)
            session.flush()
    except IntegrityError as exc:
        if _violated_constraint_name(exc) != _UQ_MEDIA_AUTHOR_SHA256:
            raise
        media = find_media_object(session, author_id=author_id, sha256_hex=sha256_hex)
        assert media is not None  # the constraint that just fired guarantees a row exists
        return media, False
    return media, True


def get_media_object(session: Session, media_id: uuid.UUID) -> MediaObject | None:
    return session.get(MediaObject, media_id)


def resolve_owned_media_object(
    session: Session, *, uri: str, author_id: uuid.UUID
) -> MediaObject | None:
    """Parses a MediaRef.uri (already confirmed scheme-qualified by
    contracts/chat/common.py's validate_media_uri) and resolves it to a
    real, existing media_objects row owned by author_id. Returns None if
    the scheme isn't "media" (the only backend this deployment actually
    has -- see app/media.py), the remainder doesn't parse as a UUID, no
    such row exists, or it belongs to someone else.

    Deliberately ONE return path for every failure mode, not three: an id
    is guessable, ownership is not, and a caller that could tell "doesn't
    exist" apart from "exists but isn't yours" would let a client
    enumerate real media ids by watching which error comes back. This
    function makes that distinction structurally unobservable rather than
    relying on every caller to remember not to leak it."""
    scheme, _, rest = uri.partition(":")
    if scheme != "media":
        return None
    try:
        media_id = uuid.UUID(rest)
    except ValueError:
        return None
    media = get_media_object(session, media_id)
    if media is None or media.author_id != author_id:
        return None
    return media


def user_can_fetch_media(
    session: Session,
    media: MediaObject,
    user_id: uuid.UUID,
    *,
    moderator_may_review: bool = False,
) -> bool:
    """Who may download a stored voice note: its author always; otherwise
    only a recipient of a message that carries it and has actually been
    delivered (`sent`/`delivered`, not deleted). A DM's recipient is the
    message's target user; a circle message's recipients are the circle's
    members. A message still inside its undo window (`pending`), undone
    (`cancelled`), held or blocked grants no RECIPIENT anything -- those
    recipients were never meant to hear it yet (or at all).

    Week 7: a moderator or admin (global `users.role`) may also fetch the
    audio of a `held` or `blocked`, non-deleted message -- the console shows
    "the voice note itself, so a moderator can listen"
    (contracts/chat/moderation.py), and without this its play button 404s.
    Nothing else: not a `pending` message (still inside the sender's undo
    window), not a delivered one they are not a recipient of.

    Week 7: a rendering's audio is reached through its message too -- a
    media object is "carried" by a message either as the voice note itself
    (`messages.media_object_id`) or as one of its renderings'
    audio (`message_renderings.audio_media_object_id`). Without this the
    recipient a rendering was made for would be refused its audio. The
    moderator allowance above stays original-audio only.

    The moderator allowance applies only when the CALLER says the identity was a signed token
    (`moderator_may_review`, default False = fail closed): in the default `legacy` mode a bare UUID
    is "that user" with no signature, so honouring `users.role` for it would let anyone who knows a
    moderator's id download held voice notes (OPEN_QUESTIONS #23). Authors and recipients are
    unaffected."""
    if media.author_id == user_id:
        return True
    # A published Thought for the Day is for everyone signed in.
    thought_audio = (
        select(ThoughtRendering.thought_id)
        .join(Thought, Thought.id == ThoughtRendering.thought_id)
        .where(ThoughtRendering.audio_media_object_id == media.id, Thought.status == "published")
    )
    if session.scalar(thought_audio.limit(1)) is not None:
        return True
    role = session.scalar(select(User.role).where(User.id == user_id))
    if moderator_may_review and role in ("moderator", "admin"):
        under_review = (
            select(Message.id)
            .where(
                Message.media_object_id == media.id,
                Message.deleted_at.is_(None),
                Message.status.in_(("held", "blocked")),
            )
            .limit(1)
        )
        if session.execute(under_review).first() is not None:
            return True
    member_circles = select(Membership.circle_id).where(Membership.user_id == user_id)
    granting_message = (
        select(Message.id)
        .where(
            or_(
                Message.media_object_id == media.id,
                Message.id.in_(
                    select(MessageRendering.message_id).where(
                        MessageRendering.audio_media_object_id == media.id
                    )
                ),
            ),
            Message.deleted_at.is_(None),
            Message.status.in_(("sent", "delivered")),
            or_(
                and_(Message.target_type == "user", Message.target_user_id == user_id),
                and_(Message.target_type == "circle", Message.target_circle_id.in_(member_circles)),
            ),
        )
        .limit(1)
    )
    return session.execute(granting_message).first() is not None


def list_pending_messages(session: Session) -> list[tuple[uuid.UUID, datetime | None]]:
    """(id, undo_expires_at) of every message still `pending` -- the ones
    whose scheduled delivery (app/undo.py, in-memory) may have been lost to
    a restart. app/recovery.py re-schedules them at startup."""
    rows = session.execute(
        select(Message.id, Message.undo_expires_at).where(
            Message.status == "pending", Message.deleted_at.is_(None)
        )
    ).all()
    return [(row[0], row[1]) for row in rows]


def compute_backoff_seconds(attempts: int, *, base: float = 5.0, cap: float = 300.0) -> float:
    """Exponential backoff, capped. `attempts` is the job's attempts count
    AFTER the failure being backed off from, so attempts=1 (first failure)
    backs off `base` seconds, attempts=2 backs off 2*base, etc., up to
    `cap`."""
    return min(base * (2 ** (attempts - 1)), cap)


def enqueue_job(
    session: Session,
    *,
    job_type: str,
    payload: dict,
    max_attempts: int = 5,
    next_attempt_at: datetime | None = None,
) -> Job:
    """Add a queued job. `next_attempt_at` is when it first becomes due: claim_next_job claims a
    queued job only once that time has passed. Left None (what every caller before this argument
    does), it is not set here at all and the column's server default, now(), applies, so the job is
    due immediately exactly as before. It must carry a timezone: a naive datetime would be read in
    the database session's zone, so it is refused rather than guessed."""
    if next_attempt_at is not None and next_attempt_at.tzinfo is None:
        raise ValueError("next_attempt_at needs a timezone (use an aware datetime, e.g. UTC)")
    job = Job(job_type=job_type, payload=payload, max_attempts=max_attempts)
    if next_attempt_at is not None:
        job.next_attempt_at = next_attempt_at
    session.add(job)
    session.flush()
    return job


def claim_next_job(
    session: Session,
    *,
    worker_id: str,
    lease_seconds: int = 300,
    ignore_backoff: bool = False,
) -> Job | None:
    """Atomically claim the oldest eligible job: queued with its backoff
    elapsed, or running with an expired lease (its previous worker died
    without ever calling complete_job/fail_job). Increments `attempts` as
    part of this same claiming UPDATE -- not left for the caller to do
    once the job handler starts -- specifically so the count is committed
    before any handler work runs; see app/db/models.py's Job docstring
    and tests/test_job_queue.py's rollback test for why that ordering is
    the point.

    Two statements, not one: a SELECT to pick a candidate id, then a
    conditional UPDATE that repeats the full eligibility condition in its
    own WHERE clause (never `WHERE id = <candidate>` alone). That repeat
    is what makes a second, concurrently-racing call's UPDATE affect zero
    rows once the first one commits -- seeing app/db/models.py's Job
    docstring again: a single `UPDATE ... WHERE id = (SELECT ... LIMIT
    1)` doesn't give that guarantee, because Postgres only re-checks the
    outer WHERE on a lock conflict, not the condition baked into the
    subquery.

    `ignore_backoff` skips the next_attempt_at check -- for tests, so
    they don't have to sleep out a real backoff window. Production
    callers should leave it False.

    Returns the claimed row, or None if nothing was eligible or this call
    lost a race for the one candidate it found."""
    now = datetime.now(UTC)
    due = true() if ignore_backoff else (Job.next_attempt_at <= now)
    eligible = or_(
        and_(Job.status == "queued", due),
        and_(Job.status == "running", Job.lease_expires_at <= now),
    )

    candidate_id = session.execute(
        select(Job.id).where(eligible).order_by(Job.next_attempt_at, Job.created_at).limit(1)
    ).scalar_one_or_none()
    if candidate_id is None:
        return None

    result = session.execute(
        update(Job)
        .where(Job.id == candidate_id, eligible)
        .values(
            status="running",
            claimed_by=worker_id,
            attempts=Job.attempts + 1,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
        )
    )
    session.flush()
    if result.rowcount == 0:
        return None

    # The UPDATE above went through Core, not the ORM unit of work, so a
    # copy of this row already in the session's identity map (e.g. the one
    # enqueue_job just returned) would otherwise still show its
    # pre-claim attempts/status -- refresh forces a real read of what was
    # just written.
    job = session.get(Job, candidate_id)
    session.refresh(job)
    return job


def complete_job(session: Session, job_id: uuid.UUID, *, worker_id: str | None = None) -> bool:
    """Mark a job done. With `worker_id`, only if that worker still holds
    the job (status running, claimed_by that worker): a worker whose lease
    expired and whose job another worker has since reclaimed must not
    overwrite the new owner's claim. Returns whether this call applied.
    Without `worker_id` it is unconditional (the original behavior)."""
    stmt = update(Job).where(Job.id == job_id)
    if worker_id is not None:
        stmt = stmt.where(Job.claimed_by == worker_id, Job.status == "running")
    result = session.execute(stmt.values(status="done"))
    session.flush()
    return result.rowcount > 0


def extend_job_lease(
    session: Session, job_id: uuid.UUID, *, worker_id: str, lease_seconds: int
) -> bool:
    """Push a running job's lease out by `lease_seconds` from now -- the
    heartbeat app/jobs.py runs while a handler works, so a job that takes
    longer than JOB_LEASE_SECONDS is not handed to a second worker while
    the first is still honestly working on it. Only the current owner can
    extend (claimed_by == worker_id AND status running); returns False if
    the job is no longer this worker's, which tells the heartbeat to stop."""
    result = session.execute(
        update(Job)
        .where(Job.id == job_id, Job.claimed_by == worker_id, Job.status == "running")
        .values(lease_expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds))
    )
    session.flush()
    return result.rowcount > 0


def fail_job(
    session: Session,
    job_id: uuid.UUID,
    *,
    error: str,
    worker_id: str | None = None,
    permanent: bool = False,
) -> str:
    """Record a failed attempt, called by the worker that currently holds
    this job's lease -- never a second claim, and never sharing a
    transaction with whatever DB work the failing handler itself did (see
    claim_next_job's docstring on why the attempts increment already
    happened separately, before this call). Moves the job to 'dead' if
    attempts has reached max_attempts, otherwise back to 'queued' with
    next_attempt_at pushed out by compute_backoff_seconds. Returns the
    resulting status ('queued' or 'dead').

    `permanent=True` goes straight to 'dead' regardless of attempts: for a
    failure no retry can fix (a format with no AI-contract equivalent, a
    4xx from the AI service), where backing off and retrying max_attempts
    times only delays the same answer.

    `worker_id`: only apply if that worker still holds the job, exactly as
    complete_job's -- returns 'lost' (and changes nothing) if another worker
    has reclaimed it, so a slow worker's late failure can't clobber the
    current owner's claim."""
    job = session.get(Job, job_id)
    assert job is not None
    session.refresh(job)
    if worker_id is not None and (job.status != "running" or job.claimed_by != worker_id):
        return "lost"

    new_status = "dead" if permanent or job.attempts >= job.max_attempts else "queued"
    values: dict = {
        "status": new_status,
        "last_error": error,
        "claimed_by": None,
        "lease_expires_at": None,
    }
    if new_status == "queued":
        backoff = compute_backoff_seconds(job.attempts)
        values["next_attempt_at"] = datetime.now(UTC) + timedelta(seconds=backoff)

    stmt = update(Job).where(Job.id == job_id)
    if worker_id is not None:
        stmt = stmt.where(Job.claimed_by == worker_id, Job.status == "running")
    result = session.execute(stmt.values(**values))
    session.flush()
    if worker_id is not None and result.rowcount == 0:
        return "lost"
    session.refresh(job)
    return new_status


# A message in one of these statuses is still waiting for a human to rule on it, so the audio
# a moderator would listen to must outlive the retention window (OPEN_QUESTIONS #9). `blocked`
# is deliberately NOT here: a block is a ruling, and keeping blocked audio longer for an appeal
# is a retention/privacy policy decision for people (appeals are Week 9), not something to settle
# silently in a query. Add it here if they decide to.
_UNRESOLVED_STATUSES = ("held",)


def find_expired_media(session: Session, *, older_than: datetime) -> list[MediaObject]:
    """Every media_objects row whose created_at is strictly before
    `older_than` -- the retention sweeper's candidate list (app/retention.py)
    -- EXCEPT audio carried by a message that is still awaiting a ruling
    (`held`, not deleted): either the voice note itself or one of its
    renderings' audio. Read-only: doesn't touch storage or delete anything
    itself, same split as create_media_object/app/media.py (DB-only here, the
    actual file I/O stays with the caller)."""
    awaiting = (Message.status.in_(_UNRESOLVED_STATUSES), Message.deleted_at.is_(None))
    # A message under an OPEN appeal keeps its audio too (blocked ones are not in `awaiting`): the
    # moderator who answers the appeal needs to hear it, however old it is.
    under_appeal = (
        Message.id.in_(select(Appeal.message_id).where(Appeal.status == "open")),
        Message.deleted_at.is_(None),
    )
    original_audio = select(Message.media_object_id).where(
        *awaiting, Message.media_object_id.is_not(None)
    )
    rendering_audio = (
        select(MessageRendering.audio_media_object_id)
        .join(Message, Message.id == MessageRendering.message_id)
        .where(*awaiting, MessageRendering.audio_media_object_id.is_not(None))
    )
    # ...and except the voice of a calendar event still to come (Week 14): it was made when the
    # event was entered, which can be more than 30 days before the reminder has to be heard.
    upcoming_event_audio = (
        select(EventText.audio_media_object_id)
        .join(Event, Event.id == EventText.event_id)
        .where(
            Event.status.in_(("draft", "published")),
            Event.date >= today_in_india(),
            EventText.audio_media_object_id.is_not(None),
        )
    )
    appealed_original = select(Message.media_object_id).where(
        *under_appeal, Message.media_object_id.is_not(None)
    )
    appealed_rendering = (
        select(MessageRendering.audio_media_object_id)
        .join(Message, Message.id == MessageRendering.message_id)
        .where(*under_appeal, MessageRendering.audio_media_object_id.is_not(None))
    )
    return list(
        session.execute(
            select(MediaObject).where(
                MediaObject.created_at < older_than,
                MediaObject.id.not_in(original_audio),
                MediaObject.id.not_in(rendering_audio),
                MediaObject.id.not_in(upcoming_event_audio),
                MediaObject.id.not_in(appealed_original),
                MediaObject.id.not_in(appealed_rendering),
            )
        ).scalars()
    )


def delete_media_object(session: Session, media_id: uuid.UUID) -> None:
    """Deletes the media_objects row itself -- the retention sweeper
    (app/retention.py) calls this only AFTER it has already deleted the
    underlying bytes via MediaStorage.delete, same file-then-row ordering
    app/media.py's own cleanup-on-lost-race path uses, just inverted (there
    the DB row already exists and a losing file gets removed; here the row
    is what's being removed once the file is already gone)."""
    session.execute(delete(MediaObject).where(MediaObject.id == media_id))
    session.flush()
