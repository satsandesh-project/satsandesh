"""Thought for the Day (app/thoughts.py): drafts, rendering, publishing and delivery."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.ai.common import AudioFormat, AudioRef, DegradedMode, DegradedReason
from contracts.ai.render import RenderResponse, RenderResult
from sqlalchemy import select

from app import thoughts
from app.ai_client import AiCallError, AiErrorKind, AiStage
from app.config import get_settings
from app.db.models import Job, PushSubscription, Thought, ThoughtDelivery, User

# 01:00 UTC is 06:30 in India, so a 7 o'clock delivery is half an hour away.
NOW = datetime(2030, 3, 4, 1, 0, tzinfo=UTC)
TODAY = NOW.date()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    thoughts._render_failed_at.clear()
    moment = {"now": NOW}
    monkeypatch.setattr(thoughts, "_now", lambda: moment["now"])
    return moment


@pytest.fixture(autouse=True)
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr(thoughts, "send_push", lambda db, **kw: sent.append(kw))
    return sent


@pytest.fixture(autouse=True)
def render(monkeypatch, tmp_path):
    """A stand-in render service that really writes audio files; `fail` makes it unreachable."""
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    calls = {"count": 0, "fail": False}

    class Fake:
        def render(self, request):
            calls["count"] += 1
            if calls["fail"]:
                raise AiCallError(AiStage.RENDER, AiErrorKind.UNREACHABLE, "down", retryable=True)
            results = []
            for language in request.target_languages:
                name = f"{uuid.uuid4().hex}.wav"
                (tmp_path / name).write_bytes(name.encode())
                results.append(
                    RenderResult(
                        language=language,
                        text=f"[{language.value}] {request.pivot_text}",
                        audio=AudioRef(uri=f"file:///x/{name}", format=AudioFormat.WAV_PCM16),
                        model_version_translate="t",
                        model_version_tts="v",
                        duration_ms=10,
                        degraded=DegradedMode(active=False, reason=DegradedReason.NONE),
                    )
                )
            return RenderResponse(results=results)

        def close(self):
            pass

    monkeypatch.setattr(thoughts, "_ai_client", lambda: Fake())
    return calls


def _person(db, *, role="elder", language="te", subscribed=True, **fields) -> User:
    user = User(name="P", preferred_language=language, role=role, **fields)
    db.add(user)
    db.flush()
    if subscribed:
        db.add(
            PushSubscription(
                user_id=user.id, endpoint=f"https://push/{user.id}", p256dh="k", auth="a"
            )
        )
    db.commit()
    return user


def _as(client, user):
    from app.tokens import issue_token

    return {"Authorization": f"Bearer {issue_token(str(user.id))}"}


@pytest.fixture
def admin(db_session):
    return _person(db_session, role="admin", subscribed=False)


def _save(client, admin, text="Be kind.", day=TODAY):
    body = {"date": day.isoformat(), "text": text}
    return client.post("/admin/thoughts", json=body, headers=_as(client, admin))


def _published(client, db, admin, **save) -> str:
    thought_id = _save(client, admin, **save).json()["thought"]["id"]
    thoughts.handle_thought_render(db, {"thought_id": thought_id})
    db.commit()
    url = f"/admin/thoughts/{thought_id}/publish"
    assert client.post(url, headers=_as(client, admin)).status_code == 200
    return thought_id


def _deliver(db, user) -> ThoughtDelivery:
    row = db.scalar(select(ThoughtDelivery).where(ThoughtDelivery.user_id == user.id))
    thoughts.handle_thought_delivery(db, {"delivery_id": str(row.id)})
    db.commit()
    db.refresh(row)
    return row


def _seven() -> datetime:
    return datetime(2030, 3, 4, 1, 30, tzinfo=UTC)


def test_a_telugu_elder_gets_it_at_seven_once_with_audio(client, db_session, admin, clock, pushes):
    elder = _person(db_session)
    _published(client, db_session, admin)
    assert _deliver(db_session, elder).due_at == _seven() and pushes == []

    clock["now"] = _seven()
    assert _deliver(db_session, elder).status == "delivered"
    _deliver(db_session, elder)
    assert [p["body"] for p in pushes] == ["[te] Be kind."]

    shown = client.get("/thoughts/today", headers=_as(client, elder)).json()["thought"]
    audio = shown["rendering"]["audio"]["uri"].removeprefix("media:")
    assert shown["translated"] is True
    assert client.get(f"/media/{audio}", headers=_as(client, elder)).status_code == 200


def test_a_draft_is_invisible_and_its_audio_private(client, db_session, admin):
    elder = _person(db_session)
    thought_id = _save(client, admin).json()["thought"]["id"]
    thoughts.handle_thought_render(db_session, {"thought_id": thought_id})
    read = client.get(f"/admin/thoughts/{thought_id}", headers=_as(client, admin)).json()
    uri = next(r["audio"]["uri"] for r in read["thought"]["renderings"] if r["audio"])
    assert client.get("/thoughts/today", headers=_as(client, elder)).json()["thought"] is None
    media = uri.removeprefix("media:")
    assert client.get(f"/media/{media}", headers=_as(client, elder)).status_code == 404


def test_a_failed_render_is_retried_and_the_source_goes_out_meanwhile(
    client, db_session, admin, clock, pushes, render
):
    elder = _person(db_session)
    render["fail"] = True
    thought_id = _save(client, admin).json()["thought"]["id"]
    with pytest.raises(RuntimeError):
        thoughts.handle_thought_render(db_session, {"thought_id": thought_id})
    client.post(f"/admin/thoughts/{thought_id}/publish", headers=_as(client, admin))
    clock["now"] = _seven()
    _deliver(db_session, elder)
    assert [p["body"] for p in pushes] == ["Be kind."]

    render["fail"] = False
    thoughts.handle_thought_render(db_session, {"thought_id": thought_id})
    shown = client.get("/thoughts/today", headers=_as(client, elder)).json()["thought"]
    assert shown["rendering"]["text"] == "[te] Be kind."


def test_each_language_is_rendered_once(client, db_session, admin, render):
    _published(client, db_session, admin)
    thought_id = str(db_session.scalar(select(Thought.id)))
    thoughts.handle_thought_render(db_session, {"thought_id": thought_id})
    assert render["count"] == 1


def test_saving_again_replaces_a_draft_but_not_a_published_thought(client, db_session, admin):
    _save(client, admin, "First.")
    _published(client, db_session, admin, text="Second.")
    assert db_session.scalars(select(Thought.text)).all() == ["Second."]
    assert _save(client, admin, "Third.").status_code == 409


def test_a_later_hour_moves_the_delivery_and_the_old_job_sends_nothing(
    client, db_session, admin, clock, pushes
):
    elder = _person(db_session)
    _published(client, db_session, admin)
    client.put("/me/thought-settings", json={"delivery_hour": 9}, headers=_as(client, elder))
    clock["now"] = _seven()
    row = _deliver(db_session, elder)
    assert row.status == "pending" and row.due_at == _seven() + timedelta(hours=2)
    assert pushes == []
    jobs = db_session.scalars(select(Job).where(Job.job_type == thoughts.DELIVERY_JOB)).all()
    assert sorted(j.next_attempt_at for j in jobs) == [_seven(), row.due_at]


@pytest.mark.parametrize("window,status", [(None, "delivered"), (("06:00", "08:00"), "skipped")])
def test_only_a_quiet_window_the_person_chose_silences_it(
    client, db_session, admin, clock, window, status
):
    fields = {"timezone": "Asia/Kolkata", "thought_delivery_hour": 6}
    if window:
        fields["quiet_hours_start"], fields["quiet_hours_end"] = window
    elder = _person(db_session, **fields)
    _published(client, db_session, admin)
    clock["now"] = _seven() - timedelta(minutes=15)  # 06:45, inside the default 20:00-07:00
    assert _deliver(db_session, elder).status == status


def test_yesterdays_thought_is_not_pushed_today(client, db_session, admin, clock, pushes):
    elder = _person(db_session)
    _published(client, db_session, admin)
    clock["now"] = NOW + timedelta(days=1)
    assert _deliver(db_session, elder).status == "skipped" and pushes == []


def test_subscribing_after_publish_schedules_todays_thought(client, db_session, admin):
    late = _person(db_session, subscribed=False)
    _published(client, db_session, admin)
    body = {"endpoint": "https://push.example/late", "keys": {"p256dh": "k", "auth": "a"}}
    for _ in range(2):
        assert client.post("/push/subscribe", json=body, headers=_as(client, late)).is_success
    rows = db_session.scalars(select(ThoughtDelivery)).all()
    assert [r.user_id for r in rows] == [late.id]


def test_only_an_admin_with_a_signed_token_writes(client, db_session):
    elder = _person(db_session)
    body = {"date": TODAY.isoformat(), "text": "x"}
    assert client.post("/admin/thoughts", json=body, headers=_as(client, elder)).status_code == 403
    legacy = {"Authorization": f"Bearer {elder.id}"}
    assert client.post("/admin/thoughts", json=body, headers=legacy).status_code == 401


# --- found by the load test (tools/load/thought_delivery.py) ----------------------------------
def test_a_render_outage_costs_one_call_not_one_per_reader(
    client, db_session, admin, clock, pushes, render
):
    elders = [_person(db_session) for _ in range(5)]
    render["fail"] = True
    thought_id = _save(client, admin).json()["thought"]["id"]
    client.post(f"/admin/thoughts/{thought_id}/publish", headers=_as(client, admin))
    clock["now"] = _seven()

    for elder in elders:
        _deliver(db_session, elder)

    assert render["count"] == 1
    assert [p["body"] for p in pushes] == ["Be kind."] * 5


def test_after_the_cooldown_a_delivery_tries_to_render_again(
    client, db_session, admin, clock, pushes, render
):
    first, second = _person(db_session), _person(db_session)
    render["fail"] = True
    thought_id = _save(client, admin).json()["thought"]["id"]
    client.post(f"/admin/thoughts/{thought_id}/publish", headers=_as(client, admin))
    clock["now"] = _seven()
    _deliver(db_session, first)

    render["fail"] = False
    clock["now"] = _seven() + thoughts.RENDER_COOLDOWN + timedelta(seconds=1)
    _deliver(db_session, second)

    assert pushes[-1]["body"] == "[te] Be kind."


def _retry_jobs(db):
    return db.scalars(
        select(Job).where(Job.job_type == thoughts.PUSH_RETRY_JOB).order_by(Job.created_at)
    ).all()


def test_a_refused_push_is_tried_again_later_for_those_devices_only(
    client, db_session, admin, clock, monkeypatch
):
    elder = _person(db_session)
    calls = []

    def refuse_once(db, **kw):
        calls.append(kw)
        return ["device-1"] if len(calls) == 1 else []

    monkeypatch.setattr(thoughts, "send_push", refuse_once)
    _published(client, db_session, admin)
    clock["now"] = _seven()
    delivery = _deliver(db_session, elder)

    (job,) = _retry_jobs(db_session)
    assert job.payload == {"delivery_id": str(delivery.id), "attempt": 1, "keys": ["device-1"]}
    assert job.next_attempt_at == _seven() + timedelta(seconds=60)

    clock["now"] = job.next_attempt_at
    thoughts.handle_thought_push_retry(db_session, job.payload)
    db_session.commit()

    assert calls[1]["only"] == {"device-1"} and calls[1]["body"] == "[te] Be kind."
    assert len(_retry_jobs(db_session)) == 1  # it got through: nothing more queued


def test_a_push_that_keeps_failing_is_given_up_after_three_retries(
    client, db_session, admin, clock, monkeypatch
):
    elder = _person(db_session)
    calls = []
    monkeypatch.setattr(thoughts, "send_push", lambda db, **kw: calls.append(kw) or ["device-1"])
    _published(client, db_session, admin)
    clock["now"] = _seven()
    _deliver(db_session, elder)

    for index in range(10):
        jobs = _retry_jobs(db_session)
        if index >= len(jobs):
            break
        thoughts.handle_thought_push_retry(db_session, jobs[index].payload)
        db_session.commit()

    assert len(calls) == 4 and [j.payload["attempt"] for j in _retry_jobs(db_session)] == [1, 2, 3]


def test_a_retry_the_next_day_sends_nothing(client, db_session, admin, clock, monkeypatch):
    elder = _person(db_session)
    calls = []
    monkeypatch.setattr(thoughts, "send_push", lambda db, **kw: calls.append(kw) or ["device-1"])
    _published(client, db_session, admin)
    clock["now"] = _seven()
    _deliver(db_session, elder)

    clock["now"] = _seven() + timedelta(days=1)
    thoughts.handle_thought_push_retry(db_session, _retry_jobs(db_session)[0].payload)

    assert len(calls) == 1
