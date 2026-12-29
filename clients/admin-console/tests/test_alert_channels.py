"""Sending alerts by email and webhook: each once, in order, retried, and never silently lost."""

from __future__ import annotations

import json
import smtplib

import httpx
import pytest
from admin_console import health_tiles
from alerting import channels
from alerting.__main__ import build, settings_from_env
from alerting.channels import Sender, WebhookChannel, channels_from_env
from alerting.monitor import Monitor
from alerting.rules import Sample
from alerting.store import Store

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

EMAIL_ENV = {
    "MONITOR_SMTP_HOST": "mail.example.test",
    "MONITOR_SMTP_FROM": "alerts@example.test",
    "MONITOR_SMTP_TO": "one@example.test, two@example.test",
}


class FakeSMTP:
    log: list = []

    def __init__(self, host, port, **kw):
        self.log.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, **kw):
        self.log.append(("starttls",))

    def login(self, user, password):
        self.log.append(("login", user, password))

    def send_message(self, message):
        self.log.append(("send", message))


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.log = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP.log


class Fake:
    def __init__(self, name="email"):
        self.name, self.title, self.got, self.broken = name, "Email alerts", [], False

    def send(self, notice):
        if self.broken:
            raise ConnectionError("do-not-keep-this-text")
        self.got.append(notice["kind"])


def notice(store: Store, at: float, kind: str = "opened") -> None:
    values = {**NOTICE, "at": at, "kind": kind}
    del values["id"]
    with store._connect() as db:
        db.execute(
            f"INSERT INTO notices ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
            tuple(values.values()),
        )
    db.close()


# -- settings --


def test_with_nothing_set_there_are_no_channels_and_no_complaints():
    assert channels_from_env({}) == ([], [])


def test_email_and_webhook_are_read_from_the_environment(tmp_path):
    secret = tmp_path / "password"
    secret.write_text("example-only\n", encoding="utf-8")
    env = EMAIL_ENV | {
        "MONITOR_SMTP_USER": "alerts",
        "MONITOR_SMTP_PASSWORD_FILE": str(secret),
        "MONITOR_WEBHOOK_URL": "https://hooks.example.test/x",
    }
    (email, webhook), problems = channels_from_env(env)
    assert not problems
    assert (email.port, email.password) == (587, "example-only")
    assert "example-only" not in repr(email)
    assert email.to == ("one@example.test", "two@example.test")
    assert webhook.name == "webhook"


@pytest.mark.parametrize(
    "env",
    [
        {"MONITOR_SMTP_HOST": "mail.example.test"},
        EMAIL_ENV | {"MONITOR_SMTP_SECURITY": "maybe"},
        EMAIL_ENV | {"MONITOR_SMTP_PORT": "x"},
        EMAIL_ENV | {"MONITOR_SMTP_SECURITY": "none", "MONITOR_SMTP_USER": "u"},
        EMAIL_ENV | {"MONITOR_SMTP_PASSWORD_FILE": "/no/such/file"},
        {"MONITOR_WEBHOOK_URL": "ftp://example.test"},
    ],
)
def test_a_setting_that_cannot_work_is_said_and_the_channel_left_out(env):
    found, problems = channels_from_env(env)
    assert found == [] and len(problems) == 1


# -- what is sent --


def test_the_email_says_what_happened_and_what_to_do(smtp):
    env = EMAIL_ENV | {"MONITOR_SMTP_USER": "u", "MONITOR_SMTP_PASSWORD": "example-only"}
    (email,), _ = channels_from_env(env)
    email.send(NOTICE)

    assert [entry[0] for entry in smtp] == ["connect", "starttls", "login", "send"]
    message = smtp[-1][1]
    assert message["Subject"] == "[SatSandesh] Act now: The app's server"
    assert message["To"] == "one@example.test, two@example.test"
    body = message.get_content()
    for part in (NOTICE["message"], "What to do: Check that", "India time"):
        assert part in body
    assert "ack gateway --by" in body


@pytest.mark.parametrize(
    ("kind", "words"),
    [
        ("worse", "Now more serious"),
        ("escalated", "Still not answered"),
        ("reminder", "Still happening"),
        ("resolved", "Working again"),
    ],
)
def test_each_kind_of_notice_has_plain_words(kind, words):
    subject, body = channels.wording({**NOTICE, "kind": kind})
    assert subject == f"[SatSandesh] {words}: The app's server"
    assert ("ack gateway" in body) == (kind != "resolved")


def hook(handler) -> WebhookChannel:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WebhookChannel("https://hooks.example.test/x", "example-only", client)


def test_the_webhook_is_sent_as_json():
    got = []
    hook(lambda r: got.append(r) or httpx.Response(204)).send(NOTICE)

    body = json.loads(got[0].content)
    assert got[0].headers["authorization"] == "Bearer example-only"
    assert (body["kind"], body["rule"], body["severity"]) == ("opened", "gateway", "critical")
    assert body["text"].startswith("[SatSandesh] Act now")


