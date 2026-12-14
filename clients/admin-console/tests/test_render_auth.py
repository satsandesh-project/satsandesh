"""The login in front of the console on Render (render_auth.py), and the Render deploy files.

The gate is driven as raw ASGI around a stand-in app that records what reached it, so "401"
here also means "the console never saw the request". check_login.py asks the same of a
running server.
"""

import asyncio
import base64
import sys
from pathlib import Path

import pytest

CONSOLE = Path(__file__).resolve().parents[1]
ROOT = CONSOLE.parents[1]
sys.path.insert(0, str(CONSOLE))

from render_auth import COOKIE, LoginGate, load_credentials  # noqa: E402

USER, PASSWORD = "admin", "a-long-test-password"
HOST = b"satsandesh-console.onrender.com"


def basic(user: str = USER, password: str = PASSWORD) -> tuple[bytes, bytes]:
    return b"authorization", b"Basic " + base64.b64encode(f"{user}:{password}".encode())


class Console:
    """Stands in for Reflex: counts the requests that got through."""

    def __init__(self, response_headers=()):
        self.reached = 0
        self.response_headers = list(response_headers)

    async def __call__(self, scope, receive, send):
        self.reached += 1
        if scope["type"] == "http":
            await send(
                {"type": "http.response.start", "status": 200, "headers": self.response_headers}
            )
            await send({"type": "http.response.body", "body": b"ok"})
        else:
            await send({"type": "websocket.accept"})


def ask(gate, headers=(), kind="http", path="/", method="GET", denial=True) -> list[dict]:
    scope = {"type": kind, "path": path, "method": method, "headers": [(b"host", HOST), *headers]}
    if denial:
        scope["extensions"] = {"websocket.http.response": {}}
    sent: list[dict] = []

    async def receive():
        return {"type": "websocket.connect" if kind == "websocket" else "http.request"}

    async def send(message):
        sent.append(message)

    asyncio.run(gate(scope, receive, send))
    return sent


def gated(**kwargs) -> tuple[LoginGate, Console]:
    console = Console(**kwargs)
    return LoginGate(console, USER, PASSWORD), console


def header(message: dict, name: bytes) -> bytes | None:
    return dict(message["headers"]).get(name)


PATHS = ["/", "/members/", "/circles", "/announce", "/assets/x.js", "/ping", "/_upload", "/_event"]


@pytest.mark.parametrize("method", ["GET", "POST", "OPTIONS", "HEAD"])
@pytest.mark.parametrize("path", PATHS)
def test_no_password_gets_401_on_every_path(path, method):
    gate, console = gated()
    start = ask(gate, path=path, method=method)[0]
    assert start["status"] == 401
    assert header(start, b"www-authenticate").startswith(b"Basic ")
    assert console.reached == 0


@pytest.mark.parametrize(
    "bad",
    [
        basic(password="not-the-password"),
        basic(user="someone-else"),
        basic(password=""),
        (b"authorization", b"Basic not-base64!"),
        (b"authorization", b"Bearer " + base64.b64encode(f"{USER}:{PASSWORD}".encode())),
        (b"cookie", COOKIE.encode() + b"=9999999999.made-up"),
        (b"cookie", COOKIE.encode() + b"="),
    ],
)
def test_a_wrong_password_or_forged_cookie_gets_401(bad):
    gate, console = gated()
    assert ask(gate, [bad])[0]["status"] == 401
    assert console.reached == 0


def test_the_websocket_without_a_password_is_refused_with_401():
    gate, console = gated()
    sent = ask(gate, kind="websocket", path="/_event/")
    assert sent[0]["type"] == "websocket.http.response.start"
    assert sent[0]["status"] == 401
    assert console.reached == 0


def test_the_websocket_is_closed_where_the_server_cannot_send_a_status():
    gate, console = gated()
    sent = ask(gate, kind="websocket", path="/_event/", denial=False)
    assert [m["type"] for m in sent] == ["websocket.close"]
    assert console.reached == 0


