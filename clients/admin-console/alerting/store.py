"""The monitor's state file: recent readings, what they added up to, and the incidents.

One SQLite file, so the console can read it while the monitor writes. Connections are
opened per call; nothing is held between them.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path

from alerting.lifecycle import FLAPPING, SETTLING, Answer, State, Timing, step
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
CREATE TABLE IF NOT EXISTS alert_state (
    rule TEXT NOT NULL, started REAL NOT NULL, body TEXT NOT NULL, PRIMARY KEY (rule, started)
);
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL,
    level INTEGER NOT NULL, rule TEXT NOT NULL, started REAL NOT NULL, severity TEXT NOT NULL,
    title TEXT NOT NULL, message TEXT NOT NULL, advice TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (channel TEXT PRIMARY KEY, last_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sends (
    at REAL NOT NULL, channel TEXT NOT NULL, notice_id INTEGER NOT NULL, ok INTEGER NOT NULL,
    error TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value REAL);
CREATE TABLE IF NOT EXISTS push_gone (id TEXT PRIMARY KEY, at REAL NOT NULL);
"""

# What the monitor itself says about an incident.
NOT_RUNNING = "The monitor was not running for part of this time."
SWITCHED_OFF = "The rule was switched off."
WORKING_AGAIN = "This is fine again."


def _state(db: sqlite3.Connection, row: sqlite3.Row) -> State:
    key = (row["rule"], row["started"])
    found = db.execute("SELECT body FROM alert_state WHERE rule = ? AND started = ?", key)
    body = found.fetchone()
    if body is None:  # an incident from before alerts were followed
        return State(severity=row["severity"], worse_at=row["started"])
    values = json.loads(body["body"])
    values["returns"] = tuple(values["returns"])
    return State(**values)


