"""/mydata: a person's own data: download a copy, or ask to be erased (contracts/chat/mydata.py).

Reached from Settings. Two things, in big buttons and plain words:

  * **Download my data** saves one zip file with what SatSandesh holds about them: their profile,
    what they agreed to, the messages they sent, their circles, appeals, bhajan suggestions and
    questions, and their voice recordings. It holds nothing of anyone else's and no password or
    token.
  * **Ask to be erased** asks twice (the first press only opens the question), then sends the
    request, with a reason if they wish. A person at the organisation decides; the page shows
    "waiting", and if it is declined, the note written for them. They can take a waiting request
    back. When it is approved their account is closed, and the gateway says exactly that
    (`ACCOUNT_REMOVED_DETAIL`). Only on those words does the page say the data was removed and
    clear this phone's copy of the person's identity. Any other refusal clears nothing.

Both need a signed token. With the legacy sign-in the gateway refuses them
(`NEEDS_SIGN_IN_DETAIL`), and the page says they are not open yet instead of offering them.

The browser scripts send the member's id as the bearer token, as the app's other pages do
(AUTH_MODE=legacy). The Telugu and Hindi words have not been read by a native reader.
"""

from __future__ import annotations

import json
import os

import reflex as rx

from elder_app.pages.consent import phone_lang_js

ROUTE = "/mydata"
TITLE = "SatSandesh: my data"
GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")
BUTTON_MIN_HEIGHT = "72px"
# The gateway's words (contracts/chat/mydata.py); this app does not import the contracts.
ACCOUNT_REMOVED_DETAIL = "This account was removed"
NEEDS_SIGN_IN_DETAIL = "This needs a proper sign-in"

