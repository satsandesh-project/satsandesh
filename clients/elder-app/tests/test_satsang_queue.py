"""The speaker's queue (`/satsang-queue`): what is waiting, in order, read aloud-able.

The browser scripts run for real under Node (the admin page's runner: fake DOM, scripted fetch);
the page's State is driven directly. NOT checked here: a real browser, a real speaker reading it
while talking, and the Telugu and Hindi wording, which no native reader has read.
"""

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from elder_app.pages import satsang_queue
from elder_app.pages.satsang_queue import (
    QUEUE_REFRESH_MS,
    QUEUE_TEXTS,
    SatsangQueueState,
    js_answered,
    js_load,
    js_play,
    js_sign_in,
    js_sign_out,
)

HERE = Path(__file__).parent
RUNNER = HERE / "satsang_admin_js_runner.js"

SID = "0190f0f0-0000-7000-8000-000000000001"
Q1 = "0190f0f0-0000-7000-8000-0000000000a1"
Q2 = "0190f0f0-0000-7000-8000-0000000000a2"
Q3 = "0190f0f0-0000-7000-8000-0000000000a3"
NOW = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)
TOKEN = {"satsang_speaker_token": "tok-9"}
GW = "http://localhost"


def run_js(steps, dom=None, storage=None, local=None, fetches=None, **extra):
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
                **extra,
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
    return ok({"items": [{"id": i, "title": "Gita", "status": s} for i, s in items]})


def question(qid, ticket, status="queued", text="What is dharma?", audio=True, minutes=2):
    return {
        "id": qid,
        "ticket": ticket,
        "position": 1 if status == "queued" else None,
        "status": status,
        "asker_name": "Lakshmi",
        "source_language": "te",
        "speaker_language": "en",
        "speaker_text": text,
        "pivot_text_en": text,
        "original_audio_url": f"/sessions/{SID}/questions/{qid}/audio" if audio else None,
        "asked_at": (NOW - timedelta(minutes=minutes)).isoformat(),
        "answered_at": None,
    }


def queue_of(*questions, status="live"):
    return ok({"session_status": status, "items": list(questions)})


# --- the scripts ----------------------------------------------------------------------------


def test_signed_out_the_page_asks_the_gateway_for_nothing():
    out = run_js([js_load()])
    assert out["calls"] == [] and out["results"][0]["detail"] == "no_token"


def test_it_finds_the_live_satsang_and_reads_the_whole_queue():
    """No `?since=`: a question asked earlier can finish AFTER one asked later (a typed one skips
    the speech step), and a cursor would skip it for good."""
    out = run_js(
        [js_load()],
        storage=TOKEN,
        local={"sat_prefs": json.dumps({"lang": "te"})},
        fetches=[sessions(("x", "scheduled"), (SID, "live")), queue_of(question(Q1, 1))],
    )
    assert [c["url"] for c in out["calls"]] == [
        f"{GW}/sessions",
        f"{GW}/sessions/{SID}/questions",
    ]
    assert all(c["headers"] == {"Authorization": "Bearer tok-9"} for c in out["calls"])
    result = out["results"][0]
    assert result["ok"] and result["lang"] == "te"
    assert result["data"]["session_status"] == "live" and result["data"]["title"] == "Gita"
    (card,) = result["data"]["items"]
    assert set(card) == {"id", "ticket", "status", "asker_name", "text", "has_audio", "asked_at"}
    assert out["store"]["satsang_speaker_sid"] == SID


def test_after_the_satsang_ends_it_still_reads_that_queue():
    out = run_js(
        [js_load()],
        storage={**TOKEN, "satsang_speaker_sid": SID},
        fetches=[sessions(), queue_of(question(Q1, 1, "unanswered"), status="ended")],
    )
    assert out["calls"][1]["url"] == f"{GW}/sessions/{SID}/questions"
    assert out["results"][0]["data"]["session_status"] == "ended"


def test_with_nothing_live_and_nothing_remembered_it_asks_no_queue():
    out = run_js([js_load()], storage=TOKEN, fetches=[sessions(("x", "scheduled"))])
    assert len(out["calls"]) == 1 and out["results"][0]["detail"] == "no_live"


@pytest.mark.parametrize("status,detail", [(404, "not_speaker"), (401, "bad_token")])
def test_a_queue_that_is_not_yours_and_a_token_that_is_no_good(status, detail):
    out = run_js(
        [js_load()],
        storage=TOKEN,
        fetches=[sessions((SID, "live")), {"status": status, "body": {"detail": "x"}}],
    )
    assert out["results"][0]["ok"] is False and out["results"][0]["detail"] == detail


REFUSED = {"status": 401, "body": {"detail": "x"}}