def _notice(db: sqlite3.Connection, row: sqlite3.Row, state: State, kind: str, at: float) -> None:
    over = kind == "resolved"
    db.execute(
        "INSERT INTO notices (at, kind, level, rule, started, severity, title, message, advice) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            at,
            kind,
            state.level,
            row["rule"],
            row["started"],
            state.severity,
            row["title"],
            WORKING_AGAIN if over else row["message"],
            "" if over else row["advice"],
        ),
    )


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

    def record(
        self,
        snapshot: dict,
        *,
        gap: float,
        keep_since: float,
        timing: Timing | None = None,
        answers: dict[tuple[str, float], Answer] | None = None,
    ) -> None:
        """Move every alert on by one round: open, follow, close, and note what to tell.
        One rule has one open alert; "unknown" closes nothing."""
        timing, answers = timing or Timing(), answers or {}
        now, previous = snapshot["evaluated_at"], self.snapshot()
        with closing(self._connect()) as db, db:
            db.row_factory = sqlite3.Row
            stopped = bool(previous) and now - previous["evaluated_at"] > gap
            if stopped:
                db.execute(
                    "INSERT INTO changes VALUES (?, 'not_watched')", (previous["evaluated_at"],)
                )
            last = db.execute("SELECT status FROM changes ORDER BY rowid DESC LIMIT 1").fetchone()
            if last is None or last["status"] != snapshot["status"]:
                db.execute("INSERT INTO changes VALUES (?, ?)", (now, snapshot["status"]))

            query = "SELECT rowid AS id, * FROM incidents WHERE ended IS NULL"
            still_open = {row["rule"]: row for row in db.execute(query)}
            for c in snapshot["conditions"]:
                row = still_open.pop(c["rule"], None)
                if row is None:
                    if c["status"] != "firing":
                        continue
                    started = now if c["since"] is None else c["since"]
                    values = (c["rule"], c["title"], c["severity"], c["message"], c["advice"])
                    added = db.execute(
                        "INSERT INTO incidents (rule, title, severity, message, advice, started) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (*values, started),
                    )
                    row = db.execute(
                        "SELECT rowid AS id, * FROM incidents WHERE rowid = ?", (added.lastrowid,)
                    ).fetchone()
                    state = State(severity=c["severity"], worse_at=started)
                else:
                    state = _state(db, row)
                if stopped:  # time nobody watched is not time it was fine
                    state = replace(state, quiet_since=None)
                row = dict(row)
                if c["status"] == "firing":
                    row["message"] = c["message"]
                answer = answers.get((row["rule"], row["started"]), Answer())
                state, kinds, ended = step(
                    state,
                    c["status"],
                    c.get("breaching", False),
                    c["severity"],
                    answer,
                    now,
                    timing,
                )
                remarks = [
                    NOT_RUNNING if stopped or NOT_RUNNING in row["note"] else "",
                    FLAPPING if state.flapping else "",
                    SETTLING if state.quiet_since is not None and ended is None else "",
                ]
                db.execute(
                    "UPDATE incidents SET severity = ?, message = ?, note = ?, ended = ? "
                    "WHERE rowid = ?",
                    (
                        state.severity,
                        row["message"],
                        " ".join(r for r in remarks if r),
                        ended,
                        row["id"],
                    ),
                )
                db.execute(
                    "INSERT OR REPLACE INTO alert_state VALUES (?, ?, ?)",
                    (row["rule"], row["started"], json.dumps(asdict(state))),
                )
                for kind in kinds:
                    _notice(db, row, state, kind, now)

            for rule, row in still_open.items():  # no condition for it at all any more
                note = row["note"] if rule == "rules_file" else SWITCHED_OFF
                db.execute(
                    "UPDATE incidents SET ended = ?, note = ? WHERE rowid = ?",
                    (now, note, row["id"]),
                )
                state = _state(db, row)
                if state.told and not state.snoozed:
                    _notice(db, row, state, "resolved", now)
            db.execute("DELETE FROM incidents WHERE ended < ?", (keep_since,))
            db.execute("DELETE FROM changes WHERE at < ?", (keep_since,))
            db.execute("DELETE FROM notices WHERE at < ?", (keep_since,))
            db.execute("DELETE FROM sends WHERE at < ?", (keep_since,))
            db.execute(
                "DELETE FROM alert_state WHERE NOT EXISTS (SELECT 1 FROM incidents i "
                "WHERE i.rule = alert_state.rule AND i.started = alert_state.started)"
            )

    def notices(self, after: int = 0) -> list[dict]:
        """What there is to tell, oldest first. A sender remembers the last id it sent."""
        return self._rows("SELECT * FROM notices WHERE id > ? ORDER BY id", after)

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

    def cursor(self, channel: str) -> int | None:
        """The last notice this channel is done with."""
        rows = self._rows("SELECT last_id FROM deliveries WHERE channel = ?", channel)
        return rows[0]["last_id"] if rows else None

    def set_cursor(self, channel: str, last_id: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO deliveries VALUES (?, ?)", (channel, last_id))

    def latest_notice(self) -> int:
        return self._rows("SELECT COALESCE(MAX(id), 0) AS id FROM notices")[0]["id"]

    def log_send(self, at: float, channel: str, notice_id: int, error: str, note: str = "") -> None:
        """`note` says why something that did not fail did not reach everyone."""
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO sends VALUES (?, ?, ?, ?, ?)",
                (at, channel, notice_id, not error, error or note),
            )

    def sends(self, limit: int = 100, channel: str | None = None) -> list[dict]:
        """Every attempt, newest first."""
        query = "SELECT * FROM sends WHERE ? IS NULL OR channel = ? ORDER BY rowid DESC LIMIT ?"
        return self._rows(query, channel, channel, limit)

    def add_gone(self, device: str, at: float) -> None:
        """A device whose push service says the subscription has ended."""
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO push_gone VALUES (?, ?)", (device, at))

    def gone_devices(self) -> dict[str, float]:
        return {row["id"]: row["at"] for row in self._rows("SELECT id, at FROM push_gone")}

    def put(self, key: str, value: float | None) -> None:
        """A single figure to remember, for the dead-man's switch."""
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO facts VALUES (?, ?)", (key, value))

    def get(self, key: str) -> float | None:
        rows = self._rows("SELECT value FROM facts WHERE key = ?", key)
        return rows[0]["value"] if rows else None

    def add_notice(self, notice: dict) -> None:
        names = "at kind level rule started severity title message advice".split()
        with closing(self._connect()) as db, db:
            db.execute(
                f"INSERT INTO notices ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                [notice[name] for name in names],
            )

    def save_snapshot(self, snapshot: dict) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO snapshot VALUES (1, ?)", (json.dumps(snapshot),))

    def snapshot(self) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM snapshot WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None
