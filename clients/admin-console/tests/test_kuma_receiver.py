"""Uptime-Kuma tells the monitor what is down and up; that becomes an alert like any other."""

from __future__ import annotations

import threading

import httpx
import pytest
from admin_console import health_tiles
from alerting import kuma
from alerting.__main__ import command
from alerting.monitor import Monitor
from alerting.store import Store

TOKEN = "kuma-test-token-123456"


def beat(status: int, name: str = "Elder app", monitor_id: int = 3) -> dict:
    return {
        "heartbeat": {"status": status, "msg": "connect ECONNREFUSED"},
        "monitor": {"id": monitor_id, "name": name},
        "msg": "text from Kuma",
    }


class World:
    def __init__(self, folder):
        self.now = 1_000_000.0
        self.folder = folder
        self.state = kuma.KumaState(folder / "kuma.db")
        self.store = Store(folder / "monitor.db")
        self.monitor = Monitor(
            self.store, [], clock=lambda: self.now, sources=[self.state.conditions]
        )

    def tick(self, rounds: int = 1) -> dict:
        for _ in range(rounds):
            self.now += 30
            snapshot = self.monitor.tick()
        return snapshot

    def tell(self, status: int, **kw) -> None:
        self.state.record(beat(status, **kw), self.now)

    def found(self, rule: str = "kuma:3") -> dict | None:
        return next((c for c in self.tick()["conditions"] if c["rule"] == rule), None)


def test_down_opens_an_alert_and_up_closes_it(tmp_path):
    world = World(tmp_path)
    world.tell(0)
    since = world.now
    condition = world.found()
    assert (condition["status"], condition["severity"]) == ("firing", "critical")
    assert condition["since"] == since and "Elder app" in condition["message"]
    assert "ECONNREFUSED" not in condition["message"]
    world.tick(5)
    assert [n["kind"] for n in world.store.notices()] == ["opened"]

    world.tell(1)
    world.tick(12)
    assert [n["kind"] for n in world.store.notices()] == ["opened", "resolved"]


def test_pending_changes_nothing_and_maintenance_is_not_called_fine(tmp_path):
    world = World(tmp_path)
    world.tell(0)
    world.tell(2)
    assert world.found()["status"] == "firing"
    world.tell(3)
    assert world.found()["status"] == "unknown"
    assert world.store.incidents()[0]["ended"] is None


def test_kumas_own_test_message_records_nothing(tmp_path):
    world = World(tmp_path)
    world.state.record({"heartbeat": None, "monitor": None, "msg": "Testing"}, world.now)
    assert world.state.conditions(world.now) == []


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        {"monitor": {"id": 1, "name": "x"}},
        {"monitor": {"id": "../x", "name": "x"}, "heartbeat": {"status": 0}},
        {"monitor": {"id": 1, "name": "x"}, "heartbeat": {"status": 9}},
    ],
)
def test_a_message_that_is_not_kumas_is_refused(tmp_path, body):
    with pytest.raises(ValueError):
        kuma.KumaState(tmp_path / "kuma.db").record(body, 1.0)


def test_a_name_cannot_break_a_subject_line_or_run_on(tmp_path):
    state = kuma.KumaState(tmp_path / "kuma.db")
    state.record(beat(0, name="Elder\r\nBcc: x@example.test" + "y" * 500), 1.0)
    (condition,) = state.conditions(2.0)
    assert "\n" not in condition.title and "\r" not in condition.title
    assert len(condition.title) <= 100


def test_the_number_of_monitors_is_bounded(tmp_path):
    state = kuma.KumaState(tmp_path / "kuma.db")
    for i in range(kuma.MAX_MONITORS):
        state.record(beat(1, monitor_id=i), 1.0)
    with pytest.raises(ValueError):
        state.record(beat(0, monitor_id=10_000), 1.0)
    state.record(beat(0, monitor_id=1), 2.0)  # one already known is still heard


def test_the_health_page_shows_each_kuma_monitor_truthfully(tmp_path):
    world = World(tmp_path)
    world.tell(1)
    world.tell(0, name="Backup box", monitor_id=4)
    world.tick()
    tiles = {t.title: t.word for t in health_tiles.read(str(tmp_path), world.now).tiles}
    assert tiles["Elder app"] == "Good" and tiles["Backup box"] == "Act now"


def test_a_monitor_deleted_in_kuma_can_be_forgotten(tmp_path, capsys):
    world = World(tmp_path)
    world.tell(0)
    world.tick()
    assert command(tmp_path, "forget", "kuma:3", "", 0, world.now) == 0
    world.tick()
    assert world.store.incidents()[0]["ended"] is not None
    assert command(tmp_path, "forget", "kuma:3", "", 0, world.now) == 1
    assert command(tmp_path, "forget", "gateway", "", 0, world.now) == 1


# -- over HTTP --


@pytest.fixture
def receiver(tmp_path):
    state = kuma.KumaState(tmp_path / "kuma.db")
    server = kuma.serve(state, TOKEN, "127.0.0.1", 0, clock=lambda: 50.0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    with httpx.Client(base_url=url, trust_env=False) as client:
        yield client, state
    server.shutdown()
    server.server_close()


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_the_receiver_takes_a_message_with_the_right_token(receiver):
    client, state = receiver
    assert client.post("/kuma", json=beat(0), headers=auth()).status_code == 200
    assert state.conditions(60.0)[0].status == "firing"


@pytest.mark.parametrize("headers", [{}, auth("wrong-token-000000000"), {"Authorization": TOKEN}])
def test_without_the_token_nothing_is_taken(receiver, headers):
    client, state = receiver
    assert client.post("/kuma", json=beat(0), headers=headers).status_code == 401
    assert state.conditions(60.0) == []


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/other", b"{}", 404),
        ("/kuma", b"not json", 400),
        ("/kuma", b"{}", 400),
        pytest.param("/kuma", b"x" * (kuma.MAX_BODY + 1), 413, id="too-big"),
    ],
)
def test_other_requests_are_turned_away(receiver, path, body, status):
    client, state = receiver
    assert client.post(path, content=body, headers=auth()).status_code == status
    assert state.conditions(60.0) == []


def test_reading_is_not_offered(receiver):
    client, _ = receiver
    assert client.get("/kuma", headers=auth()).status_code == 501


def test_a_short_token_is_not_accepted(tmp_path):
    with pytest.raises(ValueError):
        kuma.serve(kuma.KumaState(tmp_path / "kuma.db"), "short", "127.0.0.1", 0)
