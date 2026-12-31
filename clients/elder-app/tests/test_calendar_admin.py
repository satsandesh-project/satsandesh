"""The calendar admin page (`/calendar-admin`): its half of assets/calendar.js under Node, and the
page's State and component tree. The gateway here is a scripted fetch."""

import json
import re
from pathlib import Path

import pytest
from elder_app.pages import calendar_admin as page_mod
from elder_app.pages.calendar_admin import CalendarAdminState
from elder_app.pages.calendar_admin_texts import LANGUAGES, TEXTS
from test_calendar import run

HERE = Path(__file__).parent
EID = "0199aaaa-1111-7000-8000-000000000001"
CIRCLE = "0199cccc-1111-7000-8000-000000000001"
TOKEN = "tok-example-not-a-real-token"
SENTENCE = "Tomorrow is Sankranti. Please join the prayer."


def admin_run(*steps, **scenario):
    scenario.setdefault("token", TOKEN)
    return run(*steps, **scenario)


def lang_row(code, audio=True, text="words"):
    return {"language": code, "title": f"T-{code}", "text": text, "has_audio": audio}


def event(**over):
    return {
        "id": EID,
        "date": "2027-01-14",
        "start_time": "18:00:00",
        "titles": {"en": "Sankranti", "te": "సంక్రాంతి", "hi": None},
        "place": "Main hall",
        "circle_id": None,
        "reminder_text": SENTENCE,
        "reminder_due_at": "2027-01-13T18:00:00+05:30",
        "status": "draft",
        "reminder_state": "not_scheduled",
        "reminder_will_be_sent": True,
        "languages": [lang_row("en", False), lang_row("te"), lang_row("hi")],
        "reminded_at": None,
        **over,
    }


def manage(*events):
    return {"match": "/events/manage", "body": {"items": list(events)}}


def form(**over):
    values = {
        "cal-date": "2027-01-14",
        "cal-time": "18:00",
        "cal-place": "Main hall",
        "cal-circle": "",
        "cal-title-en": "Sankranti",
        "cal-title-te": "సంక్రాంతి",
        "cal-title-hi": "",
        "cal-sentence": SENTENCE,
        "cal-due": "",
        **over,
    }
    fields = {key: {"value": value} for key, value in values.items()}
    fields["cal-due-default"] = {"checked": True}
    fields["cal-due-other"] = {"checked": False}
    return fields


# --- signing in -----------------------------------------------------------------------------------


def test_the_token_goes_into_the_same_session_store_as_the_satsang_page_and_nowhere_else():
    out = run(("admin.signIn",), fields={"cal-token": {"value": TOKEN}})
    assert out["session"] == {"satsang_admin_token": TOKEN}
    assert out["fields"]["cal-token"]["value"] == ""
    assert TOKEN not in json.dumps(out["results"])


def test_signing_out_forgets_it():
    assert admin_run(("admin.signOut",))["session"] == {}


def test_without_a_token_nothing_is_asked_of_the_gateway():
    out = run(("admin.list", 2027, 1, "en"))
    assert out["calls"] == [] and out["results"][0]["detail"] == "no_token"


def test_the_circle_list_offers_everyone_first():
    routes = [{"match": "/admin/circles", "body": {"items": [{"id": CIRCLE, "name": "Temple"}]}}]
    out = admin_run(("admin.circles", "Everyone"), routes=routes)
    options = out["fields"]["cal-circle"]["options"]
    shown = [(o["value"], o["textContent"]) for o in options]
    assert shown == [("", "Everyone"), (CIRCLE, "Temple")]
    assert out["calls"][0]["auth"] == f"Bearer {TOKEN}"


# --- the list -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "over, state",
    [
        ({}, "draft"),
        ({"status": "published", "reminder_state": "scheduled"}, "scheduled"),
        ({"status": "published", "reminder_state": "sent"}, "sent"),
        ({"status": "published", "reminder_state": "missed"}, "missed"),
        ({"status": "cancelled"}, "cancelled"),
    ],
)
def test_each_event_in_the_month_says_its_state(over, state):
    out = admin_run(("admin.list", 2027, 1, "en"), routes=[manage(event(**over))])
    assert out["calls"][0]["path"] == "/events/manage?from=2027-01-01&to=2027-01-31"
    [row] = out["results"][0]["items"]
    assert row["state"] == state and row["due"] == "Wed, 13 Jan, 6:00 pm"


def test_a_sent_or_cancelled_event_cannot_be_changed():
    rows = admin_run(
        ("admin.list", 2027, 1, "en"),
        routes=[
            manage(
                event(),
                event(status="cancelled"),
                event(status="published", reminded_at="2027-01-13T12:30:00Z"),
            )
        ],
    )["results"][0]["items"]
    assert [row["editable"] for row in rows] == [True, False, False]


