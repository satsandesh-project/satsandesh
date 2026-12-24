"""app/log_redact.py: a session token or an invite token must never be written to the gateway's logs.

Found by the Week 12 security pass (docs/security-checklist.md B1): the browser's WebSocket
handshake carries the session token as `?token=` (browsers cannot set headers on one), and the QR
route carries a signed invite token in its path. uvicorn's access log writes both, so `docker logs`
held live credentials. These tests run the REAL uvicorn in a child process, as the Dockerfile does,
and read what it printed.

NOT checked here: a WebSocket through the real uvicorn (the format is tested on its own record),
and Caddy's logs (Caddy writes no access log unless the Caddyfile asks for one: it does not).
"""

import logging
import socket
import subprocess
import sys
import time
import urllib.request
from io import StringIO
from pathlib import Path

import pytest

from app import log_redact
from app.log_redact import REDACTED, redact

HERE = Path(__file__).parent
SECRET = "S3CR3T-TOKEN-VALUE-abc123"


def test_a_token_in_a_query_string_is_hidden_and_the_rest_of_the_line_is_kept() -> None:
    line = f"GET /ws?token={SECRET}&circle=7 HTTP/1.1"
    out = redact(line)
    assert SECRET not in out
    assert out == f"GET /ws?token={REDACTED}&circle=7 HTTP/1.1"


@pytest.mark.parametrize("name", ["token", "access_token", "invite", "key", "secret", "TOKEN"])
def test_the_usual_secret_parameter_names_are_hidden(name) -> None:
    assert SECRET not in redact(f"/anything?x=1&{name}={SECRET}")


def test_an_invite_token_in_the_qr_path_is_hidden() -> None:
    out = redact(f"/onboarding/qr/{SECRET}")
    assert SECRET not in out and out == f"/onboarding/qr/{REDACTED}"


def test_a_path_and_a_query_with_nothing_secret_are_left_alone() -> None:
    for text in ("/circles?limit=10", "/health", "/messages?since=2026-12-24T10:00:00Z", ""):
        assert redact(text) == text


def test_a_secret_is_hidden_wherever_the_access_log_puts_it() -> None:
    """uvicorn logs `%s - "%s %s HTTP/%s" %d` for HTTP and `%s - "WebSocket %s" [accepted]` for a socket."""
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("test.uvicorn.access.shape")
    logger.handlers[:] = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addFilter(log_redact.RedactSecrets())
    logger.info(
        '%s - "%s %s HTTP/%s" %d', "10.0.0.5:5555", "GET", f"/ws?token={SECRET}", "1.1", 200
    )
    logger.info('%s - "WebSocket %s" [accepted]', "10.0.0.5:5556", f"/ws?token={SECRET}")
    logger.info('%s - "GET %s HTTP/1.1" 200', "10.0.0.5:5557", f"/onboarding/qr/{SECRET}")
    printed = stream.getvalue()
    assert SECRET not in printed
    assert printed.count(REDACTED) == 3
    assert "WebSocket /ws?token=" in printed  # the line is still a useful line


def test_a_log_call_with_no_arguments_or_odd_arguments_still_works() -> None:
    stream = StringIO()
    logger = logging.getLogger("test.uvicorn.access.odd")
    logger.handlers[:] = [logging.StreamHandler(stream)]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addFilter(log_redact.RedactSecrets())
    logger.info("plain message")
    logger.info("a number %d and a dict %s", 5, {"k": "v"})
    logger.info("%(a)s", {"a": f"/ws?token={SECRET}"})
    printed = stream.getvalue()
    assert "plain message" in printed and "a number 5" in printed
    assert SECRET not in printed


def test_install_puts_the_filter_on_the_uvicorn_loggers_once() -> None:
    log_redact.install_redaction()
    log_redact.install_redaction()
    for name in ("uvicorn.access", "uvicorn.error"):
        filters = [
            f for f in logging.getLogger(name).filters if isinstance(f, log_redact.RedactSecrets)
        ]
        assert len(filters) == 1, name


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_real_uvicorn_does_not_print_a_token_it_was_sent(tmp_path) -> None:
    """The stock command line (`uvicorn <app>`, as the Dockerfile runs it) with a one-line ASGI app
    that installs the redaction exactly as app/main.py does."""
    app_file = tmp_path / "redact_probe_app.py"
    app_file.write_text(
        "from app.log_redact import install_redaction\n"
        "install_redaction()\n"
        "async def app(scope, receive, send):\n"
        "    if scope['type'] == 'http':\n"
        "        await send({'type': 'http.response.start', 'status': 200, 'headers': []})\n"
        "        await send({'type': 'http.response.body', 'body': b'ok'})\n",
        encoding="utf-8",
    )
    port = _free_port()
    env_path = (
        f"{HERE.parent};{HERE.parent.parent.parent}"
        if sys.platform == "win32"
        else f"{HERE.parent}:{HERE.parent.parent.parent}"
    )
    import os

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "redact_probe_app:app", "--port", str(port)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": env_path},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        urllib.request.urlopen(f"http://127.0.0.1:{port}/onboarding/qr/{SECRET}", timeout=5).read()
        urllib.request.urlopen(f"http://127.0.0.1:{port}/x?token={SECRET}", timeout=5).read()
    finally:
        proc.terminate()
        output, _ = proc.communicate(timeout=20)
    assert "GET /onboarding/qr/" in output, output  # the access log really was on
    assert SECRET not in output, output
