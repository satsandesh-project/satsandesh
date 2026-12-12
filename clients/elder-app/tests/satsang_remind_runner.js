// Runs assets/satsang_remind.js against a fake browser. Read by tests/test_satsang_remind.py.
//   stdin : {supported, identity, permission, answer, subscription: null | {key}, key_status,
//            post_status, steps: ["check" | "enable", ...]}
//   stdout: {"log": [...], "states": [state after each step], "posts": [...]}
const vm = require("vm");
const fs = require("fs");
const path = require("path");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const log = [];
const posts = [];
const KEY = "BOrK" + "A".repeat(83); // the shape of an uncompressed P-256 point, URL-safe base64
const bytes = (text) => Buffer.from(text.replace(/-/g, "+").replace(/_/g, "/"), "base64");
const subscriptionFor = (key) => ({
  endpoint: "https://push.example/e1",
  options: { applicationServerKey: new Uint8Array(bytes(key)).buffer },
  toJSON: () => ({ endpoint: "https://push.example/e1", keys: { p256dh: "p", auth: "a" } }),
  unsubscribe: () => (log.push("unsubscribe"), (current = null), Promise.resolve(true)),
});
let current = input.subscription ? subscriptionFor(input.subscription.key || KEY) : null;
const registration = {
  pushManager: {
    getSubscription: () => Promise.resolve(current),
    subscribe(options) {
      log.push("subscribe:userVisibleOnly=" + options.userVisibleOnly);
      log.push("subscribe:key_bytes=" + options.applicationServerKey.length);
      current = subscriptionFor(KEY);
      return Promise.resolve(current);
    },
  },
};
const Notification = {
  permission: input.permission || "default",
  requestPermission() {
    log.push("requestPermission");
    Notification.permission = input.answer || "granted";
    return Promise.resolve(Notification.permission);
  },
};
const navigator = input.supported === false ? {} : {
  serviceWorker: {
    register: (url) => (log.push("register:" + url), Promise.resolve(registration)),
    getRegistration: () => Promise.resolve(current ? registration : undefined),
    ready: Promise.resolve(registration),
  },
};
const ctx = {
  navigator,
  localStorage: { getItem: () => (input.identity === false ? null : "me-1") },
  document: { getElementById: () => ({ dataset: { gateway: "https://gw.example" } }) },
  atob: (s) => Buffer.from(s, "base64").toString("binary"),
  Uint8Array,
  fetch(url, options) {
    log.push("fetch:" + url.replace("https://gw.example", ""));
    if (url.endsWith("/push/vapid-public-key")) {
      const status = input.key_status || 200;
      return Promise.resolve({ ok: status === 200, status, json: () => Promise.resolve({ public_key: KEY }) });
    }
    posts.push({ auth: options.headers.Authorization, body: JSON.parse(options.body) });
    const status = input.post_status || 200;
    return Promise.resolve({ ok: status === 200, status });
  },
};
if (input.supported !== false) Object.assign(ctx, { Notification, PushManager: function () {} });
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "assets", "satsang_remind.js"), "utf8"), ctx);

const settle = () => new Promise((resolve) => setImmediate(resolve));
(async () => {
  const states = [];
  for (const step of input.steps) {
    ctx.satsangRemind[step]();
    if (step === "enable") log.push("tap-returned");
    for (let i = 0; i < 20; i++) await settle();
    states.push(ctx.satsangRemind.status().state);
  }
  process.stdout.write(JSON.stringify({ log, states, posts }));
})().catch((e) => {
  process.stdout.write(JSON.stringify({ error: String((e && e.stack) || e) }));
  process.exit(1);
});
