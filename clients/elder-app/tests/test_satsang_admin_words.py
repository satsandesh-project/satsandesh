"""The satsang admin page in three languages, and the speaker picked from a list (Week 10, #47).

1. WORDS: English, Telugu and Hindi carry exactly the same keys and placeholders; every key the page
   asks for exists; no key is dead; Telugu and Hindi are written in their own scripts. What these
   tests cannot say is whether the Telugu and the Hindi are GOOD: both were written by the author of
   this code and no native reader has read them. A test is not a person.
2. THE LANGUAGE CHOICE: remembered in the browser (never beside the token or a key), read back on
   the next visit, and what the failure messages say follows it.
3. THE SPEAKER LIST: the browser script reads the names from `GET /admin/users` (administrators
   only), fills a <select> in the page itself, and hands Python a COUNT; no user id reaches State.
"""

import json
import re
from pathlib import Path

import pytest
from elder_app.pages import satsang_admin as page_mod
from elder_app.pages import satsang_admin_texts as words
from elder_app.pages.satsang_admin import SatsangAdminState, describe_failure
from test_satsang_admin import (
    ADMIN_ID,
    AUTHED,
    SID,
    SPEAKER_ID,
    TOKEN,
    callback_of,
    created_body,
    failed,
    ok,
    run_js,
    script_of,
)

PAGE_SOURCE = Path(page_mod.__file__).read_text(encoding="utf8")
TELUGU = re.compile(r"[\u0C00-\u0C7F]")
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
PLACEHOLDER = re.compile(r"\{(\w+)\}")
OTHER_ID = "22222222-3333-4444-8555-666666666666"
THIRD_ID = "33333333-4444-4555-8666-777777777777"

# ---------------------------------------------------------------------------------------------
# 1. the words
# ---------------------------------------------------------------------------------------------


def test_the_three_languages_have_exactly_the_same_keys():
    assert set(words.TEXTS) == {"en", "te", "hi"}
    assert words.LANGUAGES == ("en", "te", "hi")
    keys = set(words.TEXTS["en"])
    for lang in ("te", "hi"):
        assert set(words.TEXTS[lang]) == keys, (lang, keys ^ set(words.TEXTS[lang]))


def test_every_text_is_filled_in_and_keeps_the_same_placeholders():
    for key, english in words.TEXTS["en"].items():
        for lang in ("en", "te", "hi"):
            text = words.TEXTS[lang][key]
            assert text.strip(), (lang, key)
            assert set(PLACEHOLDER.findall(text)) == set(PLACEHOLDER.findall(english)), (lang, key)


def test_telugu_and_hindi_are_written_in_their_own_scripts():
    for key, text in words.TEXTS["te"].items():
        assert TELUGU.search(text), ("te", key, text)
    for key, text in words.TEXTS["hi"].items():
        assert DEVANAGARI.search(text), ("hi", key, text)


def test_a_translation_is_not_the_english_left_in():
    for lang in ("te", "hi"):
        same = [k for k, v in words.TEXTS[lang].items() if v == words.TEXTS["en"][k]]
        assert not same, (lang, same)


def _keys_the_page_asks_for() -> set[str]:
    """Every key named in a call that fetches words: tr("k"), say("k"), text(lang, "k")."""
    return set(re.findall(r'\b(?:tr|say)\("([a-z0-9_]+)"', PAGE_SOURCE)) | set(
        re.findall(r'\btext\(\s*[\w.]+,\s*"([a-z0-9_]+)"', PAGE_SOURCE)
    )


def test_every_key_the_page_asks_for_exists():
    asked = _keys_the_page_asks_for()
    assert len(asked) > 40, "the page asks for almost no words"
    assert asked <= set(words.TEXTS["en"]), asked - set(words.TEXTS["en"])


def test_no_text_is_dead():
    """Every key is named, quoted, somewhere in the page: nobody has to translate a sentence the
    page no longer shows."""
    dead = {k for k in words.TEXTS["en"] if f'"{k}"' not in PAGE_SOURCE}
    assert not dead, dead


def test_text_falls_back_to_english_for_an_unknown_language():
    assert words.text("xx", "sign_out") == words.TEXTS["en"]["sign_out"]
    assert words.text("te", "confirm_end", title="A") == words.TEXTS["te"]["confirm_end"].format(
        title="A"
    )


def test_the_language_switch_shows_each_language_in_its_own_script():
    assert words.NATIVE_NAMES == {"en": "English", "te": "తెలుగు", "hi": "हिन्दी"}


