"""Make the gate's made-up people, inside the THROWAWAY stack's gateway container:

    docker compose -p w14 ... exec -T gateway python - < infra/calendar/gate14/seed.py

It makes one admin, three elders (Telugu, Hindi, English) and a circle of the Telugu and Hindi
readers, and prints one line of JSON with their ids and the admin's token. The line holds sign-ins:
capture it, never print or commit it. `/admin/*` is not routed by Caddy, so this runs in the
container and talks to the gateway there.
"""

from __future__ import annotations

import json
import urllib.request

from app.admin_org import create_first_admin
from app.db.base import SessionLocal
from app.tokens import issue_token

API = "http://localhost:8000"


def call(token: str, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def main() -> None:
    with SessionLocal() as session:
        admin = create_first_admin(session, "Gate Admin (made up)")
        session.commit()
        token = issue_token(admin.id)
    circle = call(token, "/admin/circles", {"name": "Gate circle (made up)", "kind": "group"})
    people = {}
    for language, name in (("te", "Elder Te"), ("hi", "Elder Hi"), ("en", "Elder En")):
        made = call(
            token,
            "/admin/users",
            {
                "name": f"{name} (made up)",
                "preferred_language": language,
                "role": "elder",
                "circle_ids": [circle["id"]] if language != "en" else [],
            },
        )
        people[language] = made["user"]["id"]
    print(json.dumps({"admin_token": token, "circle_id": circle["id"], "people": people}))


if __name__ == "__main__":
    main()
