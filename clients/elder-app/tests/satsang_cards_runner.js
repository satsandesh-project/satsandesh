// Runs assets/satsang_cards.js (the listener's card reader) against a scripted fetch, a fake audio
// element and a clock the test controls: nothing sleeps, no network. Read by
// tests/test_satsang_cards.py.
//
//   stdin  : {"local": {...}, "session": "<id>", "live": true|false, "random": 0..1,
//             "fetches": [{"status": 200, "body": {...}, "headers": {"etag": "\"a\""}} |
//                         {"throw": true} | {"status": 200, "blob": true}],
//             "steps": [step, ...]}
//   step   : {"call": "status" | "play" | "stop"} | {"advance_ms": n} | {"fire_timers": true} |
//            {"session": "<other id>"} | {"live": bool} | {"audio_ends": true}
//   stdout : {"results": [status | null per step], "calls": [...], "log": [...], "timers": [ms]}
const vm = require("vm");
const fs = require("fs");
const path = require("path");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const log = [];
const calls = [];
let timers = [];
let timerId = 0;
let nowMs = 5_000_000;
const queue = (input.fetches || []).slice();
const local = Object.assign({}, input.local || {});
const audios = [];

const config = {
  dataset: { gateway: "http://gw", session: input.session || "s-1", live: input.live === false ? "0" : "1" },
};

class FakeAudio {
  constructor() {
    this.paused = true;
    audios.push(this);
  }
  play() {
    this.paused = false;
    log.push("audio.play:" + this.src);
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
    log.push("audio.pause");
  }
}

const ctx = {
  document: {
    getElementById: (id) => (id === "satsang-cards-config" ? config : null),
  },
  localStorage: {
    getItem: (k) => (k in local ? local[k] : null),
    setItem: (k, v) => {
      local[k] = String(v);
    },
    removeItem: (k) => delete local[k],
  },
  URL: {
    createObjectURL: () => "blob:card-" + audios.length,
    revokeObjectURL: (u) => log.push("revoke:" + u),
  },
  Audio: FakeAudio,
  Math: Object.assign(Object.create(Math), { random: () => (input.random === undefined ? 0.5 : input.random) }),
  Date: { now: () => nowMs },
  setTimeout: (fn, ms) => {
    timerId += 1;
    timers.push({ fn, ms, id: timerId });
    return timerId;
  },
  clearTimeout: (id) => {
    timers = timers.filter((t) => t.id !== id);
  },
  fetch: async (url, opts) => {
    opts = opts || {};
    calls.push({ url, method: opts.method || "GET", headers: opts.headers || {} });
    const r = queue.shift();
    if (!r) throw new Error("no scripted response left for " + url);
    if (r.throw) throw new Error("network down");
    const headers = r.headers || {};
    return {
      ok: r.status >= 200 && r.status < 300,
      status: r.status,
      headers: { get: (k) => headers[k.toLowerCase()] || null },
      json: async () => r.body,
      blob: async () => ({ size: 1000, type: "audio/mpeg" }),
    };
  },
  console: { log: () => {}, warn: () => {}, error: () => {} },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "assets", "satsang_cards.js"), "utf8"), ctx);

const settle = async () => {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setImmediate(resolve));
};

(async () => {
  const results = [];
  for (const step of input.steps) {
    let result = null;
    if (step.call === "status") {
      result = JSON.parse(JSON.stringify(ctx.satsangCards.status()));
    } else if (step.call) {
      ctx.satsangCards[step.call]();
    } else if (step.advance_ms) {
      nowMs += step.advance_ms;
    } else if (step.fire_timers) {
      for (const t of timers.splice(0)) t.fn();
    } else if (step.session) {
      config.dataset.session = step.session;
    } else if (step.live !== undefined) {
      config.dataset.live = step.live ? "1" : "0";
    } else if (step.audio_ends) {
      const a = audios[audios.length - 1];
      if (a && a.onended) a.onended();
    }
    await settle();
    results.push(result);
  }
  process.stdout.write(
    JSON.stringify({ results, calls, log, timers: timers.map((t) => t.ms), audios: audios.length })
  );
})().catch((e) => {
  process.stdout.write(JSON.stringify({ error: String((e && e.stack) || e) }));
  process.exit(1);
});
