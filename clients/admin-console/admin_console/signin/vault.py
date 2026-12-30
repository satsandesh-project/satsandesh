"""Each admin's gateway token, encrypted under their passphrase, in one JSON file.

scrypt turns the passphrase into the key (about 64 MB per try), Fernet encrypts and
authenticates; an authenticator-app secret, if the person turned that on, is sealed the same
way. Neither the passphrase nor the plain token is written anywhere. Five wrong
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

from admin_console.signin import totp

MIN_PASSPHRASE = 10
MAX_TRIES = 5
LOCK_SECONDS = 5 * 60
COST = {"n": 2**16, "r": 8, "p": 2}  # an OWASP-listed scrypt setting
WRONG = "That did not match. Check the passphrase, and the code if you use one."
WRONG_CODE = "That code is not right. Wait for the next one in the app, then try again."


class VaultError(RuntimeError):
    """Words that can be shown to the person signing in."""


def _key(passphrase: str, salt: bytes, cost: dict) -> bytes:
    raw = hashlib.scrypt(passphrase.encode(), salt=salt, maxmem=2**28, dklen=32, **cost)
    return base64.urlsafe_b64encode(raw)


class Vault:
    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        cost: dict | None = None,
    ) -> None:
        self.path = Path(path)
        self._clock = clock
        self._wall = wall  # authenticator codes follow the real time of day
        self._used: dict[str, int] = {}  # user id -> the last code step accepted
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

    def _save(self, accounts: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_suffix(".tmp")
        fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump({"accounts": accounts}, out, ensure_ascii=False)
        os.replace(fresh, self.path)

    def enrol(self, user_id: str, name: str, passphrase: str, token: str) -> None:
        """A new entry, replacing any old one, authenticator code included: a fresh sign-in
        code from an admin is the way back from a lost phone."""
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
            self._save(accounts)
            self._failures.pop(user_id, None)

    def _fail(self, user_id: str) -> None:
        count = self._failures.get(user_id, (0, 0.0))[0] + 1
        if count >= MAX_TRIES:
            self._failures[user_id] = (0, self._clock() + LOCK_SECONDS)
        else:
            self._failures[user_id] = (count, 0.0)

    def _unlock(self, user_id: str, passphrase: str) -> tuple[dict, Fernet, str]:
        """(entry, cipher, token) for the right passphrase. Does not clear the count of wrong
        tries: a right passphrase must not reset the guesses at a code."""
        if self._failures.get(user_id, (0, 0.0))[1] > self._clock():
            raise VaultError("Too many wrong tries. Wait five minutes, then try again.")
        entry = self._read().get(user_id)
        if entry is None:
            raise VaultError(WRONG)
        cipher = Fernet(_key(passphrase, base64.b64decode(entry["salt"]), entry["cost"]))
        try:
            token = cipher.decrypt(entry["token"].encode()).decode()
        except InvalidToken:
            self._fail(user_id)
            raise VaultError(WRONG) from None
        return entry, cipher, token

    def _use_code(self, user_id: str, secret: str, code: str, message: str) -> None:
        """Accept `code` once. Anything else counts as a wrong try."""
        with self._lock:
            step = totp.matching_step(secret, code, self._wall())
            if step is None or step <= self._used.get(user_id, 0):
                self._fail(user_id)
                raise VaultError(message)
            self._used[user_id] = step

    def open(self, user_id: str, passphrase: str) -> str:
        """The token, for the passphrase alone: asking again during a session."""
        token = self._unlock(user_id, passphrase)[2]
        self._failures.pop(user_id, None)
        return token

    def has_totp(self, user_id: str) -> bool:
        return "totp" in self._read().get(user_id, {})

    def sign_in(self, user_id: str, passphrase: str, code: str) -> str:
        """The token, for the passphrase and, if turned on, a code from the app."""
        entry, cipher, token = self._unlock(user_id, passphrase)
        if "totp" in entry:
            secret = cipher.decrypt(entry["totp"].encode()).decode()
            self._use_code(user_id, secret, code, WRONG)
        self._failures.pop(user_id, None)
        return token

    def set_totp(self, user_id: str, passphrase: str, secret: str, code: str) -> None:
        """Turn the code on, once a code from the app shows the phone has the secret."""
        cipher = self._unlock(user_id, passphrase)[1]
        self._use_code(user_id, secret, code, WRONG_CODE)
        with self._lock:
            accounts = self._read()
            accounts[user_id]["totp"] = cipher.encrypt(secret.encode()).decode()
            self._save(accounts)
            self._failures.pop(user_id, None)

    def remove_totp(self, user_id: str, passphrase: str, code: str) -> None:
        entry, cipher, _ = self._unlock(user_id, passphrase)
        if "totp" not in entry:
            return
        secret = cipher.decrypt(entry["totp"].encode()).decode()
        self._use_code(user_id, secret, code, WRONG_CODE)
        with self._lock:
            accounts = self._read()
            accounts[user_id].pop("totp", None)
            self._save(accounts)
            self._failures.pop(user_id, None)
