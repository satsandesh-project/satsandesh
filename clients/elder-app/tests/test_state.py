"""Tests for elder_app.elder_app -- the Week 5 accessibility pass (PR #45):
quiet-hours settings and the tap-and-hold-to-hear-it audio labels; and
Week 6's voice capture (record, upload, send).

Reflex blocks direct State instantiation outside its own runtime unless
`PYTEST_CURRENT_TEST` is set (`reflex.state.is_testing_env`) -- true
under plain `pytest`, so no harness/fixture is needed to construct one
here.

The double-fire / keyboard-access regression
---------------------------------------------
Two rounds of review on PR #45, on the same five buttons:

1. A plain `on_click` alongside `on_mouse_down`/`up` double-fired the
   real action even on a long hold -- a mouseup on the same element
   always fires a click in the browser regardless of press duration, so
   holding "Send" to preview it also actually sent the message.
2. The fix for #1 removed `on_click` and routed the real action through
   `on_mouse_up` instead -- which broke keyboard activation, since
   pressing Enter/Space on a focused button fires a native click with no
   mousedown/mouseup at all.

The actual fix keeps `on_click` as the one real action (mouse and
keyboard both), and suppresses only the specific click that follows a
completed mouse hold, at the DOM level, via a capture-phase listener
installed by `AUDIO_LABEL_HOLD_START_JS_TEMPLATE`. That JS-level
click-guard isn't practical to unit test headless (no DOM here) --
`test_all_five_hold_buttons_keep_their_on_click` below is the
Python-side regression coverage available: a plain structural check that
every button carrying the hold affordance still has its own `on_click`
wired, so a future edit can't silently drop it again the way review
round 1 did.
"""

from elder_app.elder_app import (
    CHAT_CONNECT_JS_TEMPLATE,
    CHAT_SEND_JS,
    COPY_ID_JS_TEMPLATE,
    LANGUAGE_NATIVE,
    RECEIVER_TEXT_KEYS,
    SAVE_PREFS_JS_TEMPLATE,
    SAVE_SETTINGS_JS_TEMPLATE,
    STATUS_TEXT_KEYS,
    SYNC_PREFS_JS_TEMPLATE,
    TEXTS,
    TOUCH_HOLD_SHIM_JS,
    UPLOAD_AND_SEND_VOICE_JS_TEMPLATE,
    State,
    add_person_button,
    bottom_tabs,
    chat_screen,
    join_screen,
    language_screen,
    mic_button,
    settings_card,
    ui_language_for,
)


def _fresh_state() -> State:
    return State()


def _has_event_trigger(component, name: str) -> bool:
    return name in component.event_triggers


def _on_mouse_down_handler_name(component) -> str | None:
    chain = component.event_triggers.get("on_mouse_down")
    if chain is None or not chain.events:
        return None
    return chain.events[0].handler.fn.__name__


def test_all_five_hold_buttons_keep_their_on_click():
    # add_person_button() and settings_card() are each a single button
    # carrying the hold affordance (settings_card grew a language picker
    # and a TTS toggle in Week 7, but only its original Save button wires
    # on_mouse_down=start_audio_label_hold -- the new buttons don't touch
    # this affordance at all). bottom_tabs() and chat_screen() contain
    # more than one -- walk their children to find the ones that carry
    # the audio-label hold affordance specifically (on_mouse_down wired
    # to start_audio_label_hold, not mic_button's own
    # on_mouse_down=start_recording, which legitimately has no on_click
    # -- it's a press-and-hold record control, not a tap action), and
    # assert each still has on_click too.
    def hold_buttons(component):
        found = []
        if _on_mouse_down_handler_name(component) == "start_audio_label_hold":
            found.append(component)
        for child in getattr(component, "children", []):
            found.extend(hold_buttons(child))
        return found

    candidates = (
        hold_buttons(add_person_button())
        + hold_buttons(settings_card())
        + hold_buttons(bottom_tabs())
        + hold_buttons(chat_screen())
    )

    assert len(candidates) == 5, f"expected 5 hold-affordance buttons, found {len(candidates)}"
    for component in candidates:
        assert _has_event_trigger(component, "on_click"), (
            f"{component} carries the tap-and-hold affordance (on_mouse_down) "
            "but lost its on_click -- this is exactly the keyboard-access "
            "regression from PR #45's review round 2."
        )


