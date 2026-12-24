"""Poll the current card (or send messages) as the listen page would, from many clients.

  python load.py <base-url> <uuid|jwt> <clients> <seconds> <interval_s> [path]

interval 0 means as fast as it will go. `path` defaults to the current card; `{sid}` in it is the
satsang id; "POST:/messages" sends a text message to the first listener. Standard library only (it
runs in a plain python:3.11-slim container on the stack's own network). Each client has its own
token and sends the last ETag back. Prints one JSON line: requests, errors, status counts and the
latency percentiles in milliseconds. Never prints a token."""

import json
import random
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

base, mode, clients, seconds, interval = (
    sys.argv[1],
    sys.argv[2],
    int(sys.argv[3]),
    float(sys.argv[4]),
    float(sys.argv[5]),
)
people = json.load(open("/w/load_people.json", encoding="utf-8"))
tokens = people["uuid_tokens" if mode == "uuid" else "jwt_tokens"]
path = (sys.argv[6] if len(sys.argv) > 6 else "/sessions/{sid}/captions/current").replace(
    "{sid}", people["session"]
)
post = path.startswith("POST:")  # "POST:/messages": send a text message to the first listener
path = path[5:] if post else path
url = f"{base}{path}"
lock = threading.Lock()
latencies, statuses, errors = [], {}, [0]


def client(i: int) -> None:
    token = tokens[(i + 1) % len(tokens)] if post else tokens[i % len(tokens)]
    etag = None
    end = time.time() + seconds
    time.sleep(random.random() * (interval or 0.05))  # clients do not start in step
    while time.time() < end:
        headers = {"Authorization": "Bearer " + token}
        data = None
        if post:
            headers["Content-Type"] = "application/json"
            data = json.dumps(
                {
                    "client_msg_id": str(uuid.uuid4()),
                    "kind": "text",
                    "source_lang": "te",
                    "target_type": "user",
                    "target_id": people["uuid_tokens"][0],
                    "text": "load test",
                }
            ).encode()
        if etag:
            headers["If-None-Match"] = etag
        started = time.perf_counter()
        status = 0
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers, data=data), timeout=40
            ) as resp:
                status = resp.status
                etag = resp.headers.get("ETag") or etag
                resp.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            if exc.code == 304:
                etag = exc.headers.get("ETag") or etag
        except Exception:
            with lock:
                errors[0] += 1
            status = -1
        took = (time.perf_counter() - started) * 1000
        with lock:
            latencies.append(took)
            statuses[status] = statuses.get(status, 0) + 1
        if interval:
            time.sleep(max(0.0, interval + random.uniform(-1, 1) * min(1.0, interval / 4)))


threads = [threading.Thread(target=client, args=(i,)) for i in range(clients)]
t0 = time.time()
for t in threads:
    t.start()
for t in threads:
    t.join()
wall = time.time() - t0
latencies.sort()


def pct(p: float) -> float:
    return (
        round(latencies[min(len(latencies) - 1, int(len(latencies) * p))], 1) if latencies else 0.0
    )


print(
    json.dumps(
        {
            "mode": mode,
            "path": path.replace(people["session"], "{sid}"),
            "clients": clients,
            "interval_s": interval,
            "seconds": round(wall, 1),
            "requests": len(latencies),
            "per_second": round(len(latencies) / wall, 1),
            "errors": errors[0],
            "statuses": statuses,
            "p50_ms": pct(0.50),
            "p95_ms": pct(0.95),
            "p99_ms": pct(0.99),
            "max_ms": round(max(latencies), 1) if latencies else 0,
            "mean_ms": round(statistics.mean(latencies), 1) if latencies else 0,
        }
    )
)
