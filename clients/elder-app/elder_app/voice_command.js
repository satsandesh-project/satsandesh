/* Voice commands for every page: hold the round button, say "send a message to Lakshmi" (or to a group),
   hear what will happen, press the big Yes. See elder_app/voice_command.py.
   __GATEWAY__ and __TEXTS__ are filled in by voice_script(). */
(function () {
  "use strict";
  var GATEWAY = __GATEWAY__;
  var TEXTS = __TEXTS__;
  var HOLD_MS = 400;
  var MAX_COMMAND_MS = 8000;
  var MAX_MESSAGE_MS = 45000;
  var RATE = 16000;
  var SPEECH_LANG = { te: "te-IN", hi: "hi-IN", en: "en-IN" };

  // ---- small helpers -------------------------------------------------------------------
  function store(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function myId() { return store("satsandesh_my_id") || ""; }
  function lang() {
    var prefs = {};
    try { prefs = JSON.parse(store("sat_prefs") || "{}"); } catch (e) {}
    return TEXTS[prefs.lang] ? prefs.lang : "en";
  }
  function t(key, values) {
    var text = (TEXTS[lang()] || TEXTS.en)[key] || TEXTS.en[key] || "";
    Object.keys(values || {}).forEach(function (k) { text = text.split("{" + k + "}").join(values[k]); });
    return text;
  }
  function contacts() {
    var list = [];
    try { list = JSON.parse(store("satsandesh_contacts") || "[]"); } catch (e) {}
    return list
      .filter(function (c) { return c && c.id && c.name; })
      .slice(0, 200)
      .map(function (c) { return { id: String(c.id).slice(0, 64), name: String(c.name).slice(0, 80) }; });
  }
  // A group travels to the gateway as one more name, with an id it only hands back. The gateway
  // checks who may send to a group when the message itself arrives.
  var GROUP = "circle:";
  function isGroup(id) { return String(id).indexOf(GROUP) === 0; }
  function label(target) {
    return isGroup(target.contact_id) ? target.name + " (" + t("group") + ")" : target.name;
  }
  async function groups() {
    var r = await call("/circles", { headers: headers() });
    if (!r.ok || !Array.isArray(r.data)) return [];
    return r.data
      .filter(function (c) { return c && c.id && c.name && c.kind !== "announcement"; })
      .slice(0, 50)
      .map(function (c) { return { id: GROUP + c.id, name: String(c.name).slice(0, 80) }; });
  }
  function speak(text, language) {
    try {
      if (!window.speechSynthesis || !text) return;
      window.speechSynthesis.cancel();
      var u = new SpeechSynthesisUtterance(text);
      u.lang = SPEECH_LANG[language || lang()] || "en-IN";
      window.speechSynthesis.speak(u);
    } catch (e) {}
  }
  function uuid() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
      var r = (Math.random() * 16) | 0;
      return (c === "x" ? r : (r & 3) | 8).toString(16);
    });
  }

  // ---- audio: capture, 16 kHz mono, 16-bit WAV -------------------------------------------
  function downsample(samples, from, to) {
    if (to >= from) return samples;
    var ratio = from / to;
    var out = new Float32Array(Math.floor(samples.length / ratio));
    for (var i = 0; i < out.length; i++) {
      var start = Math.floor(i * ratio), end = Math.min(samples.length, Math.floor((i + 1) * ratio));
      var sum = 0;
      for (var j = start; j < end; j++) sum += samples[j];
      out[i] = end > start ? sum / (end - start) : 0;
    }
    return out;
  }
  function encodeWav(samples, rate) {
    var bytes = new Uint8Array(44 + samples.length * 2);
    var view = new DataView(bytes.buffer);
    function text(offset, s) { for (var i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i)); }
    text(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); text(8, "WAVE");
    text(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
    view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    text(36, "data"); view.setUint32(40, samples.length * 2, true);
    for (var i = 0; i < samples.length; i++) {
      var s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return bytes;
  }
  function toBase64(bytes) {
    var chunks = [];
    for (var i = 0; i < bytes.length; i += 0x8000) {
      chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000)));
    }
    return btoa(chunks.join(""));
  }

  var recorder = null;
  async function startRecording() {
    var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    var Ctx = window.AudioContext || window.webkitAudioContext;
    var ctx = new Ctx();
    var source = ctx.createMediaStreamSource(stream);
    var node = ctx.createScriptProcessor(4096, 1, 1);
    var rec = { stream: stream, ctx: ctx, source: source, node: node, chunks: [], at: Date.now() };
    node.onaudioprocess = function (e) { rec.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
    source.connect(node);
    node.connect(ctx.destination);
    return rec;
  }
  function shut(rec) {  // microphone off
    try { rec.source.disconnect(); rec.node.disconnect(); } catch (e) {}
    try { rec.stream.getTracks().forEach(function (tr) { tr.stop(); }); } catch (e) {}
    try { rec.ctx.close(); } catch (e) {}
  }
  function stopRecording() {
    var rec = recorder;
    recorder = null;
    if (!rec) return null;
    var rate = rec.ctx.sampleRate;
    shut(rec);
    var total = rec.chunks.reduce(function (n, c) { return n + c.length; }, 0);
    var merged = new Float32Array(total), at = 0;
    rec.chunks.forEach(function (c) { merged.set(c, at); at += c.length; });
    return { bytes: encodeWav(downsample(merged, rate, RATE), RATE), durationMs: Date.now() - rec.at };
  }

  // ---- the gateway -----------------------------------------------------------------------
  function headers(extra) {
    return Object.assign({ Authorization: "Bearer " + myId() }, extra || {});
  }
  async function call(path, init) {
    try {
      var resp = await fetch(GATEWAY + path, init);
      var data = null;
      try { data = await resp.json(); } catch (e) {}
      return { ok: resp.ok, status: resp.status, data: data };
    } catch (e) {
      return { ok: false, status: 0, data: null };
    }
  }
  function postJson(path, body) {
    return call(path, {
      method: "POST",
      headers: headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    });
  }
  async function askCommand(wav, asked) {
    var mine = await (asked || groups());
    return postJson("/voice-command", {
      audio_b64: toBase64(wav.bytes),
      format: "wav_pcm16",
      duration_ms: wav.durationMs,
      contacts: contacts().slice(0, 200 - mine.length).concat(mine),
      language: lang(),
    });
  }
  function choosePerson(token) { return postJson("/voice-command/choose", { choose_token: token }); }
  function confirmPerson(token) { return postJson("/voice-command/confirm", { confirm_token: token }); }
  async function sendVoiceNote(wav, contactId) {
    var up = await call("/media?format=wav_pcm16&duration_ms=" + wav.durationMs, {
      method: "POST",
      headers: headers({ "Content-Type": "audio/wav" }),
      body: wav.bytes,
    });
    if (!up.ok || !up.data) return up;
    return postJson("/messages", {
      client_msg_id: uuid(),
      target_type: isGroup(contactId) ? "circle" : "user",
      target_id: isGroup(contactId) ? contactId.slice(GROUP.length) : contactId,
      kind: "voice",
      media_ref: { uri: up.data.uri, format: up.data.format, duration_ms: up.data.duration_ms },
      source_lang: lang(),
    });
  }
  function failureKey(result) {
    if (result.status === 410) return "expired";
    if (result.status === 429) return "wait";
    return "network";
  }

  window.satVoice = {
    encodeWav: encodeWav, downsample: downsample, toBase64: toBase64, contacts: contacts, t: t,
    askCommand: askCommand, choosePerson: choosePerson, confirmPerson: confirmPerson,
    sendVoiceNote: sendVoiceNote, failureKey: failureKey, lang: lang,
  };

  // ---- the screen: a round button, and a panel above it ------------------------------------
  var GREEN = "#2F5D50", SAFFRON = "#B4531A", CREAM = "#FFFCF6", INK = "#2A2118";
  var ui = { mode: "idle", target: null, holdTimer: null, autoStop: null, ticket: 0 };

  function el(tag, style, text) {
    var node = document.createElement(tag);
    Object.assign(node.style, style || {});
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function bigButton(label, primary, onClick) {
    var b = el("button", {
      minHeight: "72px", padding: "0 24px", fontSize: "1.4rem", fontWeight: "700",
      borderRadius: "18px", cursor: "pointer", width: "100%",
      background: primary ? GREEN : CREAM, color: primary ? "#FFFFFF" : GREEN,
      border: "3px solid " + GREEN,
    }, label);
    b.setAttribute("type", "button");
    b.addEventListener("click", onClick);
    return b;
  }
  function setPanel(text, buttons) {
    ui.panel.innerHTML = "";
    ui.panel.style.display = "flex";
    ui.panel.appendChild(el("div", { fontSize: "1.4rem", lineHeight: "1.4", color: INK }, text));
    (buttons || []).forEach(function (b) { ui.panel.appendChild(b); });
  }
  function closePanel() {
    ui.mode = "idle";
    ui.target = null;
    ui.panel.innerHTML = "";
    ui.panel.style.display = "none";
    cancelRecording();
    try { window.speechSynthesis && window.speechSynthesis.cancel(); } catch (e) {}
  }
  function closeButton() { return bigButton(t("close"), false, closePanel); }
  function fail(result) {
    var key = ui.mode === "sending" ? "failed_send" : result ? failureKey(result) : "no_mic";
    ui.mode = "idle";
    setPanel(t(key), [closeButton()]);
    speak(t(key));
  }

  // Each start takes a ticket. The browser may grant the microphone long after it was asked (the
  // first time, while the permission box is up); if the finger has lifted or the panel was closed
  // by then, the ticket is old and the microphone is switched off again at once.
  async function beginRecording(limitMs, onLimit) {
    var ticket = ++ui.ticket;
    var rec;
    try {
      rec = await startRecording();
    } catch (e) {
      return ticket === ui.ticket ? "denied" : "cancelled";
    }
    if (ticket !== ui.ticket) { shut(rec); return "cancelled"; }
    recorder = rec;
    ui.button.style.background = "#8A3E0F";
    ui.autoStop = setTimeout(onLimit, limitMs);
    return "ok";
  }
  function cancelRecording() {
    ui.ticket++;
    clearTimeout(ui.autoStop);
    ui.button.style.background = SAFFRON;
    return stopRecording();
  }
  function endRecording() {
    var wav = cancelRecording();
    return wav && wav.durationMs >= 500 ? wav : null;
  }

  async function beginCommand() {
    ui.holdTimer = null;
    if (ui.mode !== "idle") return;
    ui.mode = "recording-command";
    setPanel(t("listening"));
    ui.groups = groups();  // asked for while the person speaks, so it adds no wait
    if ((await beginRecording(MAX_COMMAND_MS, finishCommand)) === "denied") fail(null);
  }
  async function finishCommand() {
    if (ui.mode !== "recording-command") return;
    var wav = endRecording();
    if (!wav) { ui.mode = "idle"; setPanel(t("hold_hint"), [closeButton()]); speak(t("hold_hint")); return; }
    ui.mode = "working";
    setPanel(t("working"));
    answer(await askCommand(wav, ui.groups));
  }
  function answer(result) {
    if (!result.ok || !result.data) return fail(result);
    var data = result.data;
    ui.mode = "idle";
    if (data.status === "confirm" && data.target && isGroup(data.target.contact_id)) {
      data.spoken_text += " " + t("to_group");
    }
    speak(data.spoken_text, data.language);
    if (data.status === "confirm") return showConfirm(data);
    if (data.status === "choose") return showChoices(data);
    setPanel(data.spoken_text, [closeButton()]);
  }
  function showConfirm(data) {
    var yes = bigButton(t("yes"), true, async function () {
      ui.mode = "working";
      var r = await confirmPerson(data.confirm_token);
      if (!r.ok || !r.data) return fail(r);
      showMessagePrompt(r.data);
    });
    setPanel(data.spoken_text, [yes, bigButton(t("no"), false, closePanel)]);
  }
  function showChoices(data) {
    var buttons = data.choices.map(function (c) {
      return bigButton(label(c), true, async function () {
        ui.mode = "working";
        answer(await choosePerson(c.choose_token));
      });
    });
    buttons.push(bigButton(t("no"), false, closePanel));
    setPanel(data.spoken_text, buttons);
  }

  function showMessagePrompt(ready) {
    ui.mode = "await-message";
    ui.target = ready.target;
    speak(ready.spoken_text, ready.language);
    var hold = bigButton(t("message_hold"), true, function () {});
    hold.setAttribute("aria-label", t("message_hold"));
    function press(e) { if (e && e.preventDefault) e.preventDefault(); startMessage(hold); }
    function release() { finishMessage(hold); }
    hold.addEventListener("pointerdown", press);
    hold.addEventListener("pointerup", release);
    hold.addEventListener("pointercancel", release);
    hold.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    ui.hold = hold;
    setPanel(ready.spoken_text, [hold, bigButton(t("no"), false, closePanel)]);
  }
  async function startMessage(hold) {
    if (ui.mode !== "await-message") return;
    ui.mode = "recording-message";
    hold.textContent = t("message_recording");
    var started = await beginRecording(MAX_MESSAGE_MS, function () { finishMessage(hold); });
    if (started === "denied") fail(null);
  }
  async function finishMessage(hold) {
    if (ui.mode !== "recording-message") return;
    var wav = endRecording();
    if (!wav) { ui.mode = "await-message"; hold.textContent = t("message_hold"); return; }
    ui.mode = "sending";
    var target = ui.target;
    setPanel(t("sending"));
    var r = await sendVoiceNote(wav, target.contact_id);
    if (!r.ok) return fail(r);
    ui.mode = "idle";
    var done = t("sent", { name: target.name });
    setPanel(done, [closeButton()]);
    speak(done);
  }

  // ---- the launcher ---------------------------------------------------------------------
  function press() {
    if (ui.mode !== "idle" || !myId()) return;
    ui.holdTimer = setTimeout(beginCommand, HOLD_MS);
  }
  function release() {
    if (ui.holdTimer) {
      clearTimeout(ui.holdTimer);
      ui.holdTimer = null;
      setPanel(t("hold_hint"), [closeButton()]);
      speak(t("hold_hint"));
    } else if (ui.mode === "recording-command") {
      finishCommand();
    }
  }
  function mount() {
    if (ui.root || !document.body) return;
    ui.root = el("div", {
      position: "fixed", left: "16px", bottom: "16px", zIndex: "9999", display: "flex",
      flexDirection: "column", gap: "12px", maxWidth: "min(92vw, 420px)",
    });
    ui.panel = el("div", {
      display: "none", flexDirection: "column", gap: "12px", padding: "20px", background: CREAM,
      border: "3px solid " + GREEN, borderRadius: "22px", boxShadow: "0 6px 24px rgba(0,0,0,0.25)",
    });
    ui.panel.setAttribute("role", "status");
    ui.panel.setAttribute("aria-live", "polite");
    ui.button = el("button", {
      width: "96px", height: "96px", borderRadius: "50%", border: "5px solid " + CREAM,
      background: SAFFRON, color: CREAM, cursor: "pointer", fontSize: "2.2rem", touchAction: "none",
      boxShadow: "0 4px 16px rgba(0,0,0,0.3)",
    }, "\uD83C\uDF99");
    ui.button.setAttribute("type", "button");
    ui.button.setAttribute("aria-label", t("mic_label"));
    ui.button.addEventListener("pointerdown", function (e) { e.preventDefault(); press(); });
    ui.button.addEventListener("pointerup", release);
    ui.button.addEventListener("pointercancel", release);
    ui.button.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    ui.button.addEventListener("keydown", function (e) {
      if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); press(); }
    });
    ui.button.addEventListener("keyup", function (e) {
      if (e.key === " " || e.key === "Enter") release();
    });
    ui.root.appendChild(ui.panel);
    ui.root.appendChild(ui.button);
    document.body.appendChild(ui.root);
    refresh();
    setInterval(refresh, 2000);
  }
  function refresh() {
    var hidden = !myId() || /^\/(claim|sing-admin)/.test(location.pathname || "");
    ui.root.style.display = hidden ? "none" : "flex";
    ui.button.setAttribute("aria-label", t("mic_label"));
  }
  window.satVoiceUi = { ui: ui, mount: mount, press: press, release: release, refresh: refresh };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount);
  else mount();
})();
