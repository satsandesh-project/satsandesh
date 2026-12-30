"""The one kind of request the monitor's side accepts: a small JSON POST with a token.

Used by the Uptime-Kuma receiver and by the dead-man's switch. Plain HTTP, so it belongs on
a private network.
"""

from __future__ import annotations

import hmac
import json
import sqlite3
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 64 * 1024
MIN_TOKEN = 16


def serve(
    path: str, token: str, host: str, port: int, take: Callable[[object], None]
) -> ThreadingHTTPServer:
    """A server ready for `serve_forever`. `take` gets the decoded body and raises
    ValueError for one it cannot use."""
    if len(token) < MIN_TOKEN:
        raise ValueError(f"the token must be {MIN_TOKEN} characters or more")
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # a caller that stalls is dropped

        def _reply(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802 -- the name the base class calls
            length = self.headers.get("Content-Length", "")
            if not length.isdigit():
                return self._reply(411)
            if int(length) > MAX_BODY:
                # Read a bounded amount so the caller can hear the answer.
                self.rfile.read(min(int(length), 2 * MAX_BODY))
                return self._reply(413)
            body = self.rfile.read(int(length))
            given = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(given, expected):
                return self._reply(401)
            if self.path != path:
                return self._reply(404)
            try:
                take(json.loads(body))
            except (ValueError, TypeError):
                return self._reply(400)
            except sqlite3.Error:
                return self._reply(503)
            return self._reply(200)

        def log_message(self, *args) -> None:  # requests are not logged
            pass

    return ThreadingHTTPServer((host, port), Handler)
