"""The bell in the console's header, and turning alerts on for one device."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from admin_console import alerts, alerts_device, bell, incidents
from admin_console.org import context, ui
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from admin_console.signin import access
from alerting import devices
from alerting.actions import Actions
from alerting.monitor import Monitor
from alerting.push import make_key
from alerting.rules import Sample
from alerting.store import Store
from fastapi.testclient import TestClient

from contracts.chat.mock import app as mock_app

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "https://fcm.googleapis.com/fcm/send/device-one"
SUBSCRIPTION = {
    "endpoint": ENDPOINT,
    "keys": {"p256dh": "B" + "A" * 86, "auth": "A" * 22},
}


@pytest.fixture(autouse=True)
def sources(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_MONITOR_STATE_DIR", str(tmp_path / "monitor"))
    monkeypatch.setenv("CONSOLE_STATE_DIR", str(tmp_path / "console"))
    context.set_source(FixtureOrgSource())
    yield
    context.set_source(None)


def watch(folder, ago: float = 0, **values):
    """Eight rounds of the monitor, the last one `ago` seconds in the past."""
    now = [time.time() - ago - 8 * 30]
    readings = {"gateway": 1, "gateway_ready": 1, "queue_depth": 0} | values
    store = Store(folder / "monitor.db")
    monitor = Monitor(
        store,
        [lambda at: [Sample(c, at, v) for c, v in readings.items()]],
        clock=lambda: now[0],
    )
    for _ in range(8):
        now[0] += 30
        monitor.tick()
    return store


def loaded() -> bell.BellState:
    state = bell.BellState()
    state.load()
    return state


def test_no_monitor_means_no_bell(monkeypatch) -> None:
    monkeypatch.delenv("CONSOLE_MONITOR_STATE_DIR")
    assert loaded().label == ""


def test_a_monitor_that_has_never_run_is_not_known() -> None:
    assert loaded().label == "Alerts: not known"


def test_the_bell_is_quiet_when_nothing_is_wrong(tmp_path) -> None:
    watch(tmp_path / "monitor")
    state = loaded()
    assert (state.label, state.urgent) == ("No alerts", "")


def test_a_serious_alert_nobody_has_answered_is_shown_in_words(tmp_path) -> None:
    watch(tmp_path / "monitor", gateway=0, queue_depth=8)
    state = loaded()
    assert state.label == "2 alerts"
    assert state.urgent == "Act now: The app's server"


def test_an_answered_alert_is_counted_but_no_longer_shouts(tmp_path) -> None:
    store = watch(tmp_path / "monitor", gateway=0)
    (alert,) = store.incidents()
    Actions(tmp_path / "monitor" / "actions.db").ack(
        "gateway", alert["started"], "Asha", time.time()
    )
    state = loaded()
    assert (state.label, state.urgent) == ("1 alert, answered", "")


def test_a_silent_monitor_is_never_shown_as_no_alerts(tmp_path) -> None:
    watch(tmp_path / "monitor", ago=3600)
    state = loaded()
    assert state.label == "Alerts: not known"
    assert "has not reported" in state.urgent


def test_someone_the_server_refuses_sees_no_bell(tmp_path) -> None:
    watch(tmp_path / "monitor", gateway=0)
    context.set_source(
        GatewayOrgSource(
            "http://testserver",
            "token",
            headers={"X-Mock-Role": "moderator"},
            client=TestClient(mock_app.app),
        )
    )
    state = loaded()
    assert (state.label, state.urgent) == ("", "")


def test_the_bell_is_on_every_page_and_not_for_moderators() -> None:
    drawn = str(ui.nav_bar("/").render())
    assert "bell-refresh" in drawn and alerts.ALERTS_ROUTE in drawn
    for module in ("admin_console.bell", "admin_console.alerts_device"):
        assert not access.state_allowed("moderator", module)


# -- this device --


def device() -> alerts_device.DeviceState:
    state = alerts_device.DeviceState()
    state.load()
    return state


def test_without_push_in_the_monitor_it_says_so(tmp_path) -> None:
    state = device()
    assert not state.available and "not set up" in state.message


def test_a_device_is_saved_with_a_name_and_removed(tmp_path) -> None:
    make_key(tmp_path / "monitor")
    state = device()
    assert state.available
    state.save({"subscription": SUBSCRIPTION})
    listed = devices.Devices(tmp_path / "monitor" / "push.db")
    (saved,) = listed.list()
    assert (saved["endpoint"], saved["who"]) == (ENDPOINT, incidents.SHARED_AUTHOR)
    assert "on" in state.message

    state.forget({"endpoint": ENDPOINT})
    assert listed.list() == [] and "off" in state.message


@pytest.mark.parametrize(
    ("result", "words"),
    [
        ({"error": "denied"}, "refused"),
        ({"error": "unsupported"}, "cannot"),
        ({"error": "failed"}, "Could not"),
        ({"subscription": {"endpoint": "https://example.test/x", "keys": {}}}, "Nothing was"),
        (None, "Could not"),
        ("text", "Could not"),
    ],
)
def test_what_went_wrong_is_said_plainly_and_nothing_is_saved(tmp_path, result, words) -> None:
    make_key(tmp_path / "monitor")
    state = device()
    state.save(result)
    assert words in state.message
    assert devices.Devices(tmp_path / "monitor" / "push.db").list() == []


def test_the_browser_side_files_are_where_the_console_serves_them() -> None:
    worker = (ROOT / "assets" / "alert-sw.js").read_text(encoding="utf-8")
    assert "showNotification" in worker and "notificationclick" in worker
    assert "alert-sw.js" in alerts_device.subscribe_script("key")
    assert incidents.status_page().render()
