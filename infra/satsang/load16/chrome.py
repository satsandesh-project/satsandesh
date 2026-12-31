"""One real headless Chrome listener. page/index.html runs the elder app's own player and card
scripts; what it writes to the console is printed here as the light listener's lines are, so that
report.py reads both alike.

Environment: INDEX, BASE, T0, DURATION, PEOPLE, START_SPREAD_S, CHROMIUM (the browser to run)."""

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

LINE = re.compile(r'"LOAD16 (\{.*\})", source: ')


def event(line):
    """The event in one line of Chrome's log, or None."""
    found = LINE.search(line)
    return json.loads(found.group(1)) if found else None


def main():
    people = json.loads(Path(os.environ["PEOPLE"]).read_text(encoding="utf-8"))
    me = people["chrome"][int(os.environ["INDEX"])]
    t0, duration = float(os.environ["T0"]), float(os.environ["DURATION"])
    # after the "#": never sent to the server, so never in an access log
    settings = urlencode(
        {
            "sid": people["session"],
            "token": me["token"],
            "lang": me["lang"],
            "t0": t0,
            "duration": duration,
            "spread": os.environ.get("START_SPREAD_S", "30"),
        }
    )
    root = getattr(os, "geteuid", lambda: 1)() == 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        browser = subprocess.Popen(
            [
                os.environ.get("CHROMIUM", "chromium"),
                "--headless=new",
                *(["--no-sandbox"] if root else []),  # a container's root cannot sandbox
                "--disable-gpu",
                "--ignore-certificate-errors",  # the stack's own certificate authority
                "--autoplay-policy=no-user-gesture-required",
                "--no-first-run",
                "--enable-logging=stderr",
                "--v=0",
                f"--user-data-dir={profile}",
                f"{os.environ['BASE']}/load16/index.html#{settings}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        )
        # a browser that never says "end" is not waited for
        deadline = threading.Timer(max(1.0, t0 + duration + 30 - time.time()), browser.kill)
        deadline.start()
        try:
            for line in browser.stderr:
                said = event(line)
                if said:
                    print(json.dumps(said), flush=True)
                    if said["ev"] == "end":
                        break
        finally:
            deadline.cancel()
            browser.kill()
            browser.wait()


if __name__ == "__main__":
    main()
