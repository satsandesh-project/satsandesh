"""The sign-in settings, all from the environment.

CONSOLE_SIGN_IN      shared (default: one token, as before) | personal
CONSOLE_IDLE_MINUTES minutes without a click before a session ends (default 15)
CONSOLE_STATE_DIR    where the encrypted accounts file lives (default ./.console-state)
"""

from __future__ import annotations

import os
from pathlib import Path

from admin_console.source import ConsoleConfigError

DEFAULT_IDLE_MINUTES = 15


def personal(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    value = (env.get("CONSOLE_SIGN_IN") or "shared").strip().lower()
    if value not in ("shared", "personal"):
        raise ConsoleConfigError(f"CONSOLE_SIGN_IN={value!r} is not 'shared' or 'personal'")
    return value == "personal"


def idle_seconds() -> int:
    raw = (os.environ.get("CONSOLE_IDLE_MINUTES") or str(DEFAULT_IDLE_MINUTES)).strip()
    if not raw.isdigit() or int(raw) < 1:
        raise ConsoleConfigError("CONSOLE_IDLE_MINUTES must be a number of minutes, 1 or more")
    return int(raw) * 60


def accounts_file() -> Path:
    return Path(os.environ.get("CONSOLE_STATE_DIR") or ".console-state") / "accounts.json"
