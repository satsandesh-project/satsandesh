"""Bhajan karaoke sessions: the elders' page (`/sing`) and the organisers' page (`/sing-admin`).

Pages of their own, added with one `register(app)` line at the end of elder_app.py, plus one card
on the home screen (`home_card`). The screens are plain JavaScript (`assets/karaoke.js`,
`assets/karaoke_admin.js`) because the timing runs in the browser every frame, against the
gateway's `/karaoke/*` API; Reflex only serves the page and hands the script its settings.

The elders' words are here in English, Hindi and Telugu, in one place for a native reader to
check: **the Hindi and Telugu were written by an AI assistant and have not been read by a native
speaker.** The admin page is English only.
"""

import json

import reflex as rx

ROUTE = "/sing"
ADMIN_ROUTE = "/sing-admin"

TEXTS = {
    "en": {
        "title": "Bhajan sessions",
        "back": "Back",
        "none": "No bhajan session is coming up right now.",
        "live_now": "On now",
        "starts": "Starts",
        "song": "song",
        "songs": "songs",
        "join": "Join",
        "leave": "Leave the session",
        "loading": "Getting the songs ready...",
        "starts_in": "Starts in",
        "listen_lead": "Listen to the lead",
        "your_turn": "Your turn: sing it back!",
        "lead": "Lead",
        "everyone": "Everyone",
        "next": "Next:",
        "next_song": "Next song is coming...",
        "ended": "Session complete. Hari Om",
        "cancelled": "This session was cancelled.",
        "tap_sound": "Tap to hear the bhajan",
        "suggest_title": "Suggest a bhajan",
        "suggest_hint": "Tell the organisers which bhajan you would like in a session.",
        "suggest_name": "Name of the bhajan",
        "suggest_note": "A note (optional)",
        "suggest_send": "Send suggestion",
        "suggest_sent": "Thank you. The organisers will look at it.",
        "suggest_empty": "Please write the name of the bhajan.",
        "err_network": "No connection. Please check the network and try again.",
        "err_signin": "Please open the app from the home page first.",
        "err_audio": "The song could not be loaded. Please try again.",
        "err_generic": "Something went wrong. Please try again.",
        "nav": "Bhajan sessions",
    },
    "hi": {
        "title": "भजन सत्र",
        "back": "वापस",
        "none": "अभी कोई भजन सत्र नहीं है।",
        "live_now": "अभी चल रहा है",
        "starts": "शुरू",
        "song": "भजन",
        "songs": "भजन",
        "join": "जुड़ें",
        "leave": "सत्र छोड़ें",
        "loading": "भजन तैयार हो रहे हैं...",
        "starts_in": "शुरू होगा",
        "listen_lead": "मुख्य गायक को सुनें",
        "your_turn": "अब आप गाएँ!",
        "lead": "मुख्य गायक",
        "everyone": "सब मिलकर",
        "next": "आगे:",
        "next_song": "अगला भजन आ रहा है...",
        "ended": "सत्र पूरा हुआ। हरि ॐ",
        "cancelled": "यह सत्र रद्द हो गया।",
        "tap_sound": "भजन सुनने के लिए दबाएँ",
        "suggest_title": "भजन सुझाएँ",
        "suggest_hint": "बताइए कि आप किसी सत्र में कौन-सा भजन चाहते हैं।",
        "suggest_name": "भजन का नाम",
        "suggest_note": "कोई बात (चाहें तो)",
        "suggest_send": "सुझाव भेजें",
        "suggest_sent": "धन्यवाद। आयोजक इसे देखेंगे।",
        "suggest_empty": "कृपया भजन का नाम लिखें।",
        "err_network": "कनेक्शन नहीं है। नेटवर्क देखकर फिर से कोशिश करें।",
        "err_signin": "कृपया पहले मुख्य पेज से ऐप खोलें।",
        "err_audio": "भजन लोड नहीं हो पाया। फिर से कोशिश करें।",
        "err_generic": "कुछ गड़बड़ हो गई। फिर से कोशिश करें।",
        "nav": "भजन सत्र",
    },
    "te": {
        "title": "భజన సత్రాలు",
        "back": "వెనక్కి",
        "none": "ప్రస్తుతం భజన సత్రం ఏదీ లేదు.",
        "live_now": "ఇప్పుడు జరుగుతోంది",
        "starts": "ప్రారంభం",
        "song": "భజన",
        "songs": "భజనలు",
        "join": "చేరండి",
        "leave": "సత్రం నుండి వెళ్ళండి",
        "loading": "భజనలు సిద్ధమవుతున్నాయి...",
        "starts_in": "ప్రారంభానికి",
        "listen_lead": "ముఖ్య గాయకుడిని వినండి",
        "your_turn": "ఇప్పుడు మీరు పాడండి!",
        "lead": "ముఖ్య గాయకుడు",
        "everyone": "అందరూ",
        "next": "తదుపరి:",
        "next_song": "తదుపరి భజన వస్తోంది...",
        "ended": "సత్రం పూర్తయింది. హరి ఓం",
        "cancelled": "ఈ సత్రం రద్దు చేయబడింది.",
        "tap_sound": "భజన వినడానికి నొక్కండి",
        "suggest_title": "భజన సూచించండి",
        "suggest_hint": "ఏ భజన కావాలో నిర్వాహకులకు చెప్పండి.",
        "suggest_name": "భజన పేరు",
        "suggest_note": "ఏదైనా మాట (ఐచ్ఛికం)",
        "suggest_send": "సూచన పంపండి",
        "suggest_sent": "ధన్యవాదాలు. నిర్వాహకులు చూస్తారు.",
        "suggest_empty": "దయచేసి భజన పేరు రాయండి.",
        "err_network": "కనెక్షన్ లేదు. నెట్‌వర్క్ చూసి మళ్ళీ ప్రయత్నించండి.",
        "err_signin": "దయచేసి ముందుగా హోమ్ పేజీ నుండి యాప్ తెరవండి.",
        "err_audio": "భజన లోడ్ కాలేదు. మళ్ళీ ప్రయత్నించండి.",
        "err_generic": "ఏదో తప్పు జరిగింది. మళ్ళీ ప్రయత్నించండి.",
        "nav": "భజన సత్రాలు",
    },
}

