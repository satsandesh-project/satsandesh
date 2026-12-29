"""The devices that asked for alerts, and the monitor's public key.

The console writes the list (`push.db`); the monitor reads it. This needs no push library,
so the console can use it. A device's address is where the monitor will send, so only the
browsers' own push services are accepted, plus any an operator names.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

PUSH_HOSTS = (
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)
MAX_DEVICES = 50
PUBLIC_KEY_FILE = "vapid-public.txt"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY, endpoint TEXT NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
    who TEXT NOT NULL, at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    at REAL NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL, id TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are never changed'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are never removed'); END;
"""


def device_id(endpoint: str) -> str:
    """An address is a secret of sorts, so records name a device by its hash."""
    return hashlib.sha256(endpoint.encode()).hexdigest()


def allowed_endpoint(url: str, extra: tuple[str, ...] = ()) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or "@" in parts.netloc or port not in (None, 443):
        return False
    host = parts.hostname or ""
    return any(host == known or host.endswith(f".{known}") for known in (*PUSH_HOSTS, *extra))


def _bytes(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return b""


def public_key(state_dir: Path | str) -> str:
    """What a browser needs to subscribe; "" when the monitor has push switched off."""
    path = Path(state_dir) / PUBLIC_KEY_FILE
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


class Devices:
    def __init__(self, path: Path | str, extra_hosts: tuple[str, ...] = ()) -> None:
        self.path = Path(path)
        self.extra_hosts = extra_hosts

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.executescript(_SCHEMA)
        return db

    def add(self, endpoint: str, p256dh: str, auth: str, who: str, at: float) -> None:
        who = who.strip()
        if not who:
            raise ValueError("say who this device belongs to")
        if len(endpoint) > 2000 or not allowed_endpoint(endpoint, self.extra_hosts):
            raise ValueError("this browser's push service is not one the monitor sends to")
        key = _bytes(p256dh)
        if len(key) != 65 or key[0] != 4 or len(_bytes(auth)) != 16:
            raise ValueError("the browser's keys are not usable")
        key_id = device_id(endpoint)
        with closing(self._connect()) as db, db:
            known = db.execute("SELECT 1 FROM devices WHERE id = ?", (key_id,)).fetchone()
            count = db.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
            if known is None and count >= MAX_DEVICES:
                raise ValueError(f"{MAX_DEVICES} devices already have alerts: turn one off first")
            values = (key_id, endpoint, p256dh, auth, who, at)
            db.execute("INSERT OR REPLACE INTO devices VALUES (?, ?, ?, ?, ?, ?)", values)
            db.execute("INSERT INTO events VALUES (?, ?, 'added', ?)", (at, who, key_id))

    def remove(self, endpoint: str, who: str, at: float) -> bool:
        key_id = device_id(endpoint)
        with closing(self._connect()) as db, db:
            if db.execute("DELETE FROM devices WHERE id = ?", (key_id,)).rowcount == 0:
                return False
            db.execute("INSERT INTO events VALUES (?, ?, 'removed', ?)", (at, who, key_id))
        return True

    def _rows(self, query: str) -> list[dict]:
        if not self.path.exists():
            return []
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(query)]

    def list(self) -> list[dict]:
        return self._rows("SELECT * FROM devices ORDER BY at")

    def events(self) -> list[dict]:
        return self._rows("SELECT * FROM events ORDER BY rowid")
