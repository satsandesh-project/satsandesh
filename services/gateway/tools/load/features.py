"""Org admin, elder settings, print digest and voice commands under concurrent use, through a real
gateway process, then a permission sweep over every route. The speech service is a fake.

    PYTHONPATH=../.. python -m tools.load.features        (empty, migrated DATABASE_URL)
"""

from __future__ import annotations

import asyncio
import base64
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

from tools.load.harness import FakeServer, prepare_env, summary


def speech_reply(body: dict) -> dict:
    return {
        "text": "send a message to Lakshmi",
        "detected_language": body.get("language_hint") or "en",
        "model_version": "f",
        "duration_ms": 1.0,
    }


ai = FakeServer(speech_reply, latency=0.2)
prepare_env(AI_SERVICE_URL=ai.url)

import httpx
from sqlalchemy import func, select

from app.db.base import SessionLocal
from app.db.models import Circle, Message, Thought, User
from tools.load.moderation import bearer, start_gateway


class Run:
    def __init__(self, url: str) -> None:
        self.client = httpx.AsyncClient(
            base_url=url, timeout=60, limits=httpx.Limits(max_connections=60)
        )
        self.times: list[float] = []
        self.statuses: list[int] = []

    async def call(self, method, path, who=None, **kw):
        began = time.perf_counter()
        try:
            r = await self.client.request(method, path, headers=bearer(who) if who else {}, **kw)
        except httpx.HTTPError as exc:
            self.statuses.append(0)
            return type(exc).__name__
        self.times.append(time.perf_counter() - began)
        self.statuses.append(r.status_code)
        return r

    def report(self, name: str) -> None:
        counts = {s: self.statuses.count(s) for s in sorted(set(self.statuses))}
        bad = sum(n for s, n in counts.items() if s == 0 or s >= 500)
        print(f"   {name}: {summary(self.times)}; statuses {counts}; server errors {bad}")
        self.times, self.statuses = [], []


def world():
    with SessionLocal() as db:
        admins = [User(name=f"Admin {i}", preferred_language="en", role="admin") for i in range(2)]
        people = [
            User(name=f"E{i}", preferred_language=["te", "hi", "en"][i % 3]) for i in range(300)
        ]
        db.add_all([*admins, *people])
        db.flush()
        circle = Circle(name="Notices", kind="announcement", created_by=admins[0].id)
        db.add(circle)
        db.commit()
        return [a.id for a in admins], [p.id for p in people], circle.id


def count(query) -> int:
    with SessionLocal() as db:
        return db.scalar(query)


async def settings(run: Run, people) -> None:
    print("== elder settings: 300 people, 50 at once")
    gate = asyncio.Semaphore(50)

    async def one(i, who):
        async with gate:
            await run.call(
                "PATCH",
                "/me/settings",
                who,
                json={"font_scale": 100 + i % 3 * 30, "high_contrast": i % 2 == 0},
            )
            r = await run.call("GET", "/me/settings", who)
            return r.json()["font_scale"] == 100 + i % 3 * 30

    ok = await asyncio.gather(*(one(i, who) for i, who in enumerate(people)))
    run.report("PATCH+GET /me/settings")
    print(f"   read back its own value: {sum(ok)}/300")


async def org_admin(run: Run, admins, people, circle) -> None:
    print("== organisation admin")
    a, b = admins
    zero = 0
    for _ in range(25):  # two admins demote each other at the same moment
        await asyncio.gather(
            run.call("PATCH", f"/admin/users/{b}/role", a, json={"role": "elder"}),
            run.call("PATCH", f"/admin/users/{a}/role", b, json={"role": "elder"}),
        )
        left = count(select(func.count()).select_from(User).where(User.role == "admin"))
        zero += left == 0
        with SessionLocal() as db:
            for uid in admins:
                db.get(User, uid).role = "admin"
            db.commit()
    run.report("25 mutual demotions")
    print(f"   times the site was left with no admin: {zero}")

    msg_id = str(uuid.uuid4())
    body = {"text": "Satsang moves to six", "circle_id": str(circle), "client_msg_id": msg_id}
    await asyncio.gather(
        *(run.call("POST", "/admin/announcements", a, json=body) for _ in range(20))
    )
    made = count(
        select(func.count()).select_from(Message).where(Message.target_circle_id == circle)
    )
    run.report("20 retries of one announcement at once")
    print(f"   messages created: {made} (should be 1)")

    r = await run.call("POST", f"/admin/users/{people[0]}/claim", a)
    code = r.json()["claim_code"]
    run.times, run.statuses = [], []
    answers = await asyncio.gather(
        *(run.call("POST", "/onboarding/claim", json={"claim_code": code}) for _ in range(20))
    )
    used = sum(1 for x in answers if not isinstance(x, str) and x.status_code == 200)
    run.report("one sign-in code redeemed 20 times at once")
    print(f"   times it signed someone in: {used} (should be 1)")


