"""The Pranam Wall (`/pranam-wall`, Week 15): each recent announcement as a large card, its wall of
voices under it, and one big button to send a short pranam of your own.

**The page is drawn by the browser** (`assets/pranam_wall.js`), for three reasons: the press has to
open the microphone itself, the sound is fetched with the person's own sign-in, and nobody's name,
words or recording has to pass through this server. So there is no Reflex State here: this file only
places the script and hands it the gateway's address and the words (`pranam_wall_texts.py`, English,
Telugu and Hindi, chosen from `sat_prefs`). **No native reader has read the Telugu or the Hindi.**

It lives in its own files and imports nothing from elder_app.py, which gains an import and one
add_page line. There is no link to it from the elder screens yet."""

from __future__ import annotations

import json
import os

import reflex as rx

from elder_app.pages.pranam_wall_texts import TEXTS

ROUTE = "/pranam-wall"
TITLE = "Pranam Wall"
GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")

# The script may arrive after the page does, so wait for it (up to 20 s).
JS_MOUNT = (
    "(function go(n) { if (window.pranamWall) window.pranamWall.mount(); "
    "else if (n < 200) setTimeout(function () { go(n + 1); }, 100); })(0)"
)
JS_LEAVE = "window.pranamWall && window.pranamWall.leave()"


def page() -> rx.Component:
    return rx.fragment(
        rx.script(src="/pranam_wall.js"),
        rx.el.main(
            id="pranam-wall",
            custom_attrs={
                "data-gateway": GATEWAY_PUBLIC_URL,
                "data-texts": json.dumps(TEXTS, ensure_ascii=False),
            },
            on_mount=rx.call_script(JS_MOUNT),
            on_unmount=rx.call_script(JS_LEAVE),
        ),
    )
