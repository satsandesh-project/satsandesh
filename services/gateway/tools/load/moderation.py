"""Moderation throughput through a real gateway process: held/allowed flow, exemplars switched on
and off under a backlog, and a failing classifier. The AI services are fakes on 127.0.0.1 with a
set latency, so the figures are the gateway's own cost, not a model's.

    PYTHONPATH=../.. python -m tools.load.moderation      (empty, migrated DATABASE_URL)
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
import uuid

from tools.load.harness import FakeServer, prepare_env, summary

MODERATION_S = float(os.environ.get("LOAD_MODERATION_S", "0.05"))
ALLOWED, HELD, BLOCKED = "Satsang is at six {n}", "Krishna is the only way", "BLOCKME {n}"


def ai_reply(body: dict) -> dict:
    if "target_languages" in body:
        return {
            "results": [
                {
                    "language": lang,
                    "text": f"[{lang}] {body['pivot_text']}",
                    "audio": {"uri": "mock:none", "format": "ogg_opus"},
                    "model_version_translate": "f",
                    "model_version_tts": "f",
                    "duration_ms": 1.0,
                    "degraded": {"active": True, "reason": "tts_skipped"},
                }
                for lang in body["target_languages"]
            ]
        }
    if "source_language" in body:
        return {
            "pivot_text": body["text"],
            "source_language": body["source_language"],
            "model_version": "f",
            "duration_ms": 1.0,
        }
    time.sleep(MODERATION_S)
    text = body["text"]
    action = "HOLD" if text == HELD else "BLOCK" if text.startswith("BLOCKME") else "ALLOW"
    return {
        "label": "E_HARMFUL" if action == "BLOCK" else "A_DEVOTIONAL",
        "confidence": 0.9,
        "action": action,
        "rationale": "fake",
        "policy_version": "f",
        "model_version": "f",
    }


ai = FakeServer(ai_reply)
prepare_env(
    AI_SERVICE_URL=ai.url,
    PIPELINE_ENABLED="true",
    UNDO_WINDOW_SECONDS="0",
    AI_MODERATION_TIMEOUT_S="5",
)

import httpx
from sqlalchemy import func, select

from app.db.base import SessionLocal
from app.db.models import Circle, Job, Membership, Message, ModerationEvent, User
from app.tokens import issue_token


def world():
    with SessionLocal() as db:
        admin = User(name="Mod", preferred_language="en", role="admin")
        people = [
            User(name=f"E{i}", preferred_language=["te", "hi", "en"][i % 3]) for i in range(30)
        ]
        db.add_all([admin, *people])
        db.flush()
        circle = Circle(name="Load", kind="group", created_by=admin.id)
        db.add(circle)
        db.flush()
        db.add_all(Membership(circle_id=circle.id, user_id=u.id) for u in [admin, *people])
        db.commit()
        return admin.id, [p.id for p in people], circle.id


def bearer(user_id) -> dict:
    return {"Authorization": f"Bearer {issue_token(str(user_id))}"}


def start_gateway() -> tuple[subprocess.Popen, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = open(os.path.join(os.environ["MEDIA_STORAGE_ROOT"], "gateway.log"), "w")  # noqa: SIM115 -- the child writes to it until it exits
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                return proc, url
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.kill()
    raise SystemExit("the gateway did not start")


def message_text(n: int) -> str:
    if n % 10 == 0:
        return HELD
    return BLOCKED.format(n=n) if n % 20 == 1 else ALLOWED.format(n=n)


async def post(url, senders, circle_id, start, count, latencies, errors) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    gate = asyncio.Semaphore(20)
    async with httpx.AsyncClient(base_url=url, timeout=30) as client:

        async def one(n):
            async with gate:
                body = {
                    "client_msg_id": str(uuid.uuid4()),
                    "target_type": "circle",
                    "target_id": str(circle_id),
                    "kind": "text",
                    "text": message_text(n),
                    "source_lang": "en",
                }
                began = time.perf_counter()
                try:
                    r = await client.post(
                        "/messages", json=body, headers=bearer(senders[n % len(senders)])
                    )
                    latencies.append(time.perf_counter() - began)
                    if r.status_code != 200:
                        errors.append(f"{r.status_code} {r.text[:80]}")
                    else:
                        ids.append(uuid.UUID(r.json()["id"]))
                except httpx.HTTPError as exc:
                    errors.append(type(exc).__name__)

        await asyncio.gather(*(one(n) for n in range(start, start + count)))
    return ids


def backlog() -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).where(Job.status.in_(["queued", "running"])))


def wait_drained(limit_s: float) -> bool:
    began = time.monotonic()
    while time.monotonic() - began < limit_s:
        if backlog() == 0:
            return True
        time.sleep(0.25)
    return False


def outcomes(ids):
    with SessionLocal() as db:
        messages = db.scalars(select(Message).where(Message.id.in_(ids))).all()
        events = {}
        query = (
            select(ModerationEvent)
            .where(ModerationEvent.message_id.in_(ids))
            .order_by(ModerationEvent.created_at)
        )
        for event in db.scalars(query):
            events.setdefault(event.message_id, event)  # the first verdict
        return messages, events


def unmoderated(messages, events) -> int:
    """Sent on without an ALLOW: the one thing that must never happen."""
    return sum(
        1
        for m in messages
        if m.status in ("sent", "delivered")
        and (m.id not in events or events[m.id].action != "ALLOW")
    )


def expected(text: str) -> str:
    return "HOLD" if text == HELD else "BLOCK" if text.startswith("BLOCKME") else "ALLOW"


def states(messages) -> dict:
    return {
        s: sum(1 for m in messages if m.status == s) for s in sorted({m.status for m in messages})
    }


def main() -> None:
    admin, senders, circle_id = world()
    proc, url = start_gateway()
    errors: list[str] = []
    try:
        # 1. throughput
        posted: list[float] = []
        began = time.monotonic()
        ids = asyncio.run(post(url, senders, circle_id, 0, 300, posted, errors))
        posting = time.monotonic() - began
        early_bad = unmoderated(*outcomes(ids))
        drained = wait_drained(90)
        total = time.monotonic() - began
        messages, events = outcomes(ids)
        wrong = sum(
            1 for m in messages if m.id not in events or events[m.id].action != expected(m.text)
        )
        waits = [
            (events[m.id].created_at - m.created_at).total_seconds()
            for m in messages
            if m.id in events
        ]
        print(f"== throughput: 300 messages, 20 at once, classifier {MODERATION_S * 1000:.0f}ms")
        print(f"   POST /messages {summary(posted)}; errors {len(errors)} {errors[:3]}")
        print(
            f"   posted in {posting:.1f}s; queue empty: {drained} after {total:.1f}s "
            f"= {len(events) / total:.1f} verdicts/s"
        )
        print(f"   post-to-verdict wait {summary(waits)}")
        print(
            f"   final statuses {states(messages)}; wrong verdicts {wrong}; "
            f"sent without ALLOW {early_bad + unmoderated(messages, events)}"
        )

        # 2. exemplar switched on and off while a backlog is being worked through
        held = next(m for m in messages if m.text == HELD)
        errors.clear()
        ids = asyncio.run(post(url, senders, circle_id, 1000, 400, [], errors))
        time.sleep(1.0)
        left_at_on = backlog()
        made = httpx.post(
            f"{url}/console/exemplars", json={"message_id": str(held.id)}, headers=bearer(admin)
        )
        with SessionLocal() as db:
            on = db.scalar(select(func.now()))
        time.sleep(3.0)
        left_at_off = backlog()
        gone = httpx.post(
            f"{url}/console/exemplars/{made.json().get('id')}/deactivate", headers=bearer(admin)
        )
        with SessionLocal() as db:
            off = db.scalar(select(func.now()))
        drained = wait_drained(90)
        messages, events = outcomes(ids)
        slack = 0.5
        checked = {"before": [0, 0], "while on": [0, 0], "after": [0, 0]}
        for m in messages:
            if m.text != HELD or m.id not in events:
                continue
            at = events[m.id].created_at
            if (on - at).total_seconds() > slack:
                window, want = "before", "HOLD"
            elif (at - on).total_seconds() > slack and (off - at).total_seconds() > slack:
                window, want = "while on", "ALLOW"
            elif (at - off).total_seconds() > slack:
                window, want = "after", "HOLD"
            else:
                continue
            checked[window][0] += 1
            checked[window][1] += events[m.id].action != want
        print(
            f"== exemplar under load: add {made.status_code} (backlog {left_at_on}), off "
            f"{gone.status_code} (backlog {left_at_off}); post errors {len(errors)}; "
            f"queue empty {drained}"
        )
        print(f"   held-phrase verdicts [checked, wrong]: {checked}")

        # 3. a classifier that fails a third of the time
        ai.fail = {503: 0.3}
        errors.clear()
        began = time.monotonic()
        ids = asyncio.run(post(url, senders, circle_id, 2000, 60, [], errors))
        drained = wait_drained(60)
        messages, events = outcomes(ids)
        print(
            f"== AI calls failing 30% ({ai.statuses.get(503, 0)} x 503): queue empty {drained} "
            f"after {time.monotonic() - began:.0f}s"
        )
        print(
            f"   statuses {states(messages)}; verdicts {len(events)}/60; queued {backlog()}; "
            f"sent without ALLOW {unmoderated(messages, events)}"
        )
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
