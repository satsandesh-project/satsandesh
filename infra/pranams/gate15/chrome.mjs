// A small driver for headless Chrome over its debugging port. `extra` is more Chrome switches, for
// example the file Chrome's fake microphone plays.
import { spawn } from "node:child_process";
import { writeFileSync, mkdtempSync } from "node:fs";
import path from "node:path";

export const APP = "http://localhost:3010";
export const API = "http://localhost:18480"; // the gate's Caddy, through an SSH tunnel
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function open(dir, port = 9341, extra = []) {
  const profile = mkdtempSync(path.join(dir, "chrome-"));
  const chrome = spawn(
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
     "--no-first-run", "--mute-audio", "--use-fake-device-for-media-stream",
     "--use-fake-ui-for-media-stream", ...extra, "about:blank"],
    { stdio: "ignore" }
  );
  let ws, nextId = 0;
  const waiting = new Map();
  const errors = [];
  for (let i = 0; i < 100 && !ws; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((t) => t.type === "page");
      if (page) {
        ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((r, j) => ((ws.onopen = r), (ws.onerror = j)));
      }
    } catch (e) {}
    if (!ws) await sleep(200);
  }
  if (!ws) throw new Error("Chrome did not answer");
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.method === "Runtime.exceptionThrown") {
      errors.push(msg.params.exceptionDetails.exception?.description?.slice(0, 200));
    }
    if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      errors.push((msg.params.entry.text + " " + (msg.params.entry.url || "")).slice(0, 200));
    }
    const w = waiting.get(msg.id);
    if (!w) return;
    waiting.delete(msg.id);
    msg.error ? w.reject(new Error(msg.error.message)) : w.resolve(msg.result);
  };
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++nextId;
      waiting.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Log.enable");

  const js = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "js");
    return r.result.value;
  };
  const until = async (expression, what, ms = 90000) => {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      try {
        if (await js(expression)) return;
      } catch (e) {}
      await sleep(250);
    }
    throw new Error("never happened: " + what);
  };
  const size = (width, height, mobile) =>
    send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
  const go = async (route) => {
    await send("Page.navigate", { url: APP + route });
    await sleep(800);
  };
  const centre = async (finder, what) => {
    await until(`!!(${finder})`, what);
    await js(`(${finder}).scrollIntoView({block: "center", behavior: "instant"})`);
    await sleep(300);
    return js(
      `(() => { const r = (${finder}).getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`
    );
  };
  // a real mouse press, so the browser counts it as the person's own
  const mouse = (type, at) =>
    send("Input.dispatchMouseEvent", { type, ...at, button: "left", clickCount: 1 });
  const tap = async (finder, what) => {
    const at = await centre(finder, what);
    await mouse("mousePressed", at);
    await sleep(60);
    await mouse("mouseReleased", at);
    await sleep(500);
  };
  const shot = async (name, full = false) => {
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: full });
    writeFileSync(path.join(dir, `${name}.png`), Buffer.from(r.data, "base64"));
  };
  const close = () => chrome.kill();
  return { send, js, until, size, go, centre, mouse, tap, shot, close, errors };
}