# key: (Telugu, Hindi, English)
WORDS: dict[str, tuple[str, str, str]] = {
    "title": ("నా వివరాలు", "मेरी जानकारी", "My data"),
    "later_title": ("ఇంకా అందుబాటులో లేదు", "अभी उपलब्ध नहीं है", "Not open yet"),
    "later": (
        "మీ వివరాలు డౌన్‌లోడ్ చేయడం, తొలగించమని అడగడం SatSandesh లో మరింత సురక్షితమైన లాగిన్ "
        "వచ్చాక వీలవుతుంది. ఇప్పుడే కావాలంటే, సంస్థలోని ఒక వ్యక్తితో మాట్లాడండి.",
        "अपनी जानकारी डाउनलोड करना और हटाने के लिए कहना तब हो सकेगा जब SatSandesh में ज़्यादा "
        "सुरक्षित साइन इन आ जाएगा। अभी चाहिए तो संस्था के किसी व्यक्ति से बात कीजिए।",
        "Downloading your data and asking to be erased will open when SatSandesh has a safer "
        "sign-in. If you need either now, please speak to a person at the organisation.",
    ),
    "back": ("వెనుకకు", "वापस", "Back"),
    "export_title": ("నా వివరాల కాపీ", "मेरी जानकारी की प्रति", "A copy of my data"),
    "export_hint": (
        "మీరు పంపిన సందేశాలు, మీ స్వర రికార్డింగ్‌లు, మీ సర్కిల్‌లు మరియు మీరు ఒప్పుకున్నవి ఒక ఫైల్‌లో వస్తాయి. "
        "ఇతరుల సందేశాలు ఉండవు.",
        "आपके भेजे संदेश, आपकी आवाज़ की रिकॉर्डिंग, आपके सर्कल और आपकी सहमति एक फ़ाइल में आएँगे। "
        "दूसरों के संदेश नहीं होंगे।",
        "One file with the messages you sent, your voice recordings, your circles and what you "
        "agreed to. Nobody else's messages are in it.",
    ),
    "export": ("నా వివరాలు డౌన్‌లోడ్ చేయండి", "मेरी जानकारी डाउनलोड करें", "Download my data"),
    "exported": ("ఫైల్ సేవ్ అయ్యింది", "फ़ाइल सहेज ली गई", "The file was saved"),
    "erase_title": ("నా వివరాలు తొలగించండి", "मेरी जानकारी हटाएँ", "Erase my data"),
    "erase_hint": (
        "మీరు రాసినవి మరియు చెప్పినవి శాశ్వతంగా తొలగిస్తారు, మీ ఖాతా మూసివేస్తారు. "
        "ఇది తిరిగి రాదు. సంస్థలోని ఒక వ్యక్తి దీన్ని చూసి నిర్ణయిస్తారు.",
        "आपने जो लिखा और कहा वह हमेशा के लिए हटा दिया जाएगा और आपका खाता बंद होगा। "
        "यह वापस नहीं आएगा। संस्था का एक व्यक्ति इसे देखकर तय करेगा।",
        "What you wrote and said is deleted for good and your account is closed. "
        "It cannot be brought back. A person at the organisation looks at it and decides.",
    ),
    "reason": (
        "కారణం (మీ ఇష్టం)",
        "कारण (आपकी इच्छा से)",
        "Your reason (if you wish)",
    ),
    "ask": ("తొలగించమని అడగండి", "हटाने के लिए कहें", "Ask to be erased"),
    "sure": (
        "మీరు ఖచ్చితంగా అడుగుతున్నారా? ఇది తిరిగి రాదు.",
        "क्या आप पक्का कहना चाहते हैं? यह वापस नहीं आएगा।",
        "Are you sure? This cannot be brought back.",
    ),
    "yes_ask": ("అవును, పంపండి", "हाँ, अनुरोध भेजें", "Yes, send my request"),
    "no_ask": ("వద్దు", "नहीं", "No"),
    "pending": (
        "మీ అభ్యర్థన వేచి ఉంది. ఒక వ్యక్తి దాన్ని చూస్తారు.",
        "आपका अनुरोध प्रतीक्षा में है। एक व्यक्ति इसे देखेगा।",
        "Your request is waiting. A person will look at it.",
    ),
    "withdraw": ("అభ్యర్థన వెనక్కి తీసుకోండి", "अनुरोध वापस लें", "Take my request back"),
    "withdrawn": (
        "అభ్యర్థన వెనక్కి తీసుకున్నాము. మీ వివరాలు అలాగే ఉన్నాయి.",
        "अनुरोध वापस ले लिया गया। आपकी जानकारी वैसी ही है।",
        "Your request was taken back. Your data stays as it is.",
    ),
    "declined": (
        "మీ అభ్యర్థన ఇప్పుడు ఆమోదించబడలేదు. వారు రాసింది:",
        "आपका अनुरोध अभी स्वीकार नहीं किया गया। उन्होंने लिखा:",
        "Your request was not approved. They wrote:",
    ),
    "asked": (
        "అభ్యర్థన పంపబడింది.",
        "अनुरोध भेज दिया गया।",
        "Your request was sent.",
    ),
    "removed": (
        "మీ వివరాలు తొలగించబడ్డాయి మరియు మీ ఖాతా మూసివేయబడింది. మళ్ళీ వాడాలంటే సత్సందేశ్‌ను కొత్తగా తెరవండి.",
        "आपकी जानकारी हटा दी गई है और आपका खाता बंद हो गया है। "
        "फिर से इस्तेमाल करने के लिए SatSandesh नए सिरे से खोलिए।",
        "Your data was erased and your account is closed. To use SatSandesh again, open it afresh.",
    ),
    "open_again": ("కొత్తగా తెరవండి", "नए सिरे से खोलें", "Open afresh"),
    "working": ("ఒక్క నిమిషం…", "एक मिनट…", "One moment…"),
    "error": (
        "అది కాలేదు. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "यह नहीं हो सका। कृपया फिर कोशिश करें।",
        "That did not work. Please try again.",
    ),
    "signin": (
        "ముందుగా సత్సందేశ్ తెరిచి లాగిన్ అవ్వండి.",
        "पहले SatSandesh खोलकर साइन इन करें।",
        "Please open SatSandesh and sign in first.",
    ),
}
LANG_INDEX = {"te": 0, "hi": 1, "en": 2}


