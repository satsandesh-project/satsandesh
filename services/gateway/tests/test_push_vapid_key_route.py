"""`GET /push/vapid-public-key`: the real route behind contracts/chat/push.py (PR #199).

The key is public, so the route needs no sign-in. The gateway serves what the operator configured
unchanged, and refuses (503) a value that is not the shape a browser takes as `applicationServerKey`,
so a misconfigured key shows up here and not as a failed subscribe on someone's phone.
"""

from contracts.chat.push import VapidPublicKeyOut

from app.config import get_settings

_KEY = "B" + "A" * 86


def test_the_configured_key_is_served_without_signing_in(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "VAPID_PUBLIC_KEY", _KEY)

    response = client.get("/push/vapid-public-key")

    assert response.status_code == 200
    assert VapidPublicKeyOut.model_validate(response.json()).public_key == _KEY


def test_the_private_half_never_appears_in_the_response(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "VAPID_PUBLIC_KEY", _KEY)
    monkeypatch.setattr(get_settings(), "VAPID_PRIVATE_KEY", "the-private-half-xyz")

    assert "the-private-half-xyz" not in client.get("/push/vapid-public-key").text


def test_a_key_of_the_wrong_shape_is_refused_with_503_not_served(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "VAPID_PUBLIC_KEY", "ci-placeholder-vapid-public")

    response = client.get("/push/vapid-public-key")

    assert response.status_code == 503
    assert "ci-placeholder-vapid-public" not in response.text
