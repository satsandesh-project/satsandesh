"""The card routes under `/sessions/{id}/captions` (app/satsang_captions.py), against the shapes in
contracts/chat/satsang.py (PR #253), the store (PR #256) and the real database.

Real signed tokens, so the whole auth path runs, and the scripted AI of the message pipeline
(tests/_fake_ai.py) behind the render job. Written before app/satsang_captions.py exists. What to read
first:

- **Only the satsang's speaker and admins post** (W12-1): a moderator, an elder or a stranger gets 403,
  an unknown satsang 404. The mock (#253) holds the same rules; the structural test at the end of this
  file pins that the real routes and the mock expose the same paths.
- **Delivery is polling** (W12-5): `GET .../captions/current` returns the card in the caller's language,
  held back by the stream's delay, down after its lifetime, and **never writes**: it is one short read
  (the gateway stalls above 15 requests at once, so a poll must be cheap).
- **No response carries a person's id**: the assertions are on the SERIALIZED text, the check
  OPEN_QUESTIONS #25 lacked.
- **Time is the module's `_now`**, which these tests move; cards are made with that clock, not the
  database's, so the limits are testable without sleeping.

These are tests over HTTP (TestClient) against Postgres with a scripted AI. They are not a test of the
real AI services, a phone, or a person; the measurement in the PR is the real-model run.
"""

import hashlib
import json
import secrets
import shutil
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.satsang import (
    CaptionCardPosterList,
    CaptionCardPosterOut,
    CaptionCardStatus,
    CaptionCurrentOut,
)
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import pipeline, satsang_captions
from app.config import get_settings
from app.db.models import User as DbUser
from app.db.satsang import SatsangSession
from app.db.satsang_captions import CaptionCard, get_card, show_card
from app.tokens import issue_token
from tests._fake_ai import FakeAi

START = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)

# --- harness -----------------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    clk = _Clock()
    monkeypatch.setattr(satsang_captions, "_now", lambda: clk.now)
    return clk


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


@pytest.fixture
def swami(db_session):
    return _user(db_session, "Swami Ananda", language="te")


@pytest.fixture
def admin(db_session):
    return _user(db_session, "Admin Ravi", "admin", language="hi")


@pytest.fixture
def mod(db_session):
    return _user(db_session, "Mohan", "moderator")


@pytest.fixture
def anand(db_session):
    return _user(db_session, "Anand", language="te")


@pytest.fixture
def bhavna(db_session):
    return _user(db_session, "Bhavna", language="hi")


@pytest.fixture
def john(db_session):
    return _user(db_session, "John", language="en")


def _satsang(db_session, speaker, creator, status="live", key="the-stream-key"):
    now = datetime.now(UTC)
    row = SatsangSession(
        title="Thursday discourse",
        speaker_user_id=speaker.id,
        scheduled_start_at=now + timedelta(hours=1),
        stream_key_sha256=hashlib.sha256((key or secrets.token_urlsafe(16)).encode()).hexdigest(),
        created_by=creator.id,
        status=status,
        started_at=now if status in ("live", "ended") else None,
        ended_at=now if status == "ended" else None,
    )
    db_session.add(row)
    db_session.commit()
    return row


@pytest.fixture
def live(db_session, swami, mod, clock):
    return _satsang(db_session, swami, mod)


def _post(client, satsang, who, text="Truth alone triumphs.", **extra):
    return client.post(
        f"/sessions/{satsang.id}/captions", json={"text": text} | extra, headers=_as(who)
    )


def _made(
    client, satsang, who, clock, text="Truth alone triumphs.", **extra
) -> CaptionCardPosterOut:
    clock.advance(30)  # past every limit
    resp = _post(client, satsang, who, text, **extra)
    assert resp.status_code == 201, resp.text
    return CaptionCardPosterOut.model_validate(resp.json())


def _show(client, satsang, card_id, who):
    return client.post(f"/sessions/{satsang.id}/captions/{card_id}/show", headers=_as(who))


def _clear(client, satsang, card_id, who):
    return client.post(f"/sessions/{satsang.id}/captions/{card_id}/clear", headers=_as(who))


def _list(client, satsang, who):
    return client.get(f"/sessions/{satsang.id}/captions", headers=_as(who))


def _poll(client, satsang, who, lang=None, **headers):
    params = {} if lang is None else {"lang": lang}
    return client.get(
        f"/sessions/{satsang.id}/captions/current", params=params, headers=_as(who) | headers
    )


