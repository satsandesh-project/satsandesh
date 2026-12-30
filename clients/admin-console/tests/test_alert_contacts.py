"""Who is told: the contacts list, levels, quiet hours, and a test alert asked for
from the console."""

from __future__ import annotations

import smtplib
import sqlite3
from datetime import datetime

import pytest
from alerting import contacts
from alerting.actions import Actions
from alerting.channels import IST, EmailChannel, Sender, channels_from_env
from alerting.contacts import Contacts
from alerting.monitor import Monitor
from alerting.store import Store

EMAIL_ENV = {"MONITOR_SMTP_HOST": "mail.example.test", "MONITOR_SMTP_FROM": "a@example.test"}

NOTICE = {
    "id": 1,
    "at": 1_000_000.0,
    "kind": "opened",
    "level": 0,
    "rule": "gateway",
    "started": 999_940.0,
    "severity": "warning",
    "title": "The app's server",
    "message": "Something.",
    "advice": "Look.",
}


def night(hour: int, minute: int = 0) -> float:
    return datetime(2026, 12, 29, hour, minute, tzinfo=IST).timestamp()


def add(book: Contacts, name: str, **more) -> int:
    values = {"email": f"{name.lower()}@example.test", "phone": "", "level": 0}
    values |= {"quiet_from": "", "quiet_to": ""} | more
    return book.add(name=name, by="Admin", at=1, **values)


class Mail:
    sent: list = []

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, **kw):
        pass

    def send_message(self, message):
        self.sent.append(message["To"])


@pytest.fixture
def mail(monkeypatch):
    Mail.sent = []
    monkeypatch.setattr(smtplib, "SMTP", Mail)
    return Mail.sent


# -- the list --


def test_a_contact_is_added_and_removed_and_both_are_written_down(tmp_path):
    book = Contacts(tmp_path / "contacts.db")
    number = add(book, "Asha", phone="+00 00000 00000")
    assert [c["name"] for c in book.list()] == ["Asha"]
    assert book.remove(number, "Ravi", 2) and book.list() == []
    assert not book.remove(number, "Ravi", 3)
    assert [(e["what"], e["who"], e["by"]) for e in book.events()] == [
        ("added", "Asha", "Admin"),
        ("removed", "Asha", "Ravi"),
    ]
    db = sqlite3.connect(tmp_path / "contacts.db")
    for statement in ("UPDATE events SET who = 'x'", "DELETE FROM events"):
        with pytest.raises(sqlite3.DatabaseError):
            db.execute(statement)
    db.close()


@pytest.mark.parametrize(
    "wrong",
    [
        {"name": " "},
        {"name": "A\nBcc: x@example.test"},
        {"email": "not-an-address"},
        {"email": "a@example.test, b@example.test"},
        {"email": "a@example.test\nBcc: x@example.test"},
        {"phone": "call me"},
        {"email": "", "phone": ""},
        {"level": 3},
        {"quiet_from": "22:00"},
        {"quiet_from": "25:00", "quiet_to": "06:00"},
    ],
)
def test_a_contact_that_cannot_work_is_refused(tmp_path, wrong):
    values = {"name": "Asha", "email": "a@example.test", "phone": "", "level": 0}
    values |= {"quiet_from": "", "quiet_to": ""} | wrong
    with pytest.raises(ValueError):
        Contacts(tmp_path / "c.db").add(by="Admin", at=1, **values)


def test_the_list_is_bounded(tmp_path):
    book = Contacts(tmp_path / "c.db")
    for i in range(contacts.MAX_CONTACTS):
        add(book, f"p{i}")
    with pytest.raises(ValueError):
        add(book, "one-more")


# -- who is told --


def names(book, **notice):
    told, _ = contacts.recipients(book.list(), {**NOTICE, **notice}, night(12))
    return [c["name"] for c in told]


def test_a_higher_level_is_told_only_when_nobody_has_answered(tmp_path):
    book = Contacts(tmp_path / "c.db")
    add(book, "First")
    add(book, "Second", level=1)
    add(book, "Third", level=2)
    assert names(book) == ["First"]
    assert names(book, level=1) == ["First", "Second"]
    assert names(book, level=2) == ["First", "Second", "Third"]


