"""/my-photo: a person sees their own photo, and can change or remove it (Week 13).

The same script as /family-setup (`assets/family_setup.js`, entry `startMyPhoto`) and the same words
(pages/family_setup.py, the `mp_*` keys). No Reflex State here either: nothing on this page needs
it. Nothing links to this page yet; the link belongs on the Settings page (M4's).
"""

from __future__ import annotations

import reflex as rx

from elder_app.pages import family_setup

ROUTE = "/my-photo"
TITLE = "My photo"
ROOT_ID = "my-photo-root"


def boot_config() -> dict:
    return family_setup.boot_config(ROOT_ID)


def page() -> rx.Component:
    return family_setup.frame(ROOT_ID, family_setup.boot_js(ROOT_ID, "startMyPhoto"))
