"""The monitor's state file: recent readings, what they added up to, and the incidents.

One SQLite file, so the console can read it while the monitor writes. Connections are
opened per call; nothing is held between them.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from alerting.rules import Sample

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    "check" TEXT NOT NULL, at REAL NOT NULL, value REAL,
    count INTEGER, lifetime REAL, note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS samples_check_at ON samples ("check", at);
CREATE TABLE IF NOT EXISTS snapshot (id INTEGER PRIMARY KEY CHECK (id = 1), body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS incidents (
    rule TEXT NOT NULL, title TEXT NOT NULL, severity TEXT NOT NULL, message TEXT NOT NULL,
    advice TEXT NOT NULL, started REAL NOT NULL, ended REAL, note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS changes (at REAL NOT NULL, status TEXT NOT NULL);
"""

# What the monitor itself says about an incident.
NOT_RUNNING = "The monitor was not running for part of this time."
SWITCHED_OFF = "The rule was switched off."


class Store:
    def __init__(self, path: Path | str, *, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        if read_only:  # a reader never creates or changes the monitor's file
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        if self.read_only:
            uri = f"{self.path.resolve().as_uri()}?mode=ro"
            return sqlite3.connect(uri, uri=True, timeout=10)
        return sqlite3.connect(self.path, timeout=10)

    def add(self, samples: list[Sample]) -> None:
        rows = [(s.check, s.at, s.value, s.count, s.lifetime, s.note) for s in samples]
        with closing(self._connect()) as db, db:
            db.executemany("INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?)", rows)

    def series(self, since: float = 0) -> dict[str, list[Sample]]:
        """Readings from `since`, oldest first, grouped by check."""
        query = (
            'SELECT "check", at, value, count, lifetime, note FROM samples '
            "WHERE at >= ? ORDER BY at"
        )
        found: dict[str, list[Sample]] = {}
        with closing(self._connect()) as db:
            for row in db.execute(query, (since,)):
                found.setdefault(row[0], []).append(Sample(*row))
        return found

    def prune(self, before: float) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM samples WHERE at < ?", (before,))

    def record(self, snapshot: dict, *, gap: float, keep_since: float) -> None:
        """Keep what changed since the last round. An incident opens when a rule starts firing
        and closes when it reads fine again; "unknown" closes nothing."""
        now, previous = snapshot["evaluated_at"], self.snapshot()
        with closing(self._connect()) as db, db:
            db.row_factory = sqlite3.Row
            if previous and now - previous["evaluated_at"] > gap:
                db.execute(
                    "INSERT INTO changes VALUES (?, 'not_watched')", (previous["evaluated_at"],)
                )
                db.execute("UPDATE incidents SET note = ? WHERE ended IS NULL", (NOT_RUNNING,))
            last = db.execute("SELECT status FROM changes ORDER BY rowid DESC LIMIT 1").fetchone()
            if last is None or last["status"] != snapshot["status"]:
                db.execute("INSERT INTO changes VALUES (?, ?)", (now, snapshot["status"]))

            still_open = {
                row["rule"]: row
                for row in db.execute("SELECT rowid, * FROM incidents WHERE ended IS NULL")
            }
            for c in snapshot["conditions"]:
                found = still_open.pop(c["rule"], None)
                if c["status"] == "firing" and found is None:
                    started = now if c["since"] is None else c["since"]
                    values = (c["rule"], c["title"], c["severity"], c["message"], c["advice"])
                    db.execute(
                        "INSERT INTO incidents (rule, title, severity, message, advice, started) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (*values, started),
                    )
                elif c["status"] == "firing":
                    worst = "critical" if found["severity"] == "critical" else c["severity"]
                    db.execute(
                        "UPDATE incidents SET severity = ?, message = ? WHERE rowid = ?",
                        (worst, c["message"], found["rowid"]),
                    )
                elif c["status"] == "ok" and found is not None:
                    db.execute(
                        "UPDATE incidents SET ended = ? WHERE rowid = ?", (now, found["rowid"])
                    )
            for rule, row in still_open.items():  # no condition for it at all any more
                note = row["note"] if rule == "rules_file" else SWITCHED_OFF
                db.execute(
                    "UPDATE incidents SET ended = ?, note = ? WHERE rowid = ?",
                    (now, note, row["rowid"]),
                )
            db.execute("DELETE FROM incidents WHERE ended < ?", (keep_since,))
            db.execute("DELETE FROM changes WHERE at < ?", (keep_since,))

    def _rows(self, query: str, *values) -> list[dict]:
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(query, values)]

    def incidents(self, limit: int = 200) -> list[dict]:
        """Open ones first, then newest first."""
        return self._rows(
            "SELECT * FROM incidents ORDER BY ended IS NOT NULL, started DESC LIMIT ?", limit
        )

    def changes(self, limit: int = 30) -> list[dict]:
        """When the overall status changed, newest first."""
        return self._rows("SELECT at, status FROM changes ORDER BY rowid DESC LIMIT ?", limit)

    def save_snapshot(self, snapshot: dict) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO snapshot VALUES (1, ?)", (json.dumps(snapshot),))

    def snapshot(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM snapshot WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None
