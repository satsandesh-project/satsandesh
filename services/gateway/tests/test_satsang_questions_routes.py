"""The question routes under `/sessions/{id}/questions` (app/satsang_questions.py), against the
shapes in contracts/chat/satsang.py (PR #206) and the real database.

Real signed tokens, so the whole auth path runs, and the scripted AI of the message pipeline
(tests/_fake_ai.py) behind the job. Written before app/satsang_questions.py exists. What to read
first:

- **The speaker's queue is the one place a held question could leak**, as OPEN_QUESTIONS #25 leaked a
  held message from a read path. So the assertions are on the SERIALIZED response text, and on what
  is absent from it: no user id, no held or blocked question, nothing of the asker's own words in
  what the asker is sent back.
- **A non-speaker is told the satsang does not exist** (404), as key rotation does: a 403 would
  confirm that a guessable id is real.
- **Asking works with the elder app's bare-UUID identity**; reading the queue and pressing "done" need
  a signed token.

These are unit tests over HTTP (TestClient) against Postgres with a scripted AI. They are not a test
of the real AI services, a phone, or a person.
"""

import hashlib
import secrets
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.ai.moderation import ModerationAction
from contracts.chat.satsang import (
    AskerQuestionStatus,
    QuestionAskerList,
    QuestionAskerOut,
    QuestionCreate,
    QuestionList,
    QuestionOut,
    SatsangStatus,
    SpeakerQuestionStatus,
)
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import pipeline, satsang, satsang_questions
from app.config import get_settings
from app.db.models import Job, MediaObject
from app.db.models import User as DbUser
from app.db.satsang import SatsangSession
from app.db.satsang_questions import Question, get_question
from app.media_storage import get_media_storage
from app.models import User
from app.tokens import issue_token
from tests._fake_ai import FakeAi

# --- harness -----------------------------------------------------------------------------------


@pytest.fixture
def fake(tmp_path, monkeypatch):
    ai = FakeAi(audio_dir=tmp_path)
    monkeypatch.setattr(pipeline, "_ai_client", lambda: ai.client())
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    monkeypatch.setattr(get_settings(), "AI_AUDIO_MOUNT_ROOT", None)
    return ai