# ---------------------------------------------------------------------------------------------
# 2. the language choice, and messages that follow it
# ---------------------------------------------------------------------------------------------

FAILURES = [
    ("signin", {"status": 0, "detail": "empty"}),
    ("load", {"status": 0, "detail": "no_token"}),
    ("load", {"status": 0, "detail": "network"}),
    ("schedule", {"status": 0, "detail": "invalid:title"}),
    ("schedule", {"status": 0, "detail": "invalid:speaker"}),
    ("schedule", {"status": 0, "detail": "invalid:speaker_pick"}),
    ("schedule", {"status": 0, "detail": "invalid:when"}),
    ("key", {"status": 0, "detail": "invalid:session"}),
    ("copy", {"status": 0, "detail": "copy_failed"}),
    ("load", {"status": 401, "detail": ""}),
    ("load", {"status": 403, "detail": ""}),
    ("schedule", {"status": 404, "detail": ""}),
    ("schedule", {"status": 422, "detail": "start time is in the past"}),
    ("schedule", {"status": 422, "detail": ""}),
    ("key", {"status": 404, "detail": ""}),
    ("key", {"status": 409, "detail": ""}),
    ("end", {"status": 404, "detail": ""}),
    ("end", {"status": 409, "detail": ""}),
    ("cancel", {"status": 409, "detail": ""}),
    ("load", {"status": 500, "detail": ""}),
]


@pytest.mark.parametrize("op,result", FAILURES)
def test_every_failure_is_said_in_each_language_and_differently(op, result):
    said = {lang: describe_failure(op, result, lang) for lang in ("en", "te", "hi")}
    assert len(set(said.values())) == 3, said
    assert TELUGU.search(said["te"]) and DEVANAGARI.search(said["hi"])


def test_a_failure_with_a_code_names_the_code_in_every_language():
    for lang in ("en", "te", "hi"):
        assert "503" in describe_failure("load", {"status": 503, "detail": ""}, lang)


def test_the_default_language_of_a_failure_is_english_as_before():
    assert describe_failure("load", {"status": 401, "detail": ""}) == describe_failure(
        "load", {"status": 401, "detail": ""}, "en"
    )


def test_the_choice_is_remembered_in_the_browser_under_a_key_of_its_own():
    out = run_js([page_mod.js_set_lang("te")])
    assert out["local"] == {"satsang_admin_lang": "te"}
    assert out["store"] == {}, "nothing is written beside the token"


def test_an_unknown_language_is_not_saved():
    with pytest.raises(ValueError):
        page_mod.js_set_lang("fr")


def test_the_next_visit_reads_the_saved_choice():
    out = run_js([page_mod.js_boot("en")], local={"satsang_admin_lang": "hi"}, storage=dict(AUTHED))
    assert out["results"][0]["data"] == {"signed_in": True, "lang": "hi"}


def test_with_no_choice_saved_the_elder_apps_own_language_is_the_start():
    prefs = json.dumps({"lang": "te", "ui": "te"})
    out = run_js([page_mod.js_boot("en")], local={"sat_prefs": prefs})
    assert out["results"][0]["data"]["lang"] == "te"


@pytest.mark.parametrize(
    "local",
    [{}, {"satsang_admin_lang": "xx"}, {"sat_prefs": "not json"}, {"sat_prefs": '{"lang":"ta"}'}],
)
def test_anything_else_starts_in_english(local):
    out = run_js([page_mod.js_boot("en")], local=local)
    assert out["results"][0]["data"]["lang"] == "en"


def test_the_saved_choice_never_holds_the_token_or_a_key():
    out = run_js(
        [page_mod.js_set_lang("hi")], storage=dict(AUTHED), local={"satsang_admin_lang": "te"}
    )
    assert TOKEN not in json.dumps(out["local"])


def test_localstorage_is_used_for_the_language_and_for_nothing_else():
    """The token stays in sessionStorage and a stream key is never stored: only the two scripts that
    deal in the language touch localStorage."""
    scripts = {
        "sign_in": page_mod.js_sign_in(),
        "sign_out": page_mod.js_sign_out(),
        "load": page_mod.js_load(),
        "schedule": page_mod.js_schedule(),
        "key": page_mod.js_get_key(SID),
        "act": page_mod.js_act(SID, "end"),
        "toggle": page_mod.js_toggle_secret(),
        "hide": page_mod.js_hide_secret(),
        "copy": page_mod.js_copy_secret(),
        "speakers": page_mod.js_load_speakers(),
    }
    for name, js in scripts.items():
        assert "localStorage" not in js.replace("localStorage.getItem", "").replace("//", ""), name
    assert "localStorage.setItem" not in page_mod.js_boot()
    assert "sessionStorage" not in page_mod.js_set_lang("te")


