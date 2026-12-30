"""The state file and the monitor's loop, with a fake clock and fake probes."""

from __future__ import annotations

import sqlite3

import httpx
import pytest
from alerting.__main__ import build, settings_from_env
from alerting.monitor import HISTORY_SECONDS, Monitor, run
from alerting.rules import Sample
from alerting.store import Store


class Clock:
    def __init__(self, now: float = 1_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Switch:
    """A probe whose answer the test sets."""

    def __init__(self):
        self.value = 1.0

    def __call__(self, now: float):
        return [Sample(c, now, self.value) for c in ("gateway", "gateway_ready")]


def monitor(tmp_path, clock, *probes, **kw):
    return Monitor(Store(tmp_path / "state.db"), list(probes), clock=clock, interval=30, **kw)


def condition(snapshot, key):
    return next(c for c in snapshot["conditions"] if c["rule"] == key)


def test_store_keeps_readings_in_order_and_forgets_old_ones(tmp_path):
    store = Store(tmp_path / "state.db")
    store.add([Sample("a", 20, 2.0, count=4, lifetime=9.0, note="n"), Sample("a", 10, None)])
    assert [s.at for s in store.series()["a"]] == [10, 20]
    assert store.series()["a"][1] == Sample("a", 20, 2.0, count=4, lifetime=9.0, note="n")
    store.prune(15)
    assert [s.at for s in store.series()["a"]] == [20]


def test_an_outage_is_seen_and_then_clears(tmp_path):
    clock, gateway = Clock(), Switch()
    m = monitor(tmp_path, clock, gateway)
    run(m, sleep=clock.sleep, ticks=3)
    assert m.tick()["status"] == "healthy"

    gateway.value = 0.0
    clock.sleep(30)
    run(m, sleep=clock.sleep, ticks=3)
    snapshot = m.store.snapshot()
    assert snapshot["status"] == "down"
    assert condition(snapshot, "gateway")["status"] == "firing"

    gateway.value = 1.0
    clock.sleep(30)
    assert m.tick()["status"] == "healthy"


def test_state_survives_a_restart(tmp_path):
    clock, gateway = Clock(), Switch()
    run(monitor(tmp_path, clock, gateway), sleep=clock.sleep, ticks=2)
    gateway.value = 0.0
    clock.sleep(30)
    run(monitor(tmp_path, clock, gateway), sleep=clock.sleep, ticks=2)
    clock.sleep(30)
    assert monitor(tmp_path, clock, gateway).tick()["status"] == "down"


def test_the_snapshot_says_when_and_what_it_cannot_measure(tmp_path):
    clock = Clock()
    snapshot = monitor(tmp_path, clock, Switch()).tick()
    assert snapshot["evaluated_at"] == clock.now
    assert any("Backup" in item["name"] for item in snapshot["not_measured"])


def test_old_readings_are_dropped(tmp_path):
    clock, gateway = Clock(), Switch()
    m = monitor(tmp_path, clock, gateway)
    m.tick()
    clock.sleep(HISTORY_SECONDS + 60)
    m.tick()
    assert len(m.store.series()["gateway"]) == 1


def test_a_probe_that_breaks_does_not_stop_the_others(tmp_path, caplog):
    def broken(now):
        raise RuntimeError("do-not-log this message")

    snapshot = monitor(tmp_path, Clock(), broken, Switch()).tick()
    assert condition(snapshot, "gateway")["value"] == 1.0
    assert "do-not-log" not in caplog.text


def test_a_bad_rules_file_is_reported_and_the_last_good_rules_stay(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text('{"gateway": {"samples": 1}}')
    clock, gateway = Clock(), Switch()
    m = monitor(tmp_path, clock, gateway, rules_path=rules)
    m.tick()
    rules.write_text("{broken")
    gateway.value = 0.0
    clock.sleep(30)
    snapshot = m.tick()
    assert condition(snapshot, "gateway")["status"] == "firing"  # samples=1 still in force
    assert condition(snapshot, "rules_file")["status"] == "firing"


def test_one_failed_tick_does_not_end_the_loop(tmp_path):
    clock, ticks = Clock(), []

    class Flaky(Monitor):
        def tick(self):
            ticks.append(clock.now)
            if len(ticks) == 1:
                raise OSError("disk full")
            return {}

    run(Flaky(Store(tmp_path / "s.db"), [], clock=clock), sleep=clock.sleep, ticks=2)
    assert len(ticks) == 2


def test_without_a_certificate_address_there_are_no_certificate_rows(tmp_path):
    with httpx.Client() as client:
        m = build(settings_from_env({"MONITOR_STATE_DIR": str(tmp_path)}), client, {})
    m.probes = []
    snapshot = m.tick()
    assert not [c for c in snapshot["conditions"] if c["check"].startswith("tls_")]
    assert any("certificate" in item["name"] for item in snapshot["not_measured"])


def test_the_snapshot_carries_the_limits_in_force(tmp_path):
    snapshot = monitor(tmp_path, Clock(), Switch()).tick()
    queue = next(r for r in snapshot["rules"] if r["key"] == "queue_depth")
    assert (queue["warn"], queue["critical"], queue["kind"]) == (5, 20, "above")
    assert queue["advice"] and snapshot["interval"] == 30


def test_reading_the_state_file_never_makes_or_changes_it(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        Store(tmp_path / "none" / "monitor.db", read_only=True).snapshot()
    assert not (tmp_path / "none").exists()

    Store(tmp_path / "state.db").add([Sample("a", 1, 1.0)])
    reader = Store(tmp_path / "state.db", read_only=True)
    assert reader.series()["a"]
    with pytest.raises(sqlite3.OperationalError):
        reader.prune(5)
