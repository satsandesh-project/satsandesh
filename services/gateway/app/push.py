"""Week 3 Phase 7: Web Push delivery for offline/quiet-hours recipients.

`is_quiet_hours` is a pure function — no DB, no network — so app/ws.py's
push-trigger decision is independently testable from wall-clock math.
`send_push` is the only thing in this module that touches the database or
the network, and it never raises: a bad or expired subscription for one of
a user's devices must not block delivery to their other devices, matching
the per-socket try/except precedent app/ws.py's own ConnectionManager
already established for the WS fan-out case.
"""

import hashlib
import ipaddress
import json
import logging
import re
import uuid
from datetime import UTC, datetime, time
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import requests
from contracts.chat.push import VAPID_PUBLIC_KEY_PATTERN, VapidPublicKeyOut
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from pywebpush import WebPushException, webpush
from sqlalchemy.orm import Session
from urllib3.exceptions import LocationParseError
from urllib3.util import parse_url

from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.models import Message
from app.db.models import User as DbUser
from app.db.repository import (
    delete_push_subscription,
    list_member_ids_for_circle,
    list_push_subscriptions_for_user,
    upsert_push_subscription,
)
from app.models import User

if TYPE_CHECKING:
    # Type-hint only — never executes at runtime. app/ws.py already imports
    # from this module (maybe_push_for_message below), so this module
    # importing ConnectionManager back from app/ws.py at module level would
    # be circular; maybe_push_for_message takes a connection_manager
    # instance as a parameter instead, precisely to avoid needing this
    # import for anything but the annotation.
    from app.ws import ConnectionManager

logger = logging.getLogger(__name__)

router = APIRouter()

# Confirmed default quiet-hours window (Step 0) for a user who has set a
# timezone but never explicitly picked start/end times of their own — NOT a
# DB server_default (see app/db/models.py's User.quiet_hours_start/end
# docstring: "unset" and "explicitly set to the default" are meaningfully
# different states), so the fallback lives here, at the one place that
# actually needs to resolve "unset" into a concrete window.
DEFAULT_QUIET_HOURS_START = time(20, 0)
DEFAULT_QUIET_HOURS_END = time(7, 0)


def is_quiet_hours(
    *,
    timezone: str | None,
    quiet_hours_start: time | None,
    quiet_hours_end: time | None,
    now: datetime | None = None,
) -> bool:
    """Whether `now` (real current time if not given) falls inside the
    user's quiet-hours window, interpreted in their own local time via
    `timezone` — never pre-converted to UTC and stored, so the window
    stays correct across DST transitions the schema doc's design question
    #4 already reasons about for `timezone` itself.

    No timezone means quiet hours can't be correctly computed in this
    user's local time — never block push for a user in this state (Step 0
    answer B) rather than silently assuming UTC.
    """
    if timezone is None:
        return False

    if now is None:
        now = datetime.now(UTC)

    start = quiet_hours_start if quiet_hours_start is not None else DEFAULT_QUIET_HOURS_START
    end = quiet_hours_end if quiet_hours_end is not None else DEFAULT_QUIET_HOURS_END

    local_time = now.astimezone(ZoneInfo(timezone)).time()

    if start <= end:
        return start <= local_time < end
    # Overnight wraparound (e.g. 20:00-07:00): "inside the window" means
    # at-or-after start OR before end, not a single contiguous range a
    # plain start <= local_time <= end comparison could express.
    return local_time >= start or local_time < end


# (connect, read) seconds for ONE push call. Without it `webpush()` waits for ever on a push service that
# accepts the connection and never answers (measured, 2026-10-16: still blocked after 150 s) and for the
# operating system's own limit on one that swallows packets (measured: 76 s), and a caller holding a
# database transaction meanwhile is cut off by Postgres after 30 s (app/db/base.py). A real push service
# answered in 0.3 to 0.9 s (FCM, 3 runs).
PUSH_TIMEOUT_S = (3.0, 5.0)
# How long the push service keeps a message for a phone it cannot reach right now. The library's own
# default is 0, "now or never", which loses every push to a sleeping or offline phone. An hour: a chat
# message older than that is not worth a buzz (a phone shows it as "New message" with no age). A caller
# that knows better says so: the satsang reminder asks for "until the satsang starts".
DEFAULT_TTL_S = 60 * 60


