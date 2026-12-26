"""send_push: it never waits for ever, and it says which devices are worth trying again."""

import uuid

import pytest
import requests
from pywebpush import WebPushException

from app import push


class _Subscription:
    def __init__(self, name):
        self.endpoint, self.p256dh, self.auth = f"https://push/{name}", "k", "a"


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code


def _send(monkeypatch, failures, **kwargs):
    seen = []

    def fake_webpush(*, subscription_info, timeout, **_):
        name = subscription_info["endpoint"].rsplit("/", 1)[-1]
        seen.append((name, timeout))
        if name in failures:
            raise failures[name]

    names = ["ok", "busy", "down", "gone", "refused", "slow", "bad"]
    monkeypatch.setattr(push, "webpush", fake_webpush)
    monkeypatch.setattr(
        push,
        "list_push_subscriptions_for_user",
        lambda s, user_id: [_Subscription(n) for n in names],
    )
    deleted = []
    monkeypatch.setattr(
        push, "delete_push_subscription", lambda s, endpoint, user_id: deleted.append(endpoint)
    )
    retry = push.send_push(None, user_id=uuid.uuid4(), title="t", body="b", **kwargs)
    return seen, retry, deleted


def _status(code):
    return WebPushException("no", response=_Response(code))


FAILURES = {
    "busy": _status(429),
    "down": _status(503),
    "gone": _status(410),
    "refused": requests.exceptions.ConnectionError("refused"),
    "slow": requests.exceptions.ReadTimeout("slow"),
    "bad": _status(400),
}


def test_every_send_has_a_time_limit(monkeypatch):
    seen, _, _ = _send(monkeypatch, {})

    assert {timeout for _, timeout in seen} == {push.PUSH_TIMEOUT_S}


def test_only_busy_down_and_unreachable_devices_are_worth_retrying(monkeypatch):
    _, retry, deleted = _send(monkeypatch, FAILURES)

    assert retry == [push.endpoint_key(f"https://push/{n}") for n in ("busy", "down", "refused")]
    assert deleted == ["https://push/gone"]


@pytest.mark.parametrize("name", ["busy", "ok"])
def test_a_retry_sends_to_the_named_devices_only(monkeypatch, name):
    seen, _, _ = _send(monkeypatch, {}, only={push.endpoint_key(f"https://push/{name}")})

    assert [n for n, _ in seen] == [name]