def _user(db_session, name, role="elder", language="te"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


def _legacy(user):
    return {"Authorization": f"Bearer {user.id}"}


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@pytest.fixture
def swami(db_session):
    return _user(db_session, "Swami Ananda")


@pytest.fixture
def mod(db_session):
    return _user(db_session, "Mohan", "moderator")


@pytest.fixture
def anand(db_session):
    return _user(db_session, "Anand")


@pytest.fixture
def bhavna(db_session):
    return _user(db_session, "Bhavna", language="hi")


def _satsang(db_session, speaker, creator, status="live", key=None):
    now = datetime.now(UTC)
    row = SatsangSession(
        title="Thursday discourse",
        speaker_user_id=speaker.id,
        scheduled_start_at=now + timedelta(hours=1),
        stream_key_sha256=_hash(key or secrets.token_urlsafe(16)),
        created_by=creator.id,
        status=status,
        started_at=now if status in ("live", "ended") else None,
        ended_at=now if status == "ended" else None,
    )
    db_session.add(row)
    db_session.commit()
    return row


@pytest.fixture
def live(db_session, swami, mod):
    return _satsang(db_session, swami, mod)


def _ask(client, satsang, who, *, headers=None, **body):
    body = body or {"text": "What is dharma?", "source_lang": "en"}
    return client.post(f"/sessions/{satsang.id}/questions", json=body, headers=headers or _as(who))


def _asked(client, satsang, who, **body) -> QuestionAskerOut:
    resp = _ask(client, satsang, who, **body)
    assert resp.status_code == 201, resp.text
    return QuestionAskerOut.model_validate(resp.json())


def _process(db_session, asked: QuestionAskerOut):
    satsang_questions.handle_process_question(db_session, {"question_id": asked.id})
    db_session.commit()
    db_session.expire_all()


def _queue(client, satsang, who, since=0):
    return client.get(f"/sessions/{satsang.id}/questions?since={since}", headers=_as(who))


def _upload(db_session, owner, *, size=1000, data=b"RIFFfakewav"):
    media = MediaObject(
        author_id=owner.id,
        format="wav_pcm16",
        sha256_hex=uuid.uuid4().hex + uuid.uuid4().hex,
        size_bytes=size,
    )
    db_session.add(media)
    db_session.commit()
    get_media_storage().put(str(media.id), data)
    return media


def _voice(media):
    return {"media_ref": {"uri": f"media:{media.id}", "format": "wav_pcm16", "duration_ms": 4000}}


# --- asking --------------------------------------------------------------------------------------


def test_a_question_is_accepted_while_the_satsang_is_live_and_its_job_is_enqueued(
    client, db_session, live, anand
):
    resp = _ask(client, live, anand)

    assert resp.status_code == 201, resp.text
    asked = QuestionAskerOut.model_validate(resp.json())
    assert asked.status is AskerQuestionStatus.RECEIVED
    row = get_question(db_session, uuid.UUID(asked.id))
    assert row.asker_id == anand.id and row.session_id == live.id and row.status == "received"
    jobs = db_session.scalars(select(Job).where(Job.job_type == "process_question")).all()
    assert [j.payload for j in jobs] == [{"question_id": asked.id}]


def test_the_elder_apps_bare_uuid_identity_may_ask(client, live, anand):
    assert _ask(client, live, anand, headers=_legacy(anand)).status_code == 201


@pytest.mark.parametrize(("status", "word"), [("scheduled", "yet"), ("ended", "over")])
def test_a_question_is_refused_unless_the_satsang_is_live(
    client, db_session, swami, mod, anand, status, word
):
    row = _satsang(db_session, swami, mod, status=status)

    resp = _ask(client, row, anand)

    assert resp.status_code == 409 and word in resp.json()["detail"]
    assert db_session.scalars(select(Question)).all() == []


def test_a_question_for_no_satsang_is_a_404(client, anand):
    resp = client.post(
        f"/sessions/{uuid.uuid4()}/questions", json={"text": "hi"}, headers=_as(anand)
    )
    assert resp.status_code == 404


def test_the_asker_is_whoever_is_signed_in_never_a_field_of_the_body(
    client, db_session, live, anand, mod
):
    resp = _ask(client, live, anand, text="Hello", asker_id=str(mod.id))

    assert resp.status_code == 201, "an unknown field is ignored, never believed"
    assert get_question(db_session, uuid.UUID(resp.json()["id"])).asker_id == anand.id


def test_a_recording_must_be_the_askers_own_and_a_stranger_cannot_tell_if_it_exists(
    client, db_session, live, anand, bhavna
):
    theirs = _upload(db_session, bhavna)
    mine = _upload(db_session, anand)

    stolen = _ask(client, live, anand, **_voice(theirs))
    invented = _ask(
        client, live, anand,
        media_ref={"uri": f"media:{uuid.uuid4()}", "format": "wav_pcm16"},
    )  # fmt: skip
    own = _ask(client, live, anand, **_voice(mine))

    assert stolen.status_code == invented.status_code == 422
    assert stolen.json() == invented.json()
    assert own.status_code == 201


def test_a_recording_over_the_size_limit_is_refused_and_nothing_is_stored(
    client, db_session, live, anand
):
    big = _upload(db_session, anand, size=256 * 1024 + 1)

    resp = _ask(client, live, anand, **_voice(big))

    assert resp.status_code == 422
    assert db_session.scalars(select(Question)).all() == []


def test_a_language_the_pipeline_cannot_handle_is_refused_at_the_door(client, live, anand):
    assert _ask(client, live, anand, text="bonjour", source_lang="fr").status_code == 422


def test_one_open_question_per_asker_and_the_next_waits_for_a_ruling(
    client, db_session, live, anand, fake
):
    first = _asked(client, live, anand)

    assert _ask(client, live, anand, text="And another?").status_code == 409
    _process(db_session, first)  # queued: still open
    assert _ask(client, live, anand, text="And another?").status_code == 409


def test_a_held_question_does_not_lock_the_asker_out(client, db_session, live, anand, fake):
    fake.action = ModerationAction.HOLD
    first = _asked(client, live, anand)
    _process(db_session, first)

    assert _ask(client, live, anand, text="Another way of asking").status_code == 201


def test_a_few_questions_per_asker_per_satsang_and_a_fixed_number_open(
    client, db_session, live, anand, bhavna, fake, monkeypatch
):
    monkeypatch.setattr(satsang_questions, "MAX_QUESTIONS_PER_ASKER", 2)
    monkeypatch.setattr(satsang_questions, "MAX_OPEN_QUESTIONS", 2)
    fake.action = ModerationAction.HOLD  # each settles, so only the count rule can refuse
    for _ in range(2):
        _process(db_session, _asked(client, live, anand))
    assert _ask(client, live, anand).status_code == 409  # the third, past the asker's limit

    fake.action = ModerationAction.ALLOW
    other = _user(db_session, "Other")
    _asked(client, live, bhavna)
    _asked(client, live, other)
    third = _user(db_session, "Third")
    assert _ask(client, live, third).status_code == 409  # two open already


# --- the speaker's queue ---------------------------------------------------------------------------


def test_only_the_speaker_of_that_satsang_or_a_moderator_may_read_the_queue(
    client, db_session, live, swami, mod, anand, bhavna, fake
):
    _process(db_session, _asked(client, live, anand))
    admin = _user(db_session, "Asha", "admin")
    other_speaker = _user(db_session, "Another Swami")

    assert _queue(client, live, swami).status_code == 200
    assert _queue(client, live, mod).status_code == 200
    assert _queue(client, live, admin).status_code == 200
    denied = [_queue(client, live, anand), _queue(client, live, other_speaker)]
    assert [r.status_code for r in denied] == [404, 404]
    assert denied[0].json() == _queue(client, live, bhavna).json()  # same body as "no such satsang"
    assert client.get(f"/sessions/{live.id}/questions").status_code == 401
    legacy = client.get(f"/sessions/{live.id}/questions", headers=_legacy(swami))
    assert legacy.status_code == 401, "a bare uuid is not a signed token"


def test_the_queue_is_in_the_order_asked_not_the_order_cleared(
    client, db_session, live, swami, anand, bhavna, fake
):
    slow = _asked(client, live, anand)
    fast = _asked(client, live, bhavna)
    _process(db_session, fast)
    _process(db_session, slow)

    listed = QuestionList.model_validate(_queue(client, live, swami).json())

    assert [q.id for q in listed.items] == [slow.id, fast.id]
    assert [q.position for q in listed.items] == [1, 2]
    assert listed.session_status is SatsangStatus.LIVE


def test_the_queue_can_resume_after_a_ticket(client, db_session, live, swami, anand, bhavna, fake):
    first = _asked(client, live, anand)
    second = _asked(client, live, bhavna)
    _process(db_session, first)
    _process(db_session, second)
    listed = QuestionList.model_validate(_queue(client, live, swami).json())

    later = QuestionList.model_validate(_queue(client, live, swami, listed.items[0].ticket).json())

    assert [q.id for q in later.items] == [second.id]
    assert later.items[0].position == 2, "its place among all the waiting, not among this page"


def test_the_queue_names_the_asker_and_never_gives_an_id(
    client, db_session, live, swami, mod, anand, fake
):
    _process(db_session, _asked(client, live, anand))

    resp = _queue(client, live, swami)

    body = QuestionList.model_validate(resp.json())
    assert body.items[0].asker_name == "Anand"
    for person in (anand, swami, mod):
        assert str(person.id) not in resp.text
    assert "asker_id" not in resp.text and "user_id" not in resp.text


def test_held_and_blocked_and_unrulled_questions_are_never_in_the_queue_and_are_recorded(
    client, db_session, live, swami, anand, bhavna, fake
):
    other = [_user(db_session, f"P{i}") for i in range(2)]
    fake.action = ModerationAction.HOLD
    held = _asked(client, live, anand)
    _process(db_session, held)
    fake.action = ModerationAction.BLOCK
    blocked = _asked(client, live, bhavna)
    _process(db_session, blocked)
    fake.action = ModerationAction.ALLOW
    waiting = _asked(client, live, other[0])  # received, no job run yet
    cleared = _asked(client, live, other[1])
    _process(db_session, cleared)

    resp = _queue(client, live, swami)

    shown = {q.id for q in QuestionList.model_validate(resp.json()).items}
    assert shown == {cleared.id}
    for hidden in (held, blocked, waiting):
        assert hidden.id not in resp.text
    rows = (
        db_session.execute(text("SELECT action FROM question_events ORDER BY seq")).scalars().all()
    )
    assert rows == ["HOLD", "BLOCK", "ALLOW"], "every ruling is on record"


def test_the_text_a_speaker_reads_is_in_their_language_with_the_english_beside_it(
    client, db_session, live, swami, anand, fake
):
    _process(db_session, _asked(client, live, anand))

    item = QuestionList.model_validate(_queue(client, live, swami).json()).items[0]

    assert item.speaker_language == "te" and item.pivot_text_en == fake.pivot_text
    assert item.source_language == "en" and item.status is SpeakerQuestionStatus.QUEUED


# --- "done" --------------------------------------------------------------------------------------


def _done_url(satsang, qid):
    return f"/sessions/{satsang.id}/questions/{qid}/answered"


def test_the_speaker_marks_a_question_answered_and_pressing_it_again_is_the_same_answer(
    client, db_session, live, swami, anand, fake
):
    asked = _asked(client, live, anand)
    _process(db_session, asked)

    first = client.post(_done_url(live, asked.id), headers=_as(swami))
    again = client.post(_done_url(live, asked.id), headers=_as(swami))

    assert first.status_code == again.status_code == 200
    assert again.json() == first.json(), "answered_at does not move on a repeat"
    out = QuestionOut.model_validate(first.json())
    assert out.status is SpeakerQuestionStatus.ANSWERED and out.answered_at is not None
    assert out.position is None


def test_only_the_speaker_or_a_moderator_or_admin_may_press_done(
    client, db_session, live, swami, mod, anand, bhavna, fake
):
    asked = _asked(client, live, anand)
    _process(db_session, asked)
    admin = _user(db_session, "Asha", "admin")

    assert client.post(_done_url(live, asked.id), headers=_as(anand)).status_code == 404
    assert client.post(_done_url(live, asked.id), headers=_as(bhavna)).status_code == 404
    assert client.post(_done_url(live, asked.id)).status_code == 401
    assert client.post(_done_url(live, asked.id), headers=_legacy(swami)).status_code == 401
    assert client.post(_done_url(live, asked.id), headers=_as(admin)).status_code == 200
    assert client.post(_done_url(live, asked.id), headers=_as(mod)).status_code == 200


def test_a_question_the_speaker_may_not_see_cannot_be_answered_and_does_not_exist_to_them(
    client, db_session, live, swami, anand, fake
):
    fake.action = ModerationAction.HOLD
    held = _asked(client, live, anand)
    _process(db_session, held)

    resp = client.post(_done_url(live, held.id), headers=_as(swami))

    assert resp.status_code == 404
    assert client.post(_done_url(live, uuid.uuid4()), headers=_as(swami)).status_code == 404


def test_an_answered_question_is_greyed_in_the_queue_and_the_next_moves_up(
    client, db_session, live, swami, anand, bhavna, fake
):
    first = _asked(client, live, anand)
    second = _asked(client, live, bhavna)
    _process(db_session, first)
    _process(db_session, second)

    client.post(_done_url(live, first.id), headers=_as(swami))

    items = QuestionList.model_validate(_queue(client, live, swami).json()).items
    assert [(q.id, q.status, q.position) for q in items] == [
        (first.id, SpeakerQuestionStatus.ANSWERED, None),
        (second.id, SpeakerQuestionStatus.QUEUED, 1),
    ]


# --- the asker's own view ------------------------------------------------------------------------


def test_the_asker_sees_a_status_and_nothing_of_the_speakers_side(
    client, db_session, live, anand, bhavna, fake
):
    asked = _asked(client, live, anand)
    _asked(client, live, bhavna)
    _process(db_session, asked)

    resp = client.get(f"/sessions/{live.id}/questions/mine", headers=_as(anand))

    mine = QuestionAskerList.model_validate(resp.json())
    assert [(q.id, q.status) for q in mine.items] == [(asked.id, AskerQuestionStatus.QUEUED)]
    for forbidden in ("speaker_text", "pivot_text", "asker_name", "ticket", "audio", "position"):
        assert forbidden not in resp.text
    assert fake.pivot_text not in resp.text


def test_the_askers_view_works_with_the_elder_apps_bare_uuid(client, live, anand):
    _asked(client, live, anand)
    resp = client.get(f"/sessions/{live.id}/questions/mine", headers=_legacy(anand))
    assert resp.status_code == 200 and len(resp.json()["items"]) == 1


def test_questions_ahead_counts_only_cleared_questions_before_this_one(
    client, db_session, live, anand, bhavna, fake
):
    first = _asked(client, live, anand)
    second = _asked(client, live, bhavna)
    _process(db_session, first)

    mine = QuestionAskerList.model_validate(
        client.get(f"/sessions/{live.id}/questions/mine", headers=_as(bhavna)).json()
    )

    assert mine.items[0].id == second.id and mine.items[0].questions_ahead == 1


@pytest.mark.parametrize("action", [ModerationAction.HOLD, ModerationAction.BLOCK])
def test_held_and_blocked_read_the_same_to_the_asker_with_a_notice_in_their_language(
    client, db_session, live, bhavna, fake, action
):
    fake.action = action
    asked = _asked(client, live, bhavna)
    _process(db_session, asked)

    resp = client.get(f"/sessions/{live.id}/questions/mine", headers=_as(bhavna))

    (item,) = QuestionAskerList.model_validate(resp.json()).items
    assert item.status is AskerQuestionStatus.NOT_SENT
    assert item.notice_language == "hi" and item.notice_text
    for word in ("HOLD", "BLOCK", "held", "blocked", "D_", "A_DEVOTIONAL", "confidence"):
        assert word not in resp.text


def test_the_classifiers_own_notice_is_what_the_asker_is_shown_when_there_is_one(
    client, db_session, live, anand, fake
):
    fake.action = ModerationAction.HOLD
    fake.nudge_text = "Please keep to the practice."
    asked = _asked(client, live, anand)
    _process(db_session, asked)

    (item,) = QuestionAskerList.model_validate(
        client.get(f"/sessions/{live.id}/questions/mine", headers=_as(anand)).json()
    ).items

    assert item.notice_language == "te"
    assert item.notice_text == "[te] Please keep to the practice."  # as the fake render returned it


def test_a_system_hold_gets_a_fixed_sentence_in_the_askers_language_not_silence(
    client, db_session, live, bhavna, fake
):
    fake.transcript = ("   ", "hi")
    media = _upload(db_session, bhavna)
    asked = _asked(client, live, bhavna, **_voice(media))
    _process(db_session, asked)

    (item,) = QuestionAskerList.model_validate(
        client.get(f"/sessions/{live.id}/questions/mine", headers=_as(bhavna)).json()
    ).items

    assert item.status is AskerQuestionStatus.NOT_SENT
    assert item.notice_language == "hi" and item.notice_text
    assert item.notice_text == satsang_questions.NOT_SENT_NOTICE["hi"]


# --- taking a question back ----------------------------------------------------------------------


def test_the_asker_may_withdraw_while_it_is_still_received_and_the_job_then_does_nothing(
    client, db_session, live, anand, fake
):
    asked = _asked(client, live, anand)

    resp = client.post(f"/sessions/{live.id}/questions/{asked.id}/withdraw", headers=_as(anand))

    assert resp.status_code == 200
    assert QuestionAskerOut.model_validate(resp.json()).status is AskerQuestionStatus.WITHDRAWN
    _process(db_session, asked)
    assert fake.calls == [], "a withdrawn question is not paid for"


def test_nobody_but_the_asker_may_withdraw_and_not_once_it_has_been_ruled_on(
    client, db_session, live, anand, bhavna, fake
):
    asked = _asked(client, live, anand)
    url = f"/sessions/{live.id}/questions/{asked.id}/withdraw"

    assert client.post(url, headers=_as(bhavna)).status_code == 404
    _process(db_session, asked)
    assert client.post(url, headers=_as(anand)).status_code == 409


# --- the original voice ----------------------------------------------------------------------------


def test_the_speaker_may_hear_the_askers_own_voice_and_nobody_else_may(
    client, db_session, live, swami, anand, bhavna, fake
):
    media = _upload(db_session, anand, data=b"the-askers-voice")
    asked = _asked(client, live, anand, **_voice(media))
    _process(db_session, asked)
    url = f"/sessions/{live.id}/questions/{asked.id}/audio"

    heard = client.get(url, headers=_as(swami))

    assert heard.status_code == 200 and heard.content == b"the-askers-voice"
    assert client.get(url, headers=_as(bhavna)).status_code == 404
    assert client.get(url).status_code == 401
    item = QuestionList.model_validate(_queue(client, live, swami).json()).items[0]
    assert item.original_audio_url == f"/sessions/{live.id}/questions/{asked.id}/audio"


def test_the_audio_of_a_question_that_was_held_is_as_unreachable_as_its_text(
    client, db_session, live, swami, anand, fake
):
    fake.action = ModerationAction.HOLD
    media = _upload(db_session, anand)
    asked = _asked(client, live, anand, **_voice(media))
    _process(db_session, asked)

    resp = client.get(f"/sessions/{live.id}/questions/{asked.id}/audio", headers=_as(swami))

    assert resp.status_code == 404


def test_a_typed_question_has_no_audio(client, db_session, live, swami, anand, fake):
    asked = _asked(client, live, anand)
    _process(db_session, asked)
    url = f"/sessions/{live.id}/questions/{asked.id}/audio"
    assert client.get(url, headers=_as(swami)).status_code == 404


# --- when the satsang ends ---------------------------------------------------------------------


def test_ending_the_satsang_leaves_open_questions_unanswered_and_the_speaker_sees_only_cleared_ones(
    client, db_session, live, swami, mod, anand, bhavna, fake
):
    cleared = _asked(client, live, anand)
    _process(db_session, cleared)
    unruled = _asked(client, live, bhavna)  # its job has not run

    assert client.post(f"/sessions/{live.id}/end", headers=_as(mod)).status_code == 200

    db_session.expire_all()
    assert get_question(db_session, uuid.UUID(cleared.id)).status == "unanswered"
    assert get_question(db_session, uuid.UUID(unruled.id)).status == "unanswered"
    listed = QuestionList.model_validate(_queue(client, live, swami).json())
    assert [q.id for q in listed.items] == [cleared.id], "nobody ruled on the other: not shown"
    assert listed.items[0].status is SpeakerQuestionStatus.UNANSWERED
    assert listed.session_status is SatsangStatus.ENDED
    mine = QuestionAskerList.model_validate(
        client.get(f"/sessions/{live.id}/questions/mine", headers=_as(bhavna)).json()
    )
    assert mine.items[0].status is AskerQuestionStatus.UNANSWERED


def test_the_streams_own_end_hook_also_leaves_open_questions_unanswered(
    client, db_session, swami, mod, anand, bhavna, fake, monkeypatch
):
    # The RTMP server tells the gateway the stream stopped: the other way a satsang ends.
    monkeypatch.setattr(get_settings(), "SATSANG_HOOK_SECRET", "hook-secret-for-the-tests-only")
    row = _satsang(db_session, swami, mod, key="the-stream-key")
    cleared = _asked(client, row, anand)
    _process(db_session, cleared)
    unruled = _asked(client, row, bhavna)

    resp = client.post(
        "/sessions/ingest/done",
        params={"secret": "hook-secret-for-the-tests-only"},
        data={"name": str(row.id), "key": "the-stream-key"},
    )

    assert resp.status_code == 200
    db_session.expire_all()
    assert get_question(db_session, uuid.UUID(cleared.id)).status == "unanswered"
    assert get_question(db_session, uuid.UUID(unruled.id)).status == "unanswered"
    listed = QuestionList.model_validate(_queue(client, row, swami).json())
    assert [q.id for q in listed.items] == [cleared.id]


def test_no_get_route_under_a_satsangs_questions_returns_a_key_or_a_user_id(
    client, db_session, swami, mod, anand, fake
):
    """Enumerated from the OpenAPI schema, so a GET added later is covered. The same walk as
    tests/test_satsang_routes.py makes for keys, with a real cleared spoken question so that every
    route answers 200, and on the SERIALIZED text: OPEN_QUESTIONS #25 was a read path that returned
    something it held."""
    from app.main import app

    row = _satsang(db_session, swami, mod, key="the-stream-key")
    media = _upload(db_session, anand)
    asked = _asked(client, row, anand, **_voice(media))
    _process(db_session, asked)
    gets = sorted(
        p
        for p, ops in app.openapi()["paths"].items()
        if p.startswith("/sessions") and "/questions" in p and "get" in ops
    )
    assert len(gets) >= 3, f"the question reads are not all being walked: {gets}"
    for path in gets:
        url = path.replace("{session_id}", str(row.id)).replace("{question_id}", asked.id)
        resp = client.get(url, headers=_as(swami if not path.endswith("/mine") else anand))
        assert resp.status_code == 200, (path, resp.text)
        body = resp.text
        assert "the-stream-key" not in body and _hash("the-stream-key") not in body, path
        for person in (swami, mod, anand):
            assert str(person.id) not in body, path


def test_main_py_gained_only_the_questions_import_the_router_and_one_handler_call():
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf8")
    lines = [ln for ln in source.splitlines() if "satsang_questions" in ln]
    assert len(lines) == 4, lines  # the two imports, the router, the handler
    assert sum("register_handler(" in ln for ln in lines) == 1
    assert sum("include_router(" in ln for ln in lines) == 1
    # at module level, not inside the lifespan: register_handler raises on a second registration
    call = next(ln for ln in lines if "register_handler(" in ln)
    assert not call.startswith((" ", "\t"))


# --- a job that never finishes -------------------------------------------------------------------


def test_a_question_whose_job_died_is_failed_when_next_read_and_never_shown(
    client, db_session, live, swami, anand, fake
):
    asked = _asked(client, live, anand)
    db_session.execute(text("UPDATE jobs SET status = 'dead' WHERE job_type = 'process_question'"))
    db_session.commit()

    mine = QuestionAskerList.model_validate(
        client.get(f"/sessions/{live.id}/questions/mine", headers=_as(anand)).json()
    )

    assert mine.items[0].status is AskerQuestionStatus.FAILED and mine.items[0].notice_text
    assert QuestionList.model_validate(_queue(client, live, swami).json()).items == []
    assert asked.id == mine.items[0].id
    assert _ask(client, live, anand, text="Again").status_code == 201, "asking again is allowed"


def test_a_question_nobody_picked_up_for_ten_minutes_is_failed_but_a_fresh_one_is_not(
    client, db_session, live, anand, bhavna
):
    old = _asked(client, live, anand)
    fresh = _asked(client, live, bhavna)
    db_session.execute(
        text("UPDATE questions SET created_at = now() - interval '11 minutes' WHERE id = :i"),
        {"i": old.id},
    )
    db_session.commit()

    client.get(f"/sessions/{live.id}/questions/mine", headers=_as(anand))

    db_session.expire_all()
    assert get_question(db_session, uuid.UUID(old.id)).status == "failed"
    assert get_question(db_session, uuid.UUID(fresh.id)).status == "received"


# --- asked at the very moment it ends ----------------------------------------------------------


@pytest.mark.parametrize("ended_by", ["moderator", "stream"])
@pytest.mark.parametrize("first", ["ask", "end"])
def test_a_question_and_the_end_arriving_together_never_leave_one_waiting(
    db_session, engine, swami, mod, anand, monkeypatch, first, ended_by
):
    """Two real connections. Whichever comes first holds its transaction open while the other tries:
    the other must WAIT, then see what the first did. So the question is either closed by the end or
    refused by it, never left `received` on a satsang that is over."""
    row = _satsang(db_session, swami, mod, key="the-stream-key")
    sid, moderator_id = row.id, mod.id
    asker = User(id=str(anand.id), name=anand.name, preferred_language="te", role="elder")
    holding, release = threading.Event(), threading.Event()
    outcome: dict[str, object] = {}

    def hold(module, name):
        real = getattr(module, name)

        def held(*args, **kwargs):
            result = real(*args, **kwargs)
            holding.set()
            release.wait(timeout=20)
            return result

        monkeypatch.setattr(module, name, held)

    def ask(db):
        body = QuestionCreate(text="What is dharma?")
        satsang_questions.ask_question(str(sid), body, asker, db)

    def end(db):
        if ended_by == "moderator":
            satsang.end_session(str(sid), db.get(DbUser, moderator_id), db)
        else:
            satsang._on_done(db, str(sid), "the-stream-key")

    def run(name, step):
        own = Session(engine)
        try:
            step(own)
            outcome[name] = "done"
        except HTTPException as exc:
            outcome[name] = exc.status_code
        finally:
            own.close()

    steps = {"ask": ask, "end": end}
    second = "end" if first == "ask" else "ask"
    if first == "ask":
        hold(satsang_questions, "start_question_job")  # the question is written, not committed
    else:
        hold(satsang, "end_satsang_questions")  # the sweep has run, the end is not committed
    leader = threading.Thread(target=run, args=(first, steps[first]), daemon=True)
    follower = threading.Thread(target=run, args=(second, steps[second]), daemon=True)
    try:
        leader.start()
        assert holding.wait(timeout=10), outcome
        follower.start()
        follower.join(timeout=1.0)
        assert follower.is_alive(), f"{second} did not wait for {first}: {outcome}"
    finally:
        release.set()
    leader.join(timeout=20)
    follower.join(timeout=20)

    db_session.expire_all()
    statuses = [q.status for q in db_session.scalars(select(Question))]
    if first == "ask":
        assert (outcome, statuses) == ({"ask": "done", "end": "done"}, ["unanswered"])
    else:
        assert (outcome, statuses) == ({"end": "done", "ask": 409}, [])
