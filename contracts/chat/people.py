"""Photos, and the names and photos of the people you may see (Week 13: faces before names).

    GET    /people                      the signed-in caller                 -> PeopleList
    GET    /people/photo/{photo_id}?key=  a signed link, no Authorization    -> image/jpeg
    GET    /me/photo                    the signed-in caller                 -> PhotoOut (404: none)
    PUT    /me/photo      image bytes   the signed-in caller                 -> PhotoOut (200)
    DELETE /me/photo                    the signed-in caller                 -> 204

(A family member adds an elder's photo through `PUT /onboarding/family/{id}/photo`,
contracts/chat/family.py; it answers with the same `PhotoOut`.)

**Who sees a person's name and photo through these routes** (OPEN_QUESTIONS 59):

- yourself;
- people who share a GROUP circle with you. An announcement circle does not count, because it
  is a one-to-many channel and says nothing about who knows whom;
- the two people in one family setup (the family member and the elder), with no circle needed.

Nothing else is returned: the list carries an id, a name and a link, never a role, a language, a
phone number or a circle. NOTE the limit of the second rule, written down in OPEN_QUESTIONS 59:
joining a circle is open to any signed-in person today (`POST /circles/{id}/join`), so "shares a
group circle" is not yet a wall. It becomes one when the gateway implements circle invites.

**A photo link.** An `<img>` tag cannot send a Bearer token, so a photo is fetched with a SIGNED
link whose `key` is the whole authority: no sign-in needed, and no other way to fetch the image.
The link expires within 48 hours (`PHOTO_LINK_MAX_AGE`); its expiry is rounded to a day, so the
same photo gets the same link all day and the browser can keep it. **Never save a link in
localStorage**: ask for `/people` again. A bad, missing, expired or unknown key, and a photo that
was replaced or removed, all answer the SAME 404, so the route cannot be used to learn which
photos exist.

**What the photo is.** The caller sends image bytes (any of JPEG, PNG or WebP, decided by what the
bytes ARE, not by a file name or Content-Type, at most `MAX_PHOTO_UPLOAD_BYTES`); the gateway
answers 422 for anything it cannot decode as one of those and 413 for too many bytes. What is stored
and served is always a new 512x512 JPEG with no metadata (no GPS, no camera, no rotation tag): the
picture the person sent is never kept.
"""

from __future__ import annotations

from datetime import timedelta

from pydantic import AwareDatetime, BaseModel, Field

from contracts.chat.common import VersionedModel

PHOTO_LINK_MAX_AGE = timedelta(hours=48)
"""The longest a signed photo link may stay valid."""

MAX_PHOTO_UPLOAD_BYTES = 2 * 1024 * 1024
"""The most bytes a photo upload may have; more is a 413."""


class PhotoOut(VersionedModel):
    """A photo as its owner sees it: where to fetch it, and until when that link works."""

    photo_url: str = Field(min_length=1, description="`/people/photo/{photo_id}?key=...`")
    expires_at: AwareDatetime


class Person(BaseModel):
    """One person you may see: an id, a name, and a link if they have a photo. Not a wire payload of
    its own (a value inside `PeopleList`)."""

    id: str
    name: str
    photo_url: str | None = Field(
        default=None, description="Null when the person has no photo. Never saved: it expires."
    )


class PeopleList(VersionedModel):
    """Response for `GET /people`."""

    items: list[Person]
