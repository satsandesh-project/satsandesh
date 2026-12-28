"""Is the health dashboard right under load? A workload whose every figure is known from how it
was made, read back through GET /admin/metrics, idle and while more is being written.

    PYTHONPATH=../.. python -m tools.load.dashboard       (empty, migrated DATABASE_URL)
"""

from __future__ import annotations

import math
import os
import random
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from tools.load.harness import FakeServer, prepare_env, summary

MESSAGES = int(os.environ.get("LOAD_MESSAGES", "20000"))
ai = FakeServer()
prepare_env(AI_SERVICE_URL=ai.url, PIPELINE_ENABLED="true")

from fastapi.testclient import TestClient

from app.db.base import SessionLocal
from app.db.models import Circle, Job, Message, ModerationEvent, User
from app.main import app
from app.tokens import issue_token

rng = random.Random(3)


class Truth:
    """Worked out while the rows are made, never read back from the database."""

    def __init__(self) -> None:
        self.latencies: list[float] = []  # first non-moderator verdict in the last 24 h
        self.allowed = 0
        self.held_now: list[datetime] = []  # when each still-held message was held
        self.reviewed = 0
        self.released = 0
        self.queue = 0
        self.dead = 0
        self.dead_old_job = 0  # died today but queued more than 24 h ago


def add_messages(db, people, circle_id, moderator_id, truth: Truth, count: int, now: datetime):
    events = []
    for _ in range(count):
        roll = rng.random()
        recent = rng.random() < 0.8
        age = timedelta(
            minutes=rng.uniform(1, 23 * 60) if recent else rng.uniform(26 * 60, 600 * 60)
        )
        made = now - age
        wait = rng.uniform(0.5, 120)
        ruled = made + timedelta(seconds=wait)
        action = "ALLOW" if roll < 0.90 else "HOLD" if roll < 0.97 else "BLOCK"
        status = {"ALLOW": "delivered", "HOLD": "held", "BLOCK": "blocked"}[action]
        review = action == "HOLD" and rng.random() < 0.5
        release = review and rng.random() < 0.4
        if review:
            status = "delivered" if release else "blocked"
        message = Message(
            id=uuid.uuid4(),
            client_msg_id=uuid.uuid4(),
            author_id=rng.choice(people),
            target_type="circle",
            target_circle_id=circle_id,
            conversation_id=circle_id,
            kind="text",
            text="x",
            status=status,
            created_at=made,
        )
        db.add(message)
        events.append(
            ModerationEvent(
                message_id=message.id,
                actor_kind="classifier",
                action=action,
                label="A_DEVOTIONAL",
                confidence=0.9,
                created_at=ruled,
                rationale="load",
                policy_version="load",
            )
        )
        if recent:
            truth.latencies.append(wait)
            truth.allowed += action == "ALLOW"
        if review:
            db.add(
                ModerationEvent(
                    message_id=message.id,
                    actor_kind="moderator",
                    actor_id=moderator_id,
                    action="ALLOW" if release else "BLOCK",
                    label="A_DEVOTIONAL",
                    created_at=ruled + timedelta(seconds=5),
                    rationale="load",
                    policy_version="load",
                )
            )
            truth.reviewed += 1
            truth.released += release
        elif action == "HOLD":
            truth.held_now.append(ruled)
    db.flush()  # the messages first: the events point at them
    db.add_all(events)


def add_jobs(db, truth: Truth, now: datetime) -> None:
    def job(status, *, created=timedelta(minutes=5), due=timedelta(minutes=-1)):
        db.add(
            Job(
                job_type="noop",
                payload={},
                status=status,
                created_at=now - created,
                next_attempt_at=now + due,
            )
        )

    for _ in range(12):
        job("queued")
    for _ in range(4):
        job("running")
    for _ in range(50):
        job("queued", due=timedelta(hours=5))  # scheduled for later: not waiting
    for _ in range(100):
        job("done")
    for _ in range(3):
        job("dead")
    for _ in range(2):
        job("dead", created=timedelta(hours=40))
    truth.queue, truth.dead, truth.dead_old_job = 16, 3, 2


