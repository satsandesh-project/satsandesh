"""Setting an elder up from a family member's phone (Week 13: family onboarding).

    POST /onboarding/family              moderator or admin   FamilySetupIn -> FamilySetupOut (201)
    PUT  /onboarding/family/{id}/photo   who set them up      image bytes   -> PhotoOut (200)
    POST /onboarding/family/{id}/claim   who set them up                    -> FamilySetupOut (200)

**The flow** (OPEN_QUESTIONS 55): the family member, signed in on THEIR phone, enters the elder's
name, takes the photo, picks the language and circles, and gets a QR. The elder's phone scans it
with its normal camera, opens the existing `/claim` page and signs in with one tap. The QR holds
`<elder app>/claim#claim=<claim_code>`: the single-use sign-in claim of contracts/chat/claims.py,
unchanged. (The older invite QR holds a bare token a phone camera cannot open, and nothing in the
elder app calls `/onboarding/activate`; `/invite`, `/qr` and `/activate` stay as they are.)

**Who may** (OPEN_QUESTIONS 57, as decided): a signed-in person whose USER role (`users.role`, which
only an admin sets) is `moderator` or `admin`; anyone else is a 403. Circle membership could not be
the test: any signed-in person can create or join a circle. A later flag an admin grants will let
ordinary family members do it too. The new account is always an `elder` (the request has no role)
and joins only circles the caller is a member of, always as a plain `member`. At least one of them
must be a `group` circle, or the elder would see nobody. At most 5 setups per person per day
(gateway configuration).

**Status codes** (the mock enforces the same):

- 201 a new elder; 200 the same `client_request_id` from the same person again (a double tap, or a
  retry on a weak network): the SAME elder, never a second one, with a fresh code and the same
  expiry;
- 403 the caller is not a moderator or admin, or is not a member of one of the circles (a circle
  that does not exist counts as not yours: one answer for both, so the route cannot be used to find
  out which circles exist); 422 a bad body, a language the pipeline cannot render, an `Origin` the
  gateway does not trust, or no `group` circle among the circles; 429 over the daily limit;
- 409 on a retry or on `.../claim` when the elder has already signed in, the code has expired, or
  an admin has issued a new code: there is no way back in for the family member, so "ask an admin".
  Without this a family member could mint a way into an elder's account at any later time. After a
  sign-in or an admin's new code, `.../photo` is a 409 too;
- `.../claim` and `.../photo` are a 403 once the person who set them up is no longer a moderator
  or admin;
- on `.../photo` and `.../claim`: 404 for anyone but the person who set that elder up (and for an
  unknown id: the route does not say which ids exist). `.../photo` is 409 when `photo_consent` was
  false at setup, 413 over `MAX_PHOTO_UPLOAD_BYTES` and 422 for a file that is not an image.

**The photo is optional and comes later** (OPEN_QUESTIONS 58): a failed upload never loses the
setup.

**What a replay and a renewal do to the code:** the code is stored only as a hash, so the same code
cannot be shown twice; a retry gets a NEW code in place of the old one. A renewal replaces the code
and does NOT extend the time: `expires_at` is unchanged.

`FamilySetupOut.qr_png` is a `data:image/png;base64,...` URL of the QR so the family member's app
can show it without another request. The real gateway draws the claim URL into it; the mock sends a
fixed placeholder image, so a client that must scan the mock's QR builds its own from `claim_code`.
Never save `claim_code` or the QR: it is a credential until used."""

from __future__ import annotations

from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, field_validator

from contracts.chat.claims import CLAIM_CODE_PATTERN
from contracts.chat.common import VersionedModel
from contracts.chat.renderings import LANGUAGE_PATTERN

NAME_MAX_LENGTH = 80
MAX_CIRCLES = 20

QR_DATA_URL_PATTERN = r"^data:image/png;base64,[A-Za-z0-9+/]+={0,2}$"


def _trimmed(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


class FamilySetupIn(VersionedModel):
    """Request body for `POST /onboarding/family`."""

    client_request_id: UUID = Field(
        description="Made by the family member's app once per setup and sent again on a retry."
    )
    name: str = Field(
        min_length=1, max_length=NAME_MAX_LENGTH, description="The elder's name, trimmed."
    )
    preferred_language: str = Field(pattern=LANGUAGE_PATTERN)
    circle_ids: list[str] = Field(min_length=1, max_length=MAX_CIRCLES)
    photo_consent: StrictBool = Field(
        description="Whether the elder (or the family member for them) agreed to a photo. "
        "Required, true or false; a photo can be uploaded only if it is true."
    )
    my_name: str | None = Field(
        default=None,
        max_length=NAME_MAX_LENGTH,
        description="The family member's own name, optional; blank means none.",
    )

    @field_validator("name", mode="before")
    @classmethod
    def _trim_name(cls, value: object) -> object:
        return _trimmed(value)

    @field_validator("my_name", mode="before")
    @classmethod
    def _trim_my_name(cls, value: object) -> object:
        value = _trimmed(value)
        return None if value == "" else value

    @field_validator("circle_ids")
    @classmethod
    def _circles_are_named_and_distinct(cls, ids: list[str]) -> list[str]:
        if any(not circle_id.strip() for circle_id in ids):
            raise ValueError("a circle id must not be blank")
        if len(set(ids)) != len(ids):
            raise ValueError("each circle may be named once")
        return ids


class FamilySetupOut(VersionedModel):
    """Response for `POST /onboarding/family` and `POST /onboarding/family/{id}/claim`.

    `claim_code` is the elder's single-use sign-in code and there is NO session token here: a token
    would be a 30-day password, where the code is worth nothing once used or after `expires_at`."""

    user_id: str
    name: str
    claim_code: str = Field(pattern=CLAIM_CODE_PATTERN)
    expires_at: AwareDatetime
    qr_png: str = Field(pattern=QR_DATA_URL_PATTERN)
    circle_ids_joined: list[str]
