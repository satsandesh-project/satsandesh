"""The speaker's translated cards, in the mock chat gateway (what the listen page and the speaker's box
build against before the real routes exist). Decisions W12-1 to W12-9, OPEN_QUESTIONS Week 12.

Same rules as the real routes will have: only the satsang's speaker and admins post (a moderator does not);
a card may be prepared before the satsang is live but shown only while it is; nothing once it is over; a
card is held back by the stream's delay and comes down after its lifetime, on a clear, when another card
replaces it, or when the satsang ends; a listener reads it in THEIR language (the speaker's own words
when that language is not ready, is down, or cannot be made); and **no response carries a person's id**.

The mock has no models, so it stands them in deterministically: a translation is `[hi] <text>`, the English
of a non-English card is `[en] <text>`, and `[slow]` or `[render down]` in the text makes the Hindi and
Telugu renderings late (one poll) or degraded. The clock is the mock's `_now`, which these tests move.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import satsang as mock_satsang
from contracts.chat.satsang import (
    MAX_CAPTION_TEXT_LENGTH,
    CaptionCardPosterList,
    CaptionCardPosterOut,
    CaptionCardStatus,
    CaptionCurrentOut,
    SatsangSessionCreated,
)
from fastapi.testclient import TestClient

from tests.test_mock_chat_satsang import ADMIN, MOD, _done, _publish, _schedule

SPEAKER = {"X-Mock-User-Id": "user-swami-1"}
ANAND = {"X-Mock-User-Id": "anand-private-id-123"}
LAKSHMI = {"X-Mock-User-Id": "lakshmi-private-id-456"}


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    clk = _Clock()
    monkeypatch.setattr(mock_satsang, "_now", lambda: clk.now)
    return clk


@pytest.fixture
def client(clock):
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_satsang.reset()
    mock_admin._actions.clear()


def _live(client) -> SatsangSessionCreated:
    made = _schedule(client, minutes=5)
    assert _publish(client, made).status_code == 200
    return made


def _post(client, made, headers=SPEAKER, text="Truth alone triumphs.", source="en", **extra):
    body = {"text": text, "source_language": source} | extra
    return client.post(f"/sessions/{made.session.id}/captions", json=body, headers=headers)


def _show(client, made, card_id, headers=SPEAKER):
    return client.post(f"/sessions/{made.session.id}/captions/{card_id}/show", headers=headers)


def _clear(client, made, card_id, headers=SPEAKER):
    return client.post(f"/sessions/{made.session.id}/captions/{card_id}/clear", headers=headers)


def _poll(client, made, lang="hi", headers=ANAND, **kw):
    return client.get(
        f"/sessions/{made.session.id}/captions/current",
        params={"lang": lang},
        headers=headers,
        **kw,
    )


def _shown(client, clock, made, text="Truth alone triumphs.", source="en"):
    """A card prepared and shown now (the clock moved on first so the limits never get in the way)."""
    clock.advance(30)
    card = _post(client, made, text=text, source=source).json()
    assert _show(client, made, card["id"]).status_code == 200
    return card


# --- who may post, and when ---------------------------------------------------------------------


def test_the_speaker_and_an_admin_may_post_and_nobody_else(client, clock) -> None:
    made = _live(client)
    assert _post(client, made).status_code == 201
    clock.advance(10)
    assert _post(client, made, headers=ADMIN).status_code == 201
    clock.advance(10)
    assert _post(client, made, headers=MOD).status_code == 403  # a moderator judges, does not speak
    assert _post(client, made, headers=ANAND).status_code == 403
    assert _post(client, made, headers={}).status_code == 403


def test_an_unknown_satsang_is_a_404(client) -> None:
    resp = client.post("/sessions/nope/captions", json={"text": "x"}, headers=SPEAKER)
    assert resp.status_code == 404


def test_a_card_can_be_prepared_before_the_satsang_is_live_but_not_shown(client) -> None:
    made = _schedule(client, minutes=30)
    card = _post(client, made)
    assert card.status_code == 201
    assert _show(client, made, card.json()["id"]).status_code == 409


def test_nothing_can_be_posted_or_shown_once_the_satsang_is_over(client, clock) -> None:
    made = _live(client)
    card = _post(client, made).json()
    assert _done(client, made).status_code == 200
    clock.advance(30)
    assert _post(client, made).status_code == 409
    assert _show(client, made, card["id"]).status_code == 409


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_card_is_refused(client, text) -> None:
    assert _post(client, _live(client), text=text).status_code == 422


def test_the_length_limit(client, clock) -> None:
    made = _live(client)
    assert _post(client, made, text="a" * MAX_CAPTION_TEXT_LENGTH).status_code == 201
    clock.advance(10)
    assert _post(client, made, text="a" * (MAX_CAPTION_TEXT_LENGTH + 1)).status_code == 422


# --- limits (W12-9) -----------------------------------------------------------------------------


def test_a_second_card_too_soon_is_refused_and_one_later_is_not(client, clock) -> None:
    made = _live(client)
    assert _post(client, made).status_code == 201
    clock.advance(mock_satsang.CREATE_INTERVAL_S - 1)
    assert _post(client, made).status_code == 429
    clock.advance(2)
    assert _post(client, made).status_code == 201


def test_only_so_many_cards_may_wait(client, clock) -> None:
    made = _live(client)
    for _ in range(mock_satsang.MAX_WAITING_CARDS):
        assert _post(client, made).status_code == 201
        clock.advance(mock_satsang.CREATE_INTERVAL_S)
    assert _post(client, made).status_code == 409


def test_a_show_too_soon_after_another_is_refused_and_the_first_comes_down(client, clock) -> None:
    made = _live(client)
    first = _post(client, made, text="one").json()
    clock.advance(10)
    second = _post(client, made, text="two").json()
    assert _show(client, made, first["id"]).status_code == 200
    clock.advance(mock_satsang.SHOW_INTERVAL_S - 1)
    assert _show(client, made, second["id"]).status_code == 429
    clock.advance(2)
    assert _show(client, made, second["id"]).status_code == 200
    cards = {
        c["id"]: c
        for c in client.get(f"/sessions/{made.session.id}/captions", headers=SPEAKER).json()[
            "items"
        ]
    }
    assert cards[first["id"]]["status"] == "cleared" and cards[second["id"]]["status"] == "shown"


# --- delivery: held back, then up, then down (W12-5 to W12-7) ------------------------------------


def test_the_card_is_held_back_by_the_stream_delay(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made)
    now = CaptionCurrentOut.model_validate(_poll(client, made).json())
    assert now.card is not None and now.card.visible_in_s == mock_satsang.CARD_DELAY_S
    clock.advance(mock_satsang.CARD_DELAY_S)
    assert _poll(client, made).json()["card"]["visible_in_s"] == 0


def test_the_card_comes_down_after_its_lifetime(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made)
    clock.advance(mock_satsang.CARD_DELAY_S + mock_satsang.CARD_LIFETIME_S - 1)
    assert _poll(client, made).json()["card"] is not None
    clock.advance(2)
    assert _poll(client, made).json()["card"] is None


def test_a_clear_takes_it_down_after_the_stream_delay_and_can_be_repeated(client, clock) -> None:
    made = _live(client)
    card = _shown(client, clock, made)
    clock.advance(mock_satsang.CARD_DELAY_S)
    assert _clear(client, made, card["id"]).status_code == 200
    assert _poll(client, made).json()["card"]["expires_in_s"] == mock_satsang.CARD_DELAY_S
    clock.advance(mock_satsang.CARD_DELAY_S + 1)
    assert _poll(client, made).json()["card"] is None
    assert _clear(client, made, card["id"]).status_code == 200


def test_a_replaced_card_stays_up_until_the_new_one_appears(client, clock) -> None:
    made = _live(client)
    first = _shown(client, clock, made, text="one")
    clock.advance(20)
    second = _post(client, made, text="two")
    assert second.status_code == 201
    assert _show(client, made, second.json()["id"]).status_code == 200
    now = _poll(client, made).json()["card"]
    assert now["id"] == first["id"] and now["expires_in_s"] == mock_satsang.CARD_DELAY_S
    clock.advance(mock_satsang.CARD_DELAY_S)
    assert _poll(client, made).json()["card"]["id"] == second.json()["id"]


def test_the_end_of_the_satsang_clears_the_card(client, clock) -> None:
    made = _live(client)
    card = _shown(client, clock, made)
    clock.advance(mock_satsang.CARD_DELAY_S)
    assert _done(client, made).status_code == 200
    out = CaptionCurrentOut.model_validate(_poll(client, made).json())
    assert out.card is None and out.session_status.value == "ended"
    listed = client.get(f"/sessions/{made.session.id}/captions", headers=SPEAKER).json()["items"]
    assert [c["status"] for c in listed if c["id"] == card["id"]] == ["cleared"]


def test_a_listener_of_another_satsang_gets_nothing(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made)
    other = _schedule(client, minutes=60, title="Another")
    clock.advance(mock_satsang.CARD_DELAY_S)
    assert _poll(client, other).json()["card"] is None


def test_a_listener_who_joins_late_gets_the_current_card(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made)
    clock.advance(mock_satsang.CARD_DELAY_S + 30)
    card = _poll(client, made, headers=LAKSHMI).json()["card"]
    assert card["visible_in_s"] == 0 and 0 < card["expires_in_s"] <= mock_satsang.CARD_LIFETIME_S


def test_an_unchanged_card_answers_304_to_its_etag(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made)
    first = _poll(client, made)
    etag = first.headers["etag"]
    assert _poll(client, made, headers=ANAND | {"If-None-Match": etag}).status_code == 304
    clock.advance(mock_satsang.CARD_DELAY_S)
    assert _poll(client, made, headers=ANAND | {"If-None-Match": etag}).status_code == 200


# --- the language the listener reads (W12-2 to W12-4) ---------------------------------------------


def test_each_listener_reads_the_card_in_their_language(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made, text="Truth alone triumphs.", source="en")
    hindi = _poll(client, made, lang="hi").json()["card"]
    assert (hindi["text"], hindi["language"], hindi["in_your_language"]) == (
        "[hi] Truth alone triumphs.",
        "hi",
        True,
    )
    assert hindi["audio_url"] and hindi["audio_url"].endswith("/audio/hi")
    english = _poll(client, made, lang="en").json()["card"]
    assert (english["text"], english["language"], english["in_your_language"]) == (
        "Truth alone triumphs.",
        "en",
        True,
    )
    assert english["audio_url"] is None  # no English voice


def test_a_non_english_card_is_pivoted_and_the_speakers_own_language_reads_the_original(
    client, clock
) -> None:
    made = _live(client)
    _shown(client, clock, made, text="సత్యమే జయిస్తుంది.", source="te")
    assert _poll(client, made, lang="te").json()["card"]["text"] == "సత్యమే జయిస్తుంది."
    assert (
        _poll(client, made, lang="te").json()["card"]["audio_url"] is None
    )  # they hear the speaker
    assert _poll(client, made, lang="en").json()["card"]["text"] == "[en] సత్యమే జయిస్తుంది."
    assert _poll(client, made, lang="hi").json()["card"]["text"] == "[hi] [en] సత్యమే జయిస్తుంది."


def test_a_language_still_being_made_reads_as_translating_and_then_arrives(client, clock) -> None:
    made = _live(client)
    _shown(client, clock, made, text="[slow] Truth alone triumphs.")
    clock.advance(mock_satsang.CARD_DELAY_S)
    early = _poll(client, made, lang="hi").json()["card"]
    assert early["translation_pending"] is True and early["in_your_language"] is False
    assert early["language"] == "en" and early["audio_url"] is None
    later = _poll(client, made, lang="hi").json()["card"]
    assert (
        later["translation_pending"] is False
        and later["in_your_language"] is True
        and later["language"] == "hi"
    )


def test_with_render_down_the_card_stays_in_the_speakers_language_marked_degraded(
    client, clock
) -> None:
    made = _live(client)
    _shown(client, clock, made, text="[render down] Truth alone triumphs.")
    clock.advance(mock_satsang.CARD_DELAY_S)
    card = _poll(client, made, lang="hi").json()["card"]
    assert card["degraded"] is True and card["translation_pending"] is False
    assert (
        card["language"] == "en" and card["in_your_language"] is False and card["audio_url"] is None
    )


def test_a_language_the_pipeline_cannot_translate_is_shown_as_typed(client, clock) -> None:
    made = _live(client)
    card = _shown(client, clock, made, text="सत्यमेव जयते", source="sa")
    poster = CaptionCardPosterOut.model_validate(
        client.get(f"/sessions/{made.session.id}/captions", headers=SPEAKER).json()["items"][0]
    )
    assert poster.translatable is False and poster.renderings == []
    clock.advance(mock_satsang.CARD_DELAY_S)
    for lang in ("hi", "te", "en"):
        shown = _poll(client, made, lang=lang).json()["card"]
        assert shown["text"] == "सत्यमेव जयते" and shown["in_your_language"] is False
        assert (
            shown["translation_pending"] is False
            and shown["degraded"] is False
            and shown["audio_url"] is None
        )
    assert card["id"]


def test_the_languages_rendered_are_all_but_the_source_and_english(client, clock) -> None:
    made = _live(client)
    clock.advance(30)
    for source, expected in (("en", {"hi", "te"}), ("te", {"hi"}), ("hi", {"te"})):
        card = _post(client, made, source=source).json()
        clock.advance(10)
        listed = client.get(f"/sessions/{made.session.id}/captions", headers=SPEAKER).json()[
            "items"
        ]
        got = next(c for c in listed if c["id"] == card["id"])
        assert {r["language"] for r in got["renderings"]} == expected, source


# --- the poster's side ---------------------------------------------------------------------------


def test_the_poster_sees_a_preview_with_the_english_and_every_language(client, clock) -> None:
    made = _live(client)
    clock.advance(30)
    _post(client, made, text="సత్యమే జయిస్తుంది.", source="te")
    listed = CaptionCardPosterList.model_validate(
        client.get(f"/sessions/{made.session.id}/captions", headers=SPEAKER).json()
    )
    (card,) = listed.items
    assert card.status is CaptionCardStatus.READY and card.pivot_text_en == "[en] సత్యమే జయిస్తుంది."
    assert [(r.language, r.text) for r in card.renderings] == [("hi", "[hi] [en] సత్యమే జయిస్తుంది.")]


def test_a_listener_cannot_read_the_posters_list_or_show_or_clear(client, clock) -> None:
    made = _live(client)
    card = _post(client, made).json()
    assert client.get(f"/sessions/{made.session.id}/captions", headers=ANAND).status_code == 403
    assert _show(client, made, card["id"], headers=ANAND).status_code == 403
    assert _clear(client, made, card["id"], headers=ANAND).status_code == 403


def test_the_audio_is_served_only_for_a_card_that_was_shown(client, clock) -> None:
    made = _live(client)
    clock.advance(30)
    card = _post(client, made).json()
    url = f"/sessions/{made.session.id}/captions/{card['id']}/audio/hi"
    assert client.get(url, headers=ANAND).status_code == 404
    _show(client, made, card["id"])
    assert client.get(url, headers=ANAND).status_code == 200
    assert (
        client.get(
            f"/sessions/{made.session.id}/captions/{card['id']}/audio/en", headers=ANAND
        ).status_code
        == 404
    )


def test_no_response_carries_a_persons_id(client, clock) -> None:
    made = _live(client)
    card = _shown(client, clock, made)
    clock.advance(mock_satsang.CARD_DELAY_S)
    bodies = [
        client.get(f"/sessions/{made.session.id}/captions", headers=SPEAKER).text,
        _poll(client, made).text,
        _poll(client, made, headers=LAKSHMI, lang="te").text,
        json.dumps(card),
    ]
    for body in bodies:
        for secret in ("user-swami-1", "anand-private-id-123", "lakshmi-private-id-456", "admin-1"):
            assert secret not in body, secret
