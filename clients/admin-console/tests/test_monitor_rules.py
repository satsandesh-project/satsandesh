"""The monitor's rules, over samples with made-up times: no clock, network or disk."""

from __future__ import annotations

import json

import pytest
from alerting.rules import Sample, default_rules, evaluate, load_rules, overall

STALE = 90.0
NOW = 10_000.0


def series(check, *values, step=30.0, end=NOW, **extra):
    """Readings `step` seconds apart, the last one at `end`."""
    n = len(values)
    return [Sample(check, end - step * (n - 1 - i), v, **extra) for i, v in enumerate(values)]


def judge(key, samples):
    rule = next(r for r in default_rules(("speech",)) if r.key == key)
    return evaluate([rule], {rule.check: samples}, NOW, STALE)[0]


def test_down_fires_only_after_three_failures_and_says_how_long():
    assert judge("gateway", series("gateway", 1, 0, 0)).status == "ok"
    c = judge("gateway", series("gateway", 1, *[0] * 11))
    assert (c.status, c.severity, c.since) == ("firing", "critical", NOW - 300)
    assert "5 minutes" in c.message and c.advice


def test_one_good_answer_ends_a_failure():
    assert judge("gateway", series("gateway", 0, 0, 0, 1)).status == "ok"


def test_failing_from_the_first_reading_is_not_reported_as_fine():
    assert judge("gateway", series("gateway", 0)).status == "unknown"


@pytest.mark.parametrize("samples", [[], series("gateway", 1, end=NOW - STALE - 1)])
def test_no_recent_reading_is_unknown_not_ok(samples):
    assert judge("gateway", samples).status == "unknown"


def test_a_gap_in_readings_breaks_the_run_of_failures():
    samples = series("gateway", 0, 0, end=NOW - 1000) + series("gateway", 0)
    assert judge("gateway", samples).status != "firing"


def test_each_ai_service_has_its_own_rule():
    c = judge("ai:speech", series("ai:speech", 1, 0, 0, 0))
    assert c.status == "firing" and "speech service" in c.message


def test_warning_becomes_critical():
    assert judge("queue_depth", series("queue_depth", 0, 8, 8)).severity == "warning"
    assert judge("queue_depth", series("queue_depth", 0, 30, 30)).severity == "critical"
    assert judge("queue_depth", series("queue_depth", 0, 8, 30)).severity == "warning"


def test_latency_uses_the_pilot_target_and_needs_enough_cases():
    assert judge("p90_latency_seconds", series("p90_latency_seconds", 12, 12, count=50)).status == (
        "firing"
    )
    assert judge("p90_latency_seconds", series("p90_latency_seconds", 12, 12, count=3)).status == (
        "unknown"
    )


def test_unusually_many_holds_is_a_low_auto_allow_share():
    c = judge("auto_allow_percent", series("auto_allow_percent", 98, 50, 50, count=40))
    assert (c.status, c.severity) == ("firing", "critical")


def test_a_reading_that_could_not_be_taken_is_unknown():
    assert judge("disk_used_percent", series("disk_used_percent", 50, None)).status == "unknown"


def test_certificate_limit_shrinks_for_short_lived_certificates():
    # 90-day certificate: 14 days is the limit. 12-hour certificate: a fifth of its life.
    def status(left, lifetime):
        return judge("tls_days_left", series("tls_days_left", left, lifetime=lifetime)).status

    assert status(10, 90) == "firing"
    assert status(0.3, 0.5) == "ok"
    assert status(0.05, 0.5) == "firing"


def states(**by_key):
    rules = [r for r in default_rules(("speech",)) if r.key in by_key]
    data = {r.check: by_key[r.key] for r in rules}
    return overall(evaluate(rules, data, NOW, STALE))


def test_overall_status():
    up = series("gateway", 1, 1, 1)
    assert states(gateway=up) == "healthy"
    assert states(gateway=series("gateway", 0, 0, 0)) == "down"
    assert states(gateway=up, queue_depth=series("queue_depth", 8, 8)) == "degraded"
    assert states(gateway=[]) == "unknown"


def test_thresholds_can_be_changed_and_rules_switched_off(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps({"queue_depth": {"warn": 50, "critical": 90}, "gateway": {"enabled": False}})
    )
    rules = {r.key: r for r in load_rules(path, default_rules(()))}
    assert rules["queue_depth"].warn == 50 and "gateway" not in rules


def test_no_rules_file_means_the_defaults(tmp_path):
    assert load_rules(tmp_path / "none.json", default_rules(())) == default_rules(())


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[1]",
        '{"nonsense": {"warn": 1}}',
        '{"queue_depth": {"colour": 1}}',
        '{"queue_depth": {"warn": "many"}}',
        '{"queue_depth": {"warn": 30, "critical": 5}}',
        '{"queue_depth": {"samples": 0}}',
        '{"gateway": {"warn": 3}}',
    ],
)
def test_a_bad_rules_file_is_refused(tmp_path, text):
    path = tmp_path / "rules.json"
    path.write_text(text)
    with pytest.raises(ValueError):
        load_rules(path, default_rules(()))


def test_a_round_figure_is_not_shown_with_a_decimal():
    c = judge("disk_used_percent", series("disk_used_percent", 81.96, 81.96))
    assert "82% full" in c.message
