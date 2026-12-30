"""
What sign-in looks like: the /sign-in page, the "signed in as" strip with Sign out, and the
passphrase panel a dangerous action brings up. All of it only with CONSOLE_SIGN_IN=personal.
"""

from __future__ import annotations

import asyncio
import logging
import os

import reflex as rx

from admin_console.org import ui
from admin_console.signin import gateway, session, settings, vault

log = logging.getLogger("admin_console.signin")

_vaults: dict[str, vault.Vault] = {}


def store() -> vault.Vault:
    """One vault per file, so wrong tries keep counting across events."""
    path = settings.accounts_file()
    return _vaults.setdefault(str(path), vault.Vault(path))


def _gateway_url() -> str:
    return (os.environ.get("CONSOLE_GATEWAY_URL") or "").strip()


class SignInState(rx.State):
    """The only page state that works without a session."""

    ids: list[str] = []
    labels: list[str] = []
    chosen: str = ""
    message: str = ""
    is_error: bool = False

    def load(self) -> None:
        try:
            accounts = store().accounts()
        except vault.VaultError as exc:
            self._say(str(exc))
            return
        names = [name for _, name in accounts]
        self.ids = [user_id for user_id, _ in accounts]
        self.labels = [
            f"{name} ({user_id[:6]})" if names.count(name) > 1 else name
            for user_id, name in accounts
        ]
        if self.chosen not in self.labels:
            self.chosen = self.labels[0] if len(self.labels) == 1 else ""

    def choose(self, label: str) -> None:
        self.chosen = label

    async def sign_in(self, form: dict):
        passphrase = str(form.get("passphrase") or "")
        if self.chosen not in self.labels:
            self._say("Choose your name first.")
            return
        user_id = self.ids[self.labels.index(self.chosen)]
        try:
            code = str(form.get("code_from_app") or "")
            token = await asyncio.to_thread(store().sign_in, user_id, passphrase, code)
            person = await asyncio.to_thread(gateway.whoami, _gateway_url(), token)
        except (vault.VaultError, gateway.SignInError) as exc:
            log.warning("console sign-in failed for user %s", user_id)
            self._say(str(exc))
            return
        return self._enter(person)

    async def enrol(self, form: dict):
        passphrase = str(form.get("new_passphrase") or "")
        # Everything that can be checked first is, because the code works only once.
        if len(passphrase) < vault.MIN_PASSPHRASE:
            self._say(f"The passphrase needs at least {vault.MIN_PASSPHRASE} characters.")
            return
        if passphrase != str(form.get("repeat_passphrase") or ""):
            self._say("The two passphrases are not the same. Type them again.")
            return
        try:
            await asyncio.to_thread(store().accounts)
            person = await asyncio.to_thread(
                gateway.redeem, _gateway_url(), str(form.get("code") or "")
            )
            await asyncio.to_thread(
                store().enrol, person.user_id, person.name, passphrase, person.token
            )
        except (vault.VaultError, gateway.SignInError) as exc:
            log.warning("console sign-in set-up failed")
            self._say(str(exc))
            return
        except OSError:
            log.exception("could not write the console's accounts file")
            self._say("The console could not save your sign-in. Tell whoever runs it.")
            return
        return self._enter(person)

    def _enter(self, person: gateway.Person):
        tab = self.router.session.client_token
        session.sessions.start(tab, person.user_id, person.name, person.role, person.token)
        log.info("console sign-in by user %s (%s)", person.user_id, person.role)
        self.message = ""
        return rx.redirect("/")

    def _say(self, message: str) -> None:
        self.message, self.is_error = message, True


class SessionState(rx.State):
    who: str = ""
    role: str = ""  # only decides which links are drawn; the guard decides what may be done

    def show(self) -> None:
        found = session.sessions.get(self.router.session.client_token)
        self.who = found.name if found else ""
        self.role = found.role if found else ""

    def heartbeat(self) -> None:
        """Nothing to do: reaching the guard is the point. It clears an ended session's screen."""

    def sign_out(self) -> None:
        """Handled entirely by the guard."""


class ReauthState(rx.State):
    needed: bool = False
    problem: str = ""

    async def confirm(self, form: dict) -> None:
        tab = self.router.session.client_token
        found = session.sessions.get(tab)
        if found is None:
            return
        try:
            await asyncio.to_thread(store().open, found.user_id, str(form.get("passphrase") or ""))
        except vault.VaultError as exc:
            log.warning("console passphrase check failed for user %s", found.user_id)
            self.problem = str(exc)
            return
        session.sessions.confirmed(tab)
        self.needed, self.problem = False, ""

    def cancel(self) -> None:
        self.needed, self.problem = False, ""


# -- components ----------------------------------------------------------------------------------
# Clicks a hidden button once a minute, so an idle screen is cleared without anyone touching it.
_BEAT = (
    "window.__consoleBeat || (window.__consoleBeat = setInterval("
    "() => document.getElementById('session-heartbeat')?.click(), 60000))"
)


def submit_button(text: str) -> rx.Component:
    return rx.button(
        text,
        type="submit",
        style={
            "min_height": "56px",
            "padding": "0 24px",
            "font_size": "18px",
            "font_weight": "700",
            "border_radius": "12px",
            "background": ui.COLOR["green"],
            "color": "white",
            "cursor": "pointer",
        },
    )