def words_for(lang: str) -> dict[str, str]:
    index = LANG_INDEX.get(lang, 2)
    return {key: texts[index] for key, texts in WORDS.items()}


# --- the browser scripts ----------------------------------------------------------------------
# What is the state of this person's request? JSON of the request ({status, decision_note, ...}),
# {"status": "none"}, "removed" (their account is closed), "later" (not open with this sign-in),
# "signin", or "" (could not be asked).
_LOAD_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "signin";
    try {
        const resp = await fetch(__GATEWAY__ + "/me/erasure-request", {
            headers: { Authorization: "Bearer " + id },
        });
        if (resp.status === 401 || resp.status === 403) {
            // Which refusal it is decides everything: only one of them means the account is gone.
            const detail = await resp.json().then((body) => body.detail, () => "");
            if (resp.status === 401 && detail === __GONE__) return __REMOVED__;
            if (resp.status === 403 && detail === __NOT_YET__) return "later";
            return "signin";
        }
        if (resp.status === 404) return '{"status":"none"}';
        if (!resp.ok) return "";
        return JSON.stringify(await resp.json());
    } catch (e) {
        return "";
    }
})()
"""

# Send the request. The request as JSON, or "error". A 409 means one is already waiting.
_ASK_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "error";
    const reason = __REASON__.trim();
    try {
        const resp = await fetch(__GATEWAY__ + "/me/erasure-request", {
            method: "POST",
            headers: { Authorization: "Bearer " + id, "Content-Type": "application/json" },
            body: JSON.stringify({ reason: reason || null }),
        });
        if (resp.status === 409) {
            const current = await fetch(__GATEWAY__ + "/me/erasure-request", {
                headers: { Authorization: "Bearer " + id },
            });
            if (!current.ok) return "error";
            return JSON.stringify(await current.json());
        }
        if (!resp.ok) return "error";
        return JSON.stringify(await resp.json());
    } catch (e) {
        return "error";
    }
})()
"""

_WITHDRAW_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "error";
    try {
        const resp = await fetch(__GATEWAY__ + "/me/erasure-request", {
            method: "DELETE",
            headers: { Authorization: "Bearer " + id },
        });
        if (!resp.ok) return "error";
        return JSON.stringify(await resp.json());
    } catch (e) {
        return "error";
    }
})()
"""

# Save the export as a file on the phone. "ok" or "error".
_EXPORT_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "error";
    try {
        const resp = await fetch(__GATEWAY__ + "/me/export/archive", {
            headers: { Authorization: "Bearer " + id },
        });
        if (!resp.ok) return "error";
        const url = URL.createObjectURL(await resp.blob());
        const link = document.createElement("a");
        link.href = url;
        link.download = "satsandesh-my-data.zip";
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
        return "ok";
    } catch (e) {
        return "error";
    }
})()
"""

# This phone's copy of who the person was: after an erasure the app starts fresh.
_FORGET_JS = """
(() => {
    for (const key of ["satsandesh_my_id", "satsandesh_my_name", "satsandesh_contacts",
                       "satsandesh_tour_done"]) {
        localStorage.removeItem(key);
    }
    return "ok";
})()
"""


def _fill(script: str) -> str:
    return (
        script.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))
        .replace("__GONE__", json.dumps(ACCOUNT_REMOVED_DETAIL))
        .replace("__NOT_YET__", json.dumps(NEEDS_SIGN_IN_DETAIL))
        .replace("__REMOVED__", json.dumps("removed"))
    )


def load_js() -> str:
    return _fill(_LOAD_JS)


def ask_js(reason: str) -> str:
    return _fill(_ASK_JS).replace("__REASON__", json.dumps(reason))


def withdraw_js() -> str:
    return _fill(_WITHDRAW_JS)


def export_js() -> str:
    return _fill(_EXPORT_JS)


def forget_js() -> str:
    return _fill(_FORGET_JS)


