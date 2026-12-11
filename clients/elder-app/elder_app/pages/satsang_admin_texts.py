"""The satsang admin page's words, in English, Telugu and Hindi (Week 10, OPEN_QUESTIONS #47).

One place for every sentence the page shows, so a native reader can read them all in one sitting and
a test can hold the three languages to the same keys and the same placeholders.

**No native reader has read the Telugu or the Hindi.** Both were written by the author of this code,
who is not a native reader of either, in the plain words the elder app already uses (satsang,
speaker, ...). They are a first draft to be corrected, not a finished translation: a test can check
that a text exists, is in the right script and keeps its `{placeholders}`, and cannot check that it
is good.

`{title}` is a satsang's title and `{status}` an HTTP status code. Keys that start `status_` are the
badge on a satsang, `f_` a failure sentence, `n_` a notice after something worked.
"""

from __future__ import annotations

LANGUAGES = ("en", "te", "hi")

# Each language in its own script, so a person who cannot read the page's current language can still
# find their own (the same rule as the elder app's language screen).
NATIVE_NAMES = {"en": "English", "te": "తెలుగు", "hi": "हिन्दी"}

# BCP 47 tag for the dates in the list (the browser formats them).
LOCALES = {"en": "en-IN", "te": "te-IN", "hi": "hi-IN"}

_EN = {
    "title": "Satsang admin",
    "lang_label": "Language",
    "sign_out": "Sign out",
    "sign_in_title": "Sign in",
    "sign_in_body": (
        "Paste your administrator token. It stays in this browser tab only and is forgotten "
        "when you close the tab."
    ),
    "token_label": "Administrator token",
    "use_token": "Use this token",
    "secret_title": "This is a secret",
    "secret_warn": (
        "Anyone who has it can broadcast as the speaker. Show it only to the speaker, "
        "do not send it in a chat or take a picture of it, and hide it as soon as it is copied."
    ),
    "secret_for": "For: ",
    "secret_note": (
        "The address below contains the key. It is shown once and cannot be looked up "
        "again: if it is lost, get a new key (the old one then stops working)."
    ),
    "show": "Show",
    "hide": "Hide",
    "copy": "Copy address",
    "saved_hide": "I have saved it: hide",
    "hidden_msg": "Hidden for safety. Get a new key if you still need one.",
    "schedule_title": "Schedule a satsang",
    "title_label": "Title",
    "speaker_pick_label": "Speaker",
    "speaker_pick_help": "Choose from the people who have an account here.",
    "pick_none": "Choose a speaker…",
    "speaker_type_label": "Speaker's user id",
    "speaker_type_help": "The long code that identifies the speaker.",
    "speaker_note_forbidden": (
        "Only an administrator can see the list of people, so type the speaker's user id."
    ),
    "speaker_note_failed": "The list of people could not be loaded, so type the speaker's user id.",
    "when_label": "Date and time",
    "when_help": "In this device's own time zone.",
    "schedule_btn": "Schedule satsang",
    "mykey_title": "I am the speaker",
    "mykey_body": (
        "Paste the code of your satsang to get a new stream key. The old key stops working at "
        "once. Only the satsang's own speaker, or an administrator, can do this."
    ),
    "code_label": "Satsang code",
    "mykey_btn": "Get a new stream key",
    "upcoming_title": "Upcoming and live",
    "past_title": "Past",
    "none_upcoming": "Nothing is scheduled.",
    "none_past": "Nothing yet.",
    "speaker_colon": "Speaker: ",
    "code_colon": "Code: ",
    "end_btn": "End this satsang",
    "newkey_btn": "Get a new key",
    "cancel_btn": "Cancel",
    "yes_end": "Yes, end it",
    "yes_cancel": "Yes, cancel it",
    "no_keep": "No, keep it",
    "confirm_end": "End “{title}” for everyone who is listening?",
    "confirm_cancel": "Cancel “{title}”? It will not take place.",
    "status_live": "LIVE NOW",
    "status_scheduled": "Scheduled",
    "status_ended": "Ended",
    "status_cancelled": "Cancelled",
    "f_no_token": "Please sign in first: paste your administrator token.",
    "f_empty": "Paste your administrator token first.",
    "f_network": "Could not reach the server. Check the connection and try again.",
    "f_title": "Give the satsang a title of 1 to 120 characters.",
    "f_speaker_id": (
        "The speaker must be given as a user id: a long code of letters, digits and dashes."
    ),
    "f_speaker_pick": "Choose the speaker from the list.",
    "f_when": "Choose a date and time for the satsang.",
    "f_session": "That is not a session id. Paste the whole code.",
    "f_copy": "Could not copy. Press Show and copy the address by hand.",
    "f_401": "Your token was not accepted. Sign in again with a fresh token.",
    "f_403": "This token is not for an administrator or moderator.",
    "f_sched_404": "No such speaker. Check the user id.",
    "f_sched_past": "That start time is in the past. Choose a later time.",
    "f_sched_422": "Please check the title, speaker and time.",
    "f_key_404": "No such satsang, or it is not yours.",
    "f_key_409": (
        "This satsang is already live, finished or cancelled, so it cannot have a new key."
    ),
    "f_act_404": "No such satsang.",
    "f_end_409": "This satsang cannot be ended: it is not live.",
    "f_cancel_409": "This satsang cannot be cancelled: it is no longer waiting to start.",
    "f_server": "Something went wrong on the server (code {status}). Try again in a moment.",
    "n_scheduled": "Scheduled “{title}”. Copy its stream address below now: it is shown once.",
    "n_scheduled_nokey": (
        "Scheduled “{title}”, but its stream key could not be shown. Use “Get a new key” for it."
    ),
    "n_newkey": "A new key is ready below. The old one no longer works.",
    "n_newkey_nokey": "A new key was made but could not be shown. Ask for another.",
    "n_copied": "Address copied. Paste it into the broadcasting app.",
    "n_ended": "The satsang has been ended.",
    "n_cancelled": "The satsang has been cancelled.",
}

