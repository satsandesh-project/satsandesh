"""The Home page: what needs a person, what happened today, and one search over it all."""

from __future__ import annotations

import pytest
from admin_console import admin_console as review
from admin_console import home
from admin_console.org import context, ui
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from admin_console.signin import access
from admin_console.source import FixtureQueueSource, SourceError
from fastapi.testclient import TestClient
from test_health_tiles import monitored

from contracts.chat.admin_org import AdminUserCreate
from contracts.chat.mock import app as mock_app


@pytest.fixture(autouse=True)
def sources(monkeypatch):
    monkeypatch.delenv("CONSOLE_MONITOR_STATE_DIR", raising=False)
    org = FixtureOrgSource()
    context.set_source(org)
    before = review._source
    review.set_source(FixtureQueueSource())
    yield org
    context.set_source(None)
    review.set_source(before)


def load():
    state = home.HomeState()
    state.load()
    return state


def search(query: str):
    state = home.HomeState()
    state.search({"query": query})
    return state


def groups(state) -> dict:
    return {g.name: g for g in state.groups}


def test_home_is_the_front_page_and_the_queue_has_moved() -> None:
    routes = {route.strip("/") for route in review.app._unevaluated_pages}
    assert {"", "review"} <= routes or {"index", "review"} <= routes
    assert ("Home", "/") in ui.NAV and ("Review queue", "/review") in ui.NAV
    assert "Search" in str(home.home_page().render())


def test_a_moderator_lands_on_the_review_queue_not_on_home() -> None:
    assert not access.route_allowed("moderator", "/")
    assert access.route_allowed("moderator", "/review")
    assert not access.state_allowed("moderator", "admin_console.home")
    assert (access.landing("moderator"), access.landing("admin")) == ("/review", "/")


def test_what_needs_a_person() -> None:
    state = load()
    items = {i.title: i for i in state.attention}

    held = items["Messages waiting for a moderator"]
    assert (held.figure, held.href) == ("2", "/review")
    assert "28 hours" in held.note
    assert items["Tasks that failed"].figure == "0"
    for missing in ("Appeals due", "Requests to erase data"):
        assert items[missing].figure == "—" and "not" in items[missing].note.lower()
    assert state.status == "Needs attention"
    assert any(a.title == "Longest wait for a moderator" for a in state.alerts)


def test_the_monitor_gives_the_status_and_the_open_alerts(tmp_path, monkeypatch) -> None:
    readings = {"gateway": [1] * 3, "gateway_ready": [1] * 3, "queue_depth": [30] * 3}
    monitored(tmp_path, monkeypatch, readings)
    state = load()

    assert state.status == "Degraded: something needs attention"
    assert [a.title for a in state.alerts] == ["Waiting work"]
    assert state.alerts[0].advice


def test_with_the_server_down_home_still_says_so(tmp_path, monkeypatch) -> None:
    monitored(tmp_path, monkeypatch, {"gateway": [0] * 4, "gateway_ready": [0] * 4})
    context.set_source(GatewayOrgSource("http://127.0.0.1:1", "token", timeout_s=1))
    state = load()

    assert state.status == "Down: people cannot use the app"
    assert state.alerts and state.error == ""
    assert all(i.figure == "—" for i in state.attention)
    assert state.activity == [] and "could not" in state.activity_note.lower()


def test_someone_the_server_refuses_sees_nothing(tmp_path, monkeypatch) -> None:
    monitored(tmp_path, monkeypatch, {"gateway": [1] * 3, "gateway_ready": [1] * 3})
    context.set_source(
        GatewayOrgSource(
            "http://testserver",
            "token",
            headers={"X-Mock-Role": "moderator"},
            client=TestClient(mock_app.app),
        )
    )
    state = load()

    assert state.alerts == [] and state.attention == [] and state.status == ""
    assert "Could not" in state.error


def test_todays_activity_is_counted_in_plain_words(sources) -> None:
    for name in ("Meera", "Ravi"):
        sources.create_user(AdminUserCreate(name=name, preferred_language="te"))
    state = load()

    assert {(a.text, a.count) for a in state.activity} >= {("Added a person", 2)}
    assert any("Ravi" in line for line in state.recent)


def test_one_search_finds_people_circles_messages_and_log_entries(sources) -> None:
    sources.create_user(AdminUserCreate(name="Zarina Begum", preferred_language="te"))
    found = groups(search("zarina"))
    assert found["Members"].hits[0].text == "Zarina Begum"
    assert found["Members"].hits[0].href.startswith("/members/")
    assert found["Audit log"].hits[0].href == "/audit"

    circle = sources.list_circles()[0]
    assert groups(search(circle.name[:4]))["Circles"].hits[0].text == circle.name

    message = review._source.fetch_queue().items[0]
    word = (message.original_text or message.pivot_text_en).split()[0]
    assert groups(search(word))["Held messages"].hits[0].href == "/review"


def test_search_asks_for_two_letters_and_says_when_nothing_matches() -> None:
    assert search(" a ").groups == [] and "two" in search("a").search_note
    state = search("qqqqzz")
    assert state.groups == [] and "Nothing" in state.search_note


def test_a_long_result_says_how_many_more(sources) -> None:
    for i in range(home.PER_GROUP + 3):
        sources.create_user(AdminUserCreate(name=f"Copy {i}", preferred_language="en"))
    members = groups(search("copy"))["Members"]
    assert len(members.hits) == home.PER_GROUP and members.more == "3 more. Narrow the search."


def test_a_source_that_fails_is_named_and_the_rest_still_search(monkeypatch) -> None:
    def broken():
        raise SourceError("down")

    monkeypatch.setattr(review._source, "fetch_queue", broken)
    state = search("circle")
    assert "held messages" in state.search_note.lower()


def test_text_matches_however_the_letters_were_typed() -> None:
    assert home.matches("é", ["Cafe\u0301"])  # composed and decomposed are the same letter
    assert home.matches("RAVI", ["ravi kumar"])


def test_on_a_phone_home_sits_beside_the_title_not_on_a_row_of_its_own() -> None:
    assert '["position"] : "absolute"' in str(ui.nav_bar("/review").render())
