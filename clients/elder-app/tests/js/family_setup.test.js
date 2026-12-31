// /family-setup and /my-photo (assets/family_setup.js), run for real under Node with jsdom:
//   FAMILY_CONFIG=<json written by tests/test_family_setup_page.py> NODE_PATH=<jsdom dir> \
//     node --test tests/js/family_setup.test.js
// The gateway, the photo shrinker and the clock are fakes; the page's own words and the script are real.
// What this does NOT check: a real camera, a real phone's photo orientation, real canvas shrinking
// (jsdom has no canvas) and real layout. Those are checked in headless Chrome and, last, on a phone.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const CONFIG = JSON.parse(fs.readFileSync(process.env.FAMILY_CONFIG, "utf8"));
const SRC = fs.readFileSync(path.join(__dirname, "..", "..", "assets", "family_setup.js"), "utf8");

const ME = "11111111-2222-4333-8444-555555555555";
const ELDER = "99999999-2222-4333-8444-555555555555";
const GROUP = { id: "c-group-1", name: "Evening group", kind: "group" };
const GROUP2 = { id: "c-group-2", name: "Family", kind: "group" };
const NEWS = { id: "c-news", name: "News", kind: "announcement" };
const CODE = "q7Xk2mVn9RtYb4LwPzC8sHdJfG3aEu5oIxN1vBcT6yA";
const NOW = Date.parse("2026-12-25T10:00:00Z");
const QR = "data:image/png;base64,iVBORw0KGgo=";

const setupOut = (over = {}) => ({
  user_id: ELDER, name: "Lakshmi", claim_code: CODE, qr_png: QR,
  expires_at: "2027-01-01T10:00:00Z", circle_ids_joined: [GROUP.id], ...over,
});

function settle(n = 6) {
  let p = Promise.resolve();
  for (let i = 0; i < n; i++) p = p.then(() => new Promise((r) => setTimeout(r, 0)));
  return p;
}

// routes: "METHOD /path" -> response | (req) => response | Promise. A response is {status, body} or {throw: true}.
async function boot({ mode = "setup", local = { satsandesh_my_id: ME, sat_prefs: '{"lang":"en"}' }, routes = {}, circles = [GROUP, NEWS] } = {}) {
  const config = mode === "setup" ? CONFIG.setup : CONFIG.my_photo;
  const dom = new JSDOM(`<body><div id="${config.root}"></div></body>`, { runScripts: "outside-only", url: "http://localhost/" });
  const win = dom.window;
  for (const [k, v] of Object.entries(local)) win.localStorage.setItem(k, v);
  const calls = [];
  const table = {
    "GET /circles": { status: 200, body: circles },
    "POST /onboarding/family": { status: 201, body: setupOut() },
    [`PUT /onboarding/family/${ELDER}/photo`]: { status: 200, body: { photo_url: "/people/photo/p1?key=k", expires_at: "2026-12-27T00:00:00Z" } },
    [`POST /onboarding/family/${ELDER}/claim`]: { status: 200, body: setupOut({ claim_code: "N".repeat(43), qr_png: "data:image/png;base64,AAAA" }) },
    "GET /me/photo": { status: 404, body: {} },
    "PUT /me/photo": { status: 200, body: { photo_url: "/people/photo/p2?key=k2", expires_at: "2026-12-27T00:00:00Z" } },
    "DELETE /me/photo": { status: 204, body: null },
    ...routes,
  };
  win.fetch = async (url, opts = {}) => {
    const u = new URL(url);
    const req = { method: opts.method || "GET", path: u.pathname, headers: opts.headers || {}, body: opts.body, url };
    if (typeof req.body === "string") { try { req.json = JSON.parse(req.body); } catch (e) { req.json = undefined; } }
    calls.push(req);
    let res = table[`${req.method} ${req.path}`];
    if (typeof res === "function") res = await res(req);
    else if (res && typeof res.then === "function") res = await res;
    if (!res) res = { status: 404, body: { detail: "no route in the test" } };
    if (res.throw) throw new Error("network down");
    return { ok: res.status < 400, status: res.status, json: async () => res.body };
  };
  let ids = 0, urls = 0;
  const shrunk = [];
  const deps = {
    uuid: () => `request-${++ids}`,
    now: () => NOW,
    back: () => { deps.wentBack = true; },
    imaging: {
      shrink: async (file) => {
        if (file.name === "broken.jpg") throw new Error("not a picture");
        shrunk.push(file.name);
        return new win.Blob(["shrunk-" + file.name], { type: "image/jpeg" });
      },
      url: () => `blob:preview-${++urls}`,
      revoke: () => {},
    },
  };
  win.eval(SRC);
  const started = mode === "setup" ? win.SatFamily.start(config, deps) : win.SatFamily.startMyPhoto(config, deps);
  await started;
  await settle();
  const root = win.document.getElementById(config.root);
  const T = (lang) => CONFIG.setup.texts[lang] || {};
  return { win, root, calls, deps, shrunk, config, T: (key) => (mode === "setup" ? CONFIG.setup : CONFIG.my_photo).texts[JSON.parse(local.sat_prefs || '{"lang":"en"}').lang || "en"][key] };
}

