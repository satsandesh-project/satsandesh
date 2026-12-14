"""The console's deployment (docker-compose.console.yml, infra/caddy/Caddyfile.console).

These pin the properties that make it safe to run, so a later edit cannot quietly drop one:
the console is reachable only through its proxy, the proxy is HTTPS-only behind a password,
the console reaches the gateway inside the network, the gateway's /admin* stays off the elder
app's Caddy, and the secrets have no defaults. They read the files; they do not start Docker
(that was checked on a real stack, see clients/admin-console/DEPLOY.md and the PR).
"""

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "docker-compose.console.yml"
PROXY_CADDYFILE = ROOT / "infra" / "caddy" / "Caddyfile.console"
ELDER_CADDYFILE = ROOT / "infra" / "caddy" / "Caddyfile"
DOCKERIGNORE = ROOT / "clients" / "admin-console" / "Dockerfile.dockerignore"


def _services() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf8"))["services"]


def _caddy_lines(path: Path) -> list[str]:
    """The directives only: comments and blank lines dropped."""
    lines = []
    for raw in path.read_text(encoding="utf8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def test_the_console_itself_publishes_no_port():
    assert "ports" not in _services()["admin-console"]


def test_the_proxy_is_the_one_way_in_and_it_lands_on_https():
    ports = _services()["console-proxy"]["ports"]
    assert len(ports) == 1
    assert str(ports[0]).endswith(":443")


def test_the_console_reaches_the_gateway_inside_the_network():
    env = _services()["admin-console"]["environment"]
    assert env["CONSOLE_SOURCE"] == "gateway"
    assert env["CONSOLE_GATEWAY_URL"] == "http://gateway:8000"
    # The browser reaches Reflex's backend through the proxy, so over HTTPS.
    assert env["REFLEX_API_URL"].startswith("https://")


@pytest.mark.parametrize(
    ("service", "name"),
    [
        ("admin-console", "CONSOLE_GATEWAY_TOKEN"),
        ("console-proxy", "CONSOLE_PASSWORD_HASH"),
        ("console-proxy", "CONSOLE_HOST"),
    ],
)
def test_a_missing_secret_stops_the_stack_instead_of_defaulting(service, name):
    value = _services()[service]["environment"][name]
    assert value.startswith("${" + name + ":?"), value


def test_the_proxy_serves_https_only_behind_a_password():
    lines = _caddy_lines(PROXY_CADDYFILE)
    sites = [ln for ln in lines if ln.endswith("{") and not ln.startswith(("header", "servers"))]
    # The global options block, the one HTTPS site, and the blocks inside it; no plain-HTTP site.
    assert not any(ln.startswith((":80", "http://")) for ln in sites), sites
    assert "{$CONSOLE_HOST}:443 {" in lines
    assert "tls internal" in lines
    assert "basic_auth {" in lines
    assert "{$CONSOLE_USERNAME} {$CONSOLE_PASSWORD_HASH}" in lines


def test_the_proxy_forwards_to_the_console_and_nothing_else():
    lines = _caddy_lines(PROXY_CADDYFILE)
    targets = [ln for ln in lines if ln.startswith("reverse_proxy")]
    assert targets == ["reverse_proxy admin-console:3001 {"]
    assert not any("gateway" in ln for ln in lines)


def test_the_backends_http_redirects_are_turned_into_https():
    """Found in a browser: /members redirects to /members/ with http://, which this HTTPS-only
    port cannot answer. The proxy rewrites the Location header."""
    assert "header_down Location ^http:// https://" in _caddy_lines(PROXY_CADDYFILE)


def test_the_elder_apps_caddy_still_does_not_route_the_admin_api():
    handles = [ln for ln in _caddy_lines(ELDER_CADDYFILE) if ln.startswith("handle")]
    assert not any("/admin" in ln for ln in handles), handles


def test_the_build_context_keeps_what_the_image_copies_and_drops_secrets():
    ignored = set(_caddy_lines(DOCKERIGNORE))
    assert ".env" in ignored
    assert not {"contracts/", "clients/", "clients/admin-console/"} & ignored
