"""The Chrome listener: reading its console, and the page itself in a real headless Chrome with
a made-up gateway and a live playlist of silent AAC. Unthrottled; skipped without a Chrome."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chrome
import pytest

HERE = Path(__file__).parent
ASSETS = HERE.parents[2] / "clients" / "elder-app" / "assets"
CHROME = (
    os.environ.get("CHROMIUM")
    or shutil.which("chromium")
    or shutil.which("google-chrome")
    or shutil.which("chrome", path=r"C:\Program Files\Google\Chrome\Application")
)

# one AAC-LC frame of silence, mono 44.1 kHz, with its ADTS header: 1024 samples
FRAME = bytes.fromhex("FFF15040017FFC01182007")
FRAMES = 86
SEGMENT_S = FRAMES * 1024 / 44100
TOKEN = "example-token"


def test_a_console_line_gives_back_the_event():
    line = (
        '[12:34:1231/101010.123456:INFO:CONSOLE(42)] "LOAD16 {"ev":"card","t":1.5,"id":"c"}", '
        "source: https://caddy/load16/page.js (42)\n"
    )
    assert chrome.event(line) == {"ev": "card", "t": 1.5, "id": "c"}
    assert chrome.event('[1:2:INFO:CONSOLE(1)] "hello", source: x (1)\n') is None


class Fake(BaseHTTPRequestHandler):
    web: Path
    began: float

    def log_message(self, *args):
        pass

    def answer(self, body, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.endswith(".m3u8"):
            newest = int((time.time() - self.began) / SEGMENT_S)
            first = max(0, newest - 8)
            lines = [
                "#EXTM3U",
                "#EXT-X-VERSION:3",
                "#EXT-X-TARGETDURATION:2",
                f"#EXT-X-MEDIA-SEQUENCE:{first}",
            ]
            for n in range(first, newest):
                lines += [f"#EXTINF:{SEGMENT_S:.3f},", f"seg-{n}.aac"]
            self.answer("\n".join(lines).encode() + b"\n", "application/vnd.apple.mpegurl")
        elif path.endswith(".aac"):
            self.answer(FRAME * FRAMES, "audio/aac")
        elif path.endswith("/captions/current"):
            if self.headers.get("Authorization") != "Bearer " + TOKEN:
                self.send_error(401)
                return
            card = {
                "id": "card-1",
                "text": "example",
                "language": "te",
                "in_your_language": True,
                "visible_in_s": 0,
                "expires_in_s": 60,
                "audio_url": None,
            }
            body = {"session_status": "live", "card": card}
            self.answer(json.dumps(body).encode(), "application/json")
        else:
            file = self.web / path.rsplit("/", 1)[-1]
            if not file.is_file():
                self.send_error(404)
                return
            kind = "text/html" if file.suffix == ".html" else "text/javascript"
            self.answer(file.read_bytes(), kind)


@pytest.mark.skipif(not CHROME, reason="no Chrome on this machine")
def test_the_page_plays_shows_the_card_and_reports(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    for file in (HERE / "page").iterdir():
        shutil.copy(file, web)
    for name in ("satsang_player.js", "satsang_cards.js", "vendor/hls.min.js"):
        shutil.copy(ASSETS / name, web)
    Fake.web, Fake.began = web, time.time() - 30
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    people = {"session": "s1", "chrome": [{"id": "p", "lang": "te", "token": TOKEN}]}
    (tmp_path / "people.json").write_text(json.dumps(people), encoding="utf-8")
    env = dict(
        os.environ,
        PEOPLE=str(tmp_path / "people.json"),
        INDEX="0",
        BASE=f"http://127.0.0.1:{server.server_port}",
        T0=str(int(time.time()) + 3),
        DURATION="20",
        START_SPREAD_S="1",
        CHROMIUM=CHROME,
    )
    try:
        done = subprocess.run(
            [sys.executable, str(HERE / "chrome.py")],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=True,
        )
    finally:
        server.shutdown()
    events = [json.loads(line) for line in done.stdout.splitlines()]
    by_kind = {e["ev"]: e for e in events}
    assert by_kind["hello"]["aac"] is True
    assert by_kind["end"]["started_at"] - by_kind["play"]["t"] < 10
    assert by_kind["end"]["stalls"] == []
    assert by_kind["card"]["id"] == "card-1" and by_kind["card"]["own"] is True
    samples = [e for e in events if e["ev"] == "sample"]
    assert len(samples) >= 2
    assert all(0 <= s["off"] <= SEGMENT_S + 0.5 for s in samples)
    assert samples[-1]["seq"] > samples[0]["seq"]
    assert TOKEN not in done.stdout + done.stderr
