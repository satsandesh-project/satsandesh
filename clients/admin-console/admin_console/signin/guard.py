"""The server-side gate every event passes through before its handler runs.

Hiding a button is not access control: anything can send an event. So with personal sign-in
this middleware refuses every event from a tab with no live session (except the sign-in
page's own), refuses what the person's role may not do (access.py), hands the
signed-in person's token to the handler, and holds back dangerous
actions until the passphrase has been typed recently.
"""

from __future__ import annotations

import importlib

import reflex as rx
from reflex.middleware import Middleware
from reflex.state import (
    FrontendEventExceptionState,
    OnLoadInternalState,
    StateUpdate,
    UpdateVarsInternalState,
    _resolve_delta,
)
from reflex_base.event import Event

from admin_console.signin import access, session

SIGN_IN_ROUTE = "/sign-in"

# (state class, handler) -> ask for the passphrase again if it was not typed recently.
# Who may do what, what is taken away, and what cannot be taken back.
DANGEROUS = {
    ("CirclesState", "confirm_remove"),
    ("CirclesState", "change_member_role"),
    ("MembersState", "change_role"),
    ("MembersState", "show_claim"),  # a sign-in code is the keys to that account
    ("AnnounceState", "send"),
    ("ExamplesState", "switch_off"),
    ("BulkState", "apply"),  # many people's circles at once
    ("BulkState", "undo"),
    ("ImportState", "confirm"),  # many accounts at once, and none can be removed
    ("ContactsState", "save"),  # who hears that something is wrong
    ("ContactsState", "confirm_remove"),
    ("ContactsState", "remove_device"),
}
_MODULES = {
    "CirclesState": "admin_console.org.circles",
    "MembersState": "admin_console.org.members",
    "AnnounceState": "admin_console.org.announce",
    "ExamplesState": "admin_console.exemplars",
    "BulkState": "admin_console.org.bulk",
    "ImportState": "admin_console.org.imports",
    "ContactsState": "admin_console.people",
}
# Reflex's own events, needed before anyone is signed in. They run no page's code. Matched by
# class, not by name: the review queue's state is also called `State`.
_PLUMBING = {
    rx.State,
    OnLoadInternalState,
    UpdateVarsInternalState,
    FrontendEventExceptionState,
}


def state_class(name: str):
    return getattr(importlib.import_module(_MODULES[name]), name)


def _redirect(route: str) -> list:
    return Event.from_event_type(rx.redirect(route))


def _wipe(state) -> None:
    """Every state var back to its default, without telling the page it is loading again."""
    hydrated = getattr(state, "is_hydrated", None)
    state.reset()
    if hydrated is not None:
        state.is_hydrated = hydrated


class Guard(Middleware):
    def __init__(self, sessions: session.Sessions | None = None) -> None:
        self.sessions = sessions or session.sessions

    async def preprocess(self, app, state, event) -> StateUpdate | None:
        from admin_console.signin.page import ReauthState, SessionState, SignInState

        session.current_token.set(None)
        tab = state.router.session.client_token
        cls = event.state_cls
        handler = event.name.rsplit(".", 1)[-1]
        found = self.sessions.get(tab)

        if cls is SessionState and handler == "sign_out":
            self.sessions.end(tab)
            return await self._leave(state, SIGN_IN_ROUTE)
        if cls in _PLUMBING:
            # A fresh load with no session must not be sent the last person's screen.
            if found is None and handler == "hydrate":
                _wipe(state)
            return None
        if cls is SignInState:
            if handler == "load":
                _wipe(state)  # nothing of the last person's stays behind
            return None
        if found is None:
            return await self._leave(state, SIGN_IN_ROUTE)
        if cls is SessionState and handler == "heartbeat":
            return None  # the page asking "am I still signed in?" is not the person being there

        # Both, because either alone can be got round: an event can be sent from a page the
        # person may open, and a page with no events of its own can be typed into the address bar.
        path = getattr(getattr(state.router, "url", None), "path", "")
        if not access.state_allowed(found.role, cls.__module__) or (
            path and not access.route_allowed(found.role, path)
        ):
            return await self._leave(state, access.landing(found.role))

        self.sessions.touch(tab)
        if (cls.__name__, handler) in DANGEROUS and not found.recently_confirmed(
            self.sessions.clock()
        ):
            prompt = await state.get_state(ReauthState)
            prompt.needed, prompt.problem = True, ""
            delta = await _resolve_delta(state.dict())
            state._clean()
            return StateUpdate(delta=delta, events=[])
        session.current_token.set(found.token)
        return None

    async def _leave(self, state, route: str) -> StateUpdate:
        """Wipe the tab's screen and send it elsewhere."""
        _wipe(state)
        delta = await _resolve_delta(state.dict())
        state._clean()
        return StateUpdate(delta=delta, events=_redirect(route))
