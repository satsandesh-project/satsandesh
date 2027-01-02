"""The speaker's box for cards (on `/satsang-queue` and `/satsang-admin`): write a short card, see
how listeners in each language will read it, show it, take it down.

Who may: the satsang's speaker or an admin, and no one else (a moderator is refused by the gateway,
OPEN_QUESTIONS Week 12, W12-1). The signed token is the one the page already holds in
`sessionStorage` (the queue's or the admin's own key); it is read by the browser scripts below and
sent only as the Authorization header. It is never in `State`, and this box shows nothing at all
while nobody is signed in.

**Which satsang:** the one on the air if the person may post to it, else the first one still to come
that they may post to (a card can be prepared before the satsang starts, W12-1). The gateway
decides who may: a satsang that is not theirs answers 403 or 404 and the next is tried.

What the speaker sees for each card: the words as typed, what each language will read (or that it
is still being made), and the English the translations were made from, the one check a speaker who
cannot read Telugu has on them (W12-2). A card can be shown only while the satsang is live;
listeners see it after the stream's delay and it comes down by itself (W12-6, W12-7).

The words are in English, Telugu and Hindi. **No native reader has read the Telugu or the Hindi.**
"""

from __future__ import annotations

import json
import re
from typing import Any

import reflex as rx

from elder_app.pages.satsang_common import COLOR, GATEWAY_PUBLIC_URL

SPEAKER_TOKEN_KEY = "satsang_speaker_token"
ADMIN_TOKEN_KEY = "satsang_admin_token"
_TOKEN_KEYS = (SPEAKER_TOKEN_KEY, ADMIN_TOKEN_KEY)

REFRESH_MS = 4000
TEXT_PX = 30
MAX_CARD_CHARS = 200  # MAX_CAPTION_TEXT_LENGTH in contracts/chat/satsang.py
# The gateway's numbers (services/gateway/app/satsang_captions.py), only to be said in words here.
DELAY_S = 15
LIFETIME_S = 120

_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

