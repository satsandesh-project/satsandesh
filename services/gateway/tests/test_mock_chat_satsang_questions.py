"""A listener's question to the speaker, in the mock chat gateway (what the elder app and the
speaker's screen build against before the real routes exist). Decisions D1-D8, OPEN_QUESTIONS Week 11.

Same rules as the real routes will have: questions only while the satsang is live; one open question
per asker; only the satsang's speaker (or a moderator) reads the queue and presses "done"; a question
that was held or blocked is never in the speaker's list and reads the same to the asker; and **no
response carries a person's internal id** -- `test_no_response_carries_the_askers_id` takes the id
out of the request and asserts it appears in no response body, the check OPEN_QUESTIONS #25 lacked.

The mock has no pipeline, so it stands one in, deterministically: a question is `received` when it is
asked, and the first read of the satsang's questions afterwards settles it -- `queued`, or `held`,
`blocked` or `failed` when its text contains `[held]`, `[blocked]` or `[failed]`. That lets a client
see every state without a model. In-memory, resets on restart.
"""

import json

import pytest
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import satsang as mock_satsang
from contracts.chat.satsang import (
    AskerQuestionStatus,
    QuestionAskerList,
    QuestionAskerOut,
    QuestionList,
    QuestionOut,
    SatsangSessionCreated,
    SatsangStatus,
    SpeakerQuestionStatus,
)
from fastapi.testclient import TestClient

from tests.test_mock_chat_satsang import ADMIN, MOD, _done, _publish, _schedule

SPEAKER = {"X-Mock-User-Id": "user-swami-1"}
ANAND = {"X-Mock-User-Id": "anand-private-id-123"}
LAKSHMI = {"X-Mock-User-Id": "lakshmi-private-id-456"}
VOICE = {"media_ref": {"uri": "media:0192b2f0", "format": "webm_opus", "duration_ms": 8000}}


@pytest.fixture
def client():
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_satsang.reset()
    mock_admin._actions.clear()


def _live(client) -> SatsangSessionCreated:
    made = _schedule(client, minutes=5)
    assert _publish(client, made).status_code == 200
    return made


def _ask(client, made, headers=ANAND, **body):
    return client.post(
        f"/sessions/{made.session.id}/questions", json=body or {"text": "Why?"}, headers=headers
    )


def _queue(client, made, headers=SPEAKER, since=None):
    suffix = "" if since is None else f"?since={since}"
    return client.get(f"/sessions/{made.session.id}/questions{suffix}", headers=headers)


def _mine(client, made, headers=ANAND):
    return client.get(f"/sessions/{made.session.id}/questions/mine", headers=headers)


# --- only while it is live ----------------------------------------------------------------------


def test_a_question_cannot_be_asked_before_the_satsang_is_live(client) -> None:
    made = _schedule(client)
    resp = _ask(client, made)
    assert resp.status_code == 409
    assert "not yet" in resp.json()["detail"]
    assert mock_satsang._questions == {}


def test_a_question_cannot_be_asked_after_the_satsang_has_ended(client) -> None:
    made = _live(client)
    assert _done(client, made).status_code == 200
    resp = _ask(client, made)
    assert resp.status_code == 409
    assert "over" in resp.json()["detail"]


def test_a_question_for_an_unknown_satsang_is_404(client) -> None:
    assert (
        client.post("/sessions/nope/questions", json={"text": "Why?"}, headers=ANAND).status_code
        == 404
    )
    assert client.get("/sessions/nope/questions", headers=SPEAKER).status_code == 404
    assert client.get("/sessions/nope/questions/mine", headers=ANAND).status_code == 404


# --- asking, and what the asker is told ---------------------------------------------------------


def test_a_new_question_is_received_and_the_asker_is_shown_nothing_of_the_speakers_side(
    client,
) -> None:
    made = _live(client)
    resp = _ask(client, made, text="Can patience be learned?")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    out = QuestionAskerOut.model_validate(body)
    assert out.status is AskerQuestionStatus.RECEIVED
    assert set(body) == set(QuestionAskerOut.model_fields)


