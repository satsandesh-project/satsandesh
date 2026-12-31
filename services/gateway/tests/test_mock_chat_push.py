"""`GET /push/vapid-public-key` in the mock gateway: public, same shape as the real one."""

from contracts.chat.mock.app import app
from contracts.chat.push import VapidPublicKeyOut
from fastapi.testclient import TestClient

client = TestClient(app)


def test_the_key_is_public_no_sign_in_needed() -> None:
    reply = client.get("/push/vapid-public-key")
    assert reply.status_code == 200, reply.text
    assert VapidPublicKeyOut.model_validate(reply.json()).public_key.startswith("B")


def test_the_key_does_not_change_between_calls() -> None:
    """A page that subscribed with one key must be able to ask again and get the same one."""
    assert (
        client.get("/push/vapid-public-key").json() == client.get("/push/vapid-public-key").json()
    )


def test_the_mock_key_is_a_real_point_so_a_browser_accepts_it_for_subscribe() -> None:
    """A made-up 87 characters would pass the pattern and then fail `pushManager.subscribe`."""
    import base64

    from cryptography.hazmat.primitives.asymmetric import ec

    raw = base64.urlsafe_b64decode(client.get("/push/vapid-public-key").json()["public_key"] + "=")
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)  # raises if not on the curve
