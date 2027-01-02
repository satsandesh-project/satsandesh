"""Appeals and the 72-hour quarantine (contracts/chat/appeals.py): the routes, the clock, the purge.

Written to the contract's rules: only the author appeals, once, inside the 72 hours, a held or
blocked message only; a moderator or admin resolves it, once; an overturned appeal delivers the
message; the sender is told in their own language and never who decided; and past the 72 hours the
original is deleted unless an appeal is open.
"""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.appeals import AppealOut, AppealQueueOut, AppealResolveOut
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

import app.quarantine as quarantine_module
import app.ws as ws_module
from app.db.models import Appeal, MediaObject, Message
from app.db.models import User as DbUser
from app.db.moderation import list_moderation_events, record_moderation_event
from app.db.repository import create_media_object, create_message, set_message_status
from app.media_storage import get_media_storage
from app.quarantine import purge_expired_quarantine
from app.retention import sweep_expired_media


def _user(db_session, name, role="elder", language="te"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.flush()
    return user


def _held(db_session, *, status="blocked", author=None, kind="text"):
    """A message the pipeline has ruled on: held or blocked, with its classifier event."""
    author = author or _user(db_session, "Author")
    target = _user(db_session, "Target", language="hi")
    media_kwargs = {}
    if kind == "voice":
        media, _ = create_media_object(
            db_session,
            media_id=uuid.uuid4(),
            author_id=author.id,
            format="webm_opus",
            sha256_hex=uuid.uuid4().hex,
            size_bytes=10,
            duration_ms=4200,
        )
        get_media_storage().put(str(media.id), b"voice")
        media_kwargs = {
            "original_media_ref": f"media:{media.id}",
            "media_object_id": media.id,
            "media_format": "webm_opus",
            "media_duration_ms": 4200,
        }
    message = create_message(
        db_session,
        author_id=author.id,
        target_type="user",
        target_user_id=target.id,
        kind=kind,
        text="ఈ రోజు సత్సంగం?" if kind == "text" else None,
        source_lang="te",
        client_msg_id=uuid.uuid4(),
        undo_expires_at=datetime.now(UTC) - timedelta(seconds=5),
        **media_kwargs,
    )
    db_session.commit()
    message_id = message.id
    record_moderation_event(
        db_session,
        message_id=message_id,
        actor_kind="classifier",
        label="E_HARMFUL" if status == "blocked" else "D_DISPUTATIONAL",
        action="BLOCK" if status == "blocked" else "HOLD",
        rationale="Mock.",
        policy_version="policy@2026-09-22",
        confidence=0.9,
        model_version="qwen",
        notice_text="ఈ సందేశం పంపబడలేదు.",
        notice_language="te",
    )
    set_message_status(db_session, message_id, new_status=status, expected="pending")
    db_session.commit()
    return message_id, author, target


def _age(db_session, message_id, *, hours):
    """Pretend the hold happened `hours` ago."""
    db_session.execute(
        update(Message)
        .where(Message.id == message_id)
        .values(quarantine_until=datetime.now(UTC) - timedelta(hours=hours))
    )
    db_session.commit()


@pytest.fixture
def moderator(db_session):
    mod = _user(db_session, "Moderator", role="moderator")
    db_session.commit()
    return mod


@pytest.fixture
def frames(monkeypatch):
    sent = []

    async def capture(recipients, frame, exclude=None):
        sent.append((list(recipients), frame))

    monkeypatch.setattr(ws_module.manager, "broadcast", capture)
    return sent


@pytest.fixture
def purge_session(engine, monkeypatch):
    monkeypatch.setattr(
        quarantine_module,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )


def _appeal(client, message_id, reason="I meant no harm"):
    return client.post(f"/messages/{message_id}/appeal", json={"reason": reason})


# --- the clock ---------------------------------------------------------------------------------


def test_a_message_becomes_quarantined_for_72_hours_when_held_or_blocked(db_session):
    for status in ("held", "blocked"):
        message_id, _, _ = _held(db_session, status=status)
        message = db_session.get(Message, message_id)
        db_session.refresh(message)
        left = message.quarantine_until - datetime.now(UTC)
        assert timedelta(hours=71, minutes=55) < left <= timedelta(hours=72)


def test_releasing_clears_the_quarantine(db_session):
    message_id, _, _ = _held(db_session)
    set_message_status(db_session, message_id, new_status="sent", expected="blocked")
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Message, message_id).quarantine_until is None


