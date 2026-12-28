"""Hold-to-ask, the part of the listen screen (`satsang_listen.py`) that sends a question to the
speaker: the big button and the few calm words about what became of it.

**Recording, sending and reading the status are all in the browser** (`assets/satsang_ask.js`):
the press must open the microphone itself, and the asker's id stays there. This file polls
`window.satsangAsk.status()` once a second and chooses the words. It keeps no id and no audio.

The words are in English, Telugu and Hindi (the rest of the listen screen is English and Telugu
only). **No native reader has read the Telugu or the Hindi.** A question is never given a time:
it takes a minute or more to reach the speaker (OPEN_QUESTIONS, Week 11, D7)."""

from __future__ import annotations

import json

import reflex as rx

from elder_app.pages.satsang_common import COLOR, LISTEN_TICK_MS

JS_ASK_STATUS = "JSON.stringify(window.satsangAsk ? window.satsangAsk.status() : null)"
JS_ASK_CANCEL = "window.satsangAsk && window.satsangAsk.cancel()"

ASK_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "ask": "Hold to ask the speaker",
        "hint": "Press and hold, speak, then let go.",
        "starting": "Getting the microphone ready…",
        "recording": "Speak now. Let go to send. ({s} s)",
        "sending": "Sending your question…",
        "q_received": "Your question is being checked.",
        "q_queued": "Your question is with the speaker.",
        "q_answered": "The speaker has answered your question.",
        "q_unanswered": "The satsang ended before your question was read.",
        "q_not_sent": "Your question was not sent to the speaker.",
        "q_failed": "Something went wrong and your question was not sent.",
        "ahead": "Questions before yours: {n}",
        "delay": (
            "It can take a minute or more to reach the speaker, and the speaker may answer "
            "a little later."
        ),
        "note_too_short": "Keep holding the button while you speak.",
        "note_press_again": "The microphone is ready. Press and hold again.",
        "note_no_mic": "The phone did not allow the microphone.",
        "note_unsupported": "This phone cannot record a question.",
        "note_no_identity": "Open the SatSandesh home page and join, then come back.",
        "note_already_open": "Your earlier question is still waiting.",
        "note_over": "The satsang is over, so no more questions can be asked.",
        "note_limit": "No more questions can be asked in this satsang.",
        "note_too_long": "That was too long. Please ask a shorter question.",
        "note_network": "Your question was not sent. Check your connection and try again.",
        "note_server": "Your question was not sent. Please try again.",
    },
    "te": {
        "ask": "వక్తను అడగడానికి నొక్కి పట్టుకోండి",
        "hint": "బటన్‌ను నొక్కి పట్టుకుని మాట్లాడండి, తర్వాత వదలండి.",
        "starting": "మైక్రోఫోన్ సిద్ధమవుతోంది…",
        "recording": "ఇప్పుడు మాట్లాడండి. పంపడానికి వదలండి. ({s} సె)",
        "sending": "మీ ప్రశ్న పంపుతున్నాము…",
        "q_received": "మీ ప్రశ్నను పరిశీలిస్తున్నాము.",
        "q_queued": "మీ ప్రశ్న వక్త దగ్గరకు చేరింది.",
        "q_answered": "వక్త మీ ప్రశ్నకు సమాధానం ఇచ్చారు.",
        "q_unanswered": "మీ ప్రశ్న చదవకముందే సత్సంగం ముగిసింది.",
        "q_not_sent": "మీ ప్రశ్న వక్తకు పంపబడలేదు.",
        "q_failed": "ఏదో లోపం జరిగింది, మీ ప్రశ్న పంపబడలేదు.",
        "ahead": "మీ కంటే ముందు ఉన్న ప్రశ్నలు: {n}",
        "delay": "వక్తకు చేరడానికి ఒక నిమిషం లేదా ఎక్కువ పట్టవచ్చు. వక్త కొంచెం తర్వాత సమాధానం ఇవ్వవచ్చు.",
        "note_too_short": "మాట్లాడేంత సేపు బటన్‌ను పట్టుకునే ఉండండి.",
        "note_press_again": "మైక్రోఫోన్ సిద్ధంగా ఉంది. మళ్లీ నొక్కి పట్టుకోండి.",
        "note_no_mic": "ఫోన్ మైక్రోఫోన్‌కు అనుమతి ఇవ్వలేదు.",
        "note_unsupported": "ఈ ఫోన్‌లో ప్రశ్నను రికార్డ్ చేయలేము.",
        "note_no_identity": "యాప్ హోమ్ పేజీ తెరిచి చేరండి, ఆపై తిరిగి రండి.",
        "note_already_open": "మీ ముందటి ప్రశ్న ఇంకా వేచి ఉంది.",
        "note_over": "సత్సంగం ముగిసింది, కాబట్టి ఇక ప్రశ్నలు అడగలేరు.",
        "note_limit": "ఈ సత్సంగంలో ఇక ప్రశ్నలు అడగలేరు.",
        "note_too_long": "ప్రశ్న చాలా పొడవుగా ఉంది. చిన్నగా అడగండి.",
        "note_network": "మీ ప్రశ్న పంపబడలేదు. కనెక్షన్ చూసి మళ్లీ ప్రయత్నించండి.",
        "note_server": "మీ ప్రశ్న పంపబడలేదు. దయచేసి మళ్లీ ప్రయత్నించండి.",
    },
    "hi": {
        "ask": "वक्ता से पूछने के लिए दबाकर रखें",
        "hint": "बटन दबाकर रखें, बोलें, फिर छोड़ दें।",
        "starting": "माइक्रोफ़ोन तैयार हो रहा है…",
        "recording": "अब बोलें। भेजने के लिए छोड़ दें। ({s} से)",
        "sending": "आपका प्रश्न भेजा जा रहा है…",
        "q_received": "आपके प्रश्न की जाँच हो रही है।",
        "q_queued": "आपका प्रश्न वक्ता के पास पहुँच गया है।",
        "q_answered": "वक्ता ने आपके प्रश्न का उत्तर दे दिया है।",
        "q_unanswered": "आपका प्रश्न पढ़े जाने से पहले सत्संग समाप्त हो गया।",
        "q_not_sent": "आपका प्रश्न वक्ता तक नहीं भेजा गया।",
        "q_failed": "कुछ गड़बड़ हो गई और आपका प्रश्न नहीं भेजा जा सका।",
        "ahead": "आपसे पहले के प्रश्न: {n}",
        "delay": "वक्ता तक पहुँचने में एक मिनट या उससे अधिक लग सकता है, और वक्ता थोड़ी देर बाद उत्तर दे सकते हैं।",
        "note_too_short": "बोलते समय बटन दबाए रखें।",
        "note_press_again": "माइक्रोफ़ोन तैयार है। फिर से दबाकर रखें।",
        "note_no_mic": "फ़ोन ने माइक्रोफ़ोन की अनुमति नहीं दी।",
        "note_unsupported": "इस फ़ोन से प्रश्न रिकॉर्ड नहीं हो सकता।",
        "note_no_identity": "ऐप का होम पेज खोलकर जुड़ें, फिर वापस आएँ।",
        "note_already_open": "आपका पिछला प्रश्न अभी प्रतीक्षा में है।",
        "note_over": "सत्संग समाप्त हो गया है, इसलिए अब प्रश्न नहीं पूछे जा सकते।",
        "note_limit": "इस सत्संग में अब और प्रश्न नहीं पूछे जा सकते।",
        "note_too_long": "प्रश्न बहुत लंबा था। कृपया छोटा प्रश्न पूछें।",
        "note_network": "आपका प्रश्न नहीं भेजा गया। कनेक्शन देखकर फिर कोशिश करें।",
        "note_server": "आपका प्रश्न नहीं भेजा गया। कृपया फिर कोशिश करें।",
    },
}

