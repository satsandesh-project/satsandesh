"""The monitor's state file as tiles: value, limit, what it means, what to do, last 24 hours.

Reads only. The monitor (`alerting/`) decides what is wrong; this says it in plain words.
It does not go through the gateway, so it still has something to show when that is down.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from alerting.rules import Sample
from alerting.store import Store

DAY = 24 * 3600
BUCKETS = 48  # half hours
WIDTH, HEIGHT = 480, 60
STALE_SECONDS = 90  # or three of the monitor's rounds, if that is longer

# Darkened so that white text on each measures at least 4.5 : 1.
STATUS_COLOR = {"green": "#2F5D50", "amber": "#8A5A00", "red": "#A62B1F", "no_data": "#6E6047"}

NO_MONITOR = "History and advice appear once the monitor is running."

MEANING = {
    "gateway": "Whether the app's server answers. Without it nothing is sent or received.",
    "gateway_ready": "Whether the server can use its database, where every message is kept.",
    "ai": "Whether this AI service answers.",
    "metrics_access": "Whether the monitor may still read the server's own figures.",
    "tls_reachable": "Whether the secure web address answers.",
    "ai_not_ready": "AI services that the server itself finds not ready.",
    "moderation_enabled": "Whether messages are checked before they are delivered.",
    "queue_depth": "Messages and other tasks waiting to be processed now.",
    "p90_latency_seconds": "9 in 10 messages were checked within this time over the last day.",
    "failed_jobs": "Tasks given up on in the last day.",
    "oldest_hold_seconds": "How long the oldest held message has waited for a moderator.",
    "false_hold_percent": "Held messages that a moderator then released, over 30 days.",
    "auto_allow_percent": "Messages let through without a person, over the last day.",
    "disk_used_percent": "How full the server's disk is.",
    "memory_used_percent": "How much of the server's memory is in use.",
    "cpu_load_percent": "How busy the server's processor has been over five minutes.",
    "tls_days_left": "Days until the web address's security certificate expires.",
    "token_days_left": "Days until the monitor's own sign-in expires.",
}


@dataclasses.dataclass
class Tile:
    title: str
    figure: str
    word: str
    color: str
    meaning: str
    advice: str = ""
    limits: str = ""
    history: str = ""
    line: str = ""  # an SVG path in a WIDTH x HEIGHT box
    limit_line: str = ""


@dataclasses.dataclass
class View:
    tiles: list[Tile]
    status: str = ""  # "healthy", "degraded", "down" or "unknown"
    evaluated_at: float = 0
    note: str = ""


def duration(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:g} seconds"
    if seconds < 2 * 3600:
        return f"{seconds / 60:.0f} minutes"
    if seconds < 48 * 3600:
        return f"{seconds / 3600:.0f} hours"
    return f"{seconds / 86400:.0f} days"


def _figure(check: str, value: float | None) -> str:
    if value is None:
        return "—"
    number = f"{round(value, 1):g}"
    if check in ("gateway", "gateway_ready", "tls_reachable") or check.startswith("ai:"):
        return "Answering" if value else "Not answering"
    if check == "metrics_access":
        return "Working" if value else "Refused"
    if check == "moderation_enabled":
        return "On" if value else "Off"
    if check in ("p90_latency_seconds", "oldest_hold_seconds"):
        return duration(round(value))
    if check.endswith("_percent"):
        return f"{number}%"
    if check.endswith("_days_left"):
        return f"{number} days"
    return number


def _limits(rule: dict) -> str:
    check, kind = rule["check"], rule["kind"]
    if kind == "down":
        return f"Warns after {rule['samples']} missed readings in a row."
    if check == "moderation_enabled":
        return "Warns if it is switched off."
    if check == "ai_not_ready":
        return "Act now if any is not ready."
    side = "above" if kind == "above" else "below"
    warn, critical = (_figure(check, rule[k]) for k in ("warn", "critical"))
    text = f"Watch {side} {warn}. Act now {side} {critical}."
    if rule["min_count"]:
        text += f" Needs at least {rule['min_count']} cases."
    return text


def _y(value: float, top: float) -> str:
    return f"{HEIGHT - 2 - min(value / top, 1) * (HEIGHT - 4):.1f}"


def sparkline(series: list[Sample], since: float, until: float, *, worst, top: float) -> str:
    """One point per half hour, the worst reading in it so a spike is not averaged away.
    A half hour with no reading breaks the line."""
    buckets: dict[int, float] = {}
    for sample in series:
        if sample.value is None or not since <= sample.at <= until:
            continue
        i = min(int((sample.at - since) / (until - since) * BUCKETS), BUCKETS - 1)
        buckets[i] = worst(buckets.get(i, sample.value), sample.value)
    parts, last = [], None
    for i in sorted(buckets):
        point = f"{(i + 0.5) * WIDTH / BUCKETS:.1f} {_y(buckets[i], top)}"
        if last == i - 1:
            parts.append(f"L {point}")
        else:
            parts.append(f"M {point} h 0")  # "h 0" draws a dot for a half hour on its own
        last = i
    return " ".join(parts)


def _clock(at: float) -> str:
    return f"{datetime.fromtimestamp(at, UTC):%H:%M} UTC"


def _history(check: str, kind: str, series: list[Sample], interval: float) -> str:
    known = [s for s in series if s.value is not None]
    if not known:
        return "No readings in the last 24 hours."
    since = f"{datetime.fromtimestamp(known[0].at, UTC):%H:%M UTC, %d %b}"
    if kind == "down":
        missed = sum(1 for s in known if s.value < 1)
        if not missed:
            return f"Answered at every reading since {since}."
        gone = duration(missed * interval)
        return f"Did not answer for about {gone} of the readings since {since}."
    low, high = (_figure(check, pick(s.value for s in known)) for pick in (min, max))
    return f"Since {since}: lowest {low}, highest {high}."


def _word(condition: dict) -> tuple[str, str]:
    if condition["status"] == "firing":
        return ("Act now", "red") if condition["severity"] == "critical" else ("Watch", "amber")
    return ("Good", "green") if condition["status"] == "ok" else ("Not known", "no_data")


def _tile(condition: dict, rule: dict, series: list[Sample], now: float, interval: float) -> Tile:
    check, kind, status = condition["check"], rule["kind"], condition["status"]
    word, color = _word(condition)

    values = [s.value for s in series if s.value is not None]
    # A certificate's limit depends on its lifetime, so no single line would be true.
    limit = rule["warn"] if kind != "down" and not rule["short_life_share"] else 0
    top = max([*values, limit, 1])
    line = sparkline(series, now - DAY, now, worst=max if kind == "above" else min, top=top)

    meaning = MEANING.get("ai" if check.startswith("ai:") else check, "")
    if status == "firing":
        meaning = condition["message"]
    elif status == "unknown" and condition["message"]:
        meaning = f"{condition['message']} {meaning}"
    return Tile(
        title=condition["title"],
        figure=_figure(check, condition["value"]),
        word=word,
        color=STATUS_COLOR[color],
        meaning=meaning,
        advice=rule["advice"] if status == "firing" else "",
        limits=_limits(rule),
        history=_history(check, kind, series, interval),
        line=line,
        limit_line=f"M 0 {_y(limit, top)} H {WIDTH}" if line and limit else "",
    )


_ORDER = ("Act now", "Watch", "Not known", "Good", "Not available")


def _tiles(snapshot: dict, series: dict[str, list[Sample]], now: float) -> list[Tile]:
    rules = {r["key"]: r for r in snapshot["rules"]}
    tiles = []
    for condition in snapshot["conditions"]:
        rule = rules.get(condition["rule"])
        if rule is None:  # not a reading: Uptime-Kuma, the channels, a bad settings file
            word, color = _word(condition)
            title, message = condition["title"], condition["message"]
            tiles.append(Tile(title, "—", word, STATUS_COLOR[color], message, condition["advice"]))
            continue
        readings = series.get(condition["check"], [])
        tiles.append(_tile(condition, rule, readings, now, snapshot["interval"]))
    for item in snapshot["not_measured"]:
        needs, grey = f"Needs {item['needs']}.", STATUS_COLOR["no_data"]
        tiles.append(Tile(item["name"], "—", "Not available", grey, needs))
    return sorted(tiles, key=lambda t: _ORDER.index(t.word))


def read(state_dir: str, now: float | None = None) -> View:
    """What the monitor last said. Without tiles, `note` says why."""
    path = Path(state_dir or ".") / "monitor.db"
    if not state_dir or not path.exists():
        return View([], note=NO_MONITOR)
    now = time.time() if now is None else now
    try:
        store = Store(path, read_only=True)
        snapshot = store.snapshot()
        if snapshot is None:
            return View([], note="The monitor has not reported yet.")
        at = snapshot["evaluated_at"]
        if now - at > max(STALE_SECONDS, 3 * snapshot["interval"]):
            day = f"{datetime.fromtimestamp(at, UTC):%d %b}"
            note = f"The monitor has not reported since {_clock(at)}, {day}. It may have stopped."
            return View([], note=note)
        tiles = _tiles(snapshot, store.series(now - DAY), now)
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        return View([], note="The monitor's file could not be read.")
    return View(tiles, snapshot["status"], at)
