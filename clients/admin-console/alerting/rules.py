"""The alert rules, and what a run of readings adds up to.

Pure: readings and the time go in, conditions come out. A rule needs several readings in
a row before it fires, one good reading clears it, and no reading is never "fine".
Sending, acknowledging and escalating are not here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from alerting.lifecycle import TIMING_KEY


@dataclass(frozen=True)
class Sample:
    check: str
    at: float
    value: float | None  # None: could not be measured
    count: int | None = None  # cases behind a figure from the gateway
    lifetime: float | None = None  # days a certificate is valid for in all
    note: str = ""


@dataclass(frozen=True)
class Rule:
    key: str
    check: str
    title: str
    kind: str  # "down" (value 0 is a failure), "above" or "below"
    message: str  # may use {value}, {hours} and {duration}
    advice: str
    warn: float = 0
    critical: float = 0
    severity: str = "critical"  # for "down" rules
    samples: int = 2  # readings in a row before it fires
    min_count: int = 0
    short_life_share: float = 0  # certificates: warn at this share of the lifetime if sooner


@dataclass(frozen=True)
class Condition:
    rule: str
    check: str
    title: str
    status: str  # "ok", "firing" or "unknown"
    severity: str | None = None
    value: float | None = None
    since: float | None = None
    message: str = ""
    advice: str = ""
    breaching: bool = False  # the latest reading is bad, but not often enough yet to fire


# What the specification asks for and nothing can measure yet.
NOT_MEASURED = [
    {"name": "Backup age and last restore drill", "needs": "a status file from the backup job"},
    {"name": "Middle (p50) message time and error rate", "needs": "gateway metrics"},
    {"name": "Age of the oldest waiting job", "needs": "gateway metrics"},
    {"name": "Push notifications delivered", "needs": "gateway metrics"},
    {"name": "Failed sign-ins", "needs": "gateway metrics"},
    {"name": "GPU load", "needs": "a reading from the AI host"},
    {"name": "Version deployed", "needs": "a version endpoint on the gateway"},
]

NO_CHANNEL = {
    "name": "Alerts sent by email or webhook",
    "needs": "MONITOR_SMTP_HOST, MONITOR_WEBHOOK_URL or MONITOR_VAPID_SUBJECT to be set",
}
NO_HEARTBEAT = {
    "name": "Dead-man's switch: a second machine that notices if this one dies",
    "needs": "MONITOR_HEARTBEAT_URL to be set",
}
NO_CERTIFICATE = {"name": "Security certificate expiry", "needs": "MONITOR_TLS to be set"}


def _down(key: str, title: str, message: str, advice: str, severity: str = "critical") -> Rule:
    return Rule(key, key, title, "down", message, advice, severity=severity, samples=3)


def _level(
    key: str,
    title: str,
    kind: str,
    warn: float,
    critical: float,
    message: str,
    advice: str,
    **more,
) -> Rule:
    return Rule(key, key, title, kind, message, advice, warn=warn, critical=critical, **more)


def default_rules(services: tuple[str, ...]) -> list[Rule]:
    down = [
        _down(
            "gateway",
            "The app's server",
            "The app's server has not answered for {duration}. People cannot send or receive.",
            "Check that the server is switched on and the gateway container is running.",
        ),
        _down(
            "gateway_ready",
            "The database",
            "The server has not been able to reach its database for {duration}.",
            "Check the postgres container and the free disk space.",
        ),
        *[
            _down(
                f"ai:{name}",
                f"The {name} service",
                f"The {name} service has not answered for {{duration}}. "
                "Messages that need it wait or fail.",
                "Restart that service's container and watch the waiting jobs.",
            )
            for name in services
        ],
        _down(
            "metrics_access",
            "The monitor's own access",
            "The monitor cannot read the server's figures, so queues and holds are unwatched.",
            "Give the monitor a new admin token (MONITOR_GATEWAY_TOKEN).",
            severity="warning",
        ),
        _down(
            "tls_reachable",
            "The secure web address",
            "The secure web address has not answered for {duration}.",
            "Check the web proxy container.",
        ),
    ]
    levels = [
        _level(
            "ai_not_ready",
            "AI services the server uses",
            "above",
            0,
            0,
            "The server finds {value} AI service(s) not ready.",
            "Check the AI containers.",
        ),
        _level(
            "moderation_enabled",
            "Message checking",
            "below",
            1,
            1,
            "Message checking is switched off. Messages are delivered unchecked.",
            "Set PIPELINE_ENABLED on the gateway, unless this is intended.",
        ),
        _level(
            "queue_depth",
            "Waiting work",
            "above",
            5,
            20,
            "{value} jobs are waiting to be processed.",
            "Check the AI services. The queue should empty by itself once they answer.",
        ),
        _level(
            "p90_latency_seconds",
            "Time to check a message",
            "above",
            10,
            60,
            "One message in ten took longer than {value} seconds to check.",
            "Look at the AI services' load.",
            min_count=20,
        ),
        _level(
            "failed_jobs",
            "Failed work",
            "above",
            0,
            20,
            "{value} jobs failed for good in the last day.",
            "Check the gateway log for the reason.",
            samples=1,
        ),
        _level(
            "oldest_hold_seconds",
            "Messages waiting for a person",
            "above",
            4 * 3600,
            24 * 3600,
            "A message has waited {hours} hours for a moderator.",
            "Ask a moderator to open the review queue.",
            samples=1,
        ),
        _level(
            "false_hold_percent",
            "Messages held by mistake",
            "above",
            5,
            30,
            "{value}% of held messages were released as fine.",
            "Review the released messages and add examples.",
            min_count=20,
        ),
        _level(
            "auto_allow_percent",
            "Unusually many messages held",
            "below",
            90,
            75,
            "Only {value}% of messages passed without being held.",
            "Look at the review queue: it may be an attack, or the checker behaving badly.",
            min_count=20,
        ),
        _level(
            "disk_used_percent",
            "Disk space",
            "above",
            80,
            90,
            "The disk is {value}% full.",
            "Clear old logs and images, or add space, before it is full.",
        ),
        _level(
            "memory_used_percent",
            "Memory",
            "above",
            85,
            95,
            "Memory is {value}% used.",
            "See which container is using it.",
            samples=5,
        ),
        _level(
            "cpu_load_percent",
            "Processor",
            "above",
            90,
            150,
            "The processor has been busy at {value}% for some minutes.",
            "See which container is using it.",
            samples=10,
        ),
        _level(
            "tls_days_left",
            "Security certificate",
            "below",
            14,
            3,
            "The security certificate expires in {value} days.",
            "Check that the web proxy is renewing it.",
            samples=1,
            short_life_share=0.2,
        ),
        _level(
            "token_days_left",
            "The monitor's own token",
            "below",
            7,
            2,
            "The monitor's token expires in {value} days.",
            "Give the monitor a new admin token before then.",
            samples=1,
        ),
    ]
    return down + levels


_EDITABLE = ("warn", "critical", "samples", "min_count")


def load_rules(path: Path | str, defaults: list[Rule]) -> list[Rule]:
    """The defaults with an admin's changes applied:
    `{"queue_depth": {"warn": 10}, "cpu_load_percent": {"enabled": false}}`.
    Raises ValueError, in words an admin can act on, rather than guessing."""
    path = Path(path)
    if not path.exists():
        return defaults
    try:
        changes = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"it is not valid JSON (line {error.lineno})") from error
    if not isinstance(changes, dict) or not all(isinstance(v, dict) for v in changes.values()):
        raise ValueError('it must look like {"rule name": {"setting": number}}')
    changes.pop(TIMING_KEY, None)  # read by the alert lifecycle
    unknown = set(changes) - {rule.key for rule in defaults}
    if unknown:
        raise ValueError(f"there is no rule called {', '.join(sorted(unknown))}")

    rules = []
    for rule in defaults:
        change = dict(changes.get(rule.key, {}))
        enabled = change.pop("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"{rule.key}: enabled must be true or false")
        for name, value in change.items():
            if name not in _EDITABLE or (rule.kind == "down" and name != "samples"):
                raise ValueError(f"{rule.key}: '{name}' cannot be set")
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"{rule.key}: {name} must be a number")
            if name in ("samples", "min_count") and not isinstance(value, int):
                raise ValueError(f"{rule.key}: {name} must be a whole number")
        rule = replace(rule, **change)
        wrong_order = (rule.kind == "above" and rule.critical < rule.warn) or (
            rule.kind == "below" and rule.critical > rule.warn
        )
        if rule.samples < 1 or wrong_order:
            raise ValueError(f"{rule.key}: check samples, and the order of warn and critical")
        if enabled:
            rules.append(rule)
    return rules


def _breaches(rule: Rule, sample: Sample, level: str) -> bool:
    if rule.kind == "down":
        return sample.value < 1
    limit = rule.warn if level == "warn" else rule.critical
    if rule.short_life_share and sample.lifetime and rule.warn:
        limit *= min(1.0, sample.lifetime * rule.short_life_share / rule.warn)
    return sample.value > limit if rule.kind == "above" else sample.value < limit


def _duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 120:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{round(minutes / 60)} hours"


def _judge(rule: Rule, series: list[Sample], now: float, stale_after: float) -> Condition:
    base = {"rule": rule.key, "check": rule.check, "title": rule.title}
    latest = series[-1] if series else None
    if latest is None or now - latest.at > stale_after:
        return Condition(**base, status="unknown", message="No recent reading.")
    if latest.value is None:
        return Condition(**base, status="unknown", message=latest.note or "Could not be measured.")
    if rule.min_count and (latest.count or 0) < rule.min_count:
        return Condition(**base, status="unknown", value=latest.value, message="Too few cases yet.")

    # The unbroken run of readings ending now: no gaps, nothing unmeasured.
    unbroken = [latest]
    for sample in reversed(series[:-1]):
        if sample.value is None or unbroken[-1].at - sample.at > stale_after:
            break
        unbroken.append(sample)
    bad = []
    for sample in unbroken:
        if not _breaches(rule, sample, "warn"):
            break
        bad.append(sample)

    if len(bad) < rule.samples:
        # Bad ever since we began looking: too early to call it either way.
        if bad and len(bad) == len(unbroken):
            return Condition(**base, status="unknown", value=latest.value, message="Checking.")
        return Condition(**base, status="ok", value=latest.value, breaching=bool(bad))

    severity = rule.severity
    if rule.kind != "down":
        critical = all(_breaches(rule, s, "critical") for s in bad[: rule.samples])
        severity = "critical" if critical else "warning"
    since = bad[-1].at
    value = latest.value
    shown = f"{round(value, 1):g}"
    return Condition(
        **base,
        status="firing",
        severity=severity,
        value=value,
        since=since,
        message=rule.message.format(
            value=shown, hours=round(value / 3600), duration=_duration(now - since)
        ),
        advice=rule.advice,
    )


def evaluate(
    rules: list[Rule], series: dict[str, list[Sample]], now: float, stale_after: float
) -> list[Condition]:
    return [_judge(rule, series.get(rule.check, []), now, stale_after) for rule in rules]


def overall(conditions: list[Condition]) -> str:
    """ "down", "degraded", "unknown" or "healthy", for the banner."""
    core = [c for c in conditions if c.check in ("gateway", "gateway_ready")]
    if any(c.status == "firing" for c in core):
        return "down"
    if any(c.status == "firing" for c in conditions):
        return "degraded"
    if any(c.status == "unknown" for c in core):
        return "unknown"
    return "healthy"
