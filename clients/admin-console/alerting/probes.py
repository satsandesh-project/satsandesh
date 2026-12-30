"""What the monitor reads. Each probe is `probe(now) -> [Sample]`.

A reading that cannot be taken is None, never a guess. A service that does not answer
is 0: that is the news.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from cryptography import x509

from alerting.rules import Sample

TIMEOUT_S = 5.0

# Figures GET /admin/metrics already has. ai_readiness is turned into "how many are not".
GATEWAY_METRICS = (
    "queue_depth",
    "p90_latency_seconds",
    "auto_allow_percent",
    "false_hold_percent",
    "oldest_hold_seconds",
    "moderation_enabled",
    "failed_jobs",
)


def health(client: httpx.Client, check: str, url: str):
    def probe(now: float) -> list[Sample]:
        try:
            up = client.get(url, timeout=TIMEOUT_S).status_code == 200
        except httpx.HTTPError:
            up = False
        return [Sample(check, now, float(up))]

    return probe


def metrics(client: httpx.Client, gateway_url: str, token: str):
    """The gateway's own figures. `metrics_access` says whether the token still works."""

    def blank(now: float, access: float | None, note: str) -> list[Sample]:
        checks = (*GATEWAY_METRICS, "ai_not_ready")
        return [Sample("metrics_access", now, access, note=note)] + [
            Sample(check, now, None, note=note) for check in checks
        ]

    def probe(now: float) -> list[Sample]:
        if not token:
            return blank(now, None, "No token is set for the monitor.")
        try:
            response = client.get(
                f"{gateway_url}/admin/metrics",
                headers={"Authorization": f"Bearer {token}"},
                timeout=TIMEOUT_S,
            )
        except httpx.HTTPError:
            return blank(now, None, "The server did not answer.")
        if response.status_code != 200:
            return blank(now, 0.0, f"The server answered {response.status_code}.")
        try:
            found = {m["key"]: m for m in response.json()["metrics"]}
            samples = [Sample("metrics_access", now, 1.0)]
            for check in GATEWAY_METRICS:
                m = found.get(check, {})
                samples.append(Sample(check, now, m.get("value"), count=m.get("sample")))
            ai = found.get("ai_readiness", {})
            asked, ready = ai.get("sample"), ai.get("value")
            missing = None if asked is None or ready is None else float(asked - ready)
            samples.append(Sample("ai_not_ready", now, missing))
        except (ValueError, KeyError, TypeError):
            return blank(now, 0.0, "The server's answer could not be read.")
        return samples

    return probe


def token_expiry(token: str):
    """Days left on the monitor's own token. Read, not verified: only the gateway can."""

    def probe(now: float) -> list[Sample]:
        try:
            part = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            days = round((claims["exp"] - now) / 86400, 2)
        except (IndexError, ValueError, KeyError, TypeError):
            days = None
        return [Sample("token_days_left", now, days)]

    return probe


def _percent(check: str, now: float, read: Callable[[], float]) -> list[Sample]:
    try:
        value = round(read(), 1)
    except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError):
        value = None
    return [Sample(check, now, value)]


def disk(path: str, usage=shutil.disk_usage):
    def read() -> float:
        total, _, free = usage(path)
        return 100 * (total - free) / total

    return lambda now: _percent("disk_used_percent", now, read)


def memory(meminfo: Path = Path("/proc/meminfo")):
    def read() -> float:
        lines = meminfo.read_text().splitlines()
        kb = {name: int(rest.split()[0]) for name, rest in (x.split(":", 1) for x in lines)}
        return 100 * (1 - kb["MemAvailable"] / kb["MemTotal"])

    return lambda now: _percent("memory_used_percent", now, read)


def cpu(loadavg: Path = Path("/proc/loadavg"), cpus: int | None = None):
    """The five-minute load as a share of the processors."""

    def read() -> float:
        return 100 * float(loadavg.read_text().split()[1]) / (cpus or os.cpu_count() or 1)

    return lambda now: _percent("cpu_load_percent", now, read)


def validity(der: bytes) -> tuple[datetime, datetime]:
    certificate = x509.load_der_x509_certificate(der)
    return certificate.not_valid_before_utc, certificate.not_valid_after_utc


def _served_dates(host: str, port: int) -> tuple[datetime, datetime]:
    # Unverified on purpose: an expired or private-CA certificate is exactly what
    # has to be read, and nothing is sent over this connection.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=TIMEOUT_S) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            return validity(tls.getpeercert(binary_form=True))


def certificate(host: str, port: int, dates=_served_dates):
    def probe(now: float) -> list[Sample]:
        try:
            start, end = dates(host, port)
        except (OSError, ValueError):
            return [Sample("tls_reachable", now, 0.0), Sample("tls_days_left", now, None)]
        left = (end - datetime.fromtimestamp(now, UTC)).total_seconds() / 86400
        lifetime = (end - start).total_seconds() / 86400
        return [
            Sample("tls_reachable", now, 1.0),
            Sample("tls_days_left", now, round(left, 2), lifetime=round(lifetime, 2)),
        ]

    return probe