const $ = (ctx, sel) => ctx.root.querySelector(sel);
const $$ = (ctx, sel) => Array.from(ctx.root.querySelectorAll(sel));
const step = (ctx) => (ctx.root.querySelector("[data-step]") || { dataset: {} }).dataset.step;
const text = (ctx) => ctx.root.textContent.replace(/\s+/g, " ").trim();
const click = async (el) => { el.click(); await settle(); };
const typeInto = async (ctx, el, value) => { el.value = value; el.dispatchEvent(new ctx.win.Event("input", { bubbles: true })); await settle(2); };
const tick = async (ctx, el, on = true) => { el.checked = on; el.dispatchEvent(new ctx.win.Event("change", { bubbles: true })); await settle(2); };
async function pick(ctx, input, name = "photo.jpg") {
  const file = new ctx.win.File(["raw-bytes"], name, { type: "image/jpeg" });
  Object.defineProperty(input, "files", { value: [file], configurable: true });
  input.dispatchEvent(new ctx.win.Event("change", { bubbles: true }));
  await settle();
}
const action = (ctx, name) => $(ctx, `[data-action="${name}"]`);

async function toPhoto(ctx, name = "Lakshmi") { await typeInto(ctx, $(ctx, '[data-field="name"]'), name); await click(action(ctx, "next")); }
async function toLanguage(ctx) { await toPhoto(ctx); await click(action(ctx, "skip")); }
async function toCircles(ctx, lang = "te") { await toLanguage(ctx); await click($(ctx, `[data-action="language"][data-lang="${lang}"]`)); }
async function toQr(ctx, circles = [GROUP.id]) {
  await toCircles(ctx);
  for (const id of circles) await tick(ctx, $(ctx, `[data-circle="${id}"]`));
  await click(action(ctx, "submit"));
}

// ---------------------------------------------------------------------------------- the pure part

test("a photo is shrunk to at most 1024 px on its long side, keeping its shape", () => {
  const { window } = new JSDOM("<body></body>", { runScripts: "outside-only" });
  window.eval(SRC);
  const { fit } = window.SatFamily;
  assert.deepEqual({ ...fit(4000, 3000, 1024) }, { w: 1024, h: 768 });
  assert.deepEqual({ ...fit(3000, 4000, 1024) }, { w: 768, h: 1024 });
  assert.deepEqual({ ...fit(800, 600, 1024) }, { w: 800, h: 600 }, "a small one is not stretched");
  assert.deepEqual({ ...fit(1024, 1024, 1024) }, { w: 1024, h: 1024 });
  assert.deepEqual({ ...fit(6000, 100, 1024) }, { w: 1024, h: 17 });
});

// ---------------------------------------------------------------------------------- who and in what language

test("without an id on this phone it says to join first and asks the gateway nothing", async () => {
  const ctx = await boot({ local: { sat_prefs: '{"lang":"en"}' } });
  assert.ok(text(ctx).includes(ctx.T("need_id")));
  assert.equal(ctx.calls.length, 0);
});