def test_choosing_a_language_changes_the_screen_saves_it_and_clears_an_old_notice():
    state = SatsangAdminState()
    state.lang = "en"
    state.notice, state.notice_is_error = "Scheduled", False
    event = state.set_lang("te")
    assert state.lang == "te" and state.notice == ""
    assert "satsang_admin_lang" in script_of(event)


def test_an_unknown_language_choice_is_ignored():
    state = SatsangAdminState()
    assert state.set_lang("fr") is None and state.lang == "en"


def test_boot_takes_the_language_the_browser_remembered():
    state = SatsangAdminState()
    state.after_boot(ok({"signed_in": False, "lang": "hi"}))
    assert state.lang == "hi"
    state.after_boot(ok({"signed_in": False, "lang": "klingon"}))
    assert state.lang == "hi", "a value that is not one of ours changes nothing"


def test_messages_the_state_makes_follow_the_language_in_use():
    state = SatsangAdminState()
    state.lang = "te"
    state.after_schedule(ok({"id": SID, "title": "Guru Purnima"}, 201))
    assert "Guru Purnima" in state.notice and TELUGU.search(state.notice)
    assert not state.notice.startswith("Scheduled")
    state.lang = "hi"
    state.after_copy(ok())
    assert DEVANAGARI.search(state.notice)
    state.lang = "te"
    state.after_copy(failed(0, "copy_failed"))
    assert TELUGU.search(state.notice) and state.notice_is_error


def test_the_end_and_cancel_messages_follow_the_language_too():
    state = SatsangAdminState()
    state.lang = "hi"
    state.acting = "end"
    state.after_action(ok({"id": SID}))
    assert state.notice == words.TEXTS["hi"]["n_ended"]
    state.acting = "cancel"
    state.after_action(ok({"id": SID}))
    assert state.notice == words.TEXTS["hi"]["n_cancelled"]


def test_the_dates_in_the_list_are_formatted_for_the_chosen_language():
    out = run_js(
        [page_mod.js_load("te")],
        storage=dict(AUTHED),
        fetches=[
            {
                "status": 200,
                "body": {
                    "items": [
                        {
                            "id": SID,
                            "title": "T",
                            "speaker_name": "S",
                            "status": "scheduled",
                            "scheduled_start_at": "2026-10-14T13:00:00Z",
                        }
                    ]
                },
            }
        ],
    )
    when = out["results"][0]["data"][0]["when"]
    assert TELUGU.search(when), when


def test_the_secret_panel_words_come_from_the_chosen_language():
    out = run_js(
        [page_mod.js_schedule("hi"), {"fire_timers": True}],
        dom={
            "satsang-title": {"value": "T"},
            "satsang-speaker": {"value": SPEAKER_ID},
            "satsang-when": {"value": "2099-10-14T18:30"},
            "satsang-secret-url": {"dataset": {}, "textContent": ""},
            "satsang-secret-show": {"style": {}},
            "satsang-secret-hide": {"style": {}},
        },
        storage=dict(AUTHED),
        fetches=[{"status": 201, "body": created_body()}],
    )
    assert out["dom"]["satsang-secret-url"]["textContent"] == words.TEXTS["hi"]["hidden_msg"]


def test_the_show_and_hide_labels_are_in_the_page_so_the_language_can_change_them():
    """The toggle only swaps which of two labels is visible; it never writes words itself."""
    dom = {
        "satsang-secret-url": {"dataset": {"value": "rtmp://x?key=K", "shown": "0"}},
        "satsang-secret-show": {"style": {"display": ""}},
        "satsang-secret-hide": {"style": {"display": "none"}},
    }
    out = run_js([page_mod.js_toggle_secret()], dom=dom)
    assert out["dom"]["satsang-secret-show"]["style"]["display"] == "none"
    assert out["dom"]["satsang-secret-hide"]["style"]["display"] == "inline"
    back = run_js([page_mod.js_toggle_secret(), page_mod.js_toggle_secret()], dom=dom)
    assert back["dom"]["satsang-secret-show"]["style"]["display"] == "inline"
    assert back["dom"]["satsang-secret-hide"]["style"]["display"] == "none"


