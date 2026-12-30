"""Each admin's gateway token, encrypted under their passphrase, in one JSON file.

scrypt turns the passphrase into the key (about 64 MB per try), Fernet encrypts and
authenticates. Neither the passphrase nor the plain token is written anywhere. Five wrong
tries lock that account for five minutes (kept in memory, so a restart clears it).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

MIN_PASSPHRASE = 10
MAX_TRIES = 5
LOCK_SECONDS = 5 * 60
COST = {"n": 2**16, "r": 8, "p": 2}  # an OWASP-listed scrypt setting
WRONG = "That name and passphrase did not match."


class VaultError(RuntimeError):
    """Words that can be shown to the person signing in."""


def _key(passphrase: str, salt: bytes, cost: dict) -> bytes:
    raw = hashlib.scrypt(passphrase.encode(), salt=salt, maxmem=2**28, dklen=32, **cost)
    return base64.urlsafe_b64encode(raw)


class Vault:
    def __init__(
        self, path: Path, *, clock: Callable[[], float] = time.monotonic, cost: dict | None = None
    ) -> None:
        self.path = Path(path)
        self._clock = clock
        self._cost = cost or COST
        self._lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}  # user id -> (count, locked until)

    def _read(self) -> dict:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            return json.loads(text)["accounts"]
        except (ValueError, KeyError, TypeError) as exc:
            raise VaultError(
                "The console's accounts file is damaged. Ask whoever runs the console to look "
                "at it before anyone signs in."
            ) from exc

    def accounts(self) -> list[tuple[str, str]]:
        """(user id, name) of everyone who has set up sign-in, by name."""
        found = [(user_id, a["name"]) for user_id, a in self._read().items()]
        return sorted(found, key=lambda pair: pair[1].casefold())

    def enrol(self, user_id: str, name: str, passphrase: str, token: str) -> None:
        if len(passphrase) < MIN_PASSPHRASE:
            raise VaultError(f"The passphrase needs at least {MIN_PASSPHRASE} characters.")
        salt = secrets.token_bytes(16)
        sealed = Fernet(_key(passphrase, salt, self._cost)).encrypt(token.encode())
        with self._lock:
            accounts = self._read()
            accounts[user_id] = {
                "name": name,
                "salt": base64.b64encode(salt).decode(),
                "cost": self._cost,
                "token": sealed.decode(),
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fresh = self.path.with_suffix(".tmp")
            fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump({"accounts": accounts}, out, ensure_ascii=False)
            os.replace(fresh, self.path)
            self._failures.pop(user_id, None)

    def open(self, user_id: str, passphrase: str) -> str:
        count, until = self._failures.get(user_id, (0, 0.0))
        if until > self._clock():
            raise VaultError("Too many wrong tries. Wait five minutes, then try again.")
        entry = self._read().get(user_id)
        if entry is None:
            raise VaultError(WRONG)
        key = _key(passphrase, base64.b64decode(entry["salt"]), entry["cost"])
        try:
            token = Fernet(key).decrypt(entry["token"].encode()).decode()
        except InvalidToken:
            count += 1
            if count >= MAX_TRIES:
                self._failures[user_id] = (0, self._clock() + LOCK_SECONDS)
            else:
                self._failures[user_id] = (count, 0.0)
            raise VaultError(WRONG) from None
        self._failures.pop(user_id, None)
        return token