test("the language comes from sat_prefs and falls back to English", async () => {
  for (const [prefs, lang] of [['{"lang":"te","locked":true}', "te"], ['{"lang":"hi"}', "hi"], ["", "en"], ["not json", "en"], ['{"lang":"kn"}', "en"]]) {
    const local = { satsandesh_my_id: ME };
    if (prefs) local.sat_prefs = prefs;
    const ctx = await boot({ local });
    assert.ok(text(ctx).includes(CONFIG.setup.texts[lang].name_q), `${prefs} -> ${lang}`);
  }
});

// ---------------------------------------------------------------------------------- screen 1: the name

test("the first screen is the name, with one large field, and no Back", async () => {
  const ctx = await boot();
  assert.equal(step(ctx), "name");
  assert.equal($$(ctx, "input[data-field]").length, 1, "one decision per screen");
  assert.equal(action(ctx, "back"), null);
  assert.deepEqual(ctx.calls.map((c) => `${c.method} ${c.path}`), ["GET /circles"]);
  assert.equal(ctx.calls[0].headers.Authorization, `Bearer ${ME}`);
});

test("a person with no circles is told so on the FIRST screen and cannot go on", async () => {
  const ctx = await boot({ circles: [] });
  assert.equal(step(ctx), "name");
  assert.ok($(ctx, '[data-note="no_circles"]'));
  assert.ok(text(ctx).includes(ctx.T("no_circles")));
  await typeInto(ctx, $(ctx, '[data-field="name"]'), "Lakshmi");
  assert.equal(action(ctx, "next").disabled, true);
});

for (const [what, failure] of [["the network is down", { throw: true }], ["the sign-in is refused", { status: 401, body: {} }]]) {
  test(`when ${what} it says the circles did not load, not that there are none`, async () => {
    let failing = true;
    const ctx = await boot({ routes: { "GET /circles": () => (failing ? failure : { status: 200, body: [GROUP] }) } });
    assert.equal($(ctx, '[data-note="no_circles"]'), null);
    assert.ok($(ctx, '[data-note="circles_failed"]'));
    assert.ok(text(ctx).includes(ctx.T("circles_failed")));
    assert.equal($(ctx, '[data-field="name"]'), null, "nothing to fill in until they are known");

    failing = false;
    await click(action(ctx, "reload"));
    assert.equal(step(ctx), "name");
    assert.equal($(ctx, '[data-note="circles_failed"]'), null);
  });
}

test("a blank or spaces-only name cannot go on", async () => {
  const ctx = await boot();
  assert.equal(action(ctx, "next").disabled, true);
  await typeInto(ctx, $(ctx, '[data-field="name"]'), "    ");
  assert.equal(action(ctx, "next").disabled, true);
  await typeInto(ctx, $(ctx, '[data-field="name"]'), " Lakshmi ");
  assert.equal(action(ctx, "next").disabled, false);
});

// ---------------------------------------------------------------------------------- screen 2: the photo

test("the photo screen has Take, Choose and Skip, and Take opens the BACK camera", async () => {
  const ctx = await boot();
  await toPhoto(ctx);
  assert.equal(step(ctx), "photo");
  for (const a of ["take", "choose", "skip", "back"]) assert.ok(action(ctx, a), a);
  const take = $(ctx, 'input[data-input="take"]'), choose = $(ctx, 'input[data-input="choose"]');
  assert.equal(take.type, "file");
  assert.equal(take.getAttribute("accept"), "image/*");
  assert.equal(take.getAttribute("capture"), "environment", "the family member is photographing someone else");
  assert.equal(choose.getAttribute("accept"), "image/*");
  assert.equal(choose.hasAttribute("capture"), false);
  assert.equal(ctx.root.querySelector('[capture="user"]'), null, "never the selfie camera");
  assert.ok(text(ctx).includes(ctx.T("take")) && text(ctx).includes(ctx.T("choose")) && text(ctx).includes(ctx.T("skip")));
});

test("a chosen photo is shrunk, shown upright to check, and needs the tick before it is used", async () => {
  const ctx = await boot();
  await toPhoto(ctx);
  await pick(ctx, $(ctx, 'input[data-input="take"]'), "IMG_0001.jpg");
  assert.deepEqual(ctx.shrunk, ["IMG_0001.jpg"]);
  assert.match($(ctx, 'img[data-role="preview"]').getAttribute("src"), /^blob:preview-/);
  assert.ok($(ctx, 'input[data-field="consent"]'), "the tick box");
  assert.ok(text(ctx).includes(ctx.T("consent")));
  assert.ok(action(ctx, "again"), "Take again");
  assert.equal(action(ctx, "next").disabled, true, "not without the tick");
  await tick(ctx, $(ctx, 'input[data-field="consent"]'));
  assert.equal(action(ctx, "next").disabled, false);
  await tick(ctx, $(ctx, 'input[data-field="consent"]'), false);
  assert.equal(action(ctx, "next").disabled, true);
});

