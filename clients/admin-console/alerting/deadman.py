"""The dead-man's switch, run on a SECOND machine: `python -m alerting.deadman`.

The monitor on the server posts here after each round of checks. When it has been quiet for
too long, this speaks up by email and webhook: a dead server cannot report itself. It needs
only Python and httpx.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from alerting import receiver
from alerting.channels import Sender, channels_from_env
from alerting.store import Store

log = logging.getLogger("alerting")

ROOT = Path(__file__).resolve().parents[1]  # the folder to copy to the second machine
PATH = "/beat"
RULE = "deadman"
MIN_SILENCE = 60
CHECK_EVERY = 15


def _minutes(seconds: float) -> str:
    count = round(seconds / 60)
    return f"{count} minute{'' if count == 1 else 's'}"


def notice(kind: str, started: float, at: float, message: str) -> dict:
    return {
        "at": at,
        "kind": kind,
        "level": 0,
        "rule": RULE,
        "started": started,
        "severity": "critical",
        "title": "The server or its monitor",
        "message": message,
        "advice": ""
        if kind == "resolved"
        else "Check that the server is on and connected, then that the monitor is running.",
    }


class Watch:
    """When the monitor was last heard, and what has been said about its silence."""

    def __init__(self, store: Store, *, silence: float, repeat: float, now: float) -> None:
        self.store, self.silence, self.repeat = store, silence, repeat
        # After a restart here, the monitor gets the full time to be heard again.
        self.since = now

    def beat(self, now: float) -> None:
        self.store.put("last_beat", now)

    def last_beat(self) -> float | None:
        return self.store.get("last_beat")

    def check(self, now: float) -> None:
        last, silent_from = self.last_beat(), self.store.get("silent_from")
        quiet = now - max(last or 0, self.since)
        if silent_from is not None and last is not None and last > silent_from:
            message = "The monitor is being heard again."
            self.store.add_notice(notice("resolved", silent_from, now, message))
            self.store.put("silent_from", None)
            return
        if quiet <= self.silence:
            return
        if silent_from is None:
            kind, silent_from = "opened", last or self.since
            self.store.put("silent_from", silent_from)
        elif now - (self.store.get("told_at") or 0) >= self.repeat:
            kind = "reminder"
        else:
            return
        if last is None:
            message = (
                f"No heartbeat has been received since this receiver started, "
                f"{_minutes(now - self.since)} ago."
            )
        else:
            message = (
                f"Nothing has been heard from the monitor for {_minutes(now - last)}. "
                "The server may be off or cut off, or the monitor stopped. Nothing "
                "else will be reported until it returns."
            )
        self.store.add_notice(notice(kind, silent_from, now, message))
        self.store.put("told_at", now)


def serve(
    watch: Watch,
    token: str,
    host: str,
    port: int,
    *,
    clock: Callable[[], float] = time.time,
):
    def take(body: object) -> None:
        watch.beat(clock())  # when it arrived, by this machine's clock

    return receiver.serve(PATH, token, host, port, take)


@dataclass(frozen=True)
class Settings:
    token: str
    host: str
    port: int
    silence: float
    repeat: float
    state_dir: Path


def settings_from_env(env: Mapping[str, str]) -> Settings:
    token = env.get("DEADMAN_TOKEN", "").strip()
    if path := env.get("DEADMAN_TOKEN_FILE", "").strip():
        try:
            token = Path(path).read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ValueError("DEADMAN_TOKEN_FILE cannot be read") from error
    if len(token) < receiver.MIN_TOKEN:
        raise ValueError(f"DEADMAN_TOKEN must be {receiver.MIN_TOKEN} characters or more")
    host, _, port = (env.get("DEADMAN_LISTEN", "").strip() or "0.0.0.0:8791").rpartition(":")
    if not host or not port.isdigit():
        raise ValueError("DEADMAN_LISTEN must look like 0.0.0.0:8791")
    silence = float(env.get("DEADMAN_SILENCE_SECONDS") or 180)
    repeat = float(env.get("DEADMAN_REPEAT_MINUTES") or 60) * 60
    if silence < MIN_SILENCE:
        raise ValueError(f"DEADMAN_SILENCE_SECONDS must be {MIN_SILENCE} or more")
    if repeat <= 0:
        raise ValueError("DEADMAN_REPEAT_MINUTES must be more than 0")
    state = Path(env.get("DEADMAN_STATE_DIR") or Path(__file__).parent / "deadman-state")
    return Settings(token, host, int(port), silence, repeat, state)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    try:
        settings = settings_from_env(os.environ)
    except ValueError as error:
        raise SystemExit(f"Not started: {error}") from error
    channels, problems = channels_from_env(os.environ)
    for problem in problems:
        print(problem, file=sys.stderr)
    if not channels:
        raise SystemExit(
            "Not started: it could tell nobody. Set MONITOR_SMTP_HOST or MONITOR_WEBHOOK_URL."
        )
    store = Store(settings.state_dir / "deadman.db")
    sender = Sender(store, channels)
    watch = Watch(store, silence=settings.silence, repeat=settings.repeat, now=time.time())
    server = serve(watch, settings.token, settings.host, settings.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        while True:
            time.sleep(CHECK_EVERY)
            try:
                now = time.time()
                watch.check(now)
                sender.send(now)
            except Exception:  # noqa: BLE001 -- a full disk must not end the watching
                log.exception("this check failed")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
