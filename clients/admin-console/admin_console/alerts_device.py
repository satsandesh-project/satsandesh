"""Turning alerts on or off for the device in your hand, on the Status page."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import reflex as rx
from alerting import devices

from admin_console import incidents
from admin_console.org import ui
from admin_console.org.ui import COLOR
from admin_console.signin import session

WORKER = "/alert-sw.js"
NOT_SET_UP = "Alerts to phones and computers are not set up in the monitor."
_PROBLEMS = {
    "denied": "The browser refused notifications. Allow them for this site, then try again.",
    "unsupported": "This browser cannot receive alerts. Over plain http, none can.",
}
_FAILED = "Could not change alerts on this device. Try again."


def subscribe_script(key: str) -> str:
    """Ask permission and subscribe. Always answers, so the person is told what happened."""
    return f"""(async () => {{
  try {{
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {{
      return {{error: "unsupported"}};
    }}
    if (await Notification.requestPermission() !== "granted") return {{error: "denied"}};
    await navigator.serviceWorker.register({json.dumps(WORKER)});
    const worker = await navigator.serviceWorker.ready;
    const key = {json.dumps(key)}.replace(/-/g, "+").replace(/_/g, "/");
    const bytes = Uint8Array.from(atob(key), (c) => c.charCodeAt(0));
    const subscription = await worker.pushManager.subscribe(
      {{userVisibleOnly: true, applicationServerKey: bytes}});
    return {{subscription: subscription.toJSON()}};
  }} catch (error) {{
    return {{error: "failed"}};
  }}
}})()"""


UNSUBSCRIBE_SCRIPT = f"""(async () => {{
  try {{
    const worker = await navigator.serviceWorker.getRegistration({json.dumps(WORKER)});
    const subscription = worker && await worker.pushManager.getSubscription();
    if (!subscription) return {{endpoint: ""}};
    await subscription.unsubscribe();
    return {{endpoint: subscription.endpoint}};
  }} catch (error) {{
    return {{error: "failed"}};
  }}
}})()"""


def _folder() -> str:
    return os.environ.get("CONSOLE_MONITOR_STATE_DIR", "")


def _devices() -> devices.Devices:
    hosts = os.environ.get("MONITOR_PUSH_HOSTS", "")
    extra = tuple(h.strip() for h in hosts.split(",") if h.strip())
    return devices.Devices(Path(_folder()) / "push.db", extra)


class DeviceState(rx.State):
    available: bool = False
    message: str = ""

    def load(self) -> None:
        self.available, self.message = False, ""
        if incidents._refusal():
            return
        self.available = bool(_folder() and devices.public_key(_folder()))
        if not self.available:
            self.message = NOT_SET_UP

    def _allowed(self) -> bool:
        self.load()
        return self.available

    def _who(self) -> str:
        me = session.sessions.get(self.router.session.client_token)
        return me.name if me else incidents.SHARED_AUTHOR

    def turn_on(self):
        if self._allowed():
            script = subscribe_script(devices.public_key(_folder()))
            return rx.call_script(script, callback=DeviceState.save)

    def turn_off(self):
        if self._allowed():
            return rx.call_script(UNSUBSCRIBE_SCRIPT, callback=DeviceState.forget)

    def save(self, result: dict) -> None:
        """`result` comes from the browser, so every part of it is checked."""
        if not self._allowed():
            return
        result = result if isinstance(result, dict) else {}
        found = result.get("subscription")
        if not isinstance(found, dict):
            self.message = _PROBLEMS.get(str(result.get("error")), _FAILED)
            return
        keys = found.get("keys") if isinstance(found.get("keys"), dict) else {}
        try:
            _devices().add(
                str(found.get("endpoint", "")),
                str(keys.get("p256dh", "")),
                str(keys.get("auth", "")),
                self._who(),
                time.time(),
            )
        except ValueError as error:
            self.message = f"Nothing was saved: {error}."
            return
        self.message = "Alerts are on for this device."

    def forget(self, result: dict) -> None:
        if not self._allowed():
            return
        if not isinstance(result, dict) or "endpoint" not in result:
            self.message = _FAILED
            return
        if result["endpoint"]:
            _devices().remove(str(result["endpoint"]), self._who(), time.time())
        self.message = "Alerts are off for this device."


def device_card() -> rx.Component:
    return rx.box(
        rx.heading("Alerts on this device", size="5", as_="h2"),
        rx.text(
            "Be told on this phone or computer, even when the console is closed. "
            "On an iPhone, add the console to the Home Screen first.",
            style={"color": COLOR["muted"]},
        ),
        rx.cond(
            DeviceState.available,
            rx.flex(
                ui.big_button("Turn on", DeviceState.turn_on),
                ui.big_button("Turn off", DeviceState.turn_off, primary=False),
                gap="2",
                wrap="wrap",
            ),
        ),
        rx.box(rx.text(DeviceState.message, weight="bold"), role="status", aria_live="polite"),
        on_mount=DeviceState.load,
        style={"margin_top": "24px"},
    )