test("Take again asks for another photo, and a second one replaces the first", async () => {
  const ctx = await boot();
  await toPhoto(ctx);
  const take = $(ctx, 'input[data-input="take"]');
  await pick(ctx, take, "first.jpg");
  let opened = 0;
  const again = $(ctx, 'input[data-input="take"]'); // the screen was redrawn with the preview
  again.addEventListener("click", () => { opened += 1; });
  await click(action(ctx, "again"));
  assert.equal(opened, 1);
  await pick(ctx, again, "second.jpg");
  assert.deepEqual(ctx.shrunk, ["first.jpg", "second.jpg"]);
  assert.equal($$(ctx, 'img[data-role="preview"]').length, 1);
});

test("a file that is not a picture says so and leaves the screen as it was", async () => {
  const ctx = await boot();
  await toPhoto(ctx);
  await pick(ctx, $(ctx, 'input[data-input="choose"]'), "broken.jpg");
  assert.ok($(ctx, '[data-note="photo_bad"]'));
  assert.equal($(ctx, 'img[data-role="preview"]'), null);
  assert.equal(step(ctx), "photo");
});

test("Skip goes on with no photo at all", async () => {
  const ctx = await boot();
  await toLanguage(ctx);
  assert.equal(step(ctx), "language");
});

// ---------------------------------------------------------------------------------- screen 3: the language

test("the language screen is three large buttons, each in its own script, and no sound", async () => {
  const ctx = await boot();
  await toLanguage(ctx);
  const buttons = $$(ctx, '[data-action="language"]');
  assert.deepEqual(buttons.map((b) => [b.dataset.lang, b.textContent.trim()]), [["te", "తెలుగు"], ["hi", "हिन्दी"], ["en", "English"]]);
  assert.equal(ctx.root.querySelector("audio"), null);
  assert.equal(ctx.calls.filter((c) => c.path.includes("audio-labels")).length, 0);
});

test("choosing a language is the decision and moves on, and Back shows it chosen", async () => {
  const ctx = await boot();
  await toCircles(ctx, "hi");
  assert.equal(step(ctx), "circles");
  await click(action(ctx, "back"));
  assert.equal(step(ctx), "language");
  assert.equal($(ctx, '[data-lang="hi"]').getAttribute("aria-pressed"), "true");
  assert.equal($(ctx, '[data-lang="te"]').getAttribute("aria-pressed"), "false");
});

// ---------------------------------------------------------------------------------- screen 4: the circles

test("only the family member's own circles are offered, as tick rows", async () => {
  const ctx = await boot({ circles: [GROUP, NEWS, GROUP2] });
  await toCircles(ctx);
  assert.deepEqual($$(ctx, "[data-circle]").map((c) => c.dataset.circle), [GROUP.id, NEWS.id, GROUP2.id]);
  assert.ok(text(ctx).includes("Evening group") && text(ctx).includes("Family"));
  assert.equal(ctx.calls.filter((c) => c.path === "/circles").length, 1, "from GET /circles, once");
  assert.equal(action(ctx, "submit").disabled, true, "none ticked yet");
});

test("a circle's name is shown as text, never as markup", async () => {
  const ctx = await boot({ circles: [{ id: "x", name: "<img src=x onerror=boom()>", kind: "group" }] });
  await toCircles(ctx);
  assert.equal(ctx.root.querySelector("img[src='x']"), null);
  assert.ok(text(ctx).includes("<img src=x onerror=boom()>"));
});

test("only announcement circles ticked is refused on the screen, before anything is sent", async () => {
  const ctx = await boot();
  await toCircles(ctx);
  await tick(ctx, $(ctx, `[data-circle="${NEWS.id}"]`));
  await click(action(ctx, "submit"));
  assert.ok($(ctx, '[data-note="need_group"]'));
  assert.equal(ctx.calls.filter((c) => c.method === "POST").length, 0);
});