def _render(db_session, card):
    satsang_captions.handle_render_card(db_session, {"card_id": card.id})
    db_session.commit()
    db_session.expire_all()


def _up(client, db_session, satsang, who, clock, **kw) -> CaptionCardPosterOut:
    """A card made, rendered and shown now."""
    card = _made(client, satsang, who, clock, **kw)
    _render(db_session, card)
    assert _show(client, satsang, card.id, who).status_code == 200
    return card


# --- who may post, and when (W12-1) ---------------------------------------------------------------


def test_the_speaker_and_an_admin_may_post_and_nobody_else(
    client, live, swami, admin, mod, anand, clock
) -> None:
    first = _post(client, live, swami)
    assert first.status_code == 201, first.text
    CaptionCardPosterOut.model_validate(first.json())
    clock.advance(10)
    assert _post(client, live, admin).status_code == 201
    clock.advance(10)
    assert _post(client, live, mod).status_code == 403, (
        "a moderator judges; the speaker's words are theirs"
    )
    assert _post(client, live, anand).status_code == 403
    assert client.post(f"/sessions/{live.id}/captions", json={"text": "x"}).status_code == 401


def test_an_unknown_satsang_is_a_404(client, swami, clock) -> None:
    assert _post(client, type("S", (), {"id": uuid.uuid4()})(), swami).status_code == 404
    assert _post(client, type("S", (), {"id": "not-an-id"})(), swami).status_code == 404


def test_a_card_made_by_an_admin_defaults_to_the_speakers_language_not_theirs(
    client, live, admin, clock
) -> None:
    card = _made(
        client, live, admin, clock
    )  # the admin's own language is Hindi, the speaker's Telugu
    assert card.source_language == "te"
    assert [r.language for r in card.renderings] == ["hi"]


def test_a_given_source_language_is_kept_and_decides_which_languages_are_rendered(
    client, live, swami, clock
) -> None:
    english = _made(client, live, swami, clock, source_language="en")
    assert english.source_language == "en" and [r.language for r in english.renderings] == [
        "hi",
        "te",
    ]
    hindi = _made(client, live, swami, clock, source_language="hi")
    assert [r.language for r in hindi.renderings] == ["te"]


def test_a_language_the_pipeline_cannot_translate_is_ready_at_once_with_no_renderings(
    client, live, swami, clock
) -> None:
    card = _made(client, live, swami, clock, text="सत्यमेव जयते", source_language="sa")
    assert card.status is CaptionCardStatus.READY and card.translatable is False
    assert card.renderings == [] and card.pivot_text_en is None


def test_a_card_can_be_prepared_before_the_satsang_is_live_but_not_shown(
    client, db_session, swami, mod, clock
) -> None:
    waiting = _satsang(db_session, swami, mod, status="scheduled")
    card = _made(client, waiting, swami, clock)
    assert _show(client, waiting, card.id, swami).status_code == 409


def test_nothing_is_accepted_once_the_satsang_has_ended(
    client, db_session, live, swami, clock
) -> None:
    card = _made(client, live, swami, clock)
    live.status = "ended"  # the sessions table ties the times to the status
    live.ended_at = datetime.now(UTC) + timedelta(seconds=1)
    db_session.commit()
    clock.advance(30)
    assert _post(client, live, swami).status_code == 409
    assert _show(client, live, card.id, swami).status_code == 409


def test_nothing_is_accepted_once_the_satsang_was_called_off(
    client, db_session, swami, mod, clock
) -> None:
    # A satsang can only be called off before it starts (the database refuses live -> cancelled).
    waiting = _satsang(db_session, swami, mod, status="scheduled")
    card = _made(client, waiting, swami, clock)
    waiting.status = "cancelled"
    db_session.commit()
    clock.advance(30)
    assert _post(client, waiting, swami).status_code == 409
    assert _show(client, waiting, card.id, swami).status_code == 409


@pytest.mark.parametrize("text", ["", "   ", "x" * 201])
def test_an_empty_or_overlong_card_is_refused(client, live, swami, clock, text) -> None:
    assert _post(client, live, swami, text).status_code == 422


def test_control_characters_are_removed_before_the_card_is_kept(client, live, swami, clock) -> None:
    resp = _post(client, live, swami, "Truth\x00 alone\x07 triumphs.")
    assert resp.status_code == 201 and resp.json()["text"] == "Truth alone triumphs."