def test_the_first_read_afterwards_finds_it_queued(client) -> None:
    """The mock's stand-in for the pipeline finishing between two polls."""
    made = _live(client)
    asked = QuestionAskerOut.model_validate(_ask(client, made).json())
    mine = QuestionAskerList.model_validate(_mine(client, made).json())
    assert [(q.id, q.status) for q in mine.items] == [(asked.id, AskerQuestionStatus.QUEUED)]
    assert mine.items[0].questions_ahead == 0


def test_a_spoken_question_is_accepted_like_a_typed_one(client) -> None:
    made = _live(client)
    assert _ask(client, made, source_lang="te", **VOICE).status_code == 201


def test_a_question_that_is_neither_typed_nor_spoken_is_422(client) -> None:
    made = _live(client)
    assert _ask(client, made, source_lang="te").status_code == 422
    assert mock_satsang._questions == {}


def test_one_open_question_per_asker_and_a_second_is_refused(client) -> None:
    made = _live(client)
    assert _ask(client, made).status_code == 201
    second = _ask(client, made, text="And another?")
    assert second.status_code == 409
    assert "open question" in second.json()["detail"]
    assert _ask(client, made, headers=LAKSHMI).status_code == 201


def test_an_asker_may_ask_again_once_the_first_is_answered(client) -> None:
    made = _live(client)
    first = QuestionAskerOut.model_validate(_ask(client, made).json())
    _queue(client, made)  # settles it
    assert (
        client.post(
            f"/sessions/{made.session.id}/questions/{first.id}/answered", headers=SPEAKER
        ).status_code
        == 200
    )
    assert _ask(client, made, text="Thank you. One more?").status_code == 201


def test_an_asker_may_ask_again_after_a_question_that_was_not_sent(client) -> None:
    made = _live(client)
    assert _ask(client, made, text="[held] something").status_code == 201
    _mine(client, made)
    assert _ask(client, made, text="Something kinder?").status_code == 201


def test_an_asker_is_limited_in_how_many_questions_one_satsang_will_take(client) -> None:
    made = _live(client)
    for _ in range(mock_satsang.MAX_QUESTIONS_PER_ASKER):
        assert _ask(client, made, text="[held] x").status_code == 201
        _mine(client, made)
    over = _ask(client, made, text="one more")
    assert over.status_code == 409
    assert "limit" in over.json()["detail"]


# --- the speaker's queue ------------------------------------------------------------------------


def test_the_speaker_reads_the_queue_in_the_order_it_was_asked_with_places(client) -> None:
    made = _live(client)
    for headers, text in ((ANAND, "First"), (LAKSHMI, "Second")):
        assert _ask(client, made, headers=headers, text=text).status_code == 201
    queue = QuestionList.model_validate(_queue(client, made).json())
    assert queue.session_status is SatsangStatus.LIVE
    assert [(q.speaker_text, q.position) for q in queue.items] == [("First", 1), ("Second", 2)]
    assert [q.ticket for q in queue.items] == sorted(q.ticket for q in queue.items)
    assert len({q.ticket for q in queue.items}) == 2


def test_the_queue_can_be_read_from_a_ticket_onwards(client) -> None:
    made = _live(client)
    _ask(client, made, headers=ANAND, text="First")
    _ask(client, made, headers=LAKSHMI, text="Second")
    everything = QuestionList.model_validate(_queue(client, made).json()).items
    later = QuestionList.model_validate(_queue(client, made, since=everything[0].ticket).json())
    assert [q.speaker_text for q in later.items] == ["Second"]


def test_the_speaker_sees_the_askers_name_and_the_pivot_never_an_id(client) -> None:
    made = _live(client)
    created = client.post(
        "/admin/users", json={"name": "Lakshmi Devi", "preferred_language": "te"}, headers=ADMIN
    )
    assert created.status_code == 201, created.text
    asker_id = created.json()["user"]["id"]
    try:
        asked = _ask(
            client,
            made,
            headers={"X-Mock-User-Id": asker_id},
            text="Can patience be learned?",
            source_lang="te",
        )
        assert asked.status_code == 201
        item = QuestionList.model_validate(_queue(client, made).json()).items[0]
        assert asker_id not in json.dumps(_queue(client, made).json())
    finally:
        mock_admin._users.pop(asker_id, None)
    assert item.asker_name == "Lakshmi Devi"
    assert item.pivot_text_en and item.speaker_language and item.source_language == "te"