# ---------------------------------------------------------------------------------------------
# 3. the speaker, picked from a list
# ---------------------------------------------------------------------------------------------


def people(*rows):
    return [
        {
            "id": i,
            "name": n,
            "preferred_language": "te",
            "role": "member",
            "created_at": "2026-01-01T00:00:00Z",
            "contract_version": "0.11.0",
        }
        for i, n in rows
    ]


PICK = {"satsang-speaker-pick": {"select": True, "dataset": {}, "value": ""}}


def test_the_names_are_read_from_the_admin_user_list_with_the_signed_token():
    body = {"items": people((SPEAKER_ID, "Swami Ananda")), "next_cursor": None}
    out = run_js(
        [page_mod.js_load_speakers()],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": 200, "body": body}],
    )
    call = out["calls"][0]
    assert call["method"] == "GET" and call["url"].endswith("/admin/users?limit=200")
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert out["results"][0] == {"ok": True, "status": 200, "detail": "", "data": {"count": 1}}


def test_the_select_holds_a_prompt_then_the_names_in_order_with_the_id_only_as_the_value():
    body = {
        "items": people((OTHER_ID, "Zara"), (SPEAKER_ID, "Anand"), (THIRD_ID, "Meera")),
        "next_cursor": None,
    }
    out = run_js(
        [page_mod.js_load_speakers("en")],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": 200, "body": body}],
    )
    select = out["dom"]["satsang-speaker-pick"]
    assert [c["textContent"] for c in select["children"][1:]] == ["Anand", "Meera", "Zara"]
    assert select["children"][0]["value"] == "" and select["children"][0]["textContent"]
    assert [c["value"] for c in select["children"][1:]] == [SPEAKER_ID, THIRD_ID, OTHER_ID]
    assert select["dataset"]["ready"] == "1"


def test_nothing_but_a_name_is_shown_for_a_person():
    body = {"items": people((SPEAKER_ID, "Anand")), "next_cursor": None}
    out = run_js(
        [page_mod.js_load_speakers()],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": 200, "body": body}],
    )
    shown = json.dumps(out["dom"]["satsang-speaker-pick"]["children"][1]["textContent"])
    assert SPEAKER_ID not in shown and "member" not in shown and "2026" not in shown


def test_two_people_with_one_name_can_be_told_apart():
    body = {
        "items": people((SPEAKER_ID, "Ravi"), (OTHER_ID, "Ravi"), (THIRD_ID, "Ravi")),
        "next_cursor": None,
    }
    out = run_js(
        [page_mod.js_load_speakers()],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": 200, "body": body}],
    )
    shown = [c["textContent"] for c in out["dom"]["satsang-speaker-pick"]["children"][1:]]
    assert shown == ["Ravi", "Ravi (2)", "Ravi (3)"]


def test_every_page_of_people_is_read_but_not_for_ever():
    first = {"items": people((SPEAKER_ID, "Anand")), "next_cursor": "c1"}
    second = {"items": people((OTHER_ID, "Zara")), "next_cursor": None}
    out = run_js(
        [page_mod.js_load_speakers()],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": 200, "body": first}, {"status": 200, "body": second}],
    )
    assert out["results"][0]["data"] == {"count": 2}
    assert out["calls"][1]["url"].endswith("/admin/users?limit=200&cursor=c1")
    endless = [
        {"status": 200, "body": {"items": people((SPEAKER_ID, "A")), "next_cursor": f"c{i}"}}
        for i in range(30)
    ]
    out = run_js([page_mod.js_load_speakers()], dom=PICK, storage=dict(AUTHED), fetches=endless)
    assert len(out["calls"]) == 10 and out["results"][0]["ok"] is True


def test_the_script_hands_python_a_count_and_no_id():
    body = {"items": people((SPEAKER_ID, "Anand"), (ADMIN_ID, "Admin")), "next_cursor": None}
    out = run_js(
        [page_mod.js_load_speakers()],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": 200, "body": body}],
    )
    returned = json.dumps(out["results"])
    assert SPEAKER_ID not in returned and ADMIN_ID not in returned and "Anand" not in returned


@pytest.mark.parametrize("status", [401, 403, 500])
def test_a_refused_or_failed_list_leaves_the_select_unready(status):
    out = run_js(
        [page_mod.js_load_speakers()],
        dom=PICK,
        storage=dict(AUTHED),
        fetches=[{"status": status, "body": {"detail": "Insufficient role"}}],
    )
    assert out["results"][0]["ok"] is False and out["results"][0]["status"] == status
    assert out["dom"]["satsang-speaker-pick"]["dataset"].get("ready") != "1"


