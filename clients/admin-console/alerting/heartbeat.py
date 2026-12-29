"""The monitor's "still here", sent to a second machine after each round of checks.

With a token it is a POST to our own receiver (`alerting.deadman`). Without one it is a
plain GET, which is what an Uptime-Kuma push monitor expects. If the second machine stops
answering, that is an alert here: the switch would no longer work.
"""

from __future__ import annotations

import logging

import httpx

from alerting.rules import Condition

log = logging.getLogger("alerting")

TIMEOUT = 5
FAILURES = 3  # in a row, before it is an alert


class Heartbeat:
    def __init__(self, url: str, token: str = "", client: httpx.Client | None = None) -> None:
        self.url, self.token = url, token  # either can be a secret: neither is ever logged
        self.client = client or httpx.Client(trust_env=False)
        self.failed = 0
        self.tried = False

    def send(self, now: float) -> None:
        try:
            if self.token:
                headers = {"Authorization": f"Bearer {self.token}"}
                response = self.client.post(
                    self.url, json={"at": now}, headers=headers, timeout=TIMEOUT
                )
            else:
                response = self.client.get(self.url, timeout=TIMEOUT)
            response.raise_for_status()
            self.failed = 0
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            self.failed += 1
            log.warning("the second machine did not take the heartbeat: %s", type(error).__name__)
        self.tried = True

    def conditions(self, now: float) -> list[Condition]:
        base = {"rule": "heartbeat", "check": "heartbeat", "title": "The second machine"}
        if self.failed >= FAILURES:
            return [
                Condition(
                    **base,
                    status="firing",
                    severity="warning",
                    message="The second machine is not answering, so a dead server would go "
                    "unnoticed.",
                    advice="Check that the second machine is on and its receiver is running.",
                )
            ]
        if not self.tried:
            return [Condition(**base, status="unknown", message="Not tried yet.")]
        return [Condition(**base, status="ok", message="It takes the heartbeat.")]