CARD_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "heading": "Cards for listeners",
        "intro": (
            "Write a short line (up to 200 letters), for instance a verse or a name. "
            "Listeners read it in their own language."
        ),
        "none": "There is no satsang of yours to prepare cards for.",
        "error": "The cards could not be loaded.",
        "box_label": "The card",
        "lang_label": "Written in",
        "lang_auto": "Your own language",
        "lang_te": "Telugu",
        "lang_hi": "Hindi",
        "lang_en": "English",
        "lang_sa": "Sanskrit or another (shown as typed)",
        "make": "Prepare the card",
        "show": "Show to listeners",
        "clear_shown": "Take it down",
        "clear_waiting": "Throw it away",
        "delay": (
            "Listeners see a card about {delay} seconds after you show it, to match the stream. "
            "It comes down by itself after {minutes} minutes."
        ),
        "status_preparing": "Being translated…",
        "status_ready": "Ready to show",
        "status_shown": "On the screen for listeners",
        "translating": "still being translated",
        "degraded": "could not be translated, so listeners get your own words",
        "as_typed": "This card goes to everyone as you typed it.",
        "english_check": "In English (to check the translation):",
        "preview_head": "How listeners will read it:",
        "msg_empty": "Write something first.",
        "msg_wait": "A card was made a moment ago. Wait a few seconds.",
        "msg_wait_show": "A card was shown a moment ago. Wait a few seconds.",
        "msg_full": "Too many cards are waiting. Show or throw some away first.",
        "msg_over": "The satsang is over, so no more cards can be made or shown.",
        "msg_not_live": "Cards can be shown only once the satsang is live.",
        "msg_bad_text": "That card cannot be used. Check the length and try again.",
        "msg_not_yours": "This satsang is not yours, so you cannot make cards for it.",
        "msg_bad_token": "That token was not accepted. Sign in again.",
        "msg_network": "No connection just now. This list may be out of date.",
        "msg_server": "That did not work just now. Please try again.",
    },
    "te": {
        "heading": "వినేవారికి కార్డులు",
        "intro": (
            "ఒక చిన్న వాక్యం రాయండి (200 అక్షరాల వరకు), ఉదాహరణకు ఒక శ్లోకం లేదా ఒక పేరు. "
            "వినేవారు దానిని వారి భాషలో చదువుతారు."
        ),
        "none": "కార్డులు సిద్ధం చేయడానికి మీ సత్సంగం ఏదీ లేదు.",
        "error": "కార్డులను చూపించలేకపోయాము.",
        "box_label": "కార్డు",
        "lang_label": "రాసిన భాష",
        "lang_auto": "మీ స్వంత భాష",
        "lang_te": "తెలుగు",
        "lang_hi": "హిందీ",
        "lang_en": "ఇంగ్లీష్",
        "lang_sa": "సంస్కృతం లేదా మరొకటి (రాసినట్లే చూపిస్తాము)",
        "make": "కార్డును సిద్ధం చేయండి",
        "show": "వినేవారికి చూపించండి",
        "clear_shown": "తీసివేయండి",
        "clear_waiting": "పారవేయండి",
        "delay": (
            "మీరు చూపించిన సుమారు {delay} సెకన్ల తర్వాత వినేవారికి కార్డు కనిపిస్తుంది "
            "(ప్రసారానికి తగినట్లు). {minutes} నిమిషాల తర్వాత అదే తొలగిపోతుంది."
        ),
        "status_preparing": "అనువదిస్తున్నాము…",
        "status_ready": "చూపించడానికి సిద్ధం",
        "status_shown": "వినేవారి తెరపై ఉంది",
        "translating": "ఇంకా అనువదిస్తున్నాము",
        "degraded": "అనువదించలేకపోయాము, కాబట్టి వినేవారికి మీ స్వంత మాటలు వస్తాయి",
        "as_typed": "ఈ కార్డు మీరు రాసినట్లే అందరికీ వెళ్తుంది.",
        "english_check": "ఇంగ్లీషులో (అనువాదాన్ని సరిచూడటానికి):",
        "preview_head": "వినేవారు ఇలా చదువుతారు:",
        "msg_empty": "ముందు ఏదైనా రాయండి.",
        "msg_wait": "ఇప్పుడే ఒక కార్డు చేశారు. కొన్ని సెకన్లు ఆగండి.",
        "msg_wait_show": "ఇప్పుడే ఒక కార్డు చూపించారు. కొన్ని సెకన్లు ఆగండి.",
        "msg_full": "చాలా కార్డులు వేచి ఉన్నాయి. కొన్నింటిని చూపించండి లేదా పారవేయండి.",
        "msg_over": "సత్సంగం ముగిసింది, కాబట్టి ఇకపై కార్డులు చేయలేరు, చూపించలేరు.",
        "msg_not_live": "సత్సంగం ప్రసారం మొదలైన తర్వాతే కార్డులను చూపించగలరు.",
        "msg_bad_text": "ఈ కార్డును వాడలేము. పొడవు చూసి మళ్ళీ ప్రయత్నించండి.",
        "msg_not_yours": "ఈ సత్సంగం మీది కాదు, కాబట్టి దీనికి కార్డులు చేయలేరు.",
        "msg_bad_token": "ఆ టోకెన్ స్వీకరించబడలేదు. మళ్ళీ సైన్ ఇన్ చేయండి.",
        "msg_network": "ఇప్పుడు కనెక్షన్ లేదు. ఈ జాబితా పాతది కావచ్చు.",
        "msg_server": "ఇప్పుడు అది పని చేయలేదు. దయచేసి మళ్ళీ ప్రయత్నించండి.",
    },
    "hi": {
        "heading": "सुनने वालों के लिए कार्ड",
        "intro": (
            "एक छोटी पंक्ति लिखिए (200 अक्षर तक), जैसे कोई श्लोक या कोई नाम। सुनने वाले उसे अपनी भाषा में पढ़ेंगे।"
        ),
        "none": "आपका कोई सत्संग नहीं है जिसके लिए कार्ड तैयार किए जाएँ।",
        "error": "कार्ड लोड नहीं हो सके।",
        "box_label": "कार्ड",
        "lang_label": "किस भाषा में लिखा",
        "lang_auto": "आपकी अपनी भाषा",
        "lang_te": "तेलुगु",
        "lang_hi": "हिन्दी",
        "lang_en": "अंग्रेज़ी",
        "lang_sa": "संस्कृत या कोई और (जैसा लिखा, वैसा दिखेगा)",
        "make": "कार्ड तैयार करें",
        "show": "सुनने वालों को दिखाएँ",
        "clear_shown": "हटा दें",
        "clear_waiting": "फेंक दें",
        "delay": (
            "आपके दिखाने के लगभग {delay} सेकंड बाद सुनने वालों को कार्ड दिखेगा "
            "(प्रसारण के हिसाब से)। {minutes} मिनट बाद वह अपने आप हट जाएगा।"
        ),
        "status_preparing": "अनुवाद हो रहा है…",
        "status_ready": "दिखाने के लिए तैयार",
        "status_shown": "सुनने वालों की स्क्रीन पर है",
        "translating": "अभी अनुवाद हो रहा है",
        "degraded": "अनुवाद नहीं हो सका, इसलिए सुनने वालों को आपके अपने शब्द मिलेंगे",
        "as_typed": "यह कार्ड सबको वैसा ही जाएगा जैसा आपने लिखा।",
        "english_check": "अंग्रेज़ी में (अनुवाद जाँचने के लिए):",
        "preview_head": "सुनने वाले इसे ऐसे पढ़ेंगे:",
        "msg_empty": "पहले कुछ लिखिए।",
        "msg_wait": "अभी एक कार्ड बनाया गया है। कुछ सेकंड रुकिए।",
        "msg_wait_show": "अभी एक कार्ड दिखाया गया है। कुछ सेकंड रुकिए।",
        "msg_full": "बहुत से कार्ड इंतज़ार में हैं। पहले कुछ दिखाइए या फेंक दीजिए।",
        "msg_over": "सत्संग समाप्त हो गया है, इसलिए अब कार्ड नहीं बन या दिख सकते।",
        "msg_not_live": "कार्ड तभी दिखाए जा सकते हैं जब सत्संग प्रसारित हो रहा हो।",
        "msg_bad_text": "यह कार्ड इस्तेमाल नहीं हो सकता। लंबाई देखकर फिर कोशिश करें।",
        "msg_not_yours": "यह सत्संग आपका नहीं है, इसलिए इसके कार्ड नहीं बन सकते।",
        "msg_bad_token": "वह टोकन स्वीकार नहीं हुआ। फिर से साइन इन करें।",
        "msg_network": "अभी कनेक्शन नहीं है। यह सूची पुरानी हो सकती है।",
        "msg_server": "अभी यह नहीं हो सका। कृपया फिर कोशिश करें।",
    },
}

