"""The single-use sign-in claim (contracts/chat/claims.py; app/db/claims.py):
`POST /admin/users/{id}/claim` issues a code, `POST /onboarding/claim` trades it
ONCE for a signed session token.

What must hold, each a test below:
- a code works once, and two redemptions racing each other cannot both win;
- an unknown, used, replaced or expired code all answer the same 410 in the same
  words (the route has no authentication, so it must not reveal which codes exist);
- issuing a new code for a person replaces their earlier one;
- the gateway keeps only a hash of the code, and neither the code nor its hash
  reaches the audit log;
- only a site admin with a signed token may issue one (the 401/403 cases for every
  admin route, this one included, are in tests/test_admin_org.py).
"""

import hashlib
import json
import re
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

from contracts.chat.admin_org import AdminActionKind, AdminClaimOut
from contracts.chat.claims import CLAIM_CODE_PATTERN, ClaimRedeemedOut
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.admin_actions import AdminAction
from app.db.claims import CLAIM_TTL, GONE, MemberClaim, issue_claim, redeem_claim
from app.db.models import User as DbUser
from app.tokens import issue_token, verify_token


def _user(db_session, name="Kamala Devi", role="elder", language="te"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


def _issue(client, admin, person):
    resp = client.post(f"/admin/users/{person.id}/claim", headers=_as(admin))
    assert resp.status_code == 201, resp.text
    return AdminClaimOut.model_validate(resp.json())


def _redeem(client, code):
    return client.post("/onboarding/claim", json={"claim_code": code})


# --- issuing ------------------------------------------------------------------------------


def test_an_admin_gets_a_code_of_the_contract_shape_that_lasts_seven_days(client, db_session):
    admin, person = _user(db_session, "Asha", role="admin"), _user(db_session)
    before = datetime.now(UTC)

    out = _issue(client, admin, person)

    assert out.user_id == str(person.id)
    assert re.fullmatch(CLAIM_CODE_PATTERN, out.claim_code)
    assert before + CLAIM_TTL - timedelta(minutes=1) < out.expires_at
    assert out.expires_at <= datetime.now(UTC) + CLAIM_TTL


def test_only_a_hash_of_the_code_is_stored(client, db_session):
    admin, person = _user(db_session, "Asha", role="admin"), _user(db_session)
    code = _issue(client, admin, person).claim_code

    db_session.expire_all()
    rows = list(db_session.scalars(select(MemberClaim)))
    assert len(rows) == 1 and rows[0].user_id == person.id
    assert rows[0].code_hash == hashlib.sha256(code.encode()).hexdigest()
    assert code not in json.dumps(
        {c.name: str(getattr(rows[0], c.name)) for c in rows[0].__table__.columns}
    )


def test_issuing_is_logged_once_without_the_code_or_its_hash(client, db_session):
    admin, person = _user(db_session, "Asha", role="admin"), _user(db_session)
    code = _issue(client, admin, person).claim_code

    db_session.expire_all()
    actions = list(db_session.scalars(select(AdminAction)))
    assert [(a.action, a.target_type, a.target_id, a.admin_id) for a in actions] == [
        (AdminActionKind.USER_ISSUE_CLAIM.value, "user", person.id, admin.id)
    ]
    logged = json.dumps(actions[0].details)
    assert code not in logged
    assert hashlib.sha256(code.encode()).hexdigest() not in logged


def test_a_new_code_replaces_the_earlier_one(client, db_session):
    admin, person = _user(db_session, "Asha", role="admin"), _user(db_session)
    first = _issue(client, admin, person).claim_code
    second = _issue(client, admin, person).claim_code

    assert first != second
    assert _redeem(client, first).status_code == 410
    assert _redeem(client, second).status_code == 200
    db_session.expire_all()
    assert db_session.query(MemberClaim).count() == 0


def test_an_unknown_person_is_404_and_nothing_is_written(client, db_session):
    admin = _user(db_session, "Asha", role="admin")
    resp = client.post(f"/admin/users/{uuid.uuid4()}/claim", headers=_as(admin))
    assert resp.status_code == 404
    db_session.expire_all()
    assert db_session.query(MemberClaim).count() == 0
    assert db_session.query(AdminAction).count() == 0


# --- redeeming ----------------------------------------------------------------------------


def test_a_code_signs_its_person_in_once(client, db_session):
    admin = _user(db_session, "Asha", role="admin")
    person = _user(db_session, "Kamala Devi", language="te")
    code = _issue(client, admin, person).claim_code

    resp = _redeem(client, code)

    assert resp.status_code == 200, resp.text
    out = ClaimRedeemedOut.model_validate(resp.json())
    assert (out.user_id, out.display_name, out.language) == (str(person.id), "Kamala Devi", "te")
    assert verify_token(out.access_token) == person.id
    # The token is a real session: it works on a signed-in route.
    me = client.get("/me/settings", headers={"Authorization": f"Bearer {out.access_token}"})
    assert me.status_code == 200, me.text

    again = _redeem(client, code)
    assert again.status_code == 410


def test_redeeming_logs_no_admin_action(client, db_session):
    admin, person = _user(db_session, "Asha", role="admin"), _user(db_session)
    code = _issue(client, admin, person).claim_code
    _redeem(client, code)
    db_session.expire_all()
    assert [a.action for a in db_session.scalars(select(AdminAction))] == [
        AdminActionKind.USER_ISSUE_CLAIM.value
    ]


def test_used_replaced_expired_and_unknown_codes_all_answer_the_same(client, db_session):
    admin = _user(db_session, "Asha", role="admin")
    used_for, replaced_for, expired_for = (
        _user(db_session, "A"),
        _user(db_session, "B"),
        _user(db_session, "C"),
    )

    used = _issue(client, admin, used_for).claim_code
    assert _redeem(client, used).status_code == 200
    replaced = _issue(client, admin, replaced_for).claim_code
    _issue(client, admin, replaced_for)
    expired, _ = issue_claim(
        db_session, expired_for.id, now=datetime.now(UTC) - CLAIM_TTL - timedelta(seconds=1)
    )
    db_session.commit()
    unknown = "x" * 43

    answers = [_redeem(client, code) for code in (used, replaced, expired, unknown)]

    assert {r.status_code for r in answers} == {410}
    assert {r.json()["detail"] for r in answers} == {GONE}


def test_a_code_of_the_wrong_shape_is_422(client):
    for bad in ("short", "has spaces in it, so no", "a" * 129, ""):
        assert _redeem(client, bad).status_code == 422, bad
    assert client.post("/onboarding/claim", json={}).status_code == 422


def test_a_person_removed_after_the_code_was_issued_cannot_sign_in(client, db_session):
    admin, person = _user(db_session, "Asha", role="admin"), _user(db_session)
    code = _issue(client, admin, person).claim_code
    db_session.delete(db_session.get(DbUser, person.id))
    db_session.commit()

    assert _redeem(client, code).status_code == 410


# --- the store, under concurrency -----------------------------------------------------------


def test_two_redemptions_racing_each_other_cannot_both_win(engine, db_session):
    """Two devices scan the same QR at the same moment. The first DELETE holds the row's lock
    until it commits; the second waits on it, then finds the row gone."""
    person = _user(db_session)
    code, _ = issue_claim(db_session, person.id)
    db_session.commit()

    first, second = Session(engine), Session(engine)
    results: dict[str, uuid.UUID | None] = {}
    try:
        results["first"] = redeem_claim(first, code)  # deleted, not yet committed

        def run_second():
            results["second"] = redeem_claim(second, code)
            second.commit()

        thread = threading.Thread(target=run_second)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "the second redemption should be waiting on the first's lock"
        first.commit()
        thread.join(timeout=10)
        assert not thread.is_alive()
    finally:
        first.close()
        second.close()

    assert results == {"first": person.id, "second": None}


def test_issuing_twice_keeps_one_live_code_per_person(db_session):
    person = _user(db_session)
    issue_claim(db_session, person.id)
    issue_claim(db_session, person.id)
    db_session.commit()
    assert db_session.query(MemberClaim).filter_by(user_id=person.id).count() == 1


def test_issuing_clears_other_people_s_expired_codes(db_session):
    stale, person = _user(db_session, "Stale"), _user(db_session)
    issue_claim(db_session, stale.id, now=datetime.now(UTC) - CLAIM_TTL - timedelta(days=1))
    db_session.commit()

    issue_claim(db_session, person.id)
    db_session.commit()

    assert [c.user_id for c in db_session.query(MemberClaim)] == [person.id]