@pytest.mark.parametrize(
    ("hour", "quiet"), [(21, False), (22, True), (2, True), (5, True), (6, False), (12, False)]
)
def test_quiet_hours_cross_midnight_in_india_time(hour, quiet):
    person = {"quiet_from": "22:00", "quiet_to": "06:00"}
    assert contacts.is_quiet(person, night(hour)) is quiet


def test_quiet_hours_hold_a_warning_but_never_something_serious(tmp_path):
    book = Contacts(tmp_path / "c.db")
    add(book, "Asha", quiet_from="22:00", quiet_to="06:00")
    told, quiet = contacts.recipients(book.list(), NOTICE, night(23))
    assert (told, len(quiet)) == ([], 1)
    told, quiet = contacts.recipients(book.list(), {**NOTICE, "severity": "critical"}, night(23))
    assert (len(told), quiet) == (1, [])


# -- email --


def channel(book, env=EMAIL_ENV, now=night(12)) -> EmailChannel:
    (email,), problems = channels_from_env(env, contacts=book, clock=lambda: now)
    assert not problems
    return email


def test_email_goes_to_the_fixed_addresses_and_to_the_contacts(tmp_path, mail):
    book = Contacts(tmp_path / "c.db")
    add(book, "Asha")
    add(book, "Ravi", email="", phone="+00 11111 11111")
    add(book, "Later", level=1)
    channel(book, EMAIL_ENV | {"MONITOR_SMTP_TO": "team@example.test"}).send(NOTICE)
    assert mail == ["team@example.test, asha@example.test"]


def test_with_contacts_the_fixed_list_is_not_needed_but_somebody_is(tmp_path, mail):
    book = Contacts(tmp_path / "c.db")
    email = channel(book)
    with pytest.raises(OSError, match="no one"):
        email.send(NOTICE)
    add(book, "Asha")
    email.send(NOTICE)
    assert mail == ["asha@example.test"]


def test_what_quiet_hours_held_back_is_written_down(tmp_path, mail):
    book, store = Contacts(tmp_path / "c.db"), Store(tmp_path / "m.db")
    add(book, "Asha", quiet_from="22:00", quiet_to="06:00")
    sender = Sender(store, [channel(book, now=night(23))])
    store.add_notice({**NOTICE, "at": night(23)})
    sender.send(night(23))
    (attempt,) = store.sends()
    assert mail == [] and attempt["ok"] and "quiet hours" in attempt["error"]


# -- a test alert asked for from the console --


class Fake:
    name, title = "webhook", "Webhook alerts"

    def __init__(self):
        self.got = []

    def send(self, notice):
        self.got.append(notice["title"])


def test_the_monitor_sends_the_test_the_console_asked_for_once(tmp_path):
    now = [1_000_000.0]
    store, fake = Store(tmp_path / "monitor.db"), Fake()
    actions = Actions(tmp_path / "actions.db")
    monitor = Monitor(
        store, [], clock=lambda: now[0], actions=actions, sender=Sender(store, [fake])
    )
    actions.request_test("Asha", now[0])
    actions.request_test("Asha", now[0] + 1)
    for _ in range(3):
        now[0] += 30
        monitor.tick()
    assert fake.got == ["Test alert"]


def test_an_old_request_is_not_carried_out_later(tmp_path):
    store, fake = Store(tmp_path / "monitor.db"), Fake()
    actions = Actions(tmp_path / "actions.db")
    actions.request_test("Asha", 1_000.0)
    Monitor(store, [], clock=lambda: 9_000.0, actions=actions, sender=Sender(store, [fake])).tick()
    assert fake.got == []


def test_a_test_request_is_not_mistaken_for_an_answer(tmp_path):
    actions = Actions(tmp_path / "actions.db")
    actions.request_test("Asha", 5)
    assert actions.read() == {}
    assert [(a["kind"], a["who"]) for a in actions.history()] == [("test", "Asha")]
