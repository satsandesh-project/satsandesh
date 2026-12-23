"""The speaker's queue (`/satsang-queue`): the questions waiting for the person who is speaking,
in the order they were asked, large enough to read while talking.

One satsang is live at a time, so the page needs no address: it reads the live one's queue, and,
once that ends, the same one's (to show what was left). The gateway decides who may: only that
satsang's speaker, a moderator or an admin, with a SIGNED token. The token is typed into an
uncontrolled field, kept in sessionStorage (gone when the tab closes) and sent only as the
Authorization header; it is never in `State`. No user id comes to this page at all.

**It reads the whole queue every 5 s** (OPEN_QUESTIONS, Week 11, D8), not `?since=`: questions do
not finish processing in the order they were asked, and a cursor would skip a slow one for good.

The words are in English, Telugu and Hindi, chosen like the elder screens' (`sat_prefs`). **No
native reader has read the Telugu or the Hindi.** There is no link to this page from the elder
screens. The speaker's box for cards (`satsang_speaker_cards.py`) sits under the questions."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

import reflex as rx

from elder_app.pages import satsang_speaker_cards
from elder_app.pages.satsang_common import COLOR, GATEWAY_PUBLIC_URL

ROUTE = "/satsang-queue"
TITLE = "Questions"
FONT = "Mulish, 'Noto Sans Telugu', 'Noto Sans Devanagari', system-ui, sans-serif"
QUEUE_REFRESH_MS = 5000
QUESTION_FONT_PX = 34

_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

QUEUE_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "heading": "Questions for the speaker",
        "token_label": "Speaker's sign-in token",
        "sign_in": "Sign in",
        "sign_out": "Sign out",
        "loading": "Loading…",
        "signed_out": "Sign in to see the questions.",
        "no_live": "No satsang is on the air. Questions appear here while you speak.",
        "not_speaker": "The satsang on the air is not yours, so its questions are not shown.",
        "error": "The questions could not be loaded.",
        "empty": "No questions are waiting.",
        "delay": (
            "Listeners hear you a few seconds late, and a question takes a minute or more to "
            "reach you: it may be about something you said a few minutes ago."
        ),
        "over": "The satsang has ended. These questions were left unanswered.",
        "answered_count": "Answered: {n}",
        "hear": "▶ Hear it",
        "done": "✓ Answered",
        "just_now": "just now",
        "one_minute": "about 1 minute ago",
        "minutes": "about {n} minutes ago",
        "msg_network": "No connection just now. This list may be out of date.",
        "msg_server": "The list could not be refreshed just now.",
        "msg_bad_token": "That token was not accepted. Please sign in again.",
        "msg_not_saved": "“Answered” was not saved. Please press it again.",
        "msg_press_play": "Press play below to hear it.",
        "msg_no_audio": "The recording could not be played.",
    },
    "te": {
        "heading": "వక్తకు ప్రశ్నలు",
        "token_label": "వక్త సైన్-ఇన్ టోకెన్",
        "sign_in": "సైన్ ఇన్",
        "sign_out": "సైన్ అవుట్",
        "loading": "లోడ్ అవుతోంది…",
        "signed_out": "ప్రశ్నలు చూడటానికి సైన్ ఇన్ చేయండి.",
        "no_live": "ఇప్పుడు సత్సంగం ప్రసారం కావడం లేదు. మీరు మాట్లాడేటప్పుడు ప్రశ్నలు ఇక్కడ కనిపిస్తాయి.",
        "not_speaker": "ప్రసారంలో ఉన్న సత్సంగం మీది కాదు, కాబట్టి దాని ప్రశ్నలు చూపబడవు.",
        "error": "ప్రశ్నలు లోడ్ కాలేదు.",
        "empty": "వేచి ఉన్న ప్రశ్నలు లేవు.",
        "delay": (
            "శ్రోతలకు మీ మాట కొన్ని సెకన్లు ఆలస్యంగా వినిపిస్తుంది, ప్రశ్న మీకు చేరడానికి ఒక నిమిషం లేదా ఎక్కువ "
            "పడుతుంది: అది మీరు కొన్ని నిమిషాల క్రితం చెప్పిన దాని గురించి కావచ్చు."
        ),
        "over": "సత్సంగం ముగిసింది. ఈ ప్రశ్నలకు సమాధానం ఇవ్వలేదు.",
        "answered_count": "సమాధానం ఇచ్చినవి: {n}",
        "hear": "▶ వినండి",
        "done": "✓ సమాధానం ఇచ్చాను",
        "just_now": "ఇప్పుడే",
        "one_minute": "సుమారు 1 నిమిషం క్రితం",
        "minutes": "సుమారు {n} నిమిషాల క్రితం",
        "msg_network": "ప్రస్తుతం కనెక్షన్ లేదు. ఈ జాబితా పాతది కావచ్చు.",
        "msg_server": "జాబితాను ఇప్పుడు తాజా చేయలేకపోయాము.",
        "msg_bad_token": "ఆ టోకెన్ అంగీకరించబడలేదు. మళ్లీ సైన్ ఇన్ చేయండి.",
        "msg_not_saved": "“సమాధానం ఇచ్చాను” సేవ్ కాలేదు. మళ్లీ నొక్కండి.",
        "msg_press_play": "వినడానికి క్రింద ప్లే నొక్కండి.",
        "msg_no_audio": "రికార్డింగ్ ప్లే కాలేదు.",
    },
    "hi": {
        "heading": "वक्ता के लिए प्रश्न",
        "token_label": "वक्ता का साइन-इन टोकन",
        "sign_in": "साइन इन",
        "sign_out": "साइन आउट",
        "loading": "लोड हो रहा है…",
        "signed_out": "प्रश्न देखने के लिए साइन इन करें।",
        "no_live": "अभी कोई सत्संग प्रसारित नहीं हो रहा। आपके बोलते समय प्रश्न यहाँ दिखेंगे।",
        "not_speaker": "प्रसारित हो रहा सत्संग आपका नहीं है, इसलिए उसके प्रश्न नहीं दिखाए जाते।",
        "error": "प्रश्न लोड नहीं हो सके।",
        "empty": "कोई प्रश्न प्रतीक्षा में नहीं है।",
        "delay": (
            "श्रोता आपको कुछ सेकंड देर से सुनते हैं, और प्रश्न आप तक पहुँचने में एक मिनट या अधिक लगता है: "
            "वह कुछ मिनट पहले कही गई बात के बारे में हो सकता है।"
        ),
        "over": "सत्संग समाप्त हो गया है। इन प्रश्नों के उत्तर नहीं दिए गए।",
        "answered_count": "उत्तर दिए गए: {n}",
        "hear": "▶ सुनें",
        "done": "✓ उत्तर दिया",
        "just_now": "अभी-अभी",
        "one_minute": "लगभग 1 मिनट पहले",
        "minutes": "लगभग {n} मिनट पहले",
        "msg_network": "अभी कनेक्शन नहीं है। यह सूची पुरानी हो सकती है।",
        "msg_server": "सूची अभी ताज़ा नहीं हो सकी।",
        "msg_bad_token": "वह टोकन स्वीकार नहीं हुआ। फिर से साइन इन करें।",
        "msg_not_saved": "“उत्तर दिया” सहेजा नहीं गया। फिर से दबाएँ।",
        "msg_press_play": "सुनने के लिए नीचे प्ले दबाएँ।",
        "msg_no_audio": "रिकॉर्डिंग नहीं चल सकी।",
    },
}

# --- the browser scripts ------------------------------------------------------------------------

_JS_COMMON = """
const GATEWAY = __GATEWAY__;
const TOKEN_KEY = "satsang_speaker_token";
const SID_KEY = "satsang_speaker_sid";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
let prefs = {};
try { prefs = JSON.parse(localStorage.getItem("sat_prefs") || "{}") || {}; }
catch (e) { prefs = {}; }
const lang = prefs.lang === "te" || prefs.lang === "hi" ? prefs.lang : "en";
const reply = (ok, status, detail, data) =>
    JSON.stringify({
        ok: ok, status: status, detail: detail || "", lang: lang,
        data: data === undefined ? null : data,
    });