_OPEN = ("received", "queued")
_NOTICED = ("not_sent", "failed")


class SatsangAskState(rx.State):
    """The words under the button. Everything is overwritten by each look at the recorder."""

    words: dict[str, str] = ASK_TEXTS["en"]
    button_label: str = ASK_TEXTS["en"]["ask"]
    waiting: bool = False  # a question of this person's is still open, so there is no button
    status_line: str = ""
    ahead: str = ""
    delay: str = ""
    notice: str = ""
    note: str = ""

    def boot(self):
        self.reset()

    def tick(self, _now: str = ""):
        return rx.call_script(JS_ASK_STATUS, callback=SatsangAskState.after_status)

    def leave(self):
        return rx.call_script(JS_ASK_CANCEL)

    def after_status(self, raw: str):
        try:
            data = json.loads(raw)
            state = data["state"]
            seconds = int(data.get("seconds") or 0)
            note = str(data.get("note") or "")
            question = data.get("question") or {}
            status = str(question.get("status") or "")
            ahead = int(question.get("questions_ahead") or 0)
            notice = str(question.get("notice_text") or "")
        except (TypeError, ValueError, KeyError, AttributeError):
            return
        if state not in ("idle", "starting", "recording", "sending"):
            return
        words = ASK_TEXTS.get(data.get("lang"), ASK_TEXTS["en"])
        self.words = words
        if state == "recording":
            self.button_label = words["recording"].format(s=seconds)
        else:
            self.button_label = words["ask" if state == "idle" else state]
        self.note = words.get(f"note_{note}", words["note_server"]) if note else ""
        if state != "idle":  # an older question's words are put away while a new one is made
            status = ""
        self.waiting = status in _OPEN
        self.status_line = words.get(f"q_{status}", "") if status else ""
        self.ahead = words["ahead"].format(n=ahead) if status == "queued" and ahead > 0 else ""
        self.delay = words["delay"] if status in _OPEN else ""
        # The gateway's own sentence starts with the words already shown: say only what it adds.
        said = notice.removeprefix(self.status_line).strip() if self.status_line else notice
        self.notice = said if status in _NOTICED else ""


