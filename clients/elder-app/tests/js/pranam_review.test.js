// The real assets/pranam_review.js in a jsdom page, against a fake gateway, a fake <audio> and a
// clock the test moves. Run by tests/test_pranam_review.py. No network, no real sound.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const ASSET = path.join(__dirname, "..", "..", "assets", "pranam_review.js");
const SOURCE = fs.readFileSync(ASSET, "utf8");
const TEXTS = JSON.parse(fs.readFileSync(process.env.PRANAM_TEXTS, "utf8"));
const EN = TEXTS.en;
const TOKEN = "moderator-token-example";
const WAITING = /^\/pranams\/review\?state=waiting$/;
const SHOWN = /^\/pranams\/review\?state=shown$/;

const settle = async () => {
  for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r));
};

function item(id, extra = {}) {
  return {
    id, state: "waiting", display_name: "Name " + id, seconds: 4,
    sent_at: "2026-12-28T07:00:00Z", shown_at: null, words: null, is_mine: false,
    transcript: "heard " + id, transcript_language: "te", english: "english " + id,
    advice: { label: "A_DEVOTIONAL", action: "ALLOW", confidence: 0.9 },
    announcement: {
      message_id: "m1", text: "Gita Jayanti is on Sunday", language: "en",
      published_at: "2026-12-28T06:00:00Z",
    },
    ...extra,
  };
}

async function world(options = {}) {
  const dom = new JSDOM("<!doctype html><html><head></head><body></body></html>", {
    url: "https://elder.example/pranam-review",
    runScripts: "outside-only",
  });
  const w = dom.window;
  const t = {
    w, calls: [], log: [], next: [], scrolls: [],
    lists: { waiting: options.waiting || [item("a"), item("b")], shown: options.shown || [] },
  };
  for (const [k, v] of Object.entries(options.local || {})) w.localStorage.setItem(k, v);
  if (options.token !== null) w.sessionStorage.setItem("satsang_admin_token", TOKEN);

  let now = 1000000, seq = 0;
  const timers = new Map();
  w.Date.now = () => now;
  w.setInterval = (fn, ms) => (timers.set(++seq, { fn, at: now + ms, every: ms }), seq);
  w.clearInterval = (id) => timers.delete(id);
  t.advance = async (ms) => {
    const end = now + ms;
    for (;;) {
      let due = null;
      for (const [id, timer] of timers) {
        if (timer.at <= end && (!due || timer.at < due[1].at)) due = [id, timer];
      }
      if (!due) break;
      now = due[1].at;
      due[1].at += due[1].every;
      due[1].fn();
      await settle();
    }
    now = end;
    await settle();
  };

  let visible = "visible";
  Object.defineProperty(w.document, "visibilityState", { get: () => visible, configurable: true });
  t.setVisible = async (yes) => {
    visible = yes ? "visible" : "hidden";
    w.document.dispatchEvent(new w.Event("visibilitychange"));
    await settle();
  };
  w.Audio = class {
    constructor() {
      this.src = "";
      this.paused = true;
      t.player = this;
    }
    play() {
      this.paused = false;
      t.log.push("play:" + this.src);
      return Promise.resolve();
    }
    pause() {
      if (!this.paused) t.log.push("pause:" + this.src);
      this.paused = true;
    }
  };
  let urls = 0;
  w.URL.createObjectURL = () => "blob:" + ++urls;
  w.URL.revokeObjectURL = () => {};
  w.scrollBy = (x, y) => t.scrolls.push(y);

  const reply = (status, body) => ({
    ok: status >= 200 && status < 300,
    status,
    json: async () => JSON.parse(JSON.stringify(body)),
    blob: async () => new w.Blob(["sound"]),
  });
  w.fetch = async (url, opts = {}) => {
    const u = new URL(url);
    const method = opts.method || "GET";
    const route = u.pathname + u.search;
    t.calls.push({
      method, route, headers: opts.headers || {},
      body: typeof opts.body === "string" ? JSON.parse(opts.body) : opts.body,
    });
    const i = t.next.findIndex((n) => n.method === method && n.route.test(route));
    if (i >= 0) {
      const [n] = t.next.splice(i, 1);
      if (n.throws) throw new Error("network down");
      return reply(n.status, n.body || {});
    }
    if (method === "GET" && u.pathname === "/pranams/review") {
      return reply(200, { items: t.lists[u.searchParams.get("state")] });
    }
    const m = u.pathname.match(/^\/pranams\/([^/]+)\/(approve|decline|remove)$/);
    if (method === "POST" && m) {
      for (const k of ["waiting", "shown"]) t.lists[k] = t.lists[k].filter((p) => p.id !== m[1]);
      return reply(200, {});
    }
    return reply(method === "GET" ? 200 : 404, {});
  };

  w.document.body.innerHTML = '<main id="pranam-review"></main>';
  t.host = w.document.getElementById("pranam-review");
  t.host.dataset.gateway = "http://gw";
  t.host.dataset.texts = JSON.stringify(TEXTS);
  w.eval(SOURCE);
  w.pranamReview.mount();
  await settle();

  t.card = (id = "a") => t.host.querySelector(`[data-card="${id}"]`);
  t.ids = () => [...t.host.querySelectorAll("[data-card]")].map((n) => n.dataset.card);
  t.shown = (el) => !!el && !el.closest("[hidden]");
  t.button = (act, scope) => (scope || t.card()).querySelector(`[data-act="${act}"]`);
  t.text = (scope) => {
    const copy = (scope || t.host).cloneNode(true);
    copy.querySelectorAll("[hidden]").forEach((n) => n.remove());
    return copy.textContent.replace(/\s+/g, " ").trim();
  };
  t.click = async (act, scope) => {
    const el = t.button(act, scope);
    assert.ok(t.shown(el) && !el.disabled, `"${act}" cannot be pressed`);
    el.click();
    await settle();
  };
  t.ended = async () => {
    t.player.paused = true;
    t.player.onended();
    await settle();
  };
  t.hear = async (id = "a") => {
    await t.click("play", t.card(id));
    await t.ended();
  };
  t.posts = () => t.calls.filter((c) => c.method === "POST");
  t.gets = (re) => t.calls.filter((c) => c.method === "GET" && re.test(c.route));
  return t;
}