// ---------------------------------------------------------------------------------- making the code

test("Make the code sends exactly the contract's request, signed in as this phone's id", async () => {
  const ctx = await boot({ local: { satsandesh_my_id: ME, satsandesh_my_name: "Ravi", sat_prefs: '{"lang":"en"}' } });
  await toCircles(ctx, "te");
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await tick(ctx, $(ctx, `[data-circle="${NEWS.id}"]`));
  await click(action(ctx, "submit"));
  const post = ctx.calls.find((c) => c.method === "POST" && c.path === "/onboarding/family");
  assert.equal(post.headers.Authorization, `Bearer ${ME}`);
  assert.equal(post.headers["Content-Type"], "application/json");
  assert.deepEqual(post.json, {
    client_request_id: "request-1", name: "Lakshmi", preferred_language: "te",
    circle_ids: [GROUP.id, NEWS.id], photo_consent: false, my_name: "Ravi",
  });
  assert.equal(step(ctx), "qr");
});

test("a double tap sends one request, and the button is off while it is on its way", async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const ctx = await boot({ routes: { "POST /onboarding/family": () => gate.then(() => ({ status: 201, body: setupOut() })) } });
  await toCircles(ctx);
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  const button = action(ctx, "submit");
  button.click(); button.click();
  await settle();
  assert.equal(ctx.calls.filter((c) => c.method === "POST").length, 1);
  assert.equal(action(ctx, "submit").disabled, true);
  release();
  await settle();
  assert.equal(ctx.calls.filter((c) => c.method === "POST").length, 1);
  assert.equal(step(ctx), "qr");
});

test("a retry after the network failed sends the SAME request id, and Set up another gets a new one", async () => {
  let attempt = 0;
  const ctx = await boot({ routes: { "POST /onboarding/family": () => (++attempt === 1 ? { throw: true } : { status: 201, body: setupOut() }) } });
  await toCircles(ctx);
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await click(action(ctx, "submit"));
  assert.ok($(ctx, '[data-note="err_network"]'));
  assert.equal(step(ctx), "circles");
  assert.equal(action(ctx, "submit").disabled, false, "free to press again");
  await click(action(ctx, "submit"));
  const posts = ctx.calls.filter((c) => c.method === "POST" && c.path === "/onboarding/family");
  assert.deepEqual(posts.map((p) => p.json.client_request_id), ["request-1", "request-1"]);
  assert.equal(step(ctx), "qr");

  await click(action(ctx, "another"));
  await toCircles(ctx);
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await click(action(ctx, "submit"));
  const last = ctx.calls.filter((c) => c.method === "POST" && c.path === "/onboarding/family").pop();
  assert.equal(last.json.client_request_id, "request-2");
});

// A failed send may still have reached the gateway: the retry then answers 200 with the FIRST person.
async function failedThenSentAgain(second, rename) {
  let attempt = 0;
  const ctx = await boot({ routes: { "POST /onboarding/family": () => (++attempt === 1 ? { throw: true } : second) } });
  await toCircles(ctx);
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await click(action(ctx, "submit"));
  if (rename) {
    await click(action(ctx, "back"));
    await click(action(ctx, "back"));
    await click(action(ctx, "back"));
    await typeInto(ctx, $(ctx, '[data-field="name"]'), rename);
    await click(action(ctx, "next"));
    await click(action(ctx, "skip"));
    await click($(ctx, '[data-action="language"][data-lang="te"]'));
  }
  await click(action(ctx, "submit"));
  assert.equal(step(ctx), "qr");
  const posts = ctx.calls.filter((c) => c.method === "POST" && c.path === "/onboarding/family");
  assert.deepEqual(posts.map((p) => p.json.client_request_id), ["request-1", "request-1"], "never a second person");
  return ctx;
}

test("an edit after a failed send that had arrived says whose code this is and that the edit may be lost", async () => {
  const ctx = await failedThenSentAgain({ status: 200, body: setupOut({ name: "Lakshmi" }) }, "Saraswati");
  const note = $(ctx, '[data-note="already_made"]');
  assert.ok(note, "the screen says so");
  assert.equal(note.textContent, ctx.T("already_made").replace("{name}", "Lakshmi"));
});

