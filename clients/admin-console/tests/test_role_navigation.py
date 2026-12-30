"""
The grouped menu, and what each role may open. The gateway is the real enforcer; the console's
guard refuses the same things first, so a moderator is never shown an admin page that fails.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import reflex as rx
from admin_console import admin_console
from admin_console.org import ui
from admin_console.org.members import MembersState
from admin_console.signin import access, guard, session
from admin_console.signin import page as signin_page


@pytest.fixture
def personal(monkeypatch):
    monkeypatch.setenv("CONSOLE_SIGN_IN", "personal")


# --- the menu ----------------------------------------------------------------------------------
def test_the_menu_is_grouped_and_loses_no_page() -> None:
    groups = access.grouped(ui.NAV)
    assert [name for name, _ in groups] == [
        "", "Review", "People", "Messages", "System", "Records",
    ]  # fmt: skip
    listed = [link for _, links in groups for link in links]
    assert sorted(listed) == sorted(ui.NAV)
    assert dict(groups)["People"] == [
        ("Members", "/members"),
        ("Circles", "/circles"),
        ("Contacts", "/contacts"),
    ]


def test_a_page_added_by_another_branch_still_appears() -> None:
    """Open pull requests add one line each to NAV. Theirs must not vanish from the menu."""
    links = [*ui.NAV, ("Appeals", "/appeals"), ("Library", "/library"), ("Jobs", "/jobs")]
    groups = dict(access.grouped(links))
    assert ("Appeals", "/appeals") in groups["Review"]
    assert ("Library", "/library") in groups["Messages"]
    assert groups["More"] == [("Jobs", "/jobs")]


def test_the_menu_names_its_groups() -> None:
    text = str(ui.nav_bar("/circles").render())
    for name in ("Review", "People", "Messages", "System", "Records"):
        assert f'"aria-label":"{name}"' in text


def test_with_personal_sign_in_admin_links_depend_on_the_role(personal) -> None:
    assert "role_rx_state_" in str(ui.nav_bar("/").render())


def test_with_the_shared_token_the_menu_is_the_same_for_everyone(monkeypatch) -> None:
    monkeypatch.delenv("CONSOLE_SIGN_IN", raising=False)
    assert "role_rx_state_" not in str(ui.nav_bar("/").render())


# --- the rules ---------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/review", "/appeals", "/examples", "/security", "/examples/"])
def test_what_a_moderator_may_open(path) -> None:
    assert access.route_allowed("moderator", path)


@pytest.mark.parametrize(
    "path",
    ["/members", "/members/", "/circles", "/announce", "/health", "/digest", "/audit",
     "/erasure", "/library", "/something-new"],
)  # fmt: skip
def test_what_is_for_admins_only_including_pages_nobody_listed(path) -> None:
    assert access.route_allowed("admin", path)
    assert not access.route_allowed("moderator", path)


def test_a_role_the_console_does_not_know_gets_nothing() -> None:
    assert not access.route_allowed("elder", "/")
    assert not access.state_allowed("", "admin_console.exemplars")


def _every_state() -> list:
    found, todo = [], [rx.State]
    while todo:
        cls = todo.pop()
        todo.extend(cls.__subclasses__())
        if cls.__module__.startswith("admin_console") and cls is not signin_page.SignInState:
            found.append(cls)
    return found


def test_the_states_a_moderator_may_use_are_exactly_these() -> None:
    allowed = {
        c.__name__ for c in _every_state() if access.state_allowed("moderator", c.__module__)
    }
    assert allowed == {
        "State", "BhajanState", "ExamplesState", "PolicyState",
        "SessionState", "ReauthState", "SecurityState",
    }  # fmt: skip


# --- the guard ---------------------------------------------------------------------------------
class FakeState:
    def __init__(self, path: str) -> None:
        self.router = SimpleNamespace(
            session=SimpleNamespace(client_token="tab"), url=SimpleNamespace(path=path)
        )
        self.wiped = False

    def reset(self) -> None:
        self.wiped = True

    def dict(self) -> dict:
        return {}

    def _clean(self) -> None:
        pass


def _guard(role: str, path: str, state_cls, handler: str = "load"):
    store = session.Sessions(clock=lambda: 1000.0, idle_seconds=900)
    store.start("tab", "u1", "Asha", role, "tok")
    state = FakeState(path)
    event = SimpleNamespace(state_cls=state_cls, name=f"{state_cls.get_full_name()}.{handler}")

    async def run():
        out = await guard.Guard(store).preprocess(app=None, state=state, event=event)
        return out, session.current_token.get()

    out, token = asyncio.run(run())
    return out, token, state, store


def _destination(out) -> str:
    assert [e.name for e in out.events] == ["_redirect"]
    return str(out.events[0].payload["path"])


def test_a_moderator_cannot_run_an_admin_pages_events_from_anywhere(personal) -> None:
    """Hiding the link is not enough: an event can be sent from the review queue's page."""
    for path in ("/members", "/review", "/"):
        out, token, state, store = _guard("moderator", path, MembersState)
        assert token is None and state.wiped
        assert _destination(out).strip('"') == "/review"
        assert store.get("tab") is not None, "still signed in, just not allowed there"


def test_a_moderator_opening_an_admin_address_is_sent_to_the_queue(personal) -> None:
    """The Print page has no events of its own: the strip's 'who am I' is what catches it."""
    out, _, state, _ = _guard("moderator", "/digest", signin_page.SessionState, "show")
    assert out is not None and state.wiped and _destination(out).strip('"') == "/review"


def test_both_roles_still_reach_what_is_theirs(personal) -> None:
    for role in ("admin", "moderator"):
        out, token, _, _ = _guard(role, "/review", admin_console.State, "load_queue")
        assert (out, token) == (None, "tok")
    out, token, _, _ = _guard("admin", "/members", MembersState)
    assert (out, token) == (None, "tok")


def test_the_strip_learns_the_role(monkeypatch) -> None:
    assert "role" in signin_page.SessionState.__fields__
