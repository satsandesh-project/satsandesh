"""`python -m alerting`: watch for ever. `--ticks N` runs N rounds, prints and stops.

`python -m alerting alerts` lists the open alerts; `ack RULE --by NAME` and
`snooze RULE --by NAME --minutes 60` answer one. The running monitor picks that up.
"""

from __future__ import annotations

import argparse
import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx

from alerting import probes
from alerting.actions import Actions
from alerting.monitor import Monitor, run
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


def build(settings: Settings, client: httpx.Client) -> Monitor:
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
    return Monitor(
        Store(settings.state_dir / "monitor.db"),
        checks,
        interval=settings.interval,
        services=tuple(name for name, _ in settings.ai_services),
        rules_path=settings.state_dir / "rules.json",
        certificate=settings.tls is not None,
        actions=Actions(settings.state_dir / "actions.db"),
    )


def command(state_dir: Path, do: str, rule: str | None, by: str, minutes: int, now: float) -> int:
    """List the open alerts, or answer one. Returns the exit code."""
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


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m alerting", description=__doc__)
    parser.add_argument("do", nargs="?", choices=["alerts", "ack", "snooze"])
    parser.add_argument("rule", nargs="?", help="which alert, as `alerts` names it")
    parser.add_argument("--by", default="", help="your name, kept with the answer")
    parser.add_argument("--minutes", type=int, default=60, help="how long to snooze")
    parser.add_argument("--ticks", type=int, help="run this many rounds, print, and stop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    settings = settings_from_env(os.environ)
    if args.do:
        raise SystemExit(
            command(settings.state_dir, args.do, args.rule, args.by, args.minutes, time.time())
        )
    with httpx.Client(trust_env=False) as client:
        monitor = build(settings, client)
        run(monitor, ticks=args.ticks)
        snapshot = monitor.store.snapshot()
    print(f"Status: {snapshot['status']}")
    for c in snapshot["conditions"]:
        print(f"  {c['status']:8} {c['title']}: {c['message'] or c['value']}")


if __name__ == "__main__":
    main()