A = SatsangAskState

_HOLD_KEY = "(e) => {{ if (e.key === ' ' || e.key === 'Enter') {{ {body} }} }}"


def ask_button() -> rx.Component:
    """Every event here is the browser's own: a round trip to this server would lose the press."""
    return rx.button(
        rx.vstack(
            rx.text("🎤", style={"font_size": "48px", "line_height": "1"}),
            rx.text(
                A.button_label,
                style={"font_size": "28px", "font_weight": "800", "white_space": "normal"},
            ),
            spacing="2",
            align="center",
        ),
        type="button",
        custom_attrs={
            "onPointerDown": rx.Var("(e) => { e.preventDefault(); window.satsangAsk.press(); }"),
            "onKeyDown": rx.Var(
                _HOLD_KEY.format(
                    body="e.preventDefault(); if (!e.repeat) window.satsangAsk.press();"
                )
            ),
            "onKeyUp": rx.Var(
                _HOLD_KEY.format(body="e.preventDefault(); window.satsangAsk.release();")
            ),
            # a long press must not open the phone's copy-and-paste menu
            "onContextMenu": rx.Var("(e) => e.preventDefault()"),
        },
        style={
            "min_height": "160px",
            "width": "100%",
            "max_width": "420px",
            "height": "auto",
            "padding": "16px",
            "font_size": "28px",
            "border_radius": "32px",
            "cursor": "pointer",
            "background": COLOR["green"],
            # from the recorder's mark on the page, which changes the moment the state does
            "body[data-satsang-ask='starting'] &": {"outline": f"6px solid {COLOR['primary']}"},
            "body[data-satsang-ask='recording'] &": {
                "background": COLOR["live"],
                "outline": f"6px solid {COLOR['ink']}",
            },
            "color": COLOR["white"],
            "touch_action": "none",  # holding and drifting a little must not scroll the page
            "user_select": "none",
            "-webkit-user-select": "none",
            "-webkit-touch-callout": "none",
        },
    )


def _line(value, size: str = "24px", weight: str = "400") -> rx.Component:
    return rx.cond(
        value != "",
        rx.text(value, style={"font_size": size, "font_weight": weight, "text_align": "center"}),
        rx.fragment(),
    )


def _status_card() -> rx.Component:
    return rx.cond(
        A.status_line != "",
        rx.box(
            _line(A.status_line, "28px", "800"),
            _line(A.notice),
            _line(A.ahead),
            _line(A.delay, "22px"),
            custom_attrs={"role": "status"},
            style={
                "width": "100%",
                "box_sizing": "border-box",
                "padding": "16px 20px",
                "border_radius": "16px",
                "background": COLOR["card"],
                "border": f"3px solid {COLOR['green']}",
            },
        ),
        rx.fragment(),
    )


def recorder(session_id, gateway_url: str) -> rx.Component:
    """What must be on the page whether or not the button is: the script, the two facts it reads,
    and the clock. Leaving the screen throws away a recording that was still being made."""
    return rx.fragment(
        rx.script(src="/satsang_ask.js"),
        rx.el.div(
            id="satsang-ask-config",
            custom_attrs={"data-gateway": gateway_url, "data-session": session_id},
            on_mount=A.boot,
            on_unmount=A.leave,
            style={"display": "none"},
        ),
        rx.moment(interval=LISTEN_TICK_MS, on_change=A.tick, style={"display": "none"}),
    )


def panel(live) -> rx.Component:
    """The button (only while the satsang is live, and not while a question waits) and the words."""
    return rx.vstack(
        rx.cond(live & ~A.waiting, ask_button(), rx.fragment()),
        rx.cond(live & ~A.waiting, _line(A.words["hint"], "22px"), rx.fragment()),
        _line(A.note, "24px", "700"),
        _status_card(),
        spacing="3",
        align="center",
        width="100%",
    )
