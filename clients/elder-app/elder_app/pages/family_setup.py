"""/family-setup: a family member, on THEIR phone, sets an elder up and gets a QR (Week 13).

Five screens, one decision each: the name, an optional photo, the language, the circles, then the QR
the elder's phone scans with its normal camera (it opens /claim and signs in with one tap). The
whole wizard is browser JavaScript, `assets/family_setup.js`, drawing into one element: this file
only holds the words and hands them over. Identity is `localStorage["satsandesh_my_id"]` and the
language is `localStorage["sat_prefs"]`, as on the satsang pages.

**There is no Reflex State on this page, on purpose.** The sign-in code in the QR is a credential:
it stays in the browser's memory and is never put in State, a URL, storage or a log (pages/claim.py
does the same on the other side).

The Telugu and the Hindi below have NOT been read by a native speaker. They are written to match the
words the app already uses (సర్కిల్ / सर्कल, అడ్మిన్ / एडमिन) and need a reader before anyone relies
on them.
"""

from __future__ import annotations

import json

import reflex as rx

ROUTE = "/family-setup"
TITLE = "Set up someone new"
ROOT_ID = "family-setup-root"
SCRIPT_SRC = "/family_setup.js"

# Each language written in its OWN script, so the person being set up can choose for themselves.
LANGUAGE_NAMES = {"te": "తెలుగు", "hi": "हिन्दी", "en": "English"}

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "back": "Back",
        "next": "Next",
        "need_id": "Open the SatSandesh home page and join, then come back.",
        "loading": "One moment…",
        "no_circles": "You are not in any circle yet. Join a circle first, then set someone up.",
        "circles_failed": "Your circles did not load. Check the network and try again.",
        "try_again": "Try again",
        "name_q": "What is their name?",
        "name_label": "Name",
        "photo_q": "Add a photo?",
        "take": "Take a photo",
        "choose": "Choose a photo",
        "skip": "Skip",
        "take_again": "Take again",
        "use_photo": "Use this photo",
        "consent": "They agree to this photo, and know that people in their circles will see it.",
        "photo_bad": "That file is not a picture. Please try another.",
        "lang_q": "Which language is best for them?",
        "circles_q": "Which circles should they join?",
        "need_group": "Choose at least one group circle.",
        "make": "Make the code",
        "sending": "Please wait…",
        "qr_title": "Point the elder's phone camera at this",
        "qr_lasts": "This code works for {n} days.",
        "qr_lasts_short": "This code works for less than a day.",
        "new_code": "Make a new code",
        "another": "Set up another person",
        "photo_failed": "The photo did not go. Try again.",
        "photo_retry": "Try the photo again",
        "err_forbidden": "Only organisers can set someone up. Ask an admin.",
        "err_limit": "That is as many people as you can set up in a day. Try again tomorrow.",
        "err_network": "It did not go. Check your connection and press again.",
        "err_generic": "Something went wrong. Please press again.",
        "err_claim_gone": "This code was already used or has run out. Ask an admin for a new one.",
        "already_made": (
            "An earlier try had already made {name}. "
            "Anything you changed after it may not be saved."
        ),
        "mp_title": "My photo",
        "mp_none": "You have no photo yet.",
        "mp_change": "Change",
        "mp_remove": "Remove",
        "mp_seen": "People in your circles can see this photo.",
        "mp_err": "The photo did not change. Please try again.",
    },
    "te": {
        "back": "వెనుకకు",
        "next": "తదుపరి",
        "need_id": "సత్సందేశ్ హోమ్ పేజీ తెరిచి చేరండి, ఆపై తిరిగి రండి.",
        "loading": "ఒక్క క్షణం…",
        "no_circles": "మీరు ఇంకా ఏ సర్కిల్‌లోనూ లేరు. ముందు ఒక సర్కిల్‌లో చేరి, ఆపై ఇతరులను చేర్చండి.",
        "circles_failed": "మీ సర్కిల్‌లు తెరుచుకోలేదు. నెట్‌వర్క్ చూసి, మళ్లీ ప్రయత్నించండి.",
        "try_again": "మళ్లీ ప్రయత్నించండి",
        "name_q": "వారి పేరు ఏమిటి?",
        "name_label": "పేరు",
        "photo_q": "ఫోటో జోడించాలా?",
        "take": "ఫోటో తీయండి",
        "choose": "ఫోటో ఎంచుకోండి",
        "skip": "దాటవేయండి",
        "take_again": "మళ్లీ తీయండి",
        "use_photo": "ఈ ఫోటో వాడండి",
        "consent": "వారు ఈ ఫోటోకు ఒప్పుకున్నారు, వారి సర్కిల్‌లోని వారు దీన్ని చూస్తారని వారికి తెలుసు.",
        "photo_bad": "ఆ ఫైల్ ఫోటో కాదు. వేరొకటి ప్రయత్నించండి.",
        "lang_q": "వారికి ఏ భాష బాగుంటుంది?",
        "circles_q": "వారు ఏ సర్కిల్‌లలో చేరాలి?",
        "need_group": "కనీసం ఒక గ్రూప్ సర్కిల్‌ను ఎంచుకోండి.",
        "make": "కోడ్ చేయండి",
        "sending": "దయచేసి ఆగండి…",
        "qr_title": "పెద్దవారి ఫోన్ కెమెరాను దీని వైపు పెట్టండి",
        "qr_lasts": "ఈ కోడ్ {n} రోజులు పనిచేస్తుంది.",
        "qr_lasts_short": "ఈ కోడ్ ఒక రోజు కంటే తక్కువ సమయం పనిచేస్తుంది.",
        "new_code": "కొత్త కోడ్ చేయండి",
        "another": "ఇంకొకరిని చేర్చండి",
        "photo_failed": "ఫోటో వెళ్లలేదు. మళ్లీ ప్రయత్నించండి.",
        "photo_retry": "ఫోటోను మళ్లీ పంపండి",
        "err_forbidden": "నిర్వాహకులు మాత్రమే ఇతరులను చేర్చగలరు. అడ్మిన్‌ను అడగండి.",
        "err_limit": "ఒక రోజులో చేర్చగలిగేంత మందిని చేర్చారు. రేపు మళ్లీ ప్రయత్నించండి.",
        "err_network": "వెళ్లలేదు. కనెక్షన్ చూసి మళ్లీ నొక్కండి.",
        "err_generic": "ఏదో లోపం జరిగింది. దయచేసి మళ్లీ నొక్కండి.",
        "err_claim_gone": "ఈ కోడ్ ఇప్పటికే వాడబడింది లేదా గడువు ముగిసింది. కొత్తది కోసం అడ్మిన్‌ను అడగండి.",
        "already_made": "ఇంతకు ముందు ప్రయత్నంలోనే {name} ఖాతా తయారైంది. ఆ తర్వాత మీరు చేసిన మార్పులు సేవ్ కాకపోవచ్చు.",
        "mp_title": "నా ఫోటో",
        "mp_none": "మీకు ఇంకా ఫోటో లేదు.",
        "mp_change": "మార్చండి",
        "mp_remove": "తొలగించండి",
        "mp_seen": "మీ సర్కిల్‌లోని వారు ఈ ఫోటోను చూడగలరు.",
        "mp_err": "ఫోటో మారలేదు. దయచేసి మళ్లీ ప్రయత్నించండి.",
    },
    "hi": {
        "back": "पीछे",
        "next": "आगे",
        "need_id": "सत्संदेश का होम पेज खोलकर जुड़िए, फिर वापस आइए।",
        "loading": "एक पल…",
        "no_circles": "आप अभी किसी सर्कल में नहीं हैं। पहले किसी सर्कल से जुड़िए, फिर किसी को जोड़िए।",
        "circles_failed": "आपके सर्कल नहीं खुले। नेटवर्क देखकर फिर कोशिश कीजिए।",
        "try_again": "फिर कोशिश कीजिए",
        "name_q": "उनका नाम क्या है?",
        "name_label": "नाम",
        "photo_q": "फ़ोटो जोड़ें?",
        "take": "फ़ोटो खींचिए",
        "choose": "फ़ोटो चुनिए",
        "skip": "छोड़िए",
        "take_again": "फिर से खींचिए",
        "use_photo": "यही फ़ोटो रखिए",
        "consent": "वे इस फ़ोटो के लिए राज़ी हैं और जानते हैं कि उनके सर्कल के लोग इसे देखेंगे।",
        "photo_bad": "यह फ़ाइल फ़ोटो नहीं है। कृपया दूसरी चुनिए।",
        "lang_q": "उनके लिए कौन सी भाषा ठीक रहेगी?",
        "circles_q": "वे किन सर्कल से जुड़ें?",
        "need_group": "कम से कम एक ग्रुप सर्कल चुनिए।",
        "make": "कोड बनाइए",
        "sending": "कृपया रुकिए…",
        "qr_title": "बुज़ुर्ग के फ़ोन का कैमरा इस पर रखिए",
        "qr_lasts": "यह कोड {n} दिन तक चलेगा।",
        "qr_lasts_short": "यह कोड एक दिन से कम चलेगा।",
        "new_code": "नया कोड बनाइए",
        "another": "एक और व्यक्ति जोड़िए",
        "photo_failed": "फ़ोटो नहीं गई। फिर कोशिश कीजिए।",
        "photo_retry": "फ़ोटो फिर से भेजिए",
        "err_forbidden": "केवल आयोजक किसी को जोड़ सकते हैं। एडमिन से पूछिए।",
        "err_limit": "एक दिन में इतने ही लोग जोड़े जा सकते हैं। कल फिर कोशिश कीजिए।",
        "err_network": "नहीं गया। कनेक्शन देखकर फिर दबाइए।",
        "err_generic": "कुछ गड़बड़ हुई। कृपया फिर दबाइए।",
        "err_claim_gone": "यह कोड पहले ही इस्तेमाल हो चुका है या खत्म हो गया है। नया कोड एडमिन से माँगिए।",
        "already_made": (
            "पहले वाली कोशिश में ही {name} का खाता बन गया था। "
            "उसके बाद किए गए आपके बदलाव शायद सेव न हुए हों।"
        ),
        "mp_title": "मेरी फ़ोटो",
        "mp_none": "आपकी अभी कोई फ़ोटो नहीं है।",
        "mp_change": "बदलिए",
        "mp_remove": "हटाइए",
        "mp_seen": "आपके सर्कल के लोग यह फ़ोटो देख सकते हैं।",
        "mp_err": "फ़ोटो नहीं बदली। कृपया फिर कोशिश कीजिए।",
    },
}

