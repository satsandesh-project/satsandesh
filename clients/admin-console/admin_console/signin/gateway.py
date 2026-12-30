"""The two gateway calls sign-in needs: trade a single-use code for a token
(`POST /onboarding/claim`), and ask who a token belongs to and what role they have (`GET /me`).
"""

from __future__ import annotations

import dataclasses
import json
import os
import re

import httpx

from contracts.chat.claims import CLAIM_CODE_PATTERN, ClaimRedeemedOut, ClaimRedeemIn

STAFF = ("admin", "moderator")


class SignInError(RuntimeError):
    """Words that can be shown to the person signing in."""


@dataclasses.dataclass
class Person:
    user_id: str
    name: str
    role: str
    token: str = dataclasses.field(repr=False)


def _send(base: str, method: str, path: str, client: httpx.Client | None, headers: dict, **kw):
    extra = json.loads(os.environ.get("CONSOLE_GATEWAY_HEADERS") or "{}")
    try:
        if client is not None:
            return client.request(method, path, headers={**extra, **headers}, **kw)
        return httpx.request(
            method, base.rstrip("/") + path, headers={**extra, **headers}, timeout=10.0, **kw
        )
    except httpx.HTTPError as exc:
        raise SignInError("I can't reach the server. Try again in a minute.") from exc


def whoami(base: str, token: str, *, client: httpx.Client | None = None) -> Person:
    """The person behind the token, with the role the database has now."""
    response = _send(base, "GET", "/me", client, {"Authorization": f"Bearer {token}"})
    if response.status_code == 401:
        raise SignInError(
            "This sign-in has run out. Ask an admin for a new sign-in code and set up again."
        )
    if response.status_code != 200:
        raise SignInError(f"The server could not check this sign-in ({response.status_code}).")
    me = response.json()
    if me.get("role") not in STAFF:
        raise SignInError("This account is not an admin or moderator, so it cannot sign in here.")
    return Person(str(me["id"]), me.get("name") or "Unnamed", me["role"], token)


def redeem(base: str, pasted: str, *, client: httpx.Client | None = None) -> Person:
    """`pasted` is a sign-in code or the whole `.../claim#claim=<code>` link. It works once."""
    code = pasted.strip().rsplit("claim=", 1)[-1].strip()
    if not re.fullmatch(CLAIM_CODE_PATTERN, code):
        raise SignInError("That is not a sign-in code. Paste the whole code or its link.")
    body = ClaimRedeemIn(claim_code=code).model_dump(mode="json")
    response = _send(base, "POST", "/onboarding/claim", client, {}, json=body)
    if response.status_code == 410:
        raise SignInError(
            "That code has already been used, has expired, or is not valid. Ask for a new one."
        )
    if response.status_code != 200:
        raise SignInError(f"The server did not accept the code ({response.status_code}).")
    claimed = ClaimRedeemedOut.model_validate(response.json())
    return whoami(base, claimed.access_token, client=client)