# --- appealing ---------------------------------------------------------------------------------


def test_the_author_appeals_a_blocked_message(client, db_session, login_as):
    message_id, author, _ = _held(db_session)
    login_as(author)

    resp = _appeal(client, message_id)

    assert resp.status_code == 201
    out = AppealOut.model_validate(resp.json())
    assert out.status.value == "open" and out.outcome_notice is None
    assert str(out.message_id) == str(message_id)


def test_a_held_message_can_be_appealed_too(client, db_session, login_as):
    message_id, author, _ = _held(db_session, status="held")
    login_as(author)
    assert _appeal(client, message_id).status_code == 201


def test_only_one_appeal_per_message(client, db_session, login_as):
    message_id, author, _ = _held(db_session)
    login_as(author)
    assert _appeal(client, message_id).status_code == 201
    assert _appeal(client, message_id).status_code == 409


def test_someone_elses_message_is_a_404_not_a_403(client, db_session, login_as):
    message_id, _, target = _held(db_session)
    login_as(target)
    assert _appeal(client, message_id).status_code == 404
    assert client.get(f"/messages/{message_id}/appeal").status_code == 404
    assert _appeal(client, uuid.uuid4()).status_code == 404


def test_an_ordinary_message_cannot_be_appealed(client, db_session, login_as):
    message_id, author, _ = _held(db_session)
    set_message_status(db_session, message_id, new_status="sent", expected="blocked")
    db_session.commit()
    login_as(author)
    assert _appeal(client, message_id).status_code == 409


def test_after_72_hours_an_appeal_is_refused(client, db_session, login_as):
    message_id, author, _ = _held(db_session)
    _age(db_session, message_id, hours=1)
    login_as(author)
    assert _appeal(client, message_id).status_code == 409


@pytest.mark.parametrize("reason", ["", "x" * 1001])
def test_a_reason_is_needed_and_bounded(client, db_session, login_as, reason):
    message_id, author, _ = _held(db_session)
    login_as(author)
    assert _appeal(client, message_id, reason).status_code == 422


def test_the_author_reads_their_appeal_and_the_clock_on_their_own_message(
    client, db_session, login_as
):
    message_id, author, target = _held(db_session)
    login_as(author)
    _appeal(client, message_id)

    mine = client.get(f"/messages/{message_id}/appeal").json()
    thread = client.get(
        "/messages", params={"target_type": "user", "target_id": str(target.id)}
    ).json()

    assert mine["status"] == "open"
    (row,) = [m for m in thread["messages"] if m["id"] == str(message_id)]
    assert row["appeal_status"] == "open" and row["quarantine_until"] is not None


def test_nobody_else_sees_the_clock_or_the_appeal_on_a_message(client, db_session, login_as):
    message_id, author, target = _held(db_session)
    set_message_status(db_session, message_id, new_status="held", expected="blocked")
    db_session.commit()
    login_as(target)

    thread = client.get(
        "/messages", params={"target_type": "user", "target_id": str(author.id)}
    ).json()

    assert all(
        m["quarantine_until"] is None and m["appeal_status"] is None for m in thread["messages"]
    )


# --- the console -------------------------------------------------------------------------------


def test_an_elder_is_refused_the_console_routes(client, db_session, login_as):
    message_id, author, _ = _held(db_session)
    login_as(author)
    _appeal(client, message_id)

    assert client.get("/moderation/appeals").status_code == 403
    resp = client.post(f"/moderation/appeals/{uuid.uuid4()}/resolve", json={"outcome": "upheld"})
    assert resp.status_code == 403