def test_on_settings_loaded_parses_hh_mm_ss_into_hh_mm():
    state = _fresh_state()

    state.on_settings_loaded('{"quiet_hours_start": "21:30:00", "quiet_hours_end": "06:00:00"}')

    assert state.quiet_hours_start_input == "21:30"
    assert state.quiet_hours_end_input == "06:00"


def test_on_settings_loaded_null_values_clear_the_inputs():
    state = _fresh_state()
    state.quiet_hours_start_input = "21:30"
    state.quiet_hours_end_input = "06:00"

    state.on_settings_loaded('{"quiet_hours_start": null, "quiet_hours_end": null}')

    assert state.quiet_hours_start_input == ""
    assert state.quiet_hours_end_input == ""


def test_on_settings_loaded_empty_result_leaves_inputs_untouched():
    # LOAD_SETTINGS_JS_TEMPLATE returns "" on a fetch failure or a
    # not-yet-built endpoint -- must fail soft, not clear or crash.
    state = _fresh_state()
    state.quiet_hours_start_input = "21:30"

    state.on_settings_loaded("")

    assert state.quiet_hours_start_input == "21:30"


def test_on_settings_loaded_malformed_json_leaves_inputs_untouched():
    state = _fresh_state()
    state.quiet_hours_start_input = "21:30"

    state.on_settings_loaded("not json")

    assert state.quiet_hours_start_input == "21:30"


# -- Week 7: preferred content language + TTS on/off ------------------------


def test_on_settings_loaded_parses_preferred_language_and_tts_on():
    state = _fresh_state()

    state.on_settings_loaded('{"preferred_language": "hi", "tts_on": false}')

    assert state.preferred_language_input == "hi"
    assert state.tts_on_input is False


def test_on_settings_loaded_without_these_fields_leaves_the_join_time_default():
    # An older/not-yet-updated /me/settings response (or the endpoint not
    # existing at all yet) must not silently reset what was picked at
    # onboarding -- only overwrite when the server actually sent a value.
    state = _fresh_state()
    state.preferred_language_input = "te"
    state.tts_on_input = False

    state.on_settings_loaded('{"quiet_hours_start": null, "quiet_hours_end": null}')

    assert state.preferred_language_input == "te"
    assert state.tts_on_input is False


def test_set_preferred_language_input_updates_and_clears_saved_flag():
    state = _fresh_state()
    state.settings_saved = True

    state.set_preferred_language_input("hi")

    assert state.preferred_language_input == "hi"
    assert state.settings_saved is False


def test_set_tts_on_input_updates_and_clears_saved_flag():
    state = _fresh_state()
    state.tts_on_input = True
    state.settings_saved = True

    state.set_tts_on_input(False)

    assert state.tts_on_input is False
    assert state.settings_saved is False


def test_save_settings_resets_saved_and_error_flags_and_returns_an_event():
    state = _fresh_state()
    state.settings_saved = True
    state.settings_error = True

    event = state.save_settings()

    assert state.settings_saved is False
    assert state.settings_error is False
    assert event is not None


def test_join_circle_includes_a_settings_save_so_the_picked_language_persists():
    state = _fresh_state()
    state.display_name_input = "Test Elder"
    state.preferred_language_input = "hi"

    events = state.join_circle()

    assert events is not None
    assert len(events) == 4  # save name, connect_chat, check_consent, save_settings
    assert state.joined is True
    assert state.my_display_name == "Test Elder"


# -- Week 6: voice capture send/upload state -------------------------------
#
# The actual upload (POST /media) and the retry-once-then-surface logic
# live entirely in UPLOAD_AND_SEND_VOICE_JS_TEMPLATE -- not practical to
# unit test headless, same reasoning as the audio-label click-guard above.
# What's tested here is the Python-side state machine around it: does
# starting a send show the right "uploading" state, and does the result
# callback land on the right outcome for "ok" vs any failure.


def test_send_voice_recording_marks_uploading_and_returns_an_event():
    state = _fresh_state()
    state.voice_send_status = ""

    event = state.send_voice_recording()

    assert state.voice_send_status == "uploading"
    assert event is not None


def test_on_voice_send_result_ok_clears_the_recording():
    state = _fresh_state()
    state.voice_send_status = "uploading"
    state.last_recording_data_url = "data:audio/webm;base64,abc123"

    state.on_voice_send_result("ok")

    assert state.voice_send_status == ""
    assert state.last_recording_data_url == ""