// --- on the wall --------------------------------------------------------------------------------

const onWall = item("s", { state: "shown", words: { text: "Jai", language: "te", translated: false } });

test("the second tab lists what is on the wall, to be taken down with a reason", async () => {
  const t = await world({ shown: [onWall] });
  await t.click("tab_shown", t.host);
  assert.equal(t.gets(SHOWN).length, 1);
  assert.deepEqual(t.ids(), ["s"]);
  assert.ok(t.text(t.card("s")).includes("Jai"));
  assert.ok(!t.shown(t.button("voice_only", t.card("s"))));
  await t.click("take_down", t.card("s"));
  t.card("s").querySelector('[data-reason="hurtful"]').click();
  await settle();
  assert.equal(t.posts()[0].route, "/pranams/s/remove");
  assert.deepEqual(t.posts()[0].body, { reason: "hurtful" });
  assert.ok(t.text().includes(EN.done_remove));
});

// --- when somebody else was quicker -------------------------------------------------------------

for (const [state, key] of [["shown", "gone_shown"], ["declined", "gone_declined"],
  ["withdrawn", "gone_withdrawn"]]) {
  test(`someone else was quicker (${state}): said on the card, the rest stays`, async () => {
    const t = await world();
    await t.hear();
    t.lists.waiting = [item("b")];
    t.next.push({ method: "POST", route: /approve/, status: 409,
      body: { detail: "this pranam is " + state } });
    await t.click("voice_only");
    assert.ok(t.text(t.card("a")).includes(EN[key]));
    assert.ok(!t.shown(t.button("voice_only")) && !t.shown(t.button("decline")));
    assert.ok(t.card("b"));
    await t.advance(15000);
    assert.ok(t.card("a"), "stays until read");
    await t.click("ok");
    assert.equal(t.card("a"), null);
  });
}

test("a decision that did not arrive is said and can be tried again", async () => {
  const t = await world();
  await t.hear();
  t.next.push({ method: "POST", route: /approve/, throws: true });
  await t.click("voice_only");
  assert.ok(t.text(t.card("a")).includes(EN.not_saved));
  await t.click("voice_only");
  assert.equal(t.card("a"), null);
});

test("a recording its sender took back says so", async () => {
  const t = await world();
  t.next.push({ method: "GET", route: /audio/, status: 404 });
  await t.click("play");
  assert.ok(t.text(t.card("a")).includes(EN.gone_withdrawn));
});

// --- playing and refreshing ---------------------------------------------------------------------

