// The load test's listener in a real browser: it does what a person and the listen page's Reflex
// half do around satsang_player.js and satsang_cards.js (press play, ask for the card once a
// second) and writes what happens to the console. Settings come after the "#" of the address.
(function () {
  "use strict";

  var q = new URLSearchParams(location.hash.slice(1));
  var t0 = Number(q.get("t0"));
  var ends = t0 + Number(q.get("duration"));
  var startedAt = null;
  var stalledAt = null;
  var stalls = [];
  var frag = null; // the segment being played
  var sampled = 0;
  var shown = {};
  var said = "";
  var done = false;

  function now() {
    return Date.now() / 1000;
  }

  function log(ev, fields) {
    console.log("LOAD16 " + JSON.stringify(Object.assign({ ev: ev, t: now() }, fields)));
  }

  localStorage.setItem("satsandesh_my_id", q.get("token"));
  localStorage.setItem("sat_prefs", JSON.stringify({ lang: q.get("lang"), locked: true }));

  var audio = document.getElementById("satsang-audio");
  audio.dataset.url = "/hls/" + q.get("sid") + ".m3u8";
  document.getElementById("satsang-cards-config").dataset.session = q.get("sid");

  // the player keeps its hls.js to itself: note it as it is made, to know which segment is playing
  var Real = window.Hls;
  window.Hls = class extends Real {
    constructor(config) {
      super(config);
      this.on(Real.Events.FRAG_CHANGED, function (event, data) {
        frag = data.frag;
      });
    }
  };

  function resumed() {
    if (stalledAt !== null && now() - stalledAt >= 0.25) stalls.push({ at: stalledAt, s: now() - stalledAt });
    stalledAt = null;
  }

  audio.addEventListener("playing", function () {
    if (startedAt === null) startedAt = now();
    resumed();
  });
  audio.addEventListener("waiting", function () {
    if (startedAt !== null && stalledAt === null) stalledAt = now();
  });

  function end() {
    done = true;
    resumed();
    log("end", { started_at: startedAt, stalls: stalls, skips: 0 });
  }

  function tick() {
    if (done) return;
    if (now() >= ends) return end();
    var player = window.satsang.status();
    if (player.status === "failed" && said !== "player " + player.error_kind) {
      said = "player " + player.error_kind;
      log("fail", { what: "player", kind: player.error_kind });
    }
    var cards = window.satsangCards.status();
    if (cards.note && said !== "card " + cards.note) {
      said = "card " + cards.note;
      log("fail", { what: "card", kind: cards.note });
    }
    if (cards.card) {
      var key = cards.card.id + " " + cards.card.in_your_language;
      if (!shown[key]) {
        shown[key] = true;
        log("card", { id: cards.card.id, own: cards.card.in_your_language });
      }
    }
    if (startedAt !== null && frag && now() - sampled >= 5) {
      sampled = now();
      log("sample", { seq: frag.sn, off: audio.currentTime - frag.start });
    }
  }

  log("hello", {
    lang: q.get("lang"),
    aac: !!window.MediaSource && MediaSource.isTypeSupported('audio/mp4; codecs="mp4a.40.2"'),
  });
  var wait = Math.max(0, t0 + Math.random() * Number(q.get("spread")) - now());
  setTimeout(function () {
    log("play", {});
    window.satsang.play();
  }, wait * 1000);
  setTimeout(function () {
    setInterval(tick, 1000);
  }, Math.max(0, t0 - now()) * 1000);
})();
