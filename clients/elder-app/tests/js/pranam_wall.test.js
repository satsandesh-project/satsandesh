// The real assets/pranam_wall.js in a jsdom page, against a fake gateway, a fake microphone, a fake
// <audio> and a clock the test moves. Run by tests/test_pranam_wall.py. No phone, no network.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const SOURCE = fs.readFileSync(path.join(__dirname, "..", "..", "assets", "pranam_wall.js"), "utf8");
const TEXTS = JSON.parse(fs.readFileSync(process.env.PRANAM_TEXTS, "utf8"));
const EN = TEXTS.en;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const settle = async () => {
  for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r));
};

function announcement(id, extra = {}) {
  return {
    message_id: id, text: "Gita Jayanti is on Sunday " + id, language: "en", translated: false,
    audio: null, published_at: "2026-12-28T06:00:00Z", my_pranam: null, ...extra,
  };
}
function tile(id, name, extra = {}) {
  return {
    id, display_name: name, seconds: 4, shown_at: "2026-12-28T08:00:00Z", words: null,
    is_mine: false, ...extra,
  };
}
const mine = (state, extra = {}) => ({
  id: "p-mine", state, sent_at: "2026-12-28T07:00:00Z", notice_text: null, notice_language: null,
  ...extra,
});

async function world(options = {}) {
  const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
    url: "https://elder.example/pranam-wall",
    runScripts: "outside-only",
  });
  const w = dom.window;
  const t = {
    w, calls: [], log: [], next: [], granted: [], constraints: [], recorders: [],
    cards: options.cards || [announcement("m1")],
    walls: structuredClone(options.walls || {}),
    hasMore: false,
  };
  const local = options.local || { satsandesh_my_id: "me-123" };
  for (const [k, v] of Object.entries(local)) w.localStorage.setItem(k, v);

  let now = 1000000, seq = 0;
  const timers = new Map();
  w.Date.now = () => now;
  w.setTimeout = (fn, ms) => (timers.set(++seq, { fn, at: now + (ms || 0) }), seq);
  w.setInterval = (fn, ms) => (timers.set(++seq, { fn, at: now + ms, every: ms }), seq);
  w.clearTimeout = w.clearInterval = (id) => timers.delete(id);
  t.advance = async (ms) => {
    const end = now + ms;
    for (;;) {
      let due = null;
      for (const [id, timer] of timers) {
        if (timer.at <= end && (!due || timer.at < due[1].at)) due = [id, timer];
      }
      if (!due) break;
      now = due[1].at;
      if (due[1].every) due[1].at += due[1].every;
      else timers.delete(due[0]);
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

  if (!options.noMicrophone) {
    Object.defineProperty(w.navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: (c) => {
          t.constraints.push(c);
          return new Promise((resolve, reject) => t.granted.push({ resolve, reject }));
        },
      },
    });
  }
  w.MediaRecorder = class {
    static isTypeSupported(type) {
      return (options.types || ["audio/webm;codecs=opus"]).includes(type);
    }
    constructor(stream, config) {
      this.config = config;
      this.state = "inactive";
      t.recorders.push(this);
    }
    start() {
      this.state = "recording";
      t.log.push("record.start");
    }
    stop() {
      this.state = "inactive";
      t.log.push("record.stop");
      Promise.resolve().then(() => {
        if (this.ondataavailable) this.ondataavailable({ data: new w.Blob(["voice"]) });
        if (this.onstop) this.onstop();
      });
    }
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
      return options.playRefused ? Promise.reject(new Error("NotAllowedError")) : Promise.resolve();
    }
    pause() {
      if (!this.paused) t.log.push("pause:" + this.src);
      this.paused = true;
    }
  };
  let urls = 0;
  w.URL.createObjectURL = () => "blob:" + ++urls;
  w.URL.revokeObjectURL = (u) => t.log.push("revoke:" + u);
  Object.defineProperty(w, "crypto", {
    configurable: true,
    value: { getRandomValues: (a) => require("crypto").webcrypto.getRandomValues(a) },
  });
  if (options.observer) {
    t.observed = [];
    w.IntersectionObserver = class {
      constructor(fn) {
        t.see = async (el, yes = true) => {
          fn([{ target: el, isIntersecting: yes }]);
          await settle();
        };
      }
      observe(el) { t.observed.push(el); }
      unobserve() {}
      disconnect() {}
    };
  }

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
    let m;
    if (method === "GET" && u.pathname === "/pranams/announcements") {
      const before = u.searchParams.get("before");
      if (before) return reply(200, { items: t.older || [], has_more: false });
      return reply(200, { items: t.cards, has_more: t.hasMore });
    }
    if (method === "GET" && (m = u.pathname.match(/^\/pranams\/announcements\/([^/]+)$/))) {
      const wall = t.walls[m[1]] || { items: [] };
      const before = u.searchParams.get("before");
      const card = t.cards.concat(t.older || []).find((c) => c.message_id === m[1]);
      if (before) return reply(200, { announcement: card, items: wall.older, has_more: false });
      return reply(200, { announcement: card, items: wall.items, has_more: !!wall.older });
    }
    if (method === "POST" && u.pathname === "/media") {
      return reply(200, {
        uri: "media:up1", format: u.searchParams.get("format"),
        duration_ms: Number(u.searchParams.get("duration_ms")),
      });
    }
    if (method === "POST" && (m = u.pathname.match(/^\/pranams\/announcements\/([^/]+)$/))) {
      t.cards.find((c) => c.message_id === m[1]).my_pranam = mine("being_checked");
      return reply(201, mine("being_checked"));
    }
    if (method === "POST" && u.pathname.endsWith("/withdraw")) {
      for (const c of t.cards) if (c.my_pranam) c.my_pranam = mine("taken_back");
      return reply(200, mine("taken_back"));
    }
    if (method === "GET") return reply(200, {});
    return reply(404, {});
  };

  w.document.body.innerHTML = '<main id="pranam-wall"></main>';
  t.host = w.document.getElementById("pranam-wall");
  t.host.dataset.gateway = "http://gw";
  t.host.dataset.texts = JSON.stringify(TEXTS);
  w.eval(SOURCE);
  w.pranamWall.mount();
  await settle();

  t.card = (id = "m1") => t.host.querySelector(`[data-card="${id}"]`);
  t.shown = (el) => !!el && !el.closest("[hidden]");
  t.button = (act, scope) => (scope || t.card()).querySelector(`[data-act="${act}"]`);
  t.text = (scope) => {
    const copy = (scope || t.host).cloneNode(true);
    copy.querySelectorAll("[hidden]").forEach((n) => n.remove());
    return copy.textContent.replace(/\s+/g, " ").trim();
  };
  t.click = async (act, scope) => {
    const el = t.button(act, scope);
    assert.ok(t.shown(el), `"${act}" is not on the screen`);
    el.click();
    await settle();
  };
  t.down = async (scope) => {
    const el = t.button("record", scope);
    assert.ok(t.shown(el), "no record button on the screen");
    el.dispatchEvent(new w.MouseEvent("pointerdown", { bubbles: true, button: 0 }));
    await settle();
  };
  t.up = async (type = "pointerup") => {
    w.dispatchEvent(new w.Event(type)); // on the window: the finger may have drifted off
    await settle();
  };
  t.grant = async () => {
    t.granted.shift().resolve({ getTracks: () => [{ stop: () => t.log.push("track.stop") }] });
    await settle();
  };
  t.deny = async () => {
    t.granted.shift().reject(new Error("NotAllowedError"));
    await settle();
  };
  t.hold = async (ms, scope) => {
    await t.down(scope);
    await t.grant();
    await t.advance(ms);
    await t.up();
  };
  t.tap = async (scope) => {
    await t.down(scope);
    await t.advance(100);
    await t.up();
  };
  t.posts = () => t.calls.filter((c) => c.method === "POST");
  t.gets = (re) => t.calls.filter((c) => c.method === "GET" && re.test(c.route));
  return t;
}

