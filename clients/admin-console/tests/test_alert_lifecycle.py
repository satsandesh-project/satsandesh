"""The life of an alert: told once, not flapping, resolved only when it stays fine,
acknowledged, snoozed with an end, and escalated while nobody has answered."""

from __future__ import annotations

import json
import sqlite3

import pytest
from alerting import lifecycle
from alerting.__main__ import command
from alerting.actions import MAX_SNOOZE_MINUTES, Actions
from alerting.lifecycle import FLAPPING, SETTLING
from alerting.monitor import Monitor
from alerting.rules import Sample
from alerting.store import NOT_RUNNING, Store

MINUTE = 60


class World:
    """A monitor with a fake clock, and two readings the test sets."""

    def __init__(self, tmp_path):
        self.now = 1_000_000.0
        self.dir = tmp_path
        self.gateway = 1.0
        self.queue = 0.0
        self.store = Store(tmp_path / "monitor.db")
        self.actions = Actions(tmp_path / "actions.db")
        self.monitor = Monitor(
            self.store,
            [self._read],
            clock=lambda: self.now,
            interval=30,
            rules_path=tmp_path / "rules.json",
            actions=self.actions,
        )

    def _read(self, now):
        found = [Sample("gateway_ready", now, 1.0), Sample("queue_depth", now, self.queue)]
        if self.gateway is not None:
            found.append(Sample("gateway", now, self.gateway))
        return found

    def run(self, minutes: float) -> None:
        for _ in range(max(1, round(minutes * 2))):
            self.now += 30
            self.monitor.tick()

    def outage(self) -> None:
        self.run(2)
        self.gateway = 0.0
        self.run(3)

    def kinds(self, rule: str = "gateway") -> list[str]:
        return [n["kind"] for n in self.store.notices() if n["rule"] == rule]

    def alerts(self, rule: str = "gateway") -> list[dict]:
        return [i for i in self.store.incidents() if i["rule"] == rule]

    def ack(self, rule: str = "gateway", by: str = "Asha") -> None:
        self.actions.ack(rule, self.alerts(rule)[0]["started"], by, self.now)

    def snooze(self, minutes: int, rule: str = "gateway") -> None:
        self.actions.snooze(rule, self.alerts(rule)[0]["started"], "Asha", self.now, minutes)


# -- told once, and resolved only when it stays fine --