# --- state ------------------------------------------------------------------------------------
class MyDataState(rx.State):
    lang: str = "en"
    # "none", "pending", "declined", "withdrawn", or "removed" (their account is closed)
    request: str = "none"
    decision_note: str = ""
    reason: str = ""
    confirming: bool = False
    # "", "working", "exported", "asked", "error", "signin"
    status: str = ""
    loaded: bool = False
    not_open: bool = False  # this sign-in may neither download nor ask

    @rx.var
    def t(self) -> dict[str, str]:
        return words_for(self.lang)

    @rx.var
    def can_ask(self) -> bool:
        return self.request in ("none", "declined", "withdrawn")

    def load(self):
        return rx.call_script(phone_lang_js(), callback=MyDataState.on_lang)

    def on_lang(self, language: str):
        self.lang = language if language in LANG_INDEX else "en"
        return rx.call_script(load_js(), callback=MyDataState.on_loaded)

    def on_loaded(self, result: str):
        self.loaded = True
        self.not_open = result == "later"
        if self.not_open:
            self.status = ""
            return None
        if result == "signin":
            self.status = "signin"
            return None
        if result == "removed":
            self.request, self.confirming, self.status = "removed", False, ""
            return rx.call_script(forget_js())
        if not result:
            self.status = "error"
            return None
        self._take(json.loads(result))
        return None

    def _take(self, request: dict) -> None:
        self.request = request.get("status", "none")
        self.decision_note = request.get("decision_note") or ""

    def set_reason(self, value: str):
        self.reason = value

    def start_export(self):
        self.status = "working"
        return rx.call_script(export_js(), callback=MyDataState.on_exported)

    def on_exported(self, result: str):
        self.status = "exported" if result == "ok" else "error"

    def open_confirm(self):
        self.confirming = True

    def close_confirm(self):
        self.confirming = False

    def send_request(self):
        """The second press. The first only opened the question."""
        if not self.confirming or not self.can_ask:
            return None
        self.status = "working"
        return rx.call_script(ask_js(self.reason), callback=MyDataState.on_asked)

    def on_asked(self, result: str):
        self.confirming = False
        if result == "error" or not result:
            self.status = "error"
            return
        self._take(json.loads(result))
        self.reason = ""
        self.status = "asked"

    def withdraw(self):
        if self.request != "pending":
            return None
        self.status = "working"
        return rx.call_script(withdraw_js(), callback=MyDataState.on_withdrawn)

    def on_withdrawn(self, result: str):
        if result == "error" or not result:
            self.status = "error"
            return
        self._take(json.loads(result))
        self.status = ""

    def open_afresh(self):
        return rx.redirect("/")


# --- the page ---------------------------------------------------------------------------------
INK, CREAM, CARD = "#2A2118", "#F7F0E3", "#FFFCF6"
GREEN, BORDER, MUTED, RED = "#2F5D50", "#EADCC4", "#6E6047", "#9B2C1F"


def _card(*children: rx.Component) -> rx.Component:
    return rx.vstack(
        *children,
        spacing="3",
        align="start",
        style={
            "width": "100%",
            "padding": "20px",
            "background": CARD,
            "border": f"1px solid {BORDER}",
            "border_radius": "20px",
        },
    )


def _button(label, on_click, *, primary: bool = True, **extra) -> rx.Component:
    return rx.button(
        label,
        on_click=on_click,
        style={
            "width": "100%",
            "min_height": BUTTON_MIN_HEIGHT,
            "padding": "0 20px",
            "font_size": "1.3rem",
            "font_weight": "800",
            "border_radius": "18px",
            "cursor": "pointer",
            "background": GREEN if primary else CARD,
            "color": "#FFFFFF" if primary else GREEN,
            "border": f"3px solid {GREEN}",
        },
        **extra,
    )


def _heading(key: str) -> rx.Component:
    return rx.heading(MyDataState.t[key], size="6", style={"color": INK})


def _hint(content) -> rx.Component:
    return rx.text(content, style={"font_size": "1.2rem", "color": MUTED})