# --- limits (W12-9) -----------------------------------------------------------------------------


def test_a_card_made_a_moment_after_the_last_is_refused_and_one_later_is_not(
    client, live, swami, clock
) -> None:
    assert _post(client, live, swami).status_code == 201
    clock.advance(satsang_captions.CREATE_INTERVAL_S - 1)
    assert _post(client, live, swami).status_code == 429
    clock.advance(2)
    assert _post(client, live, swami).status_code == 201


def test_only_so_many_cards_may_wait(client, live, swami, clock) -> None:
    for _ in range(satsang_captions.MAX_WAITING_CARDS):
        assert _post(client, live, swami).status_code == 201
        clock.advance(satsang_captions.CREATE_INTERVAL_S)
    assert _post(client, live, swami).status_code == 409


def test_a_show_a_moment_after_another_is_refused_and_the_first_comes_down(
    client, live, swami, clock
) -> None:
    first = _made(client, live, swami, clock, text="one")
    second = _made(client, live, swami, clock, text="two")
    assert _show(client, live, first.id, swami).status_code == 200
    clock.advance(satsang_captions.SHOW_INTERVAL_S - 1)
    assert _show(client, live, second.id, swami).status_code == 429
    clock.advance(2)
    assert _show(client, live, second.id, swami).status_code == 200
    states = {
        c.id: c.status
        for c in CaptionCardPosterList.model_validate(_list(client, live, swami).json()).items
    }
    assert (
        states[first.id] is CaptionCardStatus.CLEARED
        and states[second.id] is CaptionCardStatus.SHOWN
    )


# --- show and clear -----------------------------------------------------------------------------


def test_two_shows_at_the_same_moment_give_the_second_a_409_not_a_500(
    client, db_session, engine, live, swami, clock
) -> None:
    """Both presses pass the interval check before either has committed; the database then lets only
    one card be up (`uq_caption_cards_one_shown`), and the loser must be told so."""
    first = _made(client, live, swami, clock, text="one")
    second = _made(client, live, swami, clock, text="two")
    url = f"/sessions/{live.id}/captions/{second.id}/show"
    headers = _as(swami)
    answer: dict = {}

    def press() -> None:
        try:
            answer["response"] = client.post(url, headers=headers)
        except IntegrityError as exc:  # the test client re-raises what would have been a 500
            answer["error"] = exc

    with Session(engine) as other, engine.connect() as watch:
        # the first press, held just before its commit
        show_card(other, uuid.UUID(first.id), now=clock.now, delay_s=15, lifetime_s=120)
        request = threading.Thread(target=press)
        request.start()
        deadline = time.monotonic() + 10
        waiting = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
        while not watch.execute(waiting).scalar() and time.monotonic() < deadline:
            time.sleep(0.05)
        other.commit()
        request.join(timeout=10)

    assert "error" not in answer, type(answer["error"]).__name__
    assert answer["response"].status_code == 409, answer["response"].text
    states = {
        c.id: c.status
        for c in CaptionCardPosterList.model_validate(_list(client, live, swami).json()).items
    }
    assert states[first.id] is CaptionCardStatus.SHOWN
    assert states[second.id] is not CaptionCardStatus.SHOWN


def test_showing_sets_the_three_times_from_the_delay_and_the_lifetime(
    client, live, swami, clock
) -> None:
    card = _made(client, live, swami, clock)
    shown = CaptionCardPosterOut.model_validate(_show(client, live, card.id, swami).json())
    assert shown.status is CaptionCardStatus.SHOWN and shown.shown_at == clock.now
    assert shown.visible_at == clock.now + timedelta(seconds=satsang_captions.CARD_DELAY_S)
    assert shown.expires_at == shown.visible_at + timedelta(
        seconds=satsang_captions.CARD_LIFETIME_S
    )


def test_showing_twice_and_clearing_twice_answer_the_same_and_a_cleared_card_is_not_shown(
    client, live, swami, clock
) -> None:
    card = _made(client, live, swami, clock)
    assert _show(client, live, card.id, swami).status_code == 200
    assert _show(client, live, card.id, swami).status_code == 200
    assert _clear(client, live, card.id, swami).status_code == 200
    assert _clear(client, live, card.id, swami).status_code == 200
    clock.advance(30)
    assert _show(client, live, card.id, swami).status_code == 409


