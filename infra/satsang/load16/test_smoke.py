"""listener.py and driver.py, for real, against a pretend gateway and stream on this machine:
they must log what report.py reads. About 20 seconds."""

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import report

HERE = Path(__file__).parent
SID, BORN = "s1", time.time()
QUESTIONS, CARD = {}, {"id": "c1", "shown": False}


class Fake(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def answer(self, status, body=b"", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.endswith(".m3u8"):
            newest = int(time.time() - BORN) + 4
            first = max(0, newest - 8)
            lines = [f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{first}\n#EXT-X-TARGETDURATION:1"]
            lines += [f"#EXTINF:1.000,\n{SID}-{n}.ts" for n in range(first, newest)]
            return self.answer(200, "\n".join(lines).encode())
        if path.endswith(".ts"):
            return self.answer(200, b"x" * 2000)
        if path.endswith("/captions/current"):
            card = None
            if CARD["shown"]:
                card = {
                    "id": CARD["id"],
                    "in_your_language": True,
                    "visible_in_s": 0,
                    "expires_in_s": 100,
                }
            return self.answer(200, {"card": card}, [("ETag", '"a"')])
        if path.endswith("/questions"):
            return self.answer(200, {"items": [{"id": q} for q in QUESTIONS]})
        return self.answer(200, {"items": []})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = self.path.split("?")[0]
        if path == "/media":
            return self.answer(200, {"uri": "media:m", "format": "webm_opus", "duration_ms": 900})
        if path == "/messages":
            return self.answer(200, {"id": "m1"})
        if path.endswith("/questions"):
            QUESTIONS[f"q{len(QUESTIONS)}"] = True
            return self.answer(201, {})
        if path.endswith("/captions"):
            return self.answer(201, {"id": CARD["id"]})
        if path.endswith("/show"):
            CARD["shown"] = True
            return self.answer(200, {})
        return self.answer(404, {})


def lines(out):
    return [json.loads(x) for x in out.splitlines() if x.startswith("{")]


def test_listener_and_driver_log_what_the_report_reads(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    who = {"id": "u", "token": "example", "lang": "te"}
    people = {"session": SID, "speaker": who, "msg_a": who, "msg_b": who, "listeners": [who]}
    (tmp_path / "people.json").write_text(json.dumps(people))
    for name in ("te-1", "hi-1", "message-te"):
        (tmp_path / f"{name}.webm").write_bytes(b"sound")
        (tmp_path / f"{name}.ms").write_text("900")
    env = dict(
        os.environ,
        PEOPLE=str(tmp_path / "people.json"),
        QUESTIONS=str(tmp_path),
        T0=str(time.time() + 1),
        DURATION="14",
        INDEX="0",
        BASE=url,
        API=url,
        HLS=url,
        ASK="1",
        ASK_FROM_S="3",
        ASK_OVER_S="1",
        START_SPREAD_S="1",
        MODE="run",
        CARDS="1",
        BUSY="1",
        CARD_FIRST_S="3",
        MESSAGE_EVERY_S="3",
    )
    start = [sys.executable, "-B"]
    listener, driver = (
        subprocess.Popen(
            start + [str(HERE / script)], env=env, stdout=subprocess.PIPE, text=True, cwd=HERE
        )
        for script in ("listener.py", "driver.py")
    )
    heard = lines(listener.communicate(timeout=90)[0])
    driven = lines(driver.communicate(timeout=90)[0])
    server.shutdown()

    assert {"hello", "play", "sample", "card", "ask", "end"} <= {e["ev"] for e in heard}
    assert {"seg", "card", "msg", "queue"} <= {e["ev"] for e in driven}
    assert not [e for e in heard + driven if e["ev"] == "fail"]
    segments = {e["seq"]: e for e in driven if e["ev"] == "seg"}
    result = report.sound([heard], segments)
    assert result["started_in_15s"] == 1
    assert result["max_stalls"] <= 1
    assert 1 <= result["max_behind_s"] <= 8
    (card,) = report.captions([heard], [e for e in driven if e["ev"] == "card"])
    assert card["own_within_25s"] == 1
