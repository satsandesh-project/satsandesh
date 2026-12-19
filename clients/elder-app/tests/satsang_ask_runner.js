// Runs assets/satsang_ask.js (the hold-to-ask recorder) against a fake microphone, a fake
// MediaRecorder, a scripted fetch and a clock the test controls: nothing sleeps, no network, no
// real microphone. Read by tests/test_satsang_ask.py.
//
//   stdin  : {"local": {...}, "types": [mime types the recorder supports], "no_media_devices": bool,
//             "session": "<id>", "fetches": [{"status": 201, "body": {...}} | {"throw": true}],
//             "steps": [step, ...]}
//   step   : {"call": "press" | "release" | "cancel" | "status"} | {"grant": true} |
//            {"deny": "NotAllowedError"} | {"advance_ms": n} | {"fire_timers": true} |
//            {"window": "pointerup" | "pointercancel"} | {"session": "<other id>"}
//   stdout : {"results": [status | null per step], "calls": [...], "log": [...], "timers": [ms],
//             "constraints": [...]}
const vm = require("vm");
const fs = require("fs");
const path = require("path");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const log = [];
const calls = [];
const constraints = [];
let timers = [];
let timerId = 0;
let nowMs = 1_000_000;
const listeners = {};
const queue = (input.fetches || []).slice();
const pending = []; // getUserMedia promises waiting for the test to grant or deny
const local = Object.assign({}, input.local || {});
const types = input.types === undefined ? ["audio/webm;codecs=opus", "audio/webm"] : input.types;

const config = { dataset: { gateway: "http://gw", session: input.session || "s-1" } };
// The satsang's own <audio>: the recorder must never touch it.
const satsangAudio = {
  volume: 1,
  muted: false,
  pause: () => log.push("satsang-audio.pause"),
  play: () => log.push("satsang-audio.play"),
  load: () => log.push("satsang-audio.load"),
};

class FakeBlob {
  constructor(parts, options) {
    this.parts = parts;
    this.type = (options && options.type) || "";
    this.size = parts.reduce((n, p) => n + (p.size || 0), 0);
  }
}

class FakeRecorder {
  static isTypeSupported(type) {
    return types.indexOf(type) !== -1;
  }
  constructor(stream, options) {
    this.stream = stream;
    this.mimeType = (options && options.mimeType) || "";
    this.state = "inactive";
    log.push("recorder.new:" + this.mimeType);
  }
  start() {
    this.state = "recording";
    log.push("recorder.start");
  }
  stop() {
    this.state = "inactive";
    log.push("recorder.stop");
    Promise.resolve().then(() => {
      if (this.ondataavailable) this.ondataavailable({ data: { size: 4000 } });
      if (this.onstop) this.onstop();
    });
  }
}

const ctx = {
  document: {
    body: { setAttribute: (name, value) => log.push(name + "=" + value) },
    getElementById: (id) =>
      id === "satsang-ask-config" ? config : id === "satsang-audio" ? satsangAudio : null,
  },
  localStorage: {
    getItem: (k) => (k in local ? local[k] : null),
    setItem: (k, v) => {
      log.push("localStorage.setItem:" + k);
      local[k] = String(v);
    },
    removeItem: (k) => delete local[k],
  },
  navigator: input.no_media_devices
    ? {}
    : {
        mediaDevices: {
          getUserMedia: (c) => {
            constraints.push(c);
            return new Promise((resolve, reject) => pending.push({ resolve, reject }));
          },
        },
      },
  MediaRecorder: FakeRecorder,
  Blob: FakeBlob,
  Date: { now: () => nowMs },
  setTimeout: (fn, ms) => {
    timerId += 1;
    timers.push({ fn, ms, id: timerId });
    return timerId;
  },
  clearTimeout: (id) => {
    timers = timers.filter((t) => t.id !== id);
  },
  addEventListener: (type, fn) => {
    (listeners[type] = listeners[type] || []).push(fn);
  },
  removeEventListener: (type, fn) => {
    listeners[type] = (listeners[type] || []).filter((f) => f !== fn);
  },
  fetch: async (url, opts) => {
    opts = opts || {};
    calls.push({
      url,
      method: opts.method || "GET",
      headers: opts.headers || {},
      body:
        typeof opts.body === "string"
          ? JSON.parse(opts.body)
          : opts.body
            ? { blob_type: opts.body.type, size: opts.body.size }
            : null,
    });
    const r = queue.shift();
    if (!r) throw new Error("no scripted response left for " + url);
    if (r.throw) throw new Error("network down");
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  },
  console: { log: () => {}, warn: () => {}, error: () => {} },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "assets", "satsang_ask.js"), "utf8"), ctx);

const settle = async () => {
  for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve));
};
const stream = () => ({
  getTracks: () => [{ stop: () => log.push("track.stop") }],
});

(async () => {
  const results = [];
  for (const step of input.steps) {
    let result = null;
    if (step.call === "status") {
      result = JSON.parse(JSON.stringify(ctx.satsangAsk.status()));
    } else if (step.call) {
      ctx.satsangAsk[step.call]();
    } else if (step.grant) {
      pending.shift().resolve(stream());
    } else if (step.deny) {
      const err = new Error("denied");
      err.name = step.deny;
      pending.shift().reject(err);
    } else if (step.advance_ms) {
      nowMs += step.advance_ms;
    } else if (step.fire_timers) {
      for (const t of timers.splice(0)) t.fn();
    } else if (step.window) {
      (listeners[step.window] || []).slice().forEach((fn) => fn({ type: step.window }));
    } else if (step.session) {
      config.dataset.session = step.session;
    }
    await settle();
    results.push(result);
  }
  process.stdout.write(
    JSON.stringify({
      results,
      calls,
      log,
      constraints,
      timers: timers.map((t) => t.ms),
      listening: Object.keys(listeners).filter((k) => listeners[k].length),
    })
  );
})().catch((e) => {
  process.stdout.write(JSON.stringify({ error: String((e && e.stack) || e) }));
  process.exit(1);
});
