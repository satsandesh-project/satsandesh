"""Web Push: the monitor's third channel, to the browsers that asked for alerts.

The message is encrypted for each browser and handed to that browser maker's push service,
which passes it on without being able to read it. No account or payment is involved.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Mapping
from pathlib import Path

import requests
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid01
from pywebpush import WebPushException, webpush

from alerting.channels import TIMEOUT, TOO_OLD, wording
from alerting.devices import PUBLIC_KEY_FILE, Devices, allowed_endpoint, device_id
from alerting.store import Store

KEY_FILE = "vapid.pem"
GONE = (404, 410)  # the push service's way of saying the subscription has ended


def make_key(state_dir: Path | str) -> Path:
    """The monitor's signing key, made on first use, with its public half beside it."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / KEY_FILE
    if not path.exists():
        key = Vapid01()
        key.generate_keys()
        key.save_key(str(path))
        path.chmod(0o600)
    point = Vapid01.from_file(str(path)).public_key.public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    public = base64.urlsafe_b64encode(point).rstrip(b"=").decode()
    (state_dir / PUBLIC_KEY_FILE).write_text(public, encoding="utf-8")
    return path


class _NoRedirect(requests.Session):
    """A push service is sent to and never followed elsewhere."""

    def __init__(self) -> None:
        super().__init__()
        self.trust_env = False

    def post(self, *args, **kwargs):
        kwargs["allow_redirects"] = False
        return super().post(*args, **kwargs)


class PushChannel:
    name = "push"
    title = "Phone and computer alerts"

    def __init__(
        self,
        devices: Devices,
        store: Store,
        key_path: Path,
        subject: str,
        *,
        session=None,
    ) -> None:
        self.devices, self.store = devices, store
        self.key_path, self.subject = key_path, subject
        self.session = session or _NoRedirect()

    def _live(self) -> list[dict]:
        gone = self.store.gone_devices()
        return [
            d
            for d in self.devices.list()
            # One that subscribed again after being given up on is live again.
            if d["at"] > gone.get(d["id"], -1)
            and allowed_endpoint(d["endpoint"], self.devices.extra_hosts)
        ]

    def nobody(self) -> str:
        """Why nothing would arrive, or "" if something would."""
        return "" if self._live() else "No device has asked for alerts yet."

    def send(self, notice: Mapping) -> None:
        """Fails only if no device could be reached: a retry would repeat it on the rest."""
        subject, _ = wording(notice)
        parts = [notice["message"]]
        if notice["advice"]:
            parts.append(f"What to do: {notice['advice']}")
        payload = json.dumps(
            {"title": subject, "body": " ".join(parts), "tag": notice["rule"], "url": "/incidents"}
        )
        sent, failure = 0, None
        for device in self._live():
            try:
                webpush(
                    subscription_info={
                        "endpoint": device["endpoint"],
                        "keys": {"p256dh": device["p256dh"], "auth": device["auth"]},
                    },
                    data=payload,
                    vapid_private_key=str(self.key_path),
                    vapid_claims={"sub": self.subject},  # the library adds to it: a new one each
                    ttl=TOO_OLD,
                    timeout=TIMEOUT,
                    requests_session=self.session,
                )
                sent += 1
            except WebPushException as error:
                status = getattr(error.response, "status_code", None)
                if status in GONE:
                    self.store.add_gone(device_id(device["endpoint"]), time.time())
                else:
                    failure = OSError(f"HTTP {status}" if status else "no answer")
            except (requests.RequestException, ValueError) as error:
                failure = error
        if failure is not None and not sent:
            raise failure