def test_a_listener_or_moderator_cannot_read_show_or_clear(
    client, live, swami, anand, mod, clock
) -> None:
    card = _made(client, live, swami, clock)
    for stranger in (anand, mod):
        assert _list(client, live, stranger).status_code == 403
        assert _show(client, live, card.id, stranger).status_code == 403
        assert _clear(client, live, card.id, stranger).status_code == 403


def test_a_card_of_another_satsang_is_not_found_under_this_one(
    client, db_session, live, swami, mod, clock
) -> None:
    other_speaker = _user(db_session, "Other Swami")
    other = _satsang(db_session, other_speaker, mod, status="scheduled", key="another-key")
    card = _made(client, other, other_speaker, clock)
    assert _show(client, live, card.id, swami).status_code == 404
    assert _clear(client, live, card.id, swami).status_code == 404


def test_the_poster_sees_a_preview_with_the_english_and_each_language(
    client, db_session, live, swami, clock, fake
) -> None:
    card = _made(client, live, swami, clock)
    listed = CaptionCardPosterList.model_validate(_list(client, live, swami).json())
    assert (
        listed.items[0].renderings[0].status.value == "pending"
        and listed.items[0].pivot_text_en is None
    )
    _render(db_session, card)
    (got,) = CaptionCardPosterList.model_validate(_list(client, live, swami).json()).items
    assert got.status is CaptionCardStatus.READY and got.pivot_text_en == fake.pivot_text
    assert [(r.language, r.text) for r in got.renderings] == [("hi", f"[hi] {fake.pivot_text}")]


# --- delivery: held back, then up, then down (W12-5 to W12-7) ---------------------------------------


def test_the_card_is_held_back_by_the_stream_delay(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock)
    waiting = CaptionCurrentOut.model_validate(_poll(client, live, anand).json())
    assert waiting.card is not None and waiting.card.visible_in_s == satsang_captions.CARD_DELAY_S
    clock.advance(satsang_captions.CARD_DELAY_S)
    assert _poll(client, live, anand).json()["card"]["visible_in_s"] == 0


def test_the_card_comes_down_after_its_lifetime(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S + satsang_captions.CARD_LIFETIME_S - 1)
    assert _poll(client, live, anand).json()["card"] is not None
    clock.advance(2)
    assert _poll(client, live, anand).json()["card"] is None


def test_a_clear_takes_it_down_after_the_stream_delay_like_the_show_did(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    card = _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S)
    assert _clear(client, live, card.id, swami).status_code == 200
    # the speaker sees it down at once; a listener is still hearing what it went with
    cleared = CaptionCardPosterOut.model_validate(_list(client, live, swami).json()["items"][0])
    assert cleared.status is CaptionCardStatus.CLEARED
    still = _poll(client, live, anand).json()["card"]
    assert still is not None and still["expires_in_s"] == satsang_captions.CARD_DELAY_S
    clock.advance(satsang_captions.CARD_DELAY_S - 1)
    assert _poll(client, live, anand).json()["card"] is not None
    clock.advance(2)
    assert _poll(client, live, anand).json()["card"] is None


def test_a_clear_changes_the_etag_so_a_listener_re_reads_when_it_comes_down(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    card = _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S)
    etag = _poll(client, live, anand).headers["etag"]
    assert _clear(client, live, card.id, swami).status_code == 200
    again = _poll(client, live, anand, **{"If-None-Match": etag})
    assert again.status_code == 200  # a card that will come down is not the card it was
    assert again.json()["card"]["expires_in_s"] == satsang_captions.CARD_DELAY_S


