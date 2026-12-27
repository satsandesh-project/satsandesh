"""/agree: the first-run screen that says, in plain words and aloud, what SatSandesh does with
what a person writes and says, and asks them to agree (contracts/chat/consent.py).

What a person sees: the words in their own language, a big **Listen** button that reads them out in
a voice, and a big **Agree** button (the wording itself says "press Agree"). Nothing is ticked for
them and nothing is agreed by opening the page. The voice is fetched only when they
press Listen (one file, on tap, never on its own), so it costs nothing on a slow connection until
it is wanted. If the voice is not available the page says so and the words stay readable; if the
words themselves are our own spare ones (the service that makes them was down) they are shown the
same way, with no voice.

Who sees it: the main page (elder_app.py) asks `GET /me/consent` once a person has a name, and sends
them here if they have not agreed to the current wording yet. That includes everyone who joined
before this existed. If that check cannot be made (no network), nothing is blocked: the check is
made again the next time the app opens. The gateway does not refuse people who have not agreed
yet; that is a later switch.

The page reads the language the person fixed on this phone (`sat_prefs`), and falls back to
English. The browser scripts send the member's id as the bearer token, as the app's other pages do
(AUTH_MODE=legacy), and the page reads and writes only that member's own agreement.

The Telugu and Hindi words of this screen have not been read by a native reader, and neither have
the consent words the gateway makes: both must be before real use.
"""

from __future__ import annotations

import json
import os

import reflex as rx

# Not "/consent": behind Caddy the app and the gateway share one address, and `GET /consent` is the
# gateway's (the wording).
ROUTE = "/agree"
TITLE = "SatSandesh: before you start"
GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")
BUTTON_MIN_HEIGHT = "80px"

# key: (Telugu, Hindi, English)
WORDS: dict[str, tuple[str, str, str]] = {
    "title": ("ప్రారంభించే ముందు", "शुरू करने से पहले", "Before you start"),
    "listen": ("వినండి", "सुनें", "Listen"),
    "agree": ("అంగీకరిస్తున్నాను", "सहमत हूँ", "Agree"),
    "hint": (
        "కొనసాగడానికి “అంగీకరిస్తున్నాను” నొక్కండి.",
        "आगे बढ़ने के लिए “सहमत हूँ” दबाइए।",
        "To go on, press “Agree”.",
    ),
    "loading": ("తెరుస్తోంది…", "खुल रहा है…", "Opening…"),
    "saving": ("సేవ్ అవుతోంది…", "सहेजा जा रहा है…", "Saving…"),
    "error": (
        "తెరవలేకపోయాము. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "खोल नहीं सके। कृपया फिर कोशिश करें।",
        "We could not open this. Please try again.",
    ),
    "retry": ("మళ్ళీ ప్రయత్నించండి", "फिर कोशिश करें", "Try again"),
    "save_error": (
        "సేవ్ కాలేదు. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "सहेजा नहीं जा सका। कृपया फिर कोशिश करें।",
        "That did not save. Please try again.",
    ),
    "audio_error": (
        "వినిపించలేకపోయాము. మీరు అక్షరాలు చదవవచ్చు.",
        "सुना नहीं सके। आप पढ़ सकते हैं।",
        "We could not play the voice. You can read the words.",
    ),
    "no_voice": (
        "ఇప్పుడు వాయిస్ అందుబాటులో లేదు. దయచేసి అక్షరాలు చదవండి.",
        "अभी आवाज़ उपलब्ध नहीं है। कृपया पढ़ें।",
        "The voice is not ready now. Please read the words.",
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
# The language this person fixed on this phone: "te", "hi" or "en".
_PHONE_LANG = """(() => {
    try {
        const prefs = JSON.parse(localStorage.getItem("sat_prefs") || "{}");
        return ["te", "hi", "en"].indexOf(prefs.lang) !== -1 ? prefs.lang : "en";
    } catch (e) { return "en"; }
})()"""

# Has this person agreed to the current wording? "yes", "needed", or "" when it could not be asked.
_CHECK_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "";
    try {
        const resp = await fetch(__GATEWAY__ + "/me/consent", {
            headers: { Authorization: "Bearer " + id },
        });
        if (!resp.ok) return "";
        const status = await resp.json();
        return status.accepted ? "yes" : "needed";
    } catch (e) {
        return "";
    }
})()
"""

# The wording to show, as JSON ({language, text, audio (a path on the gateway, or ""), degraded,
# version}); "yes" when this person
# has already agreed (so the page just goes home); "signin"; or "" when it could not be had.
_LOAD_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "signin";
    const headers = { Authorization: "Bearer " + id };
    try {
        let resp = await fetch(__GATEWAY__ + "/me/consent", { headers });
        if (resp.status === 401 || resp.status === 403) return "signin";
        if (!resp.ok) return "";
        if ((await resp.json()).accepted) return "yes";
        const lang = __LANG__;
        resp = await fetch(__GATEWAY__ + "/consent?language=" + encodeURIComponent(lang), {
            headers,
        });
        if (!resp.ok) return "";
        const out = await resp.json();
        return JSON.stringify({
            version: out.version,
            language: out.language,
            text: out.text,
            audio: out.audio_url || "",
            degraded: !!out.degraded,
        });
    } catch (e) {
        return "";
    }
})()
"""

