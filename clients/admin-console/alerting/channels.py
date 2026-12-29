"""Sends the outbox by email and webhook: each notice once per channel, in order.

A failed send is tried again next round, and a channel that keeps failing is an alert of
its own. Every attempt is written down, with the kind of error only: the text of one can
carry an address or a password.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import httpx

from alerting.contacts import IST, Contacts, recipients
from alerting.rules import Condition
from alerting.store import Store

log = logging.getLogger("alerting")

TIMEOUT = 10
TOO_OLD = 24 * 3600  # after this, news is history
PER_ROUND = 20
FAILURES = 3  # in a row, before the channel itself is an alert
TEST_ID = 0

_WORDS = {
    "worse": "Now more serious",
    "escalated": "Still not answered",
    "reminder": "Still happening",
    "resolved": "Working again",
}


def wording(notice: Mapping) -> tuple[str, str]:
    """Subject and body, in the same plain words for every channel."""
    kind = notice["kind"]
    word = _WORDS.get(kind, "Act now" if notice["severity"] == "critical" else "Watch")
    since = datetime.fromtimestamp(notice["started"], IST)
    lines = [notice["message"]]
    if notice["advice"]:
        lines.append(f"What to do: {notice['advice']}")
    lines.append(f"Started {since.day} {since:%b, %H:%M}, India time.")
    # The dead-man's switch speaks from another machine: there is nothing to acknowledge there.
    if kind != "resolved" and notice["rule"] not in ("deadman", "test"):
        lines.append(f"Acknowledge: python -m alerting ack {notice['rule']} --by your-name")
    return f"[SatSandesh] {word}: {notice['title']}", "\n\n".join(lines) + "\n"


@dataclass
class EmailChannel:
    host: str
    port: int
    sender: str
    to: tuple[str, ...]
    security: str = "starttls"  # or "tls", or "none"
    user: str = ""
    password: str = field(default="", repr=False)
    contacts: Contacts | None = field(default=None, repr=False)
    clock: Callable[[], float] = field(default=time.time, repr=False)

    name = "email"
    title = "Email alerts"

    def _people(self) -> list[dict]:
        return [p for p in self.contacts.list() if p["email"]] if self.contacts else []

    def nobody(self) -> str:
        if self.to or self._people():
            return ""
        return "No one has an email address on the contacts list."

    def send(self, notice: Mapping) -> str:
        """Returns a note for the history when someone was deliberately left out."""
        people = self._people()
        if notice["rule"] == "test":  # a test reaches everyone, whatever the hour
            told, quiet = people, []
        else:
            told, quiet = recipients(people, notice, self.clock())
        to = list(dict.fromkeys([*self.to, *(p["email"] for p in told)]))
        note = f"held back for {len(quiet)} in quiet hours" if quiet else ""
        if not to:
            if note:
                return note
            raise OSError("no one to send to")
        subject, body = wording(notice)
        message = EmailMessage()
        message["Subject"], message["From"] = subject, self.sender
        message["To"] = ", ".join(to)
        message.set_content(body)
        context = ssl.create_default_context()  # the certificate and name are checked
        if self.security == "tls":
            connection = smtplib.SMTP_SSL(self.host, self.port, timeout=TIMEOUT, context=context)
        else:
            connection = smtplib.SMTP(self.host, self.port, timeout=TIMEOUT)
        with connection as server:
            if self.security == "starttls":
                server.starttls(context=context)
            if self.user:
                server.login(self.user, self.password)
            server.send_message(message)
        return note


@dataclass
class WebhookChannel:
    url: str = field(repr=False)  # an address can itself be the secret
    token: str = field(default="", repr=False)
    client: httpx.Client | None = field(default=None, repr=False)

    name = "webhook"
    title = "Webhook alerts"

    def send(self, notice: Mapping) -> None:
        subject, body = wording(notice)
        keys = ("kind", "level", "severity", "title", "message", "advice", "rule", "started", "at")
        payload = {key: notice[key] for key in keys} | {"text": f"{subject}\n{body}"}
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if self.client is None:
            self.client = httpx.Client(trust_env=False)
        response = self.client.post(
            self.url, json=payload, headers=headers, timeout=TIMEOUT, follow_redirects=False
        )
        if not response.is_success:
            raise OSError(f"HTTP {response.status_code}")


def _secret(env: Mapping[str, str], name: str) -> str:
    """NAME, or the contents of the file NAME_FILE points to."""
    if path := env.get(f"{name}_FILE", "").strip():
        return Path(path).read_text(encoding="utf-8").strip()
    return env.get(name, "")


def _email(
    env: Mapping[str, str], contacts: Contacts | None, clock: Callable[[], float]
) -> EmailChannel | None:
    host = env.get("MONITOR_SMTP_HOST", "").strip()
    if not host:
        return None
    security = env.get("MONITOR_SMTP_SECURITY", "").strip().lower() or "starttls"
    if security not in ("starttls", "tls", "none"):
        raise ValueError("MONITOR_SMTP_SECURITY must be starttls, tls or none")
    port = env.get("MONITOR_SMTP_PORT", "").strip() or ("465" if security == "tls" else "587")
    if not port.isdigit():
        raise ValueError("MONITOR_SMTP_PORT must be a number")
    sender = env.get("MONITOR_SMTP_FROM", "").strip()
    to = tuple(a.strip() for a in env.get("MONITOR_SMTP_TO", "").split(",") if a.strip())
    if not sender or not (to or contacts):
        raise ValueError("MONITOR_SMTP_FROM and MONITOR_SMTP_TO must be set")
    user = env.get("MONITOR_SMTP_USER", "").strip()
    try:
        password = _secret(env, "MONITOR_SMTP_PASSWORD")
    except OSError as error:
        raise ValueError("MONITOR_SMTP_PASSWORD_FILE cannot be read") from error
    if security == "none" and (user or password):
        raise ValueError("a password is never sent without TLS: set MONITOR_SMTP_SECURITY")
    return EmailChannel(
        host, int(port), sender, to, security, user, password, contacts=contacts, clock=clock
    )


def _webhook(env: Mapping[str, str]) -> WebhookChannel | None:
    url = env.get("MONITOR_WEBHOOK_URL", "").strip()
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        raise ValueError("MONITOR_WEBHOOK_URL must start with http:// or https://")
    try:
        token = _secret(env, "MONITOR_WEBHOOK_TOKEN")
    except OSError as error:
        raise ValueError("MONITOR_WEBHOOK_TOKEN_FILE cannot be read") from error
    return WebhookChannel(url, token)


def channels_from_env(
    env: Mapping[str, str],
    *,
    contacts: Contacts | None = None,
    clock: Callable[[], float] = time.time,
) -> tuple[list, list[str]]:
    """The channels that are set up, and what is wrong with the ones that could not be."""
    found, problems = [], []
    for read in (lambda e: _email(e, contacts, clock), _webhook):
        try:
            if channel := read(env):
                found.append(channel)
        except ValueError as error:
            problems.append(str(error))
    return found, problems


def _attempt(store: Store, channel, notice: Mapping, now: float) -> str:
    """Send one and write it down. Returns the error, or "" if it went."""
    note = ""
    try:
        note = channel.send(notice) or ""
        error = ""
    except Exception as failure:  # noqa: BLE001 -- no channel may stop the monitor
        # An OSError raised above carries only a status code.
        error = str(failure) if type(failure) is OSError else type(failure).__name__
        log.warning("sending by %s failed: %s", channel.name, error)
    store.log_send(now, channel.name, notice["id"], error, note)
    return error


class Sender:
    def __init__(self, store: Store, channels: list) -> None:
        self.store = store
        self.channels = channels
        for channel in channels:  # a channel set up today is not told last week's news
            if store.cursor(channel.name) is None:
                store.set_cursor(channel.name, store.latest_notice())

    def send(self, now: float) -> None:
        for channel in self.channels:
            for notice in self.store.notices(self.store.cursor(channel.name))[:PER_ROUND]:
                if now - notice["at"] > TOO_OLD:
                    self.store.log_send(now, channel.name, notice["id"], "too old to send")
                elif _attempt(self.store, channel, notice, now):
                    break  # the rest wait, so that order holds
                self.store.set_cursor(channel.name, notice["id"])

    def test(self, now: float) -> None:
        for channel in self.channels:
            _attempt(self.store, channel, test_notice(now), now)

    def conditions(self, now: float) -> list[Condition]:
        found = []
        for channel in self.channels:
            last = self.store.sends(FAILURES, channel.name)
            failing = len(last) == FAILURES and not any(s["ok"] for s in last)
            rule = f"channel:{channel.name}"
            base = {"rule": rule, "check": rule, "title": channel.title}
            if failing:
                found.append(
                    Condition(
                        **base,
                        status="firing",
                        severity="warning",
                        message=f"{channel.title} are not getting out: the last {FAILURES} failed.",
                        advice="Check the settings, then run `python -m alerting test`.",
                    )
                )
            elif nobody := getattr(channel, "nobody", lambda: "")():
                found.append(Condition(**base, status="unknown", message=nobody))
            else:
                message = "No recent failure."
                found.append(Condition(**base, status="ok", message=message))
        return found


def test_notice(now: float) -> dict:
    return {
        "id": TEST_ID,
        "at": now,
        "kind": "opened",
        "level": 0,
        "rule": "test",
        "started": now,
        "severity": "warning",
        "title": "Test alert",
        "message": "This is a test. Nothing is wrong.",
        "advice": "Nothing to do.",
    }


def send_test(store: Store, channels: list, now: float) -> int:
    """One made-up alert by every channel. Returns the exit code."""
    if not channels:
        print("No channel is set up: see the monitor's settings in the README.")
        return 1
    notice = test_notice(now)
    failed = 0
    for channel in channels:
        error = _attempt(store, channel, notice, now)
        failed += bool(error)
        print(f"{channel.name}: failed ({error})" if error else f"{channel.name}: sent")
    return 1 if failed else 0
