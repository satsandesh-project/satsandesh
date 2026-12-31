"""Run INSIDE the gateway container of a throwaway stack.

Makes one speaker, one moderator, N listeners and one LIVE satsang with one card that is up (a
Sanskrit card, shown as typed, so nothing is translated and no AI service is needed). Writes the
satsang id and two kinds of token per listener (the legacy UUID token and a signed one) to
/tmp/load_people.json. Never prints a token."""

import hashlib
import json
import secrets
import sys
import uuid
from datetime import UTC, datetime, timedelta

from app.db.base import get_db
from app.db.models import User
from app.db.satsang import SatsangSession
from app.db.satsang_captions import create_card, mark_ready_if_settled, show_card
from app.tokens import issue_token

N = int(sys.argv[1]) if len(sys.argv) > 1 else 60
db = next(get_db())


def person(name, language, role="elder"):
    user = User(id=uuid.uuid4(), name=name, preferred_language=language, role=role)
    db.add(user)
    return user


speaker = person("Swami", "te")
moderator = person("Moderator", "en", "moderator")
listeners = [person(f"Listener {i}", "te" if i % 2 else "hi") for i in range(N)]
db.flush()
now = datetime.now(UTC)
row = SatsangSession(
    title="Load test",
    speaker_user_id=speaker.id,
    scheduled_start_at=now + timedelta(minutes=5),
    stream_key_sha256=hashlib.sha256(secrets.token_bytes(16)).hexdigest(),
    created_by=moderator.id,
    status="live",
    started_at=now,
)
db.add(row)
db.flush()
card = create_card(
    db,
    session_id=row.id,
    author_id=speaker.id,
    text="कर्मण्येवाधिकारस्ते मा फलेषु कदाचन।",
    source_language="sa",
    languages=[],
    translatable=False,
)
mark_ready_if_settled(db, card.id)
show_card(db, card.id, now=now, delay_s=0, lifetime_s=3600)
db.commit()
people = {
    "session": str(row.id),
    "uuid_tokens": [str(u.id) for u in listeners],
    "jwt_tokens": [issue_token(u.id) for u in listeners],
}
with open("/tmp/load_people.json", "w", encoding="utf-8") as handle:
    json.dump(people, handle)
print("seeded", N, "listeners and one live satsang with a card up")
