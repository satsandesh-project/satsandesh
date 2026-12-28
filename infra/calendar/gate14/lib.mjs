// Shared pieces of the Week 14 gate's driver: headless Chrome over the DevTools protocol, the API
// through the SSH tunnel, and the few things that have to run on the server. No npm packages.
//
// Set GATE_DIR (a folder OUTSIDE the repo: Chrome profiles, screenshots, and state.json, which holds
// the throwaway stack's sign-ins) and GATE_HOST (user@server).
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

export const APP = "http://localhost:3010";
export const API = "http://localhost:18140";
export const DIR = process.env.GATE_DIR;
export const HOST = process.env.GATE_HOST;
export const PORTS = { te: 9341, hi: 9342, en: 9343, admin: 9344 };
export const ELDERS = ["te", "hi", "en"];
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const state = () => JSON.parse(readFileSync(path.join(DIR, "state.json"), "utf8"));
export const stamp = () => new Date().toISOString().slice(11, 19) + "Z";
export const log = (...parts) => console.log(stamp(), ...parts);

// --- the server ---------------------------------------------------------------------------------

const DC =
  "cd ~/veerendra/_w14gate && docker compose -p w14 --env-file _w14.env -f docker-compose.yml " +
  "-f docker-compose.ai.yml -f infra/calendar/gate14/docker-compose.gate.yml";

export function ssh(command, input) {
  return execFileSync("ssh", ["-o", "BatchMode=yes", HOST, command], {
    input,
    encoding: "utf8",
    stdio: ["pipe", "pipe", "pipe"],
    maxBuffer: 16 * 1024 * 1024,
  });
}
export const compose = (args, input) => ssh(`${DC} ${args} 2>&1`, input);
export const sql = (query) =>
  ssh(`${DC} exec -T postgres sh -c 'psql -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`, query)
    .split("\n")
    .filter(Boolean);

export async function ready(ms = 120000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      if ((await fetch(API + "/health/ready", { signal: AbortSignal.timeout(3000) })).ok) return;
    } catch (e) {}
    await sleep(1000);
  }
  throw new Error("the gateway never became ready");
}

// --- the API, as the admin or one of the elders -------------------------------------------------

export async function api(who, method, route, body) {
  const s = state();
  const token = who === "admin" ? s.admin_token : s.people[who];
  const r = await fetch(API + route, {
    method,
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(30000),
  });
  const text = await r.text();
  let payload = null;
  try {
    payload = JSON.parse(text);
  } catch (e) {}
  return { status: r.status, body: payload };
}

export const istDay = (offsetDays = 0) =>
  new Date(Date.now() + offsetDays * 86400000 + 330 * 60000).toISOString().slice(0, 10);

export async function managed(id) {
  const r = await api("admin", "GET", `/events/manage?from=${istDay(-3)}&to=${istDay(40)}`);
  return r.body.items.find((e) => e.id === id);
}

export const audioState = (event) =>
  event.languages.map((l) => `${l.language}:${l.has_audio ? "audio" : l.degraded_reason || "none"}`);

export async function makeEvent(name, extra = {}) {
  const r = await api("admin", "POST", "/events", {
    date: istDay(1),
    titles: { en: name, te: `${name} (te)`, hi: `${name} (hi)` },
    reminder_text: `Tomorrow is ${name}. Please come to the prayer hall in the evening.`,
    ...extra,
  });
  if (r.status >= 300) throw new Error(`create ${name}: ${r.status} ${JSON.stringify(r.body)}`);
  return r.body;
}

export async function voiced(id, ms = 180000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const event = await managed(id);
    if (event.languages.filter((l) => l.has_audio).length === 2) return event;
    await sleep(2000);
  }
  throw new Error("no audio in time");
}

export async function publish(id, body = { accept_missing_audio: false }) {
  return api("admin", "POST", `/events/${id}/publish`, body);
}

// --- one Chrome page --------------------------------------------------------------------------

function socket(url, onEvent) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    let nextId = 0;
    const waiting = new Map();
    ws.onerror = reject;
    ws.onmessage = (m) => {
      const msg = JSON.parse(m.data);
      const w = waiting.get(msg.id);
      if (!w) return onEvent?.(msg);
      waiting.delete(msg.id);
      msg.error ? w.reject(new Error(msg.error.message)) : w.resolve(msg.result);
    };
    ws.onopen = () =>
      resolve({
        send: (method, params = {}, sessionId) =>
          new Promise((res, rej) => {
            const id = ++nextId;
            waiting.set(id, { resolve: res, reject: rej });
            ws.send(JSON.stringify({ id, method, params, sessionId }));
          }),
        close: () => ws.close(),
      });
  });
}