const WALL = /^\/pranams\/announcements\/m1$/;
const LIST = /^\/pranams\/announcements$/;

// --- what is on the page ------------------------------------------------------------------------

test("each announcement is a card with its words, its day and, with audio, a listen button", async () => {
  const t = await world({
    cards: [announcement("m1", { audio: { uri: "media:a1", format: "mp3" } }), announcement("m2")],
  });
  assert.match(t.text(t.card("m1")), /Gita Jayanti is on Sunday m1/);
  assert.match(t.text(t.card("m1")), /28 December/);
  assert.ok(t.shown(t.button("listen", t.card("m1"))));
  assert.ok(!t.shown(t.button("listen", t.card("m2"))));
});

for (const lang of ["te", "hi"]) {
  test(`the page's words follow sat_prefs: ${lang}`, async () => {
    const t = await world({
      local: { satsandesh_my_id: "me-123", sat_prefs: JSON.stringify({ lang }) },
    });
    const words = t.text();
    for (const key of ["title", "will", "record", "how", "empty_wall"]) {
      assert.ok(words.includes(TEXTS[lang][key]), key);
      assert.ok(!words.includes(EN[key]), "English " + key);
    }
  });
}

test("before the first one it says who will listen and who will hear", async () => {
  const t = await world();
  assert.ok(t.text(t.card()).includes(EN.will));
});

