"""/claim: a new member scans the admin's QR and signs their phone in with one button.

The QR is `<app>/claim#claim=<code>` (console Members page). The button's browser script posts the
code to `POST /onboarding/claim` (contracts/chat/claims.py) and stores the member's id, name and
language where the app already keeps them, then opens the app. It stores the user id, not the
returned token, because the app uses its id as its token; this works with AUTH_MODE=legacy only.
The code stays in the browser and never enters State. The language is unknown until the code is
redeemed, so the words are shown in Telugu, Hindi and English together. The Telugu and Hindi
have not been read by a native reader.
"""

import json
import os

import reflex as rx

ROUTE = "/claim"
TITLE = "SatSandesh sign in"
GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")
BUTTON_MIN_HEIGHT = "112px"

WORDS = {
    "welcome": ("సత్సందేశ్‌కు స్వాగతం", "सत्संदेश में आपका स्वागत है", "Welcome to SatSandesh"),
    "button": ("ప్రవేశించండి", "प्रवेश करें", "Sign in"),
    "wait": ("దయచేసి ఆగండి…", "कृपया रुकिए…", "Please wait…"),
    "gone": (
        "ఈ కోడ్ పనిచేయదు. కొత్త కోడ్ అడగండి.",
        "यह कोड काम नहीं करता। नया कोड माँगिए।",
        "This code does not work. Please ask for a new one.",
    ),
    "retry": (
        "ఇప్పుడు కుదరలేదు. మళ్ళీ నొక్కండి.",
        "अभी नहीं हो सका। फिर से दबाइए।",
        "That did not work just now. Please press again.",
    ),
}

_SIGN_IN_JS = """
(async () => {
    const match = /^#claim=([A-Za-z0-9_-]{16,128})$/.exec(location.hash);
    if (!match) return "gone";
    try {
        const resp = await fetch(__GATEWAY__ + "/onboarding/claim", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ claim_code: match[1] }),
        });
        if (resp.status === 410 || resp.status === 422) return "gone";
        if (!resp.ok) return "retry";
        const who = await resp.json();
        localStorage.setItem("satsandesh_my_id", who.user_id);
        localStorage.setItem("satsandesh_my_name", who.display_name);
        if (["te", "hi", "en"].includes(who.language)) {
            localStorage.setItem("sat_prefs", JSON.stringify({ lang: who.language, locked: true }));
        }
        history.replaceState(null, "", location.pathname);
        location.assign("/");
        return "ok";
    } catch (e) {
        return "retry";
    }
})()
"""


def sign_in_js() -> str:
    return _SIGN_IN_JS.replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))


class ClaimState(rx.State):
    status: str = ""  # "", "wait", "gone" or "retry"

    def sign_in(self):
        if self.status == "wait":  # a second tap must not spend the single-use code twice
            return None
        self.status = "wait"
        return rx.call_script(sign_in_js(), callback=ClaimState.on_result)

    def on_result(self, result: str):
        self.status = "" if result == "ok" else result


def words(key: str) -> rx.Component:
    te, hi, en = WORDS[key]
    return rx.vstack(
        rx.text(te, lang="te", style={"font_size": "28px", "font_weight": "700"}),
        rx.text(hi, lang="hi", style={"font_size": "24px"}),
        rx.text(en, lang="en", style={"font_size": "22px"}),
        align="center",
        spacing="1",
        style={"text_align": "center"},
    )


def page() -> rx.Component:
    return rx.box(
        rx.vstack(
            words("welcome"),
            rx.button(
                words("button"),
                on_click=ClaimState.sign_in,
                disabled=ClaimState.status == "wait",
                style={
                    "width": "100%",
                    "height": "auto",
                    "min_height": BUTTON_MIN_HEIGHT,
                    "padding": "16px",
                    "border_radius": "24px",
                    "cursor": "pointer",
                    "background": "#8A3E0F",
                    "color": "#FFFFFF",
                },
            ),
            rx.box(
                rx.match(
                    ClaimState.status,
                    ("wait", words("wait")),
                    ("gone", words("gone")),
                    ("retry", words("retry")),
                    rx.fragment(),
                ),
                role="status",
                width="100%",
            ),
            align="center",
            spacing="6",
            style={"max_width": "560px", "margin": "0 auto", "padding": "48px 16px"},
        ),
        style={"min_height": "100vh", "background": "#F7F0E3", "color": "#2A2118"},
    )
