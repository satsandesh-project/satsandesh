"""The monitor's state file: recent readings, and what they added up to last time.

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
"""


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

    def save_snapshot(self, snapshot: dict) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO snapshot VALUES (1, ?)", (json.dumps(snapshot),))

    def snapshot(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM snapshot WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None
