"""/settings: text size, strong colours, language, read-aloud, quiet hours and notifications.

One page, one idea per card, big buttons. Every change is saved at once with `PATCH /me/settings`
(contracts/chat/users.py); there is no Save button to forget. Read-aloud and auto-play are also
written to the phone's `sat_prefs`, where the chat screen reads them (auto-play lives only there).

The language is shown and not changed: the app fixes it when it is first chosen, keeps the
phone's copy, and sends that back over any other value on the server. The browser scripts send the
member's id as the bearer token, the same way the app's other pages do (AUTH_MODE=legacy). After
a save the page calls `window.satApplyDisplay` (elder_app/display_prefs.py) so a new text size or
strong colours show at once, here and on every other page.

The four notification switches are saved and shown, but push does not read them yet: that is a
small change in the gateway's push code. The page says so in plain words.

The words are in Telugu, Hindi and English, in the member's own language. The Telugu and Hindi
have not been read by a native reader.
"""

from __future__ import annotations

import json
import os

import reflex as rx

ROUTE = "/settings"
TITLE = "SatSandesh settings"
GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")
BUTTON_MIN_HEIGHT = "72px"

LANGUAGES = [("te", "తెలుగు"), ("hi", "हिन्दी"), ("en", "English")]
TEXT_SIZES = [(100, "size_100"), (130, "size_130"), (160, "size_160"), (200, "size_200")]
NOTIFY_FIELDS = [
    ("notify_direct", "n_direct"),
    ("notify_circle", "n_circle"),
    ("notify_announcements", "n_announcements"),
    ("notify_satsang", "n_satsang"),
]

