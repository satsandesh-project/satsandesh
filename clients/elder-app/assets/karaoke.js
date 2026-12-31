/*
 * Bhajan karaoke sessions (elder app). Two halves, like bhajan_rooms.js was:
 *
 * 1. LOGIC (pure functions, exported for Node: tests/js/karaoke.test.js): where a session is at a
 *    given moment (which song, how far into it), which lyric line is current, and how far each
 *    word of it is filled. Nothing here decides who may do what: the gateway does.
 * 2. SCREEN: the list of sessions, joining one, the player, and the suggestion form, built with
 *    plain DOM calls against the gateway's /karaoke API.
 *
 * A session starts by itself at `start_at`; every phone works out its position from that and the
 * server's clock (GET /karaoke/time), so nobody presses play. Each lyric line fills white, word by
 * word, as it is sung: the recording sings the "lead" line, then the same line comes back as
 * "your turn" in the music gap. Nobody's voice is sent anywhere.
 */
(function (root) {
  "use strict";

  // ---------------------------------------------------------------------------------------------
  // 1. Logic
  // ---------------------------------------------------------------------------------------------

  /** Where `session` is at `pos` seconds after its start: {index, songPos} or null between songs. */
  function songAt(session, pos) {
    const songs = session.songs || [];
    for (let i = 0; i < songs.length; i++) {
      const s = songs[i];
      if (pos >= s.offset_s && pos < s.offset_s + s.duration_s) return { index: i, songPos: pos - s.offset_s };
    }
    return null;
  }

  /** Per-word [start, end] times for every line: its own words if given, else spread evenly over the
   *  line (from `t` to `end`, or to just before the next line). */
  function timeLines(song) {
    const lines = song.lines || [];
    return lines.map(function (line, i) {
      const nextT = i + 1 < lines.length ? lines[i + 1].t : song.duration_s;
      const end = line.end != null ? line.end : Math.max(line.t + 0.5, nextT - 0.4);
      const words = String(line.text).split(/\s+/).filter(Boolean);
      let wt;
      if (Array.isArray(line.words) && line.words.length === words.length) {
        wt = line.words.map(function (w) { return [w.t, w.e != null ? w.e : w.t + 0.4]; });
      } else {
        const step = (end - line.t) / Math.max(1, words.length);
        wt = words.map(function (_, j) { return [line.t + j * step, line.t + (j + 1) * step]; });
      }
      return { t: line.t, phase: line.phase, text: line.text, words: words, wt: wt };
    });
  }

  /** The index of the line being sung (or just sung) at `pos`, or -1 before the first. */
  function lineAt(timed, pos) {
    let current = -1;
    for (let i = 0; i < timed.length; i++) if (timed[i].t <= pos) current = i;
    return current;
  }

  /** How full (0..1) each word of `line` is at `pos`. */
  function fills(line, pos) {
    return line.wt.map(function (w) {
      return Math.max(0, Math.min(1, (pos - w[0]) / Math.max(0.05, w[1] - w[0])));
    });
  }

  /** The clock offset (server minus local, ms) from samples of [sentAt, serverNow, receivedAt]:
   *  the sample with the shortest round trip wins. */
  function clockOffset(samples) {
    let best = null;
    samples.forEach(function (s) {
      const rtt = s[2] - s[0];
      if (!best || rtt < best.rtt) best = { rtt: rtt, offset: s[1] - (s[0] + s[2]) / 2 };
    });
    return best ? best.offset : 0;
  }

  const logic = { songAt: songAt, timeLines: timeLines, lineAt: lineAt, fills: fills, clockOffset: clockOffset };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = logic;
    return;
  }

  // ---------------------------------------------------------------------------------------------
  // 2. Screen
  // ---------------------------------------------------------------------------------------------

  const POLL_MS = 4000;
  const LIST_POLL_MS = 15000;
  const DRIFT_S = 0.35;
  // While someone waits for a session to start, how often its songs are read again.
  const SONG_RECHECK_MS = 20000;
  let cfg = null, lang = "en", rootEl = null, offsetMs = 0;
  let listTimer = null;
  let current = null; // {session, songs: {id: {song, timed, url}}, audio, timer, shown}

  function T(key) {
    const table = cfg.texts[lang] || cfg.texts.en;
    return table[key] !== undefined ? table[key] : cfg.texts.en[key] || key;
  }
  function token() {
    try { return localStorage.getItem("satsandesh_my_id") || ""; } catch (e) { return ""; }
  }
  function uiLanguage() {
    try {
      // The same rule as the home screen (ui_language_for): the switch the person last used if it
      // is English or their own language, otherwise their own language; English choosers get English.
      const prefs = JSON.parse(localStorage.getItem("sat_prefs") || "{}");
      if (prefs.lang === "hi" || prefs.lang === "te") {
        return prefs.ui === "en" || prefs.ui === prefs.lang ? prefs.ui : prefs.lang;
      }
      return "en";
    } catch (e) { return "en"; }
  }
  function serverNow() { return Date.now() + offsetMs; }

  async function api(path, method, body) {
    try {
      const resp = await fetch(cfg.gateway + path, {
        method: method || "GET",
        headers: Object.assign({ Authorization: "Bearer " + token() }, body ? { "Content-Type": "application/json" } : {}),
        body: body ? JSON.stringify(body) : undefined,
      });
      let data = null;
      try { data = await resp.json(); } catch (e) { data = null; }
      return { ok: resp.ok, status: resp.status, data: data };
    } catch (e) {
      return { ok: false, status: 0, data: null };
    }
  }

  async function syncClock() {
    const samples = [];
    for (let i = 0; i < 5; i++) {
      const a = Date.now();
      const r = await api("/karaoke/time");
      const b = Date.now();
      if (r.ok) samples.push([a, Date.parse(r.data.now), b]);
    }
    offsetMs = clockOffset(samples);
  }

  function el(tag, style, text) {
    const n = document.createElement(tag);
    if (style) Object.assign(n.style, style);
    if (text != null) n.textContent = text;
    return n;
  }
  function button(label, onClick, primary) {
    const c = cfg.colors;
    const b = el("button", {
      width: "100%", minHeight: "64px", fontSize: "21px", fontWeight: "700", borderRadius: "16px",
      margin: "8px 0", cursor: "pointer", border: "2px solid " + c.deep_green,
      background: primary ? c.deep_green : c.green_tint, color: primary ? c.card_cream : c.green_ink,
    }, label);
    b.type = "button";
    b.addEventListener("click", function () { onClick(b); });
    return b;
  }
  function say(text, error) {
    const m = document.getElementById("karaoke-message");
    if (!m) return;
    m.textContent = text || "";
    m.style.color = error ? "#8A3E0F" : cfg.colors.muted_ink;
  }
  function when(iso) {
    try {
      // Day, date and time in the language of the app: Hindi and Telugu names for the day and month.
      const locale = lang === "hi" ? "hi-IN" : lang === "te" ? "te-IN" : "en-IN";
      return new Date(iso).toLocaleString(locale, { hour12: true, weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    } catch (e) { return iso; }
  }

  // ---- the list --------------------------------------------------------------------------------

  async function showList() {
    stopPlayer();
    rootEl.textContent = "";
    const c = cfg.colors;
    rootEl.appendChild(button(T("back"), function () { location.href = "/"; }));
    rootEl.appendChild(el("h1", { fontSize: "28px", color: c.green_ink, margin: "8px 0" }, T("title")));
    const msg = el("div", { fontSize: "18px", minHeight: "1.4em" });
    msg.id = "karaoke-message";
    rootEl.appendChild(msg);
    const list = el("div");
    rootEl.appendChild(list);
    rootEl.appendChild(suggestForm());
    await fillList(list);
    // Keep the list current while it is open: a session that starts (or is started early) shows
    // "On now", and one that ended or was cancelled drops off, without the elder reloading.
    listTimer = setInterval(function () { fillList(list); }, LIST_POLL_MS);
  }

  async function fillList(list) {
    const c = cfg.colors;
    const r = await api("/karaoke/sessions");
    if (!list.isConnected) return;
    if (!r.ok) { say(T(r.status === 401 ? "err_signin" : "err_network"), true); return; }
    const items = r.data.items.filter(function (s) { return s.status === "live" || s.status === "scheduled"; });
    list.textContent = "";
    if (!items.length) list.appendChild(el("p", { fontSize: "20px", color: c.muted_ink }, T("none")));
    items.forEach(function (s) {
      const card = el("div", { background: c.card_cream, border: "2px solid " + c.muted_ink, borderRadius: "18px", padding: "14px", margin: "12px 0" });
      card.appendChild(el("div", { fontSize: "23px", fontWeight: "700", color: c.ink }, s.title));
      card.appendChild(el("div", { fontSize: "18px", color: c.muted_ink, margin: "4px 0" },
        (s.status === "live" ? T("live_now") : T("starts") + " " + when(s.start_at)) + " · " + s.songs.length + " " + T(s.songs.length === 1 ? "song" : "songs")));
      card.appendChild(button(T("join"), function () { join(s.id); }, true));
      list.appendChild(card);
    });
  }

  function suggestForm() {
    const c = cfg.colors;
    const box = el("div", { marginTop: "26px", borderTop: "2px solid " + c.muted_ink, paddingTop: "14px" });
    box.appendChild(el("h2", { fontSize: "22px", color: c.green_ink, margin: "6px 0" }, T("suggest_title")));
    box.appendChild(el("p", { fontSize: "17px", color: c.muted_ink, margin: "4px 0" }, T("suggest_hint")));
    const field = { width: "100%", minHeight: "56px", fontSize: "20px", borderRadius: "12px", border: "2px solid " + c.muted_ink, background: c.card_cream, color: c.ink, boxSizing: "border-box", padding: "0 12px", margin: "6px 0" };
    const title = el("input", field);
    title.setAttribute("aria-label", T("suggest_name"));
    title.placeholder = T("suggest_name");
    const note = el("input", field);
    note.setAttribute("aria-label", T("suggest_note"));
    note.placeholder = T("suggest_note");
    box.appendChild(title);
    box.appendChild(note);
    // The answer goes right under the button (not the top of the page): that is where the elder is looking.
    const status = el("div", { fontSize: "19px", minHeight: "1.4em", margin: "8px 0" });
    status.setAttribute("role", "status");
    const tell = function (text, error) { status.textContent = text; status.style.color = error ? "#8A3E0F" : c.green_ink; };
    box.appendChild(button(T("suggest_send"), async function (b) {
      if (!title.value.trim()) { tell(T("suggest_empty"), true); return; }
      b.disabled = true;
      const r = await api("/karaoke/suggestions", "POST", { title: title.value.trim(), note: note.value.trim() });
      b.disabled = false;
      if (r.ok) { title.value = ""; note.value = ""; tell(T("suggest_sent")); } else tell(T("err_generic"), true);
    }));
    box.appendChild(status);
    return box;
  }

  // ---- the player ------------------------------------------------------------------------------

  async function loadSong(id) {
    const r = await api("/karaoke/songs/" + id);
    if (!r.ok) throw new Error("song " + r.status);
    const url = await loadRecording(r.data);
    return { song: r.data, timed: timeLines(r.data), url: url };
  }

  async function loadRecording(song) {
    const resp = await fetch(cfg.gateway + song.audio_url, { headers: { Authorization: "Bearer " + token() } });
    if (!resp.ok) throw new Error("audio " + resp.status);
    return URL.createObjectURL(await resp.blob());
  }

  /** An organiser may change a song's words or recording until its session starts: read the songs
   *  already loaded again, and keep the old copy of any that cannot be read. */
  async function recheckSongs(mine) {
    mine.checking = true;
    try {
      for (const id of Object.keys(mine.songs)) {
        const r = await api("/karaoke/songs/" + id);
        if (current !== mine) return;
        const old = mine.songs[id];
        if (!r.ok || JSON.stringify(r.data) === JSON.stringify(old.song)) continue;
        let url = old.url;
        if (r.data.audio_url !== old.song.audio_url) {
          url = await loadRecording(r.data);
          if (current !== mine) { URL.revokeObjectURL(url); return; }
          URL.revokeObjectURL(old.url);
          if (mine.audio.dataset.song === id) delete mine.audio.dataset.song;
        }
        mine.songs[id] = { song: r.data, timed: timeLines(r.data), url: url };
        mine.shown = ""; // draw the line on screen again
      }
    } catch (e) {
      // Keep what is loaded; the next check tries again.
    } finally {
      mine.checked = Date.now();
      mine.checking = false;
    }
  }

  async function join(sessionId) {
    stopPlayer();
    rootEl.textContent = "";
    const c = cfg.colors;
    const audio = el("audio");
    audio.preload = "auto";
    // Unlock audio with this tap: later play() calls then work when the session starts by itself.
    try { audio.play().catch(function () {}); audio.pause(); } catch (e) { /* not ready yet */ }
    current = { id: sessionId, session: null, songs: {}, audio: audio, timer: null, shown: "", checked: Date.now(), checking: false, waiting: false };
    rootEl.appendChild(button(T("leave"), function () { showList(); }));
    const head = el("div", { fontSize: "24px", fontWeight: "700", color: c.green_ink, margin: "6px 0" });
    const badge = el("div", { fontSize: "20px", fontWeight: "700", minHeight: "1.4em", margin: "6px 0" });
    badge.setAttribute("aria-live", "polite");
    const stage = el("div", { background: "#2a1608", borderRadius: "18px", padding: "18px 14px", minHeight: "9em", display: "flex", flexDirection: "column", justifyContent: "center", gap: "10px", textAlign: "center" });
    const who = el("div", { fontSize: "15px", fontWeight: "800", letterSpacing: ".06em", textTransform: "uppercase", minHeight: "1.2em" });
    const line = el("div", { fontSize: "34px", fontWeight: "800", lineHeight: "1.35", minHeight: "1.4em" });
    line.className = "karaoke-line";
    const next = el("div", { fontSize: "18px", color: "#8f7458", minHeight: "1.4em" });
    stage.appendChild(who); stage.appendChild(line); stage.appendChild(next);
    const msg = el("div", { fontSize: "17px", minHeight: "1.4em", margin: "8px 0" });
    msg.id = "karaoke-message";
    const tap = button(T("tap_sound"), function () { audio.play().catch(function () {}); tap.style.display = "none"; }, true);
    tap.style.display = "none";
    [head, badge, stage, tap, msg, audio].forEach(function (n) { rootEl.appendChild(n); });
    current.view = { head: head, badge: badge, who: who, line: line, next: next, tap: tap };
    say(T("loading"));
    const mine = current;
    await syncClock();
    await refresh();
    if (current !== mine) return;
    if (!mine.session) { say(T("err_audio"), true); return; }
    // Play as soon as each song arrives (frame() shows the title of one still loading), rather
    // than after the whole session has downloaded.
    mine.timer = setInterval(refresh, POLL_MS);
    requestAnimationFrame(frame);
    try {
      for (const s of mine.session.songs) {
        const loaded = await loadSong(s.song_id);
        // Left while it downloaded: drop it quietly, there is nothing to report.
        if (current !== mine) { URL.revokeObjectURL(loaded.url); return; }
        mine.songs[s.song_id] = loaded;
        say("");
      }
    } catch (e) {
      if (current === mine) say(T("err_audio"), true);
    }
  }

  async function refresh() {
    const mine = current;
    if (!mine) return;
    const r = await api("/karaoke/sessions/" + mine.id);
    if (current !== mine || !r.ok) return;
    mine.session = r.data;
    // While waiting, now and then; and once more as it starts, since a song cannot change after.
    const waiting = r.data.status === "scheduled";
    const due = waiting ? Date.now() - mine.checked >= SONG_RECHECK_MS : mine.waiting && r.data.status === "live";
    mine.waiting = waiting;
    if (due && !mine.checking) recheckSongs(mine);
  }

  function frame() {
    if (!current) return;
    requestAnimationFrame(frame);
    const s = current.session, v = current.view;
    if (!s) return;
    v.head.textContent = s.title;
    const audio = current.audio;
    if (s.status === "cancelled") { v.badge.textContent = T("cancelled"); audio.pause(); return; }
    const pos = (serverNow() - Date.parse(s.start_at)) / 1000;
    if (pos < 0) {
      v.badge.textContent = T("starts_in") + " " + formatWait(-pos);
      v.badge.style.color = cfg.colors.muted_ink;
      clearLine(v);
      return;
    }
    if (pos >= s.total_duration_s) { v.badge.textContent = T("ended"); clearLine(v); audio.pause(); return; }
    const at = songAt(s, pos);
    if (!at) { v.badge.textContent = T("next_song"); clearLine(v); audio.pause(); return; }
    const entry = s.songs[at.index], loaded = current.songs[entry.song_id];
    if (!loaded) { v.badge.textContent = entry.title; return; }
    if (audio.dataset.song !== entry.song_id) {
      audio.src = loaded.url;
      audio.dataset.song = entry.song_id;
    }
    if (audio.paused || Math.abs(audio.currentTime - at.songPos) > DRIFT_S) {
      if (audio.readyState >= 1) audio.currentTime = at.songPos;
      if (audio.paused) audio.play().then(function () { v.tap.style.display = "none"; }).catch(function () { v.tap.style.display = "block"; });
    }
    const i = lineAt(loaded.timed, at.songPos);
    if (i < 0) { v.badge.textContent = "🎵 " + entry.title; clearLine(v); return; }
    const ln = loaded.timed[i], lead = ln.phase === "lead";
    const key = entry.song_id + ":" + i;
    if (current.shown !== key) {
      current.shown = key;
      v.badge.textContent = lead ? T("listen_lead") : T("your_turn");
      v.badge.style.color = lead ? "#b5541c" : "#1f7a4d";
      v.who.textContent = lead ? T("lead") : T("everyone");
      v.who.style.color = lead ? "#f0924f" : "#5fd39a";
      v.line.textContent = "";
      v.spans = ln.words.map(function (w) { const sp = el("span", null, w); sp.className = "w"; v.line.appendChild(sp); return sp; });
      const nx = loaded.timed[i + 1];
      v.next.textContent = nx ? T("next") + " " + nx.text : "";
    }
    fills(ln, at.songPos).forEach(function (p, j) { if (v.spans[j]) v.spans[j].style.setProperty("--p", (p * 100).toFixed(1) + "%"); });
  }

  function clearLine(v) { current.shown = ""; v.line.textContent = ""; v.who.textContent = ""; v.next.textContent = ""; v.spans = []; }
  function formatWait(s) {
    s = Math.ceil(s);
    if (s < 60) return s + "s";
    const m = Math.floor(s / 60);
    return m < 60 ? m + " min" : Math.floor(m / 60) + " h " + (m % 60) + " min";
  }
  function stopPlayer() {
    if (listTimer) { clearInterval(listTimer); listTimer = null; }
    if (!current) return;
    if (current.timer) clearInterval(current.timer);
    if (current.audio) current.audio.pause();
    Object.keys(current.songs).forEach(function (k) { try { URL.revokeObjectURL(current.songs[k].url); } catch (e) {} });
    current = null;
  }

  function addStyle() {
    const style = document.createElement("style");
    style.textContent =
      ".karaoke-line .w{display:inline-block;margin:0 .14em;color:transparent;-webkit-background-clip:text;background-clip:text;" +
      "background-image:linear-gradient(90deg,#ffffff 0 var(--p,0%),#8f7458 var(--p,0%) 100%)}" +
      "#karaoke-root button:focus-visible,#karaoke-root input:focus-visible{outline:4px solid " + cfg.colors.deep_green + ";outline-offset:3px}";
    document.head.appendChild(style);
  }

  function start(config) {
    cfg = config;
    lang = uiLanguage();
    rootEl = document.getElementById("karaoke-root");
    if (!rootEl) return;
    addStyle();
    showList();
  }

  root.SatKaraoke = Object.assign({ start: start }, logic);
})(typeof window !== "undefined" ? window : globalThis);
