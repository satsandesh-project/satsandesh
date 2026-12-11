"""
`GET /push/vapid-public-key` in the mock chat gateway.

The key below is a real P-256 point (a browser accepts it for `pushManager.subscribe`) whose private
half was thrown away when it was generated, so nothing built against the mock can be sent a real
push; it is for building the "Remind me" page, not for delivering anything.
"""

from fastapi import APIRouter

from contracts.chat.push import VapidPublicKeyOut

router = APIRouter(tags=["push"])

MOCK_VAPID_PUBLIC_KEY = (
    "BGz67VefArrmf1QQyCWBZG4Ggl9-wbyKKynuhV0qFt0rGR_fcrcC900BEmik2Ka--KRUnB0nKrWVhl-NWCKqnsE"
)


@router.get("/push/vapid-public-key", response_model=VapidPublicKeyOut)
def vapid_public_key() -> VapidPublicKeyOut:
    return VapidPublicKeyOut(public_key=MOCK_VAPID_PUBLIC_KEY)