test("without an identity it says to join and asks the gateway nothing", async () => {
  const t = await world({ local: {} });
  assert.ok(t.text().includes(EN.need_identity));
  assert.equal(t.calls.length, 0);
});

test("the id is only ever the Authorization header", async () => {
  const t = await world();
  await t.hold(3000);
  await t.click("send");
  for (const call of t.calls) {
    assert.equal(call.headers.Authorization, "Bearer me-123");
    assert.ok(!call.route.includes("me-123"));
    assert.ok(!JSON.stringify(call.body || "").includes("me-123"));
  }
});

test("an empty wall invites the first voice", async () => {
  const t = await world();
  assert.ok(t.text(t.card()).includes(EN.empty_wall));
});

test("no number and no ranking is shown on a wall", async () => {
  const t = await world({
    walls: { m1: { items: [tile("a", "Lakshmi"), tile("b", "Ravi"), tile("c", "Sita")] } },
  });
  assert.doesNotMatch(t.text(t.card().querySelector(".pw-wall")), /\d/);
});

test("a tile has the initial, the name, a play button and the words when there are any", async () => {
  const words = { text: "Namaskaram", language: "en", translated: true };
  const t = await world({
    walls: { m1: { items: [tile("a", "శ్రీదేవి", { words }), tile("b", "A devotee")] } },
  });
  const [first, second] = t.card().querySelectorAll("[data-tile]");
  assert.equal(first.querySelector(".pw-initial").textContent, "శ్రీ");
  assert.match(t.text(first), /శ్రీదేవి/);
  assert.match(t.text(first), /Namaskaram/);
  assert.ok(t.text(first).includes(EN.translated));
  assert.ok(t.shown(t.button("play", first)));
  assert.ok(t.text(second).includes(EN.devotee));
});

test("a button to record and a tile are at least 88px high", async () => {
  const t = await world();
  const css = t.w.document.getElementById("pranam-wall-style").textContent;
  assert.match(css, /\.pw-record\s*\{[^}]*min-height:\s*88px/);
  assert.match(css, /\.pw-tile\s*\{[^}]*min-height:\s*88px/);
});

// --- recording ----------------------------------------------------------------------------------