_COLOR_KEYS = ("ink", "muted_ink", "deep_green", "green_tint", "green_ink", "card_cream")

BOOT_JS_TEMPLATE = """
(() => {
    const config = %(config)s;
    const run = () => window.%(global)s.start(config);
    if (window.%(global)s) { run(); return "ok"; }
    const s = document.createElement("script");
    s.src = "%(src)s";
    s.onload = run;
    document.head.appendChild(s);
    return "ok";
})()
"""


def boot_config() -> dict:
    from elder_app.elder_app import COLOR, GATEWAY_PUBLIC_URL

    return {
        "gateway": GATEWAY_PUBLIC_URL,
        "colors": {key: COLOR[key] for key in _COLOR_KEYS},
        "texts": TEXTS,
    }


def boot_js(global_name: str = "SatKaraoke", src: str = "/karaoke.js") -> str:
    config = json.dumps(boot_config(), ensure_ascii=False)
    return BOOT_JS_TEMPLATE % {"config": config, "global": global_name, "src": src}


def _frame(root_id: str, script: str) -> rx.Component:
    from elder_app.elder_app import COLOR, FONT_LATIN

    return rx.box(
        rx.box(id=root_id, style={"padding": "16px 18px 32px"}),
        on_mount=rx.call_script(script),
        style={
            "min_height": "100vh",
            "max_width": "640px",
            "margin": "0 auto",
            "background": COLOR["cream_canvas"],
            "font_family": FONT_LATIN,
            "color": COLOR["ink"],
            "color_scheme": "light",
        },
    )


def karaoke_page() -> rx.Component:
    return _frame("karaoke-root", boot_js())


def karaoke_admin_page() -> rx.Component:
    return _frame("karaoke-admin-root", boot_js("SatKaraokeAdmin", "/karaoke_admin.js"))


def home_card() -> rx.Component:
    """The way into the sessions: a picture tile with its name under it, as big as the Chats and
    Group chats tiles, shown beside the "Your ID" card on Home. The whole tile is the link."""
    from elder_app.elder_app import COLOR, State

    label = rx.match(
        State.language,
        ("hi", TEXTS["hi"]["nav"]),
        ("te", TEXTS["te"]["nav"]),
        TEXTS["en"]["nav"],
    )
    return rx.link(
        rx.image(
            src="/bhajan_icon.png",
            alt=label,
            style={
                "width": "100%",
                "aspect_ratio": "1 / 1",
                "display": "block",
                "border_radius": "20%",
                "object_fit": "cover",
                "overflow": "hidden",
            },
        ),
        rx.text(
            label,
            style={
                "margin_top": "8px",
                "text_align": "center",
                "font_weight": "700",
                "font_size": "1.2rem",
                "line_height": "1.2",
                "color": COLOR["ink"],
            },
        ),
        href=ROUTE,
        title=label,
        aria_label=label,
        style={
            "min_width": "0",
            "display": "block",
            "text_decoration": "none",
        },
    )


def register(app: rx.App) -> None:
    app.add_page(karaoke_page, route=ROUTE, title="Bhajan sessions")
    app.add_page(karaoke_admin_page, route=ADMIN_ROUTE, title="Bhajan sessions: admin")
