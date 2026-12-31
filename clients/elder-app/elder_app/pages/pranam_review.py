"""The moderator's pranam review (`/pranam-review`, Week 15): the voices waiting for a person,
oldest first, and what is on the wall, to be taken down.

**A person approves every pranam, after hearing all of it** (design decision D2): the approve
buttons stay off until the recording has played to the end.

As on the wall page, the browser draws it (`assets/pranam_review.js`) and there is no Reflex State.
The sign-in is the one `/satsang-admin` uses (the same sessionStorage key, so one serves both); the
token is typed into an uncontrolled field, stays in this tab and is sent only as the Authorization
header. The gateway decides who may: a moderator or an admin with a signed token. The words are in
English, Telugu and Hindi (`pranam_review_texts.py`); **no native reader has read the Telugu or the
Hindi.** It lives in its own files; there is no link to it from the elder screens."""

from __future__ import annotations

import json
import os

import reflex as rx

from elder_app.pages.pranam_review_texts import TEXTS

ROUTE = "/pranam-review"
TITLE = "Pranam review"
GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")

# The script may arrive after the page does, so wait for it (up to 20 s).
JS_MOUNT = (
    "(function go(n) { if (window.pranamReview) window.pranamReview.mount(); "
    "else if (n < 200) setTimeout(function () { go(n + 1); }, 100); })(0)"
)
JS_LEAVE = "window.pranamReview && window.pranamReview.leave()"


def page() -> rx.Component:
    return rx.fragment(
        rx.script(src="/pranam_review.js"),
        rx.el.main(
            id="pranam-review",
            custom_attrs={
                "data-gateway": GATEWAY_PUBLIC_URL,
                "data-texts": json.dumps(TEXTS, ensure_ascii=False),
            },
            on_mount=rx.call_script(JS_MOUNT),
            on_unmount=rx.call_script(JS_LEAVE),
        ),
    )
