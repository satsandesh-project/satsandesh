"""Web Push from the monitor: which devices, which addresses, and what a browser receives."""

from __future__ import annotations

import base64
import json
import sqlite3

import http_ece
import httpx
import pytest
from alerting import devices, push
from alerting.__main__ import build, settings_from_env
from alerting.channels import Sender
from alerting.store import Store
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

ENDPOINT = "https://fcm.googleapis.com/fcm/send/device-one"
SUBJECT = "mailto:admin@example.test"

NOTICE = {
    "id": 1,
    "at": 1_000_000.0,
    "kind": "opened",
    "level": 0,
    "rule": "gateway",
    "started": 999_940.0,
    "severity": "critical",
    "title": "The app's server",
    "message": "The app's server has not answered for 1 minute.",
    "advice": "Check that the server is switched on.",
}


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Browser:
    """The keys a browser makes when it subscribes."""

    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        point = self.private.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )
        self.p256dh, self.auth_raw = b64(point), b"0123456789abcdef"
        self.auth = b64(self.auth_raw)

    def open(self, body: bytes) -> dict:
        plain = http_ece.decrypt(
            body, private_key=self.private, auth_secret=self.auth_raw, version="aes128gcm"
        )
        return json.loads(plain)


class Answer:
    def __init__(self, status: int):
        self.status_code, self.reason, self.text = status, "stand-in", ""
        self.headers = {}


class PushService:
    """Stands in for the browser vendor's server."""

    def __init__(self):
        self.got, self.status = [], {}

    def post(self, url, data=None, headers=None, **kw):
        self.got.append((url, data, headers))
        return Answer(self.status.get(url, 201))


@pytest.fixture
def world(tmp_path):
    store = Store(tmp_path / "monitor.db")
    listed = devices.Devices(tmp_path / "push.db")
    service = PushService()
    channel = push.PushChannel(listed, store, push.make_key(tmp_path), SUBJECT, session=service)
    return tmp_path, store, listed, service, channel


# -- which addresses --


@pytest.mark.parametrize(
    "url",
    [
        ENDPOINT,
        "https://updates.push.services.mozilla.com/wpush/v2/x",
        "https://web.push.apple.com/x",
        "https://wns2-par02p.notify.windows.com/w/?x=y",
    ],
)
def test_the_browsers_own_push_services_are_accepted(url):
    assert devices.allowed_endpoint(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://fcm.googleapis.com/x",
        "https://127.0.0.1/x",
        "https://gateway:8000/admin",
        "https://fcm.googleapis.com.evil.test/x",
        "https://evilpush.apple.com/x",
        "https://someone@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "",
    ],
)
def test_the_monitor_cannot_be_pointed_anywhere_else(url):
    assert not devices.allowed_endpoint(url)


def test_another_push_server_can_be_named():
    assert devices.allowed_endpoint("https://push.example.test/x", ("push.example.test",))


# -- the list of devices --


def test_a_device_is_added_and_removed_and_both_are_written_down(tmp_path):
    listed, browser = devices.Devices(tmp_path / "push.db"), Browser()
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 10)
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 20)
    assert [d["who"] for d in listed.list()] == ["Asha"]
    assert listed.remove(ENDPOINT, "Ravi", 30) and listed.list() == []
    assert not listed.remove(ENDPOINT, "Ravi", 40)
    assert [(e["what"], e["who"]) for e in listed.events()] == [
        ("added", "Asha"),
        ("added", "Asha"),
        ("removed", "Ravi"),
    ]
    db = sqlite3.connect(tmp_path / "push.db")
    for statement in ("UPDATE events SET who = 'x'", "DELETE FROM events"):
        with pytest.raises(sqlite3.DatabaseError):
            db.execute(statement)
    db.close()


@pytest.mark.parametrize(
    ("field", "value"),
    [("endpoint", "https://example.test/x"), ("p256dh", "abc"), ("auth", "!!"), ("who", " ")],
)
def test_a_subscription_that_cannot_work_is_refused(tmp_path, field, value):
    browser = Browser()
    values = {"endpoint": ENDPOINT, "p256dh": browser.p256dh, "auth": browser.auth, "who": "Asha"}
    values[field] = value
    with pytest.raises(ValueError):
        devices.Devices(tmp_path / "push.db").add(**values, at=1)


