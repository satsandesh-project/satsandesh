"""The calendar's reminder push (app/events_reminder.py), against a real database and the real queue.

The push service is a stand-in, so nothing here reaches a phone. The kill test runs the real worker
step in a child process that dies half-way through a send; it is a process dying, not a container.
"""

import logging
import os
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from contracts.chat.events import IST
from sqlalchemy import select

from app import events_reminder, jobs
from app.db import events as store
from app.db.events import EventDelivery
from app.db.models import Circle, Job, Membership, PushSubscription
from app.db.models import User as DbUser
from app.db.repository import claim_next_job, complete_job, enqueue_job
from app.tokens import issue_token

from .conftest import TEST_DATABASE_URL

DAY = date(2030, 1, 14)
DUE = datetime(2030, 1, 13, 18, 0, tzinfo=IST)
CLOSES = datetime(2030, 1, 14, 0, 0, tzinfo=IST)
SENTENCE = "Tomorrow is Sankranti. Please join the prayer at six in the evening."


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    moment = {"now": DUE}
    monkeypatch.setattr(events_reminder, "_now", lambda: moment["now"])
    return moment


@pytest.fixture(autouse=True)
def pushes(monkeypatch):
    """Every send_push call. `retry`: the device keys it says to try again. `during`: called first."""
    state = {"sent": [], "retry": [], "during": None}

    def send(session, **kwargs):
        if state["during"]:
            state["during"](kwargs)
        state["sent"].append(kwargs)
        return list(state["retry"])

    monkeypatch.setattr(events_reminder, "send_push", send)
    return state


def _person(db, *, language="te", role="elder", subscribed=True, **fields) -> DbUser:
    user = DbUser(name="P", preferred_language=language, role=role, **fields)
    db.add(user)
    db.flush()
    if subscribed:
        db.add(
            PushSubscription(
                user_id=user.id, endpoint=f"https://push.example/{user.id}", p256dh="k", auth="a"
            )
        )
    db.commit()
    return user


@pytest.fixture
def admin(db_session):
    return _person(db_session, role="admin", language="en", subscribed=False)


def _event(db, admin, *, due=DUE, day=DAY, circle=None, status="published"):
    event = store.create_event(
        db,
        created_by=admin.id,
        date=day,
        start_time=time(18, 0),
        titles={"en": "Sankranti", "te": "సంక్రాంతి"},
        place=None,
        circle_id=None if circle is None else circle.id,
        reminder_text=SENTENCE,
        reminder_due_at=due,
    )
    store.texts(db, event.id)["te"].text = f"[te] {SENTENCE}"
    event.status = status
    event.published_at = due - timedelta(days=1) if status == "published" else None
    db.commit()
    return event


def _jobs(db, job_type) -> list[Job]:
    rows = db.scalars(select(Job).where(Job.job_type == job_type).order_by(Job.created_at, Job.id))
    return list(rows)


def _remind(db, event) -> None:
    """The reminder job, as the worker runs it: the handler, then its commit."""
    events_reminder.handle_event_reminder(db, {"event_id": str(event.id)})
    db.commit()


def _drain(db) -> list[str]:
    """Run every job the queue will hand out now, in its own order. Returns the job types."""
    ran = []
    while (job := claim_next_job(db, worker_id="test")) is not None:
        db.commit()
        ran.append(job.job_type)
        jobs._HANDLERS[job.job_type](db, job.payload)
        complete_job(db, job.id, worker_id="test")
        db.commit()
    return ran


def _deliveries(db, event) -> dict:
    db.expire_all()
    rows = db.scalars(select(EventDelivery).where(EventDelivery.event_id == event.id))
    return {row.user_id: row.status for row in rows}


def _got(pushes) -> list:
    return [kwargs["user_id"] for kwargs in pushes["sent"]]


# --- publishing makes the job ---------------------------------------------------------------------