def endpoint_key(endpoint: str) -> str:
    """A push endpoint is a capability URL: store and compare its hash, not the URL."""
    return hashlib.sha256(endpoint.encode()).hexdigest()


def send_push(
    session: Session,
    *,
    user_id: uuid.UUID,
    title: str,
    body: str,
    data: dict[str, str] | None = None,
    ttl: int = DEFAULT_TTL_S,
    only: set[str] | None = None,
) -> list[str]:
    """Best-effort push to every device this user has subscribed. `data` is optional and is how a
    notification says where a tap should go (a service worker reads `data.url`); it is left out of
    the payload when empty, so a push that carries none is byte-for-byte what it always was.
    `ttl` is how many seconds it stays worth delivering. A single dead
    subscription (404/410 — the Push API's own signal that the
    endpoint is gone for good) is cleaned up and skipped; any other
    failure is logged and skipped. Either way, one bad subscription never
    stops delivery to the user's other devices.

    Returns the `endpoint_key`s that failed in a way worth trying again: the push service said
    429 or 5xx, or could not be connected to. A read timeout is not listed, because the service
    may have accepted the message and sending again could show it twice. `only` limits the send
    to those keys."""
    settings = get_settings()
    message: dict[str, object] = {"title": title, "body": body}
    if data:
        message["data"] = data
    payload = json.dumps(message)

    retry: list[str] = []
    for subscription in list_push_subscriptions_for_user(session, user_id=user_id):
        key = endpoint_key(subscription.endpoint)
        if only is not None and key not in only:
            continue
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=payload,
                vapid_private_key=settings.VAPID_PRIVATE_KEY,
                vapid_claims={"sub": settings.VAPID_SUBJECT},
                timeout=PUSH_TIMEOUT_S,
                ttl=ttl,
            )
        except WebPushException as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            if status_code in (404, 410):
                delete_push_subscription(session, endpoint=subscription.endpoint, user_id=user_id)
            else:
                if status_code is None or status_code == 429 or status_code >= 500:
                    retry.append(key)
                logger.warning(
                    "send_push: webpush failed for endpoint=%s status=%s",
                    subscription.endpoint,
                    status_code,
                )
        except requests.exceptions.ConnectionError:
            retry.append(key)
            logger.warning("send_push: could not connect for a subscription of %s", user_id)
        except Exception:
            # One bad subscription must not block delivery to this user's
            # other devices; see module docstring.
            logger.exception(
                "send_push: unexpected failure delivering to endpoint=%s", subscription.endpoint
            )
    return retry


def maybe_push_for_message(
    session: Session,
    *,
    message: Message,
    sender_id: uuid.UUID,
    connection_manager: "ConnectionManager",
) -> None:
    """Push whoever won't see `message` delivered live over a WS socket —
    shared by both delivery paths a message can take (app/ws.py's
    `message.send` and app/messages.py's `POST /messages`), so an
    HTTP-sent message to an offline recipient triggers a push exactly the
    same way a WS-sent one does, not silently skipped because only one of
    the two call sites remembered to wire it in.

    The "real recipients" set — the other DM party, or circle members —
    always excludes `sender_id`: a sender's own other connected devices
    matter for app/ws.py's separate WS-echo fan-out, but never for push,
    regardless of which path sent the message.

    `connection_manager` is passed in, not imported, so this module never
    needs a runtime import of app/ws.py — see the TYPE_CHECKING import
    above.
    """
    if message.target_type == "circle":
        real_recipient_ids = [
            member_id
            for member_id in list_member_ids_for_circle(session, circle_id=message.target_circle_id)
            if member_id != sender_id
        ]
    else:
        real_recipient_ids = [message.target_user_id]

    sender = session.get(DbUser, sender_id)
    push_title = sender.name if sender is not None else "New message"
    push_body = message.text if message.kind == "text" and message.text else "Sent a voice message"

    for recipient_id in real_recipient_ids:
        if connection_manager.is_connected(str(recipient_id)):
            # Already (or about to be) delivered live over WS; a push on
            # top would be redundant noise.
            continue
        recipient = session.get(DbUser, recipient_id)
        if recipient is None:
            continue
        if is_quiet_hours(
            timezone=recipient.timezone,
            quiet_hours_start=recipient.quiet_hours_start,
            quiet_hours_end=recipient.quiet_hours_end,
        ):
            continue
        send_push(session, user_id=recipient_id, title=push_title, body=push_body)


