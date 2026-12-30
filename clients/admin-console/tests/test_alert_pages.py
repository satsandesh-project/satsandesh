"""The Alerts, History, Test alert and Contacts pages."""

from __future__ import annotations

import time

import pytest
from admin_console import admin_console as review
from admin_console import alerts, people
from admin_console.org import context, ui
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from admin_console.signin import access, guard
from alerting.actions import Actions
from alerting.contacts import Contacts
from alerting.devices import Devices
from alerting.monitor import Monitor
from alerting.rules import Sample
from alerting.store import Store
from fastapi.testclient import TestClient

from contracts.chat.mock import app as mock_app


@pytest.fixture(autouse=True)
def sources(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_MONITOR_STATE_DIR", str(tmp_path / "monitor"))
    monkeypatch.setenv("CONSOLE_STATE_DIR", str(tmp_path / "console"))
    context.set_source(FixtureOrgSource())
    yield
    context.set_source(None)


class Fake:
    name, title = "webhook", "Webhook alerts"

    def send(self, notice):
        pass


def watch(folder, **values):
    """Eight rounds of the monitor with a sending channel, ending now."""
    from alerting.channels import Sender

    now = [time.time() - 8 * 30]
    readings = {"gateway": 1, "gateway_ready": 1, "queue_depth": 0} | values
    store = Store(folder / "monitor.db")
    monitor = Monitor(
        store,
        [lambda at: [Sample(c, at, v) for c, v in readings.items()]],
        clock=lambda: now[0],
        sender=Sender(store, [Fake()]),
    )
    for _ in range(8):
        now[0] += 30
        monitor.tick()
    return store


def page(cls):
    state = cls()
    state.load()
    return state


# -- alerts --


def test_open_alerts_are_listed_and_can_be_acknowledged(tmp_path) -> None:
    watch(tmp_path / "monitor", gateway=0, queue_depth=8)
    state = page(alerts.AlertsState)
    assert [r.title for r in state.rows] == ["The app's server", "Waiting work"]
    assert state.rows[0].answer == "Nobody has answered yet."

    state.acknowledge(state.rows[0].key)
    assert "Acknowledged by Shared console sign-in" in state.rows[0].answer
    answers = Actions(tmp_path / "monitor" / "actions.db").read()
    assert [rule for rule, _ in answers] == ["gateway"]


def test_an_alert_can_be_snoozed_for_a_set_time(tmp_path) -> None:
    watch(tmp_path / "monitor", gateway=0)
    state = page(alerts.AlertsState)
    state.snooze(state.rows[0].key, 60)
    assert "Snoozed until" in state.rows[0].answer


@pytest.mark.parametrize(("key", "minutes"), [("gateway|1.0", 60), ("", 60), (None, 100_000)])
def test_an_answer_that_cannot_be_given_saves_nothing(tmp_path, key, minutes) -> None:
    watch(tmp_path / "monitor", gateway=0)
    state = page(alerts.AlertsState)
    state.snooze(state.rows[0].key if key is None else key, minutes)
    assert state.problem
    assert Actions(tmp_path / "monitor" / "actions.db").read() == {}


def test_no_alerts_is_only_said_when_the_monitor_is_reporting(tmp_path) -> None:
    state = page(alerts.AlertsState)
    assert state.rows == [] and not state.quiet and state.note
    watch(tmp_path / "monitor")
    state = page(alerts.AlertsState)
    assert state.quiet and state.note == ""


# -- history --


def test_history_says_what_was_sent_and_who_answered(tmp_path) -> None:
    watch(tmp_path / "monitor", gateway=0)
    state = page(alerts.AlertsState)
    state.acknowledge(state.rows[0].key)

    history = page(alerts.HistoryState)
    assert any("webhook" in line and "The app's server" in line for line in history.sent)
    assert any("Shared console sign-in acknowledged" in line for line in history.answers)


# -- test alert --


def test_a_test_alert_is_asked_of_the_monitor_and_not_twice_in_a_minute(tmp_path) -> None:
    watch(tmp_path / "monitor")
    state = page(alerts.TestState)
    assert state.can_send
    state.send()
    assert "asked" in state.message
    state.send()
    assert "a minute" in state.message
    asked = Actions(tmp_path / "monitor" / "actions.db").history()
    assert [a["kind"] for a in asked] == ["test"]


def test_without_anything_to_send_by_the_test_page_says_so(tmp_path) -> None:
    Monitor(Store(tmp_path / "monitor" / "monitor.db"), []).tick()
    state = page(alerts.TestState)
    assert not state.can_send and "Nothing is set up" in state.message


# -- contacts and devices --


def form(**more) -> dict:
    values = {"name": "Asha", "email": "asha@example.test", "phone": "", "level": "From the start"}
    return values | {"quiet_from": "", "quiet_to": ""} | more


def test_a_contact_is_added_and_removed_only_after_asking(tmp_path) -> None:
    state = page(people.ContactsState)
    state.save(form(level=people.LEVELS[1]))
    (row,) = state.rows
    assert row.name == "Asha" and "15 minutes" in row.level

    state.ask_remove(row.number)
    assert state.removing == row.number and len(state.rows) == 1
    state.confirm_remove()
    assert state.rows == [] and state.removing == 0
    book = Contacts(tmp_path / "monitor" / "contacts.db")
    assert [e["by"] for e in book.events()] == ["Shared console sign-in"] * 2


def test_what_is_wrong_with_a_contact_is_said_and_nothing_is_saved(tmp_path) -> None:
    state = page(people.ContactsState)
    state.save(form(email="nonsense"))
    assert state.problem and state.rows == []


def test_devices_are_listed_without_their_addresses_and_can_be_removed(tmp_path) -> None:
    endpoint = "https://fcm.googleapis.com/fcm/send/device-one"
    listed = Devices(tmp_path / "monitor" / "push.db")
    listed.add(endpoint, "B" + "A" * 86, "A" * 22, "Asha", time.time())
    state = page(people.ContactsState)
    (device,) = state.devices
    assert device.who == "Asha" and endpoint not in str(device)
    state.remove_device(device.number)
    assert state.devices == [] and listed.list() == []


# -- who may --


def test_someone_the_server_refuses_sees_and_changes_nothing(tmp_path) -> None:
    watch(tmp_path / "monitor", gateway=0)
    context.set_source(
        GatewayOrgSource(
            "http://testserver",
            "token",
            headers={"X-Mock-Role": "moderator"},
            client=TestClient(mock_app.app),
        )
    )
    for cls in (alerts.AlertsState, alerts.HistoryState, alerts.TestState, people.ContactsState):
        state = page(cls)
        assert state.error and not getattr(state, "rows", []) and not getattr(state, "sent", [])
    contacts_state = people.ContactsState()
    contacts_state.save(form())
    test_state = alerts.TestState()
    test_state.send()
    assert not (tmp_path / "monitor" / "contacts.db").exists()
    assert not (tmp_path / "monitor" / "actions.db").exists()


def test_the_pages_are_there_and_for_admins() -> None:
    routes = {route.strip("/") for route in review.app._unevaluated_pages}
    assert {"alerts", "alerts/history", "alerts/test", "contacts"} <= routes
    assert {("Alerts", "/alerts"), ("Contacts", "/contacts")} <= set(ui.NAV)
    for module in ("admin_console.alerts", "admin_console.people"):
        assert not access.state_allowed("moderator", module)
    for route in ("/alerts", "/alerts/history", "/alerts/test", "/contacts"):
        assert not access.route_allowed("moderator", route)
    assert {("ContactsState", "save"), ("ContactsState", "confirm_remove")} <= guard.DANGEROUS
    for built in (alerts.alerts_page, alerts.history_page, alerts.test_page, people.contacts_page):
        assert built().render()
