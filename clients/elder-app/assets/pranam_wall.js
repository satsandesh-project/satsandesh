// The Pranam Wall (/pranam-wall): one global, `window.pranamWall` = { mount, leave }.
// Plain JavaScript on purpose, so tests/js/pranam_wall.test.js can run this very file under Node.
//
// It draws the whole page into <main id="pranam-wall">, which gives it the gateway's address
// (data-gateway) and the words in three languages (data-texts). Nothing goes to the elder app's
// server. The person's id is read from this browser and sent only as the Authorization header.
//
// Recording: press and hold, or tap to start and tap to stop; 1 to 15 seconds. NOTHING is sent until
// "Send". An unsent recording stays (also across leaving and coming back) until it is sent or the
// person chooses "Again". The press and release handling is assets/satsang_ask.js, copied and grown.
//
// The page is painted from what is known, in place: looking for new voices every 15 s must not
// replace a button under a finger, a recording waiting to be sent, or the voice being played.
(function (root) {
  "use strict";

  var MIN_MS = 1000;
  var MAX_MS = 15000;
  var TAP_MS = 500; // a press shorter than this is a tap: it records until the next tap
  var LOOK_MS = 15000;
  // [what MediaRecorder is asked for, what the gateway is told it got]
  var TYPES = [
    ["audio/webm;codecs=opus", "webm_opus"],
    ["audio/webm", "webm_opus"],
    ["audio/ogg;codecs=opus", "ogg_opus"],
  ];
  // Behind a white initial; tests/test_pranam_wall.py checks the contrast of each.
  var WARM = ["#8A3E0F", "#7A2E2E", "#6B3A1E", "#5C4A0E", "#7A3B00"];
  var CSS = [
    "#pranam-wall{display:block;box-sizing:border-box;width:100%;min-height:100vh;background:#F7F0E3;",
    "padding:16px max(12px,calc((100% - 40rem) / 2)) 120px;",
    "color:#2A2118;font-size:1.25rem;line-height:1.5;overflow-wrap:anywhere;",
    "font-family:Mulish,'Noto Sans Telugu','Noto Sans Devanagari',system-ui,sans-serif}",
    "#pranam-wall *{box-sizing:border-box}",
    "#pranam-wall [hidden]{display:none !important}",
    "#pranam-wall h1{font-size:2rem;margin:8px 0}",
    "#pranam-wall p{margin:8px 0}",
    "#pranam-wall a{color:#2A2118;font-weight:700;display:inline-block;min-height:48px;padding:8px 0}",
    ".pw-card{background:#FFFCF6;border:2px solid #C9B58E;border-radius:20px;padding:16px;margin:0 0 24px}",
    ".pw-day{color:#4A3F2E;font-weight:700}",
    ".pw-words{font-size:1.5rem;font-weight:700}",
    ".pw-btn{display:block;width:100%;min-height:64px;margin:8px 0;padding:10px 16px;border-radius:16px;",
    "border:2px solid #2A2118;background:#FFFCF6;color:#2A2118;font:inherit;font-weight:800;cursor:pointer}",
    ".pw-btn:disabled{opacity:.6}",
    ".pw-main{background:#1F4034;border-color:#1F4034;color:#FFFFFF}",
    ".pw-record{min-height:88px;display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:12px;",
    "background:#1F4034;border-color:#1F4034;color:#FFFFFF;touch-action:none;user-select:none;",
    "-webkit-user-select:none;-webkit-touch-callout:none}",
    ".pw-record.pw-live{background:#8A1C1C;border-color:#2A2118}",
    ".pw-ring{--fill:0;flex:none;width:64px;height:64px;border-radius:50%;display:flex;align-items:center;",
    "justify-content:center;background:conic-gradient(#FFD166 calc(var(--fill)*360deg),rgba(255,255,255,.3) 0)}",
    ".pw-ring span{width:48px;height:48px;border-radius:50%;background:#1F4034;display:flex;",
    "align-items:center;justify-content:center;font-size:24px}",
    ".pw-live .pw-ring span{background:#8A1C1C}",
    ".pw-mode{font-weight:700;text-align:center}",
    ".pw-draft,.pw-mine{border:3px solid #1F4034;border-radius:16px;padding:12px;margin:12px 0}",
    ".pw-state{font-weight:800}",
    ".pw-note{font-weight:800;color:#6B1111}",
    ".pw-wall{border-top:2px solid #C9B58E;margin-top:16px;padding-top:8px}",
    ".pw-tiles{list-style:none;margin:0;padding:0}",
    ".pw-tile{min-height:88px;display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:12px;margin:8px 0;",
    "background:#FBEFD5;border-radius:16px}",
    ".pw-initial{flex:none;width:64px;height:64px;border-radius:50%;display:flex;align-items:center;",
    "justify-content:center;color:#FFFFFF;font-size:28px;font-weight:800}",
    ".pw-who{flex:1 1 10rem;min-width:0}",
    ".pw-name{font-weight:800;margin:0 !important}",
    ".pw-said{margin:0 !important}",
    ".pw-small{color:#4A3F2E;font-size:1rem;margin:0 !important}",
    ".pw-tile .pw-btn{flex:1 1 8rem;width:auto;margin:0}",
  ].join("\n");

  // --- what is kept -----------------------------------------------------------------------------
  // `drafts` and `owner` outlive leaving the page; everything else is rebuilt on arrival.
  var drafts = {}; // announcement id -> an unsent recording
  var owner = "";
  var page = null; // the arrival: {host, words, lang, gateway, cards, ...}; null when not on screen
  var rec = null; // the one recording being made
  var generation = 0; // a late microphone is thrown away
  var player = null;
  var playing = ""; // the key of what is sounding (or being fetched to sound)
  var playSeq = 0;
  var sounds = {}; // key -> object URL, fetched once
  var lastPress = 0;

  function identity() {
    try {
      return root.localStorage.getItem("satsandesh_my_id") || "";
    } catch (e) {
      return "";
    }
  }

  function prefs() {
    try {
      return JSON.parse(root.localStorage.getItem("sat_prefs") || "{}") || {};
    } catch (e) {
      return {};
    }
  }

  function say(key) {
    return (page && page.words[key]) || "";
  }

  function el(tag, cls, text) {
    var node = root.document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function button(act, cls, text) {
    var node = el("button", "pw-btn" + (cls ? " " + cls : ""), text);
    node.type = "button";
    node.setAttribute("data-act", act);
    return node;
  }

  function set(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  // Put `nodes` into `parent` in this order, moving only what is out of place.
  function arrange(parent, nodes) {
    Array.prototype.slice.call(parent.children).forEach(function (child) {
      if (nodes.indexOf(child) === -1) parent.removeChild(child);
    });
    nodes.forEach(function (node, i) {
      if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] || null);
    });
  }

  function uuid() {
    var c = root.crypto;
    if (c.randomUUID) return c.randomUUID();
    var bytes = c.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    var hex = Array.prototype.map.call(bytes, function (b) {
      return (b + 256).toString(16).slice(1);
    });
    return [hex.slice(0, 4), hex.slice(4, 6), hex.slice(6, 8), hex.slice(8, 10), hex.slice(10)]
      .map(function (part) {
        return part.join("");
      })
      .join("-");
  }

  // The first letter as it is read: with its vowel signs, and a joined consonant in Telugu or Hindi.
  function initial(name) {
    var rest = String(name).trim();
    var out = "";
    var letter = /^[\s\S]\p{M}*/u;
    do {
      var next = rest.match(letter);
      if (!next) break;
      out += next[0];
      rest = rest.slice(next[0].length);
    } while (/[\u094D\u0C4D]$/.test(out) && /^\p{L}/u.test(rest));
    return out.toLocaleUpperCase();
  }

  function warm(name) {
    var sum = 0;
    for (var i = 0; i < name.length; i++) sum += name.charCodeAt(i);
    return WARM[sum % WARM.length];
  }

  function day(value) {
    var date = new Date(value);
    if (isNaN(date.getTime())) return "";
    return new Intl.DateTimeFormat(page.lang + "-IN", {
      weekday: "long",
      day: "numeric",
      month: "long",
    }).format(date);
  }

  function request(method, path, body, type) {
    var headers = { Authorization: "Bearer " + owner };
    if (type) headers["Content-Type"] = type;
    return root.fetch(page.gateway + path, { method: method, headers: headers, body: body });
  }

  // --- playing: one voice at a time -------------------------------------------------------------

  function paintPlaying() {
    if (!page) return;
    page.host.querySelectorAll("[data-key]").forEach(function (b) {
      set(b, say(b.getAttribute("data-key") === playing ? "stop" : b.getAttribute("data-idle")));
      nameButton(b);
    });
  }

  // A tile's button says whose voice it is, and a screen reader must hear what it does now.
  function nameButton(b) {
    var who = b.getAttribute("data-name");
    if (who === null) return;
    var does = b.getAttribute("data-key") === playing ? "stop" : "play";
    b.setAttribute("aria-label", say(does) + " " + who);
  }

  function stopAudio() {
    playSeq += 1;
    playing = "";
    if (player && !player.paused) player.pause();
    paintPlaying();
  }

  function sound(key, url, card) {
    var mine = playSeq;
    player.src = url;
    player.onended = function () {
      if (mine === playSeq) stopAudio();
    };
    var started = player.play();
    if (started && started.catch) {
      started.catch(function () {
        if (mine !== playSeq) return;
        stopAudio();
        note(card, "n_press_play");
      });
    }
  }

  // `path` is what to fetch; with `url` given there is nothing to fetch.
  async function play(key, path, card, url) {
    if (playing === key) return stopAudio();
    stopAudio();
    if (!player) player = new root.Audio();
    playing = key;
    note(card, "");
    paintPlaying();
    var known = url || sounds[key];
    if (known) return sound(key, known, card); // at once, inside the tap: iPhones insist
    var mine = playSeq;
    var arrival = page;
    var status = 0;
    try {
      var resp = await request("GET", path);
      status = resp.status;
      if (resp.ok) {
        var blob = await resp.blob();
        if (page !== arrival) return;
        sounds[key] = root.URL.createObjectURL(blob);
        if (mine === playSeq) sound(key, sounds[key], card);
        return;
      }
    } catch (e) {
      // said below
    }
    if (mine !== playSeq || page !== arrival) return;
    stopAudio();
    note(card, status === 404 ? "n_gone" : "n_no_audio");
    if (status === 404) loadWall(card);
  }

  // --- recording --------------------------------------------------------------------------------

  function supported() {
    var devices = root.navigator && root.navigator.mediaDevices;
    var Recorder = root.MediaRecorder;
    if (!devices || !devices.getUserMedia || !Recorder || !Recorder.isTypeSupported) return null;
    for (var i = 0; i < TYPES.length; i++) {
      if (Recorder.isTypeSupported(TYPES[i][0])) return TYPES[i];
    }
    return null;
  }

  function stopTracks(stream) {
    if (stream) {
      stream.getTracks().forEach(function (track) {
        track.stop();
      });
    }
  }

  function listen(on) {
    var method = on ? "addEventListener" : "removeEventListener";
    root[method]("pointerup", release);
    root[method]("pointercancel", touchTaken);
  }

  function press(card) {
    if (rec) {
      // a second tap ends a tapped recording; any other press waits for this one
      if (rec.card === card && rec.mode === "tap") {
        if (rec.state === "recording") finish();
        else discard();
      }
      return;
    }
    note(card, "");
    var type = supported();
    if (!type) return note(card, "n_unsupported");
    stopAudio();
    var mine = ++generation;
    var current = {
      card: card,
      mode: "press", // until the finger lifts it may be a hold or a tap
      state: "starting",
      down: root.Date.now(),
      lifted: false,
      format: type[1],
      mime: type[0],
    };
    rec = current;
    listen(true);
    paint(card);
    root.navigator.mediaDevices
      .getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      .then(
        function (stream) {
          if (mine !== generation) return stopTracks(stream);
          if (current.lifted) {
            stopTracks(stream);
            rec = null;
            return note(card, "n_press_again");
          }
          record(current, stream);
        },
        function () {
          if (mine !== generation) return;
          listen(false);
          rec = null;
          note(card, "n_no_mic");
        }
      );
  }

  function record(current, stream) {
    var chunks = [];
    var recorder = new root.MediaRecorder(stream, {
      mimeType: current.mime,
      audioBitsPerSecond: 32000, // 15 s is about 60 KiB; the gateway takes 256 KiB
    });
    recorder.ondataavailable = function (e) {
      if (e.data && e.data.size > 0) chunks.push(e.data);
    };
    current.stream = stream;
    current.recorder = recorder;
    current.chunks = chunks;
    recorder.start();
    current.startedAt = root.Date.now();
    current.state = "recording";
    current.timer = root.setTimeout(finish, MAX_MS);
    current.ticker = root.setInterval(function () {
      paint(current.card);
    }, 100);
    paint(current.card);
  }

  function release() {
    var current = rec;
    if (!current || current.mode !== "press") return;
    listen(false);
    if (root.Date.now() - current.down < TAP_MS) {
      current.mode = "tap";
      paint(current.card);
    } else if (current.state === "recording") {
      current.mode = "hold";
      finish();
    } else {
      current.lifted = true; // the microphone is not open yet: see press()
    }
  }

  // The browser took the touch (a scroll, a call): while holding, that is not a recording.
  function touchTaken() {
    if (rec && rec.mode === "press") discard();
  }

  function clearTimers(current) {
    root.clearTimeout(current.timer);
    root.clearInterval(current.ticker);
  }

  function discard() {
    var current = rec;
    if (!current) return;
    rec = null;
    generation += 1;
    listen(false);
    clearTimers(current);
    var recorder = current.recorder;
    if (recorder && recorder.state === "recording") {
      recorder.onstop = null;
      recorder.ondataavailable = null;
      recorder.stop();
    }
    stopTracks(current.stream);
    paint(current.card);
  }

  // Stop, and keep what was said to be listened to. Never sends.
  function finish() {
    var current = rec;
    if (!current || current.state !== "recording") return;
    var ms = Math.min(MAX_MS, root.Date.now() - current.startedAt);
    if (ms < MIN_MS) {
      discard();
      return note(current.card, "n_too_short");
    }
    current.state = "stopping";
    listen(false);
    clearTimers(current);
    current.recorder.onstop = function () {
      stopTracks(current.stream);
      if (rec === current) rec = null;
      var blob = new root.Blob(current.chunks, { type: current.mime });
      var draft = {
        blob: blob,
        url: root.URL.createObjectURL(blob),
        ms: ms,
        format: current.format,
        requestId: uuid(),
        stored: null,
        sending: false,
        failed: false,
      };
      drafts[current.card.id] = draft;
      if (!page) return;
      paint(current.card);
      // hear it back at once; "Hear it" is there if the phone will not start it. Not from a page that
      // has been put away: hiding it is one of the things that stops a recording.
      if (root.document.visibilityState === "hidden") return;
      play("draft:" + current.card.id, "", current.card, draft.url);
    };
    current.recorder.stop();
  }

  function forget(id) {
    var draft = drafts[id];
    if (!draft) return;
    if (playing === "draft:" + id) stopAudio();
    root.URL.revokeObjectURL(draft.url);
    delete drafts[id];
  }

  // --- sending and taking back ------------------------------------------------------------------

  function refusal(status) {
    if (status === 409) return "n_already";
    if (status === 429) return "n_limit";
    if (status === 404) return "n_closed";
    if (status === 413 || status === 422) return "n_bad_recording";
    if (status === 401) return "need_identity";
    return "n_server";
  }

  async function send(card) {
    var draft = drafts[card.id];
    if (!draft || draft.sending) return;
    draft.sending = true;
    stopAudio();
    note(card, "");
    var trouble = "";
    var status = 0;
    try {
      if (!draft.stored) {
        var upload = await request(
          "POST",
          "/media?format=" + draft.format + "&duration_ms=" + draft.ms,
          draft.blob
        );
        if (upload.ok) draft.stored = await upload.json();
        else trouble = refusal((status = upload.status));
      }
      if (draft.stored && page) {
        var body = {
          media_ref: {
            uri: draft.stored.uri,
            format: draft.stored.format,
            duration_ms: draft.stored.duration_ms,
          },
          client_request_id: draft.requestId,
        };
        // Declared only once the person has chosen a language (as satsang_ask.js does).
        var chosen = prefs();
        if (chosen.locked && page) body.source_lang = page.lang;
        var answer = await request(
          "POST",
          "/pranams/announcements/" + encodeURIComponent(card.id),
          JSON.stringify(body),
          "application/json"
        );
        if (answer.ok) {
          card.data.my_pranam = await answer.json();
          forget(card.id);
        } else {
          trouble = refusal((status = answer.status));
        }
      }
    } catch (e) {
      trouble = "n_network";
    }
    draft.sending = false;
    draft.failed = !!trouble;
    note(card, trouble);
    if (status === 409) loadWall(card); // show the one they already have
  }

  async function takeBack(card) {
    var mine = card.data.my_pranam;
    if (!mine || card.taking) return;
    card.taking = true;
    note(card, "");
    try {
      var resp = await request("POST", "/pranams/" + encodeURIComponent(mine.id) + "/withdraw");
      if (!resp.ok) throw new Error("not taken back");
      card.data.my_pranam = await resp.json();
      card.confirm = false;
      if (playing === "tile:" + mine.id) stopAudio();
      card.taking = false;
      paint(card);
      loadWall(card);
    } catch (e) {
      card.taking = false;
      note(card, "n_take_failed");
    }
  }

  // --- a card -----------------------------------------------------------------------------------

  function note(card, key) {
    card.note = key;
    paint(card);
  }

  function playButton(key, idle) {
    var node = button("play", "", say(idle));
    node.setAttribute("data-key", key);
    node.setAttribute("data-idle", idle);
    return node;
  }

  function voice() {
    var tileNode = el("li", "pw-tile");
    var mark = el("span", "pw-initial");
    mark.setAttribute("aria-hidden", "true");
    var who = el("div", "pw-who");
    var name = el("p", "pw-name");
    var said = el("p", "pw-said");
    var small = el("p", "pw-small", say("translated"));
    who.append(name, said, small);
    var listenButton = playButton("", "play");
    tileNode.append(mark, who, listenButton);
    return { node: tileNode, mark: mark, name: name, said: said, small: small, play: listenButton };
  }

  function words(line, translated, value) {
    line.hidden = translated.hidden = !value;
    if (!value) return;
    set(line, value.text);
    line.setAttribute("lang", value.language);
    translated.hidden = !value.translated;
  }

  function paintTile(parts, item) {
    var shownName = item.display_name === "A devotee" ? say("devotee") : item.display_name;
    parts.node.setAttribute("data-tile", item.id);
    set(parts.mark, initial(shownName));
    parts.mark.style.background = warm(shownName);
    set(parts.name, shownName);
    words(parts.said, parts.small, item.words);
    parts.play.setAttribute("data-key", "tile:" + item.id);
    parts.play.setAttribute("data-name", shownName);
    nameButton(parts.play);
  }

  function build(card) {
    var node = el("article", "pw-card");
    node.setAttribute("data-card", card.id);
    var p = (card.parts = { node: node });

    p.day = el("p", "pw-day");
    p.words = el("p", "pw-words");
    p.listen = button("listen", "", say("listen"));
    p.listen.setAttribute("data-key", "ann:" + card.id);
    p.listen.setAttribute("data-idle", "listen");

    p.mine = el("div", "pw-mine");
    p.state = el("p", "pw-state");
    p.state.setAttribute("role", "status");
    p.notice = el("p", "pw-notice");
    p.ownSaid = el("p", "pw-said");
    p.ownSmall = el("p", "pw-small", say("translated"));
    p.ownPlay = playButton("", "play");
    p.take = button("take", "", say("take"));
    p.confirm = el("div", "pw-confirm");
    p.takeYes = button("take_yes", "pw-main", say("take_yes"));
    p.confirm.append(el("p", "pw-state", say("take_ask")), p.takeYes, button("take_no", "", say("take_no")));
    p.mine.append(p.state, p.notice, p.ownSaid, p.ownSmall, p.ownPlay, p.take, p.confirm);

    p.respond = el("div", "pw-respond");
    p.will = el("p", "pw-will", say("will"));
    p.record = button("record", "pw-record", "");
    p.ring = el("span", "pw-ring");
    p.ring.setAttribute("aria-hidden", "true");
    p.ring.append(el("span", "", "🎤"));
    p.label = el("span", "");
    p.record.append(p.ring, p.label);
    // a long press must not open the phone's copy-and-paste menu
    p.record.addEventListener("contextmenu", function (e) {
      e.preventDefault();
    });
    p.mode = el("p", "pw-mode");
    p.mode.setAttribute("aria-live", "polite");
    p.seconds = el("p", "pw-mode");
    p.draft = el("div", "pw-draft");
    p.hear = button("hear", "", say("hear"));
    p.hear.setAttribute("data-key", "draft:" + card.id);
    p.hear.setAttribute("data-idle", "hear");
    p.send = button("send", "pw-main", say("send"));
    p.again = button("again", "", say("again"));
    p.draft.append(el("p", "pw-state", say("not_sent_yet")), p.hear, p.send, p.again);
    p.respond.append(p.will, p.record, p.mode, p.seconds, p.draft);

    p.note = el("p", "pw-note");
    p.note.setAttribute("role", "alert");

    var wall = el("div", "pw-wall");
    p.empty = el("p", "pw-empty", say("empty_wall"));
    p.tiles = el("ul", "pw-tiles");
    p.more = button("more", "", say("more"));
    wall.append(p.empty, p.tiles, p.more);

    node.append(p.day, p.words, p.listen, p.mine, p.respond, p.note, wall);
    node.addEventListener("click", function (e) {
      clicked(card, e);
    });
    node.addEventListener("pointerdown", function (e) {
      if (!onRecord(card, e) || e.button > 0) return;
      e.preventDefault();
      lastPress = root.Date.now();
      press(card);
    });
    node.addEventListener("keydown", function (e) {
      if (!onRecord(card, e) || (e.key !== " " && e.key !== "Enter")) return;
      e.preventDefault();
      if (!e.repeat) press(card);
    });
    node.addEventListener("keyup", function (e) {
      if (!onRecord(card, e) || (e.key !== " " && e.key !== "Enter")) return;
      e.preventDefault();
      release();
    });
  }

  function onRecord(card, e) {
    return card.parts.record.contains(e.target);
  }

  function clicked(card, e) {
    var target = e.target.closest("[data-act]");
    if (!target) return;
    var act = target.getAttribute("data-act");
    var data = card.data;
    if (act === "record") {
      // Only a click with no pointer behind it (a screen reader): the rest is pointerdown's.
      if (e.detail !== 0 || root.Date.now() - lastPress < 700) return;
      var tapped = !rec;
      press(card);
      if (tapped && rec) {
        rec.mode = "tap";
        listen(false);
        paint(card);
      }
    } else if (act === "listen" && data.audio) {
      var media = String(data.audio.uri).replace(/^media:/, "");
      play("ann:" + card.id, "/media/" + encodeURIComponent(media), card);
    } else if (act === "play") {
      var key = target.getAttribute("data-key");
      play(key, "/pranams/" + encodeURIComponent(key.slice(5)) + "/audio", card);
    } else if (act === "hear" && drafts[card.id]) {
      play("draft:" + card.id, "", card, drafts[card.id].url);
    } else if (act === "send") {
      send(card);
    } else if (act === "again") {
      forget(card.id);
      note(card, "");
    } else if (act === "take" || act === "take_no") {
      card.confirm = act === "take";
      note(card, "");
    } else if (act === "take_yes") {
      takeBack(card);
    } else if (act === "more") {
      card.pages += 1;
      loadWall(card);
    }
  }

  function paint(card) {
    if (!page || !card.parts) return;
    var p = card.parts;
    var data = card.data;
    set(p.day, day(data.published_at));
    set(p.words, data.text);
    p.words.setAttribute("lang", data.language);
    p.listen.hidden = !data.audio;

    var mine = data.my_pranam;
    var live = !!mine && (mine.state === "being_checked" || mine.state === "on_the_wall");
    var draft = drafts[card.id];

    p.mine.hidden = !mine;
    if (mine) {
      var back = mine.state === "taken_back";
      set(p.state, back ? say("state_taken_back") : say("mine") + ": " + say("state_" + mine.state));
      p.notice.hidden = !mine.notice_text;
      set(p.notice, mine.notice_text || "");
      if (mine.notice_language) p.notice.setAttribute("lang", mine.notice_language);
      var own = card.items.filter(function (i) {
        return i.id === mine.id;
      })[0];
      words(p.ownSaid, p.ownSmall, back ? null : own && own.words);
      p.ownPlay.setAttribute("data-key", "tile:" + mine.id);
      p.ownPlay.hidden = back;
      p.take.hidden = back || card.confirm;
      p.confirm.hidden = back || !card.confirm;
      p.takeYes.disabled = !!card.taking;
    }

    var making = rec && rec.card === card ? rec : null;
    var recording = !!making && making.state === "recording";
    p.respond.hidden = !draft && live;
    p.record.hidden = !!draft;
    p.record.classList.toggle("pw-live", recording);
    set(p.label, say(!making ? "record" : recording ? "recording" : "starting"));
    var passed = recording ? Math.min(MAX_MS, root.Date.now() - making.startedAt) : 0;
    p.ring.style.setProperty("--fill", String(passed / MAX_MS));
    p.mode.hidden = !!draft;
    set(p.mode, say(!making ? "how" : !recording ? "starting" : making.mode === "tap" ? "tap_mode" : "hold_mode"));
    p.seconds.hidden = !recording;
    set(p.seconds, recording ? say("seconds").replace("{s}", String(Math.floor(passed / 1000))) : "");
    p.draft.hidden = !draft;
    if (draft) {
      set(p.send, say(draft.sending ? "sending" : draft.failed ? "retry" : "send"));
      p.send.disabled = p.again.disabled = draft.sending;
    }

    p.note.hidden = !card.note;
    set(p.note, card.note ? say(card.note) : "");

    var others = card.items.filter(function (i) {
      return !mine || i.id !== mine.id;
    });
    var kept = {};
    arrange(
      p.tiles,
      others.map(function (item) {
        var parts = card.voices[item.id] || voice();
        kept[item.id] = parts;
        paintTile(parts, item);
        return parts.node;
      })
    );
    card.voices = kept;
    // until the wall has been read it says so, rather than looking empty
    p.empty.hidden = card.loaded && (others.length > 0 || live);
    set(p.empty, say(card.loaded ? "empty_wall" : "loading"));
    p.more.hidden = !card.more;
    paintPlaying();
  }

  // --- reading ----------------------------------------------------------------------------------

  // Every page of a list the person has asked for, following the cursor each time.
  async function pages(path, count, idOf) {
    var items = [];
    var body = null;
    for (var n = 0; n < count; n++) {
      var after = items.length ? "?before=" + encodeURIComponent(idOf(items[items.length - 1])) : "";
      var resp = await request("GET", path + after);
      if (!resp.ok) return { status: resp.status };
      body = await resp.json();
      if (n === 0) var first = body;
      items = items.concat(body.items || []);
      if (!body.has_more) break;
    }
    return { status: 200, items: items, more: !!(body && body.has_more), first: first };
  }

  async function loadWall(card) {
    var arrival = page;
    if (!arrival) return;
    if (card.loading) {
      card.stale = true;
      return;
    }
    card.loading = true;
    try {
      var path = "/pranams/announcements/" + encodeURIComponent(card.id);
      var got = await pages(path, card.pages, function (i) {
        return i.id;
      });
      if (page !== arrival) return;
      if (got.status === 200) {
        card.items = got.items;
        card.more = got.more;
        card.loaded = true;
        if (got.first.announcement) card.data = got.first.announcement;
        paint(card);
      }
    } catch (e) {
      // what is on the screen stays; the next look tries again
    } finally {
      card.loading = false;
      if (card.stale) {
        card.stale = false;
        loadWall(card);
      }
    }
  }

  async function loadList() {
    var arrival = page;
    var got;
    try {
      got = await pages("/pranams/announcements", arrival.pages, function (i) {
        return i.message_id;
      });
    } catch (e) {
      got = { status: 0 };
    }
    if (page !== arrival) return;
    if (got.status === 401) return askToJoin();
    if (got.status !== 200) {
      if (!arrival.listed) showStatus("load_error", "reload");
      return;
    }
    arrival.listed = true;
    showStatus(got.items.length ? "" : "empty_list", "");
    var next = got.items.map(function (item) {
      var card = arrival.cards[item.message_id];
      if (card) card.data = item;
      else card = newCard(item);
      return card;
    });
    // one with a recording waiting is never taken off the screen
    Object.keys(arrival.cards).forEach(function (id) {
      var card = arrival.cards[id];
      if (next.indexOf(card) !== -1) return;
      if (drafts[id] || (rec && rec.card === card)) next.push(card);
      else delete arrival.cards[id];
    });
    arrange(
      arrival.list,
      next.map(function (card) {
        return card.parts.node;
      })
    );
    next.forEach(paint);
    arrival.older.hidden = !got.more;
    next.forEach(function (card) {
      if (card.watched) return;
      card.watched = true;
      if (arrival.observer) arrival.observer.observe(card.parts.node);
      else {
        card.inView = true;
        loadWall(card);
      }
    });
  }

  function newCard(item) {
    var card = {
      id: item.message_id,
      data: item,
      items: [],
      voices: {},
      pages: 1,
      more: false,
      loaded: false,
      inView: false,
      note: "",
      confirm: false,
    };
    build(card);
    page.cards[card.id] = card;
    return card;
  }

  async function look() {
    var arrival = page;
    arrival.lookedAt = root.Date.now();
    await loadList();
    if (page !== arrival) return;
    Object.keys(arrival.cards).forEach(function (id) {
      var card = arrival.cards[id];
      if (card.inView) loadWall(card);
    });
  }

  // --- arriving and leaving ---------------------------------------------------------------------

  function showStatus(key, act) {
    page.status.textContent = "";
    page.status.hidden = !key;
    if (!key) return;
    page.status.append(el("p", "pw-state", say(key)));
    if (act) page.status.append(button(act, "pw-main", say(act)));
  }

  function askToJoin() {
    page.list.textContent = "";
    page.older.hidden = true;
    page.cards = {};
    showStatus("need_identity", "");
    var home = el("a", "", say("go_home"));
    home.href = "/";
    page.status.append(home);
  }

  function seen(entries) {
    if (!page) return;
    entries.forEach(function (entry) {
      var card = page.cards[entry.target.getAttribute("data-card")];
      if (!card) return;
      card.inView = entry.isIntersecting;
      if (card.inView && !card.loaded) loadWall(card);
    });
  }

  function visibility() {
    if (!page) return;
    if (root.document.visibilityState === "hidden") {
      if (rec && rec.state === "recording") finish();
      else discard();
      stopAudio();
    } else if (owner) {
      look();
    }
  }

  function warnUnsent(e) {
    if (Object.keys(drafts).length) {
      e.preventDefault();
      e.returnValue = "";
    }
  }

  function tick() {
    if (!page) return;
    if (!page.host.isConnected) return leave();
    if (root.document.visibilityState === "hidden" || !owner) return;
    if (root.Date.now() - page.lookedAt >= LOOK_MS) look();
  }

  function style() {
    var doc = root.document;
    if (doc.getElementById("pranam-wall-style")) return;
    var node = doc.createElement("style");
    node.id = "pranam-wall-style";
    node.textContent = CSS;
    doc.head.appendChild(node);
  }

  function mount() {
    var host = root.document.getElementById("pranam-wall");
    if (!host) return;
    if (page && page.host === host) return;
    if (page) leave();
    var texts;
    try {
      texts = JSON.parse(host.dataset.texts);
    } catch (e) {
      return;
    }
    var chosen = prefs().lang;
    var lang = chosen === "te" || chosen === "hi" ? chosen : "en";
    var me = identity();
    if (me !== owner) {
      // someone else's phone now: the last person's unsent recording is not theirs
      Object.keys(drafts).forEach(forget);
      owner = me;
    }
    style();
    page = { host: host, words: texts[lang], lang: lang, gateway: host.dataset.gateway || "", cards: {}, pages: 1, listed: false };
    host.textContent = "";
    host.setAttribute("lang", lang);
    var back = el("a", "", "← " + say("back"));
    back.href = "/";
    page.status = el("div", "pw-status");
    page.status.setAttribute("role", "status");
    page.list = el("div", "pw-list");
    page.older = button("older", "", say("older"));
    page.older.hidden = true;
    host.append(back, el("h1", "", say("title")), page.status, page.list, page.older);
    page.onClick = function (e) {
      var target = e.target.closest("[data-act]");
      var act = target && target.getAttribute("data-act");
      if (act === "older") {
        page.pages += 1;
        loadList();
      } else if (act === "reload") {
        showStatus("loading", "");
        look();
      }
    };
    host.addEventListener("click", page.onClick);
    root.document.addEventListener("visibilitychange", visibility);
    root.addEventListener("beforeunload", warnUnsent);
    if (!owner) return askToJoin();
    if (root.IntersectionObserver) {
      page.observer = new root.IntersectionObserver(seen, { rootMargin: "200px" });
    }
    page.timer = root.setInterval(tick, 1000);
    showStatus("loading", "");
    look();
  }

  function leave() {
    if (!page) return;
    discard();
    stopAudio();
    root.clearInterval(page.timer);
    if (page.observer) page.observer.disconnect();
    page.host.removeEventListener("click", page.onClick);
    root.document.removeEventListener("visibilitychange", visibility);
    Object.keys(sounds).forEach(function (key) {
      root.URL.revokeObjectURL(sounds[key]);
    });
    sounds = {};
    page = null;
  }

  root.pranamWall = { mount: mount, leave: leave };
  mount(); // if the page is already there when the script arrives
})(typeof window !== "undefined" ? window : this);
