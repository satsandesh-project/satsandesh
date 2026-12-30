"""Saved messages for the Announcements page, in `CONSOLE_STATE_DIR/templates.db`.

Nothing is overwritten or erased: saving and removing each add a row with who and when,
and the newest row for a name is what counts. So an old wording can always be recovered.
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing

from admin_console.signin import settings

NAME_LIMIT = 60
MOST = 30  # more than this and nobody finds anything


def _path():
    return settings.accounts_file().with_name("templates.db")


def _open() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute(
        "CREATE TABLE IF NOT EXISTS versions (key TEXT, name TEXT, text TEXT, language TEXT,"
        " author TEXT, at REAL, removed INTEGER)"
    )
    return db


def _rows(query: str) -> list[tuple]:
    if not _path().exists():  # looking does not create it
        return []
    with closing(_open()) as db:
        return db.execute(query).fetchall()


def saved() -> list[tuple[str, str, str]]:
    """(name, text, language), by name. Raises sqlite3.Error or OSError."""
    latest = _rows(
        "SELECT name, text, language, removed FROM versions"
        " WHERE rowid IN (SELECT MAX(rowid) FROM versions GROUP BY key) ORDER BY key"
    )
    return [(name, text, language) for name, text, language, removed in latest if not removed]


def history() -> list[tuple[str, str, str, bool]]:
    """(name, text, who, removed), oldest first."""
    rows = _rows("SELECT name, text, author, removed FROM versions ORDER BY rowid")
    return [(name, text, author, bool(removed)) for name, text, author, removed in rows]


def add(name: str, text: str, language: str, author: str, *, removed: bool = False) -> None:
    with closing(_open()) as db, db:
        db.execute(
            "INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name.casefold(), name, text, language, author, time.time(), int(removed)),
        )