def test_on_voice_send_result_failure_keeps_the_recording_for_retry():
    state = _fresh_state()
    state.voice_send_status = "uploading"
    state.last_recording_data_url = "data:audio/webm;base64,abc123"

    state.on_voice_send_result("error:upload_failed")

    assert state.voice_send_status == "failed"
    # The recording itself must survive a failure -- discarding it here
    # would mean a dropped connection costs the elder their whole
    # recording, not just the upload attempt.
    assert state.last_recording_data_url == "data:audio/webm;base64,abc123"


def test_discard_recording_resets_both_the_url_and_the_send_status():
    state = _fresh_state()
    state.last_recording_data_url = "data:audio/webm;base64,abc123"
    state.voice_send_status = "failed"

    state.discard_recording()

    assert state.last_recording_data_url == ""
    assert state.voice_send_status == ""


def test_typed_messages_declare_their_language_and_resends_keep_it():
    # The pipeline translates from source_lang and otherwise falls back to the author's
    # stored language (Telugu for everyone today), so a Hindi message would be treated
    # as Telugu. These pieces must all stay wired: the detector, the send, the resend.
    assert "window.__satDetectLang = function" in CHAT_CONNECT_JS_TEMPLATE
    assert "0x0C00" in CHAT_CONNECT_JS_TEMPLATE and "0x0900" in CHAT_CONNECT_JS_TEMPLATE
    assert "source_lang: sourceLang" in CHAT_SEND_JS
    assert "source_lang: msg.source_lang" in CHAT_CONNECT_JS_TEMPLATE


def test_receiver_text_exists_in_both_ui_languages():
    # The chat JS is built once outside Reflex and is handed both languages; a key
    # missing from one of them would be a KeyError when the connection is set up.
    for lang in ("en", "te", "hi"):
        for key in RECEIVER_TEXT_KEYS:
            assert TEXTS[lang].get(key), f"{key} missing or empty in {lang}"


def test_on_prefs_loaded_restores_saved_choices():
    state = _fresh_state()

    state.on_prefs_loaded('{"lang": "hi", "tts": false, "autoplay": true}')

    assert state.preferred_language_input == "hi"
    assert state.tts_on_input is False
    assert state.autoplay_input is True


def test_on_prefs_loaded_ignores_missing_or_corrupt_data():
    state = _fresh_state()

    state.on_prefs_loaded("")
    state.on_prefs_loaded("not json")
    state.on_prefs_loaded('{"lang": "xx", "tts": "yes", "autoplay": 1}')

    # An unknown language and non-boolean flags must not overwrite the defaults.
    assert state.preferred_language_input == "en"
    assert state.tts_on_input is True
    assert state.autoplay_input is False


def test_autoplay_is_off_by_default_and_the_setter_changes_it():
    state = _fresh_state()
    assert state.autoplay_input is False

    state.set_autoplay_input(True)

    assert state.autoplay_input is True


def test_chat_js_draws_translated_and_original_views():
    # The chat JS is a browser-side string, not unit-testable headless; this guards the
    # parts a refactor could silently drop.
    from elder_app.elder_app import CHAT_CONNECT_JS_TEMPLATE

    assert "buildMessageBody" in CHAT_CONNECT_JS_TEMPLATE
    # The audio is fetched WITH the login token (see fetchAudioBlob, called by loadAudioUrl).
    assert "Authorization" in CHAT_CONNECT_JS_TEMPLATE.split("function fetchAudioBlob")[1][:400]
    assert "fetchAudioBlob(id)" in CHAT_CONNECT_JS_TEMPLATE.split("function loadAudioUrl")[1][:900]
    assert "renderings: data.renderings" in CHAT_CONNECT_JS_TEMPLATE
    assert "renderings: m.renderings" in CHAT_CONNECT_JS_TEMPLATE


def _hold_marker(component) -> str | None:
    return dict(component.custom_attrs or {}).get("data-sat-hold")


def _components_with_hold_marker(component) -> list:
    found = [component] if _hold_marker(component) else []
    for child in getattr(component, "children", []):
        found.extend(_components_with_hold_marker(child))
    return found


