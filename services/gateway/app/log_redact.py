"""Keep credentials out of the gateway's logs.

Two credentials travel in a URL, and uvicorn's access log writes every URL it serves:

- a WebSocket cannot carry an Authorization header from a browser, so the session token is the
  `?token=` of `/ws` (app/ws.py);
- the QR image route carries the signed invite token in its path, `/onboarding/qr/{token}`
  (app/onboarding.py).

Without this, `docker logs gateway` held live session tokens and unused invites for anyone with
access to the host. The filter rewrites the string arguments of the log record, so the line stays
useful (method, path, status, client) and only the secret becomes `REDACTED`.

It is a filter on uvicorn's own loggers, installed once from app/main.py, so it applies to the
stock `uvicorn app.main:app` command the Dockerfile runs; nothing about how the container is
started has to change. It does not change what the browser sends; moving the WebSocket's token
into a first-message frame is the other fix (docs/security-checklist.md B1) and a client change.
"""

from __future__ import annotations

import logging
import re

REDACTED = "REDACTED"

# ?token=..., &access_token=..., and the other names a secret travels under in a query string.
_QUERY_SECRET = re.compile(
    r"([?&](?:token|access_token|invite|invite_token|key|secret|jwt)=)[^&\s\"']*", re.IGNORECASE
)
# /onboarding/qr/<signed invite token>
_QR_PATH_SECRET = re.compile(r"(/onboarding/qr/)[^/?#\s\"']+")


def redact(text: str) -> str:
    """`text` with the value of any secret query parameter and the QR path's token hidden."""
    return _QR_PATH_SECRET.sub(rf"\1{REDACTED}", _QUERY_SECRET.sub(rf"\1{REDACTED}", text))


def _clean(value: object) -> object:
    return redact(value) if isinstance(value, str) else value


class RedactSecrets(logging.Filter):
    """Rewrites a record's string arguments (uvicorn passes the path as one of them), and its
    message when it has none, so a secret cannot reach a handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(_clean(a) for a in args)
        elif isinstance(args, dict):
            record.args = {k: _clean(v) for k, v in args.items()}
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        return True


def install_redaction() -> None:
    """Put the filter on uvicorn's access and error loggers, once however often this is called."""
    for name in ("uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactSecrets) for f in logger.filters):
            logger.addFilter(RedactSecrets())