test("audio is fetched with the token only when tapped, and one plays at a time", async () => {
  const t = await world();
  assert.equal(t.gets(/audio/).length, 0);
  await t.click("play", t.card("a"));
  assert.equal(t.gets(/^\/pranams\/review\/a\/audio$/).length, 1);
  await t.click("play", t.card("b"));
  assert.ok(t.log.includes("pause:blob:1"));
  assert.equal(t.button("play", t.card("a")).textContent, EN.play);
  assert.equal(t.button("play", t.card("b")).textContent, EN.stop);
});

test("refreshing every 15 s keeps what is playing and adds new ones at the bottom", async () => {
  const t = await world();
  await t.click("play", t.card("b"));
  const card = t.card("b");
  t.lists.waiting = [item("a"), item("b"), item("c")];
  await t.advance(15000);
  assert.equal(t.card("b"), card);
  assert.deepEqual(t.ids(), ["a", "b", "c"]);
  assert.equal(t.button("play", card).textContent, EN.stop);
  assert.ok(!t.log.some((l) => l.startsWith("pause")));
});

test("the one being heard does not move when one above it goes", async () => {
  const t = await world();
  await t.click("play", t.card("b"));
  const tops = [500, 300];
  t.card("b").getBoundingClientRect = () => ({ top: tops.length ? tops.shift() : 300 });
  t.lists.waiting = [item("b")];
  await t.advance(15000);
  assert.deepEqual(t.ids(), ["b"]);
  assert.deepEqual(t.scrolls, [-200], "the page scrolls by as much as it moved");
});

test("the one being heard stays when somebody else decides it, and says so", async () => {
  const t = await world();
  await t.click("play", t.card("a"));
  t.lists.waiting = [item("b")];
  await t.advance(15000);
  assert.deepEqual(t.ids(), ["a", "b"]);
  assert.ok(t.text(t.card("a")).includes(EN.gone_other));
  assert.ok(!t.log.some((l) => l.startsWith("pause")), "it goes on playing");
});

test("an open reason list is not closed by a refresh", async () => {
  const t = await world();
  await t.click("decline");
  await t.advance(15000);
  assert.ok(t.card("a").querySelector('[data-reason="unclear"]'));
  assert.ok(!t.shown(t.button("decline")));
});

test("nothing is fetched while the page is hidden, and at once when it is back", async () => {
  const t = await world();
  await t.setVisible(false);
  const calls = t.calls.length;
  await t.advance(60000);
  assert.equal(t.calls.length, calls);
  await t.setVisible(true);
  assert.ok(t.calls.length > calls);
});

test("a failed refresh keeps the list and says it may be old", async () => {
  const t = await world();
  t.next.push({ method: "GET", route: WAITING, throws: true });
  await t.advance(15000);
  assert.deepEqual(t.ids(), ["a", "b"]);
  assert.ok(t.text().includes(EN.stale));
  await t.advance(15000);
  assert.ok(!t.text().includes(EN.stale));
});

test("leaving the page stops the sound and the refreshing", async () => {
  const t = await world();
  await t.click("play");
  t.w.pranamReview.leave();
  assert.ok(t.log.includes("pause:blob:1"));
  const calls = t.calls.length;
  await t.advance(60000);
  assert.equal(t.calls.length, calls);
});

test("the words follow the chosen language, which is remembered like the admin page's", async () => {
  const t = await world({ local: { sat_prefs: JSON.stringify({ lang: "hi" }) } });
  assert.ok(t.text().includes(TEXTS.hi.title));
  t.host.querySelector('[data-lang="te"]').click();
  await settle();
  assert.equal(t.w.localStorage.getItem("satsang_admin_lang"), "te");
  assert.ok(t.text().includes(TEXTS.te.title) && t.text().includes(TEXTS.te.heard_label));
  assert.ok(t.card("a"), "the list is still there");
});

// --- signing in ---------------------------------------------------------------------------------

test("without a token it asks to sign in and asks the gateway nothing", async () => {
  const t = await world({ token: null });
  assert.ok(t.text().includes(EN.sign_in_body));
  assert.equal(t.calls.length, 0);
});