# What each language is called, in its own script.
_NAMES = {"te": "తెలుగు", "hi": "हिन्दी", "en": "English"}

# --- the browser scripts ------------------------------------------------------------------------

_JS_COMMON = """
const GATEWAY = __GATEWAY__;
const TOKEN_KEY = __TOKEN_KEY__;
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
const request = async (method, path, body) => {
    const token = sessionStorage.getItem(TOKEN_KEY) || "";
    if (!token) return { ok: false, status: 0, detail: "no_token", payload: null };
    const headers = { Authorization: "Bearer " + token };
    if (body) headers["Content-Type"] = "application/json";
    try {
        const resp = await fetch(GATEWAY + path, {
            method: method, headers: headers, body: body ? JSON.stringify(body) : undefined,
        });
        // A refused token is not kept. Only the one that was refused: a late answer must not
        // throw away a sign-in made since.
        if (resp.status === 401 && sessionStorage.getItem(TOKEN_KEY) === token) {
            sessionStorage.removeItem(TOKEN_KEY);
        }
        let payload = null;
        try { payload = await resp.json(); } catch (e) { payload = null; }
        const said = payload && typeof payload.detail === "string" ? payload.detail : "";
        const detail = resp.status === 401 ? "bad_token" : said;
        return { ok: resp.ok, status: resp.status, detail: detail, payload: payload };
    } catch (e) {
        return { ok: false, status: 0, detail: "network", payload: null };
    }
};
"""

_JS_LOAD = """
const s = await request("GET", "/sessions");
if (!s.ok) return reply(false, s.status, s.detail || "server");
const list = (s.payload && s.payload.items) || [];
const rank = (i) => (i.status === "live" ? 0 : 1);
const start = (i) => String(i.scheduled_start_at || "");
const candidates = list
    .filter((i) => (i.status === "live" || i.status === "scheduled") && UUID.test(i.id))
    .sort((a, b) => rank(a) - rank(b) || start(a).localeCompare(start(b)))
    .slice(0, 4);
for (const c of candidates) {
    const r = await request("GET", "/sessions/" + c.id + "/captions");
    if (r.ok) {
        const body = r.payload || {};
        return reply(true, 200, "", {
            sid: c.id,
            title: c.title || "",
            session_status: body.session_status,
            items: (body.items || []).map((i) => ({
                id: i.id, status: i.status, text: i.text, source_language: i.source_language,
                translatable: i.translatable !== false, pivot_text_en: i.pivot_text_en || null,
                renderings: (i.renderings || []).map((x) => ({
                    language: x.language, status: x.status, text: x.text || "",
                    degraded: !!x.degraded, has_audio: !!x.has_audio,
                })),
            })),
        });
    }
    if (r.status === 403 || r.status === 404) continue;  // not theirs: try the next one
    return reply(false, r.status, r.detail || "server");
}
return reply(true, 200, "no_satsang");
"""

