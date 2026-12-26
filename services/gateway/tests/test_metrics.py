"""GET /admin/metrics against seeded job and moderation tables."""

# pytest fixtures imported from test_pipeline look like redefinitions to ruff.

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.metrics import MetricsOut

from app import metrics
from app.db.models import Job, Message, ModerationEvent
from app.tokens import issue_token
from tests.test_pipeline import _user

NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def services_up(monkeypatch):
    monkeypatch.setattr(metrics, "is_ready", lambda url: True)
    monkeypatch.setattr(metrics.get_settings(), "PIPELINE_ENABLED", True)


def _by_key(db_session) -> dict:
    return {m.key: m for m in metrics.collect(db_session, now=NOW).metrics}


def _message(db_session, author, *, ago: timedelta, status="delivered", deleted=False):
    row = Message(
        client_msg_id=uuid.uuid4(),
        author_id=author.id,
        target_type="user",
        target_user_id=author.id,
        conversation_id=uuid.uuid4(),
        kind="text",
        text="Jai",
        status=status,
        created_at=NOW - ago,
        deleted_at=NOW if deleted else None,
    )
    db_session.add(row)
    db_session.flush()
    return row


def _event(db_session, message, *, ago, action="ALLOW", kind="classifier", actor=None):
    db_session.add(
        ModerationEvent(
            message_id=message.id,
            actor_kind=kind,
            actor_id=actor,
            label="A_DEVOTIONAL",
            action=action,
            rationale="test",
            policy_version="test",
            created_at=NOW - ago,
        )
    )
    db_session.flush()


def _job(db_session, status, *, due=timedelta(0), made=timedelta(0)):
    db_session.add(
        Job(
            job_type="process_message",
            payload={},
            status=status,
            next_attempt_at=NOW + due,
            created_at=NOW - made,
        )
    )
    db_session.flush()


def test_empty_tables(db_session):
    got = _by_key(db_session)

    assert (got["queue_depth"].value, got["queue_depth"].status) == (0, "green")
    assert got["p90_latency_seconds"].status == "no_data"
    assert got["p90_latency_seconds"].value is None
    assert got["auto_allow_percent"].status == "no_data"
    assert got["false_hold_percent"].status == "no_data"
    assert (got["oldest_hold_seconds"].value, got["oldest_hold_seconds"].status) == (0, "green")
    assert got["failed_jobs"].status == "green"
    assert metrics.collect(db_session, now=NOW).healthy is True


def test_queue_depth_leaves_out_later_finished_and_dead_jobs(db_session):
    _job(db_session, "running")
    _job(db_session, "queued", due=-timedelta(minutes=1))
    _job(db_session, "queued", due=timedelta(hours=3))
    _job(db_session, "done")
    _job(db_session, "dead")
    _job(db_session, "dead", made=timedelta(days=3))

    got = _by_key(db_session)

    assert got["queue_depth"].value == 2
    assert (got["failed_jobs"].value, got["failed_jobs"].status) == (1, "amber")


def test_latency_and_auto_allow_use_each_messages_first_verdict(db_session):
    person = _user(db_session, "A")
    hour = timedelta(hours=1)
    # 20 messages ruled on after 1..20 seconds; the last five were held.
    for seconds in range(1, 21):
        message = _message(db_session, person, ago=hour)
        action = "HOLD" if seconds > 15 else "ALLOW"
        _event(db_session, message, ago=hour - timedelta(seconds=seconds), action=action)
    # A later moderator release does not count again.
    mod = _user(db_session, "Mod", role="moderator")
    _event(db_session, message, ago=timedelta(minutes=1), kind="moderator", actor=mod.id)
    # Ruled on before the window: not counted.
    old = _message(db_session, person, ago=timedelta(days=3))
    _event(db_session, old, ago=timedelta(days=2))

    got = _by_key(db_session)

    assert (got["p90_latency_seconds"].value, got["p90_latency_seconds"].sample) == (18, 20)
    assert got["p90_latency_seconds"].status == "green"
    assert (got["auto_allow_percent"].value, got["auto_allow_percent"].status) == (75, "amber")


def test_false_hold_rate_needs_enough_reviews(db_session):
    person = _user(db_session, "A")
    mod = _user(db_session, "Mod", role="moderator")
    for index in range(20):
        message = _message(db_session, person, ago=timedelta(hours=2))
        _event(db_session, message, ago=timedelta(hours=2), action="HOLD")
        _event(
            db_session,
            message,
            ago=timedelta(hours=1),
            action="ALLOW" if index < 5 else "BLOCK",
            kind="moderator",
            actor=mod.id,
        )
        if index == 18:
            assert _by_key(db_session)["false_hold_percent"].status == "no_data"

    got = _by_key(db_session)["false_hold_percent"]

    assert (got.value, got.sample, got.status) == (25, 20, "amber")


def test_oldest_hold_is_measured_from_when_it_was_held(db_session):
    person = _user(db_session, "A")
    held = _message(db_session, person, ago=timedelta(days=9), status="held")
    _event(db_session, held, ago=timedelta(hours=30), action="HOLD")
    _message(db_session, person, ago=timedelta(days=20), status="held", deleted=True)
    _message(db_session, person, ago=timedelta(days=20), status="blocked")

    got = _by_key(db_session)["oldest_hold_seconds"]

    assert (got.value, got.sample, got.status) == (30 * 3600, 1, "red")


def test_a_service_that_is_down_or_moderation_off_needs_attention(db_session, monkeypatch):
    monkeypatch.setattr(metrics, "is_ready", lambda url: False)
    monkeypatch.setattr(metrics.get_settings(), "PIPELINE_ENABLED", False)

    out = metrics.collect(db_session, now=NOW)

    got = {m.key: m for m in out.metrics}
    assert got["ai_readiness"].status == "red" and got["ai_readiness"].value == 0
    assert got["moderation_enabled"].status == "red"
    assert out.healthy is False


def test_the_route_is_for_admins_with_a_signed_token(client, db_session):
    admin = _user(db_session, "Admin", role="admin")
    moderator = _user(db_session, "Mod", role="moderator")
    db_session.commit()

    def get(token):
        return client.get("/admin/metrics", headers={"Authorization": f"Bearer {token}"})

    ok = get(issue_token(admin.id))
    assert ok.status_code == 200, ok.text
    assert len(MetricsOut.model_validate(ok.json()).metrics) == 8
    assert get(issue_token(moderator.id)).status_code == 403
    assert get(str(admin.id)).status_code == 401
    assert client.get("/admin/metrics").status_code in (401, 403)