# --- saving ---------------------------------------------------------------------------------------


def created(**over):
    return {"match": "/events", "method": "POST", "status": 201, "body": event(**over)}


def test_a_new_event_sends_what_was_typed_and_the_default_time_as_null():
    out = admin_run(("admin.save", None), fields=form(), routes=[created()])
    [call] = out["calls"]
    assert (call["method"], call["path"]) == ("POST", "/events")
    assert call["body"] == {
        "date": "2027-01-14",
        "start_time": "18:00",
        "titles": {"en": "Sankranti", "te": "సంక్రాంతి", "hi": None},
        "place": "Main hall",
        "circle_id": None,
        "reminder_text": SENTENCE,
        "reminder_due_at": None,
    }
    assert out["results"][0]["ok"] and out["results"][0]["id"] == EID


def test_another_time_is_read_as_india_time():
    fields = form(**{"cal-due": "2027-01-12T09:30"})
    fields["cal-due-default"]["checked"], fields["cal-due-other"]["checked"] = False, True
    out = admin_run(("admin.save", None), fields=fields, routes=[created()])
    assert out["calls"][0]["body"]["reminder_due_at"] == "2027-01-12T09:30:00+05:30"


@pytest.mark.parametrize(
    "field, value, detail",
    [
        ("cal-date", "", "invalid:date"),
        ("cal-title-en", "  ", "invalid:title"),
        ("cal-sentence", "", "invalid:sentence"),
    ],
)
def test_a_form_that_is_not_filled_in_is_not_sent(field, value, detail):
    out = admin_run(("admin.save", None), fields=form(**{field: value}))
    assert out["calls"] == [] and out["results"][0]["detail"] == detail


def test_changing_sends_only_what_changed():
    steps = [
        ("admin.list", 2027, 1, "en"),
        ("admin.fill", EID),
        ("set", "cal-place", {"value": "Garden"}),
        ("set", "cal-title-te", {"value": ""}),
        ("admin.save", EID),
    ]
    routes = [manage(event()), {"match": f"/events/{EID}", "method": "PATCH", "body": event()}]
    out = admin_run(*steps, routes=routes)
    assert out["fields"]["cal-date"]["value"] == ""  # saved: the form is emptied
    assert out["calls"][-1]["body"] == {"place": "Garden", "titles": {"te": None}}


def test_an_event_is_put_back_in_the_form_to_be_changed():
    out = admin_run(("admin.list", 2027, 1, "en"), ("admin.fill", EID), routes=[manage(event())])
    fields = out["fields"]
    assert fields["cal-date"]["value"] == "2027-01-14"
    assert fields["cal-time"]["value"] == "18:00"
    assert fields["cal-due-default"]["checked"] is True


def test_saving_without_a_change_asks_the_gateway_for_nothing():
    steps = [("admin.list", 2027, 1, "en"), ("admin.fill", EID), ("admin.save", EID)]
    out = admin_run(*steps, routes=[manage(event())])
    assert len(out["calls"]) == 1 and out["results"][-1]["detail"] == "unchanged"


def test_a_time_of_ones_own_is_put_back_in_the_form():
    routes = [manage(event(reminder_due_at="2027-01-12T04:00:00Z"))]
    out = admin_run(("admin.list", 2027, 1, "en"), ("admin.fill", EID), routes=routes)
    assert out["fields"]["cal-due-other"]["checked"] is True
    assert out["fields"]["cal-due"]["value"] == "2027-01-12T09:30"


# --- listening and publishing ---------------------------------------------------------------------

LIST = ("admin.list", 2027, 1, "en")
REVIEW = ("admin.review", EID)


def audio(code):
    return {"match": f"/events/{EID}/renderings/{code}/audio"}


def publish_route(status=200, detail=""):
    body = {"detail": detail} if detail else event(status="published")
    return {"match": f"/events/{EID}/publish", "method": "POST", "status": status, "body": body}


def reviewing(*more, languages=None, routes=()):
    over = {"languages": languages} if languages else {}
    return admin_run(
        LIST, REVIEW, *more, routes=[manage(event(**over)), audio("te"), audio("hi"), *routes]
    )


def test_review_fetches_each_recording_and_plays_none_by_itself():
    out = reviewing()
    result = out["results"][1]
    assert [row["language"] for row in result["languages"]] == ["en", "te", "hi"]
    assert result["missing"] == [] and result["will_send"] is True
    paths = [c["path"] for c in out["calls"]]
    assert f"/events/{EID}/renderings/te/audio" in paths
    assert f"/events/{EID}/renderings/hi/audio" in paths
    assert not any(line.startswith("play") for line in out["log"])


