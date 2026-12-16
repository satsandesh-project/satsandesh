"""Tests for elder_app.pages.claim (/claim): the sign-in script runs for real under Node."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app.pages import claim

CODE = "a" * 43
USER_ID = "11111111-2222-4333-8444-555555555555"
OK = {"access_token": "tok", "user_id": USER_ID, "display_name": "Lakshmi", "language": "te"}

HARNESS = """
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const local = Object.assign({}, input.local), calls = [], gone = [];
const location = { hash: input.hash, pathname: "/claim", assign: (u) => gone.push(u) };
const ctx = {
  location,
  history: { replaceState: () => { location.hash = ""; } },
  localStorage: {
    getItem: (k) => (k in local ? local[k] : null),
    setItem: (k, v) => { local[k] = String(v); },
  },
  fetch: async (url, opts) => {
    calls.push({ url, body: JSON.parse(opts.body) });
    if (input.status === 0) throw new Error("network down");
    return { ok: input.status === 200, status: input.status, json: async () => input.body };
  },
};
ctx.window = ctx;
vm.createContext(ctx);
(async () => {
  const result = await vm.runInContext(input.script, ctx);
  process.stdout.write(JSON.stringify({ result, local, calls, gone, hash: location.hash }));
})();
"""


def run(status=200, body=OK, hash_=f"#claim={CODE}", local=None):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the browser-script tests did NOT run")
    payload = {
        "script": claim.sign_in_js(),
        "status": status,
        "body": body,
        "hash": hash_,
        "local": local or {},
    }
    proc = subprocess.run(
        [node, "-e", HARNESS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_a_good_code_signs_the_phone_in_as_that_member_and_opens_the_app():
    out = run(local={"satsandesh_my_id": "old-random-id"})
    assert out["calls"][0]["url"].endswith("/onboarding/claim")
    assert out["calls"][0]["body"] == {"claim_code": CODE}
    assert out["local"]["satsandesh_my_id"] == USER_ID
    assert out["local"]["satsandesh_my_name"] == "Lakshmi"
    assert json.loads(out["local"]["sat_prefs"]) == {"lang": "te", "locked": True}
    assert out["hash"] == "" and out["gone"] == ["/"]
    assert out["result"] == "ok"


def test_a_language_the_app_does_not_offer_leaves_the_language_choice_alone():
    assert "sat_prefs" not in run(body={**OK, "language": "kn"})["local"]


@pytest.mark.parametrize("status", [410, 422])
def test_a_dead_code_changes_nothing_on_the_phone(status):
    out = run(status=status, body={}, local={"satsandesh_my_id": "old"})
    assert out["result"] == "gone" and out["local"] == {"satsandesh_my_id": "old"}
    assert out["gone"] == []


@pytest.mark.parametrize("status", [0, 404, 500])
def test_a_failure_keeps_the_code_so_the_button_can_be_pressed_again(status):
    out = run(status=status, body={})
    assert out["result"] == "retry" and out["hash"] == f"#claim={CODE}"
    assert out["local"] == {}


def test_without_a_code_nothing_is_sent():
    out = run(hash_="")
    assert out["result"] == "gone" and out["calls"] == []


def test_the_page_is_registered_and_the_button_is_big():
    app_py = (Path(__file__).parent.parent / "elder_app" / "elder_app.py").read_text("utf-8")
    assert "app.add_page(claim.page, route=claim.ROUTE, title=claim.TITLE)" in app_py
    assert int(claim.BUTTON_MIN_HEIGHT.removesuffix("px")) >= 88
    assert claim.page() is not None