@pytest.mark.parametrize("status", [302, 500])
def test_a_webhook_that_does_not_accept_it_has_failed(status):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(status, headers={"location": "https://elsewhere.test"})

    with pytest.raises(OSError, match=str(status)):
        hook(answer).send(NOTICE)
    assert len(seen) == 1  # not followed


# -- the sender --


def test_each_notice_goes_once_even_across_a_restart(tmp_path):
    store, fake = Store(tmp_path / "m.db"), Fake()
    sender = Sender(store, [fake])
    notice(store, 100)
    sender.send(110)
    sender.send(140)
    Sender(store, [fake]).send(170)
    assert fake.got == ["opened"]


def test_a_new_channel_does_not_receive_old_news(tmp_path):
    store, fake = Store(tmp_path / "m.db"), Fake()
    notice(store, 100)
    Sender(store, [fake]).send(110)
    assert fake.got == []


def test_what_could_not_be_sent_is_tried_again_in_order(tmp_path):
    store, fake = Store(tmp_path / "m.db"), Fake()
    sender = Sender(store, [fake])
    notice(store, 100)
    notice(store, 101, "resolved")
    fake.broken = True
    sender.send(110)
    fake.broken = False
    sender.send(140)

    assert fake.got == ["opened", "resolved"]
    failed = [s for s in store.sends() if not s["ok"]]
    assert [s["error"] for s in failed] == ["ConnectionError"]  # the type only, never the text


def test_a_channel_that_keeps_failing_is_an_alert_until_it_works(tmp_path):
    store, fake = Store(tmp_path / "m.db"), Fake()
    sender = Sender(store, [fake])
    notice(store, 100)
    fake.broken = True
    for at in (110, 140):
        sender.send(at)
    assert [c.status for c in sender.conditions(150)] == ["ok"]
    sender.send(170)
    (bad,) = sender.conditions(180)
    assert (bad.rule, bad.status, bad.severity) == ("channel:email", "firing", "warning")

    fake.broken = False
    sender.send(200)
    assert [c.status for c in sender.conditions(210)] == ["ok"]


def test_news_more_than_a_day_old_is_not_sent_and_that_is_written_down(tmp_path):
    store, fake = Store(tmp_path / "m.db"), Fake()
    sender = Sender(store, [fake])
    notice(store, 100)
    sender.send(100 + 25 * 3600)
    assert fake.got == []
    assert store.sends()[0]["error"] == "too old to send"


def test_one_broken_channel_does_not_stop_the_other(tmp_path):
    store, email, webhook = Store(tmp_path / "m.db"), Fake(), Fake("webhook")
    sender = Sender(store, [email, webhook])
    email.broken = True
    notice(store, 100)
    sender.send(110)
    assert webhook.got == ["opened"]


# -- in the monitor --


def test_the_monitor_sends_what_it_finds(tmp_path):
    now, up = [1_000_000.0], [1.0]
    store, fake = Store(tmp_path / "monitor.db"), Fake()
    monitor = Monitor(
        store,
        [lambda at: [Sample("gateway", at, up[0]), Sample("gateway_ready", at, 1.0)]],
        clock=lambda: now[0],
        sender=Sender(store, [fake]),
    )
    for value in (1.0, 1.0, 0.0, 0.0, 0.0):
        now[0] += 30
        up[0] = value
        monitor.tick()

    assert fake.got == ["opened"]
    assert any(c["rule"] == "channel:email" for c in store.snapshot()["conditions"])
    tiles = {t.title: t.word for t in health_tiles.read(str(tmp_path), now[0]).tiles}
    assert tiles["Email alerts"] == "Good"


def test_the_health_page_shows_when_nothing_can_be_sent(tmp_path):
    with httpx.Client() as client:
        monitor = build(settings_from_env({"MONITOR_STATE_DIR": str(tmp_path)}), client, {})
    monitor.probes = []
    assert any("Alerts sent" in i["name"] for i in monitor.tick()["not_measured"])


def test_a_wrong_channel_setting_is_an_alert(tmp_path):
    with httpx.Client() as client:
        settings = settings_from_env({"MONITOR_STATE_DIR": str(tmp_path)})
        monitor = build(settings, client, {"MONITOR_SMTP_HOST": "mail.example.test"})
    monitor.probes = []
    found = {c["rule"]: c for c in monitor.tick()["conditions"]}
    assert found["channel_settings"]["status"] == "firing"
    assert "MONITOR_SMTP_TO" in found["channel_settings"]["message"]


def test_a_test_alert_reports_each_channel(tmp_path, capsys):
    store, email, webhook = Store(tmp_path / "m.db"), Fake(), Fake("webhook")
    webhook.broken = True
    assert channels.send_test(store, [email, webhook], 100) == 1
    out = capsys.readouterr().out
    assert "email: sent" in out and "webhook: failed (ConnectionError)" in out
    assert "do-not-keep" not in out
    assert channels.send_test(store, [], 100) == 1