_COLOR_KEYS = (
    "ink",
    "muted_ink",
    "saffron",
    "saffron_pressed",
    "deep_green",
    "green_tint",
    "green_ink",
    "card_cream",
    "cream_canvas",
    "warm_border",
)

BOOT_JS_TEMPLATE = """
(() => {
    const config = %(config)s;
    const run = () => window.SatFamily.%(entry)s(config);
    if (window.SatFamily) { run(); return "ok"; }
    const s = document.createElement("script");
    s.src = "%(src)s";
    s.onload = run;
    document.head.appendChild(s);
    return "ok";
})()
"""


def boot_config(root: str = ROOT_ID) -> dict:
    from elder_app.elder_app import COLOR, GATEWAY_PUBLIC_URL

    return {
        "root": root,
        "gateway": GATEWAY_PUBLIC_URL,
        "texts": TEXTS,
        "languages": LANGUAGE_NAMES,
        "colors": {key: COLOR[key] for key in _COLOR_KEYS},
    }


def boot_js(root: str = ROOT_ID, entry: str = "start") -> str:
    config = json.dumps(boot_config(root), ensure_ascii=False)
    return BOOT_JS_TEMPLATE % {"config": config, "entry": entry, "src": SCRIPT_SRC}


def frame(root_id: str, script: str) -> rx.Component:
    """One element for the script to draw in, on the app's own cream canvas."""
    from elder_app.elder_app import COLOR, FONT_LATIN

    return rx.box(
        # 180px below: the app's floating microphone button covers the bottom-left of every page,
        # and the last button of a tall screen must be able to scroll clear of it.
        rx.box(id=root_id, style={"padding": "16px 18px 180px"}),
        on_mount=rx.call_script(script),
        style={
            "min_height": "100vh",
            "max_width": "560px",
            "margin": "0 auto",
            "background": COLOR["cream_canvas"],
            "font_family": FONT_LATIN,
            "color": COLOR["ink"],
            "color_scheme": "light",
        },
    )


def page() -> rx.Component:
    return frame(ROOT_ID, boot_js())