def test_touch_hold_markers_cover_every_hold_button_and_the_mic():
    # Reflex has no touch triggers, so TOUCH_HOLD_SHIM_JS finds its targets by the
    # data-sat-hold attribute. A hold button without it silently stays mouse-only
    # (it works on a laptop, so nobody notices) -- the exact gap this guards.
    marked = (
        _components_with_hold_marker(add_person_button())
        + _components_with_hold_marker(settings_card())
        + _components_with_hold_marker(bottom_tabs())
        + _components_with_hold_marker(chat_screen())
    )
    assert [_hold_marker(c) for c in marked].count("label") == 5
    assert _hold_marker(mic_button().children[0]) == "press"


def test_touch_shim_is_installed_on_bootstrap_and_covers_both_modes():
    assert "touchstart" in TOUCH_HOLD_SHIM_JS and "touchend" in TOUCH_HOLD_SHIM_JS
    assert "touchcancel" in TOUCH_HOLD_SHIM_JS
    assert 'satHold === "press"' in TOUCH_HOLD_SHIM_JS
    events = State().bootstrap()
    assert len(events) == 2


def test_upload_js_reports_progress_and_retries_three_times():
    # The template goes through Python %-formatting, so a stray literal % in the JS
    # would raise here (and in the browser it would never load).
    js = UPLOAD_AND_SEND_VOICE_JS_TEMPLATE % {"gateway_url": '"http://example.test"'}
    assert "XMLHttpRequest" in js and "xhr.upload.onprogress" in js
    assert "sat-upload-fill" in js and "attempt < 3" in js


def test_status_words_exist_in_both_languages_and_cover_held_and_blocked():
    # The chat JS draws a message's status from these (both languages, picked by the UI
    # language). A held or blocked message used to fall through to "Sending... (tap to
    # cancel)", with a tap that the gateway refuses.
    assert "status_held" in STATUS_TEXT_KEYS and "status_blocked" in STATUS_TEXT_KEYS
    for lang in ("en", "te", "hi"):
        for key in STATUS_TEXT_KEYS:
            assert TEXTS[lang].get(key), f"{key} missing or empty in {lang}"


def test_chat_js_labels_held_and_blocked_in_the_ui_language():
    assert 'statusWord("status_held")' in CHAT_CONNECT_JS_TEMPLATE
    assert 'statusWord("status_blocked")' in CHAT_CONNECT_JS_TEMPLATE
    assert "STATUS_TEXT[ui]" in CHAT_CONNECT_JS_TEMPLATE


def test_changing_language_or_speech_saves_straight_away():
    # The gateway's value wins on load, so a pick that only ever reached localStorage
    # would be undone on the next visit. Each setter must sync the JS AND save.
    state = _fresh_state()

    language_events = state.set_preferred_language_input("hi")
    speech_events = state.set_tts_on_input(False)

    assert state.preferred_language_input == "hi" and state.tts_on_input is False
    assert len(language_events) == 2
    assert len(speech_events) == 2


def test_settings_writes_carry_the_timezone_and_format_cleanly():
    # Quiet hours are only enforced for a user with a timezone. Both templates go through
    # Python %-formatting, so a stray literal % would raise here.
    save = SAVE_SETTINGS_JS_TEMPLATE % {
        "gateway_url": '"http://example.test"',
        "start": '"21:30"',
        "end": '"06:00"',
        "preferred_language": '"hi"',
        "tts_on": "true",
    }
    prefs = SAVE_PREFS_JS_TEMPLATE % {
        "gateway_url": '"http://example.test"',
        "fields": '{"preferred_language": "hi"}',
    }
    for js in (save, prefs):
        assert "resolvedOptions().timeZone" in js and "body.timezone = zone" in js
    # the quick save must not carry a half-typed quiet-hours time
    assert "quiet_hours" not in prefs


def test_a_rejected_timezone_does_not_lose_the_save():
    # An unknown timezone name is a 422 for the WHOLE request; without a retry the language or
    # speech change the elder just made would be lost with it. Both saves retry once without it.
    for template in (SAVE_SETTINGS_JS_TEMPLATE, SAVE_PREFS_JS_TEMPLATE):
        assert "resp.status === 422 && body.timezone" in template
        assert "delete body.timezone" in template


def test_a_quick_save_sends_only_the_field_that_changed():
    # Sending both fields from current state let two quick taps arriving out of order store the
    # older value of the other one. Each setter must name just its own field.
    import inspect

    language_source = inspect.getsource(State.set_preferred_language_input.fn)
    speech_source = inspect.getsource(State.set_tts_on_input.fn)
    assert '_save_prefs("preferred_language")' in language_source
    assert '_save_prefs("tts_on")' in speech_source