test("press and hold records, letting go stops, and nothing is sent yet", async () => {
  const t = await world();
  await t.down();
  await t.grant();
  await t.advance(1000);
  assert.ok(t.text(t.card()).includes(EN.hold_mode));
  await t.advance(2000);
  await t.up();
  assert.deepEqual(t.posts(), []);
  assert.ok(t.shown(t.button("send")));
  assert.ok(t.shown(t.button("again")));
  assert.ok(t.shown(t.button("hear")));
  assert.ok(!t.shown(t.button("record")));
  assert.ok(t.log.includes("track.stop"), "the microphone is let go");
});

test("the elder hears it back at once, before choosing", async () => {
  const t = await world();
  await t.hold(3000);
  assert.ok(t.log.some((l) => l.startsWith("play:blob:")));
  assert.deepEqual(t.posts(), []);
});

test("a short tap starts it and a second tap stops it, and says which mode in words", async () => {
  const t = await world();
  await t.tap();
  await t.grant();
  assert.ok(t.text(t.card()).includes(EN.tap_mode));
  assert.ok(!t.text(t.card()).includes(EN.hold_mode));
  await t.advance(4000);
  assert.ok(!t.shown(t.button("send")), "still recording");
  await t.tap();
  assert.ok(t.shown(t.button("send")));
  await t.click("send");
  assert.match(t.posts()[0].route, /duration_ms=4[0-9]{3}$/);
});

test("a screen reader's plain click starts and stops it too", async () => {
  const t = await world();
  await t.click("record");
  await t.grant();
  await t.advance(3000);
  await t.click("record");
  assert.ok(t.shown(t.button("send")));
});

test("a finger that drifts off the button still stops it", async () => {
  const t = await world();
  await t.hold(2500); // the release is heard on the window
  assert.ok(t.shown(t.button("send")));
});

test("a touch the browser takes away while holding records nothing", async () => {
  const t = await world();
  await t.down();
  await t.grant();
  await t.advance(3000);
  await t.up("pointercancel");
  assert.ok(!t.shown(t.button("send")));
  assert.ok(t.shown(t.button("record")));
  assert.ok(t.log.includes("track.stop"));
});

for (const [how, run] of [
  ["held", (t) => t.hold(700)],
  ["tapped", async (t) => { await t.tap(); await t.grant(); await t.advance(300); await t.tap(); }],
]) {
  test(`too short, ${how}: says so and keeps nothing`, async () => {
    const t = await world();
    await run(t);
    assert.ok(t.text(t.card()).includes(EN.n_too_short));
    assert.ok(!t.shown(t.button("send")));
    assert.ok(t.shown(t.button("record")));
  });
}

test("the ring fills and at 15 seconds it stops by itself", async () => {
  const t = await world();
  await t.down();
  await t.grant();
  await t.advance(7500);
  const ring = t.button("record").querySelector(".pw-ring");
  assert.equal(Number(ring.style.getPropertyValue("--fill")), 0.5);
  await t.advance(7500);
  assert.ok(t.shown(t.button("send")));
  await t.up(); // the finger lifts late: nothing more happens
  await t.click("send");
  assert.match(t.posts()[0].route, /duration_ms=15000$/);
  assert.equal(t.log.filter((l) => l === "record.stop").length, 1);
});

test("the recording is small enough to be accepted", async () => {
  const t = await world();
  await t.down();
  await t.grant();
  const { audioBitsPerSecond } = t.recorders[0].config;
  assert.ok((audioBitsPerSecond / 8) * 15 < 256 * 1024);
});

test("a refused microphone is said", async () => {
  const t = await world();
  await t.down();
  await t.deny();
  await t.up();
  assert.ok(t.text(t.card()).includes(EN.n_no_mic));
  assert.ok(t.shown(t.button("record")));
});

test("a phone that cannot record is told so", async () => {
  for (const options of [{ noMicrophone: true }, { types: ["audio/mp4"] }]) {
    const t = await world(options);
    await t.tap();
    assert.ok(t.text(t.card()).includes(EN.n_unsupported));
    assert.equal(t.constraints.length, 0);
  }
});

