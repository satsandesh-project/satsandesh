"""Acknowledgements and snoozes: who did what about an alert, and when.

A file of its own, so the monitor's state file has one writer. Rows are only added; nothing
changes or removes one. The monitor reads it each round.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from alerting.lifecycle import Answer

log = logging.getLogger("alerting")

MAX_SNOOZE_MINUTES = 24 * 60
NAME_LIMIT = 100

_SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    at REAL NOT NULL, kind TEXT NOT NULL, rule TEXT NOT NULL, started REAL NOT NULL,
    who TEXT NOT NULL, until REAL
);
CREATE TRIGGER IF NOT EXISTS actions_no_update BEFORE UPDATE ON actions
BEGIN SELECT RAISE(ABORT, 'actions are never changed'); END;
CREATE TRIGGER IF NOT EXISTS actions_no_delete BEFORE DELETE ON actions
BEGIN SELECT RAISE(ABORT, 'actions are never removed'); END;
"""


class Actions:
    """An alert is named by its rule and when it started."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _add(self, kind: str, rule: str, started: float, who: str, at: float, until=None) -> None:
        who = who.strip()
        if not who or len(who) > NAME_LIMIT:
            raise ValueError(f"say who is doing this, in {NAME_LIMIT} characters at most")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.executescript(_SCHEMA)
            with db:
                db.execute(
                    "INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?)",
                    (at, kind, rule, started, who, until),
                )

    def ack(self, rule: str, started: float, who: str, at: float) -> None:
        self._add("ack", rule, started, who, at)

    def snooze(self, rule: str, started: float, who: str, at: float, minutes: int) -> None:
        if not 1 <= minutes <= MAX_SNOOZE_MINUTES:
            raise ValueError(f"a snooze is 1 to {MAX_SNOOZE_MINUTES} minutes")
        self._add("snooze", rule, started, who, at, at + minutes * 60)

    def request_test(self, who: str, at: float) -> None:
        """The console has no mail settings: it asks, and the monitor sends."""
        self._add("test", "", 0, who, at)

    def _rows(self, query: str) -> list[tuple]:
        """A file that cannot be read gives nothing, so it silences nothing."""
        if not self.path.exists():
            return []
        try:
            uri = f"{self.path.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
                return db.execute(query).fetchall()
        except sqlite3.Error as error:
            log.warning("the actions file could not be read: %s", type(error).__name__)
            return []

    def test_asked(self) -> float | None:
        """When a test alert was last asked for."""
        rows = self._rows("SELECT MAX(at) FROM actions WHERE kind = 'test'")
        return rows[0][0] if rows else None

    def history(self, limit: int = 100) -> list[dict]:
        """Who did what, newest first."""
        query = "SELECT at, kind, rule, started, who, until FROM actions ORDER BY rowid DESC"
        names = ("at", "kind", "rule", "started", "who", "until")
        return [dict(zip(names, row, strict=True)) for row in self._rows(query)[:limit]]

    def read(self) -> dict[tuple[str, float], Answer]:
        """The latest of each kind per alert."""
        found: dict[tuple[str, float], dict] = {}
        query = "SELECT at, kind, rule, started, until FROM actions ORDER BY rowid"
        for at, kind, rule, started, until in self._rows(query):
            if kind == "ack":
                found.setdefault((rule, started), {})["ack_at"] = at
            elif kind == "snooze":
                answer = found.setdefault((rule, started), {})
                answer["snooze_at"], answer["snooze_until"] = at, until
        return {key: Answer(**answer) for key, answer in found.items()}
