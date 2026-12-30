"""The loop: read every probe, keep the readings, judge them, save the result.

The clock and the sleep are passed in, so tests run hours of it in no time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path

from alerting.actions import Actions
from alerting.channels import Sender
from alerting.heartbeat import Heartbeat
from alerting.lifecycle import Timing, load_timing
from alerting.rules import (
    NO_CERTIFICATE,
    NOT_MEASURED,
    Condition,
    Rule,
    Sample,
    default_rules,
    evaluate,
    load_rules,
    overall,
)
from alerting.store import Store

TEST_WITHIN = 300  # seconds: an older request for a test is forgotten
log = logging.getLogger("alerting")

HISTORY_SECONDS = 48 * 3600  # the tiles draw 24 h; the rest covers a long weekend's look back
STALE_INTERVALS = 3
INCIDENT_SECONDS = 400 * 24 * 3600  # a year of incidents, and a little over

Probe = Callable[[float], list[Sample]]
Source = Callable[[float], list[Condition]]


class Monitor:
    def __init__(
        self,
        store: Store,
        probes: list[Probe],
        *,
        clock: Callable[[], float] = time.time,
        interval: float = 30,
        services: tuple[str, ...] = (),
        rules_path: Path | None = None,
        certificate: bool = True,
        actions: Actions | None = None,
        sources: list[Source] | None = None,
        sender: Sender | None = None,
        unavailable: tuple[dict, ...] = (),
        heartbeat: Heartbeat | None = None,
    ) -> None:
        self.store = store
        self.probes = probes
        self.clock = clock
        self.interval = interval
        self.rules_path = rules_path
        self.certificate = certificate
        self.defaults = default_rules(services)
        self.rules: list[Rule] = self.defaults
        self.timing = Timing()
        self.actions = actions
        # Conditions that do not come from readings: Uptime-Kuma, the channels' own health.
        self.sender = sender
        self.heartbeat = heartbeat
        self.sources = [*(sources or []), *(x.conditions for x in (sender, heartbeat) if x)]
        self._last_from: dict[int, list[Condition]] = {}
        self.unavailable = list(unavailable)

    def _read(self, now: float) -> list[Sample]:
        samples: list[Sample] = []
        for probe in self.probes:
            try:
                samples += probe(now)
            except Exception as error:  # noqa: BLE001 -- one probe must not blind the rest
                # The type only: an HTTP error's text can carry a URL or a header.
                log.warning("a probe failed: %s", type(error).__name__)
        return samples

    def _from_sources(self, now: float) -> list[Condition]:
        """A source that fails keeps what it last said, as "unknown", so that nothing is
        closed just because it could not be asked."""
        conditions: list[Condition] = []
        for number, source in enumerate(self.sources):
            try:
                self._last_from[number] = source(now)
            except Exception as error:  # noqa: BLE001
                log.warning("a source failed: %s", type(error).__name__)
                self._last_from[number] = [
                    replace(c, status="unknown", message="Could not be checked.")
                    for c in self._last_from.get(number, [])
                ]
            conditions += self._last_from[number]
        return conditions

    def _rules_problem(self) -> Condition | None:
        """Reload the rules file, so an edit applies without a restart. A bad file
        keeps the rules already in force and is reported."""
        if self.rules_path is None:
            return None
        try:
            rules = load_rules(self.rules_path, self.defaults)
            self.timing = load_timing(self.rules_path)
            self.rules = rules
        except (OSError, ValueError) as error:
            return Condition(
                rule="rules_file",
                check="rules_file",
                title="Alert settings",
                status="firing",
                severity="warning",
                message=f"The alert settings file could not be used: {error}",
                advice="Correct the file. Until then the last good settings are in use.",
            )
        return None

    def _test_if_asked(self, now: float) -> None:
        asked = self.actions.test_asked() if self.actions else None
        if asked is None or asked <= (self.store.get("test_at") or 0):
            return
        self.store.put("test_at", asked)  # first: a test is never sent twice
        if now - asked <= TEST_WITHIN:
            self.sender.test(now)

    def tick(self) -> dict:
        now = self.clock()
        self.store.add(self._read(now))
        self.store.prune(now - HISTORY_SECONDS)
        problem = self._rules_problem()
        rules, not_measured = self.rules, NOT_MEASURED
        if not self.certificate:  # no address to look at: say so once, not as "unknown" for ever
            rules = [r for r in rules if not r.check.startswith("tls_")]
            not_measured = [*not_measured, NO_CERTIFICATE]
        conditions = evaluate(rules, self.store.series(), now, STALE_INTERVALS * self.interval)
        if problem is not None:
            conditions.append(problem)
        conditions += self._from_sources(now)
        not_measured = [*not_measured, *self.unavailable]
        snapshot = {
            "evaluated_at": now,
            "interval": self.interval,
            # The limits in force, so a reader can show them beside the figures.
            "rules": [asdict(r) for r in rules],
            "status": overall(conditions),
            "conditions": [asdict(c) for c in conditions],
            "not_measured": not_measured,
        }
        self.store.record(  # before saving: it compares with the last saved round
            snapshot,
            gap=max(90, STALE_INTERVALS * self.interval),
            keep_since=now - INCIDENT_SECONDS,
            timing=self.timing,
            answers=self.actions.read() if self.actions else None,
        )
        self.store.save_snapshot(snapshot)
        # Before sending: it says the checks are running, and a slow send must not look like death.
        if self.heartbeat:
            self.heartbeat.send(now)
        if self.sender:  # after saving, so a slow mail server delays no reading
            self._test_if_asked(now)
            self.sender.send(now)
        return snapshot


def run(
    monitor: Monitor,
    *,
    sleep: Callable[[float], None] = time.sleep,
    ticks: int | None = None,
) -> None:
    """Tick every `monitor.interval` seconds, for ever unless `ticks` is given."""
    done = 0
    while True:
        try:
            monitor.tick()
        except Exception:  # noqa: BLE001 -- a full disk must not end the watching
            log.exception("this round of checks failed")
        done += 1
        if ticks is not None and done >= ticks:
            return
        sleep(monitor.interval)