def test_publishing_queues_one_reminder_for_its_time_and_again_after_a_change(
    client, db_session, admin, monkeypatch
):
    headers = {"Authorization": f"Bearer {issue_token(str(admin.id))}"}
    event = _event(db_session, admin, status="draft")
    url = f"/events/{event.id}"
    publish = lambda: client.post(
        url + "/publish", json={"accept_missing_audio": True}, headers=headers
    )

    assert publish().status_code == 200
    assert publish().status_code == 200
    (job,) = _jobs(db_session, "event_reminder")
    assert job.payload == {"event_id": str(event.id)}
    assert job.next_attempt_at == DUE

    later = (DUE + timedelta(hours=1)).isoformat()
    assert client.patch(url, json={"reminder_due_at": later}, headers=headers).status_code == 200
    assert publish().status_code == 200
    assert [j.next_attempt_at for j in _jobs(db_session, "event_reminder")] == [
        DUE,
        DUE + timedelta(hours=1),
    ]


# --- the job trusts the event as it is now --------------------------------------------------------


@pytest.mark.parametrize("what", ["draft", "cancelled", "reminded", "moved later", "deleted"])
def test_nothing_is_sent_for_an_event_that_has_changed(db_session, admin, pushes, what):
    _person(db_session)
    event = _event(db_session, admin)
    if what == "draft" or what == "cancelled":
        event.status = what
    elif what == "reminded":
        event.reminded_at = DUE - timedelta(minutes=5)
    elif what == "moved later":
        event.reminder_due_at = DUE + timedelta(minutes=1)
    else:
        db_session.delete(event)
    db_session.commit()

    _remind(db_session, event)

    assert _jobs(db_session, "event_reminder_batch") == []
    assert db_session.scalars(select(EventDelivery)).all() == []
    assert pushes["sent"] == []


# --- the sending window ---------------------------------------------------------------------------


@pytest.mark.parametrize("now", [DUE, CLOSES - timedelta(minutes=1)])
def test_it_is_sent_from_its_time_to_the_midnight_that_ends_that_day(
    db_session, admin, pushes, clock, now
):
    elder = _person(db_session)
    event = _event(db_session, admin)
    clock["now"] = now

    _remind(db_session, event)
    _drain(db_session)

    assert _got(pushes) == [elder.id]
    assert store.get_event(db_session, event.id).reminded_at == now


def test_a_gateway_that_comes_back_the_next_morning_sends_nothing_and_says_so(
    db_session, admin, pushes, clock, caplog
):
    _person(db_session)
    event = _event(db_session, admin)
    clock["now"] = CLOSES

    with caplog.at_level(logging.WARNING, logger="app.events_reminder"):
        _remind(db_session, event)
    _drain(db_session)

    assert pushes["sent"] == []
    assert store.get_event(db_session, event.id).reminded_at is None, "that is what missed means"
    assert str(event.id) in caplog.text


def test_a_window_that_closes_between_batches_stops_the_rest(
    db_session, admin, pushes, clock, monkeypatch
):
    monkeypatch.setattr(events_reminder, "BATCH_SIZE", 2)
    for _ in range(3):
        _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)
    pushes["during"] = lambda kwargs: clock.update(now=CLOSES) if len(pushes["sent"]) == 1 else None

    _drain(db_session)

    assert len(pushes["sent"]) == 2
    assert sorted(_deliveries(db_session, event).values()) == ["delivered", "delivered", "skipped"]


# --- who ------------------------------------------------------------------------------------------


def test_everyone_with_a_subscription_is_reminded(db_session, admin, pushes):
    subscribed = {_person(db_session).id for _ in range(3)}
    _person(db_session, subscribed=False)
    event = _event(db_session, admin)

    _remind(db_session, event)
    _drain(db_session)

    assert set(_got(pushes)) == subscribed and len(pushes["sent"]) == 3


