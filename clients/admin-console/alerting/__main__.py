"""`python -m alerting`: watch for ever. `--ticks N` runs N rounds, prints and stops."""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx

from alerting import probes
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
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m alerting", description=__doc__)
    parser.add_argument("--ticks", type=int, help="run this many rounds, print, and stop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    settings = settings_from_env(os.environ)
    with httpx.Client(trust_env=False) as client:
        monitor = build(settings, client)
        run(monitor, ticks=args.ticks)
        snapshot = monitor.store.snapshot()
    print(f"Status: {snapshot['status']}")
    for c in snapshot["conditions"]:
        print(f"  {c['status']:8} {c['title']}: {c['message'] or c['value']}")


if __name__ == "__main__":
    main()