def test_the_queue_lists_open_appeals_with_the_message(client, db_session, login_as, moderator):
    message_id, author, _ = _held(db_session)
    login_as(author)
    _appeal(client, message_id)
    login_as(moderator)

    out = AppealQueueOut.model_validate(client.get("/moderation/appeals").json())

    (item,) = out.items
    assert str(item.message.message_id) == str(message_id)
    assert item.message.original_text == "ఈ రోజు సత్సంగం?"
    assert (
        item.appeal.reason == "I meant no harm" and item.appeal.appellant_display_name == "Author"
    )
    assert client.get("/moderation/appeals?status=upheld").json()["items"] == []


def _open_appeal(client, db_session, login_as, **held):
    message_id, author, target = _held(db_session, **held)
    login_as(author)
    appeal_id = _appeal(client, message_id).json()["id"]
    return message_id, author, target, appeal_id


def test_overturning_delivers_the_message_and_tells_the_sender(
    client, db_session, login_as, moderator, frames
):
    message_id, author, target, appeal_id = _open_appeal(client, db_session, login_as)
    login_as(moderator)

    resp = client.post(
        f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "overturned", "note": "fine"}
    )

    assert resp.status_code == 200, resp.text
    out = AppealResolveOut.model_validate(resp.json())
    assert out.message_status == "sent" and out.notice_sent is True
    assert out.appeal.resolved_by == moderator.id and out.appeal.resolution_note == "fine"
    db_session.expire_all()
    assert db_session.get(Message, message_id).status == "sent"
    assert db_session.get(Message, message_id).quarantine_until is None
    types = [(recipients, frame["type"]) for recipients, frame in frames]
    assert any(t == "message.new" and str(target.id) in r for r, t in types)
    assert any(t == "message.status" and r == [str(author.id)] for r, t in types)
    trail = list_moderation_events(db_session, message_id)
    assert trail[-1].actor_kind == "moderator" and trail[-1].action == "ALLOW"
    assert trail[-1].note == "fine"

    login_as(author)
    told = client.get(f"/messages/{message_id}/appeal").json()
    assert told["status"] == "overturned" and told["outcome_notice"]
    assert told["outcome_notice_language"] == "te"
    assert "resolved_by" not in told and "resolution_note" not in told


def test_upholding_leaves_it_blocked_keeps_the_clock_and_tells_the_sender(
    client, db_session, login_as, moderator, frames
):
    message_id, author, target, appeal_id = _open_appeal(client, db_session, login_as)
    before = db_session.get(Message, message_id).quarantine_until
    login_as(moderator)

    resp = client.post(f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "upheld"})

    assert resp.status_code == 200 and resp.json()["message_status"] == "blocked"
    db_session.expire_all()
    message = db_session.get(Message, message_id)
    assert message.status == "blocked" and message.quarantine_until == before
    assert not any(frame["type"] == "message.new" for _, frame in frames)
    login_as(author)
    thread = client.get(
        "/messages", params={"target_type": "user", "target_id": str(target.id)}
    ).json()
    (row,) = [m for m in thread["messages"] if m["id"] == str(message_id)]
    assert row["appeal_status"] == "upheld"
    assert row["moderation_notice"] == "సమీక్ష తర్వాత కూడా ఈ సందేశం పంపబడదు."


def test_the_outcome_is_in_the_senders_own_language(client, db_session, login_as, moderator):
    author = _user(db_session, "Hindi speaker", language="hi")
    message_id, _, _, appeal_id = _open_appeal(client, db_session, login_as, author=author)
    login_as(moderator)
    client.post(f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "upheld"})
    login_as(author)

    assert client.get(f"/messages/{message_id}/appeal").json()["outcome_notice_language"] == "hi"