def secret_field(name: str, text: str, **extra) -> rx.Component:
    return rx.el.label(
        rx.text(text, style={"font_weight": "700", "margin_bottom": "6px"}),
        rx.input(name=name, type="password", required=True, style=ui.FIELD_STYLE, **extra),
        style={"display": "block", "margin_bottom": "14px"},
    )


def _reauth_panel() -> rx.Component:
    return rx.cond(
        ReauthState.needed,
        rx.box(
            ui.card(
                rx.heading("Is it still you?", size="6", style={"color": ui.COLOR["green"]}),
                rx.text(
                    "This step changes what other people can do. Type your passphrase, then "
                    "press the button you pressed again. Nothing has been changed yet.",
                    style={"margin": "8px 0 14px"},
                ),
                rx.form(
                    secret_field("passphrase", "Your passphrase", auto_focus=True),
                    rx.cond(ReauthState.problem != "", rx.text(ReauthState.problem, role="alert")),
                    rx.flex(
                        submit_button("Confirm it is me"),
                        ui.big_button("Cancel", ReauthState.cancel, primary=False, type="button"),
                        gap="3",
                        wrap="wrap",
                        margin_top="10px",
                    ),
                    on_submit=ReauthState.confirm,
                    reset_on_submit=True,
                ),
                max_width="520px",
                width="100%",
            ),
            role="alertdialog",
            aria_modal="true",
            aria_label="Type your passphrase again",
            style={
                "position": "fixed",
                "inset": "0",
                "z_index": "50",
                "display": "flex",
                "align_items": "center",
                "justify_content": "center",
                "padding": "16px",
                "background": "rgba(42, 33, 24, 0.55)",
            },
        ),
    )


def session_bar() -> rx.Component:
    """Who is signed in, Sign out, the idle check and the passphrase panel."""
    return rx.box(
        rx.flex(
            rx.text("Signed in as ", SessionState.who),
            rx.link(
                "My sign-in",
                href="/security",
                style={
                    "color": ui.COLOR["green"],
                    "min_height": "44px",
                    "line_height": "44px",
                    "white_space": "nowrap",
                },
            ),
            rx.button(
                "Sign out",
                on_click=SessionState.sign_out,
                variant="ghost",
                style={
                    "min_height": "44px",
                    "margin": "0",
                    "font_size": "17px",
                    "color": ui.COLOR["green"],
                },
            ),
            justify="end",
            align="center",
            wrap="wrap",
            style={"padding": "4px 16px", "column_gap": "20px"},
        ),
        rx.el.button(
            id="session-heartbeat",
            on_click=SessionState.heartbeat,
            aria_hidden="true",
            tab_index=-1,
            style={"display": "none"},
        ),
        _reauth_panel(),
        on_mount=[SessionState.show, rx.call_script(_BEAT)],
    )


def _names() -> rx.Component:
    """Like `ui.select`, but the choices arrive when the page loads."""
    return rx.select.root(
        rx.select.trigger(
            placeholder="Choose your name",
            aria_label="Your name",
            style={**ui.SELECT_TRIGGER_STYLE, "width": "100%"},
        ),
        rx.select.content(
            rx.foreach(SignInState.labels, lambda name: rx.select.item(name, value=name))
        ),
        value=SignInState.chosen,
        on_change=SignInState.choose,
        size="3",
    )


def sign_in_page() -> rx.Component:
    returning = ui.card(
        rx.heading("Sign in", size="6", style={"color": ui.COLOR["green"]}),
        rx.form(
            ui.label("Your name"),
            _names(),
            rx.box(secret_field("passphrase", "Your passphrase"), style={"margin_top": "14px"}),
            rx.el.label(
                ui.label("Code from your phone app (only if you turned it on)"),
                rx.input(
                    name="code_from_app",
                    auto_complete=False,
                    input_mode="numeric",
                    style=ui.FIELD_STYLE,
                ),
                style={"display": "block", "margin_bottom": "14px"},
            ),
            submit_button("Sign in"),
            on_submit=SignInState.sign_in,
        ),
    )
    first_time = ui.card(
        rx.heading("First time, or a new code", size="6", style={"color": ui.COLOR["green"]}),
        rx.text(
            "Ask an admin for a sign-in code (Members page, “Sign-in QR”). It works once. "
            "Then choose a passphrase that only you know.",
            style={"margin": "8px 0 14px"},
        ),
        rx.form(
            secret_field("code", "Sign-in code or link"),
            secret_field(
                "new_passphrase", f"New passphrase (at least {vault.MIN_PASSPHRASE} letters)"
            ),
            secret_field("repeat_passphrase", "The same passphrase again"),
            submit_button("Set up and sign in"),
            on_submit=SignInState.enrol,
        ),
    )
    return rx.box(
        rx.box(
            rx.heading("SatSandesh — Admin Console", size="7", margin_bottom="16px"),
            ui.banner(SignInState.message, SignInState.is_error),
            rx.cond(SignInState.labels, returning),
            first_time,
            style={"max_width": "560px", "margin": "0 auto", "padding": "24px 16px 64px"},
        ),
        style={"min_height": "100vh", **ui.FRAME_STYLE},
        on_mount=SignInState.load,
    )
