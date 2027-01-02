// The Week 15 gate's screen round: three elders and a moderator, each in their own headless Chrome,
// against the gate stack. The Telugu elder's "microphone" is Chrome playing a synthetic voice file.
//
//   node drive_w15.mjs <people.json> <voice.wav> <voice ms> <shots dir>
//
// The pages are the elder app run on this machine (localhost:3010) with GATEWAY_PUBLIC_URL at the
// tunnel (localhost:18480). people.json is seed_w15.py's and holds throwaway test tokens.
import { readFileSync, mkdirSync } from "node:fs";
import path from "node:path";
import { open, sleep } from "./chrome.mjs";

const [peopleFile, voiceFile, voiceMs, shots] = process.argv.slice(2);
const P = JSON.parse(readFileSync(peopleFile, "utf8"));
mkdirSync(shots, { recursive: true });

// every <audio> the page makes, so that currentTime can be read
const HOOK = `window.__audios = []; { const A = window.Audio;
  window.Audio = function (...a) { const x = new A(...a); window.__audios.push(x); return x; }; }`;
const position = "Math.max(0, ...window.__audios.map((a) => a.currentTime))";

async function browser(port, key, lang, route, extra = []) {
  const b = await open(shots, port, extra);
  await b.send("Page.addScriptToEvaluateOnNewDocument", { source: HOOK });
  await b.size(390, 844, true);
  await b.go("/");
  if (key) {
    await b.js(`localStorage.setItem("satsandesh_my_id", "${P[key].id}");
      localStorage.setItem("sat_prefs", JSON.stringify({ lang: "${lang}", locked: true })); true`);
  }
  await b.go(route);
  return b;
}

const visible = (finder) => `(() => { const e = ${finder}; return !!e && !e.closest("[hidden]"); })()`;
const tiles = `[...document.querySelectorAll(".pw-tile[data-tile]")].filter((t) => t.textContent.includes("లక్ష్మీదేవి"))`;

let t0 = Date.now();
const clock = (label) => {
  console.log(`  ${((Date.now() - t0) / 1000).toFixed(1).padStart(6)} s  ${label}`);
  t0 = Date.now();
};
const opened = [];
try {
  // One announcement has been posted beforehand (scenario.py announce).
  const te = await browser(9351, "te", "te", "/pranam-wall", [
    `--use-file-for-fake-audio-capture=${path.resolve(voiceFile)}%noloop`,
  ]);
  opened.push(te);
  const hi = await browser(9352, "hi", "hi", "/pranam-wall");
  const en = await browser(9353, "en", "en", "/pranam-wall");
  const mod = await browser(9354, null, "en", "/pranam-review");
  opened.push(hi, en, mod);
  await te.until(`document.querySelectorAll(".pw-card").length > 0`, "the card");
  console.log("  Telugu elder (in both circles) sees cards:", await te.js(`document.querySelectorAll(".pw-card").length`));
  await te.shot("1-te-card");
  await hi.until(`document.querySelectorAll(".pw-card").length > 0`, "the Hindi card");
  await mod.until(`!!document.querySelector("#pranam-token")`, "the sign-in page");
  await mod.js(`document.querySelector("#pranam-token").value = ${JSON.stringify(P.mod.token)}`);
  await mod.tap(`document.querySelector('[data-act="sign_in"]')`, "sign in");

  const record = `document.querySelector('.pw-card [data-act="record"]')`;
  const first = (name) => `document.querySelector('.pw-card [data-act="${name}"]')`;
  t0 = Date.now();
  await te.tap(record, "tap to start");
  await te.until(`${record}.classList.contains("pw-live")`, "recording");
  clock("elder: tapped, recording");
  await sleep(Number(voiceMs) + 800);
  await te.tap(record, "tap to stop");
  await te.until(visible(first("send")), "the draft");
  clock("elder: stopped, the draft is on the screen");
  await te.until(`${position} > 0.5`, "hearing it back", 15000).catch(async () => {
    await te.tap(first("hear"), "hear it");
    await te.until(`${position} > 0.5`, "hearing it back", 15000);
  });
  console.log("  elder heard it back, currentTime:", (await te.js(position)).toFixed(2));
  await te.shot("2-te-draft");
  await sleep(Number(voiceMs));
  t0 = Date.now();
  await te.tap(first("send"), "send");
  await te.until(visible(`document.querySelector(".pw-card .pw-mine")`), "my own tile");
  const sentAt = Date.now();
  clock("elder: sent, own tile shown");
  console.log("  own tile says:", await te.js(`document.querySelector(".pw-card .pw-mine .pw-state").textContent`));
  await te.shot("3-te-sent");

  await sleep(16000); // one refresh of the others' walls
  console.log("  before approval, her voice on the Hindi wall:", await hi.js(`${tiles}.length`),
    "| on the English wall:", await en.js(`${tiles}.length`));

  const mine = `[...document.querySelectorAll("#pranam-review [data-card]")].find((c) => c.textContent.includes("లక్ష్మీదేవి"))`;
  await mod.until(`!!(${mine})`, "it on the moderator's page", 600000);
  console.log(`  ${((Date.now() - sentAt) / 1000).toFixed(1)} s after sending: on the moderator's page (her screen was also watched for 16 s)`);
  console.log("  the moderator reads:", await mod.js(`(${mine}).innerText.replace(/\\n+/g, " | ")`));
  console.log("  approve off before playing:", await mod.js(`(${mine}).querySelector('[data-act="voice_words"]').disabled`));
  await mod.shot("4-mod-waiting");
  t0 = Date.now();
  await mod.tap(`(${mine}).querySelector('[data-act="play"]')`, "play");
  await mod.until(`${position} > 0.5`, "playing");
  console.log("  moderator hears it, currentTime:", (await mod.js(position)).toFixed(2));
  await mod.until(`!(${mine}).querySelector('[data-act="voice_words"]').disabled`, "played to the end", 60000);
  clock("moderator: played to the end");
  await mod.tap(`(${mine}).querySelector('[data-act="voice_words"]')`, "approve");
  await mod.until(`!(${mine})`, "approved");
  const approvedAt = Date.now();
  clock("moderator: approved voice and words");
  await mod.shot("5-mod-approved");

  for (const [b, name] of [[hi, "Hindi"], [en, "English"]]) {
    await b.until(`${tiles}.length === 1`, `her tile on the ${name} wall`, 60000);
    console.log(`  ${((Date.now() - approvedAt) / 1000).toFixed(1)} s after approval: on the ${name} elder's wall`);
    await b.js(`window.__audios.forEach((a) => a.pause()); true`);
    await b.tap(`${tiles}[0].querySelector('[data-act="play"]')`, "play the voice");
    await b.until(`${position} > 0.5`, "it plays", 15000);
    const a = await b.js(position);
    await sleep(700);
    console.log(`  it plays there: currentTime ${a.toFixed(2)} -> ${(await b.js(position)).toFixed(2)}`);
    console.log("  the tile reads:", await b.js(`${tiles}[0].innerText.replace(/\\n+/g, " | ")`));
    await b.shot(`6-${name.toLowerCase()}-wall`);
  }
  for (const b of opened) if (b.errors.length) console.log("  browser errors:", JSON.stringify(b.errors));
  console.log("  browser errors in all four:", opened.reduce((n, b) => n + b.errors.length, 0));
} catch (e) {
  console.log("  FAILED:", e.message);
  let n = 0;
  for (const b of opened) await b.shot(`failed-${n++}`).catch(() => {});
  process.exitCode = 1;
} finally {
  for (const b of opened) b.close();
  setTimeout(() => process.exit(), 500);
}