def test_an_asker_with_no_known_name_is_shown_as_a_listener_not_as_their_id(client) -> None:
    made = _live(client)
    _ask(client, made)
    item = QuestionList.model_validate(_queue(client, made).json()).items[0]
    assert item.asker_name == "A listener"


@pytest.mark.parametrize(
    "headers",
    [ANAND, {"X-Mock-User-Id": "stranger", "X-Mock-Role": "elder"}, {}],
)
def test_only_the_speaker_or_a_moderator_reads_the_queue(client, headers) -> None:
    made = _live(client)
    _ask(client, made)
    resp = _queue(client, made, headers=headers)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Session not found"}


@pytest.mark.parametrize("headers", [SPEAKER, MOD, ADMIN])
def test_the_speaker_a_moderator_and_an_admin_may_read_the_queue(client, headers) -> None:
    made = _live(client)
    assert _queue(client, made, headers=headers).status_code == 200


def test_a_question_that_was_held_blocked_or_failed_never_reaches_the_speaker(client) -> None:
    made = _live(client)
    for headers, text in (
        (ANAND, "[held] a"),
        (LAKSHMI, "[blocked] b"),
        ({"X-Mock-User-Id": "third"}, "[failed] c"),
        ({"X-Mock-User-Id": "fourth"}, "a fine question"),
    ):
        assert _ask(client, made, headers=headers, text=text).status_code == 201
    queue = QuestionList.model_validate(_queue(client, made).json())
    assert [q.speaker_text for q in queue.items] == ["a fine question"]
    assert [q.position for q in queue.items] == [1]
    for forbidden in ("[held]", "[blocked]", "[failed]"):
        assert forbidden not in json.dumps(_queue(client, made).json())


def test_held_and_blocked_read_the_same_to_the_person_who_asked(client) -> None:
    made = _live(client)
    _ask(client, made, headers=ANAND, text="[held] a")
    _ask(client, made, headers=LAKSHMI, text="[blocked] b")
    held = _mine(client, made, headers=ANAND).json()["items"][0]
    blocked = _mine(client, made, headers=LAKSHMI).json()["items"][0]
    for shape in (held, blocked):
        for per_question in ("id", "asked_at"):
            del shape[per_question]
    assert held == blocked
    assert held["status"] == AskerQuestionStatus.NOT_SENT.value
    assert held["notice_text"] and held["notice_language"] == "en"
    assert held["questions_ahead"] is None


def test_a_failed_question_says_so_and_is_not_called_not_sent(client) -> None:
    made = _live(client)
    _ask(client, made, text="[failed] x")
    item = QuestionAskerList.model_validate(_mine(client, made).json()).items[0]
    assert item.status is AskerQuestionStatus.FAILED
    assert item.notice_text


def test_the_asker_reads_only_their_own_questions(client) -> None:
    made = _live(client)
    _ask(client, made, headers=ANAND, text="mine")
    _ask(client, made, headers=LAKSHMI, text="hers")
    assert len(_mine(client, made, headers=ANAND).json()["items"]) == 1
    assert len(_mine(client, made, headers=LAKSHMI).json()["items"]) == 1
    assert _mine(client, made, headers={"X-Mock-User-Id": "nobody"}).json()["items"] == []


# --- no response carries a person's id ----------------------------------------------------------


def test_no_response_carries_the_askers_id(client) -> None:
    """Every response of every question route, read as the speaker, a moderator and the asker, with
    the asker's real id taken from the request: the id appears in none of them."""
    made = _live(client)
    secret = ANAND["X-Mock-User-Id"]
    bodies = [_ask(client, made, text="Can patience be learned?").text]
    bodies += [_ask(client, made, text="again").text]  # the 409's body too
    bodies += [_mine(client, made).text, _queue(client, made).text]
    bodies += [_queue(client, made, headers=MOD).text, _queue(client, made, headers=ADMIN).text]
    question_id = _mine(client, made).json()["items"][0]["id"]
    bodies.append(
        client.post(
            f"/sessions/{made.session.id}/questions/{question_id}/answered", headers=SPEAKER
        ).text
    )
    _ask(client, made, text="[held] x")
    bodies += [_mine(client, made).text, _queue(client, made).text]
    assert len(bodies) >= 8
    for body in bodies:
        assert secret not in body


# --- pressing "done" ----------------------------------------------------------------------------


