"""Thought for the Day to 300 people at their chosen hours.

The real publish code, job queue, worker step and push library; a fake push service and a fake
render service on 127.0.0.1; a moved clock, so a day of hours runs in a minute. Ground truth is
what the fake push service received.

    PYTHONPATH=../.. python -m tools.load.thought_delivery [scenario ...]

Scenarios: healthy, flaky_push, hanging_push, render_down, worker_dies.
Each empties the database first: point DATABASE_URL at a throwaway one.
"""

from __future__ import annotations

import os
import random
import sys
import threading
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from zoneinfo import ZoneInfo

from tools.load.harness import FakeServer, keypair, prepare_env, summary

PEOPLE = int(os.environ.get("LOAD_PEOPLE", "300"))
ZONES = ["Asia/Kolkata", "America/New_York", "Europe/London", "Australia/Sydney", "Asia/Dubai"]
HOURS = [5, 6, 7, 8, 9]

push = FakeServer()


def render_reply(body: dict) -> dict:
    return {
        "results": [
            {
                "language": lang,
                "text": f"[{lang}] {body['pivot_text']}",
                "audio": {"uri": "mock:none", "format": "ogg_opus"},
                "model_version_translate": "fake",
                "model_version_tts": "fake",
                "duration_ms": 1.0,
                "degraded": {"active": True, "reason": "tts_skipped"},
            }
            for lang in body["target_languages"]
        ]
    }


render = FakeServer(render_reply)
prepare_env(AI_RENDER_URL=render.url, AI_RENDER_TIMEOUT_S=os.environ.get("RENDER_TIMEOUT", "2"))

from sqlalchemy import func, select, text

import app.main  # noqa: F401  -- registers the job handlers, as the running gateway does
from app import jobs, thoughts
from app.db import repository
from app.db.base import Base, SessionLocal
from app.db.models import Job, PushSubscription, Thought, ThoughtDelivery, User


# --- a clock that can be moved ----------------------------------------------------------------
class Clock(datetime):
    offset = timedelta()

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + cls.offset


repository.datetime = Clock  # when a queued job becomes due
thoughts._now = lambda: Clock.now(UTC)


def set_clock(moment: datetime) -> None:
    Clock.offset = moment - datetime.now(UTC)


# --- the world --------------------------------------------------------------------------------
def fresh_world(day: date):
    """Everyone subscribed to push, spread over zones, hours and languages."""
    push.reset()
    render.reset()
    with SessionLocal() as db:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        db.execute(text("SET LOCAL app.allow_audit_purge = 'on'"))
        db.execute(text(f"TRUNCATE {tables} CASCADE"))
        admin = User(name="Admin", preferred_language="en", role="admin")
        db.add(admin)
        db.flush()
        rng = random.Random(1)
        users = []
        for i in range(PEOPLE):
            user = User(
                name=f"Elder {i}",
                preferred_language=["te", "hi", "en"][i % 3],
                timezone=rng.choice(ZONES),
                thought_delivery_hour=rng.choice(HOURS),
            )
            db.add(user)
            users.append(user)
        db.flush()
        for user in users:
            _, p256dh = keypair()
            db.add(
                PushSubscription(
                    user_id=user.id,
                    endpoint=f"{push.url}/push/{user.id}",
                    p256dh=p256dh,
                    auth="AAAAAAAAAAAAAAAAAAAAAA",
                )
            )
        thought = Thought(
            date=day,
            text="Be kind today.",
            source_language="en",
            status="draft",
            created_by=admin.id,
        )
        db.add(thought)
        db.commit()
        return admin.id, thought.id


def publish(admin_id, thought_id) -> float:
    with SessionLocal() as db:
        admin = db.get(User, admin_id)
        started = time.perf_counter()
        thoughts.publish_thought(str(thought_id), admin, db)
        return time.perf_counter() - started


def expected_due(day: date) -> dict[uuid.UUID, datetime]:
    """Worked out here, independently of the gateway: the chosen hour in their own zone."""
    with SessionLocal() as db:
        rows = db.execute(
            select(User.id, User.timezone, User.thought_delivery_hour).where(User.role != "admin")
        ).all()
    return {
        uid: datetime.combine(day, clock_time(hour), ZoneInfo(zone)).astimezone(UTC)
        for uid, zone, hour in rows
    }