test("held and let go before the microphone opened: press again", async () => {
  const t = await world();
  await t.down();
  await t.advance(2000);
  await t.up();
  await t.grant();
  assert.ok(t.text(t.card()).includes(EN.n_press_again));
  assert.ok(!t.log.includes("record.start"));
  assert.ok(t.log.includes("track.stop"));
});

test("a second card cannot start a second recording", async () => {
  const t = await world({ cards: [announcement("m1"), announcement("m2")] });
  await t.tap(t.card("m1"));
  await t.grant();
  await t.tap(t.card("m2"));
  assert.equal(t.constraints.length, 1);
});

// --- sending ------------------------------------------------------------------------------------

test("Send uploads the recording and then sends the pranam", async () => {
  const prefs = JSON.stringify({ lang: "en", locked: true });
  const t = await world({ local: { satsandesh_my_id: "me-123", sat_prefs: prefs } });
  await t.hold(3000);
  await t.click("send");
  const [upload, send] = t.posts();
  assert.equal(upload.route, "/media?format=webm_opus&duration_ms=3000");
  assert.equal(send.route, "/pranams/announcements/m1");
  assert.deepEqual(send.body.media_ref, {
    uri: "media:up1", format: "webm_opus", duration_ms: 3000,
  });
  assert.equal(send.body.source_lang, "en");
  assert.match(send.body.client_request_id, UUID);
  assert.ok(t.text(t.card()).includes(EN.state_being_checked));
  assert.ok(!t.shown(t.button("send")) && !t.shown(t.button("record")));
});

test("a language the person has not chosen is not declared", async () => {
  const t = await world();
  await t.hold(3000);
  await t.click("send");
  assert.ok(!("source_lang" in t.posts()[1].body));
});

