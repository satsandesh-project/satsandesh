"""The Pranam Wall in the mock chat gateway: the rules the real routes will have (decisions 71 to 80).

The mock has no pipeline, so a pranam is `received` when sent and the next read moves it to
`waiting`. Markers in the uploaded BYTES pick what the computer "said": `[unchecked]` (it could not
check), `[hold]`, `[block]`; anything else is ALLOW.
"""

import itertools
import uuid

import pytest
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import pranams as mock_pranams
from contracts.chat.pranams import (
    PranamAnnouncementList,
    PranamReviewItem,
    PranamReviewList,
    PranamWall,
)
from fastapi.testclient import TestClient

from tests.test_mock_chat_satsang import ADMIN, MOD

_numbers = itertools.count(1)


@pytest.fixture
def client():
    mock_pranams.reset()
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_pranams.reset()


def _circle(client, kind: str = "announcement") -> str:
    body = {"name": f"Pranam circle {next(_numbers)}", "kind": kind}
    return client.post("/admin/circles", json=body, headers=ADMIN).json()["id"]


def _person(client, *circles: str, name: str = "Lakshmi", language: str = "en") -> dict:
    body = {"name": name, "preferred_language": language, "circle_ids": list(circles)}
    made = client.post("/admin/users", json=body, headers=ADMIN)
    return {"X-Mock-User-Id": made.json()["user"]["id"]}


def _announce(client, circle: str | None = None, text: str = "Satsang on Sunday") -> list[str]:
    body = {"text": text, "client_msg_id": str(uuid.uuid4()), "source_lang": "en"}
    body |= {"circle_id": circle} if circle else {"all_circles": True}
    return client.post("/admin/announcements", json=body, headers=ADMIN).json()["message_ids"]


def _media(client, data: bytes = b"pranam", duration_ms: int = 4000) -> dict:
    params = {"format": "webm_opus", "duration_ms": duration_ms}
    return client.post("/media", params=params, content=data).json()


def _send(client, who: dict, message_id: str, data: bytes = b"pranam", request_id=None, **extra):
    body = {
        "media_ref": _media(client, data),
        "client_request_id": request_id or str(uuid.uuid4()),
        **extra,
    }
    return client.post(f"/pranams/announcements/{message_id}", json=body, headers=who)


def _sent(client, who: dict, message_id: str, data: bytes = b"pranam") -> str:
    response = _send(client, who, message_id, data)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _approve(client, pranam_id: str, show_words: bool = False):
    client.get("/pranams/review", headers=MOD)  # the "pipeline" finishes on a read
    body = {"show_words": show_words}
    return client.post(f"/pranams/{pranam_id}/approve", json=body, headers=MOD)


def _wall(client, who: dict, message_id: str) -> PranamWall:
    response = client.get(f"/pranams/announcements/{message_id}", headers=who)
    assert response.status_code == 200, response.text
    return PranamWall.model_validate(response.json())


def _cards(client, who: dict, **params) -> PranamAnnouncementList:
    response = client.get("/pranams/announcements", params=params, headers=who)
    assert response.status_code == 200, response.text
    return PranamAnnouncementList.model_validate(response.json())


def _review(client, state: str = "waiting") -> list[PranamReviewItem]:
    response = client.get("/pranams/review", params={"state": state}, headers=MOD)
    assert response.status_code == 200, response.text
    return PranamReviewList.model_validate(response.json()).items


def _setup(client) -> tuple[str, str, dict, dict]:
    """A circle, one announcement in it, and two of its members."""
    circle = _circle(client)
    [message_id] = _announce(client, circle)
    lakshmi = _person(client, circle, name="Lakshmi")
    anand = _person(client, circle, name="Anand")
    return circle, message_id, lakshmi, anand


# --- nothing is heard before a person approves it ---------------------------------------------


@pytest.mark.parametrize("data", [b"pranam", b"[unchecked]", b"[hold]", b"[block]"])
def test_whatever_the_computer_says_a_person_decides(client, data: bytes) -> None:
    _, message_id, lakshmi, anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id, data)

    [item] = _review(client)
    assert item.id == pranam_id
    assert _wall(client, anand, message_id).items == []
    assert client.get(f"/pranams/{pranam_id}/audio", headers=anand).status_code == 404

    assert _approve(client, pranam_id).status_code == 200
    assert [t.id for t in _wall(client, anand, message_id).items] == [pranam_id]
    assert client.get(f"/pranams/{pranam_id}/audio", headers=anand).content == data