def test_a_circles_reminder_goes_to_who_is_in_the_circle_when_it_is_sent(db_session, admin, pushes):
    stays, left, joined, _outsider = (_person(db_session) for _ in range(4))
    circle = Circle(name="Temple", created_by=admin.id)
    db_session.add(circle)
    db_session.flush()
    for user in (stays, left):
        db_session.add(Membership(circle_id=circle.id, user_id=user.id, role="member"))
    db_session.commit()
    event = _event(db_session, admin, circle=circle)  # published while `left` was a member
    db_session.delete(db_session.get(Membership, (circle.id, left.id)))
    db_session.add(Membership(circle_id=circle.id, user_id=joined.id, role="member"))
    db_session.commit()

    _remind(db_session, event)
    _drain(db_session)

    assert set(_got(pushes)) == {stays.id, joined.id}


def test_someone_who_leaves_the_circle_during_the_send_is_skipped(
    db_session, admin, pushes, monkeypatch
):
    monkeypatch.setattr(events_reminder, "BATCH_SIZE", 1)
    members = [_person(db_session) for _ in range(2)]
    circle = Circle(name="Temple", created_by=admin.id)
    db_session.add(circle)
    db_session.flush()
    for user in members:
        db_session.add(Membership(circle_id=circle.id, user_id=user.id, role="member"))
    db_session.commit()
    event = _event(db_session, admin, circle=circle)
    _remind(db_session, event)

    def leave(kwargs):
        other = next(u for u in members if u.id != kwargs["user_id"])
        db_session.delete(db_session.get(Membership, (circle.id, other.id)))
        db_session.commit()

    pushes["during"] = leave
    _drain(db_session)

    assert len(pushes["sent"]) == 1
    assert sorted(_deliveries(db_session, event).values()) == ["delivered", "skipped"]


def test_quiet_hours_a_person_chose_silence_it_and_the_default_window_does_not(
    db_session, admin, pushes, clock
):
    due = datetime(2030, 1, 13, 21, 0, tzinfo=IST)  # inside the app's default 20:00-07:00
    zone = "Asia/Kolkata"
    chose = _person(
        db_session,
        timezone=zone,
        quiet_hours_start=time(20, 30),
        quiet_hours_end=time(22, 0),
    )
    never_chose = _person(db_session, timezone=zone)
    event = _event(db_session, admin, due=due)
    clock["now"] = due

    _remind(db_session, event)
    _drain(db_session)

    assert _got(pushes) == [never_chose.id]
    assert _deliveries(db_session, event)[chose.id] == "skipped"


# --- once -----------------------------------------------------------------------------------------


def test_the_rows_and_reminded_at_are_saved_together_before_anything_is_sent(
    db_session, admin, pushes
):
    for _ in range(3):
        _person(db_session)
    event = _event(db_session, admin)

    events_reminder.handle_event_reminder(db_session, {"event_id": str(event.id)})
    db_session.rollback()  # the process died before the worker's commit
    assert store.get_event(db_session, event.id).reminded_at is None
    assert _deliveries(db_session, event) == {}

    _remind(db_session, event)
    assert store.get_event(db_session, event.id).reminded_at == DUE
    assert list(_deliveries(db_session, event).values()) == ["pending"] * 3
    assert pushes["sent"] == []


def test_each_person_is_marked_and_committed_before_their_push(db_session, admin, pushes, engine):
    for _ in range(2):
        _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)
    seen: list[str] = []

    def look(kwargs):
        with engine.connect() as other:  # what another connection can see: only committed rows
            seen.append(
                other.execute(
                    select(EventDelivery.status).where(EventDelivery.user_id == kwargs["user_id"])
                ).scalar_one()
            )

    pushes["during"] = look
    _drain(db_session)

    assert seen == ["delivered", "delivered"]


def test_running_the_jobs_again_sends_nothing_more(db_session, admin, pushes):
    _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)
    _drain(db_session)

    _remind(db_session, event)
    events_reminder.handle_event_batch(db_session, {"event_id": str(event.id)})
    db_session.commit()

    assert len(pushes["sent"]) == 1


