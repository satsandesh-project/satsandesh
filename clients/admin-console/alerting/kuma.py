"""Receives Uptime-Kuma's webhook notification and keeps what each of its monitors last said.

Kuma speaks only when something changes, so the last word is kept on disk. The monitor reads
it each round and treats a Kuma monitor like any check of its own. Kuma's free text is not
kept: it can carry addresses.
"""

from __future__ import annotations

import hmac
import json
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alerting.rules import Condition

MAX_BODY = 64 * 1024
MAX_MONITORS = 100
NAME_LIMIT = 80
MIN_TOKEN = 16
PATH = "/kuma"

# Kuma's numbers. 2 is "pending": it has not made up its mind, so nothing changes.
_STATUS = {0: "firing", 1: "ok", 2: None, 3: "unknown"}
_ID = re.compile(r"[0-9]{1,9}")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitors (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL, since REAL NOT NULL
);
"""


class KumaState:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.executescript(_SCHEMA)
        return db

    def record(self, body: object, now: float) -> None:
        """Raises ValueError for anything that is not a Kuma notification."""
        if not isinstance(body, dict) or "monitor" not in body or "heartbeat" not in body:
            raise ValueError("not an Uptime-Kuma notification")
        monitor, beat = body["monitor"], body["heartbeat"]
        if monitor is None and beat is None:  # Kuma's "Test" button
            return
        if not isinstance(monitor, dict) or not isinstance(beat, dict):
            raise ValueError("not an Uptime-Kuma notification")
        key, number = str(monitor.get("id", "")), beat.get("status")
        if not _ID.fullmatch(key) or number not in _STATUS:
            raise ValueError("unknown monitor or status")
        status = _STATUS[number]
        if status is None:
            return
        printable = "".join(c if c.isprintable() else " " for c in str(monitor.get("name", "")))
        name = " ".join(printable.split())[:NAME_LIMIT] or f"Monitor {key}"
        with closing(self._connect()) as db, db:
            old = db.execute("SELECT status, since FROM monitors WHERE id = ?", (key,)).fetchone()
            if old is None:
                count = db.execute("SELECT COUNT(*) FROM monitors").fetchone()[0]
                if count >= MAX_MONITORS:
                    raise ValueError("too many monitors")
            since = old[1] if old and old[0] == status else now
            db.execute(
                "INSERT OR REPLACE INTO monitors VALUES (?, ?, ?, ?)", (key, name, status, since)
            )

    def forget(self, key: str) -> bool:
        """For a monitor deleted in Kuma, which says nothing about it."""
        if not self.path.exists():
            return False
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM monitors WHERE id = ?", (key,)).rowcount > 0

    def conditions(self, now: float) -> list[Condition]:
        if not self.path.exists():
            return []
        with closing(self._connect()) as db:
            rows = db.execute("SELECT id, name, status, since FROM monitors ORDER BY name")
            return [_condition(*row) for row in rows]


def _condition(key: str, name: str, status: str, since: float) -> Condition:
    rule = f"kuma:{key}"
    base = {"rule": rule, "check": rule, "title": name, "status": status}
    if status == "firing":
        return Condition(
            **base,
            severity="critical",
            since=since,
            message=f"Uptime-Kuma finds that {name} is not answering.",
            advice="Open Uptime-Kuma to see why.",
        )
    if status == "unknown":
        return Condition(**base, message="Uptime-Kuma has it in maintenance.")
    return Condition(**base, message="Uptime-Kuma finds it answering.")


def serve(
    state: KumaState,
    token: str,
    host: str,
    port: int,
    *,
    clock: Callable[[], float] = time.time,
) -> ThreadingHTTPServer:
    """A server ready for `serve_forever`. It offers one thing: POST /kuma with the token."""
    if len(token) < MIN_TOKEN:
        raise ValueError(f"the Uptime-Kuma token must be {MIN_TOKEN} characters or more")
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # a caller that stalls is dropped

        def _reply(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802 -- the name the base class calls
            length = self.headers.get("Content-Length", "")
            if not length.isdigit():
                return self._reply(411)
            if int(length) > MAX_BODY:
                # Read a bounded amount so the caller can hear the answer.
                self.rfile.read(min(int(length), 2 * MAX_BODY))
                return self._reply(413)
            body = self.rfile.read(int(length))
            given = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(given, expected):
                return self._reply(401)
            if self.path != PATH:
                return self._reply(404)
            try:
                state.record(json.loads(body), clock())
            except (ValueError, TypeError):
                return self._reply(400)
            except sqlite3.Error:
                return self._reply(503)
            return self._reply(200)

        def log_message(self, *args) -> None:  # requests are not logged
            pass

    return ThreadingHTTPServer((host, port), Handler)