# key: (Telugu, Hindi, English)
WORDS: dict[str, tuple[str, str, str]] = {
    "title": ("సెట్టింగ్‌లు", "सेटिंग्स", "Settings"),
    "back": ("వెనుకకు", "वापस", "Back"),
    "text_size": ("అక్షరాల పరిమాణం", "अक्षरों का आकार", "Text size"),
    "size_100": ("సాధారణం", "सामान्य", "Normal"),
    "size_130": ("పెద్దది", "बड़ा", "Large"),
    "size_160": ("ఇంకా పెద్దది", "और बड़ा", "Larger"),
    "size_200": ("అతి పెద్దది", "सबसे बड़ा", "Largest"),
    "sample": (
        "మీ సందేశాలు ఇలా కనిపిస్తాయి.",
        "आपके संदेश ऐसे दिखेंगे।",
        "This is how your messages will look.",
    ),
    "contrast": ("గాఢమైన రంగులు", "गहरे रंग", "Strong colours"),
    "read_aloud": (
        "సందేశాలను చదివి వినిపించు",
        "संदेश पढ़कर सुनाएँ",
        "Read messages aloud",
    ),
    "data_saver": ("డేటా ఆదా", "डेटा बचत", "Data saver"),
    "data_saver_hint": (
        "వాయిస్ సందేశాలు మీరు ప్లే చేసినప్పుడే డౌన్‌లోడ్ అవుతాయి. ముందుగా ఏదీ లోడ్ కాదు. తక్కువ మొబైల్ డేటా వాడుతుంది.",
        "आवाज़ संदेश तभी डाउनलोड होंगे जब आप उन्हें चलाएँगे। पहले से कुछ लोड नहीं होगा। मोबाइल डेटा कम लगेगा।",
        "Voice messages are downloaded only when you play them, and nothing is loaded ahead. "
        "It uses less mobile data.",
    ),
    "language": ("భాష", "भाषा", "Language"),
    "language_fixed": (
        "మొదట ఎంచుకున్న భాష ఇదే. ఇది మారదు.",
        "यह भाषा शुरू में चुनी गई थी। यह बदलती नहीं।",
        "This language was chosen when you started. It stays.",
    ),
    "autoplay": (
        "కొత్త వాయిస్ సందేశాలను ఆటోమేటిక్‌గా ప్లే చేయి",
        "नए आवाज़ संदेश अपने आप चलाएँ",
        "Play new voice messages automatically",
    ),
    "quiet": ("నిశ్శబ్ద సమయం", "शांत समय", "Quiet hours"),
    "quiet_hint": (
        "ఈ సమయాల మధ్య శబ్దాలు, నోటిఫికేషన్లు ఉండవు.",
        "इन समयों के बीच कोई आवाज़ या सूचना नहीं आएगी।",
        "No sounds or alerts between these times.",
    ),
    "quiet_start": ("నుండి", "से", "From"),
    "quiet_end": ("వరకు", "तक", "Until"),
    "quiet_off": ("నిశ్శబ్ద సమయం వద్దు", "शांत समय नहीं", "No quiet hours"),
    "notify": ("ఇవి నాకు తెలియజేయండి", "मुझे इनकी सूचना दें", "Tell me about"),
    "n_direct": ("ఒకరి నుండి సందేశాలు", "एक व्यक्ति के संदेश", "Messages from one person"),
    "n_circle": ("గ్రూప్ సందేశాలు", "समूह के संदेश", "Group messages"),
    "n_announcements": ("ప్రకటనలు", "घोषणाएँ", "Announcements"),
    "n_satsang": ("సత్సంగ్ రిమైండర్లు", "सत्संग की याद", "Satsang reminders"),
    "notify_note": (
        "ఈ ఎంపికలు సేవ్ అవుతాయి. నోటిఫికేషన్లు త్వరలో వీటిని పాటిస్తాయి.",
        "ये चुनाव सहेजे जाते हैं। सूचनाएँ जल्द ही इन्हें मानेंगी।",
        "These choices are saved. Alerts will follow them soon.",
    ),
    "on": ("ఆన్", "चालू", "On"),
    "off": ("ఆఫ్", "बंद", "Off"),
    "my_data": ("నా వివరాలు", "मेरी जानकारी", "My data"),
    "my_data_hint": (
        "మీ వివరాల కాపీ తీసుకోండి, లేదా వాటిని తొలగించమని అడగండి.",
        "अपनी जानकारी की प्रति लें, या उसे हटाने के लिए कहें।",
        "Get a copy of your data, or ask for it to be erased.",
    ),
    "saving": ("సేవ్ అవుతోంది…", "सहेजा जा रहा है…", "Saving…"),
    "saved": ("సేవ్ అయ్యింది", "सहेजा गया", "Saved"),
    "error": (
        "సేవ్ కాలేదు. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "सहेजा नहीं जा सका। कृपया फिर कोशिश करें।",
        "That did not save. Please try again.",
    ),
    "invalid": (
        "ఈ సమయాలు సేవ్ కావు. దయచేసి మార్చండి.",
        "ये समय सहेजे नहीं जा सकते। कृपया बदलें।",
        "Those times cannot be saved. Please change them.",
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
_LOAD_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "signin";
    try {
        const resp = await fetch(__GATEWAY__ + "/me/settings", {
            headers: { Authorization: "Bearer " + id },
        });
        if (resp.status === 401 || resp.status === 403) return "signin";
        if (!resp.ok) return "";
        const settings = await resp.json();
        if (window.satApplyDisplay) window.satApplyDisplay(settings);
        let prefs = {};
        try { prefs = JSON.parse(localStorage.getItem("sat_prefs") || "{}"); } catch (e) {}
        return JSON.stringify({ ...settings, phone: prefs });
    } catch (e) {
        return "";
    }
})()
"""

# Returns the saved settings as JSON, or "error:<status>". Quiet hours only work for a member who
# has a time zone, so the phone's is sent too; if the gateway does not know that name (422), the
# rest is sent again without it, so a good change is not lost over a bad zone name.
_SAVE_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "error:signin";
    const body = __BODY__;
    let zone = null;
    try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (e) {}
    if (zone && __WITH_ZONE__) body.timezone = zone;
    const send = () => fetch(__GATEWAY__ + "/me/settings", {
        method: "PATCH",
        headers: { Authorization: "Bearer " + id, "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
    try {
        let resp = await send();
        if (resp.status === 422 && body.timezone) {
            delete body.timezone;
            resp = await send();
        }
        if (!resp.ok) return "error:" + resp.status;
        const settings = await resp.json();
        if (window.satApplyDisplay) window.satApplyDisplay(settings);
        if ("tts_on" in body) { __PREFS__({ tts: settings.tts_on }); }
        return JSON.stringify(settings);
    } catch (e) {
        return "error:network";
    }
})()
"""


