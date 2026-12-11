/*
 * The bhajan karaoke admin page (elder app, /sing-admin): make a song by tapping along to its
 * recording, or change one (assets/karaoke_tap.js, in English, Hindi or Telugu), or add one from
 * a ready lyrics file; schedule a session from songs, start a session now or cancel it, and
 * decide suggestions. The rest is English only, for organisers.
 *
 * The administrator's signed token is pasted once and kept in sessionStorage (gone when the tab
 * closes), never in Reflex state, and sent only as the Authorization header. The gateway decides
 * who may do what; a wrong or unsigned token gets its 401/403 shown here.
 */
(function (root) {
  "use strict";
  const KEY = "karaoke_admin_token";
  let cfg = null, rootEl = null;
  // The tap-to-time section is made once and moved back in on every render, so a song half tapped
  // survives the other sections' refreshes.
  let tapBox = null, tap = null;

  function token() { try { return sessionStorage.getItem(KEY) || ""; } catch (e) { return ""; } }
  function el(tag, style, text) {
    const n = document.createElement(tag);
    if (style) Object.assign(n.style, style);
    if (text != null) n.textContent = text;
    return n;
  }
  const FIELD = { width: "100%", minHeight: "48px", fontSize: "17px", borderRadius: "10px", border: "2px solid #6E6047", background: "#FFFCF6", color: "#2A2118", boxSizing: "border-box", padding: "6px 10px", margin: "4px 0" };
  function field(tag, label, attrs) {
    const wrap = el("label", { display: "block", margin: "8px 0", fontSize: "16px", fontWeight: "600" }, label);
    const f = el(tag, FIELD);
    Object.assign(f, attrs || {});
    wrap.appendChild(f);
    return { wrap: wrap, input: f };
  }
  function btn(label, onClick, kind) {
    const b = el("button", { minHeight: "48px", fontSize: "17px", fontWeight: "700", borderRadius: "12px", margin: "6px 6px 6px 0", padding: "0 16px", cursor: "pointer",
      border: "2px solid " + (kind === "danger" ? "#8A1C1C" : "#2F5D50"), background: kind === "primary" ? "#2F5D50" : "#FFFCF6", color: kind === "primary" ? "#FFFCF6" : kind === "danger" ? "#8A1C1C" : "#1F4034" }, label);
    b.type = "button";
    b.addEventListener("click", async function () { b.disabled = true; try { await onClick(b); } finally { b.disabled = false; } });
    return b;
  }
  function note(box, text, error) { box.textContent = text; box.style.color = error ? "#8A1C1C" : "#1F4034"; }
  function section(title) {
    const s = el("section", { background: "#FFFCF6", border: "2px solid #C9B58E", borderRadius: "14px", padding: "14px", margin: "14px 0" });
    s.appendChild(el("h2", { fontSize: "21px", margin: "0 0 6px", color: "#1F4034" }, title));
    return s;
  }
  async function api(path, method, body, contentType) {
    try {
      const headers = { Authorization: "Bearer " + token() };
      if (body !== undefined) headers["Content-Type"] = contentType || "application/json";
      const resp = await fetch(cfg.gateway + path, { method: method || "GET", headers: headers,
        body: body === undefined ? undefined : contentType ? body : JSON.stringify(body) });
      let data = null;
      try { data = await resp.json(); } catch (e) { data = null; }
      return { ok: resp.ok, status: resp.status, data: data };
    } catch (e) { return { ok: false, status: 0, data: null }; }
  }
  function why(r) {
    if (r.status === 0) return "No connection to the gateway.";
    if (r.status === 401) return "Your token was not accepted: paste a signed administrator token.";
    if (r.status === 403) return "This token is not for an administrator or moderator.";
    const d = r.data && r.data.detail;
    return "Failed (" + r.status + ")" + (d ? ": " + (typeof d === "string" ? d : JSON.stringify(d)) : "");
  }

  function signIn() {
    const s = section("Sign in");
    const f = field("input", "Administrator token (signed)", { type: "password", autocomplete: "off" });
    const msg = el("div");
    s.appendChild(f.wrap);
    s.appendChild(btn("Use this token", function () {
      try { sessionStorage.setItem(KEY, f.input.value.trim()); } catch (e) {}
      f.input.value = "";
      render();
    }, "primary"));
    s.appendChild(btn("Sign out", function () { try { sessionStorage.removeItem(KEY); } catch (e) {} render(); }));
    s.appendChild(msg);
    note(msg, token() ? "Signed in for this tab." : "Not signed in.");
    return s;
  }

  async function songs() {
    const s = section("Songs");
    const msg = el("div");
    const r = await api("/karaoke/songs");
    if (!r.ok) { note(msg, why(r), true); s.appendChild(msg); return s; }
    if (!r.data.items.length) s.appendChild(el("p", null, "No songs yet."));
    r.data.items.forEach(function (x) {
      const row = el("div", { borderTop: "1px solid #C9B58E", padding: "8px 0", display: "flex", alignItems: "center", flexWrap: "wrap", gap: "8px" });
      row.appendChild(el("div", { flex: "1", fontSize: "17px" }, x.title + " · " + x.language + " · " + Math.round(x.duration_s) + "s" + (x.has_audio ? "" : " · NO RECORDING")));
      row.appendChild(btn("Edit", function () { return tap.edit(x.id); }));
      s.appendChild(row);
    });
    s.appendChild(msg);
    return s;
  }

  function addSong(onDone) {
    const s = section("Add a song from a lyrics file");
    s.appendChild(el("p", { fontSize: "15px", color: "#4A3F2E" },
      "Lyrics file: JSON with title, language (hi, te, en...), duration_s and lines [{t, end, phase: lead|you, text, words?}]. Then the recording (mp3, ogg, m4a or webm)."));
    const lyr = field("input", "Lyrics file (.json)", { type: "file", accept: ".json,application/json" });
    const audio = field("input", "Recording", { type: "file", accept: "audio/*" });
    const msg = el("div");
    s.appendChild(lyr.wrap); s.appendChild(audio.wrap);
    s.appendChild(btn("Upload song", async function () {
      const jf = lyr.input.files[0], af = audio.input.files[0];
      if (!jf || !af) return note(msg, "Choose both the lyrics file and the recording.", true);
      let song;
      try { song = JSON.parse(await jf.text()); } catch (e) { return note(msg, "The lyrics file is not valid JSON.", true); }
      if (song.duration != null && song.duration_s == null) song.duration_s = song.duration;
      const body = { title: song.title, language: song.language, duration_s: song.duration_s, lines: song.lines };
      const made = await api("/karaoke/songs", "POST", body);
      if (!made.ok) return note(msg, why(made), true);
      const type = af.type === "audio/x-m4a" ? "audio/mp4" : af.type || "audio/mpeg";
      const up = await api("/karaoke/songs/" + made.data.id + "/audio", "PUT", af, type);
      if (!up.ok) return note(msg, "Lyrics saved, recording failed: " + why(up), true);
      note(msg, "Added: " + made.data.title);
      lyr.input.value = ""; audio.input.value = "";
      onDone();
    }, "primary"));
    s.appendChild(msg);
    return s;
  }

  async function schedule(onDone) {
    const s = section("Schedule a session");
    const title = field("input", "Session title", { placeholder: "Sunday evening bhajans" });
    const startAt = field("input", "Starts at (your local time)", { type: "datetime-local" });
    const songs = field("select", "Songs, in order (hold Ctrl to pick several)", { multiple: true, size: 6 });
    const msg = el("div");
    const list = await api("/karaoke/songs");
    if (list.ok) list.data.items.forEach(function (x) {
      const o = el("option", null, x.title + " (" + x.language + ", " + Math.round(x.duration_s) + "s" + (x.has_audio ? "" : ", NO RECORDING") + ")");
      o.value = x.id;
      songs.input.appendChild(o);
    }); else note(msg, why(list), true);
    [title.wrap, startAt.wrap, songs.wrap].forEach(function (n) { s.appendChild(n); });
    s.appendChild(btn("Schedule", async function () {
      const ids = Array.from(songs.input.selectedOptions).map(function (o) { return o.value; });
      if (!title.input.value.trim() || !startAt.input.value || !ids.length) return note(msg, "Give a title, a start time and at least one song.", true);
      const r = await api("/karaoke/sessions", "POST", { title: title.input.value.trim(), start_at: new Date(startAt.input.value).toISOString(), song_ids: ids });
      if (!r.ok) return note(msg, why(r), true);
      note(msg, "Scheduled: " + r.data.title + ". It starts by itself.");
      onDone();
    }, "primary"));
    s.appendChild(msg);
    return s;
  }

  async function sessions() {
    const s = section("Sessions");
    const msg = el("div");
    const r = await api("/karaoke/sessions");
    if (!r.ok) { note(msg, why(r), true); s.appendChild(msg); return s; }
    if (!r.data.items.length) s.appendChild(el("p", null, "No sessions yet."));
    r.data.items.forEach(function (x) {
      const row = el("div", { borderTop: "1px solid #C9B58E", padding: "8px 0" });
      row.appendChild(el("div", { fontWeight: "700", fontSize: "17px" }, x.title + " · " + x.status.toUpperCase()));
      row.appendChild(el("div", { fontSize: "15px", color: "#4A3F2E" }, new Date(x.start_at).toLocaleString() + " · " + x.songs.map(function (y) { return y.title; }).join(", ")));
      if (x.status === "scheduled") row.appendChild(btn("Start now", async function () {
        const a = await api("/karaoke/sessions/" + x.id + "/start-now", "POST", {});
        a.ok ? render() : note(msg, why(a), true);
      }, "primary"));
      if (x.status === "scheduled" || x.status === "live") row.appendChild(btn("Cancel", async function () {
        if (!window.confirm("Cancel \"" + x.title + "\" for everyone?")) return;
        const a = await api("/karaoke/sessions/" + x.id + "/cancel", "POST", {});
        a.ok ? render() : note(msg, why(a), true);
      }, "danger"));
      s.appendChild(row);
    });
    s.appendChild(msg);
    return s;
  }

  async function suggestions() {
    const s = section("Suggestions");
    const msg = el("div");
    const r = await api("/karaoke/suggestions");
    if (!r.ok) { note(msg, why(r), true); s.appendChild(msg); return s; }
    if (!r.data.items.length) s.appendChild(el("p", null, "No suggestions yet."));
    r.data.items.forEach(function (x) {
      const row = el("div", { borderTop: "1px solid #C9B58E", padding: "8px 0" });
      row.appendChild(el("div", { fontWeight: "700", fontSize: "17px" }, x.title + " · " + x.status));
      row.appendChild(el("div", { fontSize: "15px", color: "#4A3F2E" }, (x.note ? x.note + " · " : "") + "from " + x.suggested_by_name));
      if (x.status === "pending") ["accepted", "declined"].forEach(function (d) {
        row.appendChild(btn(d === "accepted" ? "Accept" : "Decline", async function () {
          const a = await api("/karaoke/suggestions/" + x.id + "/decide", "POST", { status: d });
          a.ok ? render() : note(msg, why(a), true);
        }, d === "accepted" ? "primary" : "danger"));
      });
      s.appendChild(row);
    });
    s.appendChild(msg);
    return s;
  }

  async function render() {
    rootEl.textContent = "";
    rootEl.appendChild(el("h1", { fontSize: "26px", color: "#1F4034" }, "Bhajan sessions: admin"));
    rootEl.appendChild(signIn());
    if (!token()) return;
    if (!tapBox) {
      tapBox = el("section", { background: "#FFFCF6", border: "2px solid #2F5D50", borderRadius: "14px", padding: "14px", margin: "14px 0" });
      tap = root.SatKaraokeTap.mount(tapBox, { cfg: cfg, api: api, why: why, onSaved: render });
    }
    rootEl.appendChild(tapBox);
    rootEl.appendChild(await songs());
    rootEl.appendChild(addSong(render));
    rootEl.appendChild(await schedule(render));
    rootEl.appendChild(await sessions());
    rootEl.appendChild(await suggestions());
  }

  // The tap section previews with the elders' player logic (karaoke.js) and lives in karaoke_tap.js.
  function load(src) {
    return new Promise(function (resolve, reject) {
      const s = document.createElement("script");
      s.src = src; s.onload = resolve; s.onerror = reject;
      document.head.appendChild(s);
    });
  }

  async function start(config) {
    cfg = config;
    rootEl = document.getElementById("karaoke-admin-root");
    if (!rootEl) return;
    try {
      if (!root.SatKaraoke) await load("/karaoke.js");
      if (!root.SatKaraokeTap) await load("/karaoke_tap.js");
    } catch (e) { rootEl.textContent = "Could not load the page's scripts. Please reload."; return; }
    render();
  }

  root.SatKaraokeAdmin = { start: start, token: token };
})(typeof window !== "undefined" ? window : globalThis);