_JS_MAKE = """
const box = field("cards-text");
const text = box ? String(box.value || "").trim() : "";
if (!text) return reply(false, 0, "empty");
const chosen = field("cards-lang");
const source = chosen ? String(chosen.value || "").trim() : "";
const body = { text: text };
if (/^[a-z]{2,3}$/.test(source)) body.source_language = source;
const r = await request("POST", "/sessions/" + __SID__ + "/captions", body);
if (r.ok && box) box.value = "";
return reply(r.ok, r.status, r.detail);
"""

_JS_ACT = """
const r = await request("POST", "/sessions/" + __SID__ + "/captions/" + __CID__ + "/__ACTION__");
return reply(r.ok, r.status, r.detail);
"""


def _script(body: str, token_key: str, **literals: str) -> str:
    if token_key not in _TOKEN_KEYS:
        raise ValueError("unknown token key")
    text = _JS_COMMON.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))
    text = text.replace("__TOKEN_KEY__", json.dumps(token_key))
    for name, value in literals.items():
        body = body.replace(f"__{name}__", json.dumps(value))
    return "(async () => {" + text + body + "})()"


def js_load(token_key: str) -> str:
    return _script(_JS_LOAD, token_key)


def js_make(token_key: str, sid: str) -> str:
    return _script(_JS_MAKE, token_key, SID=sid)


def js_show(token_key: str, sid: str, card_id: str) -> str:
    return _script(_JS_ACT.replace("__ACTION__", "show"), token_key, SID=sid, CID=card_id)


def js_clear(token_key: str, sid: str, card_id: str) -> str:
    return _script(_JS_ACT.replace("__ACTION__", "clear"), token_key, SID=sid, CID=card_id)


# --- from the gateway's cards to what is on the screen -------------------------------------------


def _words(code: object) -> dict[str, str]:
    return CARD_TEXTS.get(code, CARD_TEXTS["en"])  # type: ignore[arg-type]


def _preview(card: dict[str, Any], words: dict[str, str]) -> str:
    if card.get("translatable") is False:
        return words["as_typed"]
    lines = []
    for r in card.get("renderings") or []:
        if not isinstance(r, dict):
            continue
        name = _NAMES.get(r.get("language"), str(r.get("language") or ""))
        if r.get("status") != "done":
            lines.append(f"{name}: {words['translating']}")
        elif r.get("degraded"):
            lines.append(f"{name}: {words['degraded']}")
        else:
            lines.append(f"{name}: {r.get('text') or ''}")
    pivot = card.get("pivot_text_en")
    if pivot and card.get("source_language") != "en":
        lines.append(f"{words['english_check']} {pivot}")
    return "\n".join(lines)


def shape_cards(
    items: list[Any], words: dict[str, str], *, live: bool = True
) -> list[dict[str, str]]:
    """The cards still of use (a card taken down is put away), as flat strings the page can show."""
    shaped = []
    for card in items:
        if not isinstance(card, dict) or not card.get("id"):
            continue
        status = str(card.get("status", ""))
        if status not in ("preparing", "ready", "shown"):
            continue
        waiting = status in ("preparing", "ready")
        shaped.append(
            {
                "id": str(card.get("id", "")),
                "text": str(card.get("text", "")),
                "status": status,
                "status_line": words[f"status_{status}"],
                "preview": _preview(card, words),
                "can_show": "1" if live and waiting else "",
                "can_clear": "1",
                "clear_label": words["clear_waiting"] if waiting else words["clear_shown"],
            }
        )
    return shaped


