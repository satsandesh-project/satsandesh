"""The life of one alert, from the first notice to the last.

Pure: the alert's state, what was read, what an admin did and the time go in; the new state
and the notices to send come out. One rule has one open alert at a time, so a problem is
told once. Sending a notice is not here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields, replace
from pathlib import Path

SETTLING = "Reads fine again. Waiting to be sure it stays so."
FLAPPING = "It keeps coming and going."

TIMING_KEY = "_timing"  # in rules.json, beside the rules


@dataclass(frozen=True)
class Timing:
    resolve_after_minutes: float = 5  # fine for this long before it counts as over
    flap_count: int = 3  # returns within the window that make it "coming and going"
    flap_window_minutes: float = 60
    flap_resolve_after_minutes: float = 30
    escalate_after_minutes: float = 15  # critical and unanswered: first step up
    escalate_again_after_minutes: float = 45  # second step, counted from the same start
    repeat_every_minutes: float = 60  # after the second step


def load_timing(path: Path | str) -> Timing:
    """Raises ValueError in words an admin can act on. Bad JSON is left to the rules loader."""
    path = Path(path)
    if not path.exists():
        return Timing()
    body = json.loads(path.read_text(encoding="utf-8"))
    changes = body.get(TIMING_KEY, {}) if isinstance(body, dict) else {}
    if not isinstance(changes, dict):
        raise ValueError(f"{TIMING_KEY} must be a list of settings")
    known = {f.name for f in fields(Timing)}
    for name, value in changes.items():
        if name not in known:
            raise ValueError(f"there is no timing called {name}")
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise ValueError(f"{name} must be a number, 0 or more")
    timing = Timing(**changes)
    if not isinstance(timing.flap_count, int) or timing.flap_count < 2:
        raise ValueError("flap_count must be a whole number, 2 or more")
    if timing.escalate_again_after_minutes <= timing.escalate_after_minutes:
        raise ValueError("escalate_again_after_minutes must be more than escalate_after_minutes")
    if timing.repeat_every_minutes <= 0:
        raise ValueError("repeat_every_minutes must be more than 0")
    return timing


@dataclass(frozen=True)
class State:
    severity: str  # the worst it has been
    worse_at: float  # an answer given before this was to something milder
    was_fine: bool = False  # read fine since it last fired
    quiet_since: float | None = None
    returns: tuple[float, ...] = ()
    flapping: bool = False
    told: str | None = None  # the severity last told
    level: int = 0
    clock_from: float = 0  # escalation is counted from here
    told_at: float = 0
    snoozed: bool = False


@dataclass(frozen=True)
class Answer:
    """What admins have done about one alert."""

    ack_at: float | None = None
    snooze_at: float | None = None
    snooze_until: float | None = None


def step(
    state: State,
    status: str,  # "ok", "firing" or "unknown"
    breaching: bool,  # the latest reading is bad, though not yet often enough to fire
    severity: str | None,
    answer: Answer,
    now: float,
    timing: Timing,
) -> tuple[State, list[str], float | None]:
    """The new state, the kinds of notice to send, and when it ended if it now has."""
    if status == "firing":
        if state.was_fine:
            window = timing.flap_window_minutes * 60
            returns = (*[t for t in state.returns if now - t <= window], now)
            flapping = state.flapping or len(returns) >= timing.flap_count
            state = replace(state, returns=returns, flapping=flapping)
        state = replace(state, was_fine=False, quiet_since=None)
        if severity == "critical" and state.severity != "critical":
            state = replace(state, severity="critical", worse_at=now)
    elif status == "ok" and not breaching:
        quiet = now if state.quiet_since is None else state.quiet_since
        state = replace(state, was_fine=True, quiet_since=quiet)
        need = timing.flap_resolve_after_minutes if state.flapping else timing.resolve_after_minutes
        if now - quiet < need * 60:
            return state, [], None
        kinds = ["resolved"] if state.told and not state.snoozed else []
        return state, kinds, quiet
    else:  # unknown, or going bad again: neither is calm
        state = replace(state, quiet_since=None)

    snoozed = (
        answer.snooze_until is not None
        and now < answer.snooze_until
        and answer.snooze_at >= state.worse_at
    )
    if snoozed:
        return replace(state, snoozed=True), [], None

    def tell(kind: str, **changes) -> tuple[State, list[str], None]:
        new = replace(state, told=state.severity, told_at=now, snoozed=False, **changes)
        return new, [kind], None

    if state.told is None:
        return tell("opened", clock_from=now)
    if state.severity == "critical" and state.told != "critical":
        return tell("worse", level=0, clock_from=now)
    if answer.ack_at is not None and answer.ack_at >= state.worse_at:
        return replace(state, snoozed=False), [], None
    if state.snoozed:
        return tell("reminder", level=0, clock_from=now)
    if state.severity == "critical":
        waited = now - state.clock_from
        if state.level == 0 and waited >= timing.escalate_after_minutes * 60:
            return tell("escalated", level=1)
        if state.level == 1 and waited >= timing.escalate_again_after_minutes * 60:
            return tell("escalated", level=2)
        if state.level == 2 and now - state.told_at >= timing.repeat_every_minutes * 60:
            return tell("reminder")
    return state, [], None
