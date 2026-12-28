"""The elder's calendar (`/calendar`, `/calendar/<id>`): assets/calendar.js run for real under Node
(tests/calendar_runner.js), and the two screens' State and component trees.

Nothing here is a phone or a browser: fetch, Audio and localStorage are fakes.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app.pages import calendar as month_page
from elder_app.pages import calendar_event as event_page
from elder_app.pages.calendar import CalendarState, grid, step
from elder_app.pages.calendar_event import CalendarEventState
from elder_app.pages.calendar_texts import TEXTS

HERE = Path(__file__).parent
ASSETS = HERE.parent / "assets"
ELDER_APP_PY = HERE.parent / "elder_app" / "elder_app.py"
EID = "0199aaaa-1111-7000-8000-000000000001"


def run(*steps, **scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the calendar script tests did NOT run")
    proc = subprocess.run(
        [node, str(HERE / "calendar_runner.js")],
        input=json.dumps({"steps": [list(s) for s in steps], **scenario}),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    assert "error" not in out, out["error"]
    out["results"] = [json.loads(r) if isinstance(r, str) else r for r in out["results"]]
    return out


def event(**over):
    return {
        "id": EID,
        "date": "2027-01-14",
        "start_time": "18:00:00",
        "title": "సంక్రాంతి",
        "place": "Main hall",
        "status": "published",
        "reminder": None,
        **over,
    }


def reminder(**over):
    return {"text": "రేపు సంక్రాంతి", "language": "te", "translated": True, "has_audio": True, **over}


def listed(*items, match="from=2027-01-01&to=2027-01-31"):
    return {"match": match, "body": {"items": list(items)}}


# --- the script: a month --------------------------------------------------------------------------


def test_a_month_is_asked_for_whole_and_as_the_elder():
    out = run(("month", 2027, 1), routes=[listed(event())])
    [call] = out["calls"]
    assert call["path"] == "/events?from=2027-01-01&to=2027-01-31"
    assert call["auth"] == "Bearer me-1"
    [result] = out["results"]
    assert result["ok"] and result["title"] == "January 2027" and result["next"] is None
    assert result["weekdays"][0] == "Sun" and len(result["weekdays"]) == 7
    [got] = result["items"]
    assert (got["day"], got["weekday"], got["time"]) == (14, "Thursday", "6:00 pm")
    assert got["title"] == "సంక్రాంతి" and got["place"] == "Main hall"


@pytest.mark.parametrize("lang, month", [("te", "జనవరి"), ("hi", "जनवरी")])
def test_month_and_weekday_names_are_in_the_elders_language(lang, month):
    result = run(("month", 2027, 1), lang=lang, routes=[listed(event())])["results"][0]
    assert result["lang"] == lang and month in result["title"]
    assert result["items"][0]["weekday"] != "Thursday"


def test_an_event_with_no_start_time_shows_no_time():
    out = run(("month", 2027, 1), routes=[listed(event(start_time=None, place=None))])
    assert out["results"][0]["items"][0]["time"] == ""


def test_today_is_todays_date_in_india_not_in_the_phones_zone():
    out = run(("month", 2027, 1), now="2027-01-13T19:00:00Z", routes=[listed()])
    assert out["results"][0]["today"] == "2027-01-14"


def test_an_empty_month_finds_the_next_month_that_has_an_event():
    routes = [
        listed(),
        {"match": "from=2027-02-01", "body": {"items": []}},
        {"match": "from=2027-04-01", "body": {"items": [event(date="2027-04-14")]}},
    ]
    out = run(("month", 2027, 1), routes=routes)
    assert out["results"][0]["next"] == {"year": 2027, "month": 4, "name": "April 2027"}
    assert [c["path"].split("from=")[1] for c in out["calls"]] == [
        "2027-01-01&to=2027-01-31",
        "2027-02-01&to=2027-03-31",
        "2027-04-01&to=2027-05-31",
    ]


def test_a_cancelled_event_is_not_what_the_empty_month_sends_you_to():
    cancelled = event(date="2027-02-02", status="cancelled")
    routes = [listed(), {"match": "from=2027-02-01", "body": {"items": [cancelled]}}]
    assert run(("month", 2027, 1), routes=routes)["results"][0]["next"] is None


def test_the_search_for_a_next_event_stops_after_a_year():
    routes = [{"match": "/events?", "body": {"items": []}}]
    out = run(("month", 2027, 1), routes=routes)
    assert out["results"][0]["next"] is None and len(out["calls"]) == 7


@pytest.mark.parametrize(
    "scenario, detail, status",
    [
        ({"identity": False}, "no_identity", 0),
        ({"routes": [{"match": "/events", "throw": True}]}, "network", 0),
        ({"routes": [{"match": "/events", "status": 500}]}, "", 500),
    ],
)
def test_a_month_that_cannot_be_read_says_why_and_never_throws(scenario, detail, status):
    result = run(("month", 2027, 1), **scenario)["results"][0]
    assert (result["ok"], result["detail"], result["status"]) == (False, detail, status)


def test_tapping_a_day_brings_its_event_into_view():
    assert run(("show", "2027-01-14"))["log"] == ["scroll:event-on-2027-01-14"]


# --- the script: one event and its sound ----------------------------------------------------------

AUDIO = {"match": f"/events/{EID}/audio"}
URL = f"blob:/events/{EID}/audio"


def one(**over):
    return {"match": f"/events/{EID}", "body": event(**over)}


def test_one_event_is_read_as_the_elder():
    out = run(("event", EID), routes=[AUDIO, one(reminder=reminder())])
    result = out["results"][0]
    assert result["ok"] and result["event"]["words"] == "రేపు సంక్రాంతి"
    assert result["event"]["date_text"] == "Thursday, 14 January 2027"
    assert result["event"]["has_audio"] and result["event"]["translated"]
    assert (out["calls"][0]["path"], out["calls"][0]["auth"]) == (f"/events/{EID}", "Bearer me-1")


def test_the_sound_is_fetched_with_the_sign_in_header_and_not_played_by_itself():
    out = run(("event", EID), ("sound", EID), routes=[AUDIO, one(reminder=reminder())])
    assert out["results"][1] == {"ok": True, "id": EID}
    assert out["calls"][1]["path"] == f"/events/{EID}/audio"
    assert out["calls"][1]["auth"] == "Bearer me-1"
    assert not any(line.startswith("play") for line in out["log"])


def test_play_starts_inside_the_tap_and_playing_again_starts_from_the_beginning():
    steps = [("event", EID), ("sound", EID), ("play",), ("play",)]
    log = run(*steps, routes=[AUDIO, one(reminder=reminder())])["log"]
    assert log.index(f"play:{URL}@0") < log.index("tap-returned")
    assert [line for line in log if line.startswith("play")] == [f"play:{URL}@0"] * 2


def test_leaving_the_page_stops_the_sound_and_forgets_it():
    steps = [("event", EID), ("sound", EID), ("play",), ("hush",), ("play",)]
    log = run(*steps, routes=[AUDIO, one(reminder=reminder())])["log"]
    assert f"pause:{URL}" in log and f"revoke:{URL}" in log
    assert len([line for line in log if line.startswith("play")]) == 1


def test_a_sound_that_cannot_be_fetched_offers_nothing():
    routes = [{"match": f"/events/{EID}/audio", "status": 404}, one(reminder=reminder())]
    out = run(("event", EID), ("sound", EID), ("play",), routes=routes)
    assert out["results"][1]["ok"] is False
    assert not any(line.startswith("play") for line in out["log"])


@pytest.mark.parametrize("status", [404, 403])
def test_an_unknown_or_forbidden_event_is_reported_as_such(status):
    out = run(("event", EID), routes=[{"match": f"/events/{EID}", "status": status}])
    assert (out["results"][0]["ok"], out["results"][0]["status"]) == (False, status)


def test_an_address_that_is_not_an_id_makes_no_request():
    out = run(("event", "../admin"))
    assert out["calls"] == [] and out["results"][0]["status"] == 404


# --- the month screen -----------------------------------------------------------------------------


def month_state(lang="en", year=2027, month=1):
    s = CalendarState(_reflex_internal_init=True)
    s.lang, s.t, s.year, s.month = lang, TEXTS[lang], year, month
    return s


def loaded(*items, lang="en", today="2027-01-10", next_=None, asked=(2027, 1)):
    return json.dumps(
        {
            "ok": True,
            "status": 200,
            "detail": "",
            "lang": lang,
            "year": asked[0],
            "month": asked[1],
            "today": today,
            "title": "January 2027",
            "weekdays": ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
            "items": list(items),
            "next": next_,
        }
    )


def item(day=14, **over):
    return {
        "id": EID,
        "date": f"2027-01-{day:02d}",
        "day": day,
        "weekday": "Thursday",
        "title": "Sankranti",
        "time": "6:00 pm",
        "place": "Main hall",
        "cancelled": False,
        **over,
    }


def test_the_grid_is_whole_weeks_starting_on_sunday():
    cells = grid(2027, 1, [], "2027-01-10")
    assert len(cells) % 7 == 0
    assert [c["day"] for c in cells[:7]] == ["", "", "", "", "", "1", "2"]  # 1 January: a Friday
    assert [c["day"] for c in cells if c["day"]][-1] == "31"


def test_a_day_with_an_event_is_filled_and_marked_and_today_is_outlined():
    cells = grid(2027, 1, [item(14), item(20, cancelled=True)], "2027-01-10")
    by_day = {c["day"]: c for c in cells if c["day"]}
    assert (by_day["14"]["kind"], by_day["14"]["mark"]) == ("event", "◆")
    assert (by_day["20"]["kind"], by_day["20"]["mark"]) == ("cancelled", "✕")
    assert (by_day["10"]["today"], by_day["11"]["today"], by_day["11"]["mark"]) == (True, False, "")


@pytest.mark.parametrize(
    "start, delta, end", [((2027, 1), -1, (2026, 12)), ((2027, 12), 1, (2028, 1))]
)
def test_previous_and_next_cross_the_year(start, delta, end):
    assert step(*start, delta) == end


def test_the_buttons_move_the_month():
    s = month_state(year=2027, month=12)
    script = str(s.next_month())
    assert (s.year, s.month, s.status) == (2028, 1, "loading")
    assert "satsandeshCalendar.month(2028, 1)" in script
    assert "satsandeshCalendar.month(2027, 12)" in str(s.previous())


def test_a_month_shows_its_events_as_cards():
    s = month_state()
    s.after_load(loaded(item(), item(20, cancelled=True)))
    assert s.status == "ready" and s.heading == "January 2027"
    assert [c["cancelled"] for c in s.items] == [False, True]
    assert s.items[0]["href"] == f"/calendar/{EID}"
    assert s.items[0]["anchor"] == "event-on-2027-01-14"
    assert s.empty_text == ""


def test_an_answer_for_a_month_already_left_is_ignored():
    s = month_state(month=2)
    s.after_load(loaded(item()))  # January's answer arrives after Next was tapped
    assert s.items == [] and s.status == "loading"


def test_an_empty_month_says_so_and_offers_the_next_one():
    s = month_state()
    s.after_load(loaded(next_={"year": 2027, "month": 4, "name": "April 2027"}))
    assert s.empty_text == TEXTS["en"]["empty"] and "April 2027" in s.next_label
    s.go_to_next()
    assert (s.year, s.month) == (2027, 4)


def test_with_nothing_ahead_it_offers_no_button():
    s = month_state()
    s.after_load(loaded())
    assert s.next_label == "" and s.empty_text == TEXTS["en"]["empty_all"]


@pytest.mark.parametrize(
    "detail, key", [("no_identity", "need_identity"), ("network", "load_error")]
)
def test_a_month_that_will_not_load_says_why(detail, key):
    s = month_state("te")
    s.after_load(json.dumps({"ok": False, "status": 0, "detail": detail, "lang": "te"}))
    assert (s.status, s.error_title) == ("error", TEXTS["te"][f"{key}_title"])


@pytest.mark.parametrize("raw", ["", "nonsense", "[]", "{}"])
def test_an_unreadable_answer_is_a_plain_failure(raw):
    s = month_state()
    s.after_load(raw)
    assert s.status == "error"


# --- remind me ------------------------------------------------------------------------------------

STATES = ("off", "working", "on", "denied", "unsupported", "unavailable", "failed")


@pytest.mark.parametrize("lang", ["en", "te", "hi"])
@pytest.mark.parametrize("state", STATES)
def test_reminders_are_described_in_the_calendars_own_words(state, lang):
    s = month_state(lang)
    s.after_remind(json.dumps({"state": state}))
    assert s.remind_text == TEXTS[lang][f"remind_{state}"]
    assert s.remind_button is (state in ("off", "failed"))


def test_the_month_page_asks_for_nothing_until_the_button_is_tapped():
    text = str(month_page.page())
    for needed in (
        "/satsang_remind.js",
        "/calendar.js",
        "satsang-remind-config",
        "calendar-config",
    ):
        assert needed in text
    assert "window.satsangRemind.enable()" in text
    boot = str(CalendarState(_reflex_internal_init=True).boot())
    assert "satsangRemind.check" in boot and "enable" not in boot
    assert "serviceWorker" not in (ASSETS / "calendar.js").read_text(encoding="utf-8")


# --- the event screen -----------------------------------------------------------------------------


def event_state():
    s = CalendarEventState(_reflex_internal_init=True)
    s.open_event(EID)
    return s


def answer(lang="en", **over):
    fields = {
        "title": "Sankranti",
        "date_text": "Thursday, 14 January 2027",
        "time": "6:00 pm",
        "place": "Main hall",
        "cancelled": False,
        "words": "Tomorrow is Sankranti.",
        "translated": True,
        "has_audio": True,
        **over,
    }
    return json.dumps(
        {"ok": True, "status": 200, "detail": "", "lang": lang, "id": EID, "event": fields}
    )


def test_an_event_with_sound_asks_for_it_and_then_offers_the_button():
    s = event_state()
    script = str(s.after_event(answer()))
    assert s.phase == "ready" and s.words == "Tomorrow is Sankranti." and s.show_play is False
    assert f'satsandeshCalendar.sound(\\"{EID}\\")' in script or f'sound("{EID}")' in script
    s.after_sound(json.dumps({"ok": True, "id": EID}))
    assert s.show_play is True and s.sound_waiting is False


@pytest.mark.parametrize(
    "raw",
    ["", "nonsense", json.dumps({"ok": False, "id": EID}), json.dumps({"ok": True, "id": "x"})],
)
def test_without_the_sound_there_is_no_button(raw):
    s = event_state()
    s.after_event(answer())
    s.after_sound(raw)
    assert s.show_play is False


def test_no_audio_shows_the_words_and_asks_for_none():
    s = event_state()
    assert s.after_event(answer(has_audio=False)) is None
    assert (s.words, s.show_play, s.sound_waiting) == ("Tomorrow is Sankranti.", False, False)


def test_words_that_are_not_in_the_elders_language_say_so():
    s = event_state()
    s.after_event(answer(lang="te", translated=False))
    assert s.english_note == TEXTS["te"]["english_note"]
    s.after_event(answer(lang="en", translated=False))
    assert s.english_note == ""


@pytest.mark.parametrize("status, phase", [(404, "gone"), (403, "gone"), (500, "load_error")])
def test_unknown_or_not_allowed_is_a_calm_screen(status, phase):
    s = event_state()
    s.after_event(
        json.dumps({"ok": False, "status": status, "detail": "", "lang": "en", "id": EID})
    )
    assert s.phase == phase and s.title == ""


def test_an_address_that_is_not_an_id_is_refused_before_any_request():
    s = CalendarEventState(_reflex_internal_init=True)
    s.open_event('x"); alert(1); ("')
    assert s.valid_id is False and s.phase == "gone"


def test_the_play_button_is_the_browsers_own_click_and_leaving_hushes():
    text = str(event_page.page())
    assert "window.satsandeshCalendar.play()" in text and "/calendar.js" in text
    assert "on_unmount" in event_page.page().event_triggers
    assert "satsandeshCalendar.hush()" in str(event_state().leave())
    assert '"audio"' not in text  # an <audio src> could not send the sign-in header


# --- wiring, words, legibility --------------------------------------------------------------------


def test_the_elder_app_gains_three_pages():
    source = ELDER_APP_PY.read_text(encoding="utf-8")
    assert len(re.findall(r"app\.add_page\(calendar\w*\.page", source)) == 3


def test_every_word_exists_in_three_languages():
    assert set(TEXTS) == {"en", "te", "hi"}
    for lang in ("te", "hi"):
        assert set(TEXTS[lang]) == set(TEXTS["en"])
        for key, value in TEXTS[lang].items():
            assert value.strip() and value != TEXTS["en"][key], (lang, key)


def test_text_grows_with_the_elders_size_setting():
    """Sizes in px would ignore the 100 to 200 percent setting (display_prefs.py)."""
    for name in ("calendar", "calendar_event", "calendar_admin"):
        source = (HERE.parent / "elder_app" / "pages" / f"{name}.py").read_text(encoding="utf-8")
        assert re.findall(r'"font_size": "\d+px"', source) == []
