"""Run INSIDE the gate's gateway container: five test people (an admin, a Telugu-speaking
speaker, two Telugu listeners, a Hindi listener) and one scheduled satsang on the throwaway
database. Writes ids, test tokens and the ingest address to /tmp/w12_people.json (copied out
with mode 600, never printed). The satsang is NOT made live here: the real media server's
publish hook does that when ffmpeg publishes."""

import json
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

from app.db.base import get_db
from app.db.models import User
from app.tokens import issue_token

GW = "http://localhost:8000"

db = next(get_db())
people = {}
for key, name, lang, role in [
    ("admin", "Admin", "en", "admin"),
    ("speaker", "Swami Ananda", "te", "elder"),
    ("te", "Lakshmi", "te", "elder"),
    ("hi", "Sunita", "hi", "elder"),
    ("te2", "Padma", "te", "elder"),
]:
    user = User(id=uuid.uuid4(), name=name, preferred_language=lang, role=role)
    db.add(user)
    people[key] = {"id": str(user.id)}
db.commit()
for person in people.values():
    person["token"] = issue_token(person["id"])

body = json.dumps(
    {
        "title": "Week 12 gate: the speaker's cards",
        "speaker_user_id": people["speaker"]["id"],
        "scheduled_start_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
).encode()
req = urllib.request.Request(
    GW + "/sessions",
    data=body,
    headers={
        "Authorization": "Bearer " + people["admin"]["token"],
        "Content-Type": "application/json",
    },
)
with urllib.request.urlopen(req, timeout=30) as r:
    made = json.load(r)
people["session"] = made["session"]["id"]
people["stream_key"] = made["stream_key"]
people["made_keys"] = sorted(made.keys())
people["made"] = made
with open("/tmp/w12_people.json", "w", encoding="utf-8") as f:
    json.dump(people, f, indent=1)
print("seeded: 4 people and one scheduled satsang; session id", people["session"])