def test_one_person_whose_push_blows_up_does_not_stop_the_others(db_session, admin, pushes):
    for _ in range(3):
        _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)

    def blow_up(kwargs):
        if not pushes["sent"] and not pushes.get("blown"):
            pushes["blown"] = True
            raise RuntimeError("push exploded")

    pushes["during"] = blow_up
    _drain(db_session)

    assert len(pushes["sent"]) == 2
    assert list(_deliveries(db_session, event).values()) == ["delivered"] * 3


def test_cancelling_during_a_send_stops_the_rest(db_session, admin, pushes, monkeypatch):
    monkeypatch.setattr(events_reminder, "BATCH_SIZE", 2)
    for _ in range(4):
        _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)

    def cancel(kwargs):
        if len(pushes["sent"]) == 0:
            store.cancel(db_session, store.get_event(db_session, event.id))
            db_session.commit()

    pushes["during"] = cancel
    _drain(db_session)

    assert len(pushes["sent"]) == 1
    assert sorted(_deliveries(db_session, event).values()) == ["delivered"] + ["skipped"] * 3


# --- batches --------------------------------------------------------------------------------------


def test_sixty_people_are_three_jobs_of_at_most_25(db_session, admin, pushes):
    assert events_reminder.BATCH_SIZE == 25
    for _ in range(60):
        _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)

    assert _drain(db_session) == ["event_reminder_batch"] * 3
    assert len(pushes["sent"]) == 60 and len(set(_got(pushes))) == 60


def test_a_message_queued_during_a_send_runs_before_the_next_batch(
    db_session, admin, pushes, monkeypatch
):
    monkeypatch.setattr(events_reminder, "BATCH_SIZE", 2)
    for _ in range(5):
        _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)

    def a_voice_message_arrives(kwargs):
        if len(pushes["sent"]) == 0:
            enqueue_job(db_session, job_type="noop", payload={})
            db_session.commit()

    pushes["during"] = a_voice_message_arrives

    assert _drain(db_session) == [
        "event_reminder_batch",
        "noop",
        "event_reminder_batch",
        "event_reminder_batch",
    ]


# --- what is pushed -------------------------------------------------------------------------------


def test_the_push_is_in_the_persons_language_and_lives_until_the_window_closes(
    db_session, admin, pushes, clock
):
    telugu = _person(db_session, language="te-IN")
    hindi = _person(db_session, language="hi")  # no Hindi title, no Hindi words
    event = _event(db_session, admin)
    clock["now"] = DUE + timedelta(minutes=30)

    _remind(db_session, event)
    _drain(db_session)

    sent = {kwargs.pop("user_id"): kwargs for kwargs in pushes["sent"]}
    link = {"url": f"/calendar/{event.id}"}
    ttl = int(timedelta(hours=5, minutes=30).total_seconds())
    assert sent[telugu.id] == {
        "title": "సంక్రాంతి",
        "body": f"[te] {SENTENCE}",
        "data": link,
        "ttl": ttl,
    }
    assert sent[hindi.id] == {"title": "Sankranti", "body": SENTENCE, "data": link, "ttl": ttl}


# --- retries --------------------------------------------------------------------------------------


def test_a_device_worth_trying_again_is_tried_a_few_times_then_left(
    db_session, admin, pushes, clock
):
    elder = _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)
    pushes["retry"] = ["device-1"]
    _drain(db_session)

    delays = []
    done = 0
    while len(waiting := _jobs(db_session, "event_push_retry")) > done:
        job = waiting[done]
        delays.append((job.next_attempt_at - clock["now"]).total_seconds())
        clock["now"] = job.next_attempt_at.astimezone(IST)
        events_reminder.handle_event_push_retry(db_session, job.payload)
        db_session.commit()
        done += 1

    assert delays == [60, 300, 900]
    assert [kwargs.get("only") for kwargs in pushes["sent"]] == [None] + [{"device-1"}] * 3
    assert all(kwargs["user_id"] == elder.id for kwargs in pushes["sent"])


