"""A username and password in front of the whole console, for hosts with no proxy of their own.

On campus `console-proxy` (infra/caddy/Caddyfile.console) does this. Render runs one container
per service, so this ASGI wrapper does it inside the console's own process, outside everything
Reflex serves: pages, static files, /ping, /_upload and the /_event WebSocket.

Three rules, in the order they are applied:

1. A request whose `Origin` is some other site is refused (403), password or not. Browsers
   attach a remembered password by themselves, so without this another web page open in the
   admin's browser could drive the console.
2. The right username and password (HTTP Basic) lets the request in, and leaves a signed,
   12-hour cookie. Some browsers do not send the password with a WebSocket; they do send cookies.
3. Anything else gets 401.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import time
from collections.abc import Mapping
from urllib.parse import urlsplit

USERNAME_ENV = "CONSOLE_USERNAME"
PASSWORD_ENV = "CONSOLE_PASSWORD"
# The page is on the public internet and nothing limits password guesses.
MIN_PASSWORD_LENGTH = 12

COOKIE = "console_session"
COOKIE_SECONDS = 12 * 60 * 60

_SECURITY_HEADERS = [
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
]


def load_credentials(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """The username and password, or SystemExit: there is no unprotected way to start."""
    env = os.environ if env is None else env
    username = (env.get(USERNAME_ENV) or "").strip()
    password = (env.get(PASSWORD_ENV) or "").strip()
    if not username or not password:
        raise SystemExit(f"Refusing to start: set {USERNAME_ENV} and {PASSWORD_ENV}.")
    if ":" in username:
        raise SystemExit(f"Refusing to start: {USERNAME_ENV} must not contain ':'.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(
            f"Refusing to start: {PASSWORD_ENV} must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    return username, password


class LoginGate:
    def __init__(self, app, username: str, password: str):
        self.app = app
        self._expected = f"{username}:{password}".encode()
        self._key = secrets.token_bytes(32)  # a restart signs everyone's cookie out

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":  # server start and stop, not a visitor
            await self.app(scope, receive, send)
            return
        if scope["type"] not in ("http", "websocket"):
            return

        headers = {name.lower(): value for name, value in scope.get("headers", [])}
        if not self._same_origin(headers):
            await self._refuse(scope, receive, send, 403, b"Cross-site request refused.")
            return

        has_cookie = self._cookie_ok(headers.get(b"cookie", b""))
        has_password = self._password_ok(headers.get(b"authorization", b""))
        if not (has_cookie or has_password):
            await self._refuse(scope, receive, send, 401, b"Sign in to use the console.")
            return

        if scope["type"] == "websocket":
            await self.app(scope, receive, send)
            return

        behind_https = headers.get(b"x-forwarded-proto", b"") == b"https"
        host = headers.get(b"host", b"")

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                ours = {name for name, _ in _SECURITY_HEADERS}
                out = [(k, v) for k, v in message.get("headers", []) if k.lower() not in ours]
                if behind_https:
                    # Granian ignores X-Forwarded-Proto, so /members -> /members/ says http://.
                    out = [
                        (k, b"https://" + v[7:])
                        if k.lower() == b"location" and v.startswith(b"http://" + host)
                        else (k, v)
                        for k, v in out
                    ]
                out += _SECURITY_HEADERS
                if not has_cookie:
                    out.append((b"set-cookie", self._new_cookie()))
                message = {**message, "headers": out}
            await send(message)

        await self.app(scope, receive, guarded_send)

    @staticmethod
    def _same_origin(headers: dict[bytes, bytes]) -> bool:
        origin = headers.get(b"origin")
        if origin is None:  # not sent for an ordinary page load
            return True
        netloc = urlsplit(origin.decode("latin-1")).netloc
        return netloc.lower() == headers.get(b"host", b"").decode("latin-1").lower()

    def _password_ok(self, authorization: bytes) -> bool:
        scheme, _, encoded = authorization.partition(b" ")
        if scheme.lower() != b"basic":
            return False
        try:
            given = base64.b64decode(encoded.strip(), validate=True)
        except binascii.Error:
            return False
        return hmac.compare_digest(given, self._expected)

    def _sign(self, expires: bytes) -> bytes:
        return hmac.new(self._key, expires, hashlib.sha256).hexdigest().encode()

    def _new_cookie(self) -> bytes:
        expires = str(int(time.time()) + COOKIE_SECONDS).encode()
        return (
            f"{COOKIE}=".encode()
            + expires
            + b"."
            + self._sign(expires)
            + f"; Max-Age={COOKIE_SECONDS}; Path=/; Secure; HttpOnly; SameSite=Strict".encode()
        )

    def _cookie_ok(self, cookie_header: bytes) -> bool:
        for part in cookie_header.split(b";"):
            name, _, value = part.strip().partition(b"=")
            if name != COOKIE.encode():
                continue
            expires, _, signature = value.partition(b".")
            if hmac.compare_digest(signature, self._sign(expires)):
                return int(expires) > time.time()
        return False

    @staticmethod
    async def _refuse(scope, receive, send, status: int, body: bytes):
        headers = [(b"content-type", b"text/plain; charset=utf-8"), *_SECURITY_HEADERS]
        if status == 401:
            headers.append(
                (b"www-authenticate", b'Basic realm="SatSandesh console", charset="UTF-8"')
            )
        prefix = "http"
        if scope["type"] == "websocket":
            await receive()  # websocket.connect
            if "websocket.http.response" not in scope.get("extensions", {}):
                # The server cannot send a status of our choosing: refuse the handshake.
                await send({"type": "websocket.close", "code": 1008})
                return
            prefix = "websocket.http"
        await send({"type": f"{prefix}.response.start", "status": status, "headers": headers})
        await send({"type": f"{prefix}.response.body", "body": body})
