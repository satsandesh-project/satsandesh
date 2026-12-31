// The Week 12 gate: the speaker's cards, end to end. The speaker's page and each listener's page are headless
// Chrome on this laptop (pages from this branch via `reflex run`); the gateway, the real translation service
// (IndicTrans2) and the real render service (IndicTrans2 en->indic + Piper voices) are on the shared server,
// reached through an SSH tunnel; the stream is real HLS, published by ffmpeg on the server (a tone).
// Usage: node drive_w12.mjs <step>   (steps: main | renderdown | late) ; results go to results_w12_<step>.json
import { spawn } from "node:child_process";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

const HERE = new URL(".", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const APP = "http://localhost:3010";
const people = JSON.parse(readFileSync(HERE + "people12.json", "utf8"));
const CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe";
mkdirSync(HERE + "shots12", { recursive: true });
const step = process.argv[2] || "main";
const results = { step, started_at: new Date().toISOString(), cards: [] };

class Browser {
  constructor(name, port) { this.name = name; this.port = port; this.seq = 0; this.waiting = new Map(); this.errors = []; }
  async start() {
    const args = ["--headless=new", `--remote-debugging-port=${this.port}`, "--autoplay-policy=no-user-gesture-required",
      "--no-first-run", `--user-data-dir=${HERE}profile12-${this.name}`, "about:blank"];
    this.proc = spawn(CHROME, args, { stdio: "ignore" });
    for (let i = 0; i < 150; i++) {
      try {
        const v = await (await fetch(`http://127.0.0.1:${this.port}/json/version`)).json();
        this.ws = new WebSocket(v.webSocketDebuggerUrl);
        await new Promise((ok, no) => ((this.ws.onopen = ok), (this.ws.onerror = no)));
        this.ws.onmessage = (m) => {
          const d = JSON.parse(m.data);
          if (d.id) {
            const w = this.waiting.get(d.id); this.waiting.delete(d.id);
            d.error ? w.reject(new Error(w.method + ": " + d.error.message)) : w.resolve(d.result);
          } else if (d.method === "Runtime.exceptionThrown") {
            this.errors.push(d.params.exceptionDetails.exception?.description?.slice(0, 200));
          } else if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") {
            this.errors.push(d.params.args.map((a) => a.value ?? a.description).join(" ").slice(0, 200));
          }
        };
        return v.Browser;
      } catch { await sleep(200); }
    }
    throw new Error(this.name + ": chrome did not answer");
  }
  send(method, params = {}, sessionId) {
    return new Promise((resolve, reject) => {
      const id = ++this.seq; this.waiting.set(id, { resolve, reject, method });
      this.ws.send(JSON.stringify({ id, method, params, sessionId }));
    });
  }
  async page(name) {
    const { browserContextId } = await this.send("Target.createBrowserContext");
    const { targetId } = await this.send("Target.createTarget", { url: "about:blank", browserContextId });
    const { sessionId } = await this.send("Target.attachToTarget", { targetId, flatten: true });
    for (const d of ["Page", "Runtime"]) await this.send(d + ".enable", {}, sessionId);
    await this.send("Emulation.setDeviceMetricsOverride", { width: 420, height: 1300, deviceScaleFactor: 1, mobile: false }, sessionId);
    await this.send("Emulation.setFocusEmulationEnabled", { enabled: true }, sessionId);
    return { name, sessionId, b: this };
  }
  stop() { try { this.ws.close(); } catch {} this.proc.kill(); }
}