def test_the_review_item_carries_the_advice_or_says_not_checked(client) -> None:
    _, message_id, lakshmi, anand = _setup(client)
    _sent(client, lakshmi, message_id, b"[block]")
    _sent(client, anand, message_id, b"[unchecked]")

    blocked, unchecked = _review(client)  # oldest first: the queue is worked in order
    assert blocked.advice.action.value == "BLOCK" and blocked.english
    assert unchecked.advice is None and unchecked.transcript is None
    assert blocked.announcement.message_id == message_id
    assert blocked.display_name == "Lakshmi" and blocked.seconds == 4


def test_words_appear_only_if_the_moderator_says_so(client) -> None:
    _, message_id, lakshmi, anand = _setup(client)
    voice_only = _sent(client, lakshmi, message_id)
    with_words = _sent(client, anand, message_id)
    _approve(client, voice_only, show_words=False)
    _approve(client, with_words, show_words=True)

    tiles = {t.id: t for t in _wall(client, lakshmi, message_id).items}
    assert tiles[voice_only].words is None
    assert tiles[with_words].words.language == "en" and tiles[with_words].words.text


def test_there_are_no_words_to_show_when_nothing_was_transcribed(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id, b"[unchecked]")
    assert _approve(client, pranam_id, show_words=True).status_code == 409
    assert _approve(client, pranam_id, show_words=False).status_code == 200


def test_the_wall_is_newest_first_and_says_which_is_mine(client) -> None:
    _, message_id, lakshmi, anand = _setup(client)
    first, second = _sent(client, lakshmi, message_id), _sent(client, anand, message_id)
    _approve(client, first)
    _approve(client, second)

    tiles = _wall(client, lakshmi, message_id).items
    assert [(t.id, t.is_mine) for t in tiles] == [(second, False), (first, True)]


def test_a_placeholder_name_is_shown_as_a_devotee(client) -> None:
    circle = _circle(client)
    [message_id] = _announce(client, circle)
    who = _person(client, circle, name="Test Elder")
    _approve(client, _sent(client, who, message_id))
    assert [t.display_name for t in _wall(client, who, message_id).items] == ["A devotee"]


# --- only the announcement's circle -------------------------------------------------------------