test("signing in keeps the token where /satsang-admin keeps it, and nowhere else", async () => {
  const t = await world({ token: null });
  const field = t.host.querySelector("#pranam-token");
  assert.equal(field.type, "password");
  field.value = "  " + TOKEN + "  ";
  await t.click("sign_in", t.host);
  assert.equal(t.w.sessionStorage.getItem("satsang_admin_token"), TOKEN);
  assert.equal(t.w.localStorage.length, 0);
  assert.ok(!t.w.document.documentElement.innerHTML.includes(TOKEN));
  assert.equal(field.value, "");
  assert.ok(t.card("a"));
});

test("a sign-in made on /satsang-admin serves here, and only as the header", async () => {
  const t = await world();
  await t.hear();
  await t.click("voice_only");
  assert.ok(t.calls.length >= 3);
  for (const call of t.calls) {
    assert.equal(call.headers.Authorization, "Bearer " + TOKEN);
    assert.ok(!call.route.includes(TOKEN) && !JSON.stringify(call.body || "").includes(TOKEN));
  }
});

test("a refused token is forgotten and said", async () => {
  const t = await world();
  t.next.push({ method: "GET", route: WAITING, status: 401 });
  await t.advance(15000);
  assert.equal(t.w.sessionStorage.getItem("satsang_admin_token"), null);
  assert.ok(t.text().includes(EN.bad_token));
  assert.ok(t.host.querySelector("#pranam-token"));
  assert.equal(t.ids().length, 0);
});

test("a sign-in that is not a moderator's is told so", async () => {
  const t = await world();
  t.next.push({ method: "GET", route: WAITING, status: 403 });
  await t.advance(15000);
  assert.ok(t.text().includes(EN.forbidden));
  assert.equal(t.ids().length, 0);
  assert.ok(t.shown(t.button("sign_out", t.host)));
});

test("signing out forgets the token and the list", async () => {
  const t = await world();
  await t.click("sign_out", t.host);
  assert.equal(t.w.sessionStorage.getItem("satsang_admin_token"), null);
  assert.equal(t.ids().length, 0);
  assert.ok(!t.text().includes("heard a"));
});

// --- the waiting list ---------------------------------------------------------------------------

test("the waiting ones are listed in the gateway's order, oldest first", async () => {
  const t = await world({ waiting: [item("old"), item("mid"), item("new")] });
  assert.deepEqual(t.ids(), ["old", "mid", "new"]);
});

test("each says what it answers, who, what was heard, the English and the advice", async () => {
  const t = await world();
  const words = t.text(t.card("a"));
  for (const part of ["Gita Jayanti is on Sunday", "Name a", EN.heard_label, "heard a",
    "english a", EN.advice_fine]) {
    assert.ok(words.includes(part), part);
  }
});

for (const [action, key] of [["ALLOW", "advice_fine"], ["NUDGE", "advice_careful"],
  ["HOLD", "advice_careful"], ["BLOCK", "advice_careful"], [null, "advice_none"]]) {
  test(`advice ${action} reads as ${key}`, async () => {
    const advice = action && { label: "X", action, confidence: 0.5 };
    const t = await world({ waiting: [item("a", { advice })] });
    assert.ok(t.text(t.card("a")).includes(EN[key]));
  });
}

test("with no transcript it says so and words cannot be approved", async () => {
  const t = await world({
    waiting: [item("a", { transcript: null, english: null, advice: null })],
  });
  assert.ok(t.text(t.card("a")).includes(EN.no_transcript));
  await t.hear();
  assert.equal(t.button("voice_words").disabled, true);
  assert.equal(t.button("voice_only").disabled, false);
  assert.ok(t.text(t.card("a")).includes(EN.no_words));
});

// --- hearing it first (D2) ----------------------------------------------------------------------

test("neither approve button works until the recording has played to the end", async () => {
  const t = await world();
  const off = () => [t.button("voice_only").disabled, t.button("voice_words").disabled];
  assert.deepEqual(off(), [true, true]);
  await t.click("play");
  assert.deepEqual(off(), [true, true], "playing is not heard");
  await t.click("play"); // stopped half way
  assert.deepEqual(off(), [true, true]);
  t.button("voice_only").click();
  await settle();
  assert.deepEqual(t.posts(), []);
  await t.click("play");
  await t.ended();
  assert.deepEqual(off(), [false, false]);
});

test("hearing one does not open another", async () => {
  const t = await world();
  await t.hear("a");
  assert.equal(t.button("voice_only", t.card("b")).disabled, true);
});

test("the end of one that was left for another does not count", async () => {
  const t = await world();
  await t.click("play", t.card("a"));
  const endOfA = t.player.onended;
  await t.click("play", t.card("b"));
  endOfA();
  await settle();
  assert.equal(t.button("voice_only", t.card("a")).disabled, true);
});

