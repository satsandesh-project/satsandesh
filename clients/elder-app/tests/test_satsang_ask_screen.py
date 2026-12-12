"""Hold-to-ask on the listen screen: when the button is there, and what the elder is told.

The recording itself is `test_satsang_ask.py` (the script, under Node). NOT checked here: a real
microphone, a phone, and the Telugu and Hindi wording, which no native reader has read.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from elder_app.pages import satsang_ask, satsang_common, satsang_listen
from elder_app.pages.satsang_ask import ASK_TEXTS, JS_ASK_CANCEL, JS_ASK_STATUS, SatsangAskState
from elder_app.pages.satsang_listen import SatsangListenState

SID = "0190f0f0-0000-7000-8000-000000000001"
NOW = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)
# AskerQuestionStatus in contracts/chat/satsang.py, which this app does not import.
SHOWN_STATUSES = ("received", "queued", "answered", "unanswered", "not_sent", "failed")
# Every note assets/satsang_ask.js can set.
NOTES = (
    "too_short",
    "press_again",
    "no_mic",
    "unsupported",
    "no_identity",
    "already_open",
    "over",
    "limit",
    "too_long",
    "network",
    "server",
)


@pytest.fixture(autouse=True)
def _the_clock_is_NOW(monkeypatch):
    monkeypatch.setattr(satsang_common, "_now", lambda: NOW)


def listening_to(status):
    s = SatsangListenState()
    s.open_session(SID)
    start = (NOW - timedelta(minutes=1)).isoformat()
    item = {
        "id": SID,
        "title": "t",
        "speaker_name": "Swami",
        "status": status,
        "scheduled_start_at": start,
        "hls_url": f"/hls/{SID}.m3u8" if status == "live" else None,
        "when": "",
    }
    s.after_load(
        json.dumps({"ok": True, "status": 200, "detail": "", "lang": "en", "items": [item]})
    )
    return s


def report(state="idle", note="", question=None, lang="en", seconds=0):
    return json.dumps(
        {"state": state, "note": note, "question": question, "lang": lang, "seconds": seconds}
    )


def q(status, ahead=None, notice=""):
    return {
        "status": status,
        "questions_ahead": ahead,
        "notice_text": notice,
        "notice_language": "en" if notice else "",
    }


def told(**kwargs):
    a = SatsangAskState()
    a.after_status(report(**kwargs))
    return a


def script_of(event) -> str:
    return json.loads(str(event.args[0][1]))


def test_the_three_languages_say_the_same_things():
    assert set(ASK_TEXTS) == {"en", "te", "hi"}
    keys = set(ASK_TEXTS["en"])
    for lang, words in ASK_TEXTS.items():
        assert set(words) == keys, lang
        assert all(v.strip() for v in words.values()), lang
    for status in SHOWN_STATUSES:
        assert f"q_{status}" in keys, status
    for note in NOTES:
        assert f"note_{note}" in keys, note
    assert ASK_TEXTS["te"]["q_queued"] != ASK_TEXTS["en"]["q_queued"] != ASK_TEXTS["hi"]["q_queued"]


@pytest.mark.parametrize(
    "status,live", [("scheduled", False), ("live", True), ("cancelled", False)]
)
def test_the_button_is_offered_only_while_the_satsang_is_live(status, live):
    assert listening_to(status).is_live is live


def test_a_satsang_that_leaves_the_list_takes_the_button_with_it():
    s = listening_to("live")
    s.after_load(json.dumps({"ok": True, "status": 200, "detail": "", "lang": "en", "items": []}))
    assert s.is_live is False


def test_the_recorder_is_told_which_satsang_and_nothing_for_a_bad_address():
    assert listening_to("live").ask_session == SID
    s = SatsangListenState()
    s.open_session("../../x")
    assert s.ask_session == ""


@pytest.mark.parametrize("lang", ["en", "te", "hi"])
@pytest.mark.parametrize("status", SHOWN_STATUSES)
def test_the_status_words_are_in_the_askers_language(lang, status):
    a = told(question=q(status), lang=lang)
    assert a.status_line == ASK_TEXTS[lang][f"q_{status}"]


def test_a_waiting_question_hides_the_button_and_says_it_takes_a_while():
    a = told(question=q("received"))
    assert a.waiting is True and a.delay == ASK_TEXTS["en"]["delay"] and a.ahead == ""


@pytest.mark.parametrize("status", ["answered", "unanswered", "not_sent", "failed"])
def test_a_settled_question_gives_the_button_back(status):
    a = told(question=q(status))
    assert a.waiting is False and a.delay == ""


@pytest.mark.parametrize("ahead,line", [(0, ""), (None, ""), (3, "Questions before yours: 3")])
def test_the_queue_place_is_said_only_when_there_are_others(ahead, line):
    assert told(question=q("queued", ahead=ahead)).ahead == line


def test_a_question_not_passed_on_shows_the_gateways_notice():
    a = told(question=q("not_sent", notice="Please ask about the discourse."))
    assert a.status_line == ASK_TEXTS["en"]["q_not_sent"]
    assert a.notice == "Please ask about the discourse."
    assert told(question=q("queued", notice="stray")).notice == ""


def test_while_recording_the_button_says_so_and_the_old_status_is_put_away():
    a = told(state="recording", seconds=4, question=q("answered"))
    assert "4" in a.button_label
    assert a.status_line == "" and a.waiting is False
    assert told(state="starting").button_label == ASK_TEXTS["en"]["starting"]
    assert told(state="sending").button_label == ASK_TEXTS["en"]["sending"]
    assert told().button_label == ASK_TEXTS["en"]["ask"]


@pytest.mark.parametrize("note", NOTES)
def test_every_note_is_a_sentence_in_the_askers_language(note):
    assert told(note=note, lang="hi").note == ASK_TEXTS["hi"][f"note_{note}"]


@pytest.mark.parametrize("raw", ["null", "", "not json", "[]", '{"state": 4}', None])
def test_an_unreadable_answer_changes_nothing(raw):
    a = told(question=q("queued"))
    a.after_status(raw)
    assert a.status_line == ASK_TEXTS["en"]["q_queued"]


def test_the_tick_reads_the_recorder_and_leaving_cancels_it():
    a = SatsangAskState()
    assert script_of(a.tick("")) == JS_ASK_STATUS
    assert script_of(a.leave()) == JS_ASK_CANCEL
    assert "window.satsangAsk" in JS_ASK_STATUS and "cancel" in JS_ASK_CANCEL


def test_arriving_forgets_the_last_visits_question():
    a = told(question=q("answered"))
    a.boot()
    assert a.status_line == "" and a.waiting is False


def test_the_page_carries_the_recorder_and_presses_are_the_browsers_own():
    text = str(satsang_listen.page())
    assert "/satsang_ask.js" in text and "satsang-ask-config" in text
    button = satsang_ask.ask_button()
    assert "on_click" not in button.event_triggers  # no server round trip for a press
    rendered = str(button)
    assert "window.satsangAsk.press()" in rendered and "onPointerDown" in rendered
    for name in ("onKeyDown", "onKeyUp", "onContextMenu"):
        assert name in rendered, name


def test_the_button_is_large_and_does_not_select_text_or_scroll_when_held():
    style = satsang_ask.ask_button().style
    assert int(str(style["minHeight"]).strip('"').removesuffix("px")) >= 140
    assert int(str(style["fontSize"]).strip('"').removesuffix("px")) >= 28
    assert "none" in str(style["touchAction"]) and "none" in str(style["userSelect"])


# The gateway's own sentences for a question it did not pass on (app/satsang_questions.py), which
# this app does not import. They begin with the same words as the status line.
GATEWAY_NOT_SENT = {
    "en": "Your question was not sent to the speaker. You may ask again.",
    "hi": "आपका प्रश्न वक्ता तक नहीं भेजा गया। आप दोबारा पूछ सकते हैं।",
    "te": "మీ ప్రశ్న వక్తకు పంపబడలేదు. మీరు మళ్లీ అడగవచ్చు.",
}
GATEWAY_FAILED = {
    "en": "Something went wrong and your question was not sent. Please ask again.",
    "hi": "कुछ गड़बड़ हो गई और आपका प्रश्न नहीं भेजा जा सका। कृपया दोबारा पूछें।",
    "te": "ఏదో లోపం జరిగింది, మీ ప్రశ్న పంపబడలేదు. దయచేసి మళ్లీ అడగండి.",
}


@pytest.mark.parametrize("lang", ["en", "te", "hi"])
@pytest.mark.parametrize(
    "status,table", [("not_sent", GATEWAY_NOT_SENT), ("failed", GATEWAY_FAILED)]
)
def test_the_gateways_sentence_is_not_said_twice(lang, status, table):
    a = told(question=q(status, notice=table[lang]), lang=lang)
    assert a.status_line == ASK_TEXTS[lang][f"q_{status}"]
    assert a.notice and a.status_line not in a.notice
    assert f"{a.status_line} {a.notice}" == table[lang], "together they are the gateway's words"


def test_the_button_changes_colour_from_the_pages_mark_not_from_the_poll():
    style = str(satsang_ask.ask_button().style)
    assert "data-satsang-ask='recording'" in style and "data-satsang-ask='starting'" in style