def test_an_appeal_is_resolved_once(client, db_session, login_as, moderator):
    _, _, _, appeal_id = _open_appeal(client, db_session, login_as)
    login_as(moderator)
    url = f"/moderation/appeals/{appeal_id}/resolve"
    assert client.post(url, json={"outcome": "upheld"}).status_code == 200
    assert client.post(url, json={"outcome": "overturned"}).status_code == 409
    assert (
        client.post(
            f"/moderation/appeals/{uuid.uuid4()}/resolve", json={"outcome": "upheld"}
        ).status_code
        == 404
    )
    assert client.post(url, json={"outcome": "maybe"}).status_code == 422


def test_releasing_a_message_under_appeal_answers_the_appeal(
    client, db_session, login_as, moderator, frames
):
    message_id, _, _, appeal_id = _open_appeal(client, db_session, login_as)
    login_as(moderator)

    assert client.post(f"/moderation/messages/{message_id}/release", json={}).status_code == 200

    db_session.expire_all()
    appeal = db_session.get(Appeal, uuid.UUID(appeal_id))
    assert appeal.status == "overturned" and appeal.resolved_by == moderator.id
    assert appeal.outcome_notice


# --- the end of the quarantine -----------------------------------------------------------------


def _purged(db_session, message_id):
    db_session.expire_all()
    return db_session.get(Message, message_id).purged_at is not None


def test_an_unappealed_message_is_purged_after_72_hours(db_session, purge_session):
    message_id, _, _ = _held(db_session, kind="voice")
    media_id = db_session.get(Message, message_id).media_object_id
    _age(db_session, message_id, hours=1)

    assert purge_expired_quarantine() == [str(message_id)]

    db_session.expire_all()
    message = db_session.get(Message, message_id)
    assert message.purged_at is not None and message.deleted_at is not None
    assert message.text is None and message.media_object_id is None
    assert message.original_media_ref is None and message.transcript is None
    assert db_session.get(MediaObject, media_id) is None
    assert get_media_storage().get(str(media_id)) is None
    trail = list_moderation_events(db_session, message_id)
    assert trail[-1].actor_kind == "system" and "72 hours" in trail[-1].rationale
    assert [e.action for e in trail][:1] == ["BLOCK"], "the trail itself is kept"


def test_a_held_message_nobody_reviewed_is_purged_too(db_session, purge_session):
    message_id, _, _ = _held(db_session, status="held")
    _age(db_session, message_id, hours=1)
    purge_expired_quarantine()
    assert _purged(db_session, message_id)


def test_inside_the_72_hours_nothing_is_purged(db_session, purge_session):
    message_id, _, _ = _held(db_session)
    assert purge_expired_quarantine() == []
    assert not _purged(db_session, message_id)


def test_an_open_appeal_keeps_the_original_a_closed_one_does_not(
    client, db_session, login_as, moderator, purge_session
):
    message_id, _, _, appeal_id = _open_appeal(client, db_session, login_as)
    _age(db_session, message_id, hours=1)

    assert purge_expired_quarantine() == []
    assert not _purged(db_session, message_id)

    login_as(moderator)
    client.post(f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "upheld"})
    assert purge_expired_quarantine() == [str(message_id)]


def test_an_overturned_message_is_never_purged(
    client, db_session, login_as, moderator, purge_session, frames
):
    message_id, _, _, appeal_id = _open_appeal(client, db_session, login_as)
    login_as(moderator)
    client.post(f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "overturned"})

    assert purge_expired_quarantine(now=datetime.now(UTC) + timedelta(days=30)) == []
    assert not _purged(db_session, message_id)


def test_the_purged_message_leaves_the_review_queue_and_every_list(
    client, db_session, login_as, moderator, purge_session
):
    message_id, _, _ = _held(db_session, status="held")
    _age(db_session, message_id, hours=1)
    purge_expired_quarantine()
    login_as(moderator)
    assert client.get("/moderation/queue").json()["items"] == []


