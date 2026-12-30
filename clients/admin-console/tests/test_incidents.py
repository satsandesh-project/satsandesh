"""Incidents: what the monitor records, and what the two pages say about it."""

from __future__ import annotations

import sqlite3
import time

import pytest
from admin_console import admin_console as review
from admin_console import incidents
from admin_console.org import context, ui
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from admin_console.signin import access
from alerting.monitor import Monitor
from alerting.rules import Sample
from alerting.store import Store
from fastapi.testclient import TestClient

from contracts.chat.mock import app as mock_app


class Watched:
    """A monitor with a fake clock, and a gateway and queue the test sets."""

    def __init__(self, folder, start: float):
        self.folder, self.now = folder, start
        self.values = {"gateway": 1, "gateway_ready": 1, "queue_depth": 0}

    def run(self, rounds: int = 1, **values):
        self.values.update(values)
        monitor = Monitor(
            Store(self.folder / "monitor.db"),
            [lambda now: [Sample(c, now, v) for c, v in self.values.items()]],
            clock=lambda: self.now,
        )
        for _ in range(rounds):
            self.now += 30
            monitor.tick()
        return monitor.store


@pytest.fixture(autouse=True)
def sources(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_MONITOR_STATE_DIR", str(tmp_path / "monitor"))
    monkeypatch.setenv("CONSOLE_STATE_DIR", str(tmp_path / "console"))
    context.set_source(FixtureOrgSource())
    yield
    context.set_source(None)


@pytest.fixture
def watched(tmp_path):
    return Watched(tmp_path / "monitor", time.time() - 3600)


def outage(watched):
    """Five minutes of waiting work, over again and long enough fine to count, ending now."""
    watched.now = time.time() - 30 * 25
    watched.run(3)
    watched.run(10, queue_depth=30)
    return watched.run(12, queue_depth=0)


def page(cls):
    state = cls()
    state.load()
    return state


def test_an_incident_has_a_start_an_end_and_its_worst_severity(watched) -> None:
    watched.run(3)
    began = watched.now + 30
    watched.run(2, queue_depth=8)
    watched.run(3, queue_depth=30)
    store = watched.run(1, queue_depth=8)
    (open_,) = store.incidents()
    assert (open_["rule"], open_["started"], open_["ended"]) == ("queue_depth", began, None)
    assert open_["severity"] == "critical"  # the worst it got, not the latest

    closed_at = watched.now + 30
    (done,) = watched.run(11, queue_depth=0).incidents()
    assert done["ended"] == closed_at
    assert [c["status"] for c in store.changes()][::-1] == [
        "healthy",
        "degraded",
        "healthy",
    ]


def test_an_incident_stays_open_while_it_cannot_be_checked(watched) -> None:
    watched.run(3)
    watched.run(3, queue_depth=30)
    (still,) = watched.run(2, queue_depth=None).incidents()
    assert still["ended"] is None


def test_time_the_monitor_was_not_running_is_said(watched) -> None:
    watched.run(3)
    watched.run(3, queue_depth=30)
    watched.now += 3600
    store = watched.run(13, queue_depth=0)

    assert "not_watched" in [c["status"] for c in store.changes()]
    (done,) = store.incidents()
    assert done["ended"] and "not running" in done["note"]


def test_the_page_lists_incidents_in_plain_words(watched) -> None:
    outage(watched)
    state = page(incidents.IncidentsState)

    (row,) = state.rows
    assert (row.title, row.word, row.open) == ("Waiting work", "Act now", False)
    assert row.duration == "5 minutes" and row.ended
    assert state.changes and any("Degraded" in line for line in state.changes)


def test_notes_are_added_with_a_name_and_a_time_and_cannot_be_changed(watched, tmp_path) -> None:
    outage(watched)
    state = page(incidents.IncidentsState)
    state.add_note({"key": state.rows[0].key, "note": "  Restarted the speech service.  "})

    (note,) = state.rows[0].notes
    assert note.endswith("Restarted the speech service.") and "Shared console sign-in" in note
    assert page(incidents.IncidentsState).rows[0].notes == state.rows[0].notes

    with sqlite3.connect(tmp_path / "console" / "incident-notes.db") as db:
        for statement in ("UPDATE notes SET text = 'x'", "DELETE FROM notes"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement)


@pytest.mark.parametrize(
    ("key", "note"), [("", "x"), ("queue_depth|1.0", "x"), (None, " "), (None, "x" * 501)]
)
def test_a_note_that_cannot_be_kept_is_refused(watched, key, note) -> None:
    outage(watched)
    state = page(incidents.IncidentsState)
    state.add_note({"key": state.rows[0].key if key is None else key, "note": note})

    assert state.problem and state.rows[0].notes == []


def test_status_says_what_is_wrong_now(watched) -> None:
    watched.now = time.time() - 30 * 8
    watched.run(3)
    watched.run(5, gateway=0)
    state = page(incidents.StatusState)

    assert state.verdict == "Down: people cannot use the app"
    assert [r.title for r in state.wrong] == ["The app's server"]
    assert state.checked_at


def test_status_says_when_a_problem_is_still_being_watched(watched) -> None:
    watched.now = time.time() - 30 * 8
    watched.run(3)
    watched.run(3, queue_depth=30)
    watched.run(2, queue_depth=0)
    (row,) = page(incidents.StatusState).wrong

    assert "Waiting to be sure" in row.note


def test_status_when_all_is_well_counts_the_week(watched) -> None:
    outage(watched)
    state = page(incidents.StatusState)

    assert state.verdict == "Healthy" and state.wrong == []
    assert state.week == "1 problem in the last 7 days."


def test_status_never_says_healthy_without_a_working_monitor(watched) -> None:
    assert page(incidents.StatusState).verdict == "Not known"  # never ran

    watched.run(3)  # ran an hour ago, then stopped
    state = page(incidents.StatusState)
    assert state.verdict == "Not known" and "has not reported since" in state.note


def test_someone_the_server_refuses_sees_nothing(watched) -> None:
    outage(watched)
    context.set_source(
        GatewayOrgSource(
            "http://testserver",
            "token",
            headers={"X-Mock-Role": "moderator"},
            client=TestClient(mock_app.app),
        )
    )
    for cls in (incidents.IncidentsState, incidents.StatusState):
        state = page(cls)
        assert state.error and not getattr(state, "rows", []) and not getattr(state, "wrong", [])


def test_the_pages_are_in_the_menu_and_for_admins() -> None:
    routes = {route.strip("/") for route in review.app._unevaluated_pages}
    assert {"status", "incidents"} <= routes
    assert {("Status", "/status"), ("Incidents", "/incidents")} <= set(ui.NAV)
    assert not access.state_allowed("moderator", "admin_console.incidents")
    assert "System" == next(g for g, ls in access.grouped(ui.NAV) if ("Status", "/status") in ls)
    assert incidents.status_page().render() and incidents.incidents_page().render()
