"""The Erasure page: what it lists, that erasing asks twice, and what each decision sends."""

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest
from admin_console.erasure import ui as erasure_ui
from admin_console.erasure.source import (
    ErasureConflict,
    FixtureErasureSource,
    GatewayErasureSource,
    build_erasure_source_from_env,
    set_source,
)
from admin_console.org import ui
from admin_console.org.source import GatewayOrgSource, NoClearAnswer
from admin_console.source import SourceError
from fastapi.testclient import TestClient

import contracts.chat.mock.app as mock_app
from contracts.chat.mock import consent as mock_consent
from contracts.chat.mydata import ERASED_DISPLAY_NAME, ErasureImpact, ErasureStatus

ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "asha"}


def _run(coro_gen):
    async def go():
        return [step async for step in coro_gen]

    return asyncio.run(go())


# --- the words ---------------------------------------------------------------------------------


def test_the_impact_is_counted_in_plain_words_with_the_singular_right():
    words = erasure_ui.impact_words(
        ErasureImpact(messages=1, voice_notes=2, questions=0, suggestions=1, circles=1)
    )
    assert words == (
        "1 message, 2 voice notes, 0 questions, 1 bhajan suggestion. They belong to 1 circle."
    )


# --- the fixture source ------------------------------------------------------------------------


def test_the_sample_requests_are_valid_and_oldest_first_on_the_page():
    source = FixtureErasureSource()
    set_source(source)
    state = erasure_ui.ErasureState(_reflex_internal_init=True)
    state.load()
    set_source(None)
    assert [r.name for r in state.rows] == ["Kamala Devi", "Ravi Teja"]
    assert state.rows[0].has_reason and not state.rows[1].has_reason
    assert "42 messages, 11 voice notes" in state.rows[0].impact


def test_erasing_a_sample_person_reports_counts_and_a_second_try_is_a_conflict():
    source = FixtureErasureSource()
    first = source.fetch_pending()[0].request.id
    out = source.decide(first, "approve", None)
    assert out.request.status is ErasureStatus.COMPLETED
    assert out.request.user_display_name == ERASED_DISPLAY_NAME and out.request.reason is None
    assert out.report.messages_erased == 42 and out.report.media_files_deleted == 11
    with pytest.raises(ErasureConflict):
        source.decide(first, "decline", "no")


def test_declining_a_sample_request_needs_a_note():
    source = FixtureErasureSource()
    first = source.fetch_pending()[0].request.id
    with pytest.raises(SourceError):
        source.decide(first, "decline", "  ")
    out = source.decide(first, "decline", " Please call the office ")
    assert out.request.decision_note == "Please call the office" and out.report is None


# --- the environment ---------------------------------------------------------------------------


def test_a_fixture_environment_gives_the_sample_source():
    assert isinstance(build_erasure_source_from_env({}), FixtureErasureSource)


def test_a_gateway_environment_reuses_the_organisation_pages_connection():
    source = build_erasure_source_from_env(
        {
            "CONSOLE_SOURCE": "gateway",
            "CONSOLE_GATEWAY_URL": "http://g",
            "CONSOLE_GATEWAY_TOKEN": "t",
        }
    )
    assert isinstance(source, GatewayErasureSource) and "http://g" in source.label


# --- the gateway source, through the chat mock -------------------------------------------------


@pytest.fixture
def mock():
    mock_consent.reset()
    mock_app.reset() if hasattr(mock_app, "reset") else None
    with TestClient(mock_app.app) as client:
        yield client


def _source(client) -> GatewayErasureSource:
    return GatewayErasureSource(
        GatewayOrgSource("http://mock", "token", client=client, headers=ADMIN)
    )