def test_a_network_failure_leaves_the_select_unready():
    out = run_js(
        [page_mod.js_load_speakers()], dom=PICK, storage=dict(AUTHED), fetches=[{"throw": True}]
    )
    assert out["results"][0]["ok"] is False
    assert out["dom"]["satsang-speaker-pick"]["dataset"].get("ready") != "1"


def test_without_the_select_in_the_page_nothing_is_fetched():
    out = run_js([page_mod.js_load_speakers()], storage=dict(AUTHED))
    assert out["calls"] == [] and out["results"][0]["ok"] is False


def schedule_dom(picked="", ready=True, typed=""):
    return {
        "satsang-title": {"value": "Thursday discourse"},
        "satsang-speaker": {"value": typed},
        "satsang-speaker-pick": {
            "select": True,
            "value": picked,
            "dataset": {"ready": "1"} if ready else {},
        },
        "satsang-when": {"value": "2099-10-14T18:30"},
        "satsang-secret-url": {"dataset": {}, "textContent": ""},
        "satsang-secret-show": {"style": {}},
        "satsang-secret-hide": {"style": {}},
    }


def test_scheduling_sends_the_id_behind_the_chosen_name():
    out = run_js(
        [page_mod.js_schedule()],
        dom=schedule_dom(picked=SPEAKER_ID),
        storage=dict(AUTHED),
        fetches=[{"status": 201, "body": created_body()}],
    )
    assert out["calls"][0]["body"]["speaker_user_id"] == SPEAKER_ID
    assert out["results"][0]["ok"] is True
    assert out["dom"]["satsang-speaker-pick"]["value"] == "", "cleared for the next one"


def test_nothing_chosen_from_a_ready_list_is_refused_before_any_request():
    out = run_js([page_mod.js_schedule()], dom=schedule_dom(picked=""), storage=dict(AUTHED))
    assert out["calls"] == []
    assert out["results"][0]["detail"] == "invalid:speaker_pick"


def test_without_a_list_the_typed_id_still_works_as_before():
    out = run_js(
        [page_mod.js_schedule()],
        dom=schedule_dom(ready=False, typed=SPEAKER_ID),
        storage=dict(AUTHED),
        fetches=[{"status": 201, "body": created_body()}],
    )
    assert out["calls"][0]["body"]["speaker_user_id"] == SPEAKER_ID
    bad = run_js(
        [page_mod.js_schedule()],
        dom=schedule_dom(ready=False, typed="not-an-id"),
        storage=dict(AUTHED),
    )
    assert bad["results"][0]["detail"] == "invalid:speaker" and bad["calls"] == []


def test_a_typed_id_is_ignored_while_a_list_is_ready():
    out = run_js(
        [page_mod.js_schedule()],
        dom=schedule_dom(picked="", typed=SPEAKER_ID),
        storage=dict(AUTHED),
    )
    assert out["results"][0]["detail"] == "invalid:speaker_pick"


def test_the_state_holds_no_names_and_no_ids_for_the_list_only_how_it_went():
    state = SatsangAdminState()
    assert state.speaker_mode == "pick"
    state.after_speakers(ok({"count": 3}))
    assert state.speaker_mode == "pick" and state.speaker_note == ""
    state.after_speakers(failed(403, "Insufficient role"))
    assert state.speaker_mode == "type"
    assert state.speaker_note == words.TEXTS["en"]["speaker_note_forbidden"]
    state.after_speakers(failed(0, "network"))
    assert state.speaker_mode == "type"
    assert state.speaker_note == words.TEXTS["en"]["speaker_note_failed"]
    state.lang = "te"
    state.after_speakers(failed(403))
    assert TELUGU.search(state.speaker_note)
    state.after_speakers(ok({"count": 2}))
    assert state.speaker_mode == "pick" and state.speaker_note == ""


def test_an_empty_list_of_people_falls_back_to_typing():
    state = SatsangAdminState()
    state.after_speakers(ok({"count": 0}))
    assert state.speaker_mode == "type"


def test_the_select_starts_the_list_when_it_appears_and_signing_out_forgets_the_mode():
    event = SatsangAdminState().load_speakers()
    assert "/admin/users" in script_of(event)
    assert "after_speakers" in callback_of(event)
    state = SatsangAdminState()
    state.speaker_mode, state.speaker_note = "type", "x"
    state.sign_out()
    assert state.speaker_mode == "pick" and state.speaker_note == ""