test("send failed, then retried: the recording stays and goes once, with the same id", async () => {
  const t = await world();
  await t.hold(3000);
  t.next.push({ method: "POST", route: /^\/pranams\//, throws: true });
  await t.click("send");
  assert.ok(t.text(t.card()).includes(EN.n_network));
  assert.equal(t.button("send").textContent, EN.retry);
  assert.ok(t.shown(t.button("hear")));
  await t.click("send");
  const posts = t.posts();
  assert.equal(posts.filter((c) => c.route.startsWith("/media")).length, 1);
  assert.equal(posts[1].body.client_request_id, posts[2].body.client_request_id);
  assert.ok(t.text(t.card()).includes(EN.state_being_checked));
});

test("a failed upload is uploaded again", async () => {
  const t = await world();
  await t.hold(3000);
  t.next.push({ method: "POST", route: /^\/media/, status: 500 });
  await t.click("send");
  assert.ok(t.text(t.card()).includes(EN.n_server));
  await t.click("send");
  assert.equal(t.posts().filter((c) => c.route.startsWith("/media")).length, 2);
});

test("pressing Send twice sends once", async () => {
  const t = await world();
  await t.hold(3000);
  t.button("send").click();
  t.button("send").click();
  await settle();
  assert.equal(t.posts().length, 2);
});

for (const [status, note] of [[409, "n_already"], [429, "n_limit"], [404, "n_closed"],
  [422, "n_bad_recording"], [500, "n_server"]]) {
  test(`a ${status} is said and the recording is not thrown away`, async () => {
    const t = await world();
    await t.hold(3000);
    t.next.push({ method: "POST", route: /^\/pranams\//, status });
    await t.click("send");
    assert.ok(t.text(t.card()).includes(EN[note]));
    assert.ok(t.shown(t.button("hear")) && t.shown(t.button("again")));
  });
}

test("Again throws the recording away and offers the button", async () => {
  const t = await world();
  await t.hold(3000);
  await t.click("again");
  assert.ok(t.shown(t.button("record")));
  assert.ok(!t.shown(t.button("send")));
  assert.deepEqual(t.posts(), []);
});

test("an unsent recording is still there after leaving the page and coming back", async () => {
  const t = await world();
  await t.hold(3000);
  t.w.pranamWall.leave();
  t.host.replaceChildren();
  t.w.pranamWall.mount();
  await settle();
  assert.ok(t.shown(t.button("send")));
});

test("another person's sign-in does not get the last one's recording", async () => {
  const t = await world();
  await t.hold(3000);
  t.w.pranamWall.leave();
  t.host.replaceChildren();
  t.w.localStorage.setItem("satsandesh_my_id", "someone-else");
  t.w.pranamWall.mount();
  await settle();
  assert.ok(!t.shown(t.button("send")));
});

// --- playing ------------------------------------------------------------------------------------

const TWO = { m1: { items: [tile("a", "Lakshmi"), tile("b", "Ravi")] } };
const tiles = (t) => t.card().querySelectorAll("[data-tile]");

test("audio is fetched with the sign-in only when tapped, and once", async () => {
  const t = await world({ walls: TWO });
  assert.equal(t.gets(/audio|\/media\//).length, 0);
  await t.click("play", tiles(t)[0]);
  assert.equal(t.gets(/^\/pranams\/a\/audio$/).length, 1);
  assert.equal(t.gets(/audio/)[0].headers.Authorization, "Bearer me-123");
  assert.equal(t.player.src, "blob:1");
  await t.click("play", tiles(t)[0]); // stop
  await t.click("play", tiles(t)[0]); // again, from memory
  assert.equal(t.gets(/audio/).length, 1);
});

test("the announcement's audio comes from /media", async () => {
  const t = await world({
    cards: [announcement("m1", { audio: { uri: "media:a1", format: "mp3" } })],
  });
  await t.click("listen");
  assert.equal(t.gets(/^\/media\/a1$/).length, 1);
});

test("one voice at a time", async () => {
  const t = await world({ walls: TWO });
  await t.click("play", tiles(t)[0]);
  assert.equal(t.button("play", tiles(t)[0]).textContent, EN.stop);
  await t.click("play", tiles(t)[1]);
  assert.ok(t.log.includes("pause:blob:1"));
  assert.equal(t.button("play", tiles(t)[0]).textContent, EN.play);
  assert.equal(t.button("play", tiles(t)[1]).textContent, EN.stop);
});

test("a voice that was tapped first does not start after a later one", async () => {
  const t = await world({ walls: TWO });
  t.button("play", tiles(t)[0]).click();
  t.button("play", tiles(t)[1]).click();
  await settle();
  assert.equal(t.log.filter((l) => l.startsWith("play:")).length, 1);
  assert.equal(t.button("play", tiles(t)[1]).textContent, EN.stop);
});

test("recording stops whatever is playing", async () => {
  const t = await world({ walls: TWO });
  await t.click("play", tiles(t)[0]);
  await t.down();
  assert.ok(t.log.includes("pause:blob:1"));
});

test("a phone that will not start the sound is told to press again", async () => {
  const t = await world({ walls: TWO, playRefused: true });
  await t.click("play", tiles(t)[0]);
  assert.ok(t.text(t.card()).includes(EN.n_press_play));
  assert.equal(t.button("play", tiles(t)[0]).textContent, EN.play);
});

test("a voice that has gone is said and the wall is read again", async () => {
  const t = await world({ walls: TWO });
  t.next.push({ method: "GET", route: /audio/, status: 404 });
  const before = t.gets(WALL).length;
  await t.click("play", tiles(t)[0]);
  assert.ok(t.text(t.card()).includes(EN.n_gone));
  assert.equal(t.gets(WALL).length, before + 1);
});

test("leaving the page stops the sound, the microphone and the looking", async () => {
  const t = await world({ walls: TWO });
  await t.click("play", tiles(t)[0]);
  t.w.pranamWall.leave();
  assert.ok(t.log.includes("pause:blob:1"));
  const calls = t.calls.length;
  await t.advance(60000);
  assert.equal(t.calls.length, calls);
});

test("a page that is taken away without a word is left too", async () => {
  const t = await world({ walls: TWO });
  await t.click("play", tiles(t)[0]);
  t.host.remove();
  await t.advance(2000);
  assert.ok(t.log.includes("pause:blob:1"));
});

// --- looking for new voices ---------------------------------------------------------------------

test("new voices are looked for every 15 seconds while the page is visible", async () => {
  const t = await world();
  const before = [t.gets(LIST).length, t.gets(WALL).length];
  await t.advance(14000);
  assert.equal(t.gets(WALL).length, before[1]);
  t.walls.m1 = { items: [tile("a", "Lakshmi")] };
  await t.advance(1000);
  assert.equal(t.gets(LIST).length, before[0] + 1);
  assert.equal(t.gets(WALL).length, before[1] + 1);
  assert.match(t.text(t.card()), /Lakshmi/);
});

test("nothing is looked for while the page is hidden, and at once when it is back", async () => {
  const t = await world({ walls: TWO });
  await t.setVisible(false);
  const calls = t.calls.length;
  await t.advance(60000);
  assert.equal(t.calls.length, calls);
  await t.setVisible(true);
  assert.ok(t.calls.length > calls);
});

test("looking again moves nothing: the card, the recording and the playing voice stay", async () => {
  const t = await world({ cards: [announcement("m1"), announcement("m2")], walls: TWO });
  await t.click("play", tiles(t)[1]);
  await t.hold(3000, t.card("m2"));
  const card = t.card("m2");
  const playing = tiles(t)[1];
  await t.click("play", playing);
  t.cards = [announcement("m0"), ...t.cards];
  t.walls.m1 = { items: [tile("c", "Sita"), ...TWO.m1.items] };
  await t.advance(15000);
  assert.equal(t.card("m2"), card);
  assert.ok(t.shown(t.button("send", card)));
  assert.equal(tiles(t)[2], playing);
  assert.equal(t.button("play", playing).textContent, EN.stop);
  assert.equal(t.host.querySelector("[data-card]").dataset.card, "m0");
});

test("a failed look keeps what was there", async () => {
  const t = await world({ walls: TWO });
  t.next.push({ method: "GET", route: LIST, throws: true });
  t.next.push({ method: "GET", route: WALL, throws: true });
  await t.advance(15000);
  assert.equal(tiles(t).length, 2);
});

test("a first load that fails offers to try again", async () => {
  const t = await world({ cards: [] });
  assert.ok(t.text().includes(EN.empty_list));
  const u = await world();
  u.w.pranamWall.leave();
  u.host.replaceChildren();
  u.next.push({ method: "GET", route: LIST, throws: true });
  u.w.pranamWall.mount();
  await settle();
  assert.ok(u.text().includes(EN.load_error));
  await u.click("reload", u.host);
  assert.ok(u.card());
});

test("only the walls in view are read", async () => {
  const t = await world({ cards: [announcement("m1"), announcement("m2")], observer: true });
  assert.equal(t.gets(/\/m[12]$/).length, 0);
  assert.ok(t.text(t.card("m1")).includes(EN.loading), "not read yet is not empty");
  assert.ok(!t.text(t.card("m1")).includes(EN.empty_wall));
  await t.see(t.card("m2"));
  assert.equal(t.gets(/\/m2$/).length, 1);
  assert.equal(t.gets(/\/m1$/).length, 0);
  await t.advance(15000);
  assert.equal(t.gets(/\/m1$/).length, 0);
  assert.equal(t.gets(/\/m2$/).length, 2);
});

test("older voices and older announcements are one button away", async () => {
  const t = await world({ walls: { m1: { items: [tile("a", "Lakshmi")], older: [tile("z", "Old")] } } });
  await t.click("more");
  assert.equal(t.gets(/m1\?before=a$/).length, 1);
  assert.equal(tiles(t).length, 2);
  await t.advance(15000);
  assert.equal(tiles(t).length, 2, "looking again keeps them");

  const u = await world();
  u.hasMore = true;
  u.older = [announcement("m9")];
  await u.advance(15000);
  await u.click("older", u.host);
  assert.ok(u.card("m9"));
});

// --- your own -----------------------------------------------------------------------------------

for (const state of ["being_checked", "on_the_wall", "not_put_on_the_wall"]) {
  test(`your own pranam says "${state}" and can be taken back`, async () => {
    const t = await world({ cards: [announcement("m1", { my_pranam: mine(state) })] });
    assert.ok(t.text(t.card()).includes(EN["state_" + state]));
    assert.ok(t.shown(t.button("take")));
    assert.equal(t.shown(t.button("record")), state === "not_put_on_the_wall");
  });
}

test("taking it back asks once, then takes it back and offers the button again", async () => {
  const t = await world({ cards: [announcement("m1", { my_pranam: mine("on_the_wall") })] });
  await t.click("take");
  assert.deepEqual(t.posts(), []);
  await t.click("take_no");
  assert.ok(t.shown(t.button("take")));
  await t.click("take");
  await t.click("take_yes");
  assert.equal(t.posts()[0].route, "/pranams/p-mine/withdraw");
  assert.ok(t.text(t.card()).includes(EN.state_taken_back));
  assert.ok(t.shown(t.button("record")));
  assert.ok(!t.shown(t.button("take")));
});

test("the gateway's sentence about one not put up is shown in its own language", async () => {
  const notice = { notice_text: "మీ ప్రణామం గోడపై పెట్టబడలేదు.", notice_language: "te" };
  const t = await world({
    cards: [announcement("m1", { my_pranam: mine("not_put_on_the_wall", notice) })],
  });
  const line = t.card().querySelector(".pw-notice");
  assert.equal(line.textContent, notice.notice_text);
  assert.equal(line.getAttribute("lang"), "te");
});

test("your own is one tile, with its words, and it plays", async () => {
  const words = { text: "Jai Gurudev", language: "en", translated: false };
  const t = await world({
    cards: [announcement("m1", { my_pranam: mine("on_the_wall") })],
    walls: { m1: { items: [tile("p-mine", "Me Myself", { is_mine: true, words }), tile("b", "Ravi")] } },
  });
  assert.equal(tiles(t).length, 1);
  const own = t.card().querySelector(".pw-mine");
  assert.match(t.text(own), /Jai Gurudev/);
  assert.ok(!t.text(t.card()).includes(EN.empty_wall));
  await t.click("play", own);
  assert.equal(t.gets(/^\/pranams\/p-mine\/audio$/).length, 1);
});

test("a recording stopped by hiding the page does not sound from the hidden phone", async () => {
  const t = await world();
  await t.down();
  await t.grant();
  await t.advance(3000);
  await t.setVisible(false);
  assert.ok(!t.log.some((l) => l.startsWith("play:")), "nothing is played while hidden");
  await t.setVisible(true);
  assert.ok(t.shown(t.button("send")), "the recording is kept");
  await t.click("hear");
  assert.ok(t.log.some((l) => l.startsWith("play:blob:")), "and can still be heard");
});

test("a tile's button is named for what it does now", async () => {
  const t = await world({ walls: TWO });
  const label = (i) => t.button("play", tiles(t)[i]).getAttribute("aria-label");
  const names = [label(0), label(1)].map((l) => l.slice(EN.play.length + 1));
  await t.click("play", tiles(t)[0]);
  assert.equal(label(0), `${EN.stop} ${names[0]}`);
  assert.equal(label(1), `${EN.play} ${names[1]}`);
  await t.advance(16000); // the next look repaints the tiles
  assert.equal(label(0), `${EN.stop} ${names[0]}`, "a repaint keeps it");
  await t.click("play", tiles(t)[1]);
  assert.equal(label(0), `${EN.play} ${names[0]}`);
  assert.equal(label(1), `${EN.stop} ${names[1]}`);
});
