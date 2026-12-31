"""The `caption_cards` and `caption_renderings` tables: what the DATABASE enforces about the speaker's cards.

Runs against a migrated Postgres like the other store tests (`alembic upgrade head`, `TEST_DATABASE_URL`);
nothing is mocked. Every rule here is one the schema holds on its own, so a bug in a route or in the render
job cannot leave a card in a state the contract (contracts/chat/satsang.py, #253) says is impossible.
Decisions: OPEN_QUESTIONS.md, "the speaker's translated cards" (W12-0), W12-1 (lifecycle), W12-3 (audio),
W12-6 and W12-7 (when a card is visible and how long it stays), W12-9 (limits).

The ones that matter most:

- **One card is up at a time per satsang**, a partial unique index, so two "show" presses racing cannot both win.
- **A status and its times agree**: a shown card has its three times, a card that was never shown has none.
- **A language is made once**: finishing a rendering is a guarded update, so a render job that runs twice, or
  is killed and resumed, writes each language at most once and never overwrites a finished one.
- **A rendering that says "no audio" has none**, and one that is not a translation has none.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.db.satsang import SatsangSession
from app.db.satsang_captions import (
    CARD_STATUSES,
    MAX_CARD_CHARS,
    CaptionCard,
    CaptionRendering,
    clear_card,
    clear_shown_cards,
    count_waiting,
    create_card,
    current_card,
    expire_due_cards,
    finish_rendering,
    get_card,
    last_created_at,
    last_shown_at,
    list_cards,
    mark_ready_if_settled,
    pending_languages,
    renderings_of,
    save_pivot,
    show_card,
)

NOW = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)
DELAY, LIFETIME = 15, 120


def _person(db_session, name="Asha", role="elder", language="te"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.flush()
    return user


def _satsang(db_session, speaker=None, status="live", title="Thursday discourse"):
    speaker = speaker or _person(db_session, "Swami Ananda", language="te")
    creator = _person(db_session, "Moderator", "moderator")
    row = SatsangSession(
        title=title,
        speaker_user_id=speaker.id,
        scheduled_start_at=datetime.now(UTC) + timedelta(hours=1),
        stream_key_sha256=hashlib.sha256(secrets.token_urlsafe(32).encode()).hexdigest(),
        created_by=creator.id,
        status=status,
        started_at=datetime.now(UTC) if status in ("live", "ended") else None,
        ended_at=datetime.now(UTC) if status == "ended" else None,
    )
    db_session.add(row)
    db_session.flush()
    return row


def _card(db_session, satsang, text="సత్యమే జయిస్తుంది.", source="te", languages=("hi",), **kw):
    return create_card(
        db_session,
        session_id=satsang.id,
        author_id=satsang.speaker_user_id,
        text=text,
        source_language=source,
        languages=languages,
        **kw,
    )


def _audio(db_session, owner):
    media = MediaObject(
        author_id=owner.id,
        format="wav_pcm16",
        sha256_hex=hashlib.sha256(secrets.token_bytes(16)).hexdigest(),
        size_bytes=40_000,
    )
    db_session.add(media)
    db_session.flush()
    return media


def _set(db_session, card, **values):
    """A raw UPDATE, bypassing the module's guarded moves: how a bug would write."""
    db_session.execute(sa.update(CaptionCard).where(CaptionCard.id == card.id).values(**values))
    db_session.flush()


def _refused(db_session, **values):
    """The database refuses this UPDATE. Inside a SAVEPOINT, so only the failed statement is undone and
    the rows made earlier in the test are still there for the next check."""
    card = values.pop("card")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        _set(db_session, card, **values)


# --- a card and its languages ----------------------------------------------------------------------------


def test_a_new_card_is_preparing_and_has_a_pending_row_for_each_language(db_session) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang, languages=("te", "hi"))
    assert card.status == "preparing" and card.shown_at is None and card.pivot_text_en is None
    assert pending_languages(db_session, card.id) == ["hi", "te"]
    rows = renderings_of(db_session, card.id)
    assert [(r.language, r.status, r.text) for r in rows] == [
        ("hi", "pending", None),
        ("te", "pending", None),
    ]


def test_the_statuses_are_the_contracts(db_session) -> None:
    assert CARD_STATUSES == ("preparing", "ready", "shown", "cleared")
    assert MAX_CARD_CHARS == 200