def test_copy_falls_back_when_the_clipboard_api_is_missing():
    # navigator.clipboard exists only on HTTPS or localhost. On plain HTTP (staging today) the old
    # code threw, was caught, and the Copy button silently did nothing. The fallback must stay.
    js = COPY_ID_JS_TEMPLATE % {"my_id": '"abc"'}
    assert "navigator.clipboard && window.isSecureContext" in js
    assert 'document.execCommand("copy")' in js


def test_a_failed_copy_is_visible_not_silent():
    state = _fresh_state()
    state.on_id_copied("error")
    state.on_circle_id_copied("error")
    assert state.copied_id is False and state.copy_id_failed is True
    assert state.copied_circle_id is False and state.copy_circle_id_failed is True

    state.on_id_copied("ok")
    state.on_circle_id_copied("ok")
    assert state.copied_id is True and state.copy_id_failed is False
    assert state.copied_circle_id is True and state.copy_circle_id_failed is False
    for lang in ("en", "te", "hi"):
        assert TEXTS[lang].get("copy_failed")


def test_a_pending_message_past_its_undo_window_is_processing_not_sent():
    # The app used to flip "Sending..." to "Sent" with its own timer 31 s after sending. With the
    # pipeline on, delivery waits for transcription, translation and moderation (6 to 60 s for one
    # Telugu note, measured), and a message can be held, so "Sent" was untrue. It must ask the
    # server, say "Processing..." meanwhile, and stop offering a cancel it no longer honours.
    assert "pollMessageStatus" in CHAT_CONNECT_JS_TEMPLATE
    assert 'statusWord("status_processing")' in CHAT_CONNECT_JS_TEMPLATE
    assert "pastUndoWindow(msg)" in CHAT_CONNECT_JS_TEMPLATE
    assert (
        'upsertMessage(contactId, { id: messageId, status: "sent" })'
        not in CHAT_CONNECT_JS_TEMPLATE
    )
    assert "status_processing" in STATUS_TEXT_KEYS
    for lang in ("en", "te", "hi"):
        assert TEXTS[lang].get("status_processing")


def test_the_status_poll_slows_down_but_never_gives_up():
    # It used to stop after 5 minutes, leaving "Processing..." on screen until a reload even after
    # the server had ruled on a message a person was holding.
    assert "POLL_SLOW_EVERY_MS" in CHAT_CONNECT_JS_TEMPLATE
    assert "POLL_FOR_MS" not in CHAT_CONNECT_JS_TEMPLATE
    assert "quick ? POLL_EVERY_MS : POLL_SLOW_EVERY_MS" in CHAT_CONNECT_JS_TEMPLATE


# --- the one-time language choice ----------------------------------------------------------------


def test_choosing_a_language_needs_a_confirm_and_then_it_is_fixed():
    state = _fresh_state()
    assert state.lang_locked is False

    state.pick_language("hi")
    assert state.pending_language == "hi"
    assert state.lang_locked is False  # a tap only selects: a wrong tap must not be permanent

    state.cancel_pick_language()
    assert state.pending_language == "" and state.lang_locked is False

    state.pick_language("te")
    state.confirm_language()
    assert state.lang_locked is True
    assert state.preferred_language_input == "te"
    assert state.language == "te"  # someone who chose Telugu carries on in Telugu

    # Fixed: nothing the app offers changes it afterwards.
    state.pick_language("hi")
    assert state.pending_language == ""
    assert state.confirm_language() is None
    assert state.preferred_language_input == "te"


def test_confirming_with_nothing_picked_does_nothing():
    state = _fresh_state()
    assert state.confirm_language() is None
    assert state.lang_locked is False
    state.pick_language("fr")  # not one of the pipeline's languages
    assert state.pending_language == ""


def test_the_app_follows_the_language_chosen_and_english_has_no_switch():
    for code, expected in (("te", "te"), ("hi", "hi"), ("en", "en")):
        state = _fresh_state()
        state.pick_language(code)
        state.confirm_language()
        assert state.preferred_language_input == code
        assert state.language == expected  # their own language, or English for an English chooser
        assert state.show_language_switch is (code != "en")