const ev = async (p, expression) => {
  const r = await p.b.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true }, p.sessionId);
  if (r.exceptionDetails) throw new Error(p.name + ": " + r.exceptionDetails.exception?.description);
  return r.result.value;
};
async function waitFor(p, expression, ms = 30000, every = 150) {
  const end = Date.now() + ms;
  while (Date.now() < end) { try { const v = await ev(p, expression); if (v) return v; } catch {} await sleep(every); }
  const text = await ev(p, "document.body.innerText").catch(() => "");
  throw new Error(`${p.name}: timed out on ${expression}\n--- page says:\n${text.slice(0, 900)}`);
}
const goto = async (p, url) => { await p.b.send("Page.navigate", { url }, p.sessionId); await waitFor(p, "document.readyState === 'complete'", 90000); };
const mouse = (p, type, at) => p.b.send("Input.dispatchMouseEvent", { type, x: at.x, y: at.y, button: "left", clickCount: 1 }, p.sessionId);
const tapAt = async (p, at) => { await mouse(p, "mousePressed", at); await mouse(p, "mouseReleased", at); };
const centreOf = (p, finder) => ev(p, `(() => { const b = (${finder})(); if (!b) return null; b.scrollIntoView({block:'center'});
  const r = b.getBoundingClientRect(); return {x: r.x + r.width/2, y: r.y + r.height/2, h: Math.round(r.height)}; })()`);
const buttonCentre = (p, words) => centreOf(p, `() => [...document.querySelectorAll('button')].find(b => b.innerText.includes(${JSON.stringify(words)}))`);
const click = async (p, words) => { const at = await buttonCentre(p, words); if (!at) throw new Error(p.name + ": no button " + words); await tapAt(p, at); return at; };
const shot = async (p, name) => { const { data } = await p.b.send("Page.captureScreenshot", { format: "png" }, p.sessionId); writeFileSync(HERE + "shots12/" + name + ".png", Buffer.from(data, "base64")); };
const body = (p) => ev(p, "document.body.innerText");

// --- the speaker's box ----------------------------------------------------------------------------------
const blockOf = (text) => `(() => { const hit = [...document.querySelectorAll('div')].filter(d => d.innerText.startsWith(${JSON.stringify(text)}) && d.querySelector('button'));
  hit.sort((a, b) => a.innerText.length - b.innerText.length); return hit[0] || null; })`;
const blockText = (p, text) => ev(p, `(() => { const b = (${blockOf(text)})(); return b ? b.innerText : null; })()`);
const blockButtonCentre = (p, text, words) => centreOf(p, `() => { const b = (${blockOf(text)})(); return b && [...b.querySelectorAll('button')].find(x => x.innerText.includes(${JSON.stringify(words)})); }`);

async function signInSpeaker(p) {
  await goto(p, APP + "/satsang-queue");
  await waitFor(p, "!!document.getElementById('queue-token')", 90000);
  await sleep(1500);
  await ev(p, `document.getElementById('queue-token').value = ${JSON.stringify(people.speaker.token)}`);
  await click(p, "Sign in");
  await waitFor(p, "!!document.getElementById('cards-text')", 60000);
}

async function listener(who, port, label) {
  const br = new Browser(label, port);
  await br.start();
  const p = await br.page(label);
  await goto(p, APP + "/favicon.ico");
  await ev(p, `localStorage.setItem('satsandesh_my_id', ${JSON.stringify(people[who].id)}); localStorage.setItem('sat_prefs', JSON.stringify({lang: '${who === "te2" ? "te" : who}', locked: true}))`);
  await goto(p, APP + "/satsang/" + people.session);
  await waitFor(p, "[...document.querySelectorAll('button')].some(b => b.innerText.includes('▶'))", 90000);
  const tap = await buttonCentre(p, "▶");
  await tapAt(p, tap);
  const heard = await waitFor(p, "(() => { const a = document.getElementById('satsang-audio'); return a && a.currentTime > 1 ? a.currentTime : 0; })()", 120000).catch(() => null);
  return { br, p, label, heard_stream: !!heard };
}

// what a listener's page shows right now as "the card" (the polite live region), or null
const SEE = `(() => { const el = document.querySelector('[role="status"][aria-live="polite"]'); if (!el) return null;
  if (!el.innerText.trim()) return null;
  const para = el.querySelector('[lang]'); const bs = [...el.querySelectorAll('button')].map(b => b.innerText);
  return { text: el.innerText.replace(/\\n+/g, ' | '), lang: para ? para.getAttribute('lang') : null, buttons: bs }; })()`;