_TE = {
    "title": "సత్సంగ నిర్వహణ",
    "lang_label": "భాష",
    "sign_out": "సైన్ అవుట్",
    "sign_in_title": "సైన్ ఇన్",
    "sign_in_body": ("మీ అడ్మినిస్ట్రేటర్ టోకెన్‌ను అతికించండి. ఇది ఈ బ్రౌజర్ ట్యాబ్‌లో మాత్రమే ఉంటుంది; ట్యాబ్ మూసివేస్తే మర్చిపోతుంది."),
    "token_label": "అడ్మినిస్ట్రేటర్ టోకెన్",
    "use_token": "ఈ టోకెన్ ఉపయోగించండి",
    "secret_title": "ఇది రహస్యం",
    "secret_warn": (
        "ఇది ఉన్నవారెవరైనా వక్తగా ప్రసారం చేయగలరు. వక్తకు మాత్రమే చూపించండి, చాట్‌లో పంపవద్దు, "
        "ఫోటో తీయవద్దు, కాపీ చేసిన వెంటనే దాచండి."
    ),
    "secret_for": "ఎవరి కోసం: ",
    "secret_note": (
        "కింది చిరునామాలో కీ ఉంది. ఇది ఒక్కసారి మాత్రమే చూపబడుతుంది, మళ్లీ చూడలేరు: పోతే కొత్త కీ తీసుకోండి (పాత కీ పనిచేయదు)."
    ),
    "show": "చూపించు",
    "hide": "దాచు",
    "copy": "చిరునామా కాపీ చేయండి",
    "saved_hide": "నేను సేవ్ చేసుకున్నాను: దాచు",
    "hidden_msg": "భద్రత కోసం దాచబడింది. ఇంకా అవసరమైతే కొత్త కీ తీసుకోండి.",
    "schedule_title": "సత్సంగాన్ని షెడ్యూల్ చేయండి",
    "title_label": "శీర్షిక",
    "speaker_pick_label": "వక్త",
    "speaker_pick_help": "ఇక్కడ ఖాతా ఉన్నవారి నుండి ఎంచుకోండి.",
    "pick_none": "వక్తను ఎంచుకోండి…",
    "speaker_type_label": "వక్త యూజర్ ఐడి",
    "speaker_type_help": "వక్తను గుర్తించే పొడవైన కోడ్.",
    "speaker_note_forbidden": ("ప్రజల జాబితాను అడ్మినిస్ట్రేటర్ మాత్రమే చూడగలరు, కాబట్టి వక్త యూజర్ ఐడి టైప్ చేయండి."),
    "speaker_note_failed": "ప్రజల జాబితా లోడ్ కాలేదు, కాబట్టి వక్త యూజర్ ఐడి టైప్ చేయండి.",
    "when_label": "తేదీ మరియు సమయం",
    "when_help": "ఈ పరికరం సొంత టైమ్ జోన్‌లో.",
    "schedule_btn": "సత్సంగాన్ని షెడ్యూల్ చేయండి",
    "mykey_title": "నేను వక్తను",
    "mykey_body": (
        "కొత్త స్ట్రీమ్ కీ కోసం మీ సత్సంగ కోడ్‌ను అతికించండి. పాత కీ వెంటనే పనిచేయదు. "
        "ఆ సత్సంగ వక్త లేదా అడ్మినిస్ట్రేటర్ మాత్రమే ఇది చేయగలరు."
    ),
    "code_label": "సత్సంగ కోడ్",
    "mykey_btn": "కొత్త స్ట్రీమ్ కీ తీసుకోండి",
    "upcoming_title": "రాబోయేవి మరియు ప్రత్యక్షం",
    "past_title": "గతం",
    "none_upcoming": "ఏదీ షెడ్యూల్ కాలేదు.",
    "none_past": "ఇంకా ఏదీ లేదు.",
    "speaker_colon": "వక్త: ",
    "code_colon": "కోడ్: ",
    "end_btn": "ఈ సత్సంగాన్ని ముగించండి",
    "newkey_btn": "కొత్త కీ తీసుకోండి",
    "cancel_btn": "రద్దు చేయండి",
    "yes_end": "అవును, ముగించు",
    "yes_cancel": "అవును, రద్దు చేయి",
    "no_keep": "లేదు, ఉంచు",
    "confirm_end": "“{title}” సత్సంగాన్ని వింటున్న అందరికీ ముగించాలా?",
    "confirm_cancel": "“{title}” సత్సంగాన్ని రద్దు చేయాలా? అది జరగదు.",
    "status_live": "ఇప్పుడు ప్రత్యక్షం",
    "status_scheduled": "షెడ్యూల్ అయింది",
    "status_ended": "ముగిసింది",
    "status_cancelled": "రద్దు అయింది",
    "f_no_token": "దయచేసి ముందు సైన్ ఇన్ చేయండి: మీ అడ్మినిస్ట్రేటర్ టోకెన్‌ను అతికించండి.",
    "f_empty": "ముందు మీ అడ్మినిస్ట్రేటర్ టోకెన్‌ను అతికించండి.",
    "f_network": "సర్వర్‌ను చేరుకోలేకపోయాము. కనెక్షన్ చూసి మళ్లీ ప్రయత్నించండి.",
    "f_title": "సత్సంగానికి 1 నుండి 120 అక్షరాల శీర్షిక ఇవ్వండి.",
    "f_speaker_id": ("వక్తను యూజర్ ఐడి రూపంలో ఇవ్వాలి: అక్షరాలు, అంకెలు, గీతలతో ఉన్న పొడవైన కోడ్."),
    "f_speaker_pick": "జాబితా నుండి వక్తను ఎంచుకోండి.",
    "f_when": "సత్సంగానికి తేదీ మరియు సమయం ఎంచుకోండి.",
    "f_session": "ఇది సత్సంగ కోడ్ కాదు. పూర్తి కోడ్‌ను అతికించండి.",
    "f_copy": "కాపీ చేయలేకపోయాము. “చూపించు” నొక్కి చిరునామాను చేతితో కాపీ చేయండి.",
    "f_401": "మీ టోకెన్ అంగీకరించబడలేదు. కొత్త టోకెన్‌తో మళ్లీ సైన్ ఇన్ చేయండి.",
    "f_403": "ఈ టోకెన్ అడ్మినిస్ట్రేటర్ లేదా మోడరేటర్‌ది కాదు.",
    "f_sched_404": "అలాంటి వక్త లేరు. యూజర్ ఐడి సరిచూడండి.",
    "f_sched_past": "ఆ ప్రారంభ సమయం గడిచిపోయింది. తర్వాతి సమయం ఎంచుకోండి.",
    "f_sched_422": "దయచేసి శీర్షిక, వక్త, సమయం సరిచూడండి.",
    "f_key_404": "అలాంటి సత్సంగం లేదు, లేదా అది మీది కాదు.",
    "f_key_409": ("ఈ సత్సంగం ఇప్పటికే ప్రత్యక్షంగా ఉంది, ముగిసింది లేదా రద్దయింది, కాబట్టి కొత్త కీ ఇవ్వలేము."),
    "f_act_404": "అలాంటి సత్సంగం లేదు.",
    "f_end_409": "ఈ సత్సంగాన్ని ముగించలేము: ఇది ప్రత్యక్షంగా లేదు.",
    "f_cancel_409": "ఈ సత్సంగాన్ని రద్దు చేయలేము: ఇది ఇకపై ప్రారంభం కోసం ఎదురుచూడటం లేదు.",
    "f_server": "సర్వర్‌లో ఏదో తప్పు జరిగింది (కోడ్ {status}). కొంచెం సేపటి తర్వాత మళ్లీ ప్రయత్నించండి.",
    "n_scheduled": (
        "“{title}” షెడ్యూల్ అయింది. దాని స్ట్రీమ్ చిరునామాను ఇప్పుడే కింద నుండి కాపీ చేయండి: ఇది ఒక్కసారే చూపబడుతుంది."
    ),
    "n_scheduled_nokey": (
        "“{title}” షెడ్యూల్ అయింది, కానీ దాని స్ట్రీమ్ కీ చూపించలేకపోయాము. దానికి “కొత్త కీ తీసుకోండి” ఉపయోగించండి."
    ),
    "n_newkey": "కొత్త కీ కింద సిద్ధంగా ఉంది. పాత కీ ఇక పనిచేయదు.",
    "n_newkey_nokey": "కొత్త కీ తయారైంది కానీ చూపించలేకపోయాము. మరొకటి అడగండి.",
    "n_copied": "చిరునామా కాపీ అయింది. దాన్ని ప్రసార యాప్‌లో అతికించండి.",
    "n_ended": "సత్సంగం ముగించబడింది.",
    "n_cancelled": "సత్సంగం రద్దు చేయబడింది.",
}

