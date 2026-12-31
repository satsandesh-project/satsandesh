"""Run on the server (python3, standard library): `sample.py <project>`. Prints one JSON line:
MemAvailable in GB, the 1-minute load, and CPU% and MiB of every container of the project."""

import json
import subprocess
import sys
import time

UNITS = {"KiB": 1 / 1024, "MiB": 1.0, "GiB": 1024.0, "B": 1 / 1048576}


def mib(text):
    for unit in ("GiB", "MiB", "KiB", "B"):
        if text.endswith(unit):
            return round(float(text[: -len(unit)]) * UNITS[unit], 1)
    return 0.0


def main():
    project = sys.argv[1]
    with open("/proc/meminfo") as f:
        available = next(int(x.split()[1]) for x in f if x.startswith("MemAvailable:"))
    with open("/proc/loadavg") as f:
        load = float(f.read().split()[0])
    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}"],
        stdout=subprocess.PIPE,
        universal_newlines=True,
        check=True,
    ).stdout
    containers = {}
    for line in out.splitlines():
        name, cpu, usage = line.split("|")
        if name.startswith(project + "-"):
            containers[name] = [float(cpu.rstrip("%")), mib(usage.split("/")[0].strip())]
    # the 60 listeners are one row: their CPU and memory together
    listeners = [v for k, v in containers.items() if "-listener-" in k]
    if listeners:
        containers = {k: v for k, v in containers.items() if "-listener-" not in k}
        containers[project + "-listeners"] = [
            round(sum(v[0] for v in listeners), 1),
            round(sum(v[1] for v in listeners), 1),
        ]
    print(
        json.dumps(
            {
                "t": round(time.time(), 3),
                "available_gb": round(available / 1048576, 2),
                "load": load,
                "containers": containers,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