def test_a_recording_counts_as_heard_only_when_it_has_finished():
    out = reviewing(("admin.hear", "te"), ("admin.heard",), ("end",), ("admin.heard",))
    assert out["results"][3]["heard"] == []
    assert out["results"][5]["heard"] == ["te"]
    assert out["log"].index(f"play:blob:/events/{EID}/renderings/te/audio@0") < out["log"].index(
        "tap-returned"
    )


def test_publishing_before_every_recording_has_finished_is_refused_in_the_browser_too():
    out = reviewing(
        ("admin.hear", "te"), ("end",), ("admin.publish", EID, False), routes=[publish_route()]
    )
    assert out["results"][-1]["detail"] == "not_heard"
    assert not any(c["path"].endswith("/publish") for c in out["calls"])


def test_after_both_are_heard_it_publishes_without_the_missing_flag():
    heard = [("admin.hear", "te"), ("end",), ("admin.hear", "hi"), ("end",)]
    out = reviewing(*heard, ("admin.publish", EID, True), routes=[publish_route()])
    assert out["results"][-1]["ok"] is True
    assert out["calls"][-1]["body"] == {"accept_missing_audio": False}  # nothing is missing


def test_a_missing_recording_needs_the_tick():
    languages = [lang_row("en", False), lang_row("te"), lang_row("hi", False, None)]
    heard = [("admin.hear", "te"), ("end",)]
    refused = reviewing(*heard, ("admin.publish", EID, False), languages=languages)
    assert refused["results"][1]["missing"] == ["hi"]
    assert refused["results"][-1]["detail"] == "needs_tick"
    ok = reviewing(
        *heard, ("admin.publish", EID, True), languages=languages, routes=[publish_route()]
    )
    assert ok["calls"][-1]["body"] == {"accept_missing_audio": True}


def test_voices_still_being_made_is_said_as_that():
    languages = [lang_row("en", False), lang_row("te", False, None), lang_row("hi", False, None)]
    route = publish_route(409, "The audio is still being made: try again soon")
    out = reviewing(("admin.publish", EID, True), languages=languages, routes=[route])
    assert out["results"][-1]["detail"] == "still_making"


# --- the page's state -----------------------------------------------------------------------------


def state(lang="en"):
    s = CalendarAdminState(_reflex_internal_init=True)
    s.lang, s.signed_in, s.year, s.month = lang, True, 2027, 1
    return s


def reply(ok=True, status=200, detail="", **data):
    return json.dumps({"ok": ok, "status": status, "detail": detail, **data})


def row(**over):
    return {
        "id": EID,
        "date": "2027-01-14",
        "when": "Thu, 14 Jan",
        "title": "Sankranti",
        "state": "draft",
        "due": "Wed, 13 Jan, 6:00 pm",
        "editable": True,
        "published": False,
        **over,
    }


def listed(*rows):
    return reply(year=2027, month=1, title="January 2027", items=list(rows))


def reviewed(missing=(), languages=None, will_send=True):
    languages = languages or [
        lang_row("en", False),
        lang_row("te", "te" not in missing),
        lang_row("hi", "hi" not in missing),
    ]
    return reply(
        id=EID,
        title="Sankranti",
        languages=languages,
        missing=list(missing),
        will_send=will_send,
        due="Wed, 13 Jan, 6:00 pm",
        published=False,
    )


@pytest.mark.parametrize("lang", LANGUAGES)
def test_the_list_words_each_state(lang):
    s = state(lang)
    states = ("draft", "scheduled", "sent", "missed", "cancelled")
    s.after_list(listed(*[row(state=name) for name in states]))
    expected = [TEXTS[lang][f"state_{name}"] for name in states]
    expected[1] = expected[1].format(when="Wed, 13 Jan, 6:00 pm")
    assert [r["state_text"] for r in s.rows] == expected


def test_a_wrong_token_is_forgotten():
    s = state()
    script = str(s.after_list(reply(ok=False, status=401)))
    assert s.signed_in is False and "signOut" in script


def test_a_draft_opens_for_change_at_once_and_a_published_event_warns_first():
    s = state()
    s.after_list(listed(row(), row(id="other", state="scheduled", published=True)))
    assert "satsandeshCalendar.admin.fill" in str(s.ask_edit(EID))
    assert s.editing_id == EID and s.confirm_id == ""
    s.clear_form()
    assert s.ask_edit("other") is None
    assert s.confirm_id == "other" and s.editing_id == "" and "Sankranti" in s.confirm_text
    assert "fill" in str(s.confirm_edit()) and s.editing_id == "other"