def test_the_password_lets_both_kinds_in_and_the_cookie_alone_then_works():
    gate, console = gated()
    start = ask(gate, [basic()])[0]
    assert start["status"] == 200
    cookie = header(start, b"set-cookie")
    for flag in (b"HttpOnly", b"Secure", b"SameSite=Strict"):
        assert flag in cookie
    session = (b"cookie", cookie.split(b";")[0])

    assert ask(gate, [basic()], kind="websocket")[0]["type"] == "websocket.accept"
    assert ask(gate, [session], kind="websocket")[0]["type"] == "websocket.accept"
    assert ask(gate, [session])[0]["status"] == 200
    assert console.reached == 4


def test_the_cookie_expires_and_does_not_survive_a_restart(monkeypatch):
    gate, _ = gated()
    session = (b"cookie", header(ask(gate, [basic()])[0], b"set-cookie").split(b";")[0])

    restarted, _ = gated()
    assert ask(restarted, [session])[0]["status"] == 401

    monkeypatch.setattr("render_auth.time.time", lambda: 4_000_000_000)
    assert ask(gate, [session])[0]["status"] == 401


@pytest.mark.parametrize("kind", ["http", "websocket"])
def test_another_web_page_cannot_use_the_admins_password(kind):
    gate, console = gated()
    sent = ask(gate, [basic(), (b"origin", b"https://evil.example")], kind=kind)
    assert sent[0]["status"] == 403
    assert console.reached == 0


def test_the_consoles_own_origin_is_accepted():
    gate, console = gated()
    ask(gate, [basic(), (b"origin", b"https://" + HOST)], kind="websocket")
    assert console.reached == 1


def test_the_slash_redirect_stays_on_https_behind_render():
    location = (b"location", b"http://" + HOST + b"/members/")
    gate, _ = gated(response_headers=[location])
    start = ask(gate, [basic(), (b"x-forwarded-proto", b"https")])[0]
    assert header(start, b"location") == b"https://" + HOST + b"/members/"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"CONSOLE_USERNAME": "admin"},
        {"CONSOLE_PASSWORD": PASSWORD},
        {"CONSOLE_USERNAME": "  ", "CONSOLE_PASSWORD": PASSWORD},
        {"CONSOLE_USERNAME": "admin", "CONSOLE_PASSWORD": "short"},
        {"CONSOLE_USERNAME": "ad:min", "CONSOLE_PASSWORD": PASSWORD},
    ],
)
def test_it_refuses_to_start_without_a_usable_username_and_password(env):
    with pytest.raises(SystemExit, match="Refusing to start"):
        load_credentials(env)


def test_the_app_the_server_runs_refuses_without_a_password(monkeypatch):
    import render_app

    monkeypatch.delenv("CONSOLE_PASSWORD", raising=False)
    with pytest.raises(SystemExit, match="Refusing to start"):
        render_app.create_app()


def _lines(path: Path) -> list[str]:
    return [line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf8").splitlines()]


def test_the_image_starts_only_through_the_login_and_bakes_in_no_secret():
    lines = _lines(CONSOLE / "Dockerfile.render")
    assert [ln for ln in lines if ln.startswith(("CMD", "ENTRYPOINT"))] == [
        'CMD ["python", "render_app.py", "serve"]'
    ]
    assert [ln for ln in lines if ln.startswith("ARG")] == ["ARG REFLEX_API_URL"]


def test_render_asks_for_the_secrets_and_the_build_context_has_the_console():
    yaml = pytest.importorskip("yaml")
    services = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf8"))["services"]
    (console,) = [s for s in services if s["name"] == "satsandesh-console"]
    env = {e["key"]: e for e in console["envVars"]}
    for secret in ("CONSOLE_GATEWAY_TOKEN", "CONSOLE_USERNAME", "CONSOLE_PASSWORD"):
        assert env[secret] == {"key": secret, "sync": False}
    assert env["CONSOLE_SOURCE"]["value"] == "gateway"
    assert env["CONSOLE_GATEWAY_URL"]["value"] == "https://satsandesh-gateway.onrender.com"
    # A health check without the password gets 401, and Render would never call it healthy.
    assert "healthCheckPath" not in console

    ignored = _lines(ROOT / ".dockerignore")
    assert "clients/*" in ignored and "!clients/admin-console/" in ignored
    assert "clients/" not in ignored