def test_a_problem_is_told_once_however_long_it_lasts(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.run(10)
    assert world.kinds() == ["opened"]
    assert len(world.alerts()) == 1


def test_one_good_reading_does_not_resolve_it(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.gateway = 1.0
    world.run(4)
    [alert] = world.alerts()
    assert alert["ended"] is None
    assert SETTLING in alert["note"]
    assert world.kinds() == ["opened"]


def test_it_resolves_after_staying_fine_and_ends_when_it_first_read_fine(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.gateway = 1.0
    fine_from = world.now + 30
    world.run(6)
    [alert] = world.alerts()
    assert alert["ended"] == fine_from
    assert alert["note"] == ""
    assert world.kinds() == ["opened", "resolved"]


def test_a_reading_that_cannot_be_taken_does_not_count_as_fine(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.gateway = 1.0
    world.run(3)
    world.gateway = None
    world.run(10)
    world.gateway = 1.0
    world.run(3)
    assert world.alerts()[0]["ended"] is None


# -- flapping --


def flap(world: World, times: int) -> None:
    for _ in range(times):
        world.gateway = 1.0
        world.run(2)
        world.gateway = 0.0
        world.run(2)


def test_coming_and_going_stays_one_alert_and_is_said_to_be_so(tmp_path):
    world = World(tmp_path)
    world.outage()
    flap(world, 3)
    [alert] = world.alerts()
    assert FLAPPING in alert["note"]
    assert world.kinds().count("opened") == 1


def test_a_flapping_alert_needs_a_longer_calm(tmp_path):
    world = World(tmp_path)
    world.outage()
    flap(world, 3)
    world.gateway = 1.0
    world.run(20)
    assert world.alerts()[0]["ended"] is None
    world.run(15)
    assert world.alerts()[0]["ended"] is not None


# -- escalation --


def test_a_critical_alert_nobody_answers_is_escalated_then_repeated(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.run(16)
    assert world.kinds() == ["opened", "escalated"]
    world.run(30)
    assert world.kinds() == ["opened", "escalated", "escalated"]
    assert [n["level"] for n in world.store.notices()] == [0, 1, 2]
    world.run(61)
    assert world.kinds()[-1] == "reminder"


def test_a_warning_is_not_escalated(tmp_path):
    world = World(tmp_path)
    world.queue = 8.0
    world.run(120)
    assert world.kinds("queue_depth") == ["opened"]


def test_acknowledging_stops_the_escalation_but_the_alert_stays_open(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.ack()
    world.run(120)
    assert world.kinds() == ["opened"]
    assert world.alerts()[0]["ended"] is None


def test_getting_worse_is_told_again_even_after_acknowledging(tmp_path):
    world = World(tmp_path)
    world.queue = 8.0
    world.run(3)
    world.ack("queue_depth")
    world.queue = 40.0
    world.run(3)
    assert world.kinds("queue_depth") == ["opened", "worse"]
    world.run(16)
    assert world.kinds("queue_depth")[-1] == "escalated"


# -- snooze --


def test_snoozing_keeps_quiet_then_reminds_and_escalates_afresh(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.snooze(60)
    world.run(55)
    assert world.kinds() == ["opened"]
    world.run(6)
    assert world.kinds() == ["opened", "reminder"]
    world.run(16)
    assert world.kinds()[-1] == "escalated"


def test_getting_worse_breaks_a_snooze(tmp_path):
    world = World(tmp_path)
    world.queue = 8.0
    world.run(3)
    world.snooze(240, "queue_depth")
    world.queue = 40.0
    world.run(3)
    assert world.kinds("queue_depth") == ["opened", "worse"]


@pytest.mark.parametrize("minutes", [0, -5, MAX_SNOOZE_MINUTES + 1])
def test_a_snooze_always_has_an_end_within_a_day(tmp_path, minutes):
    with pytest.raises(ValueError):
        Actions(tmp_path / "actions.db").snooze("gateway", 1.0, "Asha", 2.0, minutes)


def test_an_action_needs_a_name_and_is_never_changed_or_removed(tmp_path):
    actions = Actions(tmp_path / "actions.db")
    with pytest.raises(ValueError):
        actions.ack("gateway", 1.0, "  ", 2.0)
    actions.ack("gateway", 1.0, "Asha", 2.0)
    db = sqlite3.connect(tmp_path / "actions.db")
    for statement in ("UPDATE actions SET who = 'x'", "DELETE FROM actions"):
        with pytest.raises(sqlite3.DatabaseError):
            db.execute(statement)
    db.close()


def test_a_damaged_actions_file_does_not_silence_anything(tmp_path):
    world = World(tmp_path)
    (tmp_path / "actions.db").write_text("not a database", encoding="utf-8")
    world.outage()
    world.run(16)
    assert world.kinds() == ["opened", "escalated"]


# -- restarts and settings --


def test_a_restart_neither_tells_again_nor_forgets(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.monitor = World(tmp_path).monitor
    world.monitor.clock = lambda: world.now
    world.monitor.probes = [world._read]
    world.run(16)
    assert world.kinds() == ["opened", "escalated"]


def test_time_the_monitor_was_off_is_not_counted_as_calm(tmp_path):
    world = World(tmp_path)
    world.outage()
    world.gateway = 1.0
    world.run(2)
    world.now += 3600
    world.run(3)
    [alert] = world.alerts()
    assert alert["ended"] is None
    assert NOT_RUNNING in alert["note"]


def test_a_rule_switched_off_closes_and_says_resolved(tmp_path):
    world = World(tmp_path)
    world.queue = 8.0
    world.run(3)
    (tmp_path / "rules.json").write_text('{"queue_depth": {"enabled": false}}', encoding="utf-8")
    world.run(1)
    assert world.alerts("queue_depth")[0]["ended"] is not None
    assert world.kinds("queue_depth") == ["opened", "resolved"]


def test_the_timings_can_be_changed_in_the_rules_file(tmp_path):
    (tmp_path / "rules.json").write_text(
        json.dumps({"_timing": {"escalate_after_minutes": 2, "resolve_after_minutes": 1}}),
        encoding="utf-8",
    )
    world = World(tmp_path)
    world.outage()
    world.run(3)
    assert world.kinds() == ["opened", "escalated"]
    world.gateway = 1.0
    world.run(2)
    assert world.alerts()[0]["ended"] is not None


@pytest.mark.parametrize(
    "timing",
    [
        {"nothing": 1},
        {"flap_count": 1},
        {"resolve_after_minutes": -1},
        {"escalate_again_after_minutes": 1},
        {"repeat_every_minutes": True},
    ],
)
def test_wrong_timings_are_refused_and_reported(tmp_path, timing):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"_timing": timing}), encoding="utf-8")
    with pytest.raises(ValueError):
        lifecycle.load_timing(path)
    world = World(tmp_path)
    world.run(1)
    assert world.alerts("rules_file")


# -- the command line, until the Alerts page exists --


def test_acknowledge_and_snooze_from_the_command_line(tmp_path, capsys):
    world = World(tmp_path)
    world.outage()
    assert command(tmp_path, "alerts", None, "", 0, world.now) == 0
    assert "gateway" in capsys.readouterr().out
    assert command(tmp_path, "ack", "gateway", "Asha", 0, world.now) == 0
    world.run(30)
    assert world.kinds() == ["opened"]
    assert command(tmp_path, "snooze", "gateway", "Asha", 30, world.now) == 0
    assert command(tmp_path, "ack", "queue_depth", "Asha", 0, world.now) == 1
    assert command(tmp_path, "ack", "gateway", "", 0, world.now) == 1