# Change some of the phone's saved preferences and leave the rest (the language lock among them).
_PREFS_FN = """((changes) => {
    try {
        const prefs = JSON.parse(localStorage.getItem("sat_prefs") || "{}");
        localStorage.setItem("sat_prefs", JSON.stringify({ ...prefs, ...changes }));
    } catch (e) {}
    if (window.__satPrefs) Object.assign(window.__satPrefs, changes);
})"""


def prefs_js(changes: dict) -> str:
    return f"{_PREFS_FN}({json.dumps(changes)})"


def load_js() -> str:
    return _LOAD_JS.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))


def save_js(body: dict, *, with_zone: bool = False) -> str:
    return (
        _SAVE_JS.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))
        .replace("__PREFS__", _PREFS_FN)
        .replace("__BODY__", json.dumps(body))
        .replace("__WITH_ZONE__", "true" if with_zone else "false")
    )


def _hhmm(value: str | None) -> str:
    """The wire's "HH:MM:SS" as the time input's "HH:MM"; empty when unset."""
    return value[:5] if value else ""


def _wire(value: str) -> str | None:
    """The time input's "HH:MM" as the wire's "HH:MM:SS"; None (clear it) when empty."""
    return f"{value}:00" if value else None


# --- state ------------------------------------------------------------------------------------
class SettingsState(rx.State):
    lang: str = "en"
    font_scale: int = 100
    high_contrast: bool = False
    data_saver: bool = False
    tts_on: bool = True
    autoplay: bool = False
    quiet_start: str = ""
    quiet_end: str = ""
    notify_direct: bool = True
    notify_circle: bool = True
    notify_announcements: bool = True
    notify_satsang: bool = True
    # "", "wait", "saved", "error", "invalid" (quiet hours refused) or "signin"
    status: str = ""

    @rx.var
    def t(self) -> dict[str, str]:
        return words_for(self.lang)

    @rx.var
    def language_name(self) -> str:
        return dict(LANGUAGES).get(self.lang, "English")

    def load(self):
        return rx.call_script(load_js(), callback=SettingsState.on_loaded)

    def on_loaded(self, result: str):
        if result == "signin":
            self.status = "signin"
            return
        if not result:
            self.status = "error"
            return
        self._take(json.loads(result))

    def _take(self, settings: dict) -> None:
        phone = settings.get("phone") or {}
        # A language fixed on this phone wins over the server's, as in the rest of the app.
        fixed = phone.get("lang") if phone.get("locked") else None
        self.lang = fixed or settings.get("preferred_language") or self.lang
        if isinstance(phone.get("autoplay"), bool):
            self.autoplay = phone["autoplay"]
        self.font_scale = settings.get("font_scale", self.font_scale)
        self.high_contrast = settings.get("high_contrast", self.high_contrast)
        self.data_saver = settings.get("data_saver", self.data_saver)
        self.tts_on = settings.get("tts_on", self.tts_on)
        self.quiet_start = _hhmm(settings.get("quiet_hours_start"))
        self.quiet_end = _hhmm(settings.get("quiet_hours_end"))
        for field, _ in NOTIFY_FIELDS:
            setattr(self, field, settings.get(field, getattr(self, field)))

    def _save(self, body: dict, *, with_zone: bool = False):
        self.status = "wait"
        return rx.call_script(save_js(body, with_zone=with_zone), callback=SettingsState.on_saved)

    def on_saved(self, result: str):
        if result.startswith("{"):
            self._take(json.loads(result))
            self.status = "saved"
        elif result == "error:422":
            self.status = "invalid"
        elif result == "error:signin":
            self.status = "signin"
        else:
            self.status = "error"

    def pick_size(self, scale: int):
        self.font_scale = scale
        return self._save({"font_scale": scale})

    def toggle_contrast(self):
        self.high_contrast = not self.high_contrast
        return self._save({"high_contrast": self.high_contrast})

    def toggle_data_saver(self):
        self.data_saver = not self.data_saver
        return self._save({"data_saver": self.data_saver})

    def toggle_tts(self):
        self.tts_on = not self.tts_on
        return self._save({"tts_on": self.tts_on})

    def toggle_autoplay(self):
        """Kept on the phone only, as the app keeps it: the server has no such setting."""
        self.autoplay = not self.autoplay
        self.status = "saved"
        return rx.call_script(prefs_js({"autoplay": self.autoplay}))

    def toggle_notify(self, field: str):
        if field not in dict(NOTIFY_FIELDS):
            return None
        value = not getattr(self, field)
        setattr(self, field, value)
        return self._save({field: value})

    def set_quiet_start(self, value: str):
        self.quiet_start = value
        return self._save({"quiet_hours_start": _wire(value)}, with_zone=True)

    def set_quiet_end(self, value: str):
        self.quiet_end = value
        return self._save({"quiet_hours_end": _wire(value)}, with_zone=True)

    def clear_quiet(self):
        self.quiet_start = ""
        self.quiet_end = ""
        return self._save({"quiet_hours_start": None, "quiet_hours_end": None})


