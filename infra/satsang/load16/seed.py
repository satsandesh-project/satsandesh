"""Run INSIDE the w16 gateway container: `python seed.py`. Made-up people (the first time) and a
new satsang (every time), written with their test tokens to /tmp/load16_people.json. Nothing
secret is printed."""

import json
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.db.base import SessionLocal
from app.db.models import User
from app.tokens import issue_token

FILE = Path("/tmp/load16_people.json")
GATEWAY = "http://localhost:8000"
TOKEN_SECONDS = 24 * 3600


def person(db, name, language, role="elder"):
    user = User(id=uuid.uuid4(), name=name, preferred_language=language, role=role)
    db.add(user)
    return {"id": str(user.id), "lang": language}


def call(method, path, token, body=None):
    request = urllib.request.Request(
        GATEWAY + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def make_people():
    db = SessionLocal()
    try:
        people = {
            "admin": person(db, "Load Admin", "en", "admin"),
            "speaker": person(db, "Load Speaker", "en"),
            "msg_a": person(db, "Load Sender", "te"),
            "msg_b": person(db, "Load Receiver", "hi"),
            "listeners": [
                person(db, f"Listener {i + 1}", ("te", "hi", "en")[i % 3]) for i in range(60)
            ],
            "chrome": [
                person(db, f"Browser {i + 1}", lang) for i, lang in enumerate(("te", "hi", "en"))
            ],
        }
        db.commit()
    finally:
        db.close()
    others = [people[k] for k in ("admin", "speaker", "msg_a", "msg_b")]
    for entry in others + people["listeners"] + people["chrome"]:
        entry["token"] = issue_token(entry["id"], ttl_seconds=TOKEN_SECONDS)
    return people


def main():
    people = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else make_people()
    admin = people["admin"]["token"]
    if "session" in people:  # only one satsang can be on the air at a time
        try:
            call("POST", f"/sessions/{people['session']}/end", admin)
        except urllib.error.HTTPError:
            pass  # it had ended already
    made = call(
        "POST",
        "/sessions",
        admin,
        {
            "title": "Week 16 load test",
            "speaker_user_id": people["speaker"]["id"],
            "scheduled_start_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
        },
    )
    people["session"], people["stream_key"] = made["session"]["id"], made["stream_key"]
    FILE.write_text(json.dumps(people), encoding="utf-8")
    FILE.chmod(0o600)
    print(f"seeded: {len(people['listeners'])} listeners; session {people['session']}")


if __name__ == "__main__":
    main()