// Watch a set of listeners for up to maxMs after `t0`; record when each first saw a card, and every change.
async function watch(listeners, t0, maxMs, stopWhen) {
  const out = Object.fromEntries(listeners.map((l) => [l.label, { first_seen_s: null, changes: [] }]));
  const last = {};
  while (Date.now() - t0 < maxMs) {
    for (const l of listeners) {
      const v = await ev(l.p, SEE).catch(() => null);
      const key = JSON.stringify(v);
      if (key !== last[l.label]) {
        last[l.label] = key;
        const at_s = Math.round((Date.now() - t0) / 100) / 10;
        out[l.label].changes.push({ at_s, sees: v });
        if (v && out[l.label].first_seen_s === null) out[l.label].first_seen_s = at_s;
      }
    }
    if (stopWhen && stopWhen(out)) break;
    await sleep(600);
  }
  return out;
}

async function makeAndShow(speaker, listeners, { text, lang, label, watchMs = 45000 }) {
  const rec = { label, text, source_language_chosen: lang || "(speaker's own: Telugu)" };
  await ev(speaker, `(() => { const t = document.getElementById('cards-text'); t.value = ${JSON.stringify(text)};
    document.getElementById('cards-lang').value = ${JSON.stringify(lang || "")}; })()`);
  const made = Date.now();
  await click(speaker, "Prepare the card");
  await waitFor(speaker, `!!(${blockOf(text)})()`, 15000);
  rec.card_in_speakers_list_s = Math.round((Date.now() - made) / 100) / 10;
  // wait until nothing in the card is still being translated (or give up after 90 s: a degraded card is a finding)
  let t = null;
  for (let i = 0; i < 180; i++) {
    t = await blockText(speaker, text);
    if (t && t.includes("Ready to show") && !t.includes("still being translated")) break;
    await sleep(500);
  }
  rec.seconds_until_ready_for_speaker = Math.round((Date.now() - made) / 100) / 10;
  rec.speakers_view_of_the_card = t;
  await shot(speaker, `${label}-speaker-ready`);
  const at = await blockButtonCentre(speaker, text, "Show to listeners");
  if (!at) { rec.error = "no Show button"; return rec; }
  const t0 = Date.now();
  await tapAt(speaker, at);
  rec.watch = await watch(listeners, t0, watchMs, (o) => Object.values(o).every((x) => x.first_seen_s !== null) && Date.now() - t0 > 25000);
  for (const l of listeners) await shot(l.p, `${label}-${l.label}`);
  return rec;
}

const RESULT = HERE + `results_w12_${step}.json`;
const save = () => writeFileSync(RESULT, JSON.stringify(results, null, 1));

