"""assets/sw.js, the site's one service worker, run for real under Node against a fake global.

It is shared: it shows whatever the gateway sends, so a later message push can use it unchanged.
Because it shows anything, it does not follow any link it is given (M1's condition on PR review):
only a path on our own site, or our own origin. Anything else opens the app's home page.
It also has no `fetch` handler and no cache, so a bad version cannot strand an elder's phone.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
ORIGIN = "https://satsang.example"


def run(**scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the service worker tests did NOT run")
    proc = subprocess.run(
        [node, str(HERE / "satsang_sw_runner.js")],
        input=json.dumps(scenario),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def test_it_listens_for_pushes_and_taps_and_nothing_else():
    assert run()["listeners"] == ["push", "notificationclick"]


def test_a_push_shows_what_the_gateway_sent():
    message = {"title": "భజన", "body": "30 నిమిషాల్లో", "data": {"url": "/satsang/abc"}}
    [[title, options]] = run(push=json.dumps(message))["shown"]
    assert (title, options["body"], options["data"]) == (
        "భజన",
        "30 నిమిషాల్లో",
        {"url": "/satsang/abc"},
    )


@pytest.mark.parametrize("raw", [None, "not json", "[]", '{"title": 7}'])
def test_a_push_it_cannot_read_still_shows_something(raw):
    """A browser requires a visible notification for every push, so silence is not an option."""
    [[title, options]] = run(push=raw)["shown"]
    assert title == "SatSandesh" and options["body"] == ""


@pytest.mark.parametrize(
    "url, opened",
    [
        ("/satsang/abc", "/satsang/abc"),
        (f"{ORIGIN}/satsang/abc?x=1", "/satsang/abc?x=1"),
        ("https://evil.example/satsang/abc", "/"),
        ("//evil.example/x", "/"),
        ("/\\evil.example/x", "/"),
        (f"{ORIGIN}.evil.example/x", "/"),
        ("javascript:alert(1)", "/"),
        ("satsang/abc", "/"),
        ("", "/"),
        (None, "/"),
        (7, "/"),
    ],
)
def test_a_tap_only_ever_opens_our_own_site(url, opened):
    out = run(click={"url": url})
    assert out["opened"] == [ORIGIN + opened] and out["closed"] == 1


def test_a_tap_brings_forward_the_page_that_is_already_open():
    there = f"{ORIGIN}/satsang/abc"
    out = run(click={"url": "/satsang/abc"}, open=[f"{ORIGIN}/", there])
    assert out["focused"] == [there] and out["opened"] == []