def test_a_replaced_card_stays_up_until_the_new_one_appears(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    first = _up(client, db_session, live, swami, clock, text="one")
    clock.advance(20)
    second = _made(client, live, swami, clock, text="two")
    _render(db_session, second)
    clock.now -= timedelta(seconds=30)  # _made moved the clock; show at the moment meant
    assert _show(client, live, second.id, swami).status_code == 200
    now = _poll(client, live, anand).json()["card"]
    assert now["id"] == first.id and now["visible_in_s"] == 0
    assert now["expires_in_s"] == satsang_captions.CARD_DELAY_S  # until the new one is up
    clock.advance(satsang_captions.CARD_DELAY_S - 1)
    assert _poll(client, live, anand).json()["card"]["id"] == first.id
    clock.advance(1)
    assert _poll(client, live, anand).json()["card"]["id"] == second.id


def test_a_listener_who_joins_late_gets_the_current_card(
    client, db_session, live, swami, anand, bhavna, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S + 30)
    card = _poll(client, live, bhavna).json()["card"]
    assert card["visible_in_s"] == 0
    assert 0 < card["expires_in_s"] <= satsang_captions.CARD_LIFETIME_S


def test_a_listener_of_another_satsang_gets_nothing(
    client, db_session, live, swami, anand, mod, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock)
    other = _satsang(
        db_session, _user(db_session, "Other Swami"), mod, status="scheduled", key="another-key"
    )
    clock.advance(satsang_captions.CARD_DELAY_S)
    assert _poll(client, other, anand).json()["card"] is None
    assert _poll(client, live, anand).json()["card"] is not None


def test_an_unknown_satsang_has_no_cards_to_poll(client, anand) -> None:
    resp = client.get(f"/sessions/{uuid.uuid4()}/captions/current", headers=_as(anand))
    assert resp.status_code == 404


def test_the_end_of_the_satsang_clears_the_card_through_the_moderators_end(
    client, db_session, live, swami, mod, anand, clock, fake
) -> None:
    card = _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S)
    assert client.post(f"/sessions/{live.id}/end", headers=_as(mod)).status_code == 200
    out = CaptionCurrentOut.model_validate(_poll(client, live, anand).json())
    assert out.card is None and out.session_status.value == "ended"
    db_session.expire_all()
    assert get_card(db_session, uuid.UUID(card.id)).status == "cleared"


def test_the_streams_own_end_hook_also_clears_the_card(
    client, db_session, live, swami, anand, clock, fake, monkeypatch
) -> None:
    monkeypatch.setattr(get_settings(), "SATSANG_HOOK_SECRET", "hook-secret-for-the-tests-only")
    card = _up(client, db_session, live, swami, clock)
    resp = client.post(
        "/sessions/ingest/done",
        params={"secret": "hook-secret-for-the-tests-only"},
        data={"name": str(live.id), "key": "the-stream-key"},
    )
    assert resp.status_code == 200
    db_session.expire_all()
    assert get_card(db_session, uuid.UUID(card.id)).status == "cleared"
    assert _poll(client, live, anand).json()["card"] is None


# --- the language the listener reads (W12-2 to W12-4) -------------------------------------------------


def test_each_listener_reads_the_card_in_their_language(
    client, db_session, live, swami, anand, bhavna, john, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock, text="సత్యమే జయిస్తుంది.", source_language="te")
    clock.advance(satsang_captions.CARD_DELAY_S)
    telugu = _poll(client, live, anand).json()["card"]  # the speaker's own language: the original
    assert (telugu["text"], telugu["language"], telugu["in_your_language"]) == (
        "సత్యమే జయిస్తుంది.",
        "te",
        True,
    )
    assert telugu["audio_url"] is None, "they hear the speaker"
    hindi = _poll(client, live, bhavna).json()["card"]
    assert (hindi["text"], hindi["language"], hindi["in_your_language"]) == (
        f"[hi] {fake.pivot_text}",
        "hi",
        True,
    )
    assert hindi["audio_url"] and hindi["audio_url"].endswith("/audio/hi")
    english = _poll(client, live, john).json()["card"]
    assert (english["text"], english["language"], english["in_your_language"]) == (
        fake.pivot_text,
        "en",
        True,
    )
    assert english["audio_url"] is None, "no English voice"


def test_the_language_asked_for_overrides_the_callers_stored_one(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S)
    assert _poll(client, live, anand, lang="hi").json()["card"]["language"] == "hi"


def test_a_language_the_pipeline_cannot_make_reads_the_original(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock, text="సత్యమే జయిస్తుంది.", source_language="te")
    clock.advance(satsang_captions.CARD_DELAY_S)
    card = _poll(client, live, anand, lang="ta").json()["card"]
    assert (card["text"], card["language"], card["in_your_language"]) == (
        "సత్యమే జయిస్తుంది.",
        "te",
        False,
    )
    assert (
        card["translation_pending"] is False
        and card["degraded"] is False
        and card["audio_url"] is None
    )