def _ask(client, person="lakshmi", reason="please remove me"):
    resp = client.post(
        "/me/erasure-request", json={"reason": reason}, headers={"X-Mock-User-Id": person}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_the_gateway_source_lists_what_is_waiting(mock):
    request_id = _ask(mock)
    (item,) = _source(mock).fetch_pending()
    row = erasure_ui._to_row(item)
    assert row.id == request_id and row.reason == "please remove me"
    assert item.impact is not None


def test_erasing_through_the_gateway_source_empties_the_list_and_a_repeat_conflicts(mock):
    _ask(mock)
    source = _source(mock)
    (item,) = source.fetch_pending()

    out = source.decide(item.request.id, "approve", None)

    assert out.request.status is ErasureStatus.COMPLETED and out.report is not None
    assert source.fetch_pending() == []
    with pytest.raises(ErasureConflict):
        source.decide(item.request.id, "approve", None)


def test_declining_through_the_gateway_source_is_read_by_the_person(mock):
    _ask(mock)
    source = _source(mock)
    (item,) = source.fetch_pending()
    source.decide(item.request.id, "decline", "Please call the office first")
    mine = mock.get("/me/erasure-request", headers={"X-Mock-User-Id": "lakshmi"}).json()
    assert mine["status"] == "declined" and mine["decision_note"] == "Please call the office first"


def test_a_refused_account_gets_words_not_a_traceback():
    transport = httpx.MockTransport(lambda request: httpx.Response(403, json={"detail": "no"}))
    source = GatewayErasureSource(
        GatewayOrgSource(
            "http://g", "t", client=httpx.Client(transport=transport, base_url="http://g")
        )
    )
    with pytest.raises(SourceError, match="not an admin"):
        source.fetch_pending()


def test_the_requests_follow_the_contract():
    sent = []

    def handler(request):
        sent.append((request.method, request.url.path, dict(request.url.params), request.content))
        if request.method == "GET":
            return httpx.Response(200, json={"items": [], "next_cursor": None})
        return httpx.Response(409, json={"detail": "This request has already been decided"})

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://g")
    source = GatewayErasureSource(GatewayOrgSource("http://g", "t", client=http))
    assert source.fetch_pending() == []
    with pytest.raises(ErasureConflict):
        source.decide(uuid.UUID(int=1), "decline", "why")

    assert sent[0][:2] == ("GET", "/admin/erasure-requests") and sent[0][2]["status"] == "pending"
    assert sent[1][1] == f"/admin/erasure-requests/{uuid.UUID(int=1)}/decide"
    body = json.loads(sent[1][3])
    assert body["decision"] == "decline" and body["note"] == "why"


def test_any_other_refusal_is_not_taken_for_a_conflict():
    """The role guard is a 409 too: its words must reach the admin, not "someone else decided"."""
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(409, json={"detail": "Take the person's role away first"})
        ),
        base_url="http://g",
    )
    source = GatewayErasureSource(GatewayOrgSource("http://g", "t", client=http))
    with pytest.raises(SourceError, match="role away") as caught:
        source.decide(uuid.UUID(int=1), "approve", None)
    assert not isinstance(caught.value, ErasureConflict)


def test_following_the_cursor_to_the_end_and_refusing_a_loop():
    pages = {None: {"items": [], "next_cursor": "a"}, "a": {"items": [], "next_cursor": "a"}}
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")])
        ),
        base_url="http://g",
    )
    with pytest.raises(SourceError, match="same page twice"):
        GatewayErasureSource(GatewayOrgSource("http://g", "t", client=http)).fetch_pending()


# --- the page ----------------------------------------------------------------------------------


@pytest.fixture
def state():
    set_source(FixtureErasureSource())
    s = erasure_ui.ErasureState(_reflex_internal_init=True)
    s.load()
    yield s
    set_source(None)


def test_the_first_press_deletes_nothing(state):
    row = state.rows[0]
    state.ask_erase(row.id)
    assert state.mode == "approve" and state.selected_id == row.id
    assert len(state.rows) == 2 and not state.banner
    assert len(FixtureErasureSource().fetch_pending()) == 2


def test_erasing_needs_the_second_look_first(state):
    """`erase` does nothing unless the box was opened for that person: a stray call cannot erase."""
    row = state.rows[0]
    _run(state.erase())
    assert len(state.rows) == 2
    state.ask_decline(row.id)
    _run(state.erase())  # the decline box is open, not the erase one
    assert len(state.rows) == 2


def test_going_back_closes_the_box_and_clears_the_note(state):
    state.ask_decline(state.rows[0].id)
    state.set_note("x")
    state.cancel()
    assert (state.selected_id, state.mode, state.note) == ("", "", "")


def test_erasing_after_the_second_look_says_what_went_and_leaves_the_list_shorter(state):
    row = state.rows[0]
    state.ask_erase(row.id)
    _run(state.erase())
    assert [r.name for r in state.rows] == ["Ravi Teja"] and not state.busy
    assert state.banner == (
        "Kamala Devi's data was erased and the account closed: 42 messages, 11 voice files, "
        "2 questions."
    )
    assert not state.banner_is_error and state.selected_id == ""


def test_declining_needs_a_note_and_says_so_without_asking_the_gateway(state):
    row = state.rows[0]
    state.ask_decline(row.id)
    assert not state.can_decline
    _run(state.decline())
    assert state.banner_is_error and "note" in state.banner and len(state.rows) == 2
    state.set_note("Please call the office first")
    assert state.can_decline
    _run(state.decline())
    assert [r.name for r in state.rows] == ["Ravi Teja"]
    assert state.banner == "Kamala Devi's request was declined, and they can read your note."


