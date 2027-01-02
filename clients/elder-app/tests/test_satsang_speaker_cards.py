"""The speaker's box for cards (`satsang_speaker_cards.py`): write a card, see it as listeners will
read it, show it, take it down.

The browser scripts run for real under Node (the admin page's runner: fake DOM, scripted fetch);
the State is driven directly. NOT checked here: a real browser, a real speaker mid-discourse, and
the Telugu and Hindi wording, which no native reader has read.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app.pages import satsang_admin, satsang_queue, satsang_speaker_cards
from elder_app.pages.satsang_speaker_cards import (
    CARD_TEXTS,
    DELAY_S,
    LIFETIME_S,
    SatsangSpeakerCardsState,
    js_clear,
    js_load,
    js_make,
    js_show,
    shape_cards,
)

HERE = Path(__file__).parent
RUNNER = HERE / "satsang_admin_js_runner.js"

SID = "0190f0f0-0000-7000-8000-000000000001"
SID2 = "0190f0f0-0000-7000-8000-000000000002"
C1 = "0190f0f0-0000-7000-8000-0000000000c1"
GW = "http://localhost"
SPEAKER = "satsang_speaker_token"
ADMIN = "satsang_admin_token"


def run_js(steps, dom=None, storage=None, local=None, fetches=None):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the browser-script tests did NOT run")
    proc = subprocess.run(
        [node, str(RUNNER)],
        input=json.dumps(
            {
                "steps": steps,
                "dom": dom or {},
                "storage": storage or {},
                "local": local or {},
                "fetches": fetches or [],
            }
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    out["results"] = [json.loads(r) if isinstance(r, str) else r for r in out["results"]]
    return out


def ok(body):
    return {"status": 200, "body": body}


def sessions(*items):
    return ok({"items": [{"id": i, "title": f"T-{s}", "status": s} for i, s in items]})


def poster_card(status="ready", **extra):
    return {
        "id": C1,
        "status": status,
        "text": "Be steady.",
        "source_language": "en",
        "translatable": True,
        "pivot_text_en": None,
        "renderings": [
            {"language": "te", "status": "done", "text": "స్థిరంగా ఉండండి.", "has_audio": True},
            {"language": "hi", "status": "pending"},
        ],
        "created_at": "2026-12-23T10:00:00Z",
        "shown_at": None,
        "visible_at": None,
        "expires_at": None,
        "cleared_at": None,
        **extra,
    }


def cards_of(*cards, status="live"):
    return ok({"session_status": status, "items": list(cards)})


# --- the scripts ---------------------------------------------------------------------------


def test_signed_out_it_asks_the_gateway_for_nothing():
    out = run_js([js_load(SPEAKER)])
    assert out["calls"] == [] and out["results"][0]["detail"] == "no_token"


def test_the_speaker_finds_the_live_satsang_and_reads_the_cards_with_the_token():
    out = run_js(
        [js_load(SPEAKER)],
        storage={SPEAKER: "tok-9"},
        fetches=[sessions((SID2, "scheduled"), (SID, "live")), cards_of(poster_card())],
    )
    assert [c["url"] for c in out["calls"]] == [
        f"{GW}/sessions",
        f"{GW}/sessions/{SID}/captions",
    ]
    assert all(c["headers"]["Authorization"] == "Bearer tok-9" for c in out["calls"])
    data = out["results"][0]["data"]
    assert data["sid"] == SID and data["session_status"] == "live" and data["title"] == "T-live"
    assert [c["id"] for c in data["items"]] == [C1]


def test_with_nothing_live_it_prepares_for_the_satsang_that_is_theirs_and_to_come():
    """The first satsang the gateway lets this person post to: a 403 or 404 means 'not mine'."""
    out = run_js(
        [js_load(SPEAKER)],
        storage={SPEAKER: "tok-9"},
        fetches=[
            sessions((SID2, "scheduled"), (SID, "scheduled")),
            {"status": 403, "body": {"detail": "Insufficient role"}},
            cards_of(status="scheduled"),
        ],
    )
    assert out["calls"][1]["url"] == f"{GW}/sessions/{SID2}/captions"
    assert out["calls"][2]["url"] == f"{GW}/sessions/{SID}/captions"
    assert out["results"][0]["data"]["sid"] == SID


def test_the_admin_token_works_the_same_way():
    out = run_js(
        [js_load(ADMIN)],
        storage={ADMIN: "adm-1"},
        fetches=[sessions((SID, "live")), cards_of()],
    )
    assert out["calls"][0]["headers"]["Authorization"] == "Bearer adm-1"
    assert out["results"][0]["ok"]


def test_a_person_who_may_post_to_no_satsang_is_told_so_not_shown_an_error():
    out = run_js(
        [js_load(SPEAKER)],
        storage={SPEAKER: "tok-9"},
        fetches=[sessions((SID, "live")), {"status": 403, "body": {"detail": "Insufficient role"}}],
    )
    assert out["results"][0]["ok"] and out["results"][0]["detail"] == "no_satsang"


def test_a_refused_token_is_forgotten_and_said():
    out = run_js(
        [js_load(SPEAKER)],
        storage={SPEAKER: "tok-9"},
        fetches=[{"status": 401, "body": {"detail": "no"}}],
    )
    assert out["results"][0]["detail"] == "bad_token"
    assert SPEAKER not in out["store"]


def test_a_card_is_made_from_the_box_and_the_box_is_emptied():
    out = run_js(
        [js_make(SPEAKER, SID)],
        storage={SPEAKER: "tok-9"},
        dom={"cards-text": {"value": "  Be steady.  "}, "cards-lang": {"value": ""}},
        fetches=[{"status": 201, "body": poster_card("preparing")}],
    )
    (call,) = out["calls"]
    assert call["method"] == "POST" and call["url"] == f"{GW}/sessions/{SID}/captions"
    assert call["body"] == {"text": "Be steady."}  # no language: the speaker's own is used
    assert out["dom"]["cards-text"]["value"] == ""
    assert out["results"][0]["ok"]


def test_a_chosen_language_is_sent():
    out = run_js(
        [js_make(SPEAKER, SID)],
        storage={SPEAKER: "tok-9"},
        dom={"cards-text": {"value": "ॐ"}, "cards-lang": {"value": "sa"}},
        fetches=[{"status": 201, "body": poster_card("ready")}],
    )
    assert out["calls"][0]["body"] == {"text": "ॐ", "source_language": "sa"}


def test_an_empty_box_makes_no_card_and_no_request():
    out = run_js(
        [js_make(SPEAKER, SID)],
        storage={SPEAKER: "tok-9"},
        dom={"cards-text": {"value": "   "}, "cards-lang": {"value": ""}},
    )
    assert out["calls"] == [] and out["results"][0]["detail"] == "empty"


def test_a_refused_card_keeps_the_words_for_another_try():
    out = run_js(
        [js_make(SPEAKER, SID)],
        storage={SPEAKER: "tok-9"},
        dom={"cards-text": {"value": "Be steady."}, "cards-lang": {"value": ""}},
        fetches=[{"status": 429, "body": {"detail": "a card was made a moment ago"}}],
    )
    assert out["results"][0]["status"] == 429
    assert out["dom"]["cards-text"]["value"] == "Be steady."


def test_show_and_clear_post_to_the_card_and_to_nothing_else():
    out = run_js(
        [js_show(SPEAKER, SID, C1), js_clear(SPEAKER, SID, C1)],
        storage={SPEAKER: "tok-9"},
        fetches=[ok(poster_card("shown")), ok(poster_card("cleared"))],
    )
    assert [(c["method"], c["url"]) for c in out["calls"]] == [
        ("POST", f"{GW}/sessions/{SID}/captions/{C1}/show"),
        ("POST", f"{GW}/sessions/{SID}/captions/{C1}/clear"),
    ]


def test_no_script_sends_the_token_anywhere_but_the_authorization_header():
    out = run_js(
        [js_load(SPEAKER), js_show(SPEAKER, SID, C1)],
        storage={SPEAKER: "tok-9"},
        fetches=[sessions((SID, "live")), cards_of(), ok(poster_card("shown"))],
    )
    for call in out["calls"]:
        assert "tok-9" not in call["url"]
        assert call["body"] is None or "tok-9" not in json.dumps(call["body"])
    assert "tok-9" not in json.dumps(out["results"])


# --- the State -----------------------------------------------------------------------------


def reply(ok_=True, status=200, detail="", data=None, lang="en"):
    return json.dumps({"ok": ok_, "status": status, "detail": detail, "lang": lang, "data": data})


def loaded(*cards, status="live", lang="en"):
    s = SatsangSpeakerCardsState()
    s.after_load(
        reply(
            data={"sid": SID, "title": "Gita", "session_status": status, "items": list(cards)},
            lang=lang,
        )
    )
    return s


def test_the_three_languages_say_the_same_things():
    assert set(CARD_TEXTS) == {"en", "te", "hi"}
    keys = set(CARD_TEXTS["en"])
    for lang, words in CARD_TEXTS.items():
        assert set(words) == keys, lang
        assert all(v.strip() for v in words.values()), lang


def test_the_note_about_the_delay_uses_the_numbers_the_gateway_uses():
    assert (DELAY_S, LIFETIME_S) == (15, 120)  # services/gateway/app/satsang_captions.py
    s = loaded()
    assert "15" in s.delay_line and "2" in s.delay_line


def test_a_card_shows_what_each_listener_language_will_read():
    (card,) = shape_cards([poster_card("ready")], CARD_TEXTS["en"])
    assert "తెలుగు" in card["preview"] and "స్థిరంగా ఉండండి." in card["preview"]
    assert CARD_TEXTS["en"]["translating"] in card["preview"]  # Hindi is still being made


def test_the_english_the_translation_was_made_from_is_shown_for_a_speaker_who_cannot_read_telugu():
    (card,) = shape_cards(
        [poster_card(pivot_text_en="Be steady.", source_language="te")], CARD_TEXTS["en"]
    )
    assert CARD_TEXTS["en"]["english_check"] in card["preview"]


def test_a_degraded_language_says_it_will_be_the_original_words():
    c = poster_card(
        renderings=[{"language": "te", "status": "done", "text": "Be steady.", "degraded": True}]
    )
    (card,) = shape_cards([c], CARD_TEXTS["en"])
    assert CARD_TEXTS["en"]["degraded"] in card["preview"]


def test_a_card_that_cannot_be_translated_says_it_goes_as_typed():
    c = poster_card(translatable=False, source_language="sa", renderings=[])
    (card,) = shape_cards([c], CARD_TEXTS["en"])
    assert card["preview"] == CARD_TEXTS["en"]["as_typed"]


@pytest.mark.parametrize(
    "status,live,can_show,can_clear",
    [
        ("preparing", True, True, True),
        ("ready", True, True, True),
        ("ready", False, False, True),  # not live yet: prepared, not shown
        ("shown", True, False, True),
    ],
)
def test_which_buttons_a_card_has(status, live, can_show, can_clear):
    s = loaded(poster_card(status), status="live" if live else "scheduled")
    (card,) = s.cards
    assert (card["can_show"] == "1", card["can_clear"] == "1") == (can_show, can_clear)


def test_the_newest_card_is_first_and_a_cleared_one_is_put_away():
    old = poster_card("cleared", id="c-old")
    new = poster_card("ready", id="c-new")
    s = loaded(new, old)
    assert [c["id"] for c in s.cards] == ["c-new"]


def test_a_refused_card_is_said_in_plain_words():
    s = loaded()
    s.after_make(reply(False, 429, "a card was made a moment ago"))
    assert s.message == CARD_TEXTS["en"]["msg_wait"]
    s.after_make(reply(False, 409, "too many cards are waiting"))
    assert s.message == CARD_TEXTS["en"]["msg_full"]
    s.after_make(reply(False, 409, "this satsang is over"))
    assert s.message == CARD_TEXTS["en"]["msg_over"]
    s.after_make(reply(False, 422, ""))
    assert s.message == CARD_TEXTS["en"]["msg_bad_text"]
    s.after_make(reply(False, 0, "network"))
    assert s.message == CARD_TEXTS["en"]["msg_network"]


def test_showing_before_live_and_too_soon_are_said():
    s = loaded()
    s.after_act(reply(False, 409, "this satsang is not yet live"))
    assert s.message == CARD_TEXTS["en"]["msg_not_live"]
    s.after_act(reply(False, 429, "a card was shown a moment ago"))
    assert s.message == CARD_TEXTS["en"]["msg_wait_show"]


def test_a_person_with_no_satsang_sees_a_line_and_no_box():
    s = SatsangSpeakerCardsState()
    s.after_load(reply(detail="no_satsang"))
    assert s.phase == "none" and s.line == CARD_TEXTS["en"]["none"]


def test_signed_out_there_is_nothing_to_show():
    s = SatsangSpeakerCardsState()
    s.after_load(reply(False, 0, "no_token"))
    assert s.phase == "signed_out" and not s.box_visible


def test_a_blip_keeps_the_cards_on_screen():
    s = loaded(poster_card("ready"))
    s.after_load(reply(False, 0, "network"))
    assert len(s.cards) == 1 and s.message == CARD_TEXTS["en"]["msg_network"]


@pytest.mark.parametrize("raw", ["null", "", "not json", "[]", None])
def test_an_unreadable_answer_changes_nothing(raw):
    s = loaded(poster_card("ready"))
    s.after_load(raw)
    assert len(s.cards) == 1


def test_the_words_are_in_the_speakers_language():
    s = loaded(poster_card("ready"), lang="te")
    assert s.words["heading"] == CARD_TEXTS["te"]["heading"]


def test_both_pages_carry_the_box_with_their_own_token():
    queue = str(satsang_queue.page())
    admin = str(satsang_admin.page())
    for text in (queue, admin):
        assert "cards-text" in text
    assert satsang_speaker_cards.ADMIN_TOKEN_KEY == ADMIN
    assert satsang_speaker_cards.SPEAKER_TOKEN_KEY == SPEAKER


def test_the_box_is_large():
    assert satsang_speaker_cards.TEXT_PX >= 28


def test_two_cards_shown_at_the_same_moment_is_not_said_to_be_a_satsang_that_is_over() -> None:
    words = CARD_TEXTS["en"]
    said = satsang_speaker_cards._refusal(words, 409, "another card was shown at the same moment")
    assert said == words["msg_wait_show"]