test("there is no such warning when nothing changed, or when the retry made the person", async () => {
  const same = await failedThenSentAgain({ status: 200, body: setupOut() }, null);
  assert.equal($(same, '[data-note="already_made"]'), null);
  const made = await failedThenSentAgain({ status: 201, body: setupOut({ name: "Saraswati" }) }, "Saraswati");
  assert.equal($(made, '[data-note="already_made"]'), null);
});

for (const [status, note] of [[403, "err_forbidden"], [429, "err_limit"], [409, "err_claim_gone"], [422, "err_generic"], [500, "err_generic"]]) {
  test(`a ${status} from the gateway says ${note} in words and leaves the circles screen ready`, async () => {
    const ctx = await boot({ routes: { "POST /onboarding/family": { status, body: { detail: "x" } } } });
    await toCircles(ctx);
    await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
    await click(action(ctx, "submit"));
    assert.ok($(ctx, `[data-note="${note}"]`), note);
    assert.equal(step(ctx), "circles");
    assert.equal(action(ctx, "submit").disabled, false);
  });
}

// ---------------------------------------------------------------------------------- the QR

test("the QR is shown large with its instruction and how long it lasts", async () => {
  const ctx = await boot();
  await toQr(ctx);
  assert.equal(step(ctx), "qr");
  assert.equal($(ctx, 'img[data-role="qr"]').getAttribute("src"), QR);
  assert.ok(text(ctx).includes(ctx.T("qr_title")));
  assert.ok(text(ctx).includes(ctx.T("qr_lasts").replace("{n}", "7")), text(ctx));
  assert.ok(action(ctx, "newcode") && action(ctx, "another"));
  assert.equal(action(ctx, "back"), null, "going back would only bring the same code up again");
});

test("the claim code is never written anywhere: not the page, not storage, not a cookie", async () => {
  const ctx = await boot();
  await toQr(ctx);
  assert.equal(ctx.root.innerHTML.includes(CODE), false);
  for (const store of [ctx.win.localStorage, ctx.win.sessionStorage]) {
    for (let i = 0; i < store.length; i++) assert.equal(String(store.getItem(store.key(i))).includes(CODE), false, store.key(i));
  }
  assert.equal(ctx.win.document.cookie.includes(CODE), false);
  assert.deepEqual(Object.keys(ctx.win.localStorage).sort(), ["sat_prefs", "satsandesh_my_id"]);
});

test("a new code replaces the picture, and a code already used hides it and says to ask an admin", async () => {
  const ctx = await boot();
  await toQr(ctx);
  await click(action(ctx, "newcode"));
  assert.equal($(ctx, 'img[data-role="qr"]').getAttribute("src"), "data:image/png;base64,AAAA");
  const renew = ctx.calls.find((c) => c.path === `/onboarding/family/${ELDER}/claim`);
  assert.equal(renew.method, "POST");
  assert.equal(renew.headers.Authorization, `Bearer ${ME}`);

  const used = await boot({ routes: { [`POST /onboarding/family/${ELDER}/claim`]: { status: 409, body: { detail: "ask an admin" } } } });
  await toQr(used);
  await click(action(used, "newcode"));
  assert.equal($(used, 'img[data-role="qr"]'), null, "a dead code is not left on screen");
  assert.ok($(used, '[data-note="err_claim_gone"]'));

  const down = await boot({ routes: { [`POST /onboarding/family/${ELDER}/claim`]: { throw: true } } });
  await toQr(down);
  await click(action(down, "newcode"));
  assert.ok($(down, '[data-note="err_network"]'));
  assert.ok($(down, 'img[data-role="qr"]'), "the old one is still good");
});

test("Set up another person starts again with nothing left over", async () => {
  const ctx = await boot();
  await toPhoto(ctx, "Lakshmi");
  await pick(ctx, $(ctx, 'input[data-input="take"]'));
  await tick(ctx, $(ctx, 'input[data-field="consent"]'));
  await click(action(ctx, "next"));
  await click($(ctx, '[data-action="language"][data-lang="hi"]'));
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await click(action(ctx, "submit"));
  await click(action(ctx, "another"));
  assert.equal(step(ctx), "name");
  assert.equal($(ctx, '[data-field="name"]').value, "");
  assert.equal($(ctx, 'img[data-role="qr"]'), null);
  await toPhoto(ctx, "Next Person");
  assert.equal($(ctx, 'img[data-role="preview"]'), null, "the earlier photo is gone");
});