def test_a_request_someone_else_decided_is_a_calm_message_and_a_fresh_list(state):
    row = state.rows[0]
    state.ask_erase(row.id)
    set_source(FixtureErasureSource())  # a different instance has none of these ids
    _run(state.erase())
    assert state.banner_is_error and "Someone else decided" in state.banner
    assert len(state.rows) == 2, "refreshed from the source"


def test_a_refusal_shows_the_gateways_words_and_changes_nothing(state, monkeypatch):
    class Refusing(FixtureErasureSource):
        def decide(self, request_id, decision, note):
            raise SourceError("Take the person's role away first, then erase them")

    set_source(Refusing())
    row = state.rows[0]
    state.ask_erase(row.id)
    _run(state.erase())
    assert state.banner_is_error
    assert state.banner == (
        "Nothing was changed for Kamala Devi. Take the person's role away first, then erase them"
    )
    assert len(state.rows) == 2 and not state.busy


# --- layout ------------------------------------------------------------------------------------


def test_the_page_is_in_the_navigation_and_is_the_current_one():
    assert ("Erasure", erasure_ui.ERASURE_ROUTE) in ui.NAV
    text = str(erasure_ui.erasure_page().render())
    assert '"aria-current":"page"' in text
    assert "Erase their data" in text and "Decline" in text


def test_the_second_look_says_it_cannot_be_undone_and_names_the_person():
    row = erasure_ui._to_row(FixtureErasureSource().fetch_pending()[0])
    text = str(erasure_ui._erase_box(row).render())
    assert "This cannot be undone." in text and "Yes, erase it all" in text
    assert "Kamala Devi" in text and "No, go back" in text


def test_only_the_second_look_can_erase_and_only_the_decline_box_can_decline():
    """The buttons a person sees first only open a box; the event that deletes is wired to the
    "Yes, erase it all" button alone."""
    import re

    row = erasure_ui._to_row(FixtureErasureSource().fetch_pending()[0])

    def events(component):
        return set(re.findall(r"erasure_state\.(\w+?)(?:_rx_state_)?\b", str(component.render())))

    assert {"ask_erase", "ask_decline"} <= events(erasure_ui._choices(row))
    assert not {"erase", "decline"} & events(erasure_ui._choices(row))
    assert "erase" in events(erasure_ui._erase_box(row))
    assert "decline" in events(erasure_ui._decline_box(row))
    assert "erase" not in events(erasure_ui._decline_box(row))


# --- when the gateway gives no clear answer (it erases first and answers after) ------------------


def _decide_against(handler):
    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://g")
    source = GatewayErasureSource(GatewayOrgSource("http://g", "t", client=http))
    with pytest.raises(SourceError) as caught:
        source.decide(uuid.UUID(int=1), "approve", None)
    return caught.value


def _raising(error):
    def handler(request):
        raise error("boom", request=request)

    return handler


@pytest.mark.parametrize(
    "handler",
    [
        _raising(httpx.ReadTimeout),
        _raising(httpx.RemoteProtocolError),
        lambda r: httpx.Response(500, json={"detail": "boom"}),
        lambda r: httpx.Response(502, text="bad gateway"),
        lambda r: httpx.Response(200, text="not json"),
    ],
)
def test_a_reply_that_says_neither_yes_nor_no_is_not_called_nothing_changed(handler):
    error = _decide_against(handler)
    assert isinstance(error, NoClearAnswer)
    assert "Nothing was changed" not in str(error)


@pytest.mark.parametrize(
    "handler",
    [
        _raising(httpx.ConnectError),
        _raising(httpx.ConnectTimeout),
        lambda r: httpx.Response(403, json={"detail": "no"}),
        lambda r: httpx.Response(422, json={"detail": "Say why"}),
    ],
)
def test_a_request_never_sent_or_refused_is_a_plain_failure(handler):
    assert not isinstance(_decide_against(handler), NoClearAnswer)


def test_an_unclear_answer_to_erase_says_we_do_not_know_and_reloads(state):
    class DoneThenSilent(FixtureErasureSource):
        def decide(self, request_id, decision, note):
            super().decide(request_id, decision, note)
            raise NoClearAnswer("The gateway did not answer within 10 s.")

    set_source(DoneThenSilent())
    state.load()
    row = state.rows[0]
    state.ask_erase(row.id)
    _run(state.erase())
    assert state.banner_is_error and not state.busy
    assert state.banner.startswith(f"We do not know whether this was done for {row.name}")
    assert "Nothing was changed" not in state.banner
    assert row.id not in {r.id for r in state.rows}, "the list is read again"