def test_a_retry_job_run_again_after_its_worker_died_does_not_send_again(db_session, admin, pushes):
    _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)
    pushes["retry"] = ["device-1"]
    _drain(db_session)
    (job,) = _jobs(db_session, "event_push_retry")

    events_reminder.handle_event_push_retry(db_session, job.payload)
    db_session.rollback()  # died after the push, before the job was saved as done
    events_reminder.handle_event_push_retry(db_session, job.payload)
    db_session.commit()

    assert len(pushes["sent"]) == 2, "the first send and one retry"


def test_no_retry_is_made_for_after_the_window(db_session, admin, pushes, clock):
    _person(db_session)
    event = _event(db_session, admin)
    clock["now"] = CLOSES - timedelta(seconds=30)
    _remind(db_session, event)
    pushes["retry"] = ["device-1"]

    _drain(db_session)

    assert _jobs(db_session, "event_push_retry") == []


@pytest.mark.parametrize("what", ["cancelled", "window closed"])
def test_a_retry_that_has_become_pointless_sends_nothing(db_session, admin, pushes, clock, what):
    _person(db_session)
    event = _event(db_session, admin)
    _remind(db_session, event)
    pushes["retry"] = ["device-1"]
    _drain(db_session)
    (job,) = _jobs(db_session, "event_push_retry")
    if what == "cancelled":
        store.get_event(db_session, event.id).status = "cancelled"
        db_session.commit()
    else:
        clock["now"] = CLOSES

    events_reminder.handle_event_push_retry(db_session, job.payload)

    assert len(pushes["sent"]) == 1


# --- a real worker, killed ------------------------------------------------------------------------

_CHILD = """
import os, sys
from datetime import datetime
import app.main  # registers the job handlers, as the gateway does
from app import events_reminder, jobs

now, log, die_at = datetime.fromisoformat(sys.argv[1]), sys.argv[2], int(sys.argv[3])
events_reminder._now = lambda: now
calls = []


def send(session, *, user_id, **kwargs):
    calls.append(user_id)
    if len(calls) == die_at:
        os._exit(137)  # the process dies inside this push: nobody knows if it left
    with open(log, "a") as handle:
        handle.write(f"{user_id}\\n")
    return []


events_reminder.send_push = send
while jobs._run_one_claimed_job(this_worker_id=f"child-{os.getpid()}"):
    pass
"""


def _worker(log: Path, die_at: int = 0) -> subprocess.CompletedProcess:
    repo_root = Path(__file__).resolve().parents[3]
    env = {
        **os.environ,
        "DATABASE_URL": TEST_DATABASE_URL,
        "PYTHONPATH": os.pathsep.join([str(repo_root), os.getcwd()]),
    }
    return subprocess.run(
        [sys.executable, "-c", _CHILD, DUE.astimezone(UTC).isoformat(), str(log), str(die_at)],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )


def test_a_worker_killed_half_way_through_a_send_never_sends_anyone_two(
    db_session, admin, tmp_path
):
    people = {str(_person(db_session).id) for _ in range(6)}
    event = _event(db_session, admin)
    _remind(db_session, event)
    log = tmp_path / "sent.log"

    killed = _worker(log, die_at=3)
    assert killed.returncode == 137, (killed.stdout, killed.stderr[-800:])
    assert len(log.read_text().split()) == 2
    (job,) = _jobs(db_session, "event_reminder_batch")
    db_session.refresh(job)
    assert job.status == "running", "the dead worker still holds it"
    job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    finished = _worker(log)

    assert finished.returncode == 0, finished.stderr[-800:]
    sent = log.read_text().split()
    assert len(sent) == len(set(sent)) == 5, "nobody twice"
    assert len(people - set(sent)) == 1, "the one in flight when it died is lost, and only that one"
    assert set(_deliveries(db_session, event).values()) == {"delivered"}