def test_the_30_day_media_sweep_spares_the_audio_of_a_message_under_appeal(
    client, db_session, login_as, purge_session
):
    message_id, _, _, _ = _open_appeal(client, db_session, login_as, kind="voice")
    media_id = db_session.get(Message, message_id).media_object_id
    db_session.execute(
        update(MediaObject)
        .where(MediaObject.id == media_id)
        .values(created_at=datetime.now(UTC) - timedelta(days=90))
    )
    db_session.commit()
    swept = sweep_expired_media(retention_days=30)
    assert str(media_id) not in swept
    assert db_session.scalar(select(MediaObject.id).where(MediaObject.id == media_id)) == media_id


# --- the purge against everyone else (review of #265) ------------------------------------------


def _between_find_and_purge(monkeypatch, meanwhile):
    """Run `meanwhile` after the purge has picked its messages and before it deletes any."""
    find = quarantine_module.find_quarantine_expired

    def find_then(session, **kwargs):
        found = find(session, **kwargs)
        meanwhile()
        return found

    monkeypatch.setattr(quarantine_module, "find_quarantine_expired", find_then)


def _intact(db_session, message_id):
    db_session.expire_all()
    message = db_session.get(Message, message_id)
    return message.purged_at is None and message.deleted_at is None and message.text is not None


def test_a_release_between_finding_and_purging_keeps_the_content(
    db_session, engine, purge_session, monkeypatch
):
    message_id, _, _ = _held(db_session, status="held")
    _age(db_session, message_id, hours=1)

    def release():
        with Session(engine) as other:
            assert set_message_status(other, message_id, new_status="sent", expected="held")
            other.commit()

    _between_find_and_purge(monkeypatch, release)

    assert purge_expired_quarantine() == []
    assert _intact(db_session, message_id)
    assert db_session.get(Message, message_id).status == "sent"


def test_an_appeal_between_finding_and_purging_keeps_the_content(
    db_session, engine, purge_session, monkeypatch
):
    message_id, author, _ = _held(db_session)
    author_id = author.id
    _age(db_session, message_id, hours=1)

    def appeal():
        with Session(engine) as other:
            other.add(Appeal(message_id=message_id, appellant_id=author_id, reason="please"))
            other.commit()

    _between_find_and_purge(monkeypatch, appeal)

    assert purge_expired_quarantine() == []
    assert _intact(db_session, message_id)


def test_a_message_someone_is_writing_to_is_left_for_the_next_sweep(
    db_session, engine, purge_session
):
    message_id, _, _ = _held(db_session)
    _age(db_session, message_id, hours=1)

    swept = []
    with Session(engine) as other:
        other.scalars(select(Message).where(Message.id == message_id).with_for_update()).one()
        sweep = threading.Thread(target=lambda: swept.append(purge_expired_quarantine()))
        sweep.start()
        sweep.join(timeout=10)
        waited = sweep.is_alive()
        other.rollback()
    sweep.join(timeout=10)
    assert not waited and swept == [[]], "the sweep must skip a locked row, not wait for it"

    assert purge_expired_quarantine() == [str(message_id)]


def test_a_purged_message_can_never_be_released(db_session, purge_session):
    """The purge leaves the status as it was, so a release that was waiting would still match it."""
    message_id, _, _ = _held(db_session, status="held")
    _age(db_session, message_id, hours=1)
    purge_expired_quarantine()

    assert not set_message_status(db_session, message_id, new_status="sent", expected="held")
    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(Message, message_id).status == "held"


def test_an_appeal_on_a_message_whose_content_is_gone_cannot_be_overturned(
    client, db_session, login_as, moderator, frames
):
    message_id, _, _, appeal_id = _open_appeal(client, db_session, login_as)
    db_session.execute(
        update(Message)
        .where(Message.id == message_id)
        .values(text=None, purged_at=datetime.now(UTC), deleted_at=datetime.now(UTC))
    )
    db_session.commit()
    login_as(moderator)
    frames.clear()

    for outcome in ("overturned", "upheld"):
        url = f"/moderation/appeals/{appeal_id}/resolve"
        resp = client.post(url, json={"outcome": outcome})
        assert resp.status_code == 409, resp.text
        assert "content was deleted" in resp.json()["detail"]

    db_session.expire_all()
    assert db_session.get(Message, message_id).status == "blocked"
    assert db_session.get(Appeal, uuid.UUID(appeal_id)).status == "open"
    assert frames == []  # nothing was delivered to anyone