def compare(metrics: dict, truth: Truth, now: datetime) -> list[str]:
    ordered = sorted(truth.latencies)
    want = {
        "p90_latency_seconds": (round(ordered[math.ceil(0.9 * len(ordered)) - 1], 1), len(ordered)),
        "auto_allow_percent": (round(100 * truth.allowed / len(ordered), 1), len(ordered)),
        "false_hold_percent": (round(100 * truth.released / truth.reviewed, 1), truth.reviewed),
        "queue_depth": (truth.queue, None),
        "failed_jobs": (truth.dead, None),
        "oldest_hold_seconds": (
            round((now - min(truth.held_now)).total_seconds()),
            len(truth.held_now),
        ),
        "moderation_enabled": (1, None),
    }
    wrong = []
    for key, (value, sample) in want.items():
        got = metrics[key]
        slack = 120 if key == "oldest_hold_seconds" else 0.05
        if abs(got["value"] - value) > slack or (sample is not None and got["sample"] != sample):
            wrong.append(f"{key}: shows {got['value']}/{got['sample']}, truth {value}/{sample}")
    return wrong


def main() -> None:
    now = datetime.now(UTC)
    truth = Truth()
    with SessionLocal() as db:
        admin = User(name="Admin", preferred_language="en", role="admin")
        people = [User(name=f"E{i}", preferred_language="te") for i in range(50)]
        db.add_all([admin, *people])
        db.flush()
        circle = Circle(name="Load", kind="group", created_by=admin.id)
        db.add(circle)
        db.commit()
        ids, admin_id, circle_id = [p.id for p in people], admin.id, circle.id
        began = time.monotonic()
        for _ in range(MESSAGES // 2000):
            add_messages(db, ids, circle_id, admin_id, truth, 2000, now)
            db.commit()
        add_jobs(db, truth, now)
        db.commit()
    print(f"== {MESSAGES} messages made in {time.monotonic() - began:.0f}s")
    client = TestClient(app)
    head = {"Authorization": f"Bearer {issue_token(str(admin_id))}"}

    def read(times: list[float], errors: list[str]) -> dict:
        began = time.perf_counter()
        response = client.get("/admin/metrics", headers=head)
        times.append(time.perf_counter() - began)
        if response.status_code != 200:
            errors.append(str(response.status_code))
            return {}
        return {m["key"]: m for m in response.json()["metrics"]}

    times: list[float] = []
    errors: list[str] = []
    for _ in range(20):
        metrics = read(times, errors)
    wrong = compare(metrics, truth, datetime.now(UTC))
    print(f"   idle: GET /admin/metrics {summary(times)}; errors {len(errors)}")
    print(f"   figures wrong: {wrong or 'none'}")
    ready = metrics["ai_readiness"]
    print(f"   ai_readiness {ready['value']}/{ready['sample']} {ready['status']}")

    # while writing: every read must be a count the database really passed through
    stop = threading.Event()
    before = len(truth.latencies)

    def write():
        with SessionLocal() as db:
            while not stop.is_set():
                add_messages(db, ids, circle_id, admin_id, truth, 100, now)
                db.commit()

    writer = threading.Thread(target=write)
    writer.start()
    times, samples = [], []
    for _ in range(30):
        samples.append(read(times, errors)["auto_allow_percent"]["sample"])
    stop.set()
    writer.join()
    backwards = sum(1 for a, b in pairwise(samples) if b < a)
    outside = sum(1 for s in samples if not before <= s <= len(truth.latencies))
    wrong = compare(read(times, errors), truth, datetime.now(UTC))
    print(f"   while writing: {summary(times)}; errors {len(errors)}")
    print(
        f"   sample went {samples[0]} -> {samples[-1]}; backwards {backwards}; impossible {outside}"
    )
    print(f"   figures wrong after writing stopped: {wrong or 'none'}")
    print(
        f"   jobs that died today but were queued over 24 h ago, not counted: {truth.dead_old_job}"
    )

    ai.fail = {}
    ai._server.shutdown()
    ai._server.server_close()
    times = []
    down = read(times, errors)["ai_readiness"]
    print(
        f"   AI services stopped: ai_readiness {down['value']}/{down['sample']} "
        f"{down['status']} in {times[0]:.1f}s"
    )


if __name__ == "__main__":
    main()