def test_publish_stays_off_until_every_recording_has_been_heard():
    s = state()
    s.after_review(reviewed())
    assert s.publish_ready is False
    s.after_heard(reply(id=EID, heard=["te"]))
    assert s.publish_ready is False
    assert [r["heard"] for r in s.review_rows] == [False, True, False]
    s.after_heard(reply(id=EID, heard=["te", "hi"]))
    assert s.publish_ready is True and s.missing_text == ""


def test_a_missing_recording_keeps_publish_off_until_the_separate_tick():
    s = state()
    s.after_review(reviewed(missing=["hi"]))
    s.after_heard(reply(id=EID, heard=["te"]))
    assert s.publish_ready is False and "Hindi" in s.missing_text
    s.set_tick(True)
    assert s.publish_ready is True
    s.after_review(reviewed(missing=["hi"]))  # looked again: the tick must be given again
    assert s.publish_ready is False


def test_heard_answers_for_another_event_are_ignored():
    s = state()
    s.after_review(reviewed())
    s.after_heard(reply(id="other", heard=["te", "hi"]))
    assert s.publish_ready is False


def test_a_reminder_time_already_past_is_said_before_publishing():
    s = state()
    s.after_review(reviewed(will_send=False))
    assert s.send_note == TEXTS["en"]["wont_send"]
    s.after_review(reviewed())
    assert "Wed, 13 Jan, 6:00 pm" in s.send_note


@pytest.mark.parametrize(
    "detail, status, key",
    [
        ("invalid:date", 0, "f_date"),
        ("invalid:title", 0, "f_title"),
        ("invalid:sentence", 0, "f_sentence"),
        ("invalid:when", 0, "f_when"),
        ("network", 0, "f_network"),
        ("not_heard", 0, "f_not_heard"),
        ("needs_tick", 409, "f_missing"),
        ("still_making", 409, "f_still_making"),
        ("The reminder is after the event", 422, "f_due_after"),
        ("", 403, "f_403"),
        ("", 409, "f_changed"),
    ],
)
def test_each_refusal_is_said_in_plain_words(detail, status, key):
    s = state("te")
    s.after_publish(reply(ok=False, status=status, detail=detail))
    assert (s.notice, s.notice_is_error) == (TEXTS["te"][key], True)


def test_saving_opens_the_check_before_publishing():
    s = state()
    script = str(s.after_save(reply(id=EID, date="2027-01-14")))
    assert "admin.review" in script and s.editing_id == "" and s.notice == TEXTS["en"]["n_saved"]


def test_no_token_and_no_audio_ever_reaches_the_server_side_state():
    s = state()
    s.after_list(listed(row()))
    s.after_review(reviewed())
    assert TOKEN not in str(s.dict()) and "blob:" not in str(s.dict())


def test_the_play_and_sign_in_are_done_by_the_browser():
    text = str(page_mod.page())
    assert "/calendar.js" in text and "calendar-config" in text
    assert "window.satsandeshCalendar.admin.hear(" in text
    for ident in ("cal-token", "cal-date", "cal-sentence", "cal-circle", "cal-due-default"):
        assert ident in text
    assert re.search(r"password", text)


# --- words ----------------------------------------------------------------------------------------


def test_every_admin_word_exists_in_three_languages():
    assert tuple(LANGUAGES) == ("en", "te", "hi")
    for lang in ("te", "hi"):
        assert set(TEXTS[lang]) == set(TEXTS["en"])
        for key, value in TEXTS[lang].items():
            assert value.strip() and value != TEXTS["en"][key], (lang, key)
            assert re.findall(r"{\w+}", value) == re.findall(r"{\w+}", TEXTS["en"][key]) or sorted(
                re.findall(r"{\w+}", value)
            ) == sorted(re.findall(r"{\w+}", TEXTS["en"][key])), (lang, key)


def test_looking_again_while_voices_are_made_does_not_cut_off_what_is_playing():
    languages = [lang_row("en", False), lang_row("te"), lang_row("hi", False, None)]
    out = reviewing(("admin.hear", "te"), REVIEW, ("end",), ("admin.heard",), languages=languages)
    assert not any(line.startswith("pause") for line in out["log"])
    assert out["results"][-1]["heard"] == ["te"]


def test_publish_stays_off_while_voices_are_still_being_made():
    s = state()
    making = {**lang_row("hi", False, None), "making": True}
    s.after_review(
        reviewed(missing=["hi"], languages=[lang_row("en", False), lang_row("te"), making])
    )
    s.after_heard(reply(id=EID, heard=["te"]))
    s.set_tick(True)
    assert s.making is True and s.publish_ready is False