def test_the_switch_goes_between_english_and_the_chosen_language_only():
    for code in ("te", "hi"):
        state = _fresh_state()
        state.pick_language(code)
        state.confirm_language()
        assert state.language == code
        state.toggle_language()
        assert state.language == "en"
        # In English the button offers the language they chose, not always Telugu.
        assert state.t["lang_switch_label"] == {"te": "తెలుగు", "hi": "हिन्दी"}[code]
        assert state.t["lang_aria"] == "Switch to " + {"te": "Telugu", "hi": "Hindi"}[code]
        state.toggle_language()
        assert state.language == code
        assert state.t["lang_switch_label"] == "English"

    english = _fresh_state()
    english.pick_language("en")
    english.confirm_language()
    english.toggle_language()  # nothing to switch to: it stays English
    assert english.language == "en"
    assert english.show_language_switch is False


def test_the_switch_is_hidden_until_a_language_is_chosen():
    assert _fresh_state().show_language_switch is False


def test_ui_language_for_keeps_a_valid_saved_switch_and_otherwise_the_chosen_language():
    assert ui_language_for("hi") == "hi"
    assert ui_language_for("hi", "en") == "en"  # they switched to English last time
    assert ui_language_for("hi", "te") == "hi"  # Telugu is not a choice for a Hindi chooser
    assert ui_language_for("te", "hi") == "te"
    assert ui_language_for("te", None) == "te"
    assert ui_language_for("en", "te") == "en"  # an English chooser is always English
    assert ui_language_for("fr") == "en"


def test_every_ui_language_has_exactly_the_same_words():
    english = set(TEXTS["en"])
    for lang in ("te", "hi"):
        assert set(TEXTS[lang]) == english, (lang, set(TEXTS[lang]) ^ english)
        assert all(TEXTS[lang][key].strip() for key in english), lang
    # Devanagari really is Devanagari, not Latin letters left in place.
    import re

    letters = re.compile("[ऀ-ॿ]")
    english_words = {"lang_switch_label", "lang_option_en"}
    for key in set(TEXTS["en"]) - english_words:
        if key in ("app_name",):
            continue
        assert letters.search(TEXTS["hi"][key]), key


def test_a_saved_lock_is_read_back_and_the_server_cannot_move_it():
    state = _fresh_state()
    state.on_prefs_loaded('{"lang": "hi", "tts": true, "autoplay": false, "locked": true}')
    assert state.lang_locked is True and state.prefs_loaded is True
    assert state.preferred_language_input == "hi"

    # The gateway still says Telugu (an earlier save never arrived): the choice stands.
    state.on_settings_loaded('{"preferred_language": "te", "tts_on": true}')
    assert state.preferred_language_input == "hi"


def test_a_lock_with_no_valid_language_is_ignored():
    state = _fresh_state()
    state.on_prefs_loaded('{"lang": "fr", "locked": true}')
    assert state.lang_locked is False and state.prefs_loaded is True


def test_without_a_lock_the_server_value_still_applies():
    state = _fresh_state()
    state.on_prefs_loaded("")
    assert state.prefs_loaded is True and state.lang_locked is False
    state.on_settings_loaded('{"preferred_language": "hi", "tts_on": true}')
    assert state.preferred_language_input == "hi"


def test_the_lock_is_kept_when_prefs_are_synced():
    # A sync from before the saved prefs were read (locked still false) must not erase a lock.
    assert "locked: !!prefs.locked || wasLocked" in SYNC_PREFS_JS_TEMPLATE


def test_the_choice_screen_exists_and_the_settings_and_join_screens_no_longer_offer_it():
    import inspect

    assert "pick_language" in inspect.getsource(language_screen)
    assert set(LANGUAGE_NATIVE) == {"te", "hi", "en"}
    assert LANGUAGE_NATIVE["te"] == "తెలుగు"
    for screen in (settings_card, join_screen):
        assert "set_preferred_language_input" not in inspect.getsource(screen)
        assert "language_option_button" not in inspect.getsource(screen)
    for lang in ("en", "te", "hi"):
        for key in (
            "choose_language_title",
            "choose_language_hint",
            "confirm_language_title",
            "confirm_language_hint",
            "confirm_language_yes",
            "confirm_language_back",
            "your_language_title",
            "your_language_locked_hint",
            "recv_show_english",
        ):
            assert TEXTS[lang].get(key), (lang, key)
    assert "recv_show_english" in RECEIVER_TEXT_KEYS


