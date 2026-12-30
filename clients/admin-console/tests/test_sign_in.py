"""
Per-person sign-in (admin_console/signin/): the encrypted vault, the sign-in session and its
timeouts, asking again before dangerous actions, and the guard every event passes through.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
import reflex as rx
from admin_console.bhajan.source import GatewayBhajanSource
from admin_console.org.source import GatewayOrgSource
from admin_console.signin import gateway, guard, session, settings, vault
from admin_console.signin import page as signin_page
from admin_console.source import (
    ConsoleConfigError,
    GatewayQueueSource,
    SourceError,
    build_source_from_env,
)

PASSPHRASE = "river lamp seven"
CODE = "c" * 43
FAST = {"n": 2**4, "r": 8, "p": 1}  # the real cost is deliberately slow
GATEWAY_ENV = {"CONSOLE_SOURCE": "gateway", "CONSOLE_GATEWAY_URL": "http://gw"}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def personal(monkeypatch):
    monkeypatch.setenv("CONSOLE_SIGN_IN", "personal")


# --- settings ----------------------------------------------------------------------------------
def test_sign_in_is_shared_unless_asked_for(monkeypatch) -> None:
    monkeypatch.delenv("CONSOLE_SIGN_IN", raising=False)
    assert settings.personal() is False


def test_a_mistyped_setting_fails_rather_than_leaving_sign_in_off() -> None:
    with pytest.raises(ConsoleConfigError, match="CONSOLE_SIGN_IN"):
        settings.personal({"CONSOLE_SIGN_IN": "persona1"})


def test_personal_sign_in_needs_no_shared_token_but_needs_a_gateway() -> None:
    env = {**GATEWAY_ENV, "CONSOLE_SIGN_IN": "personal"}
    assert isinstance(build_source_from_env(env), GatewayQueueSource)
    with pytest.raises(ConsoleConfigError, match="CONSOLE_SOURCE=gateway"):
        build_source_from_env({"CONSOLE_SIGN_IN": "personal"})


# --- whose token a request carries -------------------------------------------------------------
def _capture(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"items": []})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://gw")


def _send_from_each_source(client) -> None:
    GatewayQueueSource("http://gw", "shared", client=client)._send("GET", "/x")
    GatewayOrgSource("http://gw", "shared", client=client)._send("GET", "/x")
    GatewayBhajanSource("http://gw", "shared", client=client)._send("Loading", "GET", "/x")


def test_every_source_sends_the_signed_in_persons_token(personal) -> None:
    seen: list = []
    session.current_token.set("mine")
    _send_from_each_source(_capture(seen))
    session.current_token.set(None)
    assert seen == ["Bearer mine"] * 3


def test_with_nobody_signed_in_nothing_is_sent(personal) -> None:
    seen: list = []
    session.current_token.set(None)
    with pytest.raises(SourceError, match="not signed in"):
        GatewayOrgSource("http://gw", "shared", client=_capture(seen))._send("GET", "/x")
    assert seen == [], "never falls back to a shared token"


def test_shared_mode_sends_the_configured_token(monkeypatch) -> None:
    monkeypatch.delenv("CONSOLE_SIGN_IN", raising=False)
    seen: list = []
    _send_from_each_source(_capture(seen))
    assert seen == ["Bearer shared"] * 3


# --- the vault ---------------------------------------------------------------------------------
def _vault(tmp_path, clock) -> vault.Vault:
    return vault.Vault(tmp_path / "accounts.json", clock=clock, cost=FAST)


def test_the_token_comes_back_only_with_the_passphrase(tmp_path, clock) -> None:
    store = _vault(tmp_path, clock)
    store.enrol("u1", "Asha", PASSPHRASE, "secret-token")

    assert store.accounts() == [("u1", "Asha")]
    assert store.open("u1", PASSPHRASE) == "secret-token"
    on_disk = (tmp_path / "accounts.json").read_text(encoding="utf-8")
    assert "secret-token" not in on_disk and PASSPHRASE not in on_disk
    with pytest.raises(vault.VaultError, match="did not match"):
        store.open("u1", "not the passphrase")
    with pytest.raises(vault.VaultError, match="did not match"):
        store.open("nobody", PASSPHRASE)


def test_a_short_passphrase_is_refused(tmp_path, clock) -> None:
    with pytest.raises(vault.VaultError, match="at least"):
        _vault(tmp_path, clock).enrol("u1", "Asha", "short", "t")


def test_guessing_is_locked_out_for_a_while(tmp_path, clock) -> None:
    store = _vault(tmp_path, clock)
    store.enrol("u1", "Asha", PASSPHRASE, "t")
    for _ in range(vault.MAX_TRIES):
        with pytest.raises(vault.VaultError):
            store.open("u1", "wrong passphrase")
    with pytest.raises(vault.VaultError, match="Too many"):
        store.open("u1", PASSPHRASE)
    clock.now += vault.LOCK_SECONDS + 1
    assert store.open("u1", PASSPHRASE) == "t"


def test_a_damaged_file_is_reported_and_never_overwritten(tmp_path, clock) -> None:
    path = tmp_path / "accounts.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(vault.VaultError, match="damaged"):
        _vault(tmp_path, clock).enrol("u1", "Asha", PASSPHRASE, "t")
    assert path.read_text(encoding="utf-8") == "{not json"


# --- the gateway's part ------------------------------------------------------------------------
def _gateway(role="admin", claim_status=200, me_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/onboarding/claim":
            assert json.loads(request.content)["claim_code"] == CODE
            body = {"access_token": "tok", "user_id": "u1", "display_name": "Asha"}
            return httpx.Response(claim_status, json={**body, "language": "en"})
        assert request.headers["authorization"] == "Bearer tok"
        me = {"id": "u1", "name": "Asha", "preferred_language": "en", "role": role}
        return httpx.Response(me_status, json=me)

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://gw")


@pytest.mark.parametrize("pasted", [CODE, f" https://app.example.org/claim#claim={CODE} "])
def test_a_code_or_the_whole_link_can_be_pasted(pasted) -> None:
    person = gateway.redeem("http://gw", pasted, client=_gateway())
    assert (person.user_id, person.name, person.role, person.token) == (
        "u1",
        "Asha",
        "admin",
        "tok",
    )


def test_an_elder_cannot_sign_in_to_the_console() -> None:
    with pytest.raises(gateway.SignInError, match="not an admin or moderator"):
        gateway.redeem("http://gw", CODE, client=_gateway(role="elder"))


def test_a_used_or_expired_code_says_so() -> None:
    with pytest.raises(gateway.SignInError, match="already been used"):
        gateway.redeem("http://gw", CODE, client=_gateway(claim_status=410))


def test_nonsense_is_not_sent_anywhere() -> None:
    with pytest.raises(gateway.SignInError, match="not a sign-in code"):
        gateway.redeem("http://gw", "hello", client=_gateway())


def test_a_token_that_has_run_out_asks_for_a_new_code() -> None:
    with pytest.raises(gateway.SignInError, match="run out"):
        gateway.whoami("http://gw", "tok", client=_gateway(me_status=401))


# --- sessions ----------------------------------------------------------------------------------
def _sessions(clock) -> session.Sessions:
    return session.Sessions(clock=clock, idle_seconds=900)


def test_an_idle_session_ends_and_activity_keeps_it(clock) -> None:
    store = _sessions(clock)
    store.start("tab", "u1", "Asha", "admin", "tok")
    clock.now += 800
    assert store.get("tab") is not None
    store.touch("tab")
    clock.now += 800
    assert store.get("tab") is not None
    clock.now += 901
    assert store.get("tab") is None


def test_even_a_busy_session_ends_after_a_working_day(clock) -> None:
    store = _sessions(clock)
    store.start("tab", "u1", "Asha", "admin", "tok")
    for _ in range(session.MAX_SECONDS // 600 + 1):
        clock.now += 600
        store.touch("tab")
    assert store.get("tab") is None


def test_a_session_belongs_to_one_browser_tab(clock) -> None:
    store = _sessions(clock)
    store.start("tab", "u1", "Asha", "admin", "tok")
    assert store.get("another tab") is None and store.get("") is None


def test_the_passphrase_is_wanted_again_after_five_minutes(clock) -> None:
    store = _sessions(clock)
    store.start("tab", "u1", "Asha", "admin", "tok")
    assert store.get("tab").recently_confirmed(clock())
    clock.now += session.REAUTH_SECONDS + 1
    assert not store.get("tab").recently_confirmed(clock())
    store.confirmed("tab")
    assert store.get("tab").recently_confirmed(clock())


# --- the guard ---------------------------------------------------------------------------------
class FakeState:
    """Enough of the root state for the guard: whose tab, and what it can wipe."""

    def __init__(self) -> None:
        self.router = SimpleNamespace(session=SimpleNamespace(client_token="tab"))
        self.wiped = False
        self.prompt = SimpleNamespace(needed=False, problem="")

    def reset(self) -> None:
        self.wiped = True

    def dict(self) -> dict:
        return {}

    def _clean(self) -> None:
        pass

    async def get_state(self, cls):
        return self.prompt


def _event(state_cls, handler: str):
    return SimpleNamespace(state_cls=state_cls, name=f"{state_cls.get_full_name()}.{handler}")


def _guard(store, state, event):
    """(what the guard answered, the token the handler would then use)."""

    async def run():
        out = await guard.Guard(store).preprocess(app=None, state=state, event=event)
        return out, session.current_token.get()

    return asyncio.run(run())


def test_nothing_runs_for_someone_not_signed_in(personal, clock) -> None:
    from admin_console.org.members import MembersState

    state = FakeState()
    out, token = _guard(_sessions(clock), state, _event(MembersState, "load"))

    assert out is not None and state.wiped, "blocked, and whatever was on screen is cleared"
    assert [e.name for e in out.events] == ["_redirect"]
    assert token is None


def test_the_sign_in_page_itself_works_without_a_session(personal, clock) -> None:
    state = FakeState()
    for handler in ("load", "sign_in", "enrol"):
        event = _event(signin_page.SignInState, handler)
        assert _guard(_sessions(clock), state, event)[0] is None


def test_a_signed_in_persons_token_is_used_for_their_event(personal, clock) -> None:
    from admin_console.org.members import MembersState

    store, state = _sessions(clock), FakeState()
    store.start("tab", "u1", "Asha", "admin", "tok")

    out, token = _guard(store, state, _event(MembersState, "load"))

    assert out is None and token == "tok" and not state.wiped


def test_the_idle_check_does_not_count_as_being_there(personal, clock) -> None:
    store, state = _sessions(clock), FakeState()
    store.start("tab", "u1", "Asha", "admin", "tok")
    for _ in range(3):
        clock.now += 400
        out, _ = _guard(store, state, _event(signin_page.SessionState, "heartbeat"))
    assert out is not None and state.wiped and store.get("tab") is None


def test_signing_out_ends_the_session_and_clears_the_screen(personal, clock) -> None:
    store, state = _sessions(clock), FakeState()
    store.start("tab", "u1", "Asha", "admin", "tok")

    out, _ = _guard(store, state, _event(signin_page.SessionState, "sign_out"))

    assert out is not None and state.wiped and store.get("tab") is None


@pytest.mark.parametrize("state_name,handler", sorted(guard.DANGEROUS))
def test_every_dangerous_action_named_really_exists(state_name, handler) -> None:
    assert callable(getattr(guard.state_class(state_name), handler))


def test_a_dangerous_action_waits_for_the_passphrase(personal, clock) -> None:
    from admin_console.org.circles import CirclesState

    store, state = _sessions(clock), FakeState()
    store.start("tab", "u1", "Asha", "admin", "tok")
    clock.now += session.REAUTH_SECONDS + 1

    out, token = _guard(store, state, _event(CirclesState, "confirm_remove"))

    assert out is not None and token is None and state.prompt.needed and not state.wiped
    store.confirmed("tab")
    assert _guard(store, state, _event(CirclesState, "confirm_remove"))[0] is None


# --- the pages themselves ----------------------------------------------------------------------
def test_the_sign_in_page_and_the_signed_in_strip_can_be_built() -> None:
    """The console compiles every page at start-up, so a component mistake stops it starting."""
    shown = str(signin_page.sign_in_page().render())
    assert "Your name" in shown and "Sign-in code or link" in shown
    assert "Sign out" in str(signin_page.session_bar().render())


def _page_states() -> list:
    """Every state the console defines, however deeply, except the sign-in page's own."""
    from admin_console import admin_console  # noqa: F401  (importing defines them all)

    found, todo = [], [rx.State]
    while todo:
        cls = todo.pop()
        todo.extend(cls.__subclasses__())
        if cls.__module__.startswith("admin_console") and cls is not signin_page.SignInState:
            found.append(cls)
    return sorted(found, key=lambda c: c.__name__)


def test_no_page_state_is_reachable_signed_out(personal, clock) -> None:
    """The queue's state is called `State`, like Reflex's own, and once slipped through."""
    states = _page_states()
    assert {"State", "MembersState", "BhajanState"} <= {c.__name__ for c in states}
    for cls in states:
        out, token = _guard(_sessions(clock), FakeState(), _event(cls, "load_queue"))
        assert out is not None and token is None, cls


def test_the_review_queue_gets_the_signed_in_persons_token(personal, clock) -> None:
    from admin_console.admin_console import State

    store, state = _sessions(clock), FakeState()
    store.start("tab", "u1", "Asha", "admin", "tok")
    assert _guard(store, state, _event(State, "load_queue")) == (None, "tok")
