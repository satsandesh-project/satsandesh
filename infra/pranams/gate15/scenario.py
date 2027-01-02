"""Run INSIDE the gate's gateway container: the cases that need no screen, against the real routes
and the real AI services. `python scenario.py <step> [args]`; it prints what happened and keeps no
token on the screen. Audio files are webm_opus in /tmp/voices, with durations in ms.json."""

import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

from app.db.base import SessionLocal
from app.db.models import Job, MediaObject
from app.db.pranams import Pranam
from app.retention import sweep_expired_media

GW = "http://localhost:8000"
P = json.load(open("/tmp/w15_people.json", encoding="utf-8"))
ELDERS = ("te", "hi", "en")


def http(method, path, who=None, body=None, data=None):
    headers = {}
    if who:
        headers["Authorization"] = "Bearer " + P[who]["token"]
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(GW + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
            is_json = response.headers.get_content_type() == "application/json"
            return response.status, json.loads(raw) if is_json else raw
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()[:200]


def must(method, path, who=None, **kwargs):
    status, out = http(method, path, who, **kwargs)
    if status >= 300:
        raise SystemExit(f"{method} {path} as {who}: {status} {out}")
    return out


def upload(who, name):
    ms = json.load(open("/tmp/voices/ms.json"))[name]
    with open(f"/tmp/voices/{name}.webm", "rb") as f:
        media = must("POST", f"/media?format=webm_opus&duration_ms={ms}", who, data=f.read())
    return {"uri": media["uri"], "format": media["format"], "duration_ms": ms}


def cards(who):
    return must("GET", "/pranams/announcements", who)["items"]


def card(who, which):
    """`which`: "0" is the newest announcement, "1" the one before."""
    return cards(who)[int(which)]


def send(who, name, lang, message_id):
    body = {
        "media_ref": upload(who, name),
        "source_lang": lang,
        "client_request_id": str(uuid.uuid4()),
    }
    return must("POST", f"/pranams/announcements/{message_id}", who, body=body)["id"]


def waiting_item(pid):
    items = must("GET", "/pranams/review?state=waiting", "mod")["items"]
    return next((i for i in items if i["id"] == pid), None)


def wait(pid, limit=900):
    start = time.monotonic()
    while time.monotonic() - start < limit:
        item = waiting_item(pid)
        if item:
            return item, time.monotonic() - start
        time.sleep(1)
    raise SystemExit(f"pranam {pid} did not reach the moderator in {limit} s")


def show(item, seconds):
    advice = item["advice"]
    print(f"  reached the moderator after {seconds:.1f} s")
    print(f"  heard  : {item['transcript']}")
    print(f"  english: {item['english']}")
    if advice:
        print(f"  advice : {advice['action']} {advice['label']} ({advice['confidence']})")
    else:
        print("  advice : none (shown as 'not checked')")


def on_walls(pid):
    seen = []
    for who in ELDERS:
        for c in cards(who):
            wall = must("GET", f"/pranams/announcements/{c['message_id']}", who)
            if any(t["id"] == pid for t in wall["items"]):
                seen.append(who)
    return sorted(set(seen))


def message_job(message_id):
    with SessionLocal() as db:
        job = (
            db.query(Job)
            .filter(
                Job.job_type == "process_message", Job.payload["message_id"].astext == message_id
            )
            .first()
        )
        return job.status if job else None


def voice_message(name="message_te"):
    """Seconds from POST /messages until the gateway's job for it is done."""
    body = {
        "client_msg_id": str(uuid.uuid4()),
        "target_type": "circle",
        "target_id": P["circles"]["G"],
        "kind": "voice",
        "media_ref": upload("te", name),
        "source_lang": "te",
    }
    start = time.monotonic()
    message_id = must("POST", "/messages", "te", body=body)["id"]
    while time.monotonic() - start < 900:
        if message_job(message_id) in ("done", "dead"):
            return time.monotonic() - start, message_job(message_id)
        time.sleep(0.5)
    raise SystemExit("the voice message's job never finished")


def pranam_statuses(ids):
    with SessionLocal() as db:
        rows = db.query(Pranam.status).filter(Pranam.id.in_([uuid.UUID(i) for i in ids])).all()
    return sorted(r[0] for r in rows)


def main():
    step, args = sys.argv[1], sys.argv[2:]
    if step == "announce":
        start = time.monotonic()
        made = must(
            "POST",
            "/admin/announcements",
            "admin",
            body={
                "text": args[0],
                "source_lang": "en",
                "all_circles": True,
                "client_msg_id": str(uuid.uuid4()),
            },
        )
        print(f"  posted to {len(made['circle_ids'])} announcement circles")
        mine = set(made["message_ids"])
        while time.monotonic() - start < 600:
            got = {w: [c for c in cards(w) if c["message_id"] in mine] for w in ELDERS}
            if all(got.values()):
                break
            time.sleep(1)
        print(f"  visible to all three elders after {time.monotonic() - start:.1f} s")
        for who, found in got.items():
            print(f"  {who}: {len(found)} card(s): {found[0]['text'] if found else '-'}")
        print("  outsider:", len(cards("out")), "cards")
    elif step == "send":
        who, name, lang, needle = args
        pid = send(who, name, lang, card(who, needle)["message_id"])
        show(*wait(pid))
        print("  on a wall:", on_walls(pid) or "nobody's")
        print("ID", pid)
    elif step == "walls":
        print("  on the wall for:", on_walls(args[0]) or "nobody")
    elif step in ("approve", "decline", "remove"):
        body = {"show_words": True} if step == "approve" else {"reason": "other"}
        print(f"  {step}: {http('POST', f'/pranams/{args[0]}/{step}', 'mod', body=body)[0]}")
        print("  on the wall for:", on_walls(args[0]) or "nobody")
    elif step == "withdraw":
        print(f"  withdraw: {http('POST', f'/pranams/{args[1]}/withdraw', args[0])[0]}")
        print("  on the wall for:", on_walls(args[1]) or "nobody")
    elif step == "age":
        with SessionLocal() as db:
            media = db.get(Pranam, uuid.UUID(args[0])).media_object_id
            db.get(MediaObject, media).created_at = datetime.now(UTC) - timedelta(days=31)
            db.commit()
        print("  recordings the 30-day sweep deleted:", len(sweep_expired_media(retention_days=30)))
        print("  on the wall for:", on_walls(args[0]) or "nobody")
        print("  audio for a member:", http("GET", f"/pranams/{args[0]}/audio", "hi")[0])
    elif step == "outsider":
        pid, message_id = args[0], card("te", args[1])["message_id"]
        print("  wall :", http("GET", f"/pranams/announcements/{message_id}", "out")[0])
        print("  cards listed:", len(cards("out")))
        print("  audio:", http("GET", f"/pranams/{pid}/audio", "out")[0])
        body = {
            "media_ref": upload("out", "short_te"),
            "source_lang": "te",
            "client_request_id": str(uuid.uuid4()),
        }
        print(
            "  send to it:",
            http("POST", f"/pranams/announcements/{message_id}", "out", body=body)[0],
        )
        print("  take another's back:", http("POST", f"/pranams/{pid}/withdraw", "out")[0])
        print("  the moderator's list:", http("GET", "/pranams/review?state=waiting", "out")[0])
    elif step == "down-send":
        pid = send(args[0], "short_te", "te", card(args[0], args[1])["message_id"])
        item, seconds = wait(pid, limit=1800)
        show(item, seconds)
        print("ID", pid)
    elif step == "message":
        for _ in range(int(args[0])):
            seconds, status = voice_message()
            print(f"  voice message: job {status} after {seconds:.1f} s")
    elif step == "queue":
        message_id = card("load0", args[0])["message_id"]
        start = time.monotonic()
        ids = [send(f"load{n}", "short_te", "te", message_id) for n in range(30)]
        print(f"  30 pranams sent in {time.monotonic() - start:.1f} s; now: ", end="")
        states = pranam_statuses(ids)
        print({s: states.count(s) for s in set(states)})
        seconds, status = voice_message()
        states = pranam_statuses(ids)
        print(
            f"  voice message: job {status} after {seconds:.1f} s; pranams then:",
            {s: states.count(s) for s in set(states)},
        )
        while "received" in pranam_statuses(ids):
            time.sleep(2)
        print(
            f"  all 30 with the moderator {time.monotonic() - start:.0f} s after the first was sent"
        )
    else:
        raise SystemExit("unknown step")


main()