def _parse(raw: object) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _refusal(words: dict[str, str], status: int, detail: str) -> str:
    """The gateway's refusal as one plain sentence."""
    if detail == "empty":
        return words["msg_empty"]
    if detail == "network" or status == 0:
        return words["msg_network"]
    if status == 429:
        return words["msg_wait_show"] if "shown" in detail else words["msg_wait"]
    if status == 409:
        if "too many" in detail:
            return words["msg_full"]
        if "not yet live" in detail:
            return words["msg_not_live"]
        if "same moment" in detail:
            return words["msg_wait_show"]
        return words["msg_over"]
    if status == 422:
        return words["msg_bad_text"]
    if status in (403, 404):
        return words["msg_not_yours"]
    return words["msg_server"]


class SatsangSpeakerCardsState(rx.State):
    """What the speaker sees in the box. Card ids and the satsang's id are the only ids here."""

    words: dict[str, str] = CARD_TEXTS["en"]
    phase: str = "loading"  # loading signed_out none error ready
    line: str = ""
    message: str = ""
    delay_line: str = ""
    cards: list[dict[str, str]] = []
    show_panel: bool = False  # the heading, and the line when there is nothing to prepare
    box_visible: bool = False  # the box and the list
    _token_key: str = SPEAKER_TOKEN_KEY
    _sid: str = ""
    _live: bool = False

    def boot(self, token_key: str):
        self.reset()
        self._token_key = token_key if token_key in _TOKEN_KEYS else SPEAKER_TOKEN_KEY
        return rx.call_script(
            js_load(self._token_key), callback=SatsangSpeakerCardsState.after_load
        )

    def tick(self, _now: str = ""):
        return rx.call_script(
            js_load(self._token_key), callback=SatsangSpeakerCardsState.after_load
        )

    def make(self):
        if not self._sid:
            return None
        return rx.call_script(
            js_make(self._token_key, self._sid), callback=SatsangSpeakerCardsState.after_make
        )

    def show(self, card_id: str):
        return self._act(js_show, card_id)

    def clear(self, card_id: str):
        return self._act(js_clear, card_id)

    def _act(self, build, card_id: str):
        if not (self._sid and _ID.fullmatch(card_id)):
            return None
        return rx.call_script(
            build(self._token_key, self._sid, card_id), callback=SatsangSpeakerCardsState.after_act
        )

    def after_make(self, raw: str):
        return self._after_write(raw)

    def after_act(self, raw: str):
        return self._after_write(raw)

    def _after_write(self, raw: str):
        data = _parse(raw)
        if data is None:
            return None
        words = _words(data.get("lang"))
        self.words = words
        self.message = (
            ""
            if data.get("ok")
            else _refusal(words, int(data.get("status") or 0), str(data.get("detail") or ""))
        )
        if data.get("detail") == "bad_token":
            self._signed_out(words)
            return None
        return rx.call_script(
            js_load(self._token_key), callback=SatsangSpeakerCardsState.after_load
        )

    def after_load(self, raw: str):
        data = _parse(raw)
        if data is None:
            return
        words = _words(data.get("lang"))
        self.words = words
        detail = str(data.get("detail") or "")
        if not data.get("ok"):
            if detail in ("no_token", "bad_token"):
                self._signed_out(words)
                if detail == "bad_token":
                    self.message = words["msg_bad_token"]
                return
            self.message = _refusal(words, int(data.get("status") or 0), detail)
            if self.phase in ("loading", "none"):
                self.phase, self.line = "error", words["error"]
                self.show_panel, self.box_visible = True, False
            return
        found = data.get("data")
        if detail == "no_satsang" or not isinstance(found, dict):
            self._sid, self._live = "", False
            self.cards, self.message = [], ""
            self.phase, self.line = "none", words["none"]
            self.show_panel, self.box_visible = True, False
            return
        sid = str(found.get("sid", ""))
        self._sid = sid if _ID.fullmatch(sid) else ""
        self._live = found.get("session_status") == "live"
        self.cards = shape_cards(found.get("items") or [], words, live=self._live)
        self.delay_line = words["delay"].format(delay=DELAY_S, minutes=LIFETIME_S // 60)
        self.phase, self.line = "ready", ""
        self.show_panel = self.box_visible = bool(self._sid)
        if self.message in (words["msg_network"], words["msg_server"]):
            self.message = ""

    def _signed_out(self, words: dict[str, str]) -> None:
        self.words = words
        self.phase, self.line, self.message = "signed_out", "", ""
        self.cards, self._sid, self._live = [], "", False
        self.show_panel = self.box_visible = False


S = SatsangSpeakerCardsState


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


_FIELD_STYLE = {
    "width": "100%",
    "box_sizing": "border-box",
    "font_size": f"{TEXT_PX}px",
    "padding": "12px 16px",
    "border_radius": "12px",
    "border": f"3px solid {COLOR['ink']}",
    "background": COLOR["white"],
    "color": COLOR["ink"],
}


def _card_row(item) -> rx.Component:
    return rx.box(
        rx.text(
            item["text"],
            style={
                "font_size": f"{TEXT_PX}px",
                "font_weight": "800",
                "line_height": "1.35",
                "overflow_wrap": "anywhere",
            },
        ),
        rx.text(item["status_line"], style={"font_size": "22px", "color": COLOR["muted"]}),
        rx.cond(
            item["preview"] != "",
            rx.vstack(
                rx.text(S.words["preview_head"], style={"font_size": "20px", "font_weight": "700"}),
                rx.text(
                    item["preview"],
                    style={"font_size": "22px", "white_space": "pre-wrap", "line_height": "1.4"},
                ),
                spacing="1",
                align="start",
            ),
            rx.fragment(),
        ),
        rx.hstack(
            rx.cond(
                item["can_show"] != "",
                _button(S.words["show"], S.show(item["id"]), COLOR["green"], "#FFFFFF"),
                rx.fragment(),
            ),
            rx.cond(
                item["can_clear"] != "",
                _button(item["clear_label"], S.clear(item["id"]), COLOR["card"], COLOR["ink"]),
                rx.fragment(),
            ),
            spacing="4",
            wrap="wrap",
        ),
        style={
            "display": "flex",
            "flex_direction": "column",
            "gap": "10px",
            "width": "100%",
            "box_sizing": "border-box",
            "padding": "20px",
            "border_radius": "20px",
            "background": COLOR["card"],
            "border": f"3px solid {COLOR['border']}",
        },
    )


def _writing_box() -> rx.Component:
    return rx.vstack(
        rx.el.label(S.words["box_label"], html_for="cards-text", style={"font_size": "24px"}),
        rx.el.textarea(
            id="cards-text",
            max_length=MAX_CARD_CHARS,
            rows="3",
            style=_FIELD_STYLE,
        ),
        rx.el.label(S.words["lang_label"], html_for="cards-lang", style={"font_size": "24px"}),
        rx.el.select(
            rx.el.option(S.words["lang_auto"], value=""),
            rx.el.option(S.words["lang_te"], value="te"),
            rx.el.option(S.words["lang_hi"], value="hi"),
            rx.el.option(S.words["lang_en"], value="en"),
            rx.el.option(S.words["lang_sa"], value="sa"),
            id="cards-lang",
            style={**_FIELD_STYLE, "font_size": "24px"},
        ),
        _button(S.words["make"], S.make, COLOR["primary"], "#FFFFFF"),
        spacing="3",
        align="start",
        width="100%",
    )


def panel(token_key: str) -> rx.Component:
    """The box; `token_key` is the sessionStorage key of the page it sits on."""
    return rx.cond(
        S.show_panel,
        rx.vstack(
            rx.heading(
                S.words["heading"],
                as_="h2",
                style={"font_size": "28px", "color": COLOR["ink"], "margin": "0"},
            ),
            rx.cond(
                S.line != "",
                rx.text(S.line, style={"font_size": "24px", "line_height": "1.4"}),
                rx.fragment(),
            ),
            rx.cond(
                S.box_visible,
                rx.vstack(
                    rx.text(S.words["intro"], style={"font_size": "22px", "line_height": "1.4"}),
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
                    _writing_box(),
                    rx.foreach(S.cards, _card_row),
                    rx.text(S.delay_line, style={"font_size": "20px", "line_height": "1.4"}),
                    spacing="4",
                    align="start",
                    width="100%",
                ),
                rx.fragment(),
            ),
            spacing="3",
            align="start",
            width="100%",
            style={
                "box_sizing": "border-box",
                "padding": "20px",
                "border_radius": "20px",
                "border": f"3px solid {COLOR['ink']}",
                "background": COLOR["white"],
            },
        ),
        rx.fragment(),
    )


def mount(token_key: str) -> rx.Component:
    """What the page needs whether or not the box is shown: the clock that reads the cards, and
    the boot that says which token this page holds."""
    return rx.fragment(
        rx.moment(interval=REFRESH_MS, on_change=S.tick, style={"display": "none"}),
        rx.el.div(on_mount=S.boot(token_key), style={"display": "none"}),
        panel(token_key),
    )
