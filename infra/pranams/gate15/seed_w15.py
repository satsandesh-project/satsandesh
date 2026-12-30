"""Run INSIDE the gate's gateway container: made-up people and circles on the throwaway database.

An admin (made directly, as there is nobody yet to ask), then through the admin API: a moderator,
three elders (Telugu in both announcement circles, Hindi in the first, English in the second), an
outsider in no circle, 30 more elders for the queue test, two announcement circles and one group
circle for a voice message. Writes ids and test tokens to /tmp/w15_people.json and never
prints them."""

import json
import urllib.request
import uuid

from app.db.base import get_db
from app.db.models import User
from app.tokens import issue_token

GW = "http://localhost:8000"

db = next(get_db())
admin = User(id=uuid.uuid4(), name="Admin Example", preferred_language="en", role="admin")
db.add(admin)
db.commit()
people = {"admin": {"id": str(admin.id), "token": issue_token(str(admin.id))}}


def post(path, body):
    request = urllib.request.Request(
        GW + path,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + people["admin"]["token"],
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


circles = {
    key: post("/admin/circles", {"name": name, "kind": kind})["id"]
    for key, name, kind in [
        ("A", "Temple notices", "announcement"),
        ("B", "Seva notices", "announcement"),
        ("G", "Morning group", "group"),
    ]
}


def person(key, name, lang, joins, role="elder"):
    made = post(
        "/admin/users",
        {
            "name": name,
            "preferred_language": lang,
            "role": role,
            "circle_ids": [circles[c] for c in joins],
        },
    )
    people[key] = {"id": made["user"]["id"], "token": made["access_token"]}


person("mod", "Moderator Example", "en", "", role="moderator")
person("te", "లక్ష్మీదేవి", "te", "ABG")
person("hi", "सुनीता देवी", "hi", "AG")
person("en", "Ravi Example", "en", "B")
person("out", "Outsider Example", "en", "")
for n in range(30):
    person(f"load{n}", f"Load Example {n}", "te", "A")

people["circles"] = circles
with open("/tmp/w15_people.json", "w", encoding="utf-8") as f:
    json.dump(people, f)
print("seeded: admin, moderator, three elders, an outsider, 30 load elders; circles A, B, G")
