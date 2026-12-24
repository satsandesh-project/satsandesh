// Low-bandwidth mode in the chat (CHAT_CONNECT_JS_TEMPLATE in elder_app.py, run for real in jsdom):
// with the data saver on, a voice note is not downloaded until it is tapped. Run by
// tests/test_data_saver.py, which renders the page script into CHAT_JS.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { JSDOM } = require("jsdom");

const SRC = fs.readFileSync(process.env.CHAT_JS, "utf8");
const windows = [];
test.after(() => windows.forEach((w) => w.close()));
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function boot({ saver, count = 3, ui = "en" }) {
  const dom = new JSDOM('<!doctype html><div id="live-chat-messages"></div>', { url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window;
  windows.push(w);
  w.__satUserId = "me";
  w.__satToken = "tok";
  w.__satPrefs = { lang: "te", tts: false, autoplay: true, ui, locked: true };
  // What display_prefs.py defines on every page.
  w.satDataSaver = () => saver;
  w.WebSocket = class { constructor() { this.readyState = 0; } send() {} close() {} };
  let n = 0;
  w.URL.createObjectURL = () => "blob:fake-" + ++n;
  w.HTMLMediaElement.prototype.load = () => {};
  w.played = 0;
  w.HTMLMediaElement.prototype.play = function () { w.played += 1; return Promise.resolve(); };
  w.fetched = [];
  w.fetch = async (url) => {
    w.fetched.push(String(url));
    return { ok: true, status: 200, blob: async () => new w.Blob(["x"], { type: "audio/webm" }), json: async () => ({}) };
  };
  w.eval(SRC);
  w.__satCurrentContactId = "them";
  w.__satConversations = {
    them: Array.from({ length: count }, (_, i) => ({
      id: "m" + i, author_id: "them", target_id: "me", target_type: "user", kind: "voice",
      media_ref: { uri: "media:id" + i, format: "webm_opus", duration_ms: 3000 },
      text: null, transcript: "note " + i, status: "sent", renderings: [],
    })),
  };
  w.__satRenderCurrentThread();
  return w;
}

const loadButtons = (w) => [...w.document.querySelectorAll("[data-load-audio]")];
const audios = (w) => [...w.document.querySelectorAll("audio")];

test("with the saver off nothing changes: every note loads at once and there are no load buttons", async () => {
  const w = boot({ saver: false });
  await wait(150);
  assert.equal(loadButtons(w).length, 0);
  assert.equal(w.fetched.length, 3);
  assert.equal(audios(w).filter((a) => a.src).length, 3);
  assert.equal(audios(w)[0].preload, "auto");
});

test("with the saver on, opening a chat downloads nothing", async () => {
  const w = boot({ saver: true });
  await wait(150);
  assert.equal(w.fetched.length, 0, "no request for any audio");
  assert.equal(loadButtons(w).length, 3);
  assert.ok(audios(w).every((a) => !a.src && a.preload === "none"));
  assert.ok(audios(w).every((a) => a.style.display === "none"), "no empty player to tap");
});

test("tapping one note fetches that note only, shows the player and plays it", async () => {
  const w = boot({ saver: true });
  loadButtons(w)[1].click();
  await wait(150);
  assert.equal(w.fetched.length, 1);
  assert.match(w.fetched[0], /\/media\/id1$/);
  assert.equal(w.played, 1);
  const a = audios(w)[1];
  assert.ok(a.src && a.controls && a.style.display === "");
  assert.ok(!audios(w)[0].src && !audios(w)[2].src, "the others still wait");
});

test("a note already fetched is shown ready when the chat is drawn again, and is not fetched twice", async () => {
  const w = boot({ saver: true });
  loadButtons(w)[0].click();
  await wait(150);
  w.__satRenderCurrentThread();
  await wait(100);
  assert.equal(loadButtons(w).length, 2, "only the two not yet loaded still ask for a tap");
  assert.equal(w.fetched.length, 1);
});

test("a new voice message does not start itself under the saver, though autoplay is on", async () => {
  const w = boot({ saver: true, count: 0 });
  w.__satWs.onmessage({ data: JSON.stringify({ type: "message.new", data: {
    id: "n1", author_id: "them", target_id: "me", target_type: "user", kind: "voice",
    media_ref: { uri: "media:nn", format: "webm_opus", duration_ms: 2000 }, status: "sent", renderings: [],
  } }) });
  await wait(150);
  assert.equal(w.fetched.length, 0);
  assert.equal(w.played, 0);
  assert.equal(loadButtons(w).length, 1);
});

test("the button speaks the reader's language", () => {
  assert.equal(loadButtons(boot({ saver: true, ui: "te" }))[0].textContent, "లోడ్ చేసి ప్లే చేయడానికి నొక్కండి");
  assert.equal(loadButtons(boot({ saver: true, ui: "hi" }))[0].textContent, "लोड करके चलाने के लिए दबाएँ");
  assert.equal(loadButtons(boot({ saver: true, ui: "en" }))[0].textContent, "Tap to load and play");
});