def _call_while_the_purge_holds_the_row(engine, message_id, call):
    """Another transaction deletes the content and holds the row; `call` must WAIT for it, then see
    what it did. Returns the call's response."""
    result = {}
    with Session(engine) as other:
        other.execute(
            update(Message)
            .where(Message.id == message_id)
            .values(text=None, purged_at=datetime.now(UTC), deleted_at=datetime.now(UTC))
        )
        thread = threading.Thread(target=lambda: result.update(response=call()))
        thread.start()
        thread.join(timeout=1.0)
        assert thread.is_alive(), "it did not wait for the row: it decided on stale data"
        other.commit()
    thread.join(timeout=10)
    return result["response"]


def test_an_appeal_waits_for_a_purge_under_way_and_is_then_refused(
    client, db_session, engine, login_as
):
    message_id, author, _ = _held(db_session)
    login_as(author)

    response = _call_while_the_purge_holds_the_row(
        engine, message_id, lambda: _appeal(client, message_id)
    )

    assert response.status_code == 409
    db_session.expire_all()
    assert db_session.scalar(select(Appeal.id)) is None


def test_resolving_waits_for_a_purge_under_way_and_is_then_refused(
    client, db_session, engine, login_as, moderator
):
    message_id, _, _, appeal_id = _open_appeal(client, db_session, login_as)
    login_as(moderator)

    response = _call_while_the_purge_holds_the_row(
        engine,
        message_id,
        lambda: client.post(
            f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "overturned"}
        ),
    )

    assert response.status_code == 409
    assert "content was deleted" in response.json()["detail"]


# --- whose appeal, and when the 72 hours start (M1's decisions on #265) -------------------------


@pytest.mark.parametrize("role", ["moderator", "admin"])
def test_nobody_decides_their_own_appeal(client, db_session, login_as, moderator, frames, role):
    author = _user(db_session, "Meena", role=role)
    message_id, author, _, appeal_id = _open_appeal(
        client, db_session, login_as, author=author, status="held"
    )
    frames.clear()

    attempts = [
        (f"/moderation/appeals/{appeal_id}/resolve", {"outcome": "overturned"}),
        (f"/moderation/appeals/{appeal_id}/resolve", {"outcome": "upheld"}),
        (f"/moderation/messages/{message_id}/release", {}),
        (f"/moderation/messages/{message_id}/block", {}),
    ]
    for url, body in attempts:
        resp = client.post(url, json=body)
        assert resp.status_code == 403, (url, resp.text)
        assert resp.json()["detail"] == "You cannot decide your own appeal"
    db_session.expire_all()
    assert db_session.get(Message, message_id).status == "held"
    assert db_session.get(Appeal, uuid.UUID(appeal_id)).status == "open"
    assert frames == []

    login_as(moderator)  # someone else can
    url = f"/moderation/appeals/{appeal_id}/resolve"
    assert client.post(url, json={"outcome": "overturned"}).status_code == 200


def test_a_later_block_starts_the_72_hours_again(client, db_session, login_as, moderator):
    message_id, _, _ = _held(db_session, status="held")
    _age(db_session, message_id, hours=-5)  # five hours left
    login_as(moderator)

    assert client.post(f"/moderation/messages/{message_id}/block", json={}).status_code == 200

    db_session.expire_all()
    left = db_session.get(Message, message_id).quarantine_until - datetime.now(UTC)
    assert timedelta(hours=71) < left <= timedelta(hours=72)