@pytest.mark.parametrize("text", ["", "a" * (MAX_CARD_CHARS + 1)])
def test_the_text_is_one_to_two_hundred_characters(db_session, text) -> None:
    satsang = _satsang(db_session)
    with pytest.raises(IntegrityError):
        _card(db_session, satsang, text=text)


def test_two_hundred_characters_are_fine(db_session) -> None:
    _card(db_session, _satsang(db_session), text="a" * MAX_CARD_CHARS)


@pytest.mark.parametrize("language", ["TE", "telugu", "t", "te-IN", ""])
def test_the_source_language_is_a_bare_lowercase_subtag(db_session, language) -> None:
    with pytest.raises(IntegrityError):
        _card(db_session, _satsang(db_session), source=language)


def test_a_satsang_with_cards_cannot_be_deleted(db_session) -> None:
    satsang = _satsang(db_session)
    _card(db_session, satsang)
    db_session.flush()
    with pytest.raises(IntegrityError):
        db_session.execute(sa.delete(SatsangSession).where(SatsangSession.id == satsang.id))
        db_session.flush()
    db_session.rollback()


def test_deleting_a_card_deletes_its_renderings(db_session) -> None:
    card = _card(db_session, _satsang(db_session), languages=("hi", "te"))
    db_session.execute(sa.delete(CaptionCard).where(CaptionCard.id == card.id))
    db_session.flush()
    assert renderings_of(db_session, card.id) == []


# --- a status and its times agree ------------------------------------------------------------------------