# --- the page ---------------------------------------------------------------------------------
INK, CREAM, CARD = "#2A2118", "#F7F0E3", "#FFFCF6"
GREEN, GREEN_TINT, BORDER, MUTED = "#2F5D50", "#EAF1EC", "#EADCC4", "#6E6047"


def _heading(key: str) -> rx.Component:
    return rx.heading(SettingsState.t[key], size="6", style={"color": INK})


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


def _choice(label, selected, on_click, **style) -> rx.Component:
    """One of a set of big buttons; the filled one is chosen, and a screen reader is told."""
    return rx.button(
        label,
        on_click=on_click,
        custom_attrs={"aria-pressed": rx.cond(selected, "true", "false")},
        style={
            "min_height": BUTTON_MIN_HEIGHT,
            "padding": "0 20px",
            "font_size": "1.3rem",
            "font_weight": "700",
            "border_radius": "18px",
            "cursor": "pointer",
            "background": rx.cond(selected, GREEN, CARD),
            "color": rx.cond(selected, "#FFFFFF", GREEN),
            "border": f"3px solid {GREEN}",
            **style,
        },
    )


def _switch(label_key: str, checked, on_click) -> rx.Component:
    """A whole-row on/off button: the words say On or Off, so colour is never the only signal."""
    return rx.button(
        rx.hstack(
            rx.text(
                SettingsState.t[label_key], style={"font_size": "1.3rem", "text_align": "left"}
            ),
            rx.spacer(),
            rx.text(
                rx.cond(checked, SettingsState.t["on"], SettingsState.t["off"]),
                style={"font_size": "1.3rem", "font_weight": "800"},
            ),
            width="100%",
            align="center",
        ),
        on_click=on_click,
        custom_attrs={"role": "switch", "aria-checked": rx.cond(checked, "true", "false")},
        style={
            "width": "100%",
            "min_height": BUTTON_MIN_HEIGHT,
            "padding": "0 20px",
            "border_radius": "18px",
            "cursor": "pointer",
            "background": rx.cond(checked, GREEN_TINT, CARD),
            "color": INK,
            "border": rx.cond(checked, f"3px solid {GREEN}", f"3px solid {BORDER}"),
        },
    )


def _time_field(label_key: str, value, on_change) -> rx.Component:
    return rx.vstack(
        rx.text(SettingsState.t[label_key], style={"font_size": "1.2rem", "color": MUTED}),
        rx.input(
            type="time",
            value=value,
            on_change=on_change,
            aria_label=SettingsState.t[label_key],
            style={"font_size": "1.5rem", "min_height": BUTTON_MIN_HEIGHT, "width": "100%"},
        ),
        spacing="1",
        align="start",
        width="100%",
    )


