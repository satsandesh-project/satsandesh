"""Setting an elder up, in the database (app/db/family.py): what `POST /onboarding/family` is built on.

What must hold, each a test below:
- the elder, their circle memberships, the `family_setups` row and the claim are made in the CALLER'S
  transaction and nothing here commits: a failure half way leaves none of them behind;
- the same `client_request_id` from the same person is the same elder, never a second one; the code is
  stored only as a hash, so a retry gets a fresh code (with the same expiry);
- a renewal replaces the code ONLY while an unused, unexpired claim exists, in one UPDATE, and so
  loses cleanly to a redemption running at the same moment, in either order;
- it replaces only the claim the setup made: once an admin has issued a new code, that one stays;
- the setter must be in every circle named, and at least one must be a group circle.
"""

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import family as family_store
from app.db.claims import CLAIM_TTL, MemberClaim, hash_code, issue_claim, redeem_claim
from app.db.family import (
    ClaimUnavailable,
    DailyLimitReached,
    FamilySetup,
    NoGroupCircle,
    NotYourCircle,
    create_setup,
    renew_claim,
    setups_since,
)
from app.db.models import Circle, Membership
from app.db.models import User as DbUser


def _user(db_session, name="Ravi", role="moderator"):
    user = DbUser(name=name, preferred_language="en", role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _circle(db_session, creator, name="Evening group", kind="group", members=()):
    circle = Circle(name=name, kind=kind, created_by=creator.id)
    db_session.add(circle)
    db_session.flush()
    for user in members:
        db_session.add(Membership(circle_id=circle.id, user_id=user.id, role="member"))
    db_session.commit()
    return circle


def _setup(db_session, setter, circles, *, request_id=None, name="Lakshmi", consent=True, **kw):
    return create_setup(
        db_session,
        set_up_by=setter.id,
        client_request_id=request_id or uuid.uuid4(),
        name=name,
        preferred_language="te",
        circle_ids=[c.id for c in circles],
        photo_consent=consent,
        **kw,
    )


def _count(db_session, model):
    return db_session.scalar(select(func.count()).select_from(model))


# --- making one ---------------------------------------------------------------------------------


def test_a_setup_makes_the_elder_their_memberships_the_row_and_a_live_claim(db_session):
    setter = _user(db_session)
    one = _circle(db_session, setter, "One", members=[setter])
    two = _circle(db_session, setter, "Two", kind="announcement", members=[setter])
    before = datetime.now(UTC)

    result = _setup(db_session, setter, [one, two])
    db_session.commit()

    assert result.created is True and result.circle_ids == [one.id, two.id]
    elder = db_session.get(DbUser, result.elder_id)
    assert (elder.name, elder.role, elder.preferred_language) == ("Lakshmi", "elder", "te")
    assert elder.photo is None
    joined = db_session.execute(
        select(Membership.circle_id, Membership.role).where(Membership.user_id == elder.id)
    ).all()
    assert sorted(joined) == sorted([(one.id, "member"), (two.id, "member")])
    row = db_session.get(FamilySetup, elder.id)
    assert row.set_up_by == setter.id and row.photo_consent_at is not None
    assert before - timedelta(seconds=5) <= row.photo_consent_at <= datetime.now(UTC)
    assert (
        before + CLAIM_TTL - timedelta(minutes=1)
        < result.expires_at
        <= datetime.now(UTC) + CLAIM_TTL
    )
    assert redeem_claim(db_session, result.code) == elder.id


def test_without_consent_no_consent_time_is_recorded(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    result = _setup(db_session, setter, [circle], consent=False)
    db_session.commit()
    assert db_session.get(FamilySetup, result.elder_id).photo_consent_at is None


def test_only_a_hash_of_the_code_is_kept(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    result = _setup(db_session, setter, [circle])
    db_session.commit()
    claim = db_session.get(MemberClaim, result.elder_id)
    assert claim.code_hash == hash_code(result.code) and result.code not in claim.code_hash


def test_the_setup_is_not_committed_by_the_store(db_session, engine):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    result = _setup(db_session, setter, [circle], name="Not yet")
    with Session(engine) as other:
        assert other.get(DbUser, result.elder_id) is None, (
            "visible only inside the caller's transaction"
        )
    db_session.rollback()
    assert db_session.get(DbUser, result.elder_id) is None


# --- the setter's own circles -------------------------------------------------------------------


def test_a_circle_the_setter_is_not_in_is_refused_and_nothing_is_stored(db_session):
    setter, other = _user(db_session), _user(db_session, "Other")
    mine = _circle(db_session, setter, "Mine", members=[setter])
    theirs = _circle(db_session, other, "Theirs", members=[other])
    users_before, claims_before = _count(db_session, DbUser), _count(db_session, MemberClaim)

    with pytest.raises(NotYourCircle):
        _setup(db_session, setter, [mine, theirs])

    assert (_count(db_session, DbUser), _count(db_session, MemberClaim)) == (
        users_before,
        claims_before,
    )
    assert _count(db_session, FamilySetup) == 0
    assert (
        db_session.scalar(
            select(func.count()).select_from(Membership).where(Membership.circle_id == mine.id)
        )
        == 1
    )


def test_a_circle_that_does_not_exist_looks_the_same_as_one_that_is_not_yours(db_session):
    setter = _user(db_session)
    mine = _circle(db_session, setter, members=[setter])
    ghost = Circle(id=uuid.uuid4(), name="ghost", created_by=setter.id)
    with pytest.raises(NotYourCircle):
        _setup(db_session, setter, [mine, ghost])
    assert _count(db_session, FamilySetup) == 0


def test_at_least_one_circle_must_be_a_group_circle(db_session):
    setter = _user(db_session)
    news = _circle(db_session, setter, "News", kind="announcement", members=[setter])
    with pytest.raises(NoGroupCircle):
        _setup(db_session, setter, [news])
    assert _count(db_session, FamilySetup) == 0
    group = _circle(db_session, setter, "Group", members=[setter])
    assert _setup(db_session, setter, [news, group]).created is True


# --- a failure half way leaves nothing ----------------------------------------------------------


def test_a_failure_half_way_through_leaves_no_user_behind(db_session, engine, monkeypatch):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    users_before = _count(db_session, DbUser)

    def explode(*args, **kwargs):
        raise RuntimeError("the claim could not be written")

    # the last step: the user, the memberships and the family_setups row are already written by now
    monkeypatch.setattr(family_store, "issue_claim", explode)
    with pytest.raises(RuntimeError):
        _setup(db_session, setter, [circle], name="Half way")

    # without any rollback by the caller: the store itself took its own work back
    assert _count(db_session, DbUser) == users_before
    assert (
        db_session.scalar(select(func.count()).select_from(DbUser).where(DbUser.name == "Half way"))
        == 0
    )
    assert _count(db_session, FamilySetup) == 0
    assert (
        db_session.scalar(
            select(func.count()).select_from(Membership).where(Membership.circle_id == circle.id)
        )
        == 1
    )
    db_session.rollback()
    with Session(engine) as other:
        assert (
            other.scalar(select(func.count()).select_from(DbUser).where(DbUser.name == "Half way"))
            == 0
        )
        assert other.scalar(select(func.count()).select_from(FamilySetup)) == 0
        assert other.scalar(select(func.count()).select_from(MemberClaim)) == 0


# --- a retry is the same elder ------------------------------------------------------------------


def test_the_same_request_id_from_the_same_person_is_the_same_elder_with_a_fresh_code(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    request_id = uuid.uuid4()
    first = _setup(db_session, setter, [circle], request_id=request_id)
    db_session.commit()

    again = _setup(db_session, setter, [circle], request_id=request_id, name="A different spelling")
    db_session.commit()

    assert again.created is False and again.elder_id == first.elder_id
    assert again.code != first.code and again.expires_at == first.expires_at
    assert _count(db_session, FamilySetup) == 1 and _count(db_session, DbUser) == 2
    assert db_session.get(DbUser, first.elder_id).name == "Lakshmi", "a retry never edits the elder"
    assert redeem_claim(db_session, first.code) is None
    assert redeem_claim(db_session, again.code) == first.elder_id


def test_the_same_request_id_from_another_person_is_another_elder(db_session):
    one, two = _user(db_session, "One"), _user(db_session, "Two")
    circle = _circle(db_session, one, members=[one, two])
    request_id = uuid.uuid4()
    a = _setup(db_session, one, [circle], request_id=request_id)
    b = _setup(db_session, two, [circle], request_id=request_id)
    db_session.commit()
    assert a.elder_id != b.elder_id and a.created and b.created


def test_once_the_elder_has_signed_in_a_retry_cannot_bring_a_code_back(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    request_id = uuid.uuid4()
    first = _setup(db_session, setter, [circle], request_id=request_id)
    db_session.commit()
    assert redeem_claim(db_session, first.code) == first.elder_id
    db_session.commit()

    with pytest.raises(ClaimUnavailable) as err:
        _setup(db_session, setter, [circle], request_id=request_id)
    assert "admin" in str(err.value).lower()
    db_session.rollback()
    assert _count(db_session, MemberClaim) == 0 and _count(db_session, DbUser) == 2


def test_a_double_tap_racing_itself_makes_one_elder(db_session, engine):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    request_id = uuid.uuid4()
    barrier = threading.Barrier(2)
    results, errors = [], []

    def tap():
        try:
            with Session(engine) as session:
                barrier.wait(timeout=10)
                result = create_setup(
                    session,
                    set_up_by=setter.id,
                    client_request_id=request_id,
                    name="Lakshmi",
                    preferred_language="te",
                    circle_ids=[circle.id],
                    photo_consent=True,
                )
                time.sleep(0.2)  # hold the transaction open so the other one really waits on it
                session.commit()
                results.append(result)
        except Exception as exc:  # noqa: BLE001 - collected and asserted on below
            errors.append(exc)

    threads = [threading.Thread(target=tap) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert len(results) == 2 and results[0].elder_id == results[1].elder_id
    assert sorted(r.created for r in results) == [False, True]
    db_session.expire_all()
    assert _count(db_session, FamilySetup) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(DbUser).where(DbUser.name == "Lakshmi"))
        == 1
    )
    assert _count(db_session, MemberClaim) == 1
    codes = [r.code for r in results]
    redeemed = [redeem_claim(db_session, c) for c in codes]
    assert [r for r in redeemed if r] == [results[0].elder_id], (
        "exactly one of the two codes still works"
    )


# --- renewing -----------------------------------------------------------------------------------


def _made(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    result = _setup(db_session, setter, [circle])
    db_session.commit()
    return setter, result


def test_a_renewal_replaces_the_code_and_never_extends_it(db_session):
    _, first = _made(db_session)
    code, expires_at = renew_claim(
        db_session, first.elder_id, now=datetime.now(UTC) + timedelta(days=3)
    )
    db_session.commit()
    assert code != first.code and expires_at == first.expires_at
    assert redeem_claim(db_session, first.code) is None
    assert redeem_claim(db_session, code) == first.elder_id


def test_a_renewal_after_sign_in_is_refused(db_session):
    _, first = _made(db_session)
    assert redeem_claim(db_session, first.code) == first.elder_id
    db_session.commit()
    with pytest.raises(ClaimUnavailable):
        renew_claim(db_session, first.elder_id)


def test_a_renewal_after_expiry_is_refused(db_session):
    _, first = _made(db_session)
    with pytest.raises(ClaimUnavailable):
        renew_claim(db_session, first.elder_id, now=first.expires_at + timedelta(seconds=1))
    assert (
        redeem_claim(db_session, first.code, now=first.expires_at - timedelta(seconds=1))
        == first.elder_id
    )


def test_a_renewal_for_nobody_is_refused(db_session):
    with pytest.raises(ClaimUnavailable):
        renew_claim(db_session, uuid.uuid4())


def test_a_renewal_is_one_update_and_never_inserts_a_code(db_session, monkeypatch):
    """issue_claim would INSERT ... ON CONFLICT and so bring a claim back for someone who has used
    theirs. The store must not go through it."""
    _, first = _made(db_session)

    def forbidden(*args, **kwargs):
        raise AssertionError("renew_claim must not call issue_claim")

    monkeypatch.setattr(family_store, "issue_claim", forbidden)
    monkeypatch.setattr("app.db.claims.issue_claim", forbidden)
    code, _ = renew_claim(db_session, first.elder_id)
    db_session.commit()
    assert redeem_claim(db_session, code) == first.elder_id


def test_a_renewal_waiting_on_a_redemption_finds_nothing_and_says_so(db_session, engine):
    _, first = _made(db_session)
    outcome = {}

    def renew():
        with Session(engine) as session:
            try:
                outcome["value"] = renew_claim(session, first.elder_id)
                session.commit()
            except ClaimUnavailable as exc:
                outcome["value"] = exc

    with Session(engine) as redeemer:
        assert (
            redeem_claim(redeemer, first.code) == first.elder_id
        )  # takes the row's lock, not committed
        thread = threading.Thread(target=renew)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "the renewal is waiting on the redemption's lock"
        redeemer.commit()
    thread.join(timeout=15)

    assert isinstance(outcome["value"], ClaimUnavailable)
    db_session.expire_all()
    assert _count(db_session, MemberClaim) == 0, "no code was brought back"


def test_a_redemption_waiting_on_a_renewal_loses_because_the_code_changed(db_session, engine):
    _, first = _made(db_session)
    outcome = {}

    def redeem():
        with Session(engine) as session:
            outcome["value"] = redeem_claim(session, first.code)
            session.commit()

    with Session(engine) as renewer:
        new_code, _ = renew_claim(renewer, first.elder_id)  # takes the row's lock, not committed
        thread = threading.Thread(target=redeem)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "the redemption is waiting on the renewal's lock"
        renewer.commit()
    thread.join(timeout=15)

    assert outcome["value"] is None, "the old code no longer opens anything"
    assert redeem_claim(db_session, new_code) == first.elder_id


# --- an admin's new code is not the family's to replace ------------------------------------------


def _admins_code(session, elder_id):
    """What `POST /admin/users/{id}/claim` does: a new code for this person (a new phone, say)."""
    code, _ = issue_claim(session, elder_id)
    session.commit()
    return code


@pytest.mark.parametrize("signed_in_first", [True, False])
def test_a_renewal_never_replaces_an_admins_code(db_session, signed_in_first):
    _, first = _made(db_session)
    if signed_in_first:
        assert redeem_claim(db_session, first.code) == first.elder_id
        db_session.commit()
    admins = _admins_code(db_session, first.elder_id)

    with pytest.raises(ClaimUnavailable):
        renew_claim(db_session, first.elder_id)
    db_session.rollback()

    assert redeem_claim(db_session, admins) == first.elder_id, "the admin's code still works"


def test_a_retry_of_the_setup_never_replaces_an_admins_code(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    request_id = uuid.uuid4()
    first = _setup(db_session, setter, [circle], request_id=request_id)
    db_session.commit()
    admins = _admins_code(db_session, first.elder_id)

    with pytest.raises(ClaimUnavailable):
        _setup(db_session, setter, [circle], request_id=request_id)
    db_session.rollback()

    assert redeem_claim(db_session, admins) == first.elder_id


def test_a_renewal_waiting_on_an_admins_new_code_finds_nothing(db_session, engine):
    _, first = _made(db_session)
    outcome = {}

    def renew():
        with Session(engine) as session:
            try:
                outcome["value"] = renew_claim(session, first.elder_id)
                session.commit()
            except ClaimUnavailable as exc:
                outcome["value"] = exc

    with Session(engine) as admin:
        admins, _ = issue_claim(admin, first.elder_id)  # takes the row's lock, not committed
        thread = threading.Thread(target=renew)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "the renewal is waiting on the admin's lock"
        admin.commit()
    thread.join(timeout=15)

    assert isinstance(outcome["value"], ClaimUnavailable)
    assert redeem_claim(db_session, admins) == first.elder_id


def test_the_setups_own_code_is_open_until_it_is_used_or_replaced(db_session):
    _, used = _made(db_session)
    assert family_store.holds_setup_claim(db_session, used.elder_id)
    renew_claim(db_session, used.elder_id)
    db_session.commit()
    assert family_store.holds_setup_claim(db_session, used.elder_id), "renewing keeps it ours"
    _admins_code(db_session, used.elder_id)
    assert not family_store.holds_setup_claim(db_session, used.elder_id)

    _, signed_in = _made(db_session)
    redeem_claim(db_session, signed_in.code)
    db_session.commit()
    assert not family_store.holds_setup_claim(db_session, signed_in.elder_id)


def test_the_daily_limit_stops_a_new_elder_but_never_a_retry(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    first_id = uuid.uuid4()
    _setup(db_session, setter, [circle], request_id=first_id, daily_limit=2)
    _setup(db_session, setter, [circle], daily_limit=2)
    db_session.commit()
    before = _count(db_session, DbUser)

    with pytest.raises(DailyLimitReached):
        _setup(db_session, setter, [circle], daily_limit=2)
    assert _count(db_session, DbUser) == before

    again = _setup(db_session, setter, [circle], request_id=first_id, daily_limit=2)
    assert again.created is False, "a double tap is not a third person"


def test_a_setup_older_than_a_day_does_not_count_against_the_limit(db_session):
    setter = _user(db_session)
    circle = _circle(db_session, setter, members=[setter])
    long_ago = datetime.now(UTC) - timedelta(days=1, minutes=1)
    _setup(db_session, setter, [circle], now=long_ago, daily_limit=1)
    db_session.commit()
    assert _setup(db_session, setter, [circle], daily_limit=1).created is True


# --- the daily limit's count, and what deleting people does -------------------------------------


def test_setups_since_counts_one_persons_setups_in_a_window(db_session):
    one, two = _user(db_session, "One"), _user(db_session, "Two")
    circle = _circle(db_session, one, members=[one, two])
    for _ in range(3):
        _setup(db_session, one, [circle])
    _setup(db_session, two, [circle])
    db_session.commit()
    now = datetime.now(UTC)
    assert setups_since(db_session, one.id, now - timedelta(days=1)) == 3
    assert setups_since(db_session, two.id, now - timedelta(days=1)) == 1
    assert setups_since(db_session, one.id, now + timedelta(minutes=1)) == 0


def test_deleting_the_elder_removes_the_row_and_deleting_the_setter_keeps_it(db_session):
    setter = _user(db_session, "Setter")
    elder = _user(db_session, "Elder", role="elder")
    db_session.add(
        FamilySetup(elder_id=elder.id, set_up_by=setter.id, client_request_id=uuid.uuid4())
    )
    db_session.commit()

    db_session.delete(setter)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(FamilySetup, elder.id).set_up_by is None, (
        "the elder is not deleted with them"
    )

    db_session.delete(db_session.get(DbUser, elder.id))
    db_session.commit()
    assert _count(db_session, FamilySetup) == 0
