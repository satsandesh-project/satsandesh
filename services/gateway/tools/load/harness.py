"""Shared by the load tests in this folder: environment, fake services, percentiles.

Run a test from services/gateway with DATABASE_URL pointing at an EMPTY, migrated Postgres:

    PYTHONPATH=../.. python -m tools.load.thought_delivery

The fake services are real HTTP servers on 127.0.0.1, so the gateway's own push and AI client
code runs unchanged. Nothing here reaches the internet.
"""

from __future__ import annotations

import base64
import json
import os
import random
import tempfile
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def keypair() -> tuple[str, str]:
    """(private, public) of a fresh P-256 key, as web push writes them."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return b64(private), b64(public)


def prepare_env(**extra: str) -> None:
    """Call BEFORE importing anything from app: settings are read at import."""
    private, public = keypair()
    os.environ.setdefault("JWT_SECRET", "load-test-secret-load-test-secret")
    os.environ["VAPID_PRIVATE_KEY"] = private
    os.environ["VAPID_PUBLIC_KEY"] = public
    os.environ.setdefault("VAPID_SUBJECT", "mailto:load@example.com")
    os.environ.setdefault("MEDIA_STORAGE_ROOT", tempfile.mkdtemp(prefix="load-media-"))
    os.environ.update(extra)
    if "DATABASE_URL" not in os.environ:
        raise SystemExit("set DATABASE_URL to an empty, migrated Postgres database")


class FakeServer:
    """A threaded HTTP server whose behaviour the test sets as it goes.

    `latency` seconds per request; `fail` maps a status code to the fraction of requests that
    get it; a path containing a string in `hang` is held open for `hang_seconds`."""

    def __init__(self, reply=None, *, latency: float = 0.0, seed: int = 7) -> None:
        self.latency = latency
        self.fail: dict[int, float] = {}
        self.hang: set[str] = set()
        self.hang_seconds = 600.0
        self.reply = reply
        self.accepted: Counter[str] = Counter()  # path -> requests answered 2xx
        self.requests = 0
        self.statuses: Counter[int] = Counter()
        self._random = random.Random(seed)
        self._lock = threading.Lock()
        self._release = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._answer(200, b'{"status":"ok"}')

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                with outer._lock:
                    outer.requests += 1
                    roll = outer._random.random()
                if any(part in self.path for part in outer.hang):
                    outer._release.wait(outer.hang_seconds)
                if outer.latency:
                    time.sleep(outer.latency)
                floor = 0.0
                for status, share in outer.fail.items():
                    if floor <= roll < floor + share:
                        with outer._lock:
                            outer.statuses[status] += 1
                        return self._answer(status, b'{"detail":"injected"}')
                    floor += share
                status, payload = 201, b""
                if outer.reply is not None:
                    status, payload = 200, json.dumps(outer.reply(json.loads(body))).encode()
                with outer._lock:
                    outer.statuses[status] += 1
                    outer.accepted[self.path] += 1
                self._answer(status, payload)

            def _answer(self, status, payload):
                try:
                    self.send_response(status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    pass  # the client gave up first

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def reset(self) -> None:
        with self._lock:
            self.accepted.clear()
            self.statuses.clear()
            self.requests = 0
        self.fail, self.hang, self.latency = {}, set(), 0.0

    def release(self) -> None:
        self._release.set()


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile; nan for no values."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * p // 100))
    return ordered[int(rank) - 1]


def summary(values_s: list[float]) -> str:
    if not values_s:
        return "n=0"
    ms = [v * 1000 for v in values_s]
    return (
        f"n={len(ms)} p50={percentile(ms, 50):.0f}ms p90={percentile(ms, 90):.0f}ms "
        f"max={max(ms):.0f}ms"
    )