const field = (id) => document.getElementById(id);
const request = async (method, path) => {
    const token = sessionStorage.getItem(TOKEN_KEY) || "";
    if (!token) return { ok: false, status: 0, detail: "no_token" };
    try {
        const resp = await fetch(GATEWAY + path, {
            method: method, headers: { Authorization: "Bearer " + token },
        });
        // A refused token is not kept. Only the one that was refused: a late answer must not
        // throw away a sign-in made since.
        if (resp.status === 401 && sessionStorage.getItem(TOKEN_KEY) === token) {
            sessionStorage.removeItem(TOKEN_KEY);
        }
        const detail = resp.ok ? "" : resp.status === 401 ? "bad_token" : "server";
        return { ok: resp.ok, status: resp.status, detail: detail, resp: resp };
    } catch (e) {
        return { ok: false, status: 0, detail: "network" };
    }
};
"""

_JS_LOAD = """
const s = await request("GET", "/sessions");
if (!s.ok) return reply(false, s.status, s.detail);
try {
    const list = (await s.resp.json()).items || [];
    const live = list.find((i) => i.status === "live");
    const sid = live ? live.id : sessionStorage.getItem(SID_KEY) || "";
    if (!UUID.test(sid)) return reply(true, 200, "no_live");
    const q = await request("GET", "/sessions/" + sid + "/questions");
    if (!q.ok) {
        if (q.status !== 404) return reply(false, q.status, q.detail);
        sessionStorage.removeItem(SID_KEY);
        return reply(false, 404, "not_speaker");
    }
    const body = await q.resp.json();
    sessionStorage.setItem(SID_KEY, sid);
    return reply(true, 200, "", {
        sid: sid,
        title: live ? live.title : "",
        session_status: body.session_status,
        items: (body.items || []).map((i) => ({
            id: i.id, ticket: i.ticket, status: i.status, asker_name: i.asker_name,
            text: i.speaker_text, has_audio: !!i.original_audio_url, asked_at: i.asked_at,
        })),
    });
} catch (e) {
    return reply(false, 0, "server");
}
"""

_JS_ANSWERED = """
const r = await request("POST", "/sessions/" + __SID__ + "/questions/" + __QID__ + "/answered");
return reply(r.ok, r.status, r.detail);
"""

_JS_PLAY = """
const r = await request("GET", "/sessions/" + __SID__ + "/questions/" + __QID__ + "/audio");
if (!r.ok) return reply(false, r.status, r.detail);
const el = field("queue-audio");
if (!el) return reply(false, 0, "server");
const blob = await r.resp.blob();
if (window.__queueAudioUrl) URL.revokeObjectURL(window.__queueAudioUrl);
window.__queueAudioUrl = URL.createObjectURL(blob);
el.src = window.__queueAudioUrl;
try { await el.play(); } catch (e) { return reply(true, 200, "press_play"); }
return reply(true, 200);
"""

_JS_SIGN_IN = """
const el = field("queue-token");
const token = el ? String(el.value || "").trim() : "";
if (!token) return reply(false, 0, "empty");
sessionStorage.setItem(TOKEN_KEY, token);
el.value = "";
return reply(true, 200);
"""

_JS_SIGN_OUT = """
sessionStorage.removeItem(TOKEN_KEY);
sessionStorage.removeItem(SID_KEY);
const el = field("queue-audio");
if (el && el.pause) { el.pause(); el.removeAttribute("src"); }
return reply(true, 200);
"""


def _script(body: str) -> str:
    common = _JS_COMMON.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))
    return "(async () => {" + common + body + "})()"


def js_load() -> str:
    return _script(_JS_LOAD)


def js_answered(sid: str, qid: str) -> str:
    return _script(
        _JS_ANSWERED.replace("__SID__", json.dumps(sid)).replace("__QID__", json.dumps(qid))
    )


def js_play(sid: str, qid: str) -> str:
    return _script(_JS_PLAY.replace("__SID__", json.dumps(sid)).replace("__QID__", json.dumps(qid)))


def js_sign_in() -> str:
    return _script(_JS_SIGN_IN)


def js_sign_out() -> str:
    return _script(_JS_SIGN_OUT)


# --- the page's state ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _asked(words: dict[str, str], asked_at: str) -> str:
    try:
        then = datetime.fromisoformat(asked_at.replace("Z", "+00:00"))
        minutes = int((_now() - then).total_seconds() // 60)
    except (TypeError, ValueError, AttributeError):
        return ""
    if minutes < 1:
        return words["just_now"]
    return words["one_minute"] if minutes == 1 else words["minutes"].format(n=minutes)


def _parse(raw: str) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class SatsangQueueState(rx.State):
    """What the speaker sees. Question ids and the satsang's id are the only ids here."""

    words: dict[str, str] = QUEUE_TEXTS["en"]
    signed_in: bool = False
    phase: str = "loading"  # loading signed_out no_live not_speaker error live over
    line: str = QUEUE_TEXTS["en"]["loading"]
    title: str = ""
    cards: list[dict[str, str]] = []
    answered_count: int = 0
    answered_line: str = ""
    can_answer: bool = False
    message: str = ""
    _sid: str = ""
    _keep_message: bool = False  # a failed "Answered" outlives the next good refresh

    def boot(self):
        self.reset()
        return rx.call_script(js_load(), callback=SatsangQueueState.after_load)

    def tick(self, _now_text: str = ""):
        if not self.signed_in:
            return None
        return rx.call_script(js_load(), callback=SatsangQueueState.after_load)

    def sign_in(self):
        return rx.call_script(js_sign_in(), callback=SatsangQueueState.after_sign_in)

    def after_sign_in(self, raw: str):
        data = _parse(raw)
        if not data or not data.get("ok"):
            return None
        self.signed_in = True
        self.message, self._keep_message = "", False
        self._show("loading")
        return rx.call_script(js_load(), callback=SatsangQueueState.after_load)

    def sign_out(self):
        self._forget()
        self.message = ""
        self._show("signed_out")
        return rx.call_script(js_sign_out())

    def after_load(self, raw: str):
        data = _parse(raw)
        if data is None:
            return
        words = QUEUE_TEXTS.get(data.get("lang"), QUEUE_TEXTS["en"])
        self.words = words
        detail = data.get("detail", "")
        if not data.get("ok"):
            if detail in ("no_token", "bad_token"):
                self._forget()
                self.message = words["msg_bad_token"] if detail == "bad_token" else ""
                self._show("signed_out")
            elif detail == "not_speaker":
                self.signed_in = True
                self.cards, self.answered_count, self._sid = [], 0, ""
                self._show("not_speaker")
            else:  # a blip: keep what is on the screen
                if not self._keep_message:
                    self.message = words["msg_network" if detail == "network" else "msg_server"]
                if self.phase == "loading":
                    self._show("error")
            return
        self.signed_in = True
        if not self._keep_message:
            self.message = ""
        found = data.get("data")
        if detail == "no_live" or not isinstance(found, dict):
            self.cards, self.answered_count, self._sid = [], 0, ""
            self._show("no_live")
            return
        sid = str(found.get("sid", ""))
        self._sid = sid if _ID.fullmatch(sid) else ""
        self.title = str(found.get("title") or self.title)
        live = found.get("session_status") == "live"
        items = [i for i in found.get("items") or [] if isinstance(i, dict)]
        waiting = "queued" if live else "unanswered"
        self.cards = [
            {
                "id": str(i.get("id", "")),
                "text": str(i.get("text", "")),
                "asker": str(i.get("asker_name", "")),
                "asked": _asked(words, i.get("asked_at", "")),
                "has_audio": "1" if i.get("has_audio") else "",
            }
            for i in sorted(items, key=lambda i: i.get("ticket") or 0)
            if i.get("status") == waiting
        ]
        self.answered_count = sum(1 for i in items if i.get("status") == "answered")
        self._show("live" if live else "over")

    def mark_answered(self, question_id: str):
        if not (self._sid and _ID.fullmatch(question_id)):
            return None
        self.message, self._keep_message = "", False
        self.cards = [c for c in self.cards if c["id"] != question_id]
        self._show(self.phase)
        return rx.call_script(
            js_answered(self._sid, question_id), callback=SatsangQueueState.after_answered
        )

    def after_answered(self, raw: str):
        data = _parse(raw)
        if not data or not data.get("ok"):
            self.message, self._keep_message = self.words["msg_not_saved"], True
        return rx.call_script(js_load(), callback=SatsangQueueState.after_load)

    def play(self, question_id: str):
        if not (self._sid and _ID.fullmatch(question_id)):
            return None
        return rx.call_script(
            js_play(self._sid, question_id), callback=SatsangQueueState.after_play
        )

    def after_play(self, raw: str):
        data = _parse(raw)
        if not data or not data.get("ok"):
            self.message = self.words["msg_no_audio"]
        elif data.get("detail") == "press_play":
            self.message = self.words["msg_press_play"]

    def _forget(self) -> None:
        self.signed_in = False
        self.cards, self.answered_count, self.title = [], 0, ""
        self._sid, self._keep_message = "", False

    def _show(self, phase: str) -> None:
        self.phase = phase
        self.can_answer = phase == "live"
        if phase == "live":
            self.line = "" if self.cards else self.words["empty"]
        else:
            self.line = self.words[phase]
        count = self.answered_count
        self.answered_line = self.words["answered_count"].format(n=count) if count else ""


