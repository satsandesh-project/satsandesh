// Runs assets/calendar.js against a fake browser. Read by tests/test_calendar*.py.
//   stdin : {now, identity, token, lang, fields: {id: {value, checked}}, routes: [{match, method,
//            status, body, throw}], steps: [["month", 2027, 1] | ["admin.save", null] | ["end"] ...]}
//           The first route whose method and match (a substring of the path) fit answers; each may
//           be used again. ["end"] finishes every sound that is playing.
//   stdout: {results: [what each step resolved to], calls, log, fields, session}
const vm = require("vm");
const fs = require("fs");
const path = require("path");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const log = [];
const calls = [];
const fields = {};
for (const [id, spec] of Object.entries(input.fields || {})) {
  fields[id] = Object.assign({ id, value: "", checked: false }, spec);
}
const session = input.token === undefined ? {} : { satsang_admin_token: input.token };
const local = {};
if (input.identity !== false) local.satsandesh_my_id = "me-1";
if (input.lang) local.sat_prefs = JSON.stringify({ lang: input.lang });
const store = (box) => ({
  getItem: (k) => (k in box ? box[k] : null),
  setItem: (k, v) => (box[k] = String(v)),
  removeItem: (k) => delete box[k],
});
const sounds = [];
const RealDate = Date;
const now = input.now || "2027-01-10T06:00:00Z";
class FakeDate extends RealDate {
  constructor(...args) {
    super(...(args.length ? args : [now]));
  }
  static now() {
    return new RealDate(now).getTime();
  }
}
const element = (id) => {
  if (!(id in fields)) fields[id] = { id, value: "", checked: false };
  fields[id].replaceChildren = (...kids) => {
    fields[id].options = kids;
  };
  return fields[id];
};
const ctx = {
  Date: FakeDate,
  Intl,
  JSON,
  encodeURIComponent,
  localStorage: store(local),
  sessionStorage: store(session),
  document: {
    getElementById(id) {
      if (id === "calendar-config") return { dataset: { gateway: "https://gw.example" } };
      if (id.startsWith("event-on-")) return { scrollIntoView: () => log.push("scroll:" + id) };
      return element(id);
    },
    createElement: (tag) => ({ tag, value: "", textContent: "" }),
  },
  URL: {
    createObjectURL: (blob) => "blob:" + blob.from,
    revokeObjectURL: (u) => log.push("revoke:" + u),
  },
  Audio: class {
    constructor(src) {
      this.src = src;
      this.currentTime = 0;
      sounds.push(this);
    }
    play() {
      log.push("play:" + this.src + "@" + this.currentTime);
      this.currentTime = 5;
      this.playing = true;
      return Promise.resolve();
    }
    pause() {
      if (this.playing) log.push("pause:" + this.src);
      this.playing = false;
    }
  },
  fetch(url, request) {
    request = request || {};
    const method = request.method || "GET";
    const where = url.replace("https://gw.example", "");
    const body = request.body ? JSON.parse(request.body) : null;
    const auth = (request.headers || {}).Authorization || "";
    calls.push({ method, path: where, auth, body });
    const route = (input.routes || []).find(
      (r) => (r.method || "GET") === method && where.includes(r.match)
    );
    if (route && route.throw) return Promise.reject(new Error("network"));
    const status = route ? route.status || 200 : 404;
    return Promise.resolve({
      ok: status >= 200 && status < 300,
      status,
      json: () => Promise.resolve(route && route.body !== undefined ? route.body : {}),
      blob: () => Promise.resolve({ from: where }),
    });
  },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "assets", "calendar.js"), "utf8"), ctx);

const settle = () => new Promise((resolve) => setImmediate(resolve));
(async () => {
  const results = [];
  for (const [name, ...args] of input.steps) {
    if (name === "end") {
      for (const s of sounds.filter((x) => x.playing)) {
        s.playing = false;
        if (s.onended) s.onended();
      }
      results.push(null);
      continue;
    }
    if (name === "set") {
      Object.assign(element(args[0]), args[1]);
      results.push(null);
      continue;
    }
    const parts = name.split(".");
    let owner = ctx.satsandeshCalendar;
    for (const part of parts.slice(0, -1)) owner = owner[part];
    let value = owner[parts[parts.length - 1]](...args);
    if (name === "play" || name === "admin.hear") log.push("tap-returned");
    value = await value;
    for (let i = 0; i < 20; i++) await settle();
    results.push(value === undefined ? null : value);
  }
  process.stdout.write(JSON.stringify({ results, calls, log, fields, session }));
})().catch((e) => {
  process.stdout.write(JSON.stringify({ error: String((e && e.stack) || e) }));
  process.exit(1);
});
