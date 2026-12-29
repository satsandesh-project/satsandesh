"""Who is told when something is wrong, and when to leave them be.

The console writes the list (`contacts.db`); the monitor reads it. Someone at level 0 is
told from the start; levels 1 and 2 are added as an alert goes unanswered. Quiet hours hold
back warnings only: something serious always gets through.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))  # India has no clock changes
LEVELS = (0, 1, 2)
MAX_CONTACTS = 30
NAME_LIMIT = 80

_EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")
_PHONE = re.compile(r"[0-9+() \-]{5,20}")
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL,
    phone TEXT NOT NULL, level INTEGER NOT NULL, quiet_from TEXT NOT NULL,
    quiet_to TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    at REAL NOT NULL, by TEXT NOT NULL, what TEXT NOT NULL, who TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are never changed'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are never removed'); END;
"""


def is_quiet(person: Mapping, now: float) -> bool:
    start, end = person["quiet_from"], person["quiet_to"]
    if not start or not end or start == end:
        return False
    clock = f"{datetime.fromtimestamp(now, IST):%H:%M}"
    return start <= clock < end if start < end else clock >= start or clock < end


def recipients(people: list[dict], notice: Mapping, now: float) -> tuple[list[dict], list[dict]]:
    """Who this notice is for: those to tell now, and those in their quiet hours."""
    due = [p for p in people if p["level"] <= notice["level"]]
    if notice["severity"] == "critical":
        return due, []
    quiet = [p for p in due if is_quiet(p, now)]
    return [p for p in due if p not in quiet], quiet


class Contacts:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.executescript(_SCHEMA)
        return db

    def add(
        self,
        *,
        name: str,
        email: str,
        phone: str,
        level: int,
        quiet_from: str,
        quiet_to: str,
        by: str,
        at: float,
    ) -> int:
        name, email, phone = name.strip(), email.strip(), phone.strip()
        quiet_from, quiet_to = quiet_from.strip(), quiet_to.strip()
        if not name or len(name) > NAME_LIMIT or not name.isprintable():
            raise ValueError(f"write a name, {NAME_LIMIT} characters at most")
        if email and not _EMAIL.fullmatch(email):
            raise ValueError("that does not look like one email address")
        if phone and not _PHONE.fullmatch(phone):
            raise ValueError("a phone number has digits, spaces, + ( ) and - only")
        if not email and not phone:
            raise ValueError("give an email address or a phone number")
        if level not in LEVELS:
            raise ValueError("choose when this person is told")
        if bool(quiet_from) != bool(quiet_to) or not all(
            _TIME.fullmatch(t) for t in (quiet_from, quiet_to) if t
        ):
            raise ValueError("quiet hours need both times, such as 22:00 and 06:00")
        with closing(self._connect()) as db, db:
            if db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] >= MAX_CONTACTS:
                raise ValueError(f"the list holds {MAX_CONTACTS} people: remove one first")
            added = db.execute(
                "INSERT INTO contacts (name, email, phone, level, quiet_from, quiet_to) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (name, email, phone, level, quiet_from, quiet_to),
            )
            db.execute("INSERT INTO events VALUES (?, ?, 'added', ?)", (at, by, name))
            return added.lastrowid

    def remove(self, number: int, by: str, at: float) -> bool:
        with closing(self._connect()) as db, db:
            found = db.execute("SELECT name FROM contacts WHERE id = ?", (number,)).fetchone()
            if found is None:
                return False
            db.execute("DELETE FROM contacts WHERE id = ?", (number,))
            db.execute("INSERT INTO events VALUES (?, ?, 'removed', ?)", (at, by, found[0]))
        return True

    def _rows(self, query: str) -> list[dict]:
        if not self.path.exists():
            return []
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(query)]

    def list(self) -> list[dict]:
        return self._rows("SELECT * FROM contacts ORDER BY level, id")

    def events(self) -> list[dict]:
        return self._rows("SELECT * FROM events ORDER BY rowid")