def test_someone_outside_the_circle_sees_nothing_even_by_id(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    _approve(client, pranam_id)
    stranger = _person(client, _circle(client), name="Ravi")

    assert _cards(client, stranger).items == []
    assert client.get(f"/pranams/announcements/{message_id}", headers=stranger).status_code == 404
    assert client.get(f"/pranams/{pranam_id}/audio", headers=stranger).status_code == 404
    assert _send(client, stranger, message_id).status_code == 404
    withdraw = client.post(f"/pranams/{pranam_id}/withdraw", headers=stranger)
    assert withdraw.status_code == 404


def test_only_a_text_announcement_has_a_wall(client) -> None:
    group = _circle(client, kind="group")
    who = _person(client, group)
    body = {
        "client_msg_id": str(uuid.uuid4()),
        "target_type": "circle",
        "target_id": group,
        "kind": "text",
        "text": "hello",
    }
    message_id = client.post("/messages", json=body, headers=who).json()["id"]
    assert _cards(client, who).items == []
    assert _send(client, who, message_id).status_code == 404


def test_one_announcement_to_all_circles_is_one_card_and_one_wall(client) -> None:
    east, west = _circle(client), _circle(client)
    text = f"For everyone {uuid.uuid4()}"
    message_ids = _announce(client, text=text)
    both = _person(client, east, west, name="Both")
    west_only = _person(client, west, name="West")
    east_only = _person(client, east, name="East")

    [card] = [c for c in _cards(client, both).items if c.text == text]
    assert card.message_id in message_ids
    [west_card] = [c for c in _cards(client, west_only).items if c.text == text]
    [east_card] = [c for c in _cards(client, east_only).items if c.text == text]

    # Posted to the east copy by someone who is also in west: west hears it (decision 76).
    pranam_id = _sent(client, both, east_card.message_id)
    _approve(client, pranam_id)
    assert [t.id for t in _wall(client, west_only, west_card.message_id).items] == [pranam_id]
    # And a voice from west only is not for someone in east only.
    other = _sent(client, west_only, west_card.message_id)
    _approve(client, other)
    assert [t.id for t in _wall(client, east_only, east_card.message_id).items] == [pranam_id]
    assert client.get(f"/pranams/{other}/audio", headers=east_only).status_code == 404
    assert {t.id for t in _wall(client, both, card.message_id).items} == {pranam_id, other}


# --- sending: what is refused -------------------------------------------------------------------


def test_one_live_pranam_each_and_taking_it_back_allows_another(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    assert _send(client, lakshmi, message_id).status_code == 409
    withdrawn = client.post(f"/pranams/{pranam_id}/withdraw", headers=lakshmi)
    assert withdrawn.json()["state"] == "taken_back"
    # Saying it again is not an error, and another may now be sent.
    assert client.post(f"/pranams/{pranam_id}/withdraw", headers=lakshmi).status_code == 200
    assert _send(client, lakshmi, message_id).status_code == 201


def test_a_declined_pranam_allows_another_and_the_elder_learns_no_reason(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    _review(client)
    declined = client.post(f"/pranams/{pranam_id}/decline", json={"reason": "unclear"}, headers=MOD)
    assert declined.json()["state"] == "declined"

    card = client.get(f"/pranams/announcements/{message_id}", headers=lakshmi).json()
    assert card["announcement"]["my_pranam"]["state"] == "not_put_on_the_wall"
    assert "unclear" not in str(card)
    assert card["announcement"]["my_pranam"]["notice_text"]
    assert _send(client, lakshmi, message_id).status_code == 201


@pytest.mark.parametrize("what", ["decline", "remove"])
def test_one_not_put_up_can_still_be_taken_back_and_is_then_not_played(client, what) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    _review(client)
    if what == "remove":
        _approve(client, pranam_id)
    client.post(f"/pranams/{pranam_id}/{what}", json={"reason": "other"}, headers=MOD)

    withdrawn = client.post(f"/pranams/{pranam_id}/withdraw", headers=lakshmi)
    assert withdrawn.status_code == 200 and withdrawn.json()["state"] == "taken_back"
    assert client.get(f"/pranams/review/{pranam_id}/audio", headers=MOD).status_code == 404


def test_a_retry_returns_the_first_pranam(client) -> None:
    circle, message_id, lakshmi, _anand = _setup(client)
    request_id = str(uuid.uuid4())
    first = _send(client, lakshmi, message_id, request_id=request_id)
    again = _send(client, lakshmi, message_id, request_id=request_id)
    assert (again.status_code, again.json()["id"]) == (201, first.json()["id"])
    assert len(_review(client)) == 1
    [other] = _announce(client, circle, text="Another")
    assert _send(client, lakshmi, other, request_id=request_id).status_code == 409


def test_ten_a_day_and_then_no_more(client) -> None:
    circle = _circle(client)
    who = _person(client, circle)
    messages = [_announce(client, circle, text=f"Notice {i}")[0] for i in range(11)]
    for message_id in messages[:10]:
        pranam_id = _sent(client, who, message_id)
        # Taken back, it still counts towards the day.
        client.post(f"/pranams/{pranam_id}/withdraw", headers=who)
    assert _send(client, who, messages[10]).status_code == 429


def test_the_recording_must_be_an_upload_of_the_right_size(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    body = {
        "media_ref": {"uri": "media:nothing", "format": "webm_opus", "duration_ms": 4000},
        "client_request_id": str(uuid.uuid4()),
    }
    path = f"/pranams/announcements/{message_id}"
    assert client.post(path, json=body, headers=lakshmi).status_code == 422
    assert _send(client, lakshmi, message_id, b"x" * (256 * 1024 + 1)).status_code == 422
    assert _send(client, lakshmi, message_id, source_lang="fr").status_code == 422


@pytest.mark.parametrize("duration_ms", [999, 15_001])
def test_a_length_outside_one_to_fifteen_seconds_is_refused(client, duration_ms: int) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    body = {
        "media_ref": _media(client, duration_ms=duration_ms),
        "client_request_id": str(uuid.uuid4()),
    }
    path = f"/pranams/announcements/{message_id}"
    assert client.post(path, json=body, headers=lakshmi).status_code == 422


# --- the elder's own view ------------------------------------------------------------------------


def test_the_card_says_where_my_own_pranam_stands(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    [card] = _cards(client, lakshmi).items
    assert card.my_pranam is None
    pranam_id = _sent(client, lakshmi, message_id)
    [card] = _cards(client, lakshmi).items
    assert card.my_pranam.id == pranam_id and card.my_pranam.state.value == "being_checked"
    assert client.get(f"/pranams/{pranam_id}/audio", headers=lakshmi).status_code == 200
    _approve(client, pranam_id)
    [card] = _cards(client, lakshmi).items
    assert card.my_pranam.state.value == "on_the_wall"


def test_the_card_is_in_the_readers_language(client) -> None:
    circle = _circle(client)
    _announce(client, circle)
    [card] = _cards(client, _person(client, circle, language="te")).items
    assert (card.language, card.translated) == ("te", True)
    assert card.audio is not None
    [own] = _cards(client, _person(client, circle, language="en")).items
    assert (own.text, own.translated, own.audio) == ("Satsang on Sunday", False, None)


def test_announcements_are_newest_first_and_twenty_a_page(client) -> None:
    circle = _circle(client)
    who = _person(client, circle)
    for number in range(21):
        _announce(client, circle, text=f"Notice {number}")
    first = _cards(client, who)
    assert first.has_more and len(first.items) == 20 and first.items[0].text == "Notice 20"
    rest = _cards(client, who, before=first.items[-1].message_id)
    assert [c.text for c in rest.items] == ["Notice 0"] and not rest.has_more


# --- the moderator ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/pranams/review", None),
        ("get", "/pranams/review/some-id/audio", None),
        ("post", "/pranams/some-id/approve", {"show_words": False}),
        ("post", "/pranams/some-id/decline", {"reason": "other"}),
        ("post", "/pranams/some-id/remove", {"reason": "other"}),
    ],
)
def test_an_elder_cannot_use_the_moderator_routes(client, method, path, body) -> None:
    kwargs = {"headers": {"X-Mock-User-Id": "anand"}}
    if body is not None:
        kwargs["json"] = body
    assert client.request(method.upper(), path, **kwargs).status_code == 403


def test_a_moderator_outside_the_circle_reviews_and_hears_it(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id, b"the voice")
    audio = client.get(f"/pranams/review/{pranam_id}/audio", headers=MOD)
    assert audio.content == b"the voice"
    assert audio.headers["content-type"] == "audio/webm"


def test_removing_takes_it_off_the_wall(client) -> None:
    _, message_id, lakshmi, anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    remove = lambda: client.post(
        f"/pranams/{pranam_id}/remove", json={"reason": "hurtful"}, headers=MOD
    )
    assert remove().status_code == 409  # not shown yet
    _approve(client, pranam_id)
    assert remove().json()["state"] == "removed"
    assert _wall(client, anand, message_id).items == []
    assert client.get(f"/pranams/{pranam_id}/audio", headers=anand).status_code == 404
    assert [i.id for i in _review(client, "removed")] == [pranam_id]


def test_a_settled_pranam_is_not_decided_twice(client) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    assert _approve(client, pranam_id).status_code == 200
    assert _approve(client, pranam_id).status_code == 409
    decline = client.post(f"/pranams/{pranam_id}/decline", json={"reason": "other"}, headers=MOD)
    assert decline.status_code == 409
    assert _approve(client, str(uuid.uuid4())).status_code == 404


def test_no_response_carries_anyones_id(client) -> None:
    _, message_id, lakshmi, anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    _approve(client, pranam_id, show_words=True)
    bodies = [
        client.get("/pranams/announcements", headers=anand).text,
        client.get(f"/pranams/announcements/{message_id}", headers=anand).text,
        client.get("/pranams/review", params={"state": "shown"}, headers=MOD).text,
    ]
    for body in bodies:
        assert lakshmi["X-Mock-User-Id"] not in body


@pytest.mark.parametrize("state", ["just sent", "waiting", "shown"])
def test_a_withdrawn_recording_is_not_played_to_a_moderator(client, state) -> None:
    _, message_id, lakshmi, _anand = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    if state != "just sent":
        _review(client)
    if state == "shown":
        _approve(client, pranam_id)
    audio = f"/pranams/review/{pranam_id}/audio"
    assert client.get(audio, headers=MOD).status_code == 200
    assert client.post(f"/pranams/{pranam_id}/withdraw", headers=lakshmi).status_code == 200
    assert client.get(audio, headers=MOD).status_code == 404


def test_a_moderator_cannot_approve_their_own(client) -> None:
    _, message_id, lakshmi, _ = _setup(client)
    pranam_id = _sent(client, lakshmi, message_id)
    client.get("/pranams/review", headers=MOD)  # the "pipeline" finishes on a read
    themself = {**MOD, **lakshmi}
    body = {"show_words": False}
    refused = client.post(f"/pranams/{pranam_id}/approve", json=body, headers=themself)
    assert refused.status_code == 403
    assert _approve(client, pranam_id).status_code == 200  # another moderator can
