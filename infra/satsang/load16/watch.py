"""Run INSIDE the w16 gateway container: `python watch.py <session id> <seconds>`. Every 2 s, one
JSON line with the job queue, the state of every message, and every question of the session.
Stops early when /tmp/load16_stop appears (the queue may take longer than the run to drain)."""

import json
import sys
import time
from pathlib import Path

from app.db.base import SessionLocal
from sqlalchemy import text

JOBS = text("select job_type, status, count(*) from jobs group by 1, 2")
MESSAGES = text("select id, pipeline_state, status from messages")
QUESTIONS = text(
    "select q.id, q.ticket, q.asker_id, q.status, "
    "exists(select 1 from question_events e where e.question_id = q.id) "
    "from questions q where q.session_id = cast(:sid as uuid)"
)


def main():
    session_id, ends = sys.argv[1], time.time() + float(sys.argv[2])
    stop = Path("/tmp/load16_stop")
    while time.time() < ends and not stop.exists():
        started = time.time()
        db = SessionLocal()
        try:
            state = {
                "ev": "state",
                "t": round(started, 3),
                "jobs": {f"{kind}:{status}": n for kind, status, n in db.execute(JOBS)},
                "messages": {str(i): [p, s] for i, p, s in db.execute(MESSAGES)},
                "questions": {
                    str(i): {"ticket": t, "asker": str(a), "status": s, "verdict": v}
                    for i, t, a, s, v in db.execute(QUESTIONS, {"sid": session_id})
                },
            }
            print(json.dumps(state), flush=True)
        finally:
            db.close()
        time.sleep(max(0.0, started + 2 - time.time()))


if __name__ == "__main__":
    main()
