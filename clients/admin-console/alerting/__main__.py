"""`python -m alerting`: watch for ever. `--ticks N` runs N rounds, prints and stops.

`python -m alerting alerts` lists the open alerts; `ack RULE --by NAME` and
`snooze RULE --by NAME --minutes 60` answer one. The running monitor picks that up.
`test` sends a test alert by every channel; `forget kuma:N` drops a monitor that was
deleted in Uptime-Kuma.
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx

from alerting import devices, kuma, probes, push
from alerting.actions import Actions
from alerting.channels import Sender, channels_from_env, send_test
from alerting.contacts import Contacts
from alerting.heartbeat import Heartbeat
from alerting.monitor import Monitor, run
from alerting.rules import NO_CHANNEL, NO_HEARTBEAT, Condition
from alerting.store import Store


@dataclass(frozen=True)
class Settings:
    gateway_url: str
    ai_services: tuple[tuple[str, str], ...]
    token: str
    state_dir: Path
    interval: float
    tls: tuple[str, int] | None
    disk_path: str


def settings_from_env(env: Mapping[str, str]) -> Settings:
    services = []
    for item in env.get("MONITOR_AI_SERVICES", "").split(","):
        name, _, url = item.strip().partition("=")
        if name and url:
            services.append((name.strip(), url.strip()))
    tls = None
    if address := env.get("MONITOR_TLS", "").strip():
        host, _, port = address.rpartition(":")
        tls = (host, int(port)) if host else (address, 443)
    return Settings(
        gateway_url=env.get("MONITOR_GATEWAY_URL", "http://gateway:8000").rstrip("/"),
        ai_services=tuple(services),
        token=env.get("MONITOR_GATEWAY_TOKEN", "").strip(),
        state_dir=Path(env.get("MONITOR_STATE_DIR") or Path(__file__).parent / "monitor-state"),
        interval=max(5.0, float(env.get("MONITOR_INTERVAL_SECONDS", "30"))),
        tls=tls,
        disk_path=env.get("MONITOR_DISK_PATH", "/"),
    )


def kuma_settings(env: Mapping[str, str]) -> tuple[str, str, int] | None:
    """Token, address and port for the Uptime-Kuma receiver; None without a token."""
    token = env.get("MONITOR_KUMA_TOKEN", "").strip()
    if path := env.get("MONITOR_KUMA_TOKEN_FILE", "").strip():
        try:
            token = Path(path).read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ValueError("MONITOR_KUMA_TOKEN_FILE cannot be read") from error
    if not token:
        return None
    if len(token) < kuma.MIN_TOKEN:
        raise ValueError(f"MONITOR_KUMA_TOKEN must be {kuma.MIN_TOKEN} characters or more")
    address = env.get("MONITOR_KUMA_LISTEN", "").strip() or "127.0.0.1:8790"
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit():
        raise ValueError("MONITOR_KUMA_LISTEN must look like 127.0.0.1:8790")
    return token, host, int(port)


def _channel_settings(problems: list[str]):
    """Settings that cannot work are an alert, not only a line in a log."""
    base = {"rule": "channel_settings", "check": "channel_settings", "title": "Alert sending"}
    if problems:
        condition = Condition(
            **base,
            status="firing",
            severity="warning",
            message=f"Some alerts cannot be sent or received: {'; '.join(problems)}.",
            advice="Correct the monitor's settings and restart it.",
        )
    else:
        condition = Condition(**base, status="ok", message="The settings can be used.")
    return lambda now: [condition]


def all_channels(env: Mapping[str, str], state_dir: Path, store: Store) -> tuple[list, list[str]]:
    """Email and webhook from the environment, and Web Push if a contact address is set."""
    channels, problems = channels_from_env(env, contacts=Contacts(state_dir / "contacts.db"))
    subject = env.get("MONITOR_VAPID_SUBJECT", "").strip()
    if subject.startswith(("mailto:", "https://")):
        hosts = env.get("MONITOR_PUSH_HOSTS", "")
        listed = devices.Devices(
            state_dir / "push.db", tuple(h.strip() for h in hosts.split(",") if h.strip())
        )
        key = push.make_key(state_dir)
        channels.append(push.PushChannel(listed, store, key, subject))
    else:
        # The console offers "Turn on" only while this file is there.
        (state_dir / devices.PUBLIC_KEY_FILE).unlink(missing_ok=True)
        if subject:
            problems.append("MONITOR_VAPID_SUBJECT must start with mailto: or https://")
    return channels, problems


def heartbeat_from_env(env: Mapping[str, str]) -> Heartbeat | None:
    url = env.get("MONITOR_HEARTBEAT_URL", "").strip()
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        raise ValueError("MONITOR_HEARTBEAT_URL must start with http:// or https://")
    token = env.get("MONITOR_HEARTBEAT_TOKEN", "").strip()
    if path := env.get("MONITOR_HEARTBEAT_TOKEN_FILE", "").strip():
        try:
            token = Path(path).read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ValueError("MONITOR_HEARTBEAT_TOKEN_FILE cannot be read") from error
    return Heartbeat(url, token)


def build(settings: Settings, client: httpx.Client, env: Mapping[str, str]) -> Monitor:
    checks = [
        probes.health(client, "gateway", f"{settings.gateway_url}/health"),
        probes.health(client, "gateway_ready", f"{settings.gateway_url}/health/ready"),
        *[probes.health(client, f"ai:{name}", url) for name, url in settings.ai_services],
        probes.metrics(client, settings.gateway_url, settings.token),
        probes.token_expiry(settings.token),
        probes.disk(settings.disk_path),
        probes.memory(),
        probes.cpu(),
    ]
    if settings.tls:
        checks.append(probes.certificate(*settings.tls))
    store = Store(settings.state_dir / "monitor.db")
    channels, problems = all_channels(env, settings.state_dir, store)
    try:
        kuma_settings(env)
    except ValueError as error:
        problems.append(str(error))
    heartbeat, unavailable = None, []
    try:
        heartbeat = heartbeat_from_env(env)
        if heartbeat is None:
            unavailable.append(NO_HEARTBEAT)
    except ValueError as error:
        problems.append(str(error))
    if not channels and not problems:
        unavailable.append(NO_CHANNEL)
    return Monitor(
        store,
        checks,
        interval=settings.interval,
        services=tuple(name for name, _ in settings.ai_services),
        rules_path=settings.state_dir / "rules.json",
        certificate=settings.tls is not None,
        actions=Actions(settings.state_dir / "actions.db"),
        sources=[
            kuma.KumaState(settings.state_dir / "kuma.db").conditions,
            _channel_settings(problems),
        ],
        sender=Sender(store, channels) if channels else None,
        unavailable=tuple(unavailable),
        heartbeat=heartbeat,
    )


def command(state_dir: Path, do: str, rule: str | None, by: str, minutes: int, now: float) -> int:
    """List the open alerts, answer one, or forget a Kuma monitor. Returns the exit code."""
    if do == "forget":
        number = (rule or "").removeprefix("kuma:")
        if number == rule or not kuma.KumaState(state_dir / "kuma.db").forget(number):
            print(f"There is no Uptime-Kuma monitor called {rule}.")
            return 1
        print(f"Forgotten: {rule}. Its alert closes at the next round.")
        return 0
    path = state_dir / "monitor.db"
    if not path.exists():
        print(f"There is no monitor state in {state_dir}.")
        return 1
    found = [i for i in Store(path, read_only=True).incidents() if i["ended"] is None]
    if do == "alerts":
        for i in found:
            print(f"{i['rule']}: {i['severity']}: {i['message']}")
        if not found:
            print("No open alerts.")
        return 0
    alert = next((i for i in found if i["rule"] == rule), None)
    if alert is None:
        print(f"There is no open alert called {rule}. Run `python -m alerting alerts`.")
        return 1
    actions = Actions(state_dir / "actions.db")
    try:
        if do == "ack":
            actions.ack(alert["rule"], alert["started"], by, now)
        else:
            actions.snooze(alert["rule"], alert["started"], by, now, minutes)
    except ValueError as error:
        print(f"Nothing was saved: {error}")
        return 1
    done = "Acknowledged" if do == "ack" else f"Snoozed for {minutes} minutes"
    print(f"{done}: {alert['title']}")
    return 0


def start_receiver(settings: Settings, env: Mapping[str, str]):
    """Listen for Uptime-Kuma, if a token is set. A port in use must not stop the watching."""
    try:
        found = kuma_settings(env)
        if found is None:
            return None
        token, host, port = found
        server = kuma.serve(kuma.KumaState(settings.state_dir / "kuma.db"), token, host, port)
    except (OSError, ValueError) as error:
        logging.getLogger("alerting").error("not listening for Uptime-Kuma: %s", error)
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m alerting", description=__doc__)
    parser.add_argument("do", nargs="?", choices=["alerts", "ack", "snooze", "test", "forget"])
    parser.add_argument("rule", nargs="?", help="which alert, as `alerts` names it")
    parser.add_argument("--by", default="", help="your name, kept with the answer")
    parser.add_argument("--minutes", type=int, default=60, help="how long to snooze")
    parser.add_argument("--ticks", type=int, help="run this many rounds, print, and stop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    settings = settings_from_env(os.environ)
    if args.do == "test":
        store = Store(settings.state_dir / "monitor.db")
        channels, problems = all_channels(os.environ, settings.state_dir, store)
        for problem in problems:
            print(problem)
        raise SystemExit(send_test(store, channels, time.time()) or bool(problems))
    if args.do:
        raise SystemExit(
            command(settings.state_dir, args.do, args.rule, args.by, args.minutes, time.time())
        )
    with httpx.Client(trust_env=False) as client:
        monitor = build(settings, client, os.environ)
        receiver = start_receiver(settings, os.environ)
        try:
            run(monitor, ticks=args.ticks)
        finally:
            if receiver:
                receiver.shutdown()
        snapshot = monitor.store.snapshot()
    print(f"Status: {snapshot['status']}")
    for c in snapshot["conditions"]:
        print(f"  {c['status']:8} {c['title']}: {c['message'] or c['value']}")


if __name__ == "__main__":
    main()