def _status_line() -> rx.Component:
    return rx.box(
        rx.match(
            MyDataState.status,
            ("working", rx.text(MyDataState.t["working"])),
            ("exported", rx.text(MyDataState.t["exported"], style={"color": GREEN})),
            ("asked", rx.text(MyDataState.t["asked"], style={"color": GREEN})),
            ("error", rx.text(MyDataState.t["error"], style={"color": RED})),
            ("signin", rx.text(MyDataState.t["signin"], style={"color": RED})),
            rx.fragment(),
        ),
        role="status",
        aria_live="polite",
        style={"font_size": "1.3rem", "font_weight": "700", "min_height": "2rem"},
    )


def _ask_card() -> rx.Component:
    return _card(
        _heading("erase_title"),
        _hint(MyDataState.t["erase_hint"]),
        rx.match(
            MyDataState.request,
            ("withdrawn", rx.text(MyDataState.t["withdrawn"], style={"font_size": "1.3rem"})),
            (
                "declined",
                rx.vstack(
                    rx.text(MyDataState.t["declined"], style={"font_size": "1.3rem"}),
                    rx.text(
                        MyDataState.decision_note,
                        custom_attrs={"data-decision-note": "true"},
                        style={
                            "font_size": "1.3rem",
                            "font_style": "italic",
                            "overflow_wrap": "anywhere",
                        },
                    ),
                    align="start",
                ),
            ),
            rx.fragment(),
        ),
        rx.cond(
            MyDataState.request == "pending",
            rx.vstack(
                rx.text(
                    MyDataState.t["pending"], style={"font_size": "1.4rem", "font_weight": "800"}
                ),
                _button(MyDataState.t["withdraw"], MyDataState.withdraw, primary=False),
                width="100%",
                align="start",
            ),
            rx.cond(
                MyDataState.confirming,
                rx.vstack(
                    rx.input(
                        value=MyDataState.reason,
                        on_change=MyDataState.set_reason,
                        placeholder=MyDataState.t["reason"],
                        aria_label=MyDataState.t["reason"],
                        max_length=500,
                        style={"font_size": "1.3rem", "min_height": "64px", "width": "100%"},
                    ),
                    rx.text(
                        MyDataState.t["sure"],
                        style={"font_size": "1.4rem", "font_weight": "800", "color": RED},
                    ),
                    _button(MyDataState.t["yes_ask"], MyDataState.send_request),
                    _button(MyDataState.t["no_ask"], MyDataState.close_confirm, primary=False),
                    width="100%",
                    align="start",
                ),
                _button(MyDataState.t["ask"], MyDataState.open_confirm),
            ),
        ),
    )


def _removed() -> rx.Component:
    return _card(
        rx.text(MyDataState.t["removed"], style={"font_size": "1.5rem", "line_height": "1.5"}),
        _button(MyDataState.t["open_again"], MyDataState.open_afresh),
    )


def page() -> rx.Component:
    return rx.box(
        rx.vstack(
            rx.link(
                MyDataState.t["back"],
                href="/settings",
                style={"font_size": "1.3rem", "font_weight": "700", "color": GREEN},
            ),
            rx.heading(MyDataState.t["title"], size="8", style={"color": INK}),
            _status_line(),
            rx.cond(
                MyDataState.request == "removed",
                _removed(),
                # Nothing is offered until the gateway has said what this sign-in may do.
                rx.cond(
                    MyDataState.loaded,
                    rx.cond(
                        MyDataState.not_open,
                        _card(
                            _heading("later_title"),
                            _hint(MyDataState.t["later"]),
                        ),
                        rx.fragment(
                            _card(
                                _heading("export_title"),
                                _hint(MyDataState.t["export_hint"]),
                                _button(MyDataState.t["export"], MyDataState.start_export),
                            ),
                            _ask_card(),
                        ),
                    ),
                    rx.fragment(),
                ),
            ),
            spacing="5",
            align="start",
            style={"max_width": "640px", "margin": "0 auto", "padding": "24px 16px 64px"},
        ),
        on_mount=MyDataState.load,
        style={"min_height": "100vh", "background": CREAM, "color": INK},
    )
