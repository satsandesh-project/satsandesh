"""
The key a page needs before it can subscribe for push: `GET /push/vapid-public-key`.

A browser will only subscribe (`pushManager.subscribe`) with the server's VAPID public key as
`applicationServerKey`. The key is not secret -- it is the public half of the pair the gateway signs
its pushes with -- so the route needs no sign-in, which lets the page ask for it the moment a person
taps "Remind me", before anything else is known about them. The private half never leaves the
gateway.

The key is returned in the form the browser takes: an uncompressed P-256 point (65 bytes, first byte
0x04) as URL-safe base64 with no padding, so 87 characters that start with `B`. The page turns it
into bytes itself; the gateway does not alter what an operator configured, it refuses to serve a
value of another shape (503) so a misconfigured key shows up here and not as a failed subscribe.
"""

from __future__ import annotations

from pydantic import Field

from contracts.chat.common import VersionedModel

VAPID_PUBLIC_KEY_PATTERN = r"^B[A-Za-z0-9_-]{86}$"


class VapidPublicKeyOut(VersionedModel):
    """Response for `GET /push/vapid-public-key`."""

    public_key: str = Field(pattern=VAPID_PUBLIC_KEY_PATTERN)
