"""What the listener and the driver share: a kept-alive HTTP(S) connection and JSON-line logging.
Standard library only (it runs in a plain python image). Never prints a token."""

import http.client
import json
import ssl
import sys
import threading
import time
from urllib.parse import urlsplit

_PRINT = threading.Lock()


def log(ev, **fields):
    with _PRINT:
        fields.setdefault("t", round(time.time(), 3))
        print(json.dumps({"ev": ev, **fields}), flush=True)


class Api:
    """One connection, reused as a browser reuses it. Not shared between threads."""

    def __init__(self, base, token=None, cafile=None, timeout=40):
        parts = urlsplit(base)
        self.https = parts.scheme == "https"
        self.host, self.port = parts.hostname, parts.port
        self.context = ssl.create_default_context(cafile=cafile) if self.https else None
        self.token, self.timeout, self.conn = token, timeout, None

    def _connect(self):
        if self.https:
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=self.context
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)

    def request(self, method, path, body=None, headers=None):
        """(status, headers, bytes). Status 0 means no answer at all."""
        send = dict(headers or {})
        if self.token:
            send["Authorization"] = "Bearer " + self.token
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            send["Content-Type"] = "application/json"
        # A browser retries once when a kept-alive connection turns out to have been closed. A POST
        # is not retried: it may have arrived.
        for attempt in (1, 2):
            fresh = self.conn is None
            try:
                if fresh:
                    self.conn = self._connect()
                self.conn.request(method, path, body=body, headers=send)
                response = self.conn.getresponse()
                return response.status, response.headers, response.read()
            except (OSError, http.client.HTTPException) as exc:
                self.close()
                if fresh or method != "GET" or attempt == 2:
                    print(f"{method} {path.split('?')[0]}: {type(exc).__name__}", file=sys.stderr)
                    break
        return 0, {}, b""

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None