# --- HTTP routes ------------------------------------------------------------
#
# Gateway-local Pydantic models, not contracts/chat/ (Step 0's confirmed
# answer to design question C): there's no second consumer of this shape
# yet, so it isn't promoted into the shared contract package. Same
# router-in-the-same-module-as-the-domain-logic pattern as app/messages.py
# and app/circles.py.


class PushSubscriptionKeysIn(BaseModel):
    p256dh: str
    auth: str


# a dotted name whose last part starts with a letter: no single-label host (a neighbour on the compose
# network), and no number a resolver would read as an address
_PUBLIC_NAME = re.compile(r"([a-z0-9-]+\.)+[a-z][a-z0-9-]*")
_PRIVATE_SUFFIXES = (".home.arpa", ".internal", ".lan", ".local", ".localhost")


def _is_public_https(endpoint: str) -> bool:
    """A push service is https on a public name. The gateway sends a request to whatever is stored,
    so anything else would let a signed-in caller aim it at a machine only it can reach. Not covered:
    a public name that resolves, or redirects, to a private address."""
    if "\\" in endpoint:
        return False
    try:
        url = parse_url(endpoint)  # the parser `requests` itself uses, so both read the same host
    except LocationParseError:
        return False
    host = (url.host or "").strip("[]").rstrip(".").lower()
    if url.scheme != "https" or not host:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return bool(_PUBLIC_NAME.fullmatch(host)) and not host.endswith(_PRIVATE_SUFFIXES)


class PushSubscribeIn(BaseModel):
    endpoint: str
    keys: PushSubscriptionKeysIn

    @field_validator("endpoint")
    @classmethod
    def _a_push_service(cls, endpoint: str) -> str:
        if not _is_public_https(endpoint):
            raise ValueError("the endpoint must be a public https address")
        return endpoint


class PushUnsubscribeIn(BaseModel):
    endpoint: str


@router.post("/push/subscribe")
def post_push_subscribe(
    body: PushSubscribeIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    upsert_push_subscription(
        db,
        user_id=uuid.UUID(user.id),
        endpoint=body.endpoint,
        p256dh=body.keys.p256dh,
        auth=body.keys.auth,
    )
    from app.thoughts import schedule_for_user  # app.thoughts imports this module

    schedule_for_user(db, uuid.UUID(user.id))
    db.commit()
    return {"status": "ok"}


@router.post("/push/unsubscribe")
def post_push_unsubscribe(
    body: PushUnsubscribeIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    # Scoped to the caller's own user_id inside delete_push_subscription —
    # a no-op, not an error, whether the endpoint never existed or belongs
    # to someone else.
    delete_push_subscription(db, endpoint=body.endpoint, user_id=uuid.UUID(user.id))
    db.commit()
    return {"status": "ok"}


@router.get("/push/vapid-public-key", response_model=VapidPublicKeyOut)
def get_vapid_public_key() -> VapidPublicKeyOut:
    """The key a page subscribes with (contracts/chat/push.py). Public, so no sign-in. Served as
    configured; a value that is not the shape a browser takes (an uncompressed P-256 point, URL-safe
    base64) is refused with 503, and never echoed, so a misconfigured key shows up here and not as
    a failed subscribe on someone's phone."""
    key = get_settings().VAPID_PUBLIC_KEY
    if not re.fullmatch(VAPID_PUBLIC_KEY_PATTERN, key):
        raise HTTPException(status_code=503, detail="push is not configured on this server")
    return VapidPublicKeyOut(public_key=key)