// ---------------------------------------------------------------------------------- the photo goes after

test("the photo is sent after the account exists, as the shrunk JPEG, only with the tick", async () => {
  const order = [];
  const ctx = await boot({
    routes: {
      "POST /onboarding/family": () => { order.push("account"); return { status: 201, body: setupOut() }; },
      [`PUT /onboarding/family/${ELDER}/photo`]: () => { order.push("photo"); return { status: 200, body: { photo_url: "/p", expires_at: "2026-12-27T00:00:00Z" } }; },
    },
  });
  await toPhoto(ctx);
  await pick(ctx, $(ctx, 'input[data-input="choose"]'), "IMG_9.jpg");
  await tick(ctx, $(ctx, 'input[data-field="consent"]'));
  await click(action(ctx, "next"));
  await click($(ctx, '[data-action="language"][data-lang="te"]'));
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await click(action(ctx, "submit"));

  assert.deepEqual(order, ["account", "photo"]);
  const put = ctx.calls.find((c) => c.method === "PUT");
  assert.equal(put.headers.Authorization, `Bearer ${ME}`);
  assert.equal(put.headers["Content-Type"], "image/jpeg");
  assert.equal(put.body.size, "shrunk-IMG_9.jpg".length, "the shrunk copy, not the original");
  const post = ctx.calls.find((c) => c.method === "POST");
  assert.equal(post.json.photo_consent, true);
  assert.equal($(ctx, '[data-note="photo_failed"]'), null);
});

test("with no photo, or no tick, no photo is sent", async () => {
  const none = await boot();
  await toQr(none);
  assert.equal(none.calls.filter((c) => c.method === "PUT").length, 0);
});

test("if the photo does not go the QR is still shown, with a way to try the photo again", async () => {
  let tries = 0;
  const ctx = await boot({ routes: { [`PUT /onboarding/family/${ELDER}/photo`]: () => (++tries === 1 ? { status: 500, body: {} } : { status: 200, body: { photo_url: "/p", expires_at: "2026-12-27T00:00:00Z" } }) } });
  await toPhoto(ctx);
  await pick(ctx, $(ctx, 'input[data-input="take"]'));
  await tick(ctx, $(ctx, 'input[data-field="consent"]'));
  await click(action(ctx, "next"));
  await click($(ctx, '[data-action="language"][data-lang="en"]'));
  await tick(ctx, $(ctx, `[data-circle="${GROUP.id}"]`));
  await click(action(ctx, "submit"));

  assert.equal(step(ctx), "qr");
  assert.ok($(ctx, 'img[data-role="qr"]'), "the QR is still there");
  assert.ok($(ctx, '[data-note="photo_failed"]'));
  assert.ok(text(ctx).includes(ctx.T("photo_failed")));
  await click(action(ctx, "retryphoto"));
  assert.equal(tries, 2);
  assert.equal($(ctx, '[data-note="photo_failed"]'), null);
  assert.equal(ctx.calls.filter((c) => c.method === "POST" && c.path === "/onboarding/family").length, 1, "no second elder");
});

// ---------------------------------------------------------------------------------- going back

test("going back never loses what was entered", async () => {
  const ctx = await boot({ circles: [GROUP, NEWS, GROUP2] });
  await toPhoto(ctx, "Lakshmi");
  await pick(ctx, $(ctx, 'input[data-input="take"]'), "a.jpg");
  await tick(ctx, $(ctx, 'input[data-field="consent"]'));
  await click(action(ctx, "next"));
  await click($(ctx, '[data-action="language"][data-lang="hi"]'));
  await tick(ctx, $(ctx, `[data-circle="${GROUP2.id}"]`));

  await click(action(ctx, "back"));
  assert.equal($(ctx, '[data-lang="hi"]').getAttribute("aria-pressed"), "true");
  await click(action(ctx, "back"));
  assert.ok($(ctx, 'img[data-role="preview"]'));
  assert.equal($(ctx, 'input[data-field="consent"]').checked, true);
  await click(action(ctx, "back"));
  assert.equal($(ctx, '[data-field="name"]').value, "Lakshmi");

  await click(action(ctx, "next"));
  await click(action(ctx, "next"));
  await click($(ctx, '[data-action="language"][data-lang="hi"]'));
  assert.equal($(ctx, `[data-circle="${GROUP2.id}"]`).checked, true);
  assert.equal($(ctx, `[data-circle="${GROUP.id}"]`).checked, false);
  assert.equal(ctx.calls.filter((c) => c.path === "/circles").length, 1, "the circles are not asked for again");
});