def test_the_speaker_marks_a_question_answered_and_the_next_moves_up(client) -> None:
    made = _live(client)
    _ask(client, made, headers=ANAND, text="First")
    _ask(client, made, headers=LAKSHMI, text="Second")
    first, second = QuestionList.model_validate(_queue(client, made).json()).items
    resp = client.post(
        f"/sessions/{made.session.id}/questions/{first.id}/answered", headers=SPEAKER
    )
    assert resp.status_code == 200
    done = QuestionOut.model_validate(resp.json())
    assert done.status is SpeakerQuestionStatus.ANSWERED
    assert done.answered_at is not None and done.position is None
    queue = QuestionList.model_validate(_queue(client, made).json())
    by_id = {q.id: q for q in queue.items}
    assert by_id[first.id].status is SpeakerQuestionStatus.ANSWERED
    assert by_id[second.id].position == 1
    mine = QuestionAskerList.model_validate(_mine(client, made, headers=ANAND).json())
    assert mine.items[0].status is AskerQuestionStatus.ANSWERED


def test_pressing_done_twice_is_the_same_answer_not_an_error(client) -> None:
    # A retry after a dropped ack must not read as a failure, and must not move the time.
    made = _live(client)
    _ask(client, made)
    qid = QuestionList.model_validate(_queue(client, made).json()).items[0].id
    url = f"/sessions/{made.session.id}/questions/{qid}/answered"
    first = client.post(url, headers=SPEAKER)
    again = client.post(url, headers=SPEAKER)
    assert first.status_code == 200 and again.status_code == 200
    assert again.json() == first.json()


def test_a_question_left_unanswered_by_the_end_cannot_be_answered_after(client) -> None:
    made = _live(client)
    _ask(client, made)
    qid = QuestionList.model_validate(_queue(client, made).json()).items[0].id
    assert _done(client, made).status_code == 200  # the satsang ends
    url = f"/sessions/{made.session.id}/questions/{qid}/answered"
    assert client.post(url, headers=SPEAKER).status_code == 409


def test_only_the_speaker_or_a_moderator_presses_done_and_the_asker_cannot(client) -> None:
    made = _live(client)
    _ask(client, made)
    qid = QuestionList.model_validate(_queue(client, made).json()).items[0].id
    url = f"/sessions/{made.session.id}/questions/{qid}/answered"
    assert client.post(url, headers=ANAND).status_code == 404
    assert client.post(url, headers={}).status_code == 404
    assert client.post(url, headers=MOD).status_code == 200


def test_a_question_that_is_not_queued_cannot_be_answered(client) -> None:
    made = _live(client)
    asked = QuestionAskerOut.model_validate(_ask(client, made, text="[held] x").json())
    resp = client.post(
        f"/sessions/{made.session.id}/questions/{asked.id}/answered", headers=SPEAKER
    )
    assert resp.status_code == 404  # the speaker is not told a held question exists
    assert (
        client.post(
            f"/sessions/{made.session.id}/questions/nope/answered", headers=SPEAKER
        ).status_code
        == 404
    )


# --- when the satsang ends ----------------------------------------------------------------------


def test_when_the_satsang_ends_open_questions_are_left_unanswered(client) -> None:
    made = _live(client)
    _ask(client, made, headers=ANAND, text="First")
    _ask(client, made, headers=LAKSHMI, text="[held] b")
    queue = QuestionList.model_validate(_queue(client, made).json())
    assert [q.status for q in queue.items] == [SpeakerQuestionStatus.QUEUED]
    assert _done(client, made).status_code == 200
    after = QuestionList.model_validate(_queue(client, made).json())
    assert after.session_status is SatsangStatus.ENDED
    assert [(q.status, q.position) for q in after.items] == [
        (SpeakerQuestionStatus.UNANSWERED, None)
    ]
    assert _mine(client, made, headers=ANAND).json()["items"][0]["status"] == "unanswered"
    assert _mine(client, made, headers=LAKSHMI).json()["items"][0]["status"] == "not_sent"


def test_a_moderator_ending_it_by_hand_does_the_same(client) -> None:
    made = _live(client)
    _ask(client, made)
    assert client.post(f"/sessions/{made.session.id}/end", headers=MOD).status_code == 200
    assert _mine(client, made).json()["items"][0]["status"] == "unanswered"