async def digest(run: Run, admins, circle) -> None:
    now = datetime.now(UTC)
    monday = now - timedelta(days=now.weekday(), hours=now.hour, minutes=now.minute)
    with SessionLocal() as db:
        for i in range(200):
            db.add(
                Message(
                    id=uuid.uuid4(),
                    client_msg_id=uuid.uuid4(),
                    author_id=admins[0],
                    target_type="circle",
                    target_circle_id=circle,
                    conversation_id=circle,
                    kind="text",
                    text=f"Notice {i}: satsang at six in the main hall. " * 3,
                    status="delivered",
                    created_at=monday + timedelta(minutes=i),
                )
            )
        for day in range(7):
            db.add(
                Thought(
                    date=(monday + timedelta(days=day)).date(),
                    text="Be kind. " * 20,
                    source_language="en",
                    status="published",
                    created_by=admins[0],
                )
            )
        db.commit()
    print("== print digest: a week of 200 announcements and 7 thoughts")
    for language in ("te", "hi", "en"):
        r = await run.call("GET", f"/admin/digest?language={language}", admins[0])
        print(f"   {language}: {r.status_code}, {len(r.content) // 1024} KB, {run.times[-1]:.1f}s")
    run.times, run.statuses = [], []
    began = time.perf_counter()

    async def other():  # does the rest of the gateway still answer while PDFs are made?
        waits = []
        while time.perf_counter() - began < 3:
            start = time.perf_counter()
            await run.client.get("/health")
            waits.append(time.perf_counter() - start)
            await asyncio.sleep(0.1)
        return waits

    results = await asyncio.gather(
        other(), *(run.call("GET", "/admin/digest?language=te", admins[0]) for _ in range(5))
    )
    run.report("5 digests at once")
    print(f"   /health meanwhile: {summary(results[0])}")


async def voice(run: Run, people) -> None:
    print("== voice commands: speech service 200ms, 200 contacts each")
    contacts = [{"id": f"c{i}", "name": f"Person{i}"} for i in range(199)]
    contacts.append({"id": "lakshmi", "name": "Lakshmi"})
    body = {
        "audio_b64": base64.b64encode(b"RIFF" + bytes(64000)).decode(),
        "format": "wav_pcm16",
        "contacts": contacts,
    }
    answers = await asyncio.gather(
        *(run.call("POST", "/voice-command", who, json=body) for who in people[:100])
    )
    good = sum(
        1
        for r in answers
        if not isinstance(r, str) and r.status_code == 200 and r.json()["status"] == "confirm"
    )
    run.report("100 people at once")
    print(f"   understood and waiting for yes: {good}/100")
    for _ in range(22):
        await run.call("POST", "/voice-command", people[200], json=body)
    run.report("one person 22 times in a row (limit 20 a minute)")


async def permissions(run: Run, url: str, elder) -> None:
    print("== permission sweep over every /admin and /console route")
    spec = (await run.client.get("/openapi.json")).json()
    fill = str(uuid.uuid4())
    who = {
        "no token": {},
        "elder, signed": bearer(elder),
        "forged: a bare admin id": None,
    }
    with SessionLocal() as db:
        admin_id = db.scalar(select(User.id).where(User.role == "admin").limit(1))
    who["forged: a bare admin id"] = {"Authorization": f"Bearer {admin_id}"}
    open_routes, errors, checked = [], [], 0
    for path, methods in spec["paths"].items():
        if not path.startswith(("/admin", "/console")):
            continue
        real = "/".join(fill if p.startswith("{") else p for p in path.split("/"))
        for method in methods:
            checked += 1
            for name, headers in who.items():
                r = await run.client.request(method.upper(), real, headers=headers, json={})
                if r.status_code < 300:
                    open_routes.append(f"{method.upper()} {path} as {name}: {r.status_code}")
                elif r.status_code >= 500:
                    errors.append(f"{method.upper()} {path} as {name}: {r.status_code}")
    print(f"   {checked} routes x {len(who)} callers; let in: {len(open_routes)}; 5xx: {errors}")
    for line in open_routes:
        print(f"     {line}")


async def main() -> None:
    admins, people, circle = world()
    os.environ["AI_SERVICE_URL"] = ai.url  # importing the moderation test pointed it at its own
    proc, url = start_gateway()
    run = Run(url)
    try:
        await settings(run, people)
        await org_admin(run, admins, people, circle)
        await digest(run, admins, circle)
        await voice(run, people)
        await permissions(run, url, people[5])
    finally:
        await run.client.aclose()
        proc.terminate()


if __name__ == "__main__":
    asyncio.run(main())
