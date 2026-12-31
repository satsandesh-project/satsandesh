// The moderator's pranam review (/pranam-review): one global, `window.pranamReview` = { mount,
// leave }. Plain JavaScript so tests/js/pranam_review.test.js can run this very file under Node.
//
// It draws the whole page into <main id="pranam-review">. The sign-in is /satsang-admin's: the token
// is kept in sessionStorage under the same key and sent only as the Authorization header. It never
// reaches the elder app's server.
//
// A person approves every pranam after hearing all of it: the approve buttons stay off until the
// recording has played to its end. The list is read again every 15 s, in place: it never stops what
// is playing, and the card being heard does not move under the person's finger.
(function (root) {
  "use strict";

  var LOOK_MS = 15000;
  var TOKEN_KEY = "satsang_admin_token";
  var LANG_KEY = "satsang_admin_lang";
  var LANGS = [["en", "English"], ["te", "తెలుగు"], ["hi", "हिन्दी"]];
  var REASONS = ["unclear", "not_a_pranam", "hurtful", "private_details", "other"];
  var ADVICE = { ALLOW: "advice_fine", NUDGE: "advice_careful", HOLD: "advice_careful", BLOCK: "advice_careful" };
  var GONE = { shown: "gone_shown", declined: "gone_declined", removed: "gone_removed", withdrawn: "gone_withdrawn" };
  var CSS = [
    "#pranam-review{display:block;box-sizing:border-box;width:100%;min-height:100vh;background:#F7F0E3;",
    "padding:16px max(12px,calc((100% - 880px) / 2)) 120px;color:#2A2118;font-size:1.125rem;line-height:1.5;",
    "overflow-wrap:anywhere;font-family:Mulish,'Noto Sans Telugu','Noto Sans Devanagari',system-ui,sans-serif}",
    "#pranam-review *{box-sizing:border-box}",
    "#pranam-review [hidden]{display:none !important}",
    "#pranam-review h1{font-size:2rem;margin:8px 0}",
    "#pranam-review h2{font-size:1.5rem;margin:8px 0}",
    "#pranam-review p{margin:6px 0}",
    ".pr-row{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:8px 0}",
    ".pr-btn{min-height:56px;padding:8px 20px;border-radius:14px;border:2px solid #2A2118;background:#FFFCF6;",
    "color:#2A2118;font:inherit;font-weight:800;cursor:pointer}",
    ".pr-btn:disabled{opacity:.45;cursor:default}",
    ".pr-btn[aria-pressed='true']{background:#2A2118;color:#FFFFFF}",
    ".pr-main{background:#1F4034;border-color:#1F4034;color:#FFFFFF}",
    ".pr-choice{flex:1 1 12rem;min-height:64px}",
    ".pr-list{list-style:none;margin:0;padding:0}",
    ".pr-card{background:#FFFCF6;border:2px solid #C9B58E;border-radius:20px;padding:16px;margin:16px 0}",
    ".pr-small{color:#4A3F2E;font-size:1rem}",
    ".pr-label{color:#4A3F2E;font-weight:800;margin-top:14px !important}",
    ".pr-heard{font-size:1.375rem}",
    ".pr-strong{font-weight:800}",
    ".pr-message{background:#FBEFD5;border:2px solid #2A2118;border-radius:12px;padding:10px 14px;font-weight:800}",
    "#pranam-review input{display:block;width:100%;min-height:60px;margin:8px 0;padding:0 16px;border-radius:12px;",
    "border:2px solid #2A2118;background:#FFFFFF;color:#2A2118;font:inherit}",
  ].join("\n");

  var heard = {}; // ids played to their end in this tab
  var page = null;
  var player = null;
  var playing = "";
  var playSeq = 0;
  var sounds = {};

  function token() {
    try {
      return root.sessionStorage.getItem(TOKEN_KEY) || "";
    } catch (e) {
      return "";
    }
  }

  function language() {
    var chosen = "";
    try {
      chosen = root.localStorage.getItem(LANG_KEY) || "";
      if (!chosen) chosen = (JSON.parse(root.localStorage.getItem("sat_prefs") || "{}") || {}).lang;
    } catch (e) {
      chosen = "";
    }
    return chosen === "te" || chosen === "hi" ? chosen : "en";
  }

  function say(key) {
    return (page && page.texts[page.lang][key]) || "";
  }

  function el(tag, cls, text) {
    var node = root.document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function button(act, cls, text) {
    var node = el("button", "pr-btn" + (cls ? " " + cls : ""), text);
    node.type = "button";
    node.setAttribute("data-act", act);
    return node;
  }

  function set(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  function arrange(parent, nodes) {
    Array.prototype.slice.call(parent.children).forEach(function (child) {
      if (nodes.indexOf(child) === -1) parent.removeChild(child);
    });
    nodes.forEach(function (node, i) {
      if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] || null);
    });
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

  function request(used, method, path, body) {
    var headers = { Authorization: "Bearer " + used };
    if (body) headers["Content-Type"] = "application/json";
    return root.fetch(page.gateway + path, {
      method: method,
      headers: headers,
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  // --- playing --------------------------------------------------------------------------------

  function paintPlaying() {
    if (!page) return;
    page.host.querySelectorAll('[data-act="play"]').forEach(function (b) {
      set(b, say(b.getAttribute("data-id") === playing ? "stop" : "play"));
    });
  }

  function stopAudio() {
    playSeq += 1;
    playing = "";
    if (player && !player.paused) player.pause();
    paintPlaying();
  }

  function sound(card) {
    var mine = playSeq;
    var id = card.id;
    player.src = sounds[id];
    // only the natural end of this recording counts as having heard it
    player.onended = function () {
      if (mine !== playSeq) return;
      heard[id] = true;
      stopAudio();
      if (page && page.cards[id]) paint(page.cards[id]);
    };
    var started = player.play();
    if (started && started.catch) {
      started.catch(function () {
        if (mine !== playSeq) return;
        stopAudio();
        note(card, "press_play");
      });
    }
  }

  async function play(card) {
    if (playing === card.id) return stopAudio();
    stopAudio();
    if (!player) player = new root.Audio();
    playing = card.id;
    note(card, "");
    paintPlaying();
    if (sounds[card.id]) return sound(card);
    var mine = playSeq;
    var arrival = page;
    var status = 0;
    try {
      var resp = await request(token(), "GET", "/pranams/review/" + encodeURIComponent(card.id) + "/audio");
      status = resp.status;
      if (resp.ok) {
        var blob = await resp.blob();
        if (page !== arrival) return;
        sounds[card.id] = root.URL.createObjectURL(blob);
        if (mine === playSeq) sound(card);
        return;
      }
    } catch (e) {
      // said below
    }
    if (mine !== playSeq || page !== arrival) return;
    stopAudio();
    if (status === 404) {
      card.gone = "gone_withdrawn";
      paint(card);
      load();
    } else {
      note(card, "no_audio");
    }
  }

  // --- a card ---------------------------------------------------------------------------------

  function note(card, key) {
    card.note = key;
    paint(card);
  }

  function build(card) {
    var node = el("li", "pr-card");
    node.setAttribute("data-card", card.id);
    var p = (card.parts = { node: node });

    p.gone = el("p", "pr-message");
    p.gone.setAttribute("role", "alert");
    p.ok = button("ok", "", say("ok"));
    p.answers = el("p", "pr-small", say("answers"));
    p.announcement = el("p", "pr-strong");
    p.day = el("p", "pr-small");
    p.name = el("h2", "");
    p.length = el("p", "pr-small");
    p.own = el("p", "pr-small", say("own"));
    p.ownWaiting = el("p", "pr-strong", say("own_waiting"));
    p.play = button("play", "pr-main", say("play"));
    p.play.setAttribute("data-id", card.id);
    p.heard = el("p", "pr-heard");
    p.englishLabel = el("p", "pr-label", say("english_label"));
    p.english = el("p", "");
    p.english.setAttribute("lang", "en");
    p.advice = el("p", "pr-strong");
    p.words = el("p", "pr-strong");

    p.actions = el("div", "");
    p.approve = el("div", "");
    p.listen = el("p", "pr-strong");
    p.listen.setAttribute("role", "status");
    var choices = el("div", "pr-row");
    // the two look alike on purpose: neither is the default
    p.voiceOnly = button("voice_only", "pr-choice", say("voice_only"));
    p.voiceWords = button("voice_words", "pr-choice", say("voice_words"));
    choices.append(p.voiceOnly, p.voiceWords);
    p.noWords = el("p", "pr-small", say("no_words"));
    p.approve.append(p.listen, el("p", "pr-label", say("approve")), choices, p.noWords);
    p.decline = button("decline", "", say("decline"));
    p.takeDown = button("take_down", "", say("take_down"));
    p.reasons = el("div", "");
    p.why = el("p", "pr-strong");
    var reasonRow = el("div", "pr-row");
    REASONS.forEach(function (reason) {
      var b = button("reason", "", say("reason_" + reason));
      b.setAttribute("data-reason", reason);
      reasonRow.append(b);
    });
    p.reasons.append(p.why, reasonRow, button("go_back", "", say("go_back")));
    p.actions.append(p.approve, p.decline, p.takeDown, p.reasons);
    p.note = el("p", "pr-message");
    p.note.setAttribute("role", "alert");

    node.append(
      p.gone, p.ok, p.answers, p.announcement, p.day, p.name, p.length, p.own, p.ownWaiting, p.play,
      el("p", "pr-label", say("heard_label")), p.heard, p.englishLabel, p.english,
      p.advice, p.words, p.actions, p.note
    );
    node.addEventListener("click", function (e) {
      clicked(card, e);
    });
  }

  function paint(card) {
    if (!page || !card.parts) return;
    var p = card.parts;
    var item = card.item;
    var waiting = page.tab === "waiting";

    p.gone.hidden = p.ok.hidden = !card.gone;
    set(p.gone, card.gone ? say(card.gone) : "");
    set(p.announcement, item.announcement.text);
    p.announcement.setAttribute("lang", item.announcement.language);
    set(p.day, day(item.announcement.published_at));
    set(p.name, item.display_name);
    set(p.length, say("seconds").replace("{n}", String(item.seconds)));
    p.own.hidden = !item.is_mine;
    p.ownWaiting.hidden = !(waiting && item.is_mine) || !!card.gone;
    set(p.heard, item.transcript || say("no_transcript"));
    p.heard.setAttribute("lang", item.transcript ? item.transcript_language : page.lang);
    p.englishLabel.hidden = p.english.hidden = !item.english;
    set(p.english, item.english || "");
    var advice = item.advice ? ADVICE[item.advice.action] || "advice_careful" : "advice_none";
    set(p.advice, say("advice_label") + " " + say(advice));
    p.words.hidden = waiting || !item.words;
    set(p.words, item.words ? say("words_shown") + " " + item.words.text : "");

    p.actions.hidden = !!card.gone;
    p.approve.hidden = !waiting || item.is_mine; // the gateway refuses it: another moderator has to
    var done = !!heard[card.id];
    set(p.listen, say(done ? "heard_done" : "listen_first"));
    p.voiceOnly.disabled = !done || card.busy;
    p.voiceWords.disabled = !done || card.busy || !item.transcript;
    p.noWords.hidden = !!item.transcript;
    p.decline.hidden = !waiting || card.choosing;
    p.takeDown.hidden = waiting || card.choosing;
    p.reasons.hidden = !card.choosing;
    set(p.why, say(waiting ? "decline_why" : "take_down_why"));
    p.reasons.querySelectorAll("button").forEach(function (b) {
      b.disabled = card.busy;
    });
    p.note.hidden = !card.note;
    set(p.note, card.note ? say(card.note) : "");
    paintPlaying();
  }

  function clicked(card, e) {
    var target = e.target.closest("[data-act]");
    if (!target || target.disabled) return;
    var act = target.getAttribute("data-act");
    page.anchor = card.id;
    if (act === "play") {
      play(card);
    } else if ((act === "voice_only" || act === "voice_words") && heard[card.id]) {
      decide(card, "approve", { show_words: act === "voice_words" });
    } else if (act === "decline" || act === "take_down" || act === "go_back") {
      card.choosing = act !== "go_back";
      note(card, "");
    } else if (act === "reason") {
      var verb = page.tab === "waiting" ? "decline" : "remove";
      decide(card, verb, { reason: target.getAttribute("data-reason") });
    } else if (act === "ok") {
      if (playing === card.id) stopAudio();
      drop(card.id);
      show();
    }
  }

  async function decide(card, verb, body) {
    if (card.busy || card.gone) return;
    var used = token();
    var arrival = page;
    card.busy = true;
    note(card, "");
    try {
      var path = "/pranams/" + encodeURIComponent(card.id) + "/" + verb;
      var resp = await request(used, "POST", path, body);
      if (page !== arrival || token() !== used) return;
      if (resp.ok) {
        if (playing === card.id) stopAudio();
        drop(card.id);
        page.banner = "done_" + verb;
        show();
        load();
        return;
      }
      if (resp.status === 401) return signedOut(used);
      if (resp.status === 403) return forbidden();
      if (resp.status === 409 || resp.status === 404) {
        var detail = "";
        try {
          detail = String((await resp.json()).detail || "");
        } catch (e) {
          detail = "";
        }
        if (/no words/.test(detail)) {
          card.note = "no_words";
        } else if (/recording/.test(detail)) {
          card.note = "no_audio"; // swept: nobody else decided it, and it can still be declined
        } else {
          var state = detail.match(/this pranam is (\w+)/);
          card.gone = (state && GONE[state[1]]) || "gone_other";
          card.choosing = false;
          load();
        }
      } else {
        card.note = "not_saved";
      }
    } catch (e) {
      card.note = "not_saved";
    } finally {
      card.busy = false;
      paint(card);
    }
  }

  // --- the list -------------------------------------------------------------------------------

  function drop(id) {
    delete page.cards[id];
    page.order = page.order.filter(function (other) {
      return other !== id;
    });
  }

  function newCard(item) {
    var card = { id: item.id, item: item, gone: "", note: "", choosing: false, busy: false };
    build(card);
    page.cards[card.id] = card;
    return card;
  }

  // Put the cards on the screen in `page.order`. The one being heard (or last pressed) stays where
  // it is on the screen: the page is scrolled by as much as it would have moved.
  function show() {
    var anchor = page.cards[playing || page.anchor];
    var node = anchor && anchor.parts.node;
    var top = node && node.isConnected ? node.getBoundingClientRect().top : null;
    arrange(
      page.list,
      page.order.map(function (id) {
        return page.cards[id].parts.node;
      })
    );
    page.order.forEach(function (id) {
      paint(page.cards[id]);
    });
    page.empty.hidden = page.order.length > 0 || (!page.loaded && !!page.problem);
    set(page.empty, !page.loaded ? say("loading") : say(page.tab === "waiting" ? "empty_waiting" : "empty_shown"));
    page.bannerLine.hidden = !page.banner;
    set(page.bannerLine, page.banner ? say(page.banner) : "");
    page.problemLine.hidden = !page.problem;
    set(page.problemLine, page.problem ? say(page.problem) : "");
    if (top !== null && node.isConnected) {
      var moved = node.getBoundingClientRect().top - top;
      if (moved) root.scrollBy(0, moved);
    }
  }

  // A new reading of the list. A card that has gone from it is removed, except the one being heard
  // or one that still has something to tell ("someone else has already...").
  function take(items) {
    var listed = {};
    var order = items.map(function (item) {
      listed[item.id] = true;
      var card = page.cards[item.id];
      if (card) card.item = item;
      else newCard(item);
      return item.id;
    });
    page.order.forEach(function (id, at) {
      if (listed[id]) return;
      var card = page.cards[id];
      if (card && (card.gone || card.busy || playing === id)) {
        if (!card.busy) {
          card.gone = card.gone || "gone_other";
          card.choosing = false;
        }
        order.splice(Math.min(at, order.length), 0, id);
      } else {
        delete page.cards[id];
      }
    });
    page.order = order;
  }

  async function load() {
    var arrival = page;
    var used = token();
    if (!arrival || !used || arrival.blocked) return;
    var mine = ++arrival.asked;
    arrival.lookedAt = root.Date.now();
    var items = null;
    var status = 0;
    try {
      var resp = await request(used, "GET", "/pranams/review?state=" + arrival.tab);
      status = resp.status;
      if (resp.ok) items = (await resp.json()).items || [];
    } catch (e) {
      items = null;
    }
    // a later reading (another tab, a decision) wins over this one
    if (page !== arrival || mine !== arrival.asked) return;
    if (status === 401) return signedOut(used);
    if (status === 403) return forbidden();
    if (items) {
      arrival.problem = "";
      arrival.loaded = true;
      take(items);
    } else {
      arrival.problem = arrival.loaded ? "stale" : "load_error";
    }
    show();
  }

  // --- signing in and out ---------------------------------------------------------------------

  function emptyList() {
    page.cards = {};
    page.order = [];
    page.loaded = false;
    page.anchor = "";
    page.banner = "";
    page.asked += 1; // a list still on its way is not wanted
  }

  function forgetToken() {
    try {
      root.sessionStorage.removeItem(TOKEN_KEY);
    } catch (e) {}
  }

  function leaveSession() {
    stopAudio();
    emptyList();
    Object.keys(sounds).forEach(function (id) {
      root.URL.revokeObjectURL(sounds[id]);
    });
    sounds = {};
    heard = {};
  }

  // Only the token that was refused is thrown away: a late answer must not undo a new sign-in.
  function signedOut(used) {
    if (token() !== used) return;
    forgetToken();
    leaveSession();
    page.problem = "bad_token";
    build_page();
  }

  function forbidden() {
    page.blocked = true;
    leaveSession();
    page.problem = "forbidden";
    build_page();
  }

  function signIn() {
    var field = page.host.querySelector("#pranam-token");
    var value = field ? String(field.value || "").trim() : "";
    if (!value) return;
    field.value = "";
    try {
      root.sessionStorage.setItem(TOKEN_KEY, value);
    } catch (e) {
      return;
    }
    page.problem = "";
    page.blocked = false;
    build_page();
    load();
  }

  function signOut() {
    forgetToken();
    leaveSession();
    page.problem = "";
    page.blocked = false;
    build_page();
  }

  // --- the page -------------------------------------------------------------------------------

  function build_page() {
    var host = page.host;
    var signedIn = !!token();
    host.textContent = "";
    host.setAttribute("lang", page.lang);

    var top = el("div", "pr-row");
    top.append(el("h1", "", say("title")));
    if (signedIn) top.append(button("sign_out", "", say("sign_out")));
    var langs = el("div", "pr-row");
    langs.setAttribute("role", "group");
    langs.append(el("span", "pr-strong", say("lang_label")));
    LANGS.forEach(function (pair) {
      var b = button("lang", "", pair[1]);
      b.setAttribute("data-lang", pair[0]);
      b.setAttribute("lang", pair[0]);
      b.setAttribute("aria-pressed", String(pair[0] === page.lang));
      langs.append(b);
    });
    page.bannerLine = el("p", "pr-message");
    page.bannerLine.setAttribute("role", "status");
    page.problemLine = el("p", "pr-message");
    page.problemLine.setAttribute("role", "alert");
    host.append(top, langs, page.bannerLine, page.problemLine);

    page.list = el("ul", "pr-list");
    page.empty = el("p", "pr-strong");
    if (!signedIn) {
      var label = el("label", "pr-strong", say("token_label"));
      label.htmlFor = "pranam-token";
      var field = el("input", "");
      field.id = "pranam-token";
      field.type = "password";
      field.autocomplete = "off";
      field.spellcheck = false;
      field.addEventListener("keydown", function (e) {
        if (e.key === "Enter") signIn();
      });
      host.append(
        el("h2", "", say("sign_in_title")),
        el("p", "", say("sign_in_body")),
        label,
        field,
        button("sign_in", "pr-main", say("sign_in"))
      );
    } else if (!page.blocked) {
      var tabs = el("div", "pr-row");
      ["waiting", "shown"].forEach(function (tab) {
        var b = button("tab_" + tab, "", say("tab_" + tab));
        b.setAttribute("aria-pressed", String(tab === page.tab));
        tabs.append(b);
      });
      host.append(tabs, page.empty, page.list);
    }
    // the cards are rebuilt in the words now in use, keeping what each was in the middle of
    Object.keys(page.cards).forEach(function (id) {
      build(page.cards[id]);
    });
    show();
  }

  function chooseTab(tab) {
    if (page.tab === tab) return;
    stopAudio();
    page.tab = tab;
    emptyList();
    page.problem = "";
    build_page();
    load();
  }

  function onClick(e) {
    var target = e.target.closest("[data-act]");
    if (!target || !page) return;
    var act = target.getAttribute("data-act");
    if (act === "sign_in") signIn();
    else if (act === "sign_out") signOut();
    else if (act === "tab_waiting") chooseTab("waiting");
    else if (act === "tab_shown") chooseTab("shown");
    else if (act === "lang") {
      page.lang = target.getAttribute("data-lang");
      try {
        root.localStorage.setItem(LANG_KEY, page.lang);
      } catch (err) {}
      build_page();
    }
  }

  function visibility() {
    if (page && root.document.visibilityState !== "hidden") load();
  }

  function tick() {
    if (!page) return;
    if (!page.host.isConnected) return leave();
    if (root.document.visibilityState === "hidden") return;
    if (root.Date.now() - page.lookedAt >= LOOK_MS) load();
  }

  function mount() {
    var host = root.document.getElementById("pranam-review");
    if (!host) return;
    if (page && page.host === host) return;
    if (page) leave();
    var texts;
    try {
      texts = JSON.parse(host.dataset.texts);
    } catch (e) {
      return;
    }
    if (!root.document.getElementById("pranam-review-style")) {
      var style = root.document.createElement("style");
      style.id = "pranam-review-style";
      style.textContent = CSS;
      root.document.head.appendChild(style);
    }
    page = {
      host: host, texts: texts, lang: language(), gateway: host.dataset.gateway || "",
      tab: "waiting", cards: {}, order: [], loaded: false, anchor: "", banner: "", problem: "",
      blocked: false, asked: 0, lookedAt: root.Date.now(),
    };
    host.addEventListener("click", onClick);
    root.document.addEventListener("visibilitychange", visibility);
    page.timer = root.setInterval(tick, 1000);
    build_page();
    load();
  }

  function leave() {
    if (!page) return;
    stopAudio();
    root.clearInterval(page.timer);
    page.host.removeEventListener("click", onClick);
    root.document.removeEventListener("visibilitychange", visibility);
    Object.keys(sounds).forEach(function (id) {
      root.URL.revokeObjectURL(sounds[id]);
    });
    sounds = {};
    page = null;
  }

  root.pranamReview = { mount: mount, leave: leave };
  mount(); // if the page is already there when the script arrives
})(typeof window !== "undefined" ? window : this);
