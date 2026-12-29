"""
The "My sign-in" page: turn the authenticator-app code on or off for your own account.

A session is needed to reach it (the guard), and the passphrase again to change anything.
"""

from __future__ import annotations

import asyncio
import logging

import reflex as rx

from admin_console.org import ui
from admin_console.signin import page, session, totp, vault

ROUTE = "/security"
log = logging.getLogger("admin_console.signin")

# A secret shown but not yet confirmed, per browser tab. Nothing is saved until a code from
# the app proves the phone has it.
_pending: dict[str, str] = {}
_NOT_SAVED = "The console could not save this. Tell whoever runs it."


class SecurityState(rx.State):
    on: bool = False
    qr: str = ""
    key_text: str = ""
    message: str = ""
    is_error: bool = False

    def _say(self, message: str, *, error: bool) -> None:
        self.message, self.is_error = message, error

    def load(self) -> None:
        tab = self.router.session.client_token
        me = session.sessions.get(tab)
        _pending.pop(tab, None)
        self.on, self.qr, self.key_text, self.message = False, "", "", ""
        try:
            self.on = me is not None and page.store().has_totp(me.user_id)
        except vault.VaultError as exc:
            self._say(str(exc), error=True)

    def begin(self) -> None:
        tab = self.router.session.client_token
        me = session.sessions.get(tab)
        if me is None:
            return
        secret = _pending[tab] = totp.new_secret()
        self.qr = ui.qr_data_uri(totp.uri(secret, me.name))
        self.key_text = " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
        self.message = ""

    def cancel(self) -> None:
        _pending.pop(self.router.session.client_token, None)
        self.qr, self.key_text, self.message = "", "", ""

    async def turn_on(self, form: dict) -> None:
        tab = self.router.session.client_token
        me, secret = session.sessions.get(tab), _pending.get(tab)
        if me is None or secret is None:
            self._say("Press Cancel, then Turn on, to get a new square to scan.", error=True)
            return
        try:
            await asyncio.to_thread(
                page.store().set_totp,
                me.user_id,
                str(form.get("passphrase") or ""),
                secret,
                str(form.get("code") or ""),
            )
        except vault.VaultError as exc:
            self._say(str(exc), error=True)
            return
        except OSError:
            log.exception("could not write the console's accounts file")
            self._say(_NOT_SAVED, error=True)
            return
        log.info("console user %s turned on the authenticator code", me.user_id)
        _pending.pop(tab, None)
        self.on, self.qr, self.key_text = True, "", ""
        self._say("Done. From now on, signing in needs the code from your app.", error=False)

    async def turn_off(self, form: dict) -> None:
        me = session.sessions.get(self.router.session.client_token)
        if me is None:
            return
        try:
            await asyncio.to_thread(
                page.store().remove_totp,
                me.user_id,
                str(form.get("passphrase") or ""),
                str(form.get("code") or ""),
            )
        except vault.VaultError as exc:
            log.warning("console user %s could not turn the code off", me.user_id)
            self._say(str(exc), error=True)
            return
        except OSError:
            log.exception("could not write the console's accounts file")
            self._say(_NOT_SAVED, error=True)
            return
        log.info("console user %s turned off the authenticator code", me.user_id)
        self.on = False
        self._say("Turned off. Signing in needs only your passphrase.", error=False)


def _code_field() -> rx.Component:
    return rx.el.label(
        ui.label("The 6-digit code in the app"),
        rx.input(
            name="code",
            required=True,
            auto_complete=False,
            input_mode="numeric",
            style=ui.FIELD_STYLE,
        ),
        style={"display": "block", "margin_bottom": "14px"},
    )


def _scan_and_confirm() -> rx.Component:
    return rx.box(
        rx.text("1. In the authenticator app on your phone, choose to add an account."),
        rx.text("2. Scan this square:", style={"margin": "8px 0"}),
        rx.cond(SecurityState.qr != "", rx.image(src=SecurityState.qr, alt="QR code to scan")),
        rx.text(
            "Cannot scan? Type this key into the app instead: ",
            rx.el.strong(SecurityState.key_text),
            style={"margin": "8px 0 14px", "overflow_wrap": "anywhere"},
        ),
        rx.text("3. Type what the app shows.", style={"margin_bottom": "8px"}),
        rx.form(
            _code_field(),
            page.secret_field("passphrase", "Your passphrase"),
            rx.flex(
                page.submit_button("Confirm and turn on"),
                ui.big_button("Cancel", SecurityState.cancel, primary=False, type="button"),
                gap="3",
                wrap="wrap",
            ),
            on_submit=SecurityState.turn_on,
        ),
    )


def security_page() -> rx.Component:
    turned_off = rx.box(
        rx.text(
            "It is off. If you turn it on, signing in needs your passphrase and a code from an "
            "authenticator app on your phone (any free one, such as Aegis).",
            style={"margin": "8px 0 14px"},
        ),
        rx.cond(
            SecurityState.key_text != "",
            _scan_and_confirm(),
            ui.big_button("Turn on", SecurityState.begin),
        ),
    )
    turned_on = rx.box(
        rx.text(
            "It is on. If you lose the phone, ask an admin for a new sign-in code and set up "
            "again.",
            style={"margin": "8px 0 14px"},
        ),
        rx.form(
            _code_field(),
            page.secret_field("passphrase", "Your passphrase"),
            page.submit_button("Turn off"),
            on_submit=SecurityState.turn_off,
            reset_on_submit=True,
        ),
    )
    return ui.page(
        ROUTE,
        ui.heading("My sign-in", "A second lock on your own account. It is your choice."),
        ui.banner(SecurityState.message, SecurityState.is_error),
        ui.card(
            rx.heading("Code from your phone", size="6", style={"color": ui.COLOR["green"]}),
            rx.cond(SecurityState.on, turned_on, turned_off),
        ),
        on_mount=SecurityState.load,
    )