@pytest.mark.parametrize(
    "script,before",
    [
        (js_load(), []),
        (js_load(), [sessions((SID, "live"))]),
        (js_answered(SID, Q1), []),
        (js_play(SID, Q1), []),
    ],
    ids=["sessions", "queue", "answered", "play"],
)
def test_a_refused_token_does_not_stay_in_the_tab(script, before):
    out = run_js([script], storage=TOKEN, fetches=[*before, REFUSED])
    assert out["results"][0]["detail"] == "bad_token"
    assert "satsang_speaker_token" not in out["store"]


def test_a_late_refusal_does_not_throw_away_a_newer_sign_in():
    newer = {"satsang_speaker_token": "tok-10"}
    out = run_js([js_load()], storage=TOKEN, fetches=[{**REFUSED, "meanwhile": newer}])
    assert out["store"] == newer


def test_a_network_failure_is_said_not_raised():
    out = run_js([js_load()], storage=TOKEN, fetches=[{"throw": True}])
    assert out["results"][0]["ok"] is False and out["results"][0]["detail"] == "network"


def test_answered_posts_to_that_question():
    out = run_js([js_answered(SID, Q1)], storage=TOKEN, fetches=[ok({})])
    (call,) = out["calls"]
    assert (call["method"], call["url"]) == (
        "POST",
        f"{GW}/sessions/{SID}/questions/{Q1}/answered",
    )
    assert out["results"][0]["ok"] is True


def test_playing_fetches_the_voice_with_the_token_and_plays_it():
    out = run_js(
        [js_play(SID, Q1)],
        dom={"queue-audio": {}},
        storage=TOKEN,
        fetches=[ok({})],
    )
    (call,) = out["calls"]
    assert call["url"] == f"{GW}/sessions/{SID}/questions/{Q1}/audio"
    assert call["headers"] == {"Authorization": "Bearer tok-9"} and "tok-9" not in call["url"]
    assert out["dom"]["queue-audio"]["src"] == "blob:1"
    assert out["played"] == ["queue-audio"]


def test_a_browser_that_will_not_play_by_itself_leaves_the_player_to_be_pressed():
    out = run_js(
        [js_play(SID, Q1)],
        dom={"queue-audio": {}},
        storage=TOKEN,
        fetches=[ok({})],
        play_rejects=True,
    )
    assert out["results"][0]["ok"] is True and out["results"][0]["detail"] == "press_play"
    assert out["dom"]["queue-audio"]["src"] == "blob:1"


def test_the_token_is_kept_for_this_tab_only():
    out = run_js([js_sign_in()], dom={"queue-token": {"value": " tok-9 "}})
    assert out["store"] == TOKEN and out["local"] == {}
    assert out["dom"]["queue-token"]["value"] == ""
    signed_out = run_js([js_sign_out()], storage={**TOKEN, "satsang_speaker_sid": SID})
    assert signed_out["store"] == {}


# --- the page's state ------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _the_clock_is_NOW(monkeypatch):
    monkeypatch.setattr(satsang_queue, "_now", lambda: NOW)


def answer(items=(), status="live", lang="en", ok_=True, detail=""):
    data = {
        "sid": SID,
        "title": "Gita",
        "session_status": status,
        "items": [
            {
                "id": qid,
                "ticket": ticket,
                "status": qstatus,
                "asker_name": "Lakshmi",
                "text": f"question {ticket}",
                "has_audio": audio,
                "asked_at": (NOW - timedelta(minutes=minutes)).isoformat(),
            }
            for qid, ticket, qstatus, audio, minutes in items
        ],
    }
    return json.dumps(
        {"ok": ok_, "status": 200, "detail": detail, "lang": lang, "data": data if ok_ else None}
    )


def signed_in():
    s = SatsangQueueState()
    s.signed_in = True
    return s


def card(qid=Q1, ticket=1, status="queued", audio=True, minutes=2):
    return (qid, ticket, status, audio, minutes)


def script_of(event) -> str:
    return json.loads(str(event.args[0][1]))


def test_cards_are_the_waiting_questions_in_the_order_they_were_asked():
    s = signed_in()
    s.after_load(answer([card(Q3, 3), card(Q1, 1, "answered"), card(Q2, 2)]))
    assert [c["id"] for c in s.cards] == [Q2, Q3]
    assert s.phase == "live" and s.answered_count == 1


def test_a_question_that_was_slow_to_process_appears_in_its_own_place():
    s = signed_in()
    s.after_load(answer([card(Q2, 2)]))
    s.after_load(answer([card(Q1, 1), card(Q2, 2)]))
    assert [c["id"] for c in s.cards] == [Q1, Q2]


@pytest.mark.parametrize(
    "minutes,words", [(0, "just now"), (1, "about 1 minute ago"), (7, "about 7 minutes ago")]
)
def test_each_card_says_how_long_ago_it_was_asked(minutes, words):
    s = signed_in()
    s.after_load(answer([card(minutes=minutes)]))
    assert s.cards[0]["asked"] == words and s.cards[0]["asker"] == "Lakshmi"


def test_the_words_follow_the_speakers_language():
    s = signed_in()
    s.after_load(answer([card()], lang="te"))
    assert s.words == QUEUE_TEXTS["te"] and s.cards[0]["asked"] != "about 2 minutes ago"