def test_a_card_in_a_language_the_pipeline_cannot_translate_goes_to_everyone_as_typed(
    client, db_session, live, swami, bhavna, john, clock, fake
) -> None:
    card = _made(client, live, swami, clock, text="सत्यमेव जयते", source_language="sa")
    assert _show(client, live, card.id, swami).status_code == 200
    clock.advance(satsang_captions.CARD_DELAY_S)
    for who in (bhavna, john):
        shown = _poll(client, live, who).json()["card"]
        assert shown["text"] == "सत्यमेव जयते" and shown["in_your_language"] is False
        assert shown["translation_pending"] is False and shown["degraded"] is False


def test_a_language_still_being_made_reads_as_translating_and_the_translation_arrives_on_a_later_poll(
    client, db_session, live, swami, bhavna, clock, fake
) -> None:
    card = _made(client, live, swami, clock)  # shown before the job has run: render is slow
    assert _show(client, live, card.id, swami).status_code == 200
    clock.advance(satsang_captions.CARD_DELAY_S)
    waiting = _poll(client, live, bhavna).json()["card"]
    assert waiting["translation_pending"] is True and waiting["in_your_language"] is False
    assert waiting["language"] == "te" and waiting["audio_url"] is None
    _render(db_session, card)
    arrived = _poll(client, live, bhavna).json()["card"]
    assert arrived["translation_pending"] is False and arrived["language"] == "hi"
    assert arrived["text"] == f"[hi] {fake.pivot_text}" and arrived["audio_url"]


def test_when_render_never_comes_the_card_stays_in_the_speakers_language_marked_degraded(
    client, db_session, live, swami, bhavna, john, clock, fake
) -> None:
    card = _made(client, live, swami, clock)  # the job never runs: render is down
    assert _show(client, live, card.id, swami).status_code == 200
    clock.advance(satsang_captions.CARD_DELAY_S)
    assert _poll(client, live, bhavna).json()["card"]["translation_pending"] is True
    clock.advance(satsang_captions.DEGRADE_AFTER_S)
    hindi = _poll(client, live, bhavna).json()["card"]
    assert hindi["degraded"] is True and hindi["translation_pending"] is False
    assert (
        hindi["language"] == "te"
        and hindi["in_your_language"] is False
        and hindi["audio_url"] is None
    )
    english = _poll(client, live, john).json()["card"]  # no pivot either, so no English
    assert english["degraded"] is True and english["language"] == "te"
    listed = CaptionCardPosterList.model_validate(_list(client, live, swami).json()).items[0]
    assert listed.status is CaptionCardStatus.SHOWN
    assert [(r.status.value, r.degraded) for r in listed.renderings] == [("done", True)]


def test_a_translation_that_comes_late_still_replaces_the_degraded_card(
    client, db_session, live, swami, bhavna, clock, fake
) -> None:
    card = _made(client, live, swami, clock)
    assert _show(client, live, card.id, swami).status_code == 200
    clock.advance(satsang_captions.CARD_DELAY_S + satsang_captions.DEGRADE_AFTER_S)
    assert _poll(client, live, bhavna).json()["card"]["degraded"] is True
    _render(db_session, card)
    late = _poll(client, live, bhavna).json()["card"]
    assert late["degraded"] is False and late["language"] == "hi" and late["audio_url"]


# --- the poll is one cheap read ------------------------------------------------------------------------


def test_the_poll_writes_nothing(client, db_session, live, swami, anand, clock, fake) -> None:
    _up(client, db_session, live, swami, clock)
    clock.advance(
        satsang_captions.CARD_DELAY_S + satsang_captions.CARD_LIFETIME_S + 5
    )  # past its lifetime
    before = [(c.id, c.status, c.cleared_at) for c in db_session.scalars(select(CaptionCard))]
    assert _poll(client, live, anand).json()["card"] is None
    db_session.expire_all()
    after = [(c.id, c.status, c.cleared_at) for c in db_session.scalars(select(CaptionCard))]
    assert after == before, (
        "an expired card is not cleared by a poll; the next show or end does that"
    )


