"""Bhajan karaoke sessions: the elders' page (`/sing`) and the organisers' page (`/sing-admin`).

Pages of their own, added with one `register(app)` line at the end of elder_app.py, plus one card
on the home screen (`home_card`). The screens are plain JavaScript (`assets/karaoke.js`,
`assets/karaoke_admin.js`, which loads `assets/karaoke_tap.js`) because the timing runs in the
browser every frame, against the gateway's `/karaoke/*` API; Reflex only serves the page and
hands the script its settings.

The elders' words are here in English, Hindi and Telugu, in one place for a native reader to
check: **the Hindi and Telugu were written by an AI assistant and have not been read by a native
speaker.** The admin page is English only, except its "tap to time" part (`tap_*` words,
assets/karaoke_tap.js), which has its own English / Hindi / Telugu switch: organisers who are
more at ease in Hindi or Telugu do the slow part, tapping along a whole song, in their language.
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
        "suggest_note": "A note or link (optional)",
        "suggest_send": "Send suggestion",
        "suggest_sent": "Thank you. The organisers will look at it.",
        "suggest_empty": "Please write the name of the bhajan.",
        "err_network": "No connection. Please check the network and try again.",
        "err_signin": "Please open the app from the home page first.",
        "err_audio": "The song could not be loaded. Please try again.",
        "err_generic": "Something went wrong. Please try again.",
        "nav": "Bhajan sessions",
        "tap_heading_new": "Make a song by tapping along",
        "tap_heading_edit": "Change the song: {title}",
        "tap_title": "Name of the bhajan",
        "tap_language": "Language it is sung in",
        "tap_lyrics": "Lyrics: one sung line on each line",
        "tap_lyrics_help": (
            "Write (3) at the end of a line that is sung 3 times. Write [ First "
            "words ... ] on a line of its own to sing an earlier line again."
        ),
        "tap_recording": "Recording of the lead singer",
        "tap_keep_recording": "Leave this empty to keep the current recording.",
        "tap_next": "Next: tap along",
        "tap_cancel": "Stop changing this song",
        "tap_how": (
            "Press Play. Each time the lead singer starts a line, tap the big "
            "button (or press Space). For a better 'your turn', keep holding it "
            "until the lead stops singing the line."
        ),
        "tap_play": "Play",
        "tap_pause": "Pause",
        "tap_button": "TAP: the line starts",
        "tap_progress": "Line {i} of {n}",
        "tap_next_line": "next line:",
        "tap_all_done": "Every line is timed. Preview it, then save.",
        "tap_undo": "Undo last tap",
        "tap_redo_from": "Tap again from here",
        "tap_play_first": "Press Play first.",
        "tap_preview": "Preview",
        "tap_play_from_start": "Play from the start",
        "tap_back_to_tap": "Back to tapping",
        "tap_back_to_lyrics": "Change the lyrics",
        "tap_save": "Save the song",
        "tap_saving": "Saving...",
        "tap_saved": "Saved: {title}",
        "tap_loading": "Loading the song...",
        "tap_err_title": "Please write the name of the bhajan.",
        "tap_err_lyrics": "Please write the lyrics.",
        "tap_err_repeat": "Line {n}: the number in ( ) must be from 1 to 20.",
        "tap_err_back": 'Line {n}: no earlier line starts with "{text}".',
        "tap_err_long": "Line {n} is too long.",
        "tap_err_recording": "Please choose the recording.",
        "tap_err_audio": "The recording could not be used. Please choose another file.",
        "tap_err_too_many": "Too many lines for one song (at most 200).",
        "tap_err_not_done": "Tap every line first ({i} of {n} done).",
        "tap_err_live": (
            "This song is in a session that is playing now, or has just ended. "
            "Please try again later."
        ),
        "tap_err_save": "Could not save. {why}",
        "tap_err_audio_save": "The lyrics were saved, but the recording was not. {why}",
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
        "suggest_note": "कोई बात या लिंक (चाहें तो)",
        "suggest_send": "सुझाव भेजें",
        "suggest_sent": "धन्यवाद। आयोजक इसे देखेंगे।",
        "suggest_empty": "कृपया भजन का नाम लिखें।",
        "err_network": "कनेक्शन नहीं है। नेटवर्क देखकर फिर से कोशिश करें।",
        "err_signin": "कृपया पहले मुख्य पेज से ऐप खोलें।",
        "err_audio": "भजन लोड नहीं हो पाया। फिर से कोशिश करें।",
        "err_generic": "कुछ गड़बड़ हो गई। फिर से कोशिश करें।",
        "nav": "भजन सत्र",
        "tap_heading_new": "साथ में टैप करके भजन बनाएँ",
        "tap_heading_edit": "भजन बदलें: {title}",
        "tap_title": "भजन का नाम",
        "tap_language": "भजन किस भाषा में गाया जाता है",
        "tap_lyrics": "बोल: हर पंक्ति में एक गाई जाने वाली पंक्ति",
        "tap_lyrics_help": (
            "जो पंक्ति 3 बार गाई जाती है, उसके अंत में (3) लिखें। पहले की पंक्ति "
            "दोबारा गाने के लिए अलग पंक्ति में [ पहले शब्द ... ] लिखें।"
        ),
        "tap_recording": "मुख्य गायक की रिकॉर्डिंग",
        "tap_keep_recording": "अभी वाली रिकॉर्डिंग रखनी हो तो इसे खाली छोड़ें।",
        "tap_next": "आगे: साथ में टैप करें",
        "tap_cancel": "यह भजन बदलना बंद करें",
        "tap_how": (
            "चलाएँ दबाएँ। जब भी मुख्य गायक कोई पंक्ति शुरू करें, बड़ा बटन दबाएँ (या "
            "Space)। 'अब आप गाएँ' और सही हो, इसके लिए गायक के पंक्ति खत्म करने तक "
            "बटन दबाए रखें।"
        ),
        "tap_play": "चलाएँ",
        "tap_pause": "रोकें",
        "tap_button": "टैप: पंक्ति शुरू",
        "tap_progress": "पंक्ति {i} / {n}",
        "tap_next_line": "अगली पंक्ति:",
        "tap_all_done": "हर पंक्ति का समय हो गया। देखें, फिर सहेजें।",
        "tap_undo": "आखिरी टैप हटाएँ",
        "tap_redo_from": "यहाँ से फिर टैप करें",
        "tap_play_first": "पहले चलाएँ दबाएँ।",
        "tap_preview": "देखें",
        "tap_play_from_start": "शुरू से चलाएँ",
        "tap_back_to_tap": "टैप करने पर वापस",
        "tap_back_to_lyrics": "बोल बदलें",
        "tap_save": "भजन सहेजें",
        "tap_saving": "सहेज रहे हैं...",
        "tap_saved": "सहेजा गया: {title}",
        "tap_loading": "भजन लोड हो रहा है...",
        "tap_err_title": "कृपया भजन का नाम लिखें।",
        "tap_err_lyrics": "कृपया बोल लिखें।",
        "tap_err_repeat": "पंक्ति {n}: ( ) में संख्या 1 से 20 तक होनी चाहिए।",
        "tap_err_back": 'पंक्ति {n}: पहले की कोई पंक्ति "{text}" से शुरू नहीं होती।',
        "tap_err_long": "पंक्ति {n} बहुत लंबी है।",
        "tap_err_recording": "कृपया रिकॉर्डिंग चुनें।",
        "tap_err_audio": "यह रिकॉर्डिंग नहीं चल पाई। कृपया दूसरी फ़ाइल चुनें।",
        "tap_err_too_many": "एक भजन के लिए बहुत सारी पंक्तियाँ हैं (ज़्यादा से ज़्यादा 200)।",
        "tap_err_not_done": "पहले हर पंक्ति पर टैप करें ({n} में से {i} हुईं)।",
        "tap_err_live": (
            "यह भजन ऐसे सत्र में है जो अभी चल रहा है या अभी-अभी खत्म हुआ है। थोड़ी देर बाद कोशिश करें।"
        ),
        "tap_err_save": "सहेजा नहीं जा सका। {why}",
        "tap_err_audio_save": "बोल सहेज लिए गए, पर रिकॉर्डिंग नहीं। {why}",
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
        "suggest_note": "ఏదైనా మాట లేదా లింక్ (ఐచ్ఛికం)",
        "suggest_send": "సూచన పంపండి",
        "suggest_sent": "ధన్యవాదాలు. నిర్వాహకులు చూస్తారు.",
        "suggest_empty": "దయచేసి భజన పేరు రాయండి.",
        "err_network": "కనెక్షన్ లేదు. నెట్‌వర్క్ చూసి మళ్ళీ ప్రయత్నించండి.",
        "err_signin": "దయచేసి ముందుగా హోమ్ పేజీ నుండి యాప్ తెరవండి.",
        "err_audio": "భజన లోడ్ కాలేదు. మళ్ళీ ప్రయత్నించండి.",
        "err_generic": "ఏదో తప్పు జరిగింది. మళ్ళీ ప్రయత్నించండి.",
        "nav": "భజన సత్రాలు",
        "tap_heading_new": "తట్టుతూ భజనను తయారు చేయండి",
        "tap_heading_edit": "భజనను మార్చండి: {title}",
        "tap_title": "భజన పేరు",
        "tap_language": "భజన పాడే భాష",
        "tap_lyrics": "సాహిత్యం: ప్రతి వరుసలో పాడే ఒక పంక్తి",
        "tap_lyrics_help": (
            "3 సార్లు పాడే పంక్తి చివర (3) రాయండి. ముందటి పంక్తిని మళ్ళీ పాడటానికి వేరే వరుసలో [ మొదటి పదాలు ... ] రాయండి."
        ),
        "tap_recording": "ముఖ్య గాయకుడి రికార్డింగ్",
        "tap_keep_recording": "ఇప్పటి రికార్డింగ్ ఉంచాలంటే దీన్ని ఖాళీగా వదలండి.",
        "tap_next": "తరువాత: తట్టండి",
        "tap_cancel": "ఈ భజనను మార్చడం ఆపండి",
        "tap_how": (
            "ప్లే నొక్కండి. ముఖ్య గాయకుడు పంక్తి మొదలుపెట్టిన ప్రతిసారీ పెద్ద "
            "బటన్‌ను తట్టండి (లేదా Space). 'ఇప్పుడు మీరు పాడండి' ఇంకా సరిగా "
            "ఉండటానికి, గాయకుడు పంక్తి ముగించే వరకు బటన్‌ను నొక్కి ఉంచండి."
        ),
        "tap_play": "ప్లే",
        "tap_pause": "ఆపండి",
        "tap_button": "తట్టండి: పంక్తి మొదలు",
        "tap_progress": "పంక్తి {i} / {n}",
        "tap_next_line": "తదుపరి పంక్తి:",
        "tap_all_done": "ప్రతి పంక్తికి సమయం అయింది. చూసి, తర్వాత సేవ్ చేయండి.",
        "tap_undo": "చివరి తట్టు తీసివేయండి",
        "tap_redo_from": "ఇక్కడి నుండి మళ్ళీ తట్టండి",
        "tap_play_first": "ముందు ప్లే నొక్కండి.",
        "tap_preview": "చూడండి",
        "tap_play_from_start": "మొదటి నుండి ప్లే",
        "tap_back_to_tap": "తట్టడానికి వెనక్కి",
        "tap_back_to_lyrics": "సాహిత్యం మార్చండి",
        "tap_save": "భజనను సేవ్ చేయండి",
        "tap_saving": "సేవ్ అవుతోంది...",
        "tap_saved": "సేవ్ అయింది: {title}",
        "tap_loading": "భజన లోడ్ అవుతోంది...",
        "tap_err_title": "దయచేసి భజన పేరు రాయండి.",
        "tap_err_lyrics": "దయచేసి సాహిత్యం రాయండి.",
        "tap_err_repeat": "పంక్తి {n}: ( ) లోని సంఖ్య 1 నుండి 20 వరకు ఉండాలి.",
        "tap_err_back": 'పంక్తి {n}: "{text}" తో మొదలయ్యే ముందటి పంక్తి లేదు.',
        "tap_err_long": "పంక్తి {n} చాలా పొడవుగా ఉంది.",
        "tap_err_recording": "దయచేసి రికార్డింగ్ ఎంచుకోండి.",
        "tap_err_audio": "ఈ రికార్డింగ్ వాడలేకపోయాం. దయచేసి వేరే ఫైల్ ఎంచుకోండి.",
        "tap_err_too_many": "ఒక భజనకు చాలా ఎక్కువ పంక్తులు (గరిష్ఠం 200).",
        "tap_err_not_done": "ముందు ప్రతి పంక్తిని తట్టండి ({n} లో {i} అయ్యాయి).",
        "tap_err_live": ("ఈ భజన ఇప్పుడు జరుగుతున్న లేదా ఇప్పుడే ముగిసిన సత్రంలో ఉంది. కొంతసేపటి తర్వాత ప్రయత్నించండి."),
        "tap_err_save": "సేవ్ కాలేదు. {why}",
        "tap_err_audio_save": "సాహిత్యం సేవ్ అయింది, కానీ రికార్డింగ్ కాలేదు. {why}",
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
        custom_attrs={"data-go": "1"},  # assets/ripple.js: push in, then open
        style={
            "min_width": "0",
            "display": "block",
            "text_decoration": "none",
        },
    )


def register(app: rx.App) -> None:
    app.add_page(karaoke_page, route=ROUTE, title="Bhajan sessions")
    app.add_page(karaoke_admin_page, route=ADMIN_ROUTE, title="Bhajan sessions: admin")