# Fetch the voice now (a person pressed Listen) and play it from the start. "ok", or "error".
# Only one is kept: a second press stops the first.
_PLAY_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "error";
    try {
        if (window.__consentAudio) {
            window.__consentAudio.pause();
            URL.revokeObjectURL(window.__consentAudioUrl);
            window.__consentAudio = null;
        }
        const resp = await fetch(__GATEWAY__ + __PATH__, {
            headers: { Authorization: "Bearer " + id },
        });
        if (!resp.ok) return "error";
        const url = URL.createObjectURL(await resp.blob());
        const audio = new Audio(url);
        window.__consentAudio = audio;
        window.__consentAudioUrl = url;
        audio.addEventListener("ended", () => URL.revokeObjectURL(url));
        await audio.play();
        return "ok";
    } catch (e) {
        return "error";
    }
})()
"""

# Agree to this version, in this language. "ok", "stale" (the wording changed since the page was
# opened: load it again) or "error".
_ACCEPT_JS = """
(async () => {
    const id = localStorage.getItem("satsandesh_my_id") || "";
    if (!id) return "error";
    try {
        const resp = await fetch(__GATEWAY__ + "/me/consent", {
            method: "POST",
            headers: { Authorization: "Bearer " + id, "Content-Type": "application/json" },
            body: JSON.stringify({ version: __VERSION__, language: __LANG__ }),
        });
        if (resp.status === 409) return "stale";
        return resp.ok ? "ok" : "error";
    } catch (e) {
        return "error";
    }
})()
"""


def _gateway(script: str) -> str:
    return script.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))


def phone_lang_js() -> str:
    return _PHONE_LANG


def check_js() -> str:
    """For the main page: "needed" when this person has not agreed; anything else leaves them be."""
    return _gateway(_CHECK_JS)


def load_js() -> str:
    return _gateway(_LOAD_JS).replace("__LANG__", _PHONE_LANG)


def play_js(path: str) -> str:
    """`path` is the `audio_url` the gateway gave with the words, not one made up here."""
    return _gateway(_PLAY_JS).replace("__PATH__", json.dumps(path))


def accept_js(version: str, language: str) -> str:
    return (
        _gateway(_ACCEPT_JS)
        .replace("__VERSION__", json.dumps(version))
        .replace("__LANG__", json.dumps(language))
    )


# --- state ------------------------------------------------------------------------------------
class ConsentState(rx.State):
    lang: str = "en"  # the language of this screen's own words
    text_language: str = "en"  # the language the consent text came back in
    version: str = ""
    text: str = ""
    audio_path: str = ""
    # "loading", "ready", "error", "signin", "saving", "save_error", "audio_error"
    status: str = "loading"

    @rx.var
    def t(self) -> dict[str, str]:
        return words_for(self.lang)

    @rx.var
    def has_voice(self) -> bool:
        return self.audio_path != ""

    @rx.var
    def is_ready(self) -> bool:
        return self.status in ("ready", "audio_error", "save_error")

    def load(self):
        self.status = "loading"
        return rx.call_script(phone_lang_js(), callback=ConsentState.on_lang)

    def on_lang(self, language: str):
        self.lang = language if language in LANG_INDEX else "en"
        return rx.call_script(load_js(), callback=ConsentState.on_loaded)

    def on_loaded(self, result: str):
        if result == "yes":
            return rx.redirect("/")
        if result == "signin":
            self.status = "signin"
            return None
        if not result:
            self.status = "error"
            return None
        wording = json.loads(result)
        self.version = wording["version"]
        self.text_language = wording["language"]
        self.text = wording["text"]
        self.audio_path = wording["audio"] or ""
        self.status = "ready"
        return None

    def listen(self):
        if not self.audio_path:
            self.status = "audio_error"
            return None
        return rx.call_script(play_js(self.audio_path), callback=ConsentState.on_played)

    def on_played(self, result: str):
        self.status = "ready" if result == "ok" else "audio_error"

    def agree(self):
        if self.status == "saving" or not self.version:
            return None
        self.status = "saving"
        return rx.call_script(
            accept_js(self.version, self.text_language), callback=ConsentState.on_agreed
        )

    def on_agreed(self, result: str):
        if result == "ok":
            return rx.redirect("/")
        if result == "stale":
            # the wording changed while this page was open: show the new one, do not agree to it
            return self.load()
        self.status = "save_error"
        return None


# --- the page ---------------------------------------------------------------------------------
INK, CREAM, CARD = "#2A2118", "#F7F0E3", "#FFFCF6"
GREEN, BORDER, MUTED, RED = "#2F5D50", "#EADCC4", "#6E6047", "#9B2C1F"


def _big_button(label, on_click, *, primary: bool, **extra) -> rx.Component:
    return rx.button(
        label,
        on_click=on_click,
        style={
            "width": "100%",
            "min_height": BUTTON_MIN_HEIGHT,
            "padding": "0 24px",
            "font_size": "1.5rem",
            "font_weight": "800",
            "border_radius": "20px",
            "cursor": "pointer",
            "background": GREEN if primary else CARD,
            "color": "#FFFFFF" if primary else GREEN,
            "border": f"3px solid {GREEN}",
        },
        **extra,
    )


def _message() -> rx.Component:
    """What is going on, in words. A live region, so a screen reader says it."""
    return rx.box(
        rx.match(
            ConsentState.status,
            ("loading", rx.text(ConsentState.t["loading"])),
            ("saving", rx.text(ConsentState.t["saving"])),
            ("error", rx.text(ConsentState.t["error"], style={"color": RED})),
            ("save_error", rx.text(ConsentState.t["save_error"], style={"color": RED})),
            ("audio_error", rx.text(ConsentState.t["audio_error"], style={"color": RED})),
            ("signin", rx.text(ConsentState.t["signin"], style={"color": RED})),
            rx.fragment(),
        ),
        role="status",
        aria_live="polite",
        style={"font_size": "1.3rem", "font_weight": "700", "min_height": "2rem"},
    )


def _wording() -> rx.Component:
    return rx.vstack(
        rx.text(
            ConsentState.text,
            custom_attrs={"data-consent-text": "true"},
            style={
                "font_size": "1.5rem",
                "line_height": "1.6",
                "color": INK,
                "white_space": "pre-wrap",
                "overflow_wrap": "anywhere",
            },
        ),
        rx.cond(
            ConsentState.has_voice,
            _big_button(ConsentState.t["listen"], ConsentState.listen, primary=False),
            rx.text(ConsentState.t["no_voice"], style={"font_size": "1.2rem", "color": MUTED}),
        ),
        _big_button(
            ConsentState.t["agree"],
            ConsentState.agree,
            primary=True,
            disabled=ConsentState.status == "saving",
        ),
        rx.text(ConsentState.t["hint"], style={"font_size": "1.2rem", "color": MUTED}),
        spacing="4",
        align="start",
        style={
            "width": "100%",
            "padding": "20px",
            "background": CARD,
            "border": f"1px solid {BORDER}",
            "border_radius": "20px",
        },
    )


def page() -> rx.Component:
    return rx.box(
        rx.vstack(
            rx.heading(ConsentState.t["title"], size="8", style={"color": INK}),
            _message(),
            rx.cond(
                ConsentState.is_ready | (ConsentState.status == "saving"),
                _wording(),
                rx.cond(
                    ConsentState.status == "error",
                    _big_button(ConsentState.t["retry"], ConsentState.load, primary=True),
                    rx.fragment(),
                ),
            ),
            spacing="5",
            align="start",
            style={"max_width": "640px", "margin": "0 auto", "padding": "24px 16px 64px"},
        ),
        on_mount=ConsentState.load,
        style={"min_height": "100vh", "background": CREAM, "color": INK},
    )