S = SatsangQueueState


def _button(label, on_click, background: str, color: str) -> rx.Component:
    return rx.button(
        label,
        on_click=on_click,
        type="button",
        style={
            "min_height": "88px",
            "min_width": "200px",
            "height": "auto",
            "font_size": "28px",
            "font_weight": "800",
            "border_radius": "20px",
            "cursor": "pointer",
            "background": background,
            "color": color,
            "border": f"3px solid {COLOR['ink']}",
        },
    )


def question_card(item) -> rx.Component:
    return rx.box(
        rx.text(
            item["text"],
            style={
                "font_size": f"{QUESTION_FONT_PX}px",
                "font_weight": "800",
                "line_height": "1.35",
                "overflow_wrap": "anywhere",
            },
        ),
        rx.text(
            item["asker"],
            " · ",
            item["asked"],
            style={"font_size": "24px", "color": COLOR["muted"], "margin": "8px 0 16px"},
        ),
        rx.hstack(
            rx.cond(
                item["has_audio"] != "",
                _button(S.words["hear"], S.play(item["id"]), COLOR["card"], COLOR["ink"]),
                rx.fragment(),
            ),
            rx.cond(
                S.can_answer,
                _button(S.words["done"], S.mark_answered(item["id"]), COLOR["green"], "#FFFFFF"),
                rx.fragment(),
            ),
            spacing="4",
            wrap="wrap",
        ),
        style={
            "width": "100%",
            "box_sizing": "border-box",
            "padding": "24px",
            "border_radius": "20px",
            "background": COLOR["card"],
            "border": f"3px solid {COLOR['border']}",
        },
    )