export async function browser(who) {
  const port = PORTS[who];
  const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  return socket(version.webSocketDebuggerUrl);
}

export async function page(who) {
  const port = PORTS[who];
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const target = list.find((t) => t.type === "page");
  const errors = [];
  const cdp = await socket(target.webSocketDebuggerUrl, (msg) => {
    if (msg.method === "Runtime.exceptionThrown") {
      errors.push(msg.params.exceptionDetails.exception?.description?.slice(0, 160));
    }
  });
  const send = cdp.send;
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", {
    width: 390, height: 844, deviceScaleFactor: 1, mobile: true,
  });
  // keep every player the page starts, so its currentTime can be watched
  await send("Page.addScriptToEvaluateOnNewDocument", {
    source: `window.__players = [];
      const play = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function () { window.__players.push(this); return play.call(this); };`,
  });

  async function js(expression) {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "js");
    return r.result.value;
  }
  async function until(expression, what, ms = 90000) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      try {
        if (await js(expression)) return;
      } catch (e) {}
      await sleep(250);
    }
    await shot(`failed-${who}`);
    throw new Error(`never happened (${who}): ${what}`);
  }
  async function go(route) {
    await send("Page.navigate", { url: APP + route });
    await sleep(800);
  }
  // a real mouse tap, so the browser counts it as the person's own
  async function tap(finder, what) {
    await until(`!!(${finder})`, what);
    await js(`(${finder}).scrollIntoView({block: "center", behavior: "instant"})`);
    await sleep(300);
    const box = await js(
      `(() => { const r = (${finder}).getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`
    );
    for (const type of ["mousePressed", "mouseReleased"]) {
      await send("Input.dispatchMouseEvent", { type, ...box, button: "left", clickCount: 1 });
    }
    await sleep(400);
  }
  async function shot(name) {
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    writeFileSync(path.join(DIR, `${name}.png`), Buffer.from(r.data, "base64"));
  }
  return { send, js, until, go, tap, shot, errors, close: cdp.close };
}

export const button = (text) =>
  `[...document.querySelectorAll("button")].find((b) => b.textContent.includes(${JSON.stringify(text)}))`;

// What this browser's service worker has shown for one event.
export async function notices(p, id) {
  return p.js(`navigator.serviceWorker.ready.then((r) => r.getNotifications()).then((all) => all
    .filter((n) => n.data && n.data.url === "/calendar/${id}")
    .map((n) => ({ title: n.title, body: n.body, url: n.data.url })))`);
}

export async function counts(id) {
  const out = {};
  for (const who of ELDERS) {
    const p = await page(who);
    out[who] = (await notices(p, id)).length;
    p.close();
  }
  return out;
}

// Watch all three browsers once a second and remember every notification ever seen, so one that is
// closed or replaced is still counted. seen[who][id] is a Map of shown-at time -> first seen.
export async function watcher() {
  const pages = {};
  for (const who of ELDERS) pages[who] = await page(who);
  const seen = { te: {}, hi: {}, en: {} };
  let on = true;
  const loop = (async () => {
    while (on) {
      for (const who of ELDERS) {
        const all = await pages[who].js(`navigator.serviceWorker.ready.then((r) => r.getNotifications())
          .then((n) => n.map((x) => ({ at: x.timestamp, url: (x.data && x.data.url) || "", title: x.title })))`);
        for (const n of all) {
          const id = n.url.split("/").pop();
          seen[who][id] ??= new Map();
          if (!seen[who][id].has(n.at)) {
            seen[who][id].set(n.at, { at: n.at, firstSeen: Date.now(), title: n.title });
          }
        }
      }
      await sleep(1000);
    }
  })();
  return {
    count: (who, id) => seen[who][id]?.size || 0,
    counts: (id) => Object.fromEntries(ELDERS.map((who) => [who, seen[who][id]?.size || 0])),
    first: (who, id) => [...(seen[who][id]?.values() || [])][0],
    stop: async () => {
      on = false;
      await loop;
      for (const who of ELDERS) pages[who].close();
    },
  };
}