def test_a_voice_note_declares_the_language_the_person_chose_but_only_once_chosen():
    js = UPLOAD_AND_SEND_VOICE_JS_TEMPLATE
    assert "prefsNow.locked" in js  # the unchosen default is not something they said
    assert "source_lang: spoken" in js  # kept on the local copy, so a resend carries it
    assert '{ kind: "voice", media_ref: mediaRef, source_lang: spoken }' in js
    # The resend path (after a reconnect) must carry it too.
    assert 'kind: "voice", media_ref: msg.media_ref, source_lang: msg.source_lang' in (
        CHAT_CONNECT_JS_TEMPLATE
    )


def test_what_a_reader_sees_follows_the_language_they_chose():
    js = CHAT_CONNECT_JS_TEMPLATE
    # English: the text, no toggle, and the real recording to play for a voice note.
    # (Typed text has its own choices instead: see tests/test_chat_text.py.)
    assert 'const canToggle = !textMode && !!rendering && lang !== "en";' in js
    assert "if (canToggle) {" in js
    assert 'lang === "en" && msg.kind === "voice" && msg.media_ref' in js
    # Anyone else: the toggle swaps to the English version when the gateway sent one, and to the
    # sender's own words when it did not.
    assert 'findRendering(msg, "en")' in js
    assert "t.recv_show_english" in js
    assert "t.recv_show_original" in js


def test_the_english_button_does_not_claim_to_be_the_original():
    # For a Hindi note read by a Telugu reader the English text is the translation step, not the
    # original, so the button says what it shows.
    assert TEXTS["en"]["recv_show_english"] == "Show English"
    assert "original" not in TEXTS["en"]["recv_show_english"].lower()
    assert TEXTS["te"]["recv_show_english"] == "ఇంగ్లీష్ చూపించు"


def test_the_sender_is_shown_the_notice_the_system_gave_them():
    js = CHAT_CONNECT_JS_TEMPLATE
    # Drawn under the status line of the sender's own message, as a note.
    assert "if (msg.moderation_notice) {" in js
    assert 'notice.setAttribute("role", "note")' in js
    # Kept from every way a message reaches the app: the loaded thread, the live frame, the poll.
    assert "moderation_notice: m.moderation_notice || null" in js
    assert "update.moderation_notice = data.notice_text" in js
    assert "moderation_notice: remote.moderation_notice || null" in js


def test_a_notice_is_cleared_when_a_person_rules_but_not_by_a_delivery_frame():
    js = CHAT_CONNECT_JS_TEMPLATE
    # Cleared only when the message leaves held or blocked; a delivery frame (no notice) must not
    # wipe a nudge the sender was shown.
    assert 'before.status === "held" || before.status === "blocked"' in js
    assert "update.moderation_notice = null" in js
    assert "data.status !== before.status" in js


def test_the_language_screen_is_readable_by_a_screen_reader():
    import inspect

    source = inspect.getsource(language_screen) + inspect.getsource(
        __import__("elder_app.elder_app", fromlist=["language_pick_button"]).language_pick_button
    )
    # Each name is marked with its own language so it is read in that language.
    assert 'custom_attrs={"lang": code}' in source
    # The two titles are headings, and the swap from 'choose' to 'is this right?' is announced.
    assert source.count('as_="h1"') == 2
    assert '"aria-live": "polite"' in source
    # Rendered, not just written: the attributes reach the page.
    rendered = str(language_screen().render())
    assert "aria-live" in rendered and "lang" in rendered


def test_a_translation_does_not_hide_the_senders_own_voice():
    js = CHAT_CONNECT_JS_TEMPLATE
    # Under a translation, and under the English view, the real recording is there.
    assert "const originalVoice = () => {" in js
    assert js.count("originalVoice();") == 2
    assert "bubble.appendChild(noteLine(t.recv_original_voice));" in js
    # Not added twice for an English reader, who already has it as their play button.
    assert 'if (msg.kind !== "voice" || !msg.media_ref || lang === "en") return;' in js
    assert "recv_original_voice" in RECEIVER_TEXT_KEYS
    for lang in ("en", "te", "hi"):
        assert TEXTS[lang].get("recv_original_voice")


def test_no_saved_name_asks_for_one_and_a_saved_name_goes_home():
    state = State(_reflex_internal_init=True)
    assert state.on_name_loaded("") is None
    assert state.name_loaded is True and state.joined is False
    assert state.name_key("a") is None and state.joined is False
    state.set_display_name_input("  Lakshmi ")
    assert state.name_key("Enter")
    assert state.joined is True and state.my_display_name == "Lakshmi"