def _sign_in_form() -> rx.Component:
    return rx.vstack(
        rx.el.label(S.words["token_label"], html_for="queue-token", style={"font_size": "24px"}),
        rx.el.input(
            id="queue-token",
            type="password",
            auto_complete="off",
            style={
                "width": "100%",
                "min_height": "64px",
                "font_size": "22px",
                "padding": "0 16px",
                "border_radius": "12px",
                "border": f"3px solid {COLOR['ink']}",
                "box_sizing": "border-box",
            },
        ),
        _button(S.words["sign_in"], S.sign_in, COLOR["primary"], "#FFFFFF"),
        spacing="3",
        width="100%",
    )


def page() -> rx.Component:
    return rx.box(
        rx.moment(interval=QUEUE_REFRESH_MS, on_change=S.tick, style={"display": "none"}),
        rx.vstack(
            rx.heading(
                S.words["heading"],
                as_="h1",
                style={"font_size": "32px", "color": COLOR["ink"], "margin": "0"},
            ),
            rx.cond(
                S.title != "",
                rx.text(S.title, style={"font_size": "24px", "color": COLOR["muted"]}),
                rx.fragment(),
            ),
            rx.cond(
                S.message != "",
                rx.box(
                    rx.text(S.message, style={"font_size": "24px", "font_weight": "700"}),
                    custom_attrs={"role": "status"},
                    style={
                        "width": "100%",
                        "box_sizing": "border-box",
                        "padding": "12px 16px",
                        "border_radius": "12px",
                        "background": COLOR["warn_bg"],
                        "color": COLOR["warn_ink"],
                    },
                ),
                rx.fragment(),
            ),
            rx.cond(
                S.line != "",
                rx.text(S.line, style={"font_size": "28px", "line_height": "1.4"}),
                rx.fragment(),
            ),
            rx.cond(S.signed_in, rx.fragment(), _sign_in_form()),
            rx.foreach(S.cards, question_card),
            rx.el.audio(id="queue-audio", controls=True, style={"width": "100%"}),
            rx.cond(
                S.answered_line != "",
                rx.text(S.answered_line, style={"font_size": "22px", "color": COLOR["muted"]}),
                rx.fragment(),
            ),
            rx.cond(
                S.phase == "live",
                rx.box(
                    rx.text(S.words["delay"], style={"font_size": "20px", "line_height": "1.4"}),
                    style={
                        "width": "100%",
                        "box_sizing": "border-box",
                        "padding": "12px 16px",
                        "border_radius": "12px",
                        "background": COLOR["gold"],
                    },
                ),
                rx.fragment(),
            ),
            satsang_speaker_cards.mount(satsang_speaker_cards.SPEAKER_TOKEN_KEY),
            rx.cond(
                S.signed_in,
                _button(S.words["sign_out"], S.sign_out, COLOR["card"], COLOR["ink"]),
                rx.fragment(),
            ),
            spacing="4",
            align="start",
            width="100%",
            style={"max_width": "760px", "margin": "0 auto", "padding": "24px 16px 64px"},
        ),
        on_mount=S.boot,
        style={
            "min_height": "100vh",
            "background": COLOR["canvas"],
            "font_family": FONT,
            "color": COLOR["ink"],
        },
    )