_HI = {
    "title": "सत्संग प्रबंधन",
    "lang_label": "भाषा",
    "sign_out": "साइन आउट",
    "sign_in_title": "साइन इन",
    "sign_in_body": (
        "अपना एडमिनिस्ट्रेटर टोकन पेस्ट करें। यह सिर्फ़ इस ब्राउज़र टैब में रहता है और "
        "टैब बंद करते ही भुला दिया जाता है।"
    ),
    "token_label": "एडमिनिस्ट्रेटर टोकन",
    "use_token": "यह टोकन इस्तेमाल करें",
    "secret_title": "यह एक गुप्त चीज़ है",
    "secret_warn": (
        "जिसके पास यह है, वह वक्ता के रूप में प्रसारण कर सकता है। इसे सिर्फ़ वक्ता को दिखाएँ, "
        "चैट में न भेजें, इसकी फ़ोटो न लें, और कॉपी करते ही छिपा दें।"
    ),
    "secret_for": "किसके लिए: ",
    "secret_note": (
        "नीचे के पते में कुंजी है। यह सिर्फ़ एक बार दिखाया जाता है और दोबारा देखा नहीं जा सकता: "
        "खो जाए तो नई कुंजी लें (पुरानी कुंजी तब काम नहीं करेगी)।"
    ),
    "show": "दिखाएँ",
    "hide": "छिपाएँ",
    "copy": "पता कॉपी करें",
    "saved_hide": "मैंने सहेज लिया: छिपाएँ",
    "hidden_msg": "सुरक्षा के लिए छिपा दिया गया। ज़रूरत हो तो नई कुंजी लें।",
    "schedule_title": "सत्संग तय करें",
    "title_label": "शीर्षक",
    "speaker_pick_label": "वक्ता",
    "speaker_pick_help": "यहाँ जिनका खाता है, उनमें से चुनें।",
    "pick_none": "वक्ता चुनें…",
    "speaker_type_label": "वक्ता की यूज़र आईडी",
    "speaker_type_help": "वक्ता की पहचान बताने वाला लंबा कोड।",
    "speaker_note_forbidden": (
        "लोगों की सूची सिर्फ़ एडमिनिस्ट्रेटर देख सकते हैं, इसलिए वक्ता की यूज़र आईडी टाइप करें।"
    ),
    "speaker_note_failed": "लोगों की सूची लोड नहीं हुई, इसलिए वक्ता की यूज़र आईडी टाइप करें।",
    "when_label": "तारीख़ और समय",
    "when_help": "इस डिवाइस के अपने समय क्षेत्र में।",
    "schedule_btn": "सत्संग तय करें",
    "mykey_title": "मैं वक्ता हूँ",
    "mykey_body": (
        "नई स्ट्रीम कुंजी के लिए अपने सत्संग का कोड पेस्ट करें। पुरानी कुंजी तुरंत काम करना बंद "
        "कर देती है। यह सिर्फ़ उस सत्संग के वक्ता या एडमिनिस्ट्रेटर कर सकते हैं।"
    ),
    "code_label": "सत्संग कोड",
    "mykey_btn": "नई स्ट्रीम कुंजी लें",
    "upcoming_title": "आने वाले और सीधा प्रसारण",
    "past_title": "बीते हुए",
    "none_upcoming": "कुछ भी तय नहीं है।",
    "none_past": "अभी कुछ नहीं।",
    "speaker_colon": "वक्ता: ",
    "code_colon": "कोड: ",
    "end_btn": "इस सत्संग को समाप्त करें",
    "newkey_btn": "नई कुंजी लें",
    "cancel_btn": "रद्द करें",
    "yes_end": "हाँ, समाप्त करें",
    "yes_cancel": "हाँ, रद्द करें",
    "no_keep": "नहीं, रहने दें",
    "confirm_end": "“{title}” को सुन रहे सभी लोगों के लिए समाप्त करें?",
    "confirm_cancel": "“{title}” रद्द करें? यह नहीं होगा।",
    "status_live": "अभी सीधा प्रसारण",
    "status_scheduled": "तय",
    "status_ended": "समाप्त",
    "status_cancelled": "रद्द",
    "f_no_token": "कृपया पहले साइन इन करें: अपना एडमिनिस्ट्रेटर टोकन पेस्ट करें।",
    "f_empty": "पहले अपना एडमिनिस्ट्रेटर टोकन पेस्ट करें।",
    "f_network": "सर्वर तक नहीं पहुँच सके। कनेक्शन जाँचकर फिर कोशिश करें।",
    "f_title": "सत्संग को 1 से 120 अक्षरों का शीर्षक दें।",
    "f_speaker_id": ("वक्ता को यूज़र आईडी के रूप में देना होगा: अक्षरों, अंकों और डैश वाला लंबा कोड।"),
    "f_speaker_pick": "सूची में से वक्ता चुनें।",
    "f_when": "सत्संग के लिए तारीख़ और समय चुनें।",
    "f_session": "यह सत्संग कोड नहीं है। पूरा कोड पेस्ट करें।",
    "f_copy": "कॉपी नहीं हो सका। “दिखाएँ” दबाकर पता हाथ से कॉपी करें।",
    "f_401": "आपका टोकन स्वीकार नहीं हुआ। नए टोकन से फिर साइन इन करें।",
    "f_403": "यह टोकन किसी एडमिनिस्ट्रेटर या मॉडरेटर का नहीं है।",
    "f_sched_404": "ऐसा कोई वक्ता नहीं है। यूज़र आईडी जाँचें।",
    "f_sched_past": "यह शुरू होने का समय बीत चुका है। बाद का समय चुनें।",
    "f_sched_422": "कृपया शीर्षक, वक्ता और समय जाँचें।",
    "f_key_404": "ऐसा कोई सत्संग नहीं है, या वह आपका नहीं है।",
    "f_key_409": (
        "यह सत्संग पहले से सीधे प्रसारण में है, समाप्त हो चुका है या रद्द है, इसलिए नई कुंजी नहीं मिल सकती।"
    ),
    "f_act_404": "ऐसा कोई सत्संग नहीं है।",
    "f_end_409": "यह सत्संग समाप्त नहीं किया जा सकता: यह सीधे प्रसारण में नहीं है।",
    "f_cancel_409": "यह सत्संग रद्द नहीं किया जा सकता: अब यह शुरू होने की प्रतीक्षा में नहीं है।",
    "f_server": "सर्वर पर कुछ गड़बड़ हो गई (कोड {status})। थोड़ी देर बाद फिर कोशिश करें।",
    "n_scheduled": (
        "“{title}” तय हो गया। इसका स्ट्रीम पता अभी नीचे से कॉपी करें: यह सिर्फ़ एक बार दिखता है।"
    ),
    "n_scheduled_nokey": (
        "“{title}” तय हो गया, पर इसकी स्ट्रीम कुंजी दिखाई नहीं जा सकी। इसके लिए “नई कुंजी लें” इस्तेमाल करें।"
    ),
    "n_newkey": "नई कुंजी नीचे तैयार है। पुरानी कुंजी अब काम नहीं करती।",
    "n_newkey_nokey": "नई कुंजी बनी, पर दिखाई नहीं जा सकी। दूसरी माँगें।",
    "n_copied": "पता कॉपी हो गया। इसे प्रसारण वाले ऐप में पेस्ट करें।",
    "n_ended": "सत्संग समाप्त कर दिया गया।",
    "n_cancelled": "सत्संग रद्द कर दिया गया।",
}

TEXTS: dict[str, dict[str, str]] = {"en": _EN, "te": _TE, "hi": _HI}


def text(lang: str, key: str, **values: object) -> str:
    """The sentence for `key` in `lang` (English for any language this page does not have), with
    `{placeholders}` filled in from `values`."""
    words = TEXTS.get(lang) or TEXTS["en"]
    sentence = words[key]
    return sentence.format(**values) if values else sentence
