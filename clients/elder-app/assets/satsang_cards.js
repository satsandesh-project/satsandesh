// The speaker's cards, for the listener: one global, `window.satsangCards` = { status, play, stop }.
// Plain JavaScript on purpose, so tests/test_satsang_cards.py can run this very file under Node.
//
//   status()  Called by the page once a second. Returns what to show now, and, as a side effect,
//             reads the gateway when it is time (about every 4 s, and once more at the moment a card
//             runs out, to learn at once what replaces it): GET /sessions/{id}/captions/current, about every
//             4 s (plus or minus 1 s), with the last ETag so an unchanged card costs a 304 and no
//             work (W12-5). Only while the satsang is live (#satsang-cards-config data-live=1).
//             { card, wait_s, ended, note, lang }
//               card   null, or { id, text, language, in_your_language, pending, degraded,
//                      left_s, audio }  -- only once the stream has caught up with the speaker
//                      (the card's own hold-back, `visible_in_s`, W12-6) and until it comes down
//                      by itself (`expires_in_s`, W12-7). Both are counted here from the moment
//                      the answer arrived, so no clock has to agree with the server's.
//               wait_s seconds until a card that is on its way is to be shown, else 0
//               audio  "none" | "loading" | "ready" | "playing" | "failed"
//               note   "" | "network" | "server" | "no_identity"
//   play()    A tap on "hear it". The sound is fetched ahead of the tap (so the tap itself can
//             start it: a phone refuses sound that is not started by a touch), but never played
//             by itself (W12-3). It does not touch the satsang's own <audio> element.
//   stop()    Stop the sound.
//
// A dropped connection leaves the card where it is: the next good read replaces it.
// The listener's id is read from this browser and sent only as the Authorization header.
(function (root) {
  "use strict";

  var POLL_MS = 4000;
  var FAIL_MS = 8000; // after a failed read, wait longer before asking again
  var JITTER_MS = 1000;
  var PREFETCH_JITTER_MS = 3000; // spreads the sound requests of many listeners apart

  var s = fresh("");

  function fresh(session) {
    return {
      session: session,
      etag: "",
      card: null,
      receivedAt: 0,
      askedAfter: -1,
      ended: false,
      note: "",
      nextAt: 0,
      looking: false,
      audio: { state: "none", card: "", element: null, url: "", timer: null },
    };
  }

  function config() {
    var el = root.document.getElementById("satsang-cards-config");
    return (el && el.dataset) || {};
  }

  function identity() {
    return root.localStorage.getItem("satsandesh_my_id") || "";
  }

  function prefs() {
    try {
      return JSON.parse(root.localStorage.getItem("sat_prefs") || "{}") || {};
    } catch (e) {
      return {};
    }
  }

  function lang() {
    var chosen = prefs().lang;
    return chosen === "te" || chosen === "hi" ? chosen : "en";
  }

  function sync() {
    var session = config().session || "";
    if (session !== s.session) {
      dropAudio(s);
      s = fresh(session);
    }
  }

  function dropAudio(current) {
    var a = current.audio;
    if (a.timer !== null) root.clearTimeout(a.timer);
    if (a.element && !a.element.paused) a.element.pause();
    if (a.url) root.URL.revokeObjectURL(a.url);
    current.audio = { state: "none", card: "", element: null, url: "", timer: null };
  }

  function nextWait(ms) {
    return ms + Math.round((root.Math.random() - 0.5) * 2 * JITTER_MS);
  }

  async function look() {
    var current = s;
    if (current.looking || current.ended || !current.session) return;
    if (config().live !== "1") return;
    if (!identity()) {
      current.note = "no_identity";
      return;
    }
    var now = root.Date.now();
    if (now < current.nextAt && !ended(current, now)) return;
    if (current.card) current.askedAfter = current.receivedAt; // once for this card, not every turn
    current.looking = true;
    var url = (config().gateway || "") + "/sessions/" + current.session + "/captions/current";
    // Declared only once the person has chosen: before that the gateway uses what it knows.
    if (prefs().locked) url += "?lang=" + lang();
    var headers = { Authorization: "Bearer " + identity() };
    if (current.etag) headers["If-None-Match"] = current.etag;
    try {
      var resp = await root.fetch(url, { headers: headers });
      if (current !== s) return; // the screen moved to another satsang meanwhile
      current.nextAt = root.Date.now() + nextWait(POLL_MS);
      if (resp.status === 304) {
        current.note = "";
      } else if (resp.status === 401) {
        current.note = "no_identity";
      } else if (!resp.ok) {
        current.note = "server";
        current.nextAt = root.Date.now() + nextWait(FAIL_MS);
      } else {
        var body = await resp.json();
        current.note = "";
        current.etag = (resp.headers && resp.headers.get("etag")) || "";
        take(current, body);
      }
    } catch (e) {
      if (current !== s) return;
      current.note = "network";
      current.nextAt = root.Date.now() + nextWait(FAIL_MS);
    } finally {
      current.looking = false;
    }
  }

  // The card on the screen has just run out. When the speaker replaces a card the gateway keeps the
  // old one up until the new one is due, so the poll that finds the new one should not wait for its
  // turn: ask once, at once. (Once per card: a card that is still there after the ask is not asked
  // about again until the normal turn.)
  function ended(current, now) {
    var c = current.card;
    if (!c || current.askedAfter === current.receivedAt) return false;
    return now >= current.receivedAt + c.expires_in_s * 1000;
  }

  function take(current, body) {
    var over = body.session_status === "ended" || body.session_status === "cancelled";
    if (over) {
      current.ended = true;
      current.card = null;
      dropAudio(current);
      return;
    }
    var c = body.card || null;
    if (c === null) {
      current.card = null;
      dropAudio(current);
      return;
    }
    if (current.audio.card && current.audio.card !== c.id) dropAudio(current);
    current.card = c;
    current.receivedAt = root.Date.now();
  }

  function view() {
    var c = s.card;
    if (c === null) return { card: null, wait_s: 0 };
    var now = root.Date.now();
    var visibleAt = s.receivedAt + c.visible_in_s * 1000;
    var expiresAt = s.receivedAt + c.expires_in_s * 1000;
    if (now >= expiresAt) return { card: null, wait_s: 0 };
    if (now < visibleAt) return { card: null, wait_s: Math.ceil((visibleAt - now) / 1000) };
    prefetch(c);
    return {
      wait_s: 0,
      card: {
        id: c.id,
        text: c.text,
        language: c.language,
        in_your_language: !!c.in_your_language,
        pending: !!c.translation_pending,
        degraded: !!c.degraded,
        left_s: Math.max(0, Math.ceil((expiresAt - now) / 1000)),
        audio: c.audio_url ? s.audio.state : "none",
      },
    };
  }

  // The sound is asked for once, a few seconds after the card is up, then kept until the card goes.
  function prefetch(c) {
    var a = s.audio;
    if (!c.audio_url || a.card === c.id) return;
    var current = s;
    a.card = c.id;
    a.state = "loading";
    a.timer = root.setTimeout(function () {
      a.timer = null;
      fetchSound(current, c);
    }, Math.round(root.Math.random() * PREFETCH_JITTER_MS));
  }

  async function fetchSound(current, c) {
    var a = current.audio;
    try {
      var resp = await root.fetch((config().gateway || "") + c.audio_url, {
        headers: { Authorization: "Bearer " + identity() },
      });
      if (current !== s || a.card !== c.id) return;
      if (!resp.ok) {
        a.state = "failed";
        return;
      }
      var blob = await resp.blob();
      if (current !== s || a.card !== c.id) return;
      a.url = root.URL.createObjectURL(blob);
      a.element = new root.Audio();
      a.element.src = a.url;
      a.element.onended = function () {
        if (a.state === "playing") a.state = "ready";
      };
      a.state = "ready";
    } catch (e) {
      if (current === s && a.card === c.id) a.state = "failed";
    }
  }

  function play() {
    var a = s.audio;
    if (a.state === "playing") return stop();
    if (a.state !== "ready" || !a.element) return;
    a.state = "playing";
    var started = a.element.play();
    if (started && started.catch) {
      started.catch(function () {
        a.state = "failed";
      });
    }
  }

  function stop() {
    var a = s.audio;
    if (a.element && !a.element.paused) a.element.pause();
    if (a.state === "playing") a.state = "ready";
  }

  function status() {
    sync();
    look();
    var shown = view();
    return {
      card: shown.card,
      wait_s: shown.wait_s,
      ended: s.ended,
      note: s.note,
      lang: lang(),
    };
  }

  root.satsangCards = { status: status, play: play, stop: stop };
})(typeof window !== "undefined" ? window : this);