def test_after_the_end_what_was_left_is_shown_without_a_done_button():
    s = signed_in()
    s.after_load(answer([card(Q1, 1, "unanswered"), card(Q2, 2, "answered")], status="ended"))
    assert s.phase == "over" and [c["id"] for c in s.cards] == [Q1]
    assert s.can_answer is False and s.answered_count == 1


def test_a_refresh_that_fails_keeps_the_cards_on_the_screen():
    s = signed_in()
    s.after_load(answer([card()]))
    s.after_load(answer(ok_=False, detail="network"))
    assert [c["id"] for c in s.cards] == [Q1] and s.phase == "live"
    assert s.message == QUEUE_TEXTS["en"]["msg_network"]
    s.after_load(answer([card()]))
    assert s.message == ""


@pytest.mark.parametrize("detail", ["no_live", "not_speaker"])
def test_nothing_to_show_is_said_and_old_cards_go(detail):
    s = signed_in()
    s.after_load(answer([card()]))
    s.after_load(answer(ok_=detail == "no_live", detail=detail))
    assert s.phase == detail and s.cards == []


def test_a_bad_token_signs_out_and_says_why():
    s = signed_in()
    s.after_load(answer([card()]))
    s.after_load(answer(ok_=False, detail="bad_token"))
    assert s.signed_in is False and s.cards == []
    assert s.message == QUEUE_TEXTS["en"]["msg_bad_token"]


def test_done_takes_the_card_away_at_once_and_reads_the_queue_again():
    s = signed_in()
    s.after_load(answer([card(Q1, 1), card(Q2, 2)]))
    event = s.mark_answered(Q1)
    assert script_of(event) == js_answered(SID, Q1)
    assert [c["id"] for c in s.cards] == [Q2]
    again = s.after_answered(json.dumps({"ok": True, "status": 200, "detail": "", "data": None}))
    assert script_of(again) == js_load()


def test_a_done_that_did_not_get_through_is_said_and_the_card_comes_back():
    s = signed_in()
    s.after_load(answer([card()]))
    s.mark_answered(Q1)
    again = s.after_answered(json.dumps({"ok": False, "status": 0, "detail": "network"}))
    assert s.message == QUEUE_TEXTS["en"]["msg_not_saved"] and script_of(again) == js_load()
    s.after_load(answer([card()]))
    assert [c["id"] for c in s.cards] == [Q1]
    assert s.message == QUEUE_TEXTS["en"]["msg_not_saved"], "a good refresh must not hide it"


@pytest.mark.parametrize("bad", ["", "x", "1'); alert(1); ('", "../.."])
def test_only_an_id_reaches_a_script(bad):
    s = signed_in()
    s.after_load(answer([card()]))
    assert s.mark_answered(bad) is None and s.play(bad) is None


def test_play_asks_for_that_questions_voice():
    s = signed_in()
    s.after_load(answer([card()]))
    assert script_of(s.play(Q1)) == js_play(SID, Q1)


def test_it_refreshes_every_five_seconds_and_only_when_signed_in():
    assert QUEUE_REFRESH_MS == 5000
    assert script_of(signed_in().tick("")) == js_load()
    assert SatsangQueueState().tick("") is None


def test_the_three_languages_say_the_same_things():
    keys = set(QUEUE_TEXTS["en"])
    assert set(QUEUE_TEXTS) == {"en", "te", "hi"}
    for lang, words in QUEUE_TEXTS.items():
        assert set(words) == keys and all(v.strip() for v in words.values()), lang


# --- the page ---------------------------------------------------------------------------------


def walk(component):
    yield component
    for child in getattr(component, "children", []) or []:
        yield from walk(child)


def test_the_page_has_the_field_and_the_player_the_scripts_read():
    text = str(satsang_queue.page())
    assert "queue-token" in text and "queue-audio" in text and "password" in text


def test_the_buttons_are_large_and_the_question_is_very_large():
    built = [
        *walk(satsang_queue.page()),
        *walk(
            satsang_queue.question_card(
                {"id": Q1, "text": "t", "asker": "a", "asked": "now", "has_audio": "1"}
            )
        ),
    ]
    buttons = [c for c in built if type(c).__name__ == "Button"]
    assert len(buttons) >= 3
    for b in buttons:
        assert int(str(b.style["minHeight"]).strip('"').removesuffix("px")) >= 88, dict(b.style)
    assert satsang_queue.QUESTION_FONT_PX >= 32


def test_the_app_gained_one_add_page_line_and_one_import_for_the_queue():
    source = (HERE.parent / "elder_app" / "elder_app.py").read_text(encoding="utf-8")
    lines = [ln for ln in source.splitlines() if "satsang_queue" in ln]
    assert len(lines) == 2, lines
    assert lines[0].startswith("from elder_app.pages import")
    assert lines[1].startswith("app.add_page(satsang_queue.page")
