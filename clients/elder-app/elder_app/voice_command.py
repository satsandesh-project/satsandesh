"""Voice commands on every page: "Send a message to Lakshmi", said to a round button.

`voice_script()` is the browser script (voice_command.js next to this file) with the gateway's
address and the words filled in. It is loaded once, in the page head (one line in elder_app.py,
like display_prefs.py), and draws a large round button at the bottom left of every page except
the sign-in page. Hold it for about half a second and speak; let go to send. The phone then reads
the gateway's sentence aloud ("Send a message to Lakshmi?") and shows one large Yes and a smaller
No. After Yes the person holds a button and speaks the message, which is uploaded and sent like
any voice note (POST /media, POST /messages). Nothing is sent before Yes, and the gateway enforces
that: it will not say `ready` for a token it did not sign (app/voice_command.py).

This button is the only way to send a voice message: the chat screen has no mic of its own. People
are read from the phone's own list (`satsandesh_contacts`) and groups from `GET /circles`; a group
is offered as `circle:<id>` and sent with `target_type: "circle"`. Announcement circles are left
out, since most people may not post there. The language comes from the app's choice (`sat_prefs`).
The recording is a 16 kHz WAV made in the browser (no MediaRecorder: the speech service reads WAV
and Ogg Opus, not WebM).

The Telugu and Hindi words below were written by an AI assistant and have not been read by a
native speaker.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")
SCRIPT_PATH = Path(__file__).with_name("voice_command.js")

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "mic_label": "Hold to speak a command",
        "hold_hint": "Hold the button and speak. Let go when you are done.",
        "listening": "Listening… let go when you are done.",
        "working": "One moment…",
        "yes": "Yes",
        "no": "No",
        "close": "Close",
        "message_hold": "Hold and speak your message",
        "message_recording": "Speaking… let go to send",
        "sending": "Sending…",
        "sent": "Sent to {name}.",
        "failed_send": "The message was not sent. Please try again.",
        "network": "I could not reach the server. Please try again.",
        "expired": "That took too long. Please start again.",
        "wait": "Please wait a moment and try again.",
        "no_mic": "I cannot use the microphone. Please allow it and try again.",
        "group": "group",
        "to_group": "Everyone in this group will get it.",
    },
    "hi": {
        "mic_label": "बोलकर कमांड देने के लिए दबाए रखें",
        "hold_hint": "बटन दबाए रखिए और बोलिए। पूरा होने पर छोड़ दीजिए।",
        "listening": "सुन रहा हूँ… बोलकर छोड़ दीजिए।",
        "working": "एक पल…",
        "yes": "हाँ",
        "no": "नहीं",
        "close": "बंद करें",
        "message_hold": "दबाए रखिए और संदेश बोलिए",
        "message_recording": "बोल रहे हैं… भेजने के लिए छोड़ें",
        "sending": "भेज रहा हूँ…",
        "sent": "{name} को भेज दिया।",
        "failed_send": "संदेश नहीं गया। कृपया फिर कोशिश करें।",
        "network": "सर्वर तक नहीं पहुँच सका। कृपया फिर कोशिश करें।",
        "expired": "बहुत देर हो गई। कृपया फिर से शुरू करें।",
        "wait": "कृपया थोड़ा रुककर फिर कोशिश करें।",
        "no_mic": "माइक्रोफ़ोन नहीं चल रहा। कृपया अनुमति दें और फिर कोशिश करें।",
        "group": "समूह",
        "to_group": "यह इस समूह के सभी लोगों को मिलेगा।",
    },
    "te": {
        "mic_label": "మాట్లాడి ఆదేశం ఇవ్వడానికి నొక్కి ఉంచండి",
        "hold_hint": "బటన్ నొక్కి ఉంచి మాట్లాడండి. అయ్యాక వదలండి.",
        "listening": "వింటున్నాను… అయ్యాక వదలండి.",
        "working": "ఒక్క క్షణం…",
        "yes": "అవును",
        "no": "కాదు",
        "close": "మూసివేయి",
        "message_hold": "నొక్కి ఉంచి మీ సందేశం చెప్పండి",
        "message_recording": "మాట్లాడుతున్నారు… పంపడానికి వదలండి",
        "sending": "పంపుతున్నాను…",
        "sent": "{name} కి పంపాను.",
        "failed_send": "సందేశం వెళ్ళలేదు. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "network": "సర్వర్‌ను చేరలేకపోయాను. దయచేసి మళ్ళీ ప్రయత్నించండి.",
        "expired": "ఆలస్యమైంది. దయచేసి మళ్ళీ మొదలుపెట్టండి.",
        "wait": "దయచేసి కొంచెం ఆగి మళ్ళీ ప్రయత్నించండి.",
        "no_mic": "మైక్రోఫోన్ పనిచేయడం లేదు. దయచేసి అనుమతించి మళ్ళీ ప్రయత్నించండి.",
        "group": "గ్రూపు",
        "to_group": "ఈ గ్రూపులో ఉన్న అందరికీ ఇది వెళ్తుంది.",
    },
}


def voice_script() -> str:
    """The script for the page head: the .js file with the gateway address and words filled in."""
    return (
        SCRIPT_PATH.read_text(encoding="utf-8")
        .replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))
        .replace("__TEXTS__", json.dumps(TEXTS, ensure_ascii=False))
    )
