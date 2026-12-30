"""Who is signed in, and whose token the current event uses.

A session lives in this process's memory, keyed by the browser tab's Reflex client token, so
a restart signs everyone out. The token never goes into a Reflex state var: those are sent to
the browser.
"""

from __future__ import annotations

import contextvars
import dataclasses
import time
from collections.abc import Callable

from admin_console.signin import settings
from admin_console.source import SourceError

MAX_SECONDS = 12 * 3600  # however busy, sign in again after a working day
REAUTH_SECONDS = 5 * 60  # a dangerous action wants the passphrase this recently

# Set by the guard for the event being handled, read when a request is sent.
current_token: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "console_token", default=None
)


def gateway_headers(base: dict[str, str]) -> dict[str, str]:
    """The headers for a gateway request. With personal sign-in the shared token is never used."""
    if not settings.personal():
        return base
    token = current_token.get()
    if not token:
        raise SourceError("You are not signed in. Sign in again, then repeat what you were doing.")
    return {**base, "Authorization": f"Bearer {token}"}


@dataclasses.dataclass
class Session:
    user_id: str
    name: str
    role: str
    token: str = dataclasses.field(repr=False)
    started: float = 0.0
    last_seen: float = 0.0
    confirmed_at: float = 0.0

    def recently_confirmed(self, now: float) -> bool:
        return now - self.confirmed_at <= REAUTH_SECONDS


class Sessions:
    def __init__(
        self, *, clock: Callable[[], float] = time.monotonic, idle_seconds: int | None = None
    ) -> None:
        self.clock = clock
        self._idle = idle_seconds
        self._all: dict[str, Session] = {}

    def start(self, tab: str, user_id: str, name: str, role: str, token: str) -> None:
        now = self.clock()
        self._all[tab] = Session(user_id, name, role, token, now, now, now)

    def get(self, tab: str) -> Session | None:
        """The live session for this tab, or None. An ended one is forgotten."""
        found = self._all.get(tab)
        if found is None:
            return None
        now, idle = self.clock(), self._idle or settings.idle_seconds()
        if now - found.last_seen > idle or now - found.started > MAX_SECONDS:
            del self._all[tab]
            return None
        return found

    def touch(self, tab: str) -> None:
        if found := self._all.get(tab):
            found.last_seen = self.clock()

    def confirmed(self, tab: str) -> None:
        if found := self._all.get(tab):
            found.confirmed_at = found.last_seen = self.clock()

    def end(self, tab: str) -> None:
        self._all.pop(tab, None)


sessions = Sessions()
