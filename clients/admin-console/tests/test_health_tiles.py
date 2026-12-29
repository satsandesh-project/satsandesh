"""The health tiles: what an admin reads from the monitor's state file."""

from __future__ import annotations

import time

import pytest
from admin_console import health, health_tiles
from admin_console.org import context
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from alerting.monitor import Monitor
from alerting.rules import Sample
from alerting.store import Store
from fastapi.testclient import TestClient

from contracts.chat.mock import app as mock_app


@pytest.fixture(autouse=True)
def restore_source():
    yield
    context.set_source(None)


def monitored(tmp_path, monkeypatch, readings: dict, *, ago: float = 0):
    """Run a monitor over made-up readings (oldest first, 30 s apart) ending `ago` seconds ago."""
    end = time.time() - ago
    steps = max(len(v) for v in readings.values())
    at = [end - 30 * (steps - 1 - i) for i in range(steps)]
    clock = iter(at)

    def probe(now):
        i = at.index(now)
        return [Sample(c, now, v[i]) for c, v in readings.items() if i < len(v)]

    monitor = Monitor(Store(tmp_path / "monitor.db"), [probe], clock=lambda: next(clock))
    for _ in at:
        monitor.tick()
    monkeypatch.setenv("CONSOLE_MONITOR_STATE_DIR", str(tmp_path))


def load(source=None):
    context.set_source(source or FixtureOrgSource())
    state = health.HealthState()
    state.load()
    return state


def gateway(role: str):
    return GatewayOrgSource(
        "http://testserver",
        "token",
        headers={"X-Mock-Role": role},
        client=TestClient(mock_app.app),
    )


def tiles(state):
    return {t.title: t for t in state.tiles}


UP = {"gateway": [1, 1, 1], "gateway_ready": [1, 1, 1]}


def test_a_tile_says_value_limit_meaning_and_history(tmp_path, monkeypatch):
    monitored(tmp_path, monkeypatch, {**UP, "queue_depth": [2, 31, 30]})
    state = load()

    assert state.verdict == "degraded" and state.cards == []
    queue = tiles(state)["Waiting work"]
    assert (queue.figure, queue.word) == ("30", "Act now")
    assert queue.limits == "Watch above 5. Act now above 20."
    assert queue.meaning and "AI services" in queue.advice
    assert "lowest 2, highest 31" in queue.history
    assert queue.line.startswith("M") and queue.limit_line.startswith("M")
    assert state.tiles[0].title == "Waiting work"  # what needs a person comes first


def test_a_down_service_is_shown_as_down_with_how_long_it_was(tmp_path, monkeypatch):
    monitored(tmp_path, monkeypatch, {"gateway": [1, 0, 0, 0, 0], "gateway_ready": [1] * 5})
    state = load()

    assert state.verdict == "down"
    server = tiles(state)["The app's server"]
    assert (server.figure, server.word) == ("Not answering", "Act now")
    assert server.history.startswith("Did not answer for about 2 minutes of the readings since ")
    assert server.limits == "Warns after 3 missed readings in a row."


def test_what_cannot_be_measured_says_so(tmp_path, monkeypatch):
    monitored(tmp_path, monkeypatch, {**UP, "disk_used_percent": [None, None, None]})
    found = tiles(load())

    disk = found["Disk space"]
    assert (disk.figure, disk.word, disk.line) == ("—", "Not known", "")
    backup = found["Backup age and last restore drill"]
    assert backup.word == "Not available" and "backup job" in backup.meaning


def test_a_stopped_monitor_is_said_and_its_old_tiles_are_not_shown(tmp_path, monkeypatch):
    monitored(tmp_path, monkeypatch, UP, ago=3600)
    state = load()

    assert state.tiles == [] and "has not reported since" in state.monitor_note
    assert state.cards  # the gateway's own figures still show


def test_without_a_monitor_the_page_is_as_before_and_no_file_is_made(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_MONITOR_STATE_DIR", str(tmp_path / "none"))
    state = load()

    assert state.cards and state.tiles == []
    assert "monitor is running" in state.monitor_note
    assert not (tmp_path / "none").exists()


def test_an_unreadable_file_is_reported_not_raised(tmp_path, monkeypatch):
    (tmp_path / "monitor.db").write_text("not a database")
    monkeypatch.setenv("CONSOLE_MONITOR_STATE_DIR", str(tmp_path))
    state = load()

    assert state.cards and "could not be read" in state.monitor_note


def test_the_tiles_still_show_when_the_server_cannot_be_reached(tmp_path, monkeypatch):
    monitored(tmp_path, monkeypatch, {"gateway": [0, 0, 0, 0], "gateway_ready": [0, 0, 0, 0]})
    # Not "up once, then down": the monitor has to have seen it answer to call it either way.
    state = load(GatewayOrgSource("http://127.0.0.1:1", "token", timeout_s=1))

    assert state.error == "" and state.tiles


def test_someone_the_server_refuses_sees_no_tiles(tmp_path, monkeypatch):
    monitored(tmp_path, monkeypatch, UP)
    state = load(gateway("moderator"))

    assert state.tiles == [] and state.cards == []
    assert "Could not check the system" in state.error


def test_the_sparkline_keeps_spikes_and_leaves_gaps():
    since, until = 0.0, 86400.0
    readings = [Sample("q", t, v) for t, v in ((100, 1), (200, 50), (50_000, 2), (86_000, None))]
    line = health_tiles.sparkline(readings, since, until, worst=max, top=50)

    assert line.count("M") == 2  # a gap between the two half hours with readings
    assert " 2.0" in line  # the spike, at the top, not averaged away


def test_the_page_renders_a_tile():
    assert "svg" in str(health.health_page().render())