def _copy_of(db_session, message_id, author, *, status):
    """The same recording on a second message: uploads are one row per author and content."""
    original = db_session.get(Message, message_id)
    copy = create_message(
        db_session,
        author_id=author.id,
        target_type="user",
        target_user_id=original.target_user_id,
        kind="voice",
        source_lang="te",
        client_msg_id=uuid.uuid4(),
        undo_expires_at=datetime.now(UTC) - timedelta(seconds=5),
        original_media_ref=original.original_media_ref,
        media_object_id=original.media_object_id,
        media_format="webm_opus",
        media_duration_ms=4200,
    )
    db_session.commit()
    set_message_status(db_session, copy.id, new_status=status, expected="pending")
    db_session.commit()
    return copy.id


def _audio_exists(engine, media_id):
    with Session(engine) as fresh:
        row = fresh.get(MediaObject, media_id)
    stored = get_media_storage().get(str(media_id))
    assert (row is None) == (stored is None), "the row and the file must go together"
    return row is not None


def test_the_purge_keeps_audio_another_message_still_uses(db_session, engine, purge_session):
    message_id, author, _ = _held(db_session, kind="voice")
    media_id = db_session.get(Message, message_id).media_object_id
    sent_id = _copy_of(db_session, message_id, author, status="sent")
    _age(db_session, message_id, hours=1)

    assert str(message_id) in purge_expired_quarantine()

    assert _audio_exists(engine, media_id)
    with Session(engine) as fresh:
        assert fresh.get(Message, sent_id).media_object_id == media_id
        assert fresh.get(Message, message_id).media_object_id is None


def test_audio_shared_by_two_blocked_messages_goes_with_the_last(db_session, engine, purge_session):
    first, author, _ = _held(db_session, kind="voice")
    media_id = db_session.get(Message, first).media_object_id
    second = _copy_of(db_session, first, author, status="blocked")
    db_session.execute(
        update(Message)
        .where(Message.id == second)
        .values(quarantine_until=datetime.now(UTC) + timedelta(hours=1))
    )
    db_session.commit()
    _age(db_session, first, hours=1)

    assert purge_expired_quarantine() == [str(first)]
    assert _audio_exists(engine, media_id)

    _age(db_session, second, hours=1)
    assert purge_expired_quarantine() == [str(second)]
    assert not _audio_exists(engine, media_id)


def test_an_undone_copy_does_not_keep_blocked_audio(db_session, engine, purge_session):
    message_id, author, _ = _held(db_session, kind="voice")
    media_id = db_session.get(Message, message_id).media_object_id
    _copy_of(db_session, message_id, author, status="cancelled")
    _age(db_session, message_id, hours=1)

    purge_expired_quarantine()

    assert not _audio_exists(engine, media_id)


def test_the_queue_shows_the_servers_clock_after_an_appeal_is_upheld(
    client, db_session, login_as, moderator
):
    message_id, author, _ = _held(db_session, status="held")
    left = datetime.now(UTC) + timedelta(hours=10)
    db_session.execute(
        update(Message).where(Message.id == message_id).values(quarantine_until=left)
    )
    db_session.commit()
    login_as(author)
    appeal_id = _appeal(client, message_id).json()["id"]
    login_as(moderator)
    resp = client.post(f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "upheld"})
    assert resp.status_code == 200

    (item,) = client.get("/moderation/queue").json()["items"]

    assert datetime.fromisoformat(item["quarantine_until"]) == left
    # ...though counting from the event that now heads the message would give about 72 hours.
    newest = datetime.fromisoformat(item["latest_event"]["created_at"])
    assert newest + timedelta(hours=72) > left + timedelta(hours=60)


def test_the_purge_knows_every_column_that_points_at_media():
    """A new table that keeps audio must be added to app/quarantine.py's MEDIA_USES."""
    import app.db.satsang
    import app.db.satsang_questions
    import app.main  # noqa: F401  (every model the app uses)
    from app.db.base import Base

    pointing = {
        (table.name, column.name)
        for table in Base.metadata.tables.values()
        for column in table.columns
        if any(key.column.table.name == "media_objects" for key in column.foreign_keys)
    }
    known = {(use.class_.__tablename__, use.key) for use in quarantine_module.MEDIA_USES}
    assert pointing == known
