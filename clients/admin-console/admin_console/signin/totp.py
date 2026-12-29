"""
Time-based one-time codes (RFC 6238: SHA-1, six digits, 30 seconds), the kind every
authenticator app reads. Standard library only; the RFC's own examples are in the tests.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote, urlencode

STEP = 30
DIGITS = 6
ISSUER = "SatSandesh console"


def new_secret() -> str:
    """160 random bits, in the base32 that authenticator apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def _code_for_step(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[at : at + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def code_at(secret: str, when: float) -> str:
    return _code_for_step(secret, int(when // STEP))


def matching_step(secret: str, typed: str, now: float) -> int | None:
    """Which 30-second step `typed` belongs to, allowing one either side for a slow finger or
    a phone whose clock is a little off. None if it belongs to none."""
    code = "".join(typed.split())
    if not code.isascii():
        return None
    current = int(now // STEP)
    for step in (current, current - 1, current + 1):
        if hmac.compare_digest(_code_for_step(secret, step), code):
            return step
    return None


def uri(secret: str, name: str) -> str:
    """What the QR code holds."""
    query = urlencode({"secret": secret, "issuer": ISSUER}, quote_via=quote)
    return f"otpauth://totp/{quote(ISSUER)}:{quote(name)}?{query}"