def test_the_number_of_devices_is_bounded(tmp_path):
    listed, browser = devices.Devices(tmp_path / "push.db"), Browser()
    for i in range(devices.MAX_DEVICES):
        listed.add(f"{ENDPOINT}-{i}", browser.p256dh, browser.auth, "Asha", i)
    with pytest.raises(ValueError):
        listed.add(f"{ENDPOINT}-more", browser.p256dh, browser.auth, "Asha", 99)


# -- the monitor's key --


def test_the_key_is_made_once_and_its_public_half_is_published(tmp_path):
    first = push.make_key(tmp_path)
    public = devices.public_key(tmp_path)
    assert len(base64.urlsafe_b64decode(public + "=" * (-len(public) % 4))) == 65
    assert push.make_key(tmp_path) == first and devices.public_key(tmp_path) == public


# -- what is sent --


def test_a_browser_can_open_what_is_sent_and_nothing_else_can(world):
    _, _, listed, service, channel = world
    browser = Browser()
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 1)
    channel.send(NOTICE)

    ((url, body, headers),) = service.got
    assert url == ENDPOINT
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered["content-encoding"] == "aes128gcm"
    assert lowered["authorization"].startswith("vapid ")
    assert b"server" not in body
    shown = browser.open(body)
    assert shown["title"] == "[SatSandesh] Act now: The app's server"
    assert NOTICE["advice"] in shown["body"] and "python -m" not in shown["body"]
    assert (shown["tag"], shown["url"]) == ("gateway", "/incidents")


def test_a_device_that_has_gone_is_not_tried_again_until_it_returns(world):
    _, _, listed, service, channel = world
    browser = Browser()
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 1)
    service.status[ENDPOINT] = 410
    channel.send(NOTICE)
    channel.send(NOTICE)
    assert len(service.got) == 1 and channel.nobody()

    service.status = {}
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 2_000_000_000)
    channel.send(NOTICE)
    assert len(service.got) == 2


def test_it_has_failed_only_if_no_device_could_be_reached(world):
    _, _, listed, service, channel = world
    browser = Browser()
    other = ENDPOINT + "-two"
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 1)
    listed.add(other, browser.p256dh, browser.auth, "Ravi", 1)
    service.status = {ENDPOINT: 500}
    channel.send(NOTICE)  # one got it: sending again would show it twice there
    service.status = {ENDPOINT: 500, other: 500}
    with pytest.raises(OSError, match="500"):
        channel.send(NOTICE)


def test_with_no_device_the_health_tile_does_not_say_good(world):
    _, store, listed, _, channel = world
    sender = Sender(store, [channel])
    (condition,) = sender.conditions(1)
    assert condition.status == "unknown" and "No device" in condition.message
    browser = Browser()
    listed.add(ENDPOINT, browser.p256dh, browser.auth, "Asha", 1)
    assert sender.conditions(2)[0].status == "ok"


# -- turning it on --


def monitor(tmp_path, env):
    with httpx.Client() as client:
        built = build(settings_from_env({"MONITOR_STATE_DIR": str(tmp_path)}), client, env)
    built.probes = []
    return built


def test_push_is_on_only_when_a_contact_address_is_set(tmp_path):
    built = monitor(tmp_path, {"MONITOR_VAPID_SUBJECT": SUBJECT})
    assert [c.name for c in built.sender.channels] == ["push"]
    assert devices.public_key(tmp_path)

    built = monitor(tmp_path, {})
    assert built.sender is None and devices.public_key(tmp_path) == ""


def test_a_wrong_contact_address_is_said(tmp_path):
    built = monitor(tmp_path, {"MONITOR_VAPID_SUBJECT": "admin@example.test"})
    found = {c["rule"]: c for c in built.tick()["conditions"]}
    assert "MONITOR_VAPID_SUBJECT" in found["channel_settings"]["message"]