# --- the worker -------------------------------------------------------------------------------
class Worker:
    """The gateway's single worker: one job at a time, in a thread so a stall can be seen."""

    def __init__(self) -> None:
        self.durations: list[float] = []
        self.last_progress = time.monotonic()

    def drain(self, stall_after: float = 20.0, deadline: float = 240.0) -> str:
        """Run every job that is due. Returns "ok", "stalled" or "timeout"."""
        done = threading.Event()

        def run():
            while True:
                started = time.perf_counter()
                if not jobs._run_one_claimed_job(this_worker_id="load"):
                    break
                self.durations.append(time.perf_counter() - started)
                self.last_progress = time.monotonic()
            done.set()

        self.last_progress = time.monotonic()
        threading.Thread(target=run, daemon=True).start()
        limit = time.monotonic() + deadline
        while not done.wait(0.2):
            if time.monotonic() - self.last_progress > stall_after:
                return "stalled"
            if time.monotonic() > limit:
                return "timeout"
        return "ok"


def run_day(day: date, *, stall_after: float = 20.0) -> tuple[Worker, str, list[str]]:
    """Move the clock to each moment something is due, and drain."""
    worker = Worker()
    early: list[str] = []
    for moment in sorted(set(expected_due(day).values())):
        set_clock(moment + timedelta(seconds=1))
        outcome = worker.drain(stall_after=stall_after)
        if outcome != "ok":
            return worker, outcome, early
    set_clock(moment + timedelta(hours=1))
    return worker, worker.drain(stall_after=stall_after), early


def report(name: str, day: date, worker: Worker, outcome: str, publish_s: float) -> dict:
    with SessionLocal() as db:
        statuses = dict(
            db.execute(
                select(ThoughtDelivery.status, func.count()).group_by(ThoughtDelivery.status)
            ).all()
        )
        wrong_time = 0
        truth = expected_due(day)
        for user_id, delivered_at, status in db.execute(
            select(ThoughtDelivery.user_id, ThoughtDelivery.delivered_at, ThoughtDelivery.status)
        ):
            if status == "delivered" and delivered_at < truth[user_id]:
                wrong_time += 1
        dead = db.scalar(select(func.count()).select_from(Job).where(Job.status == "dead"))
    got = push.accepted
    twice = sum(1 for n in got.values() if n > 1)
    never = PEOPLE - len(got)
    print(f"== {name}: worker {outcome}")
    print(f"   publish to {PEOPLE}: {publish_s * 1000:.0f}ms; job step {summary(worker.durations)}")
    print(f"   deliveries {statuses}; dead jobs {dead}; early {wrong_time}")
    print(
        f"   push service: {push.requests} requests {dict(push.statuses)}; "
        f"people reached {len(got)}/{PEOPLE}, never {never} ({never / PEOPLE:.1%}), twice {twice}"
    )
    print(f"   render calls {render.requests} {dict(render.statuses)}")
    return {"never": never, "twice": twice, "early": wrong_time, "outcome": outcome}


# --- the scenarios ----------------------------------------------------------------------------
DAY = date(2027, 3, 10)


def scenario(name: str) -> dict:
    set_clock(datetime.combine(DAY - timedelta(days=1), clock_time(12), UTC))
    admin_id, thought_id = fresh_world(DAY)
    render.latency = 0.05
    push.latency = 0.02
    if name == "render_down":
        render.fail = {503: 1.0}
    if name == "render_hangs":
        render.hang = {"/v1/render"}
    publish_s = publish(admin_id, thought_id)
    if publish(admin_id, thought_id) and name == "healthy":
        pass  # publishing twice must change nothing: the counts below would show it
    started = time.monotonic()
    if not name.startswith("render"):
        Worker().drain()  # the render job, made when the thought was saved or published
        with SessionLocal() as db:
            thoughts.render_missing(db, thought_id)
    render_before = render.requests
    if name == "flaky_push":
        push.fail = {503: 0.10, 429: 0.05}
    if name == "hanging_push":
        with SessionLocal() as db:
            first = db.scalar(
                select(ThoughtDelivery.user_id).order_by(ThoughtDelivery.due_at).limit(1)
            )
        push.hang = {str(first)}
    if name == "worker_dies":
        worker = Worker()
        moment = min(expected_due(DAY).values())
        set_clock(moment + timedelta(seconds=1))
        for _ in range(5):
            jobs._run_one_claimed_job(this_worker_id="doomed")
        with SessionLocal() as db:  # a job claimed and never finished: the process was killed
            claimed = repository.claim_next_job(db, worker_id="doomed", lease_seconds=300)
            db.commit()
            print(f"   worker killed holding a {claimed.job_type if claimed else None} job")
        set_clock(moment + timedelta(seconds=400))  # past its lease
    worker, outcome, _ = run_day(DAY, stall_after=15.0 if name == "hanging_push" else 30.0)
    result = report(name, DAY, worker, outcome, publish_s)
    result["render_calls_during_delivery"] = render.requests - render_before
    print(f"   wall {time.monotonic() - started:.0f}s")
    if name == "hanging_push":
        push.release()
        time.sleep(1)
    return result


if __name__ == "__main__":
    for chosen in sys.argv[1:] or ["healthy"]:
        scenario(chosen)
