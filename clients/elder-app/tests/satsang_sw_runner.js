// Runs assets/sw.js against a fake service-worker global. Read by tests/test_satsang_sw.py.
//   stdin : {"push": <string | null>, "click": {"url": <any>}, "open": [<client url>, ...]}
//   stdout: {"listeners": [...], "shown": [[title, options]], "opened": [...], "focused": [...], "closed": n}
const vm = require("vm");
const fs = require("fs");
const path = require("path");

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const ORIGIN = "https://satsang.example";
const handlers = {};
const out = { listeners: [], shown: [], opened: [], focused: [], closed: 0 };
const self = {
  location: { origin: ORIGIN },
  addEventListener(type, fn) {
    out.listeners.push(type);
    handlers[type] = fn;
  },
  registration: {
    showNotification(title, options) {
      out.shown.push([title, options]);
      return Promise.resolve();
    },
  },
  clients: {
    matchAll: () =>
      Promise.resolve(
        (input.open || []).map((url) => ({ url, focus: () => (out.focused.push(url), Promise.resolve()) }))
      ),
    openWindow: (url) => (out.opened.push(url), Promise.resolve()),
  },
};
vm.createContext({ self, URL, Promise });
const context = vm.createContext({ self, URL });
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "assets", "sw.js"), "utf8"), context);

(async () => {
  const waits = [];
  const waitUntil = (p) => waits.push(p);
  if ("push" in input) {
    const data = input.push === null ? null : { json: () => JSON.parse(input.push) };
    handlers.push({ data, waitUntil });
  }
  if (input.click) {
    handlers.notificationclick({
      notification: { data: input.click, close: () => (out.closed += 1) },
      waitUntil,
    });
  }
  await Promise.all(waits);
  process.stdout.write(JSON.stringify(out));
})().catch((e) => {
  process.stdout.write(JSON.stringify({ error: String((e && e.stack) || e) }));
  process.exit(1);
});