test("neither approve button is chosen beforehand", async () => {
  const t = await world();
  const one = t.button("voice_only");
  const two = t.button("voice_words");
  assert.equal(one.className, two.className);
  assert.equal(one.textContent, EN.voice_only);
  assert.equal(two.textContent, EN.voice_words);
});

for (const [act, show] of [["voice_only", false], ["voice_words", true]]) {
  test(`"${act}" approves with show_words ${show}`, async () => {
    const t = await world();
    await t.hear();
    await t.click(act);
    assert.equal(t.posts()[0].route, "/pranams/a/approve");
    assert.deepEqual(t.posts()[0].body, { show_words: show });
    assert.deepEqual(t.ids(), ["b"]);
    assert.ok(t.text().includes(EN.done_approve));
  });
}

test("decline asks for a reason from the short list, without hearing it first", async () => {
  const t = await world();
  await t.click("decline");
  assert.deepEqual(t.posts(), []);
  const reasons = [...t.card("a").querySelectorAll('[data-act="reason"]')];
  assert.deepEqual(reasons.map((b) => b.dataset.reason),
    ["unclear", "not_a_pranam", "hurtful", "private_details", "other"]);
  reasons[0].click();
  await settle();
  assert.equal(t.posts()[0].route, "/pranams/a/decline");
  assert.deepEqual(t.posts()[0].body, { reason: "unclear" });
});

test("decline can be backed out of", async () => {
  const t = await world();
  await t.click("decline");
  await t.click("go_back");
  assert.ok(t.shown(t.button("decline")));
  assert.deepEqual(t.posts(), []);
});

// --- answers that arrive late -------------------------------------------------------------------

function holdBack(t, method) {
  const real = t.w.fetch;
  const held = [];
  t.w.fetch = (url, opts) => (opts.method === method
    ? new Promise((resolve) => held.push(() => resolve(real(url, opts))))
    : real(url, opts));
  return async () => {
    t.w.fetch = real;
    held.forEach((answer) => answer());
    await settle();
  };
}

test("a list that arrives after signing out is not kept for the next sign-in", async () => {
  const t = await world();
  const answer = holdBack(t, "GET");
  await t.advance(15000);
  await t.click("sign_out", t.host);
  await answer();
  t.w.fetch = () => new Promise(() => {});
  t.host.querySelector("#pranam-token").value = TOKEN;
  await t.click("sign_in", t.host);
  assert.deepEqual(t.ids(), []);
});

test("someone quicker is still said when a refresh lands before the answer", async () => {
  const t = await world();
  await t.hear();
  t.next.push({ method: "POST", route: /approve/, status: 409,
    body: { detail: "this pranam is declined" } });
  const answer = holdBack(t, "POST");
  await t.click("voice_only");
  t.lists.waiting = [item("b")];
  await t.advance(15000);
  await answer();
  assert.ok(t.card("a"), "the card is still there to say it");
  assert.ok(t.text(t.card("a")).includes(EN.gone_declined));
});

test("your own cannot be approved by you: no approve buttons, and it says who can", async () => {
  const t = await world({ waiting: [item("a", { is_mine: true }), item("b")] });
  const mineCard = t.card("a");
  assert.ok(!t.shown(t.button("voice_only", mineCard)));
  assert.ok(!t.shown(t.button("voice_words", mineCard)));
  assert.ok(t.text(mineCard).includes(EN.own_waiting));
  assert.ok(!t.text(mineCard).includes(EN.listen_first), "no listening that leads nowhere");
  assert.ok(t.shown(t.button("decline", mineCard)), "it can still be declined");
  assert.ok(t.shown(t.button("voice_only", t.card("b"))), "the next one is as before");
  assert.ok(!t.text(t.card("b")).includes(EN.own_waiting));
});

test("a recording the gateway no longer has: said, and it can still be declined", async () => {
  const t = await world();
  await t.hear();
  t.next.push({ method: "POST", route: /approve/, status: 409,
    body: { detail: "the recording is no longer there" } });
  await t.click("voice_only");
  assert.ok(t.text(t.card("a")).includes(EN.no_audio));
  assert.ok(!t.text(t.card("a")).includes(EN.gone_other), "nobody else decided it");
  assert.ok(t.shown(t.button("decline")));
});