def _status_line() -> rx.Component:
    """What just happened, in words. A live region, so a screen reader says it."""
    return rx.box(
        rx.match(
            SettingsState.status,
            ("wait", rx.text(SettingsState.t["saving"])),
            ("saved", rx.text(SettingsState.t["saved"], style={"color": GREEN})),
            ("error", rx.text(SettingsState.t["error"], style={"color": "#9B2C1F"})),
            ("invalid", rx.text(SettingsState.t["invalid"], style={"color": "#9B2C1F"})),
            ("signin", rx.text(SettingsState.t["signin"], style={"color": "#9B2C1F"})),
            rx.fragment(),
        ),
        role="status",
        aria_live="polite",
        style={"font_size": "1.3rem", "font_weight": "700", "min_height": "2rem"},
    )


def page() -> rx.Component:
    return rx.box(
        rx.vstack(
            rx.link(
                SettingsState.t["back"],
                href="/",
                style={"font_size": "1.3rem", "font_weight": "700", "color": GREEN},
            ),
            rx.heading(SettingsState.t["title"], size="8", style={"color": INK}),
            _status_line(),
            _card(
                _heading("text_size"),
                rx.flex(
                    *[
                        _choice(
                            SettingsState.t[key],
                            SettingsState.font_scale == scale,
                            SettingsState.pick_size(scale),
                        )
                        for scale, key in TEXT_SIZES
                    ],
                    gap="12px",
                    wrap="wrap",
                ),
                rx.text(SettingsState.t["sample"], style={"font_size": "1.3rem", "color": INK}),
                _switch("contrast", SettingsState.high_contrast, SettingsState.toggle_contrast),
            ),
            _card(
                _heading("read_aloud"),
                _switch("read_aloud", SettingsState.tts_on, SettingsState.toggle_tts),
                _switch("autoplay", SettingsState.autoplay, SettingsState.toggle_autoplay),
            ),
            _card(
                _heading("data_saver"),
                rx.text(
                    SettingsState.t["data_saver_hint"],
                    style={"font_size": "1.2rem", "color": MUTED},
                ),
                _switch("data_saver", SettingsState.data_saver, SettingsState.toggle_data_saver),
            ),
            _card(
                _heading("language"),
                rx.text(SettingsState.language_name, style={"font_size": "1.6rem", "color": INK}),
                rx.text(
                    SettingsState.t["language_fixed"], style={"font_size": "1.1rem", "color": MUTED}
                ),
            ),
            _card(
                _heading("quiet"),
                rx.text(
                    SettingsState.t["quiet_hint"], style={"font_size": "1.2rem", "color": MUTED}
                ),
                _time_field(
                    "quiet_start", SettingsState.quiet_start, SettingsState.set_quiet_start
                ),
                _time_field("quiet_end", SettingsState.quiet_end, SettingsState.set_quiet_end),
                _choice(
                    SettingsState.t["quiet_off"],
                    (SettingsState.quiet_start == "") & (SettingsState.quiet_end == ""),
                    SettingsState.clear_quiet,
                    width="100%",
                ),
            ),
            _card(
                _heading("notify"),
                *[
                    _switch(key, getattr(SettingsState, field), SettingsState.toggle_notify(field))
                    for field, key in NOTIFY_FIELDS
                ],
                rx.text(
                    SettingsState.t["notify_note"], style={"font_size": "1.1rem", "color": MUTED}
                ),
            ),
            _card(
                _heading("my_data"),
                rx.text(
                    SettingsState.t["my_data_hint"], style={"font_size": "1.2rem", "color": MUTED}
                ),
                rx.link(
                    SettingsState.t["my_data"],
                    href="/mydata",
                    style={"font_size": "1.4rem", "font_weight": "800", "color": GREEN},
                ),
            ),
            spacing="5",
            align="start",
            style={"max_width": "640px", "margin": "0 auto", "padding": "24px 16px 64px"},
        ),
        on_mount=SettingsState.load,
        style={"min_height": "100vh", "background": CREAM, "color": INK},
    )
