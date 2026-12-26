// A very small Chrome DevTools driver for gate_week13.mjs: one headless Chrome per "phone", its own
// profile, a 390 x 844 touch screen. Needs Node 22+ (built-in WebSocket) and a local Chrome.
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

const CHROME = process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";

export class Phone {
  constructor(name, port, dir) {
    Object.assign(this, { name, port, dir, seq: 0, waiting: new Map(), errors: [], net: [] });
  }

  async start() {
    const args = ["--headless=new", `--remote-debugging-port=${this.port}`, "--no-first-run", "--hide-scrollbars",
      `--user-data-dir=${this.dir}/profile-${this.name}`, "about:blank"];
    this.proc = spawn(CHROME, args, { stdio: "ignore" });
    for (let i = 0; ; i++) {
      try {
        const v = await (await fetch(`http://127.0.0.1:${this.port}/json/version`)).json();
        this.ws = new WebSocket(v.webSocketDebuggerUrl);
        await new Promise((ok, no) => ((this.ws.onopen = ok), (this.ws.onerror = no)));
        break;
      } catch (e) {
        if (i > 150) throw new Error(this.name + ": chrome did not answer");
        await sleep(200);
      }
    }
    this.ws.onmessage = (m) => this.onMessage(JSON.parse(m.data));
    const { browserContextId } = await this.raw("Target.createBrowserContext");
    const { targetId } = await this.raw("Target.createTarget", { url: "about:blank", browserContextId });
    this.session = (await this.raw("Target.attachToTarget", { targetId, flatten: true })).sessionId;
    for (const d of ["Page", "Runtime", "DOM", "Network"]) await this.send(d + ".enable");
    await this.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await this.send("Emulation.setTouchEmulationEnabled", { enabled: true });
  }

  onMessage(d) {
    if (d.id) {
      const w = this.waiting.get(d.id);
      this.waiting.delete(d.id);
      if (d.error) w.reject(new Error(w.method + ": " + d.error.message));
      else w.resolve(d.result);
      return;
    }
    const p = d.params;
    if (d.method === "Runtime.exceptionThrown") this.errors.push(String(p.exceptionDetails.exception?.description).slice(0, 200));
    if (d.method === "Network.requestWillBeSent") {
      this.net.push({ id: p.requestId, method: p.request.method, url: p.request.url, at: Date.now() });
    }
    if (d.method === "Network.responseReceived") {
      const r = this.net.find((x) => x.id === p.requestId);
      if (r) r.status = p.response.status;
    }
    if (d.method === "Network.loadingFinished") {
      const r = this.net.find((x) => x.id === p.requestId);
      if (r) r.done = true;
    }
  }

  raw(method, params = {}, sessionId) {
    return new Promise((resolve, reject) => {
      const id = ++this.seq;
      this.waiting.set(id, { resolve, reject, method });
      this.ws.send(JSON.stringify({ id, method, params, sessionId }));
    });
  }

  send(method, params) {
    return this.raw(method, params, this.session);
  }

  async eval(expr) {
    const r = await this.send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "eval failed");
    return r.result.value;
  }

  async go(url) {
    await this.send("Page.navigate", { url });
    await sleep(1000);
  }

  async until(expr, what, ms = 60000) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      try {
        if (await this.eval(expr)) return;
      } catch (e) {}
      await sleep(100);
    }
    throw new Error(`${this.name}: timed out waiting for ${what}`);
  }

  waitFor(sel, ms) {
    return this.until(`!!document.querySelector(${JSON.stringify(sel)})`, sel, ms);
  }

  async click(sel) {
    await this.waitFor(sel);
    await this.eval(`document.querySelector(${JSON.stringify(sel)}).click()`);
    await sleep(150);
  }

  async type(sel, text) {
    await this.waitFor(sel);
    await this.eval(`document.querySelector(${JSON.stringify(sel)}).focus()`);
    await this.send("Input.insertText", { text });
    await sleep(100);
  }

  async setFile(sel, path) {
    await this.waitFor(sel);
    const { root } = await this.send("DOM.getDocument", { depth: 0 });
    const { nodeId } = await this.send("DOM.querySelector", { nodeId: root.nodeId, selector: sel });
    await this.send("DOM.setFileInputFiles", { files: [path], nodeId });
  }

  async body(request) {
    const r = await this.send("Network.getResponseBody", { requestId: request.id });
    return JSON.parse(r.body);
  }

  text() {
    return this.eval("document.body.innerText");
  }

  async shot(name) {
    const { data } = await this.send("Page.captureScreenshot", { format: "png" });
    writeFileSync(`${this.dir}/shots/${name}.png`, Buffer.from(data, "base64"));
  }

  throttle(on) {
    // About a weak 3G connection: 400 ms added to every round trip, 400 kbit/s each way.
    const rate = on ? 50_000 : -1;
    return this.send("Network.emulateNetworkConditions", {
      offline: false, latency: on ? 400 : 0, downloadThroughput: rate, uploadThroughput: rate,
    });
  }

  stop() {
    try { this.ws.close(); } catch (e) {}
    this.proc?.kill();
  }
}