def test_an_unchanged_card_answers_304_to_its_etag_and_a_changed_one_does_not(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    _up(client, db_session, live, swami, clock)
    first = _poll(client, live, anand)
    etag = first.headers["etag"]
    assert _poll(client, live, anand, **{"If-None-Match": etag}).status_code == 304
    clock.advance(1)  # the countdown moved, nothing a listener should redraw
    assert _poll(client, live, anand, **{"If-None-Match": etag}).status_code == 304
    clock.advance(satsang_captions.CARD_DELAY_S)  # now it is visible: that is a change
    assert _poll(client, live, anand, **{"If-None-Match": etag}).status_code == 200


# --- audio ---------------------------------------------------------------------------------------------


def test_the_audio_is_served_for_a_shown_card_in_a_rendered_language_only(
    client, db_session, live, swami, anand, clock, fake
) -> None:
    card = _made(client, live, swami, clock)
    _render(db_session, card)
    url = f"/sessions/{live.id}/captions/{card.id}/audio/hi"
    assert client.get(url, headers=_as(anand)).status_code == 404, "not shown yet"
    assert _show(client, live, card.id, swami).status_code == 200
    got = client.get(url, headers=_as(anand))
    # stored as small Opus where ffmpeg exists (app/transcode.py), else the render service's WAV
    stored = "audio/webm" if shutil.which("ffmpeg") else "audio/wav"
    assert got.status_code == 200 and got.headers["content-type"] == stored and got.content
    for language in (
        "en",
        "te",
        "ta",
    ):  # English has no voice; te is the speaker's own; ta is not made
        assert (
            client.get(
                f"/sessions/{live.id}/captions/{card.id}/audio/{language}", headers=_as(anand)
            ).status_code
            == 404
        )
    assert (
        client.get(
            f"/sessions/{live.id}/captions/{uuid.uuid4()}/audio/hi", headers=_as(anand)
        ).status_code
        == 404
    )
    assert client.get(url).status_code == 401


# --- no person's id, ever, and the shared file ---------------------------------------------------------


def test_no_response_carries_a_persons_id(
    client, db_session, live, swami, admin, anand, bhavna, clock, fake
) -> None:
    card = _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S)
    bodies = [
        _list(client, live, swami).text,
        _list(client, live, admin).text,
        _poll(client, live, anand).text,
        _poll(client, live, bhavna).text,
        json.dumps(card.model_dump(mode="json")),
    ]
    for body in bodies:
        for person in (swami, admin, anand, bhavna):
            assert str(person.id) not in body


def test_no_get_route_under_a_satsangs_cards_returns_a_key_or_a_persons_id(
    client, db_session, live, swami, admin, anand, clock, fake
) -> None:
    """Enumerated from the OpenAPI schema, so a card GET added later is covered. Walked with a real card
    that has been shown and rendered, so the audio route answers 200 and is not skipped."""
    from app.main import app

    card = _up(client, db_session, live, swami, clock)
    clock.advance(satsang_captions.CARD_DELAY_S)
    gets = sorted(
        p
        for p, ops in app.openapi()["paths"].items()
        if p.startswith("/sessions") and "/captions" in p and "get" in ops
    )
    assert "/sessions/{session_id}/captions/{card_id}/audio/{lang}" in gets, (
        "card audio is not walked"
    )
    assert len(gets) == 3, gets
    for path in gets:
        url = (
            path.replace("{session_id}", str(live.id))
            .replace("{card_id}", card.id)
            .replace("{lang}", "hi")
        )
        resp = client.get(url, headers=_as(admin))
        assert resp.status_code == 200, (path, resp.text)
        for secret in ("the-stream-key", hashlib.sha256(b"the-stream-key").hexdigest()):
            assert secret not in resp.text, path
        for person in (swami, admin, anand):
            assert str(person.id) not in resp.text, path


def test_the_real_routes_and_the_mock_expose_the_same_paths() -> None:
    from contracts.chat.mock import app as mock_app

    from app.main import app

    def card_paths(application) -> set[tuple[str, str]]:
        schema = application.openapi()["paths"]
        return {
            (path, method)
            for path, operations in schema.items()
            if "/captions" in path
            for method in operations
        }

    assert card_paths(app) == card_paths(mock_app.app)
    assert len(card_paths(app)) == 6


def test_main_py_gained_only_the_captions_import_the_router_and_one_handler_call() -> None:
    from pathlib import Path

    source = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf8")
    lines = [ln for ln in source.splitlines() if "satsang_captions" in ln]
    assert len(lines) == 4, lines  # the two imports, the router, the handler
    assert sum("register_handler(" in ln for ln in lines) == 1
    assert sum("include_router(" in ln for ln in lines) == 1
    call = next(ln for ln in lines if "register_handler(" in ln)
    assert not call.startswith((" ", "\t")), (
        "at module level: register_handler raises on a second call"
    )