# --- taking one back ----------------------------------------------------------------------------


def test_an_asker_may_take_a_question_back_while_it_is_only_received(client) -> None:
    made = _live(client)
    asked = QuestionAskerOut.model_validate(_ask(client, made).json())
    url = f"/sessions/{made.session.id}/questions/{asked.id}/withdraw"
    resp = client.post(url, headers=ANAND)
    assert resp.status_code == 200
    assert QuestionAskerOut.model_validate(resp.json()).status is AskerQuestionStatus.WITHDRAWN
    assert _queue(client, made).json()["items"] == []
    assert _ask(client, made, text="Another").status_code == 201


def test_a_question_the_speaker_may_already_see_cannot_be_taken_back(client) -> None:
    made = _live(client)
    asked = QuestionAskerOut.model_validate(_ask(client, made).json())
    _queue(client, made)  # settles it: now queued
    resp = client.post(f"/sessions/{made.session.id}/questions/{asked.id}/withdraw", headers=ANAND)
    assert resp.status_code == 409


def test_nobody_else_may_take_a_question_back(client) -> None:
    made = _live(client)
    asked = QuestionAskerOut.model_validate(_ask(client, made).json())
    url = f"/sessions/{made.session.id}/questions/{asked.id}/withdraw"
    assert client.post(url, headers=LAKSHMI).status_code == 404
    assert client.post(url, headers=SPEAKER).status_code == 404


# --- the original audio -------------------------------------------------------------------------


def test_the_speaker_can_open_the_original_audio_of_a_spoken_question(client) -> None:
    made = _live(client)
    _ask(client, made, source_lang="te", **VOICE)
    item = QuestionList.model_validate(_queue(client, made).json()).items[0]
    assert item.original_audio_url == (f"/sessions/{made.session.id}/questions/{item.id}/audio")
    resp = client.get(item.original_audio_url, headers=SPEAKER)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/")
    assert client.get(item.original_audio_url, headers=ANAND).status_code == 404
    assert client.get(item.original_audio_url, headers={}).status_code == 404


def test_a_typed_question_has_no_audio_to_open(client) -> None:
    made = _live(client)
    _ask(client, made, text="typed")
    item = QuestionList.model_validate(_queue(client, made).json()).items[0]
    assert item.original_audio_url is None
    url = f"/sessions/{made.session.id}/questions/{item.id}/audio"
    assert client.get(url, headers=SPEAKER).status_code == 404


def test_the_original_audio_of_a_held_question_is_not_served_to_the_speaker(client) -> None:
    """A spoken question cannot carry a marker in its words, so the mock reads it from the media
    reference: a uri containing `held` stands for audio the classifier held."""
    made = _live(client)
    held_voice = {"media_ref": {**VOICE["media_ref"], "uri": "media:held-0192b2f0"}}
    asked = QuestionAskerOut.model_validate(
        _ask(client, made, source_lang="te", **held_voice).json()
    )
    assert _queue(client, made).json()["items"] == []
    url = f"/sessions/{made.session.id}/questions/{asked.id}/audio"
    assert client.get(url, headers=SPEAKER).status_code == 404
    assert _mine(client, made).json()["items"][0]["status"] == "not_sent"


def test_reset_forgets_every_question(client) -> None:
    made = _live(client)
    _ask(client, made)
    assert mock_satsang._questions
    mock_satsang.reset()
    assert mock_satsang._questions == {}


def test_a_question_nobody_ruled_on_is_never_shown_to_the_speaker_when_the_satsang_ends(
    client,
) -> None:
    """The fail-closed rule meets the end of the satsang: a question that was still `received` when
    it ended is `unanswered` to its asker, but it never had a verdict, so it is not the speaker's to
    read. (Which is why the real table must remember WHEN a question was queued.)"""
    made = _live(client)
    asked = QuestionAskerOut.model_validate(_ask(client, made).json())
    assert _done(client, made).status_code == 200
    assert _queue(client, made).json()["items"] == []
    mine = QuestionAskerList.model_validate(_mine(client, made).json())
    assert [(q.id, q.status) for q in mine.items] == [(asked.id, AskerQuestionStatus.UNANSWERED)]
    url = f"/sessions/{made.session.id}/questions/{asked.id}/answered"
    assert client.post(url, headers=SPEAKER).status_code == 404