def test_a_shown_card_has_its_three_times(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    _refused(db_session, card=card, status="shown")  # no times at all
    _refused(
        db_session, card=card, status="shown", shown_at=NOW
    )  # visible_at and expires_at missing
    _refused(
        db_session, card=card, status="shown", shown_at=NOW, visible_at=NOW + timedelta(seconds=15)
    )


def test_a_card_never_shown_has_no_shown_or_cleared_time(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    _refused(
        db_session, card=card, shown_at=NOW, visible_at=NOW, expires_at=NOW + timedelta(seconds=1)
    )
    _refused(db_session, card=card, cleared_at=NOW)
    _refused(db_session, card=card, status="ready", cleared_at=NOW)


def test_a_cleared_card_says_when(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    _refused(db_session, card=card, status="cleared")


def test_the_times_are_in_order(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    shown = {"status": "shown", "shown_at": NOW}
    _refused(
        db_session,
        card=card,
        **shown,
        visible_at=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=9),
    )
    _refused(
        db_session,
        card=card,
        **shown,
        visible_at=NOW + timedelta(seconds=15),
        expires_at=NOW + timedelta(seconds=15),
    )


def test_an_unknown_status_is_refused(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    _refused(db_session, card=card, status="visible")


def test_the_pivot_may_not_be_empty(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    _refused(db_session, card=card, pivot_text_en="")


# --- one card up at a time -------------------------------------------------------------------------------


def _up(db_session, card, now=NOW):
    _set(
        db_session,
        card,
        status="shown",
        shown_at=now,
        visible_at=now + timedelta(seconds=DELAY),
        expires_at=now + timedelta(seconds=DELAY + LIFETIME),
    )


def test_two_cards_cannot_be_up_in_one_satsang(db_session) -> None:
    satsang = _satsang(db_session)
    first, second = _card(db_session, satsang), _card(db_session, satsang)
    _up(db_session, first)
    with pytest.raises(IntegrityError):
        _up(db_session, second)
    db_session.rollback()


def test_a_card_can_be_up_in_each_of_two_satsangs(db_session) -> None:
    live = _satsang(db_session)
    other = _satsang(db_session, status="scheduled", title="Another")
    _up(db_session, _card(db_session, live))
    _up(db_session, _card(db_session, other))


# --- the moves: guarded, so a retry or a late finish writes nothing ----------------------------------------


def test_showing_a_card_sets_its_times_from_the_delay_and_the_lifetime(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    assert show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME) is True
    db_session.refresh(card)
    assert card.status == "shown" and card.shown_at == NOW
    assert card.visible_at == NOW + timedelta(seconds=15)
    assert card.expires_at == NOW + timedelta(seconds=135)


def test_showing_a_card_takes_the_one_before_down(db_session) -> None:
    satsang = _satsang(db_session)
    first, second = _card(db_session, satsang), _card(db_session, satsang)
    assert show_card(db_session, first.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    later = NOW + timedelta(seconds=20)
    assert show_card(db_session, second.id, now=later, delay_s=DELAY, lifetime_s=LIFETIME)
    db_session.refresh(first)
    db_session.refresh(second)
    # It comes down when the new one appears on the listeners' screens, not before: they are still
    # hearing what the old one went with (the stream's delay).
    assert (first.status, first.cleared_at) == ("cleared", second.visible_at)
    assert second.visible_at == later + timedelta(seconds=DELAY)
    assert second.status == "shown"


def test_a_card_that_was_replaced_stays_current_until_the_new_one_is_visible(db_session) -> None:
    satsang = _satsang(db_session)
    first, second = _card(db_session, satsang), _card(db_session, satsang)
    show_card(db_session, first.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    later = NOW + timedelta(seconds=20)
    show_card(db_session, second.id, now=later, delay_s=DELAY, lifetime_s=LIFETIME)
    during = later + timedelta(seconds=14)  # the new one is still on its way
    assert current_card(db_session, satsang.id, now=during).id == first.id
    handover = later + timedelta(seconds=DELAY)  # the moment the new one is visible
    assert current_card(db_session, satsang.id, now=handover).id == second.id


def test_a_card_that_runs_out_before_its_replacement_arrives_is_not_kept_past_its_lifetime(
    db_session,
) -> None:
    satsang = _satsang(db_session)
    first, second = _card(db_session, satsang), _card(db_session, satsang)
    show_card(db_session, first.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    late = NOW + timedelta(seconds=DELAY + LIFETIME - 5)  # five seconds of life left
    show_card(db_session, second.id, now=late, delay_s=DELAY, lifetime_s=LIFETIME)
    db_session.refresh(first)
    assert first.cleared_at == first.expires_at  # not the later moment the new one appears


def test_a_clear_holds_the_take_down_back_by_the_delay_like_the_show(db_session) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang)
    show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    at = NOW + timedelta(seconds=40)
    assert clear_card(db_session, card.id, now=at, delay_s=DELAY) is True
    db_session.refresh(card)
    assert card.status == "cleared" and card.cleared_at == at + timedelta(seconds=DELAY)
    assert current_card(db_session, satsang.id, now=at + timedelta(seconds=14)).id == card.id
    assert current_card(db_session, satsang.id, now=at + timedelta(seconds=16)) is None


def test_a_card_cleared_straight_after_it_was_shown_is_seen_for_as_long_as_it_was_up(
    db_session,
) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang)
    show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    clear_card(db_session, card.id, now=NOW + timedelta(seconds=2), delay_s=DELAY)
    db_session.refresh(card)
    assert card.cleared_at == card.visible_at + timedelta(seconds=2)
    assert (
        current_card(db_session, satsang.id, now=card.visible_at + timedelta(seconds=1)).id
        == card.id
    )
    assert current_card(db_session, satsang.id, now=card.visible_at + timedelta(seconds=3)) is None


def test_a_clear_never_holds_a_card_past_its_lifetime(db_session) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang)
    show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    near_the_end = NOW + timedelta(seconds=DELAY + LIFETIME - 3)
    clear_card(db_session, card.id, now=near_the_end, delay_s=DELAY)
    db_session.refresh(card)
    assert card.cleared_at == card.expires_at


def test_a_draft_that_was_never_shown_is_thrown_away_at_once_whatever_the_delay(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    assert clear_card(db_session, card.id, now=NOW, delay_s=DELAY) is True
    db_session.refresh(card)
    assert card.cleared_at == NOW


def test_showing_is_not_repeated_and_a_cleared_card_is_not_shown_again(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    assert show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    assert show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME) is False
    assert clear_card(db_session, card.id, now=NOW) is True
    assert show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME) is False


def test_a_refused_show_leaves_the_card_that_was_up_alone(db_session) -> None:
    satsang = _satsang(db_session)
    up, cleared = _card(db_session, satsang), _card(db_session, satsang)
    assert clear_card(db_session, cleared.id, now=NOW)
    assert show_card(db_session, up.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    assert show_card(db_session, cleared.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME) is False
    db_session.refresh(up)
    assert up.status == "shown"


def test_clearing_is_repeatable_and_discards_a_card_never_shown(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    assert clear_card(db_session, card.id, now=NOW) is True
    assert clear_card(db_session, card.id, now=NOW) is False
    db_session.refresh(card)
    assert card.status == "cleared" and card.shown_at is None and card.cleared_at == NOW


def test_the_end_of_a_satsang_clears_its_card_and_only_its_card(db_session) -> None:
    ending = _satsang(db_session)
    other = _satsang(db_session, status="scheduled", title="Another")
    mine, theirs = _card(db_session, ending), _card(db_session, other)
    _up(db_session, mine)
    _up(db_session, theirs)
    assert clear_shown_cards(db_session, ending.id, now=NOW) == 1
    assert clear_shown_cards(db_session, ending.id, now=NOW) == 0
    db_session.refresh(mine)
    db_session.refresh(theirs)
    assert mine.status == "cleared" and theirs.status == "shown"


def test_a_card_whose_lifetime_ran_out_comes_down_and_is_no_longer_current(db_session) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang)
    show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    inside = NOW + timedelta(seconds=134)
    assert current_card(db_session, satsang.id, now=inside).id == card.id
    after = NOW + timedelta(seconds=136)
    assert current_card(db_session, satsang.id, now=after) is None
    assert expire_due_cards(db_session, satsang.id, now=after) == 1
    db_session.refresh(card)
    assert card.status == "cleared" and card.cleared_at == NOW + timedelta(seconds=135)


# --- a language is made once -----------------------------------------------------------------------------


def test_finishing_a_rendering_is_done_once(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    assert finish_rendering(db_session, card.id, "hi", text="सत्य की ही जीत होती है।") is True
    assert finish_rendering(db_session, card.id, "hi", text="something else") is False
    (row,) = renderings_of(db_session, card.id)
    assert (row.status, row.text, row.translated) == ("done", "सत्य की ही जीत होती है।", True)
    assert row.finished_at is not None


def test_a_language_the_card_has_no_row_for_is_not_made(db_session) -> None:
    card = _card(db_session, _satsang(db_session), languages=("hi",))
    assert finish_rendering(db_session, card.id, "te", text="x") is False


def test_a_render_that_is_resumed_makes_only_what_is_left(db_session) -> None:
    card = _card(db_session, _satsang(db_session), languages=("hi", "te"))
    finish_rendering(db_session, card.id, "hi", text="हिन्दी")
    assert pending_languages(db_session, card.id) == ["te"]  # what a restarted job renders
    finish_rendering(db_session, card.id, "te", text="తెలుగు")
    assert pending_languages(db_session, card.id) == []


def test_a_finished_rendering_has_text_and_a_pending_one_does_not(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    now = datetime.now(UTC)
    for values in (
        {"status": "done", "finished_at": now},  # done without text
        {"text": "x"},  # pending with text
        {"status": "done", "text": "", "finished_at": now},
        {"status": "done", "text": "x"},  # done without its time
    ):
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.execute(
                sa.update(CaptionRendering)
                .where(CaptionRendering.card_id == card.id)
                .values(**values)
            )
            db_session.flush()


def test_a_rendering_with_no_audio_reason_or_no_translation_has_no_audio(db_session) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang, languages=("hi", "te"))
    audio = _audio(db_session, _person(db_session, "Owner"))
    with pytest.raises(IntegrityError, match="no_audio_reasons"), db_session.begin_nested():
        finish_rendering(
            db_session,
            card.id,
            "hi",
            text="x",
            degraded_reason="tts_skipped",
            audio_media_object_id=audio.id,
        )
    with pytest.raises(IntegrityError, match="untranslated_no_audio"), db_session.begin_nested():
        finish_rendering(
            db_session, card.id, "te", text="x", translated=False, audio_media_object_id=audio.id
        )
    # and the same rows, without the audio, are accepted: the refusals above were about the audio
    assert finish_rendering(db_session, card.id, "hi", text="x", degraded_reason="tts_skipped")
    assert finish_rendering(
        db_session, card.id, "te", text="x", translated=False, degraded_reason="render_down"
    )


def test_a_finished_translation_may_carry_its_audio_and_loses_only_the_link_when_it_is_swept(
    db_session,
) -> None:
    satsang = _satsang(db_session)
    card = _card(db_session, satsang)
    audio = _audio(db_session, _person(db_session, "Owner"))
    assert finish_rendering(db_session, card.id, "hi", text="x", audio_media_object_id=audio.id)
    db_session.execute(sa.delete(MediaObject).where(MediaObject.id == audio.id))
    db_session.flush()
    db_session.expire_all()
    (row,) = renderings_of(db_session, card.id)
    assert row.audio_media_object_id is None and row.text == "x"


@pytest.mark.parametrize(
    "reason", ["text_only", "tts_skipped", "model_fallback", "rate_limited", "render_down"]
)
def test_a_degraded_reason_is_one_of_the_known_ones(db_session, reason) -> None:
    card = _card(db_session, _satsang(db_session))
    assert finish_rendering(
        db_session,
        card.id,
        "hi",
        text="x",
        translated=reason != "render_down",
        degraded_reason=reason,
    )


def test_an_unknown_degraded_reason_is_refused(db_session) -> None:
    card = _card(db_session, _satsang(db_session))
    with pytest.raises(IntegrityError, match="degraded_reason"), db_session.begin_nested():
        finish_rendering(db_session, card.id, "hi", text="x", degraded_reason="sulking")


# --- ready, the pivot, and the helpers a route uses ----------------------------------------------------------


def test_a_card_is_ready_when_every_language_is_settled_and_its_pivot_exists(db_session) -> None:
    card = _card(
        db_session, _satsang(db_session), languages=("hi",)
    )  # Telugu: needs the English pivot
    assert mark_ready_if_settled(db_session, card.id) is False
    finish_rendering(db_session, card.id, "hi", text="x")
    assert mark_ready_if_settled(db_session, card.id) is False  # the pivot is still missing
    assert save_pivot(db_session, card.id, "Truth alone triumphs.") is True
    assert save_pivot(db_session, card.id, "something else") is False  # written once
    assert mark_ready_if_settled(db_session, card.id) is True
    assert mark_ready_if_settled(db_session, card.id) is False
    db_session.refresh(card)
    assert card.status == "ready" and card.pivot_text_en == "Truth alone triumphs."


def test_an_english_card_needs_no_pivot_and_one_the_pipeline_cannot_read_is_ready_at_once(
    db_session,
) -> None:
    satsang = _satsang(db_session)
    english = _card(db_session, satsang, text="Truth", source="en", languages=("hi", "te"))
    finish_rendering(db_session, english.id, "hi", text="a")
    finish_rendering(db_session, english.id, "te", text="b")
    assert mark_ready_if_settled(db_session, english.id) is True
    verbatim = _card(
        db_session, satsang, text="सत्यमेव जयते", source="sa", languages=(), translatable=False
    )
    assert mark_ready_if_settled(db_session, verbatim.id) is True


def test_a_card_that_was_shown_is_not_made_ready_again(db_session) -> None:
    card = _card(db_session, _satsang(db_session), text="Truth", source="en", languages=())
    show_card(db_session, card.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    assert mark_ready_if_settled(db_session, card.id) is False


def test_the_counts_the_limits_need(db_session) -> None:
    satsang = _satsang(db_session)
    speaker_id = satsang.speaker_user_id
    assert (
        count_waiting(db_session, satsang.id),
        last_created_at(db_session, satsang.id, speaker_id),
        last_shown_at(db_session, satsang.id),
    ) == (0, None, None)
    first, second, _third = (
        _card(db_session, satsang, text=f"card {n}", source="en", languages=()) for n in range(3)
    )
    assert count_waiting(db_session, satsang.id) == 3
    mark_ready_if_settled(db_session, first.id)
    assert count_waiting(db_session, satsang.id) == 3  # ready still waits
    show_card(db_session, first.id, now=NOW, delay_s=DELAY, lifetime_s=LIFETIME)
    clear_card(db_session, second.id, now=NOW)
    assert count_waiting(db_session, satsang.id) == 1  # only the third
    assert last_shown_at(db_session, satsang.id) == NOW
    assert last_created_at(db_session, satsang.id, speaker_id) is not None
    assert last_created_at(db_session, satsang.id, uuid.uuid4()) is None


def test_the_list_is_newest_first_and_a_card_can_be_read_by_id(db_session) -> None:
    satsang = _satsang(db_session)
    first = _card(db_session, satsang, text="one", source="en", languages=())
    second = _card(db_session, satsang, text="two", source="en", languages=())
    assert [c.text for c in list_cards(db_session, satsang.id)] == ["two", "one"]
    assert get_card(db_session, first.id).text == "one"
    assert get_card(db_session, uuid.uuid4()) is None
    assert second.id != first.id
