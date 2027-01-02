"""
The Audit log page: who did what, filtered, and saved as CSV.

The log is append-only and this page only reads it. What is asserted: every entry is read (not
just the first page), plain words with real names, the filters, a CSV that a spreadsheet cannot
execute, and honest states when the log is long, empty or cannot be loaded.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from admin_console import audit
from admin_console.org import context, ui
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from admin_console.source import SourceError

from contracts.chat.admin_org import (
    AdminActionKind,
    AdminActionOut,
    AdminActionsOut,
    AdminUserCreate,
    SiteRole,
)


@pytest.fixture
def source():
    fresh = FixtureOrgSource()
    context.set_source(fresh)
    yield fresh
    context.set_source(None)


def _loaded() -> audit.AuditState:
    state = audit.AuditState()
    state.load()
    return state


def _person(source, name: str):
    return source.create_user(AdminUserCreate(name=name)).user


def _rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))


def _entry(when: datetime, action=AdminActionKind.USER_CREATE, **details) -> AdminActionOut:
    return AdminActionOut(
        id=str(uuid.uuid4()),
        admin_id=str(uuid.uuid4()),
        action=action,
        target_type="user",
        target_id=str(uuid.uuid4()),
        details=details,
        created_at=when,
    )


# --- reading the whole log -------------------------------------------------------------------
def _paged_gateway(pages: list[tuple[list[AdminActionOut], str | None]]) -> GatewayOrgSource:
    def handler(request: httpx.Request) -> httpx.Response:
        index = int(request.url.params.get("cursor", "0"))
        items, cursor = pages[index]
        body = AdminActionsOut(items=items, next_cursor=cursor)
        return httpx.Response(200, json=body.model_dump(mode="json"))

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://gw")
    return GatewayOrgSource("http://gw", "token", client=client)


def test_every_page_of_the_log_is_read() -> None:
    now = datetime.now(UTC)
    first, second = [_entry(now), _entry(now)], [_entry(now)]
    gateway = _paged_gateway([(first, "1"), (second, None)])

    entries, complete = gateway.list_all_actions()

    assert [e.id for e in entries] == [e.id for e in first + second] and complete is True


def test_a_gateway_that_repeats_a_page_is_an_error_not_a_loop() -> None:
    now = datetime.now(UTC)
    gateway = _paged_gateway([([_entry(now)], "1"), ([_entry(now)], "1")])
    with pytest.raises(SourceError, match="same page"):
        gateway.list_all_actions()


def test_a_log_longer_than_the_limit_says_it_is_incomplete() -> None:
    now = datetime.now(UTC)
    gateway = _paged_gateway([([_entry(now), _entry(now)], "1"), ([_entry(now)], None)])
    entries, complete = gateway.list_all_actions(limit=2)
    assert len(entries) == 2 and complete is False


def test_the_page_tells_the_admin_when_older_entries_are_not_shown(source, monkeypatch) -> None:
    monkeypatch.setattr(source, "list_all_actions", lambda: ([_entry(datetime.now(UTC))], False))
    assert "Older entries are not shown" in _loaded().notice


# --- plain words -----------------------------------------------------------------------------
def test_an_entry_says_who_did_what_to_whom_and_what_changed(source) -> None:
    person = _person(source, "Meera Joshi")
    source.set_user_role(person.id, SiteRole.MODERATOR)

    row = _loaded().shown[0]

    assert row.what == "Changed a person's role"
    assert row.target == "Meera Joshi"
    assert row.change == "elder → moderator"
    assert row.who == "Sample administrator"


def test_an_admin_who_is_on_the_members_list_is_named(source, monkeypatch) -> None:
    person = _person(source, "Meera Joshi")
    entry = _entry(datetime.now(UTC)).model_copy(update={"admin_id": person.id})
    monkeypatch.setattr(source, "list_all_actions", lambda: ([entry], True))
    assert _loaded().shown[0].who == "Meera Joshi"


def test_someone_no_longer_listed_is_named_by_a_short_id_not_guessed(source, monkeypatch) -> None:
    entry = _entry(datetime.now(UTC))
    monkeypatch.setattr(source, "list_all_actions", lambda: ([entry], True))
    row = _loaded().shown[0]
    assert row.who == f"Unknown person ({entry.admin_id[-8:]})"


# --- filters ---------------------------------------------------------------------------------
def test_filter_by_action_by_person_and_by_name(source) -> None:
    meera = _person(source, "Meera Joshi")
    _person(source, "Gopal Rao")
    source.set_user_role(meera.id, SiteRole.MODERATOR)
    state = _loaded()
    total = len(state.shown)

    state.set_action("Added a person")
    assert {r.what for r in state.shown} == {"Added a person"}

    state.set_target("meera")
    assert [r.target for r in state.shown] == ["Meera Joshi"]

    state.set_actor("Nobody by this name")
    assert state.shown == [] and state.shown_total == 0

    state.clear_filters()
    assert len(state.shown) == total and state.actor == audit.ANYONE


def test_dates_are_the_india_day(source, monkeypatch) -> None:
    # 20:00 UTC on the 27th is 01:30 on the 28th in India.
    entry = _entry(datetime(2026, 12, 27, 20, 0, tzinfo=UTC))
    monkeypatch.setattr(source, "list_all_actions", lambda: ([entry], True))
    state = _loaded()

    state.set_date_from("2026-12-28")
    assert len(state.shown) == 1 and state.shown[0].when.startswith("28 Dec 2026, 01:30")

    state.set_date_from("")
    state.set_date_to("2026-12-27")
    assert state.shown == []


def test_dates_the_wrong_way_round_are_explained(source) -> None:
    state = _loaded()
    state.set_date_from("2026-12-28")
    state.set_date_to("2026-12-01")
    assert "after" in state.date_problem


def test_a_long_result_is_shown_a_page_at_a_time(source, monkeypatch) -> None:
    now = datetime.now(UTC)
    entries = [_entry(now) for _ in range(audit.PAGE_SIZE + 3)]
    monkeypatch.setattr(source, "list_all_actions", lambda: (entries, True))
    state = _loaded()
    assert len(state.shown) == audit.PAGE_SIZE and state.shown_total == len(entries)
    state.show_more()
    assert len(state.shown) == len(entries)


# --- CSV -------------------------------------------------------------------------------------
def test_the_csv_holds_the_filtered_entries_and_keeps_every_script(source) -> None:
    _person(source, "లక్ష్మి")
    _person(source, "Gopal Rao")
    state = _loaded()
    state.set_target("లక్ష్మి")

    text = state.csv_text()

    assert text.startswith("\ufeff"), "so Excel reads Telugu and Hindi correctly"
    assert [r["Target"] for r in _rows(text)] == ["లక్ష్మి"]
    assert state.download_csv() is not None


@pytest.mark.parametrize("name", ["=1+1", "+44", "-2", "@cmd"])
def test_a_name_cannot_become_a_spreadsheet_formula(source, name) -> None:
    _person(source, name)
    assert _rows(_loaded().csv_text())[0]["Target"] == "'" + name


# --- states ----------------------------------------------------------------------------------
def test_a_failed_refresh_keeps_the_last_list_and_says_when_it_was_loaded(
    source, monkeypatch
) -> None:
    _person(source, "Meera Joshi")
    state = _loaded()
    before = state.shown

    def down():
        raise SourceError("Could not reach the gateway.")

    monkeypatch.setattr(source, "list_all_actions", down)
    state.load()

    assert state.shown == before and state.banner_is_error
    assert "Could not reach the gateway" in state.banner and state.loaded_at in state.banner


def test_a_first_load_that_fails_does_not_claim_the_log_is_empty(source, monkeypatch) -> None:
    def down():
        raise SourceError("Could not reach the gateway.")

    monkeypatch.setattr(source, "list_all_actions", down)
    state = _loaded()
    assert state.loaded_at == "" and state.banner_is_error
    assert state.empty_message == "The log could not be loaded."


def test_empty_and_no_match_read_differently(source, monkeypatch) -> None:
    monkeypatch.setattr(source, "list_all_actions", lambda: ([], True))
    assert _loaded().empty_message == "Nothing has been recorded yet."
    monkeypatch.setattr(source, "list_all_actions", lambda: ([_entry(datetime.now(UTC))], True))
    state = _loaded()
    state.set_target("no such name")
    assert state.empty_message == "No entry matches these filters."


# --- the page --------------------------------------------------------------------------------
def test_the_page_is_in_the_menu_and_says_what_it_does_not_cover() -> None:
    assert ("Audit log", audit.AUDIT_ROUTE) in ui.NAV
    text = str(audit.audit_page().render())
    assert "not recorded here" in text


def test_every_filter_has_a_name() -> None:
    props: list[str] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            props.extend(str(p) for p in node.get("props", []))
            node = list(node.values())
        if isinstance(node, list):
            for item in node:
                walk(item)

    walk(audit.audit_page().render())
    named = "\n".join(p for p in props if p.startswith('"aria-label"'))
    for name in ("Done by", "Action", "Name of person or circle", "From date", "To date"):
        assert name in named


def test_every_action_the_contract_names_has_plain_words() -> None:
    assert set(audit.ACTION_WORDS) == set(AdminActionKind)