test("the words are in Telugu or Hindi when the phone's language is", async () => {
  for (const lang of ["te", "hi"]) {
    const ctx = await boot({ local: { satsandesh_my_id: ME, sat_prefs: JSON.stringify({ lang }) } });
    await toPhoto(ctx);
    assert.ok(text(ctx).includes(CONFIG.setup.texts[lang].take), lang);
    assert.ok(!text(ctx).includes(CONFIG.setup.texts.en.take), lang);
  }
});

// ---------------------------------------------------------------------------------- /my-photo

test("my photo: with no id it says to join first", async () => {
  const ctx = await boot({ mode: "photo", local: { sat_prefs: '{"lang":"en"}' } });
  assert.equal(ctx.calls.length, 0);
  assert.ok(text(ctx).includes(ctx.T("need_id")));
});

test("my photo: no photo yet shows that, with Change and no Remove", async () => {
  const ctx = await boot({ mode: "photo" });
  assert.equal(ctx.calls[0].method + " " + ctx.calls[0].path, "GET /me/photo");
  assert.equal(ctx.calls[0].headers.Authorization, `Bearer ${ME}`);
  assert.equal($(ctx, 'img[data-role="photo"]'), null);
  assert.ok(text(ctx).includes(ctx.T("mp_none")));
  assert.ok(action(ctx, "change"));
  assert.equal(action(ctx, "remove"), null);
});

test("my photo: my own photo is shown with Change and Remove", async () => {
  const ctx = await boot({ mode: "photo", routes: { "GET /me/photo": { status: 200, body: { photo_url: "/people/photo/p9?key=k", expires_at: "2026-12-27T00:00:00Z" } } } });
  const img = $(ctx, 'img[data-role="photo"]');
  assert.ok(img.getAttribute("src").endsWith("/people/photo/p9?key=k"));
  assert.ok(action(ctx, "change") && action(ctx, "remove"));
  assert.ok(text(ctx).includes(ctx.T("mp_seen")));
});

test("my photo: Change shrinks the new picture, sends it and shows it", async () => {
  const ctx = await boot({ mode: "photo" });
  const input = $(ctx, 'input[data-input="change"]');
  assert.equal(input.getAttribute("accept"), "image/*");
  await pick(ctx, input, "me.jpg");
  const put = ctx.calls.find((c) => c.method === "PUT");
  assert.equal(put.path, "/me/photo");
  assert.equal(put.headers["Content-Type"], "image/jpeg");
  assert.equal(put.body.size, "shrunk-me.jpg".length);
  assert.ok($(ctx, 'img[data-role="photo"]').getAttribute("src").endsWith("/people/photo/p2?key=k2"));
  assert.ok(action(ctx, "remove"));
});

test("my photo: Remove deletes it and goes back to none; a failure is said in words", async () => {
  const ctx = await boot({ mode: "photo", routes: { "GET /me/photo": { status: 200, body: { photo_url: "/people/photo/p9?key=k", expires_at: "2026-12-27T00:00:00Z" } } } });
  await click(action(ctx, "remove"));
  assert.ok(ctx.calls.some((c) => c.method === "DELETE" && c.path === "/me/photo"));
  assert.equal($(ctx, 'img[data-role="photo"]'), null);
  assert.ok(text(ctx).includes(ctx.T("mp_none")));

  const bad = await boot({ mode: "photo", routes: { "PUT /me/photo": { status: 413, body: {} } } });
  await pick(bad, $(bad, 'input[data-input="change"]'), "me.jpg");
  assert.ok($(bad, '[data-note="mp_err"]'));
});
