/*
 * "Tap to time": an organiser makes or fixes a song's lyric timings on /sing-admin by tapping
 * along to the recording. Everything runs in this browser; no speech or alignment model.
 *
 * 1. LOGIC (pure functions, exported for Node: tests/js/karaoke_tap.test.js):
 *    - parseLyrics: the pasted lyrics -> the list of sung lines. `(3)` at the end of a line means
 *      "sung 3 times"; a line `[ First words ... ]` means "sing that earlier line again".
 *    - buildLines: sung lines + tap times -> the song's `lines` for the gateway. Each tap starts a
 *      `lead` line; after it a `you` line with the same words fills the pause before the next tap,
 *      as long as the lead took (shorter only if the pause is shorter).
 *    - fromSong: an existing song -> lyrics text and taps, so it can be fixed.
 * 2. SCREEN: write the lyrics, pick the recording, tap along, preview with the elders' player
 *    logic (assets/karaoke.js), save (POST + PUT audio for a new song, PUT /karaoke/songs/{id}
 *    to change one).
 *
 * A tap only says when the lead STARTS a line. Holding the button (or Space) until the lead stops
 * says where the lead ends too; a quick tap leaves that to a guess: half of the gap to the next tap.
 */
(function (root) {
  "use strict";

  // ---------------------------------------------------------------------------------------------
  // 1. Logic
  // ---------------------------------------------------------------------------------------------

  const MAX_REPEAT = 20;
  const MAX_LINE_LENGTH = 300; // contracts/chat/karaoke.py MAX_LINE_LENGTH
  const MAX_LINES = 400; // contracts/chat/karaoke.py MAX_LINES (lead and you lines together)
  const HOLD_MIN_S = 0.4; // a press shorter than this is a tap, not "held until the lead stopped"
  const MIN_YOU_S = 1.0; // a pause shorter than this gets no "your turn" line
  const REPEAT_RE = /\s*\(\s*(?:x\s*)?(\d{1,3})\s*(?:x\s*)?\)\s*$/i;
  const BACK_RE = /^\[\s*(.*?)\s*\]$/;

  function norm(s) { return String(s).toLowerCase().replace(/\s+/g, " ").trim(); }
  function round2(x) { return Math.round(x * 100) / 100; }

  /** The pasted lyrics -> {lines: [sung line text, ...], errors: [{line, kind, text}]}. Blank
   *  lines are skipped; `kind` is "repeat" (a count outside 1..20), "back" (no earlier line starts
   *  with those words) or "long". */
  function parseLyrics(text) {
    const lines = [], errors = [], written = [];
    String(text || "").split(/\r?\n/).forEach(function (raw, n) {
      let s = raw.replace(/\s+/g, " ").trim();
      if (!s) return;
      let times = 1;
      const m = s.match(REPEAT_RE);
      if (m) {
        times = parseInt(m[1], 10);
        s = s.slice(0, m.index).trim();
        if (times < 1 || times > MAX_REPEAT) { errors.push({ line: n + 1, kind: "repeat", text: s }); return; }
      }
      const back = s.match(BACK_RE);
      if (back) {
        const start = norm(back[1].replace(/(\.\.\.|…)\s*$/, ""));
        const found = start ? written.find(function (w) { return norm(w).indexOf(start) === 0; }) : null;
        if (!found) { errors.push({ line: n + 1, kind: "back", text: back[1] }); return; }
        s = found;
      } else {
        if (!s) { errors.push({ line: n + 1, kind: "repeat", text: raw.trim() }); return; }
        if (s.length > MAX_LINE_LENGTH) { errors.push({ line: n + 1, kind: "long", text: s.slice(0, 30) }); return; }
        written.push(s);
      }
      for (let i = 0; i < times; i++) lines.push(s);
    });
    return { lines: lines, errors: errors };
  }

  /** Sung lines + taps (one start time per sung line, increasing) + releases (when the press
   *  ended, or null) + the recording's length -> the song's lines, in time order. */
  function buildLines(sung, taps, releases, duration) {
    const out = [];
    for (let i = 0; i < taps.length && i < sung.length; i++) {
      const t = taps[i];
      const next = i + 1 < taps.length ? taps[i + 1] : duration;
      let leadEnd = releases && releases[i] != null ? releases[i] : null;
      if (leadEnd == null || leadEnd - t < HOLD_MIN_S || leadEnd > next) leadEnd = t + (next - t) / 2;
      leadEnd = round2(leadEnd);
      out.push({ t: round2(t), end: leadEnd, phase: "lead", text: sung[i] });
      const youEnd = round2(Math.min(next, leadEnd + (leadEnd - t)));
      if (youEnd - leadEnd >= MIN_YOU_S) out.push({ t: leadEnd, end: youEnd, phase: "you", text: sung[i] });
    }
    return out;
  }

  /** What stops a save, as a text key (or "" when it can be saved). */
  function problem(sung, taps, duration) {
    if (!sung.length) return "tap_err_lyrics";
    if (taps.length < sung.length) return "tap_err_not_done";
    if (!(duration > 0) || duration > 1800) return "tap_err_audio";
    if (taps[taps.length - 1] >= duration) return "tap_err_audio";
    if (sung.length * 2 > MAX_LINES) return "tap_err_too_many";
    return "";
  }

  /** An existing song -> {text, taps, releases}: its lead lines, a run of the same line written
   *  once with `(N)`, so the lyrics read as they were pasted. */
  function fromSong(song) {
    const lead = (song.lines || []).filter(function (l) { return l.phase === "lead"; });
    const rows = [];
    lead.forEach(function (l) {
      const last = rows[rows.length - 1];
      if (last && last.text === l.text) last.n += 1; else rows.push({ text: l.text, n: 1 });
    });
    return {
      text: rows.map(function (r) { return r.n > 1 ? r.text + " (" + r.n + ")" : r.text; }).join("\n"),
      taps: lead.map(function (l) { return l.t; }),
      releases: lead.map(function (l) { return l.end != null ? l.end : null; }),
    };
  }

  /** How many taps still fit after the lyrics changed: the lines up to the first changed one. */
  function keptTaps(oldSung, newSung, taps) {
    let k = 0;
    while (k < taps.length && k < oldSung.length && k < newSung.length && oldSung[k] === newSung[k]) k++;
    return k;
  }

  const logic = { parseLyrics: parseLyrics, buildLines: buildLines, problem: problem, fromSong: fromSong, keptTaps: keptTaps };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = logic;
    return;
  }

  // ---------------------------------------------------------------------------------------------
  // 2. Screen
  // ---------------------------------------------------------------------------------------------

  // People tap a little after they hear the line start; this much is taken off every tap.
  const REACTION_S = 0.15;
  const LANGS = [["en", "English"], ["hi", "हिन्दी"], ["te", "తెలుగు"]];
  const SONG_LANGS = [["hi", "Hindi"], ["te", "Telugu"], ["sa", "Sanskrit"], ["en", "English"], ["kn", "Kannada"], ["ta", "Tamil"], ["mr", "Marathi"]];
  let cfg = null, api = null, why = null, onSaved = null, box = null, lang = "en", styled = false;
  let st = null; // {mode, songId, title, language, lyrics, sung, taps, releases, file, url, audio, pressing, msg}

  function T(key, vars) {
    const table = cfg.texts[lang] || cfg.texts.en;
    let s = table[key] !== undefined ? table[key] : cfg.texts.en[key] || key;
    Object.keys(vars || {}).forEach(function (k) { s = s.split("{" + k + "}").join(String(vars[k])); });
    return s;
  }
  function el(tag, style, text) {
    const n = document.createElement(tag);
    if (style) Object.assign(n.style, style);
    if (text != null) n.textContent = text;
    return n;
  }
  const C = { ink: "#2A2118", muted: "#4A3F2E", green: "#2F5D50", greenInk: "#1F4034", cream: "#FFFCF6", tint: "#EAF1EC", red: "#8A1C1C" };
  function button(label, onClick, kind, extra) {
    const b = el("button", Object.assign({ minHeight: "56px", fontSize: "19px", fontWeight: "700", borderRadius: "14px", margin: "6px 8px 6px 0", padding: "0 18px", cursor: "pointer",
      border: "2px solid " + (kind === "danger" ? C.red : C.green), background: kind === "primary" ? C.green : C.cream, color: kind === "primary" ? C.cream : kind === "danger" ? C.red : C.greenInk }, extra || {}), label);
    b.type = "button";
    if (onClick) b.addEventListener("click", function () { onClick(b); });
    return b;
  }
  const FIELD = { width: "100%", minHeight: "52px", fontSize: "19px", borderRadius: "12px", border: "2px solid #6E6047", background: C.cream, color: C.ink, boxSizing: "border-box", padding: "8px 12px", margin: "4px 0" };
  function labelled(text, input, hint) {
    const wrap = el("label", { display: "block", margin: "12px 0", fontSize: "18px", fontWeight: "700" }, text);
    if (hint) wrap.appendChild(el("div", { fontSize: "16px", fontWeight: "400", color: C.muted, margin: "2px 0" }, hint));
    wrap.appendChild(input);
    return wrap;
  }
  function say(text, error) {
    if (!st || !st.msg) return;
    st.msg.textContent = text || "";
    st.msg.style.color = error ? C.red : C.greenInk;
  }
  function clock(t) {
    if (t == null) return "  —  ";
    const m = Math.floor(t / 60), s = t - m * 60;
    return m + ":" + (s < 10 ? "0" : "") + s.toFixed(1);
  }
  function audioType(file) {
    return file.type === "audio/x-m4a" ? "audio/mp4" : file.type || "audio/mpeg";
  }
  function addStyle() {
    if (styled) return;
    styled = true;
    const style = document.createElement("style");
    style.textContent =
      "#karaoke-tap .karaoke-line .w{display:inline-block;margin:0 .14em;color:transparent;-webkit-background-clip:text;background-clip:text;" +
      "background-image:linear-gradient(90deg,#ffffff 0 var(--p,0%),#8f7458 var(--p,0%) 100%)}" +
      "#karaoke-tap button:focus-visible,#karaoke-tap textarea:focus-visible,#karaoke-tap input:focus-visible{outline:4px solid " + C.green + ";outline-offset:3px}" +
      "#karaoke-tap .tap-big:active{transform:scale(.98)}";
    document.head.appendChild(style);
  }

  function fresh() {
    return { mode: "write", songId: null, title: "", language: "hi", lyrics: "", sung: [], taps: [], releases: [], file: null, url: null, audio: null, pressing: null, msg: null };
  }
  function dropAudio() {
    if (!st) return;
    if (st.audio) st.audio.pause();
    if (st.url) { try { URL.revokeObjectURL(st.url); } catch (e) { /* already gone */ } }
    st.audio = null; st.url = null;
  }

  function draw() {
    box.textContent = "";
    const head = el("div", { display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" });
    head.appendChild(el("h2", { fontSize: "23px", margin: "0 0 6px", color: C.greenInk },
      st.songId ? T("tap_heading_edit", { title: st.title }) : T("tap_heading_new")));
    const langs = el("div");
    LANGS.forEach(function (l) {
      const b = button(l[1], function () { lang = l[0]; draw(); }, l[0] === lang ? "primary" : "", { minHeight: "40px", fontSize: "16px", padding: "0 10px" });
      b.setAttribute("aria-pressed", l[0] === lang ? "true" : "false");
      langs.appendChild(b);
    });
    head.appendChild(langs);
    box.appendChild(head);
    if (st.mode === "write") drawWrite();
    else if (st.mode === "tap") drawTap();
    else drawPreview();
    st.msg = el("div", { fontSize: "18px", minHeight: "1.4em", margin: "8px 0", fontWeight: "600" });
    st.msg.setAttribute("role", "status");
    box.appendChild(st.msg);
  }

  // ---- step 1: the words and the recording ----------------------------------------------------

  function drawWrite() {
    const title = el("input", FIELD);
    title.value = st.title;
    box.appendChild(labelled(T("tap_title"), title));
    let language = null;
    if (!st.songId) {
      language = el("select", FIELD);
      SONG_LANGS.forEach(function (l) { const o = el("option", null, l[1]); o.value = l[0]; language.appendChild(o); });
      language.value = st.language;
      box.appendChild(labelled(T("tap_language"), language));
    }
    const lyrics = el("textarea", Object.assign({}, FIELD, { minHeight: "14em", lineHeight: "1.5", fontFamily: "inherit" }));
    lyrics.value = st.lyrics;
    lyrics.spellcheck = false;
    box.appendChild(labelled(T("tap_lyrics"), lyrics, T("tap_lyrics_help")));
    const file = el("input", FIELD);
    file.type = "file"; file.accept = "audio/*";
    box.appendChild(labelled(T("tap_recording"), file, st.songId ? T("tap_keep_recording") : null));
    box.appendChild(button(T("tap_next"), async function (b) {
      st.title = title.value.trim();
      if (language) st.language = language.value;
      st.lyrics = lyrics.value;
      if (!st.title) return say(T("tap_err_title"), true);
      const parsed = parseLyrics(st.lyrics);
      if (parsed.errors.length) {
        const e = parsed.errors[0];
        return say(T(e.kind === "back" ? "tap_err_back" : e.kind === "long" ? "tap_err_long" : "tap_err_repeat", { n: e.line, text: e.text }), true);
      }
      if (!parsed.lines.length) return say(T("tap_err_lyrics"), true);
      if (parsed.lines.length * 2 > MAX_LINES) return say(T("tap_err_too_many"), true);
      const picked = file.files && file.files[0];
      if (!picked && !st.url) return say(T("tap_err_recording"), true);
      b.disabled = true;
      if (picked) {
        dropAudio();
        st.file = picked;
        st.url = URL.createObjectURL(picked);
      }
      if (!st.audio) {
        const ok = await openAudio();
        b.disabled = false;
        if (!ok) return say(T("tap_err_audio"), true);
      }
      b.disabled = false;
      const keep = keptTaps(st.sung, parsed.lines, st.taps);
      st.sung = parsed.lines;
      st.taps.length = keep;
      st.releases.length = keep;
      st.mode = "tap";
      draw();
    }, "primary"));
    if (st.songId) box.appendChild(button(T("tap_cancel"), function () { reset(); }));
  }

  function openAudio() {
    return new Promise(function (resolve) {
      const audio = el("audio");
      audio.preload = "auto";
      const done = function (ok) { audio.onloadedmetadata = null; audio.onerror = null; resolve(ok); };
      audio.onloadedmetadata = function () {
        if (!isFinite(audio.duration) || !(audio.duration > 0)) return done(false);
        st.audio = audio;
        audio.addEventListener("pause", function () { if (st && st.mode === "tap") updateTap(); });
        audio.addEventListener("play", function () { if (st && st.mode === "tap") updateTap(); });
        done(true);
      };
      audio.onerror = function () { done(false); };
      audio.src = st.url;
    });
  }

  // ---- step 2: tapping along -------------------------------------------------------------------

  let tapView = null;

  function drawTap() {
    const a = st.audio;
    a.controls = false;
    box.appendChild(el("p", { fontSize: "18px", color: C.muted, margin: "6px 0" }, T("tap_how")));
    const play = button(T("tap_play"), function () { a.paused ? a.play().catch(function () {}) : a.pause(); }, "primary");
    const undo = button(T("tap_undo"), undoTap);
    const where = el("span", { fontSize: "18px", fontWeight: "700", color: C.muted, marginLeft: "6px" });
    const row = el("div", { display: "flex", flexWrap: "wrap", alignItems: "center" });
    [play, undo, where].forEach(function (n) { row.appendChild(n); });
    box.appendChild(row);
    const progress = el("div", { fontSize: "18px", fontWeight: "700", color: C.greenInk, margin: "10px 0 2px" });
    const nextLine = el("div", { fontSize: "26px", fontWeight: "800", color: C.ink, minHeight: "1.4em", lineHeight: "1.35" });
    box.appendChild(progress);
    box.appendChild(nextLine);
    const big = button(T("tap_button"), null, "primary", { width: "100%", minHeight: "140px", fontSize: "30px", borderRadius: "22px", margin: "12px 0", touchAction: "manipulation", userSelect: "none" });
    big.className = "tap-big";
    big.addEventListener("pointerdown", function (e) { e.preventDefault(); press(); });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (ev) { big.addEventListener(ev, release); });
    box.appendChild(big);
    const after = el("div");
    after.appendChild(button(T("tap_preview"), function () { startPreview(); }, "primary"));
    after.appendChild(button(T("tap_save"), save, "primary"));
    box.appendChild(after);
    const list = el("ol", { maxHeight: "50vh", overflowY: "auto", padding: "0", margin: "8px 0", listStyle: "none", border: "2px solid #C9B58E", borderRadius: "12px", background: "#FFFDF8" });
    box.appendChild(list);
    box.appendChild(button(T("tap_back_to_lyrics"), function () { a.pause(); st.mode = "write"; draw(); }));
    if (st.songId) box.appendChild(button(T("tap_cancel"), function () { reset(); }));
    box.appendChild(a);
    tapView = { play: play, undo: undo, where: where, progress: progress, nextLine: nextLine, big: big, after: after, list: list, rows: [] };
    st.sung.forEach(function (text, i) {
      const li = el("li", { display: "flex", alignItems: "center", gap: "10px", padding: "6px 10px", borderBottom: "1px solid #E5D9C0", fontSize: "18px" });
      const time = el("span", { fontFamily: "monospace", minWidth: "4.5em", color: C.muted }, "");
      const words = el("span", { flex: "1" }, (i + 1) + ". " + text);
      const redo = button(T("tap_redo_from"), function () { retapFrom(i); }, "", { minHeight: "40px", fontSize: "15px", padding: "0 10px", margin: "0" });
      [time, words, redo].forEach(function (n) { li.appendChild(n); });
      list.appendChild(li);
      tapView.rows.push({ li: li, time: time });
    });
    updateTap();
    requestAnimationFrame(tick);
  }

  function tick() {
    if (!st || st.mode !== "tap" || !tapView || !box.isConnected) return;
    tapView.where.textContent = clock(st.audio.currentTime) + " / " + clock(st.audio.duration);
    requestAnimationFrame(tick);
  }

  function updateTap() {
    if (!tapView) return;
    const n = st.sung.length, i = st.taps.length;
    tapView.play.textContent = st.audio.paused ? T("tap_play") : T("tap_pause");
    tapView.undo.disabled = i === 0;
    tapView.progress.textContent = i < n ? T("tap_progress", { i: i + 1, n: n }) + " · " + T("tap_next_line") : T("tap_all_done");
    tapView.nextLine.textContent = i < n ? st.sung[i] : "";
    tapView.big.disabled = i >= n;
    tapView.big.style.opacity = i >= n ? "0.45" : "1";
    tapView.after.style.display = i >= n ? "block" : "none";
    tapView.rows.forEach(function (r, j) {
      r.time.textContent = clock(st.taps[j]);
      r.li.style.background = j === i ? C.tint : "transparent";
      r.li.style.fontWeight = j === i ? "700" : "400";
    });
    const row = tapView.rows[Math.min(i, n - 1)];
    if (row && row.li.scrollIntoView) row.li.scrollIntoView({ block: "nearest" });
  }

  function press() {
    if (!st || st.mode !== "tap") return;
    const a = st.audio, i = st.taps.length;
    if (i >= st.sung.length) return;
    if (a.paused) return say(T("tap_play_first"), true);
    say("");
    const last = i > 0 ? st.taps[i - 1] : -1;
    if (a.currentTime <= last + 0.05) return; // went back before the last tap: tap after it
    const t = Math.max(0, last + 0.05, a.currentTime - REACTION_S);
    st.taps.push(round2(t));
    st.releases.push(null);
    st.pressing = i;
    updateTap();
  }

  function release() {
    if (!st || st.pressing == null) return;
    const i = st.pressing, r = st.audio.currentTime - REACTION_S;
    st.pressing = null;
    if (st.taps[i] != null && r > st.taps[i]) st.releases[i] = round2(r);
  }

  function undoTap() {
    if (!st.taps.length) return;
    const removed = st.taps.pop();
    st.releases.pop();
    st.pressing = null;
    const before = st.taps.length ? st.taps[st.taps.length - 1] : 0;
    if (!st.audio.paused) st.audio.currentTime = Math.max(before, removed - 3);
    updateTap();
  }

  function retapFrom(i) {
    const old = st.taps[i];
    const before = i > 0 ? st.taps[i - 1] : 0;
    st.taps.length = Math.min(st.taps.length, i);
    st.releases.length = st.taps.length;
    st.pressing = null;
    st.audio.currentTime = Math.max(before, (old != null ? old : before) - 3);
    st.audio.play().catch(function () {});
    say("");
    updateTap();
  }

  function onKey(e) {
    if (!st || st.mode !== "tap" || e.code !== "Space" || !box || !box.isConnected) return;
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    e.preventDefault();
    if (e.type === "keydown") { if (!e.repeat) press(); } else release();
  }

  // ---- step 3: preview, with the elders' player logic ------------------------------------------

  function currentSong() {
    const duration = round2(st.audio.duration);
    return { duration_s: duration, lines: buildLines(st.sung, st.taps, st.releases, duration) };
  }

  function startPreview() {
    const bad = problem(st.sung, st.taps, st.audio.duration);
    if (bad) return say(T(bad, { i: st.taps.length, n: st.sung.length }), true);
    st.mode = "preview";
    draw();
  }

  function drawPreview() {
    const K = root.SatKaraoke;
    const a = st.audio;
    const song = currentSong();
    const timed = K.timeLines(song);
    const stage = el("div", { background: "#2a1608", borderRadius: "18px", padding: "18px 14px", minHeight: "9em", display: "flex", flexDirection: "column", justifyContent: "center", gap: "10px", textAlign: "center", margin: "8px 0" });
    const who = el("div", { fontSize: "15px", fontWeight: "800", letterSpacing: ".06em", textTransform: "uppercase", minHeight: "1.2em" });
    const line = el("div", { fontSize: "32px", fontWeight: "800", lineHeight: "1.35", minHeight: "1.4em" });
    line.className = "karaoke-line";
    const next = el("div", { fontSize: "18px", color: "#8f7458", minHeight: "1.4em" });
    [who, line, next].forEach(function (n) { stage.appendChild(n); });
    box.appendChild(stage);
    a.controls = true;
    a.style.width = "100%";
    box.appendChild(a);
    box.appendChild(button(T("tap_play_from_start"), function () { a.currentTime = 0; a.play().catch(function () {}); }, "primary"));
    box.appendChild(button(T("tap_save"), save, "primary"));
    box.appendChild(button(T("tap_back_to_tap"), function () { a.pause(); st.mode = "tap"; draw(); }));
    let shown = -2, spans = [];
    (function frame() {
      if (!st || st.mode !== "preview" || st.audio !== a) return;
      requestAnimationFrame(frame);
      const pos = a.currentTime, i = K.lineAt(timed, pos);
      if (i !== shown) {
        shown = i;
        line.textContent = ""; who.textContent = ""; next.textContent = ""; spans = [];
        if (i < 0) return;
        const lead = timed[i].phase === "lead";
        who.textContent = lead ? T("lead") : T("everyone");
        who.style.color = lead ? "#f0924f" : "#5fd39a";
        spans = timed[i].words.map(function (w) { const sp = el("span", null, w); sp.className = "w"; line.appendChild(sp); return sp; });
        if (timed[i + 1]) next.textContent = T("next") + " " + timed[i + 1].text;
      }
      if (i >= 0) K.fills(timed[i], pos).forEach(function (p, j) { if (spans[j]) spans[j].style.setProperty("--p", (p * 100).toFixed(1) + "%"); });
    })();
  }

  // ---- saving ----------------------------------------------------------------------------------

  async function save(b) {
    const bad = problem(st.sung, st.taps, st.audio.duration);
    if (bad) return say(T(bad, { i: st.taps.length, n: st.sung.length }), true);
    st.audio.pause();
    const song = currentSong();
    b.disabled = true;
    say(T("tap_saving"));
    try {
      let id = st.songId, r;
      if (id) {
        r = await api("/karaoke/songs/" + id, "PUT", { title: st.title, duration_s: song.duration_s, lines: song.lines });
      } else {
        r = await api("/karaoke/songs", "POST", { title: st.title, language: st.language, duration_s: song.duration_s, lines: song.lines });
        if (r.ok) id = r.data.id;
      }
      if (!r.ok) return say(r.status === 409 ? T("tap_err_live") : T("tap_err_save", { why: why(r) }), true);
      if (st.file) {
        const up = await api("/karaoke/songs/" + id + "/audio", "PUT", st.file, audioType(st.file));
        if (!up.ok) {
          // The lyrics are stored: from here on this is an edit of that song.
          st.songId = id;
          return say(T("tap_err_audio_save", { why: why(up) }), true);
        }
      }
      const title = st.title;
      reset();
      say(T("tap_saved", { title: title }));
      if (onSaved) onSaved();
    } finally { b.disabled = false; }
  }

  // ---- editing an existing song ----------------------------------------------------------------

  async function edit(songId) {
    reset();
    say(T("tap_loading"));
    const r = await api("/karaoke/songs/" + songId);
    if (!r.ok) return say(T("tap_err_save", { why: why(r) }), true);
    let url = null;
    if (r.data.has_audio) {
      try {
        const resp = await fetch(cfg.gateway + r.data.audio_url, { headers: { Authorization: "Bearer " + root.SatKaraokeAdmin.token() } });
        if (resp.ok) url = URL.createObjectURL(await resp.blob());
      } catch (e) { url = null; }
    }
    const back = fromSong(r.data);
    st = fresh();
    st.songId = r.data.id;
    st.title = r.data.title;
    st.language = r.data.language;
    st.lyrics = back.text;
    st.sung = parseLyrics(back.text).lines;
    st.taps = back.taps;
    st.releases = back.releases;
    st.url = url;
    draw();
    if (!url) say(T("tap_err_recording"), true);
    if (box.scrollIntoView) box.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function reset() {
    dropAudio();
    tapView = null;
    st = fresh();
    draw();
  }

  /** Put the tap-to-time section in `container` (kept across the admin page's re-renders). */
  function mount(container, options) {
    cfg = options.cfg; api = options.api; why = options.why; onSaved = options.onSaved;
    box = container;
    box.id = "karaoke-tap";
    addStyle();
    document.addEventListener("keydown", onKey);
    document.addEventListener("keyup", onKey);
    st = fresh();
    draw();
    return { edit: edit };
  }

  root.SatKaraokeTap = Object.assign({ mount: mount }, logic);
})(typeof window !== "undefined" ? window : globalThis);
