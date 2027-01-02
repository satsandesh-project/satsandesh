// Runs the voice widget (elder_app/voice_command.py's script) for real under Node, with a tiny fake
// page, a fake microphone, a fake clock and a scripted gateway. Reads {script, local, replies,
// scenario, ...} as JSON on stdin; prints {result, calls, spoken, local} as JSON.
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));

class FakeNode {
  constructor(tag) {
    this.tag = tag; this.style = {}; this.children = []; this.attrs = {}; this.listeners = {};
    this._text = "";
  }
  appendChild(child) { this.children.push(child); return child; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); }
  fire(name, event) {
    const e = Object.assign({ preventDefault() {}, key: "" }, event || {});
    (this.listeners[name] || []).forEach((fn) => fn(e));
  }
  set innerHTML(v) { this.children = []; this._text = ""; }
  get innerHTML() { return ""; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(" "); }
}

const local = Object.assign({}, input.local);
const calls = [], groupCalls = [], spoken = [], timers = [];
let clock = 1000, timerId = 0;
const replies = (input.replies || []).slice();
const body = new FakeNode("body");
const audioChunks = [];

const ctx = {
  console, JSON, Math, Number, Object, Array, String, Float32Array, Uint8Array, DataView, Promise,
  Error, btoa: (s) => Buffer.from(s, "binary").toString("base64"), location: { pathname: input.path || "/" },
  localStorage: {
    getItem: (k) => (k in local ? local[k] : null),
    setItem: (k, v) => { local[k] = String(v); },
  },
  Date: { now: () => clock },
  setTimeout: (fn, ms) => { timers.push({ fn, ms, id: ++timerId }); return timerId; },
  clearTimeout: (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); },
  setInterval: () => 0,
  document: {
    body, readyState: "complete", addEventListener() {},
    createElement: (tag) => new FakeNode(tag),
  },
  SpeechSynthesisUtterance: function (text) { this.text = text; },
  fetch: async (url, opts) => {
    opts = opts || {};
    const call = {
      url, method: opts.method || "GET", auth: (opts.headers || {}).Authorization,
      type: (opts.headers || {})["Content-Type"],
      json: typeof opts.body === "string" ? JSON.parse(opts.body) : null,
      bytes: opts.body && typeof opts.body !== "string" ? Array.from(opts.body.slice(0, 44)) : null,
    };
    if (url.endsWith("/circles")) {  // the person's groups: asked on every command, kept apart
      groupCalls.push(call);
      if (input.groups === "down") throw new Error("network down");
      return { ok: true, status: 200, json: async () => input.groups || [] };
    }
    calls.push(call);
    const r = replies.shift() || { status: 200, body: {} };
    if (r.status === 0) throw new Error("network down");
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  },
};
ctx.window = ctx;
ctx.speechSynthesis = { cancel() {}, speak: (u) => spoken.push(u) };
let stopped = 0, grantMic = null;
const stream = () => ({ getTracks: () => [{ stop() { stopped++; } }] });
ctx.navigator = { mediaDevices: { getUserMedia: async () => {
  if (input.micDenied) throw new Error("denied");
  // slowMic: the permission box is up until the scenario calls h.grant()
  if (input.slowMic) return new Promise((resolve) => { grantMic = () => resolve(stream()); });
  return stream();
} } };
ctx.AudioContext = function () {
  this.sampleRate = 48000;
  this.destination = {};
  this.createMediaStreamSource = () => ({ connect() {}, disconnect() {} });
  this.createScriptProcessor = () => {
    const node = { connect() {}, disconnect() {} };
    audioChunks.push(node);
    return node;
  };
  this.close = () => {};
};
vm.createContext(ctx);

function walk(node, fn) { fn(node); node.children.forEach((c) => walk(c, fn)); }
const helpers = {
  ctx, calls, spoken, timers, local, body,
  tick: async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); },
  fire: (ms) => { timers.filter((t) => t.ms === ms).forEach((t) => { timers.splice(timers.indexOf(t), 1); t.fn(); }); },
  advance: (ms) => { clock += ms; },
  grant: () => grantMic(),
  stopped: () => stopped,
  feed: (seconds) => {  // the microphone hears `seconds` of sound
    const node = audioChunks[audioChunks.length - 1];
    node.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(Math.floor(48000 * seconds)).fill(0.1) } });
  },
  button: (label) => { let found = null; walk(ctx.satVoiceUi.ui.panel, (n) => { if (n.tag === "button" && n.textContent.includes(label)) found = n; }); return found; },
  buttons: () => { const out = []; walk(ctx.satVoiceUi.ui.panel, (n) => { if (n.tag === "button") out.push(n.textContent.trim()); }); return out; },
  panel: () => ctx.satVoiceUi.ui.panel,
  launcher: () => ctx.satVoiceUi.ui.button,
};

(async () => {
  vm.runInContext(input.script, ctx);
  const scenario = vm.runInContext("(async (h) => {" + input.scenario + "})", ctx);
  const result = await scenario(helpers);
  process.stdout.write(JSON.stringify({ result, calls, groupCalls, spoken: spoken.map((u) => [u.text, u.lang]), local }));
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
