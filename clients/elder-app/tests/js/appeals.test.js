// Asking a moderator to look again (CHAT_CONNECT_JS_TEMPLATE in elder_app.py, run for real in
// jsdom): the button on the sender's own held or blocked message, the reason box, what is sent, and
// what the sender is told when the answer arrives. Run by tests/test_chat_appeals.py.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { JSDOM } = require("jsdom");

const SRC = fs.readFileSync(process.env.CHAT_JS, "utf8");
const windows = [];
test.after(() => windows.forEach((w) => w.close()));
const tick = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
const HOURS = 3600 * 1000;

function boot({ ui = "en", message = {}, answer = { ok: true, status: 201 } } = {}) {
  const dom = new JSDOM('<!doctype html><div id="live-chat-messages"></div>', { url: "http://localhost/", runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window;
  windows.push(w);
  w.__satUserId = "me";
  w.__satToken = "tok";
  w.__satPrefs = { lang: "te", tts: false, autoplay: false, ui, locked: true };
  w.WebSocket = class { constructor() { this.readyState = 0; } send() {} close() {} };
  w.calls = [];
  w.fetch = async (url, init) => {
    w.calls.push({ url, init });
    return { ok: answer.ok, status: answer.status, json: async () => ({}) };
  };
  w.eval(SRC);
  w.__satCurrentContactId = "them";
  const mine = Object.assign({ id: "m1", author_id: "me", target_id: "them", target_type: "user", kind: "text", text: "hello", media_ref: null, transcript: null, renderings: [], status: "blocked", moderation_notice: "Not sent.", quarantine_until: new Date(Date.now() + 50 * HOURS).toISOString(), appeal_status: null, created_at: new Date().toISOString() }, message);
  w.__satConversations = { them: [mine] };
  w.__satRenderCurrentThread();
  return w;
}

const root = (w) => w.document.getElementById("live-chat-messages");
const shown = (w) => root(w).textContent.replace(/\s+/g, " ").trim();
const ask = (w) => w.document.querySelector("[data-appeal-ask]");
const box = (w) => w.document.querySelector("[data-appeal-box]");
const send = (w) => w.document.querySelector("[data-appeal-send]");
const thread = (w) => w.__satConversations.them;

function deliver(w, frame) {
  // The same path a real WebSocket frame takes.
  assert.ok(w.__satWs, "the chat script made no connection");
  w.__satWs.onmessage({ data: JSON.stringify(frame) });
}

test("a blocked message of mine has the button and when it can be asked until", () => {
  const w = boot();
  assert.ok(ask(w), "no button");
  assert.equal(ask(w).textContent, "Ask a moderator to review");
  assert.match(shown(w), /You can ask until .* After that this message is deleted\./);
});

test("a held message has it too", () => {
  assert.ok(ask(boot({ message: { status: "held" } })));
});

test("a sent, a pending, someone else's message have none", () => {
  assert.equal(ask(boot({ message: { status: "sent" } })), null);
  assert.equal(ask(boot({ message: { status: "pending" } })), null);
  assert.equal(ask(boot({ message: { author_id: "them" } })), null);
});

test("once asked, or answered, the button is gone and the state is said", () => {
  assert.equal(ask(boot({ message: { appeal_status: "open" } })), null);
  assert.match(shown(boot({ message: { appeal_status: "open" } })), /A moderator will look at this/);
  assert.match(shown(boot({ message: { status: "sent", appeal_status: "overturned", moderation_notice: null } })), /looked again and the message was sent/);
  const upheld = boot({ message: { appeal_status: "upheld", moderation_notice: "Still not sent." } });
  assert.equal(ask(upheld), null);
  assert.match(shown(upheld), /Still not sent\./);
});

test("after the 72 hours the button is replaced by a plain line", () => {
  const w = boot({ message: { quarantine_until: new Date(Date.now() - HOURS).toISOString() } });
  assert.equal(ask(w), null);
  assert.match(shown(w), /The time to ask has passed\./);
});

test("with no deadline known (a status frame made it held just now) the button still shows", () => {
  const w = boot({ message: { quarantine_until: null } });
  assert.ok(ask(w));
  assert.doesNotMatch(shown(w), /You can ask until/);
});

test("the words are in the reader's language", () => {
  const w = boot({ ui: "te" });
  assert.equal(ask(w).textContent, "సమీక్షించమని మోడరేటర్‌ను అడగండి");
  assert.equal(ask(boot({ ui: "hi" })).textContent, "मॉडरेटर से दोबारा देखने को कहें");
});

test("tapping the button opens a reason box, and Cancel closes it", async () => {
  const w = boot();
  ask(w).click();
  await tick();
  assert.ok(box(w) && send(w));
  assert.equal(w.document.activeElement, box(w), "the box has the cursor");
  [...root(w).querySelectorAll("button")].find((b) => b.textContent === "Cancel").click();
  await tick();
  assert.equal(box(w), null);
  assert.ok(ask(w));
});

test("sending with no words says so and sends nothing", async () => {
  const w = boot();
  ask(w).click();
  await tick();
  send(w).click();
  await tick();
  assert.match(shown(w), /Please write a few words first\./);
  assert.equal(w.calls.length, 0);
});

test("sending posts the reason, with the login token, and the message shows it is with a moderator", async () => {
  const w = boot();
  ask(w).click();
  await tick();
  box(w).value = "I only meant it kindly.";
  box(w).dispatchEvent(new w.Event("input"));
  send(w).click();
  await tick();

  assert.equal(w.calls.length, 1);
  assert.match(w.calls[0].url, /\/messages\/m1\/appeal$/);
  assert.equal(w.calls[0].init.method, "POST");
  assert.equal(w.calls[0].init.headers.Authorization, "Bearer tok");
  assert.deepEqual(JSON.parse(w.calls[0].init.body), { reason: "I only meant it kindly." });
  assert.equal(thread(w)[0].appeal_status, "open");
  assert.equal(box(w), null);
  assert.match(shown(w), /A moderator will look at this/);
});

test("a refusal (409) says it can no longer be sent; no answer says to try again; the words are kept", async () => {
  const w = boot({ answer: { ok: false, status: 409 } });
  ask(w).click();
  await tick();
  box(w).value = "please";
  box(w).dispatchEvent(new w.Event("input"));
  send(w).click();
  await tick();
  assert.match(shown(w), /This can no longer be sent for review\./);
  assert.equal(box(w).value, "please");

  const offline = boot();
  offline.fetch = async () => { throw new Error("offline"); };
  ask(offline).click();
  await tick();
  box(offline).value = "please";
  box(offline).dispatchEvent(new offline.Event("input"));
  send(offline).click();
  await tick();
  assert.match(shown(offline), /Could not send your request\. Try again\./);
  assert.equal(thread(offline)[0].appeal_status, null);
});

test("a half-written reason survives the thread being drawn again", async () => {
  const w = boot();
  ask(w).click();
  await tick();
  box(w).value = "half a sentence";
  box(w).dispatchEvent(new w.Event("input"));
  w.__satRenderCurrentThread();
  assert.equal(box(w).value, "half a sentence");
  assert.equal(w.document.activeElement, box(w));
});

test("the answer: the message going out means the appeal won, and the old reason goes", () => {
  const w = boot({ message: { appeal_status: "open" } });
  deliver(w, { type: "message.status", data: { id: "m1", status: "sent" } });
  assert.equal(thread(w)[0].appeal_status, "overturned");
  assert.equal(thread(w)[0].moderation_notice, null);
  assert.match(shown(w), /looked again and the message was sent/);
  assert.doesNotMatch(shown(w), /Not sent\./);
});

test("the answer: a new notice with the message still set aside means it was refused", () => {
  const w = boot({ message: { appeal_status: "open" } });
  deliver(w, { type: "message.status", data: { id: "m1", status: "blocked", notice_text: "Still not sent." } });
  assert.equal(thread(w)[0].appeal_status, "upheld");
  assert.match(shown(w), /Still not sent\./);
  assert.equal(ask(w), null, "and nothing more to ask");
});

test("a status frame on a message with no appeal does not invent one", () => {
  const w = boot();
  deliver(w, { type: "message.status", data: { id: "m1", status: "held", notice_text: "Waiting." } });
  assert.equal(thread(w)[0].appeal_status, null);
  assert.ok(ask(w));
});

test("a reload brings the deadline and the appeal back with the messages", () => {
  const w = boot({ message: { id: "x" } });
  const until = new Date(Date.now() + 30 * HOURS).toISOString();
  deliver(w, { type: "sync.batch", data: { target_id: "them", messages: [
    { id: "m9", author_id: "me", target_id: "them", target_type: "user", kind: "text", text: "a", status: "blocked", moderation_notice: "Not sent.", quarantine_until: until, appeal_status: "open", created_at: new Date().toISOString() },
  ] } });
  assert.equal(thread(w)[0].quarantine_until, until);
  assert.equal(thread(w)[0].appeal_status, "open");
  assert.match(shown(w), /A moderator will look at this/);
});