(async () => {
  const speakerBr = new Browser("speaker", 9331);
  await speakerBr.start();
  const speaker = await speakerBr.page("speaker");
  await signInSpeaker(speaker);
  results.speaker_page_first_text = (await body(speaker)).split("\n").filter(Boolean).slice(0, 14);
  await shot(speaker, "speaker-box");
  const te = await listener("te", 9332, "telugu_listener");
  const hi = await listener("hi", 9333, "hindi_listener");
  results.listeners = [{ who: te.label, heard_stream: te.heard_stream }, { who: hi.label, heard_stream: hi.heard_stream }];
  const both = [te, hi];

  if (step === "main") {
    const set = [
      { label: "c1_english_short", lang: "en", text: "Be steady in action, free from desire." },
      { label: "c2_telugu_default", lang: "", text: "ఈ రోజు భగవద్గీత పన్నెండవ అధ్యాయం చదువుదాం." },
      { label: "c3_hindi", lang: "hi", text: "आज का श्लोक: कर्म करो, फल की चिंता मत करो।" },
      { label: "c4_sanskrit_as_typed", lang: "sa", text: "कर्मण्येवाधिकारस्ते मा फलेषु कदाचन।" },
      { label: "c5_english_long", lang: "en", text: "The mind is restless and hard to control, but with steady practice and detachment it can be trained, and a trained mind is a friend." },
    ];
    for (const c of set) {
      results.cards.push(await makeAndShow(speaker, both, c));
      save();
      await sleep(11000); // the gateway allows one show every 10 s
    }
    // sound on a tap, for the last translated card that has it, on the Telugu listener
    const state = () => ev(te.p, "JSON.stringify(window.satsangCards.status())");
    results.sound = { before_tap: JSON.parse(await state()).card };
    const tapAtSound = await buttonCentre(te.p, "▶ ");
    if (tapAtSound && (await ev(te.p, SEE))?.buttons?.length) {
      const at = await centreOf(te.p, `() => document.querySelector('[role="status"][aria-live="polite"] button')`);
      if (at) { await tapAt(te.p, at); await sleep(1500); results.sound.after_tap = JSON.parse(await state()).card; }
    }
    // the card comes down by itself: watch the last one to the end of its two minutes
    if (!process.env.QUICK) {
      const t1 = Date.now();
      results.last_card_expiry = await watch(both, t1, 150000, (o) => Object.values(o).every((x) => x.changes.length && x.changes[x.changes.length - 1].sees === null));
    }
    // take-down: show one more, then clear it from the speaker's page
    const c6 = "Silence is also a teaching.";
    const rec = await makeAndShow(speaker, both, { label: "c6_taken_down", lang: "en", text: c6, watchMs: 30000 });
    const at = await blockButtonCentre(speaker, c6, "Take it down");
    const tClear = Date.now();
    if (at) await tapAt(speaker, at);
    rec.after_take_down = await watch(both, tClear, 30000, (o) => Object.values(o).every((x) => x.changes.length && x.changes[x.changes.length - 1].sees === null));
    results.cards.push(rec);
  }

  if (step === "renderdown") {
    const F = "-p cap12 --env-file _cap12.env -f docker-compose.yml -f docker-compose.ai.yml -f docker-compose.satsang.yml -f infra/satsang/docker-compose.gate.yml";
    const onServer = (cmd) => new Promise((ok) => { const c = spawn("ssh", ["-o", "BatchMode=yes", "satsandesh@10.110.11.31", `cd ~/veerendra/_cap12 && ${cmd}`], { stdio: "ignore" }); c.on("exit", ok); });
    await onServer(`docker compose ${F} stop render`);
    results.render_stopped_at = new Date().toISOString();
    const text = "Patience is the root of peace.";
    await ev(speaker, `(() => { document.getElementById('cards-text').value = ${JSON.stringify(text)}; document.getElementById('cards-lang').value = 'en'; })()`);
    const made = Date.now();
    await click(speaker, "Prepare the card");
    await waitFor(speaker, `!!(${blockOf(text)})()`, 15000);
    await sleep(8000);
    results.speakers_view_8s_after_making = await blockText(speaker, text);
    const at = await blockButtonCentre(speaker, text, "Show to listeners");
    const t0 = Date.now();
    await tapAt(speaker, at);
    results.render_down_card = { text, watch: await watch(both, t0, 80000) };
    results.speakers_view_80s_after_show = await blockText(speaker, text);
    await onServer(`docker compose ${F} start render`);
    results.render_started_at = new Date().toISOString();
    const t1 = Date.now();
    results.after_render_back = await watch(both, t1, 150000);
    results.speakers_view_at_end = await blockText(speaker, text);
    await shot(te.p, "renderdown-telugu-end"); await shot(hi.p, "renderdown-hindi-end");
  }

  if (step === "late") {
    const text = "Every breath is a new beginning.";
    const card = await makeAndShow(speaker, [te], { text, lang: "en", label: "late_card", watchMs: 45000 });
    results.cards.push(card);
    const t0 = Date.now();
    const late = await listener("te2", 9334, "late_telugu_listener");
    results.late_joiner = { page_open_to_play_tap_s: Math.round((Date.now() - t0) / 100) / 10 };
    const t1 = Date.now();
    results.late_joiner.watch = await watch([late], t1, 20000, (o) => Object.values(o).every((x) => x.first_seen_s !== null));
    results.late_joiner.card_state_at_20s = await ev(late.p, "JSON.stringify(window.satsangCards.status())");
    await shot(late.p, "late-joiner");
    late.br.stop();
  }

  results.page_errors = { speaker: speakerBr.errors, telugu: te.br.errors, hindi: hi.br.errors };
  save();
  speakerBr.stop(); te.br.stop(); hi.br.stop();
  console.log("done", RESULT);
  process.exit(0);
})().catch((e) => { console.error("FAILED", e.message); results.failed = e.message; save(); process.exit(1); });
