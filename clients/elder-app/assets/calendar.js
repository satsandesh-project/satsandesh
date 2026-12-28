// The calendar in the browser: one global, `window.satsandeshCalendar`. The three calendar pages
// call it (rx.call_script, or a button's own click) and every answer is ONE JSON string.
// The gateway's address comes from #calendar-config (data-gateway).
//
//   month(year, month)   one month for /calendar; an empty month also looks up to a year ahead
//   show(date)           scroll to that day's card
//   event(id), sound(id) one event for /calendar/<id>, and its recording fetched with the sign-in
//                        header (an <audio src> cannot send one)
//   play() / hush()      from the button's own click / leaving the page
//   admin.*              /calendar-admin. The token stays in sessionStorage and in the
//                        Authorization header; it is never returned.
//
// It registers nothing and asks for no permission: reminders are satsang_remind.js.
(function (root) {
  "use strict";

  var ZONE = "Asia/Kolkata";
  var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

  function reply(data) {
    return JSON.stringify(data);
  }

  function stored(box, key) {
    try {
      return root[box].getItem(key) || "";
    } catch (e) {
      return "";
    }
  }

  function elderLang() {
    var lang;
    try {
      lang = JSON.parse(stored("localStorage", "sat_prefs") || "{}").lang;
    } catch (e) {
      lang = "";
    }
    return lang === "te" || lang === "hi" ? lang : "en";
  }

  function gateway() {
    var config = root.document.getElementById("calendar-config");
    return (config && config.dataset && config.dataset.gateway) || "";
  }

  // --- dates. A day is a plain date: formatted in UTC so no phone's zone can move it. ---

  function pad(n) {
    return (n < 10 ? "0" : "") + n;
  }

  function isoDay(year, month, day) {
    return year + "-" + pad(month) + "-" + pad(day);
  }

  function lastDay(year, month) {
    return new Date(Date.UTC(year, month, 0)).getUTCDate();
  }

  function dayDate(iso) {
    var p = String(iso).split("-");
    return new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
  }

  function format(lang, date, options) {
    if (!options.timeZone) options.timeZone = "UTC";
    return new Intl.DateTimeFormat(lang + "-IN", options).format(date);
  }

  function monthName(lang, year, month) {
    var first = new Date(Date.UTC(year, month - 1, 1));
    return format(lang, first, { month: "long", year: "numeric" });
  }

  function clock(lang, time) {
    if (!time) return "";
    var p = time.split(":");
    var when = new Date(Date.UTC(2000, 0, 1, +p[0], +p[1]));
    return format(lang, when, { hour: "numeric", minute: "2-digit", hour12: true });
  }

  function longDate(lang, iso) {
    var day = dayDate(iso);
    return (
      format(lang, day, { weekday: "long" }) +
      ", " +
      format(lang, day, { day: "numeric", month: "long", year: "numeric" })
    );
  }

  function today() {
    var parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: ZONE,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
    return parts.slice(0, 10);
  }

  // --- one request. status 0: nothing was asked, or nothing got through. ---

  function request(token, method, path, body) {
    var headers = { Authorization: "Bearer " + token };
    if (body) headers["Content-Type"] = "application/json";
    return root
      .fetch(gateway() + path, {
        method: method,
        headers: headers,
        body: body ? JSON.stringify(body) : undefined,
      })
      .then(
        function (resp) {
          return Promise.resolve()
            .then(function () {
              return resp.json();
            })
            .catch(function () {
              return null;
            })
            .then(function (payload) {
              var detail = payload && typeof payload.detail === "string" ? payload.detail : "";
              return { ok: resp.ok, status: resp.status, detail: detail, payload: payload };
            });
        },
        function () {
          return { ok: false, status: 0, detail: "network", payload: null };
        }
      );
  }

  function fetchSound(token, path) {
    return root
      .fetch(gateway() + path, { headers: { Authorization: "Bearer " + token } })
      .then(function (resp) {
        return resp.ok ? resp.blob() : null;
      })
      .then(function (blob) {
        return blob ? root.URL.createObjectURL(blob) : null;
      })
      .catch(function () {
        return null;
      });
  }

  function start(player) {
    player.pause();
    player.currentTime = 0;
    var started = player.play();
    if (started && started.catch) started.catch(function () {});
  }

  function elderGet(path) {
    var id = stored("localStorage", "satsandesh_my_id");
    if (!id) return Promise.resolve({ ok: false, status: 0, detail: "no_identity" });
    return request(id, "GET", path);
  }

  // --- /calendar ---

  function listRange(from, to) {
    return elderGet("/events?from=" + from + "&to=" + to);
  }

  function itemsOf(r) {
    return r.payload && Array.isArray(r.payload.items) ? r.payload.items : [];
  }

  // The next month with an event that is on, looking two months at a time (the gateway answers at
  // most 62 days) for one year.
  function nextMonth(lang, year, month, window) {
    if (window >= 6) return Promise.resolve(null);
    var a = new Date(Date.UTC(year, month + 2 * window, 1));
    var b = new Date(Date.UTC(year, month + 2 * window + 1, 1));
    var endYear = b.getUTCFullYear();
    var endMonth = b.getUTCMonth() + 1;
    var from = isoDay(a.getUTCFullYear(), a.getUTCMonth() + 1, 1);
    return listRange(from, isoDay(endYear, endMonth, lastDay(endYear, endMonth))).then(function (r) {
      if (!r.ok) return null;
      var found = itemsOf(r).filter(function (e) {
        return e.status !== "cancelled";
      })[0];
      if (!found) return nextMonth(lang, year, month, window + 1);
      var p = found.date.split("-");
      return { year: +p[0], month: +p[1], name: monthName(lang, +p[0], +p[1]) };
    });
  }

  function month(year, mon) {
    var lang = elderLang();
    var base = { ok: false, status: 0, detail: "", lang: lang, year: year, month: mon };
    return listRange(isoDay(year, mon, 1), isoDay(year, mon, lastDay(year, mon))).then(function (r) {
      if (!r.ok) return reply(Object.assign(base, { status: r.status, detail: r.detail }));
      var items = itemsOf(r).map(function (e) {
        return {
          id: e.id,
          date: e.date,
          day: +e.date.slice(8, 10),
          weekday: format(lang, dayDate(e.date), { weekday: "long" }),
          title: e.title,
          time: clock(lang, e.start_time),
          place: e.place || "",
          cancelled: e.status === "cancelled",
        };
      });
      var weekdays = [0, 1, 2, 3, 4, 5, 6].map(function (n) {
        // 3 January 2027 was a Sunday
        return format(lang, new Date(Date.UTC(2027, 0, 3 + n)), { weekday: "short" });
      });
      var next = items.length ? Promise.resolve(null) : nextMonth(lang, year, mon, 0);
      return next.then(function (found) {
        return reply(
          Object.assign(base, {
            ok: true,
            status: 200,
            today: today(),
            title: monthName(lang, year, mon),
            weekdays: weekdays,
            items: items,
            next: found,
          })
        );
      });
    });
  }

  function show(date) {
    var card = root.document.getElementById("event-on-" + date);
    if (card && card.scrollIntoView) card.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // --- /calendar/<id> ---

  var player = null;
  var soundUrl = null;
  var wanted = "";

  function hush() {
    wanted = "";
    if (player) player.pause();
    if (soundUrl) root.URL.revokeObjectURL(soundUrl);
    player = soundUrl = null;
  }

  function event(id) {
    hush();
    var lang = elderLang();
    var base = { ok: false, status: 404, detail: "", lang: lang, id: id };
    if (!UUID.test(id)) return Promise.resolve(reply(base));
    return elderGet("/events/" + id).then(function (r) {
      if (!r.ok || !r.payload) {
        return reply(Object.assign(base, { status: r.status, detail: r.detail }));
      }
      var e = r.payload;
      var reminder = e.reminder || null;
      return reply(
        Object.assign(base, {
          ok: true,
          status: 200,
          event: {
            title: e.title,
            date_text: longDate(lang, e.date),
            time: clock(lang, e.start_time),
            place: e.place || "",
            cancelled: e.status === "cancelled",
            words: reminder ? reminder.text : "",
            translated: !!(reminder && reminder.translated),
            has_audio: !!(reminder && reminder.has_audio),
          },
        })
      );
    });
  }

  function sound(id) {
    hush();
    var who = stored("localStorage", "satsandesh_my_id");
    if (!UUID.test(id) || !who) return Promise.resolve(reply({ ok: false, id: id }));
    wanted = id;
    return fetchSound(who, "/events/" + id + "/audio").then(function (url) {
      if (!url || wanted !== id) {
        if (url) root.URL.revokeObjectURL(url); // the page was left while it was coming
        return reply({ ok: false, id: id });
      }
      soundUrl = url;
      player = new root.Audio(url);
      return reply({ ok: true, id: id });
    });
  }

  function play() {
    if (player) start(player); // nothing awaited first: the browser wants this inside the tap
  }

  root.satsandeshCalendar = {
    month: month,
    show: show,
    event: event,
    sound: sound,
    play: play,
    hush: hush,
  };

  // --- /calendar-admin: signing in, the list and the form ---

  var TOKEN_KEY = "satsang_admin_token"; // the same as /satsang-admin: one sign-in serves both
  var known = {}; // the events last read, by id

  function token() {
    return stored("sessionStorage", TOKEN_KEY);
  }

  function answer(ok, status, detail, more) {
    return reply(Object.assign({ ok: ok, status: status, detail: detail || "" }, more || {}));
  }

  function field(id) {
    return root.document.getElementById(id);
  }

  function value(id) {
    var el = field(id);
    return el ? String(el.value || "").trim() : "";
  }

  function put(id, text) {
    var el = field(id);
    if (el) el.value = text;
  }

  function check(id, on) {
    var el = field(id);
    if (el) el.checked = on;
  }

  function adminRequest(method, path, body) {
    if (!token()) return Promise.resolve({ ok: false, status: 0, detail: "no_token" });
    return request(token(), method, path, body);
  }

  function pageLang() {
    var saved = stored("localStorage", "satsang_admin_lang");
    return saved === "te" || saved === "hi" || saved === "en" ? saved : elderLang();
  }

  function boot() {
    return Promise.resolve(answer(true, 200, "", { signed_in: !!token(), lang: pageLang() }));
  }

  function setLang(lang) {
    try {
      root.localStorage.setItem("satsang_admin_lang", lang);
    } catch (e) {}
  }

  function signIn() {
    var typed = value("cal-token");
    if (!typed) return Promise.resolve(answer(false, 0, "empty"));
    root.sessionStorage.setItem(TOKEN_KEY, typed);
    put("cal-token", "");
    return Promise.resolve(answer(true, 200));
  }

  function signOut() {
    root.sessionStorage.removeItem(TOKEN_KEY);
    known = {};
    hushAdmin();
    held = null;
    return Promise.resolve(answer(true, 200));
  }

  function setOptions(select, options, chosen) {
    var has = options.some(function (o) {
      return o.value === chosen;
    });
    // never let a circle silently turn into "everyone" because its name is not in the list
    if (chosen && !has) options.push(option(chosen, chosen.slice(0, 8)));
    select.replaceChildren.apply(select, options);
    select.value = chosen;
  }

  function option(val, label) {
    var el = root.document.createElement("option");
    el.value = val;
    el.textContent = label;
    return el;
  }

  function circles(everyone) {
    return adminRequest("GET", "/admin/circles").then(function (r) {
      var select = field("cal-circle");
      if (!select) return answer(false, 0, "no_select");
      var items = r.ok ? itemsOf(r) : [];
      var options = [option("", everyone)].concat(
        items.map(function (c) {
          return option(c.id, c.name);
        })
      );
      setOptions(select, options, value("cal-circle"));
      return answer(r.ok, r.status, r.detail);
    });
  }

  function stamp(lang, iso) {
    var when = new Date(iso);
    var opts = function (more) {
      return Object.assign({ timeZone: ZONE }, more);
    };
    return [
      format(lang, when, opts({ weekday: "short" })),
      format(lang, when, opts({ day: "numeric", month: "short" })),
      format(lang, when, opts({ hour: "numeric", minute: "2-digit", hour12: true })),
    ].join(", ");
  }

  function stateOf(e) {
    if (e.status !== "published") return e.status;
    if (e.reminder_state === "sent" || e.reminder_state === "missed") return e.reminder_state;
    return e.reminder_will_be_sent ? "scheduled" : "missed";
  }

  function manage(from, to) {
    return adminRequest("GET", "/events/manage?from=" + from + "&to=" + to).then(function (r) {
      if (r.ok) {
        itemsOf(r).forEach(function (e) {
          known[e.id] = e;
        });
      }
      return r;
    });
  }

  function list(year, mon, lang) {
    var from = isoDay(year, mon, 1);
    return manage(from, isoDay(year, mon, lastDay(year, mon))).then(function (r) {
      if (!r.ok) return answer(false, r.status, r.detail, { year: year, month: mon });
      var rows = itemsOf(r).map(function (e) {
        var day = dayDate(e.date);
        return {
          id: e.id,
          date: e.date,
          when:
            format(lang, day, { weekday: "short" }) +
            ", " +
            format(lang, day, { day: "numeric", month: "short" }),
          title: e.titles[lang] || e.titles.en,
          state: stateOf(e),
          due: stamp(lang, e.reminder_due_at),
          editable: e.status !== "cancelled" && !e.reminded_at,
          published: e.status === "published",
        };
      });
      var title = monthName(lang, year, mon);
      return answer(true, 200, "", { year: year, month: mon, title: title, items: rows });
    });
  }

  // 6 pm in India the day before, as the gateway chooses when no time is sent
  function defaultDue(date) {
    var before = new Date(dayDate(date).getTime() - 86400000).toISOString().slice(0, 10);
    return Date.parse(before + "T18:00:00+05:30");
  }

  function localInput(iso) {
    var shifted = new Date(new Date(iso).getTime() + 330 * 60000); // India is UTC+5:30 all year
    return shifted.toISOString().slice(0, 16);
  }

  function formValues(e) {
    return {
      "cal-date": e.date,
      "cal-time": e.start_time ? e.start_time.slice(0, 5) : "",
      "cal-place": e.place || "",
      "cal-title-en": e.titles.en,
      "cal-title-te": e.titles.te || "",
      "cal-title-hi": e.titles.hi || "",
      "cal-sentence": e.reminder_text,
    };
  }

  function chooseDue(other, text) {
    check("cal-due-default", !other);
    check("cal-due-other", other);
    put("cal-due", text);
  }

  function fill(id) {
    var e = known[id];
    if (!e) return Promise.resolve(answer(false, 404, ""));
    var values = formValues(e);
    Object.keys(values).forEach(function (key) {
      put(key, values[key]);
    });
    var select = field("cal-circle");
    if (select) setOptions(select, Array.from(select.options || []), e.circle_id || "");
    var own = Date.parse(e.reminder_due_at) !== defaultDue(e.date);
    chooseDue(own, own ? localInput(e.reminder_due_at) : "");
    var form = field("cal-form");
    if (form && form.scrollIntoView) form.scrollIntoView({ behavior: "smooth", block: "start" });
    return Promise.resolve(answer(true, 200, "", { id: id }));
  }

  function clear() {
    Object.keys(formValues({ titles: {}, date: "" })).forEach(function (key) {
      put(key, "");
    });
    put("cal-circle", "");
    chooseDue(false, "");
    return Promise.resolve(answer(true, 200));
  }

  function readForm() {
    var form = {
      date: value("cal-date"),
      start_time: value("cal-time") || null,
      titles: {
        en: value("cal-title-en"),
        te: value("cal-title-te") || null,
        hi: value("cal-title-hi") || null,
      },
      place: value("cal-place") || null,
      circle_id: value("cal-circle") || null,
      reminder_text: value("cal-sentence"),
      reminder_due_at: null,
    };
    if (!/^\d{4}-\d{2}-\d{2}$/.test(form.date)) return { wrong: "invalid:date" };
    if (!form.titles.en) return { wrong: "invalid:title" };
    if (!form.reminder_text) return { wrong: "invalid:sentence" };
    var other = field("cal-due-other");
    if (other && other.checked) {
      var due = value("cal-due");
      if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(due)) return { wrong: "invalid:when" };
      form.reminder_due_at = due.slice(0, 16) + ":00+05:30"; // typed as India time
    }
    return { form: form };
  }

  // Only what differs: a PATCH of a published event sends it back to draft.
  function changes(before, form) {
    var out = {};
    var was = formValues(before);
    if (form.date !== before.date) out.date = form.date;
    if ((form.start_time || "") !== was["cal-time"]) out.start_time = form.start_time;
    if ((form.place || "") !== was["cal-place"]) out.place = form.place;
    if (form.circle_id !== (before.circle_id || null)) out.circle_id = form.circle_id;
    if (form.reminder_text !== before.reminder_text) out.reminder_text = form.reminder_text;
    var titles = {};
    ["en", "te", "hi"].forEach(function (code) {
      if ((form.titles[code] || "") !== (before.titles[code] || "")) {
        titles[code] = form.titles[code];
      }
    });
    if (Object.keys(titles).length) out.titles = titles;
    var had = Date.parse(before.reminder_due_at);
    if (form.reminder_due_at) {
      if (Date.parse(form.reminder_due_at) !== had) out.reminder_due_at = form.reminder_due_at;
    } else if (had !== defaultDue(before.date)) {
      out.reminder_due_at = null;
    }
    return out;
  }

  function save(id) {
    var read = readForm();
    if (read.wrong) return Promise.resolve(answer(false, 0, read.wrong));
    var body = read.form;
    if (id) {
      if (!known[id]) return Promise.resolve(answer(false, 404, ""));
      body = changes(known[id], read.form);
      if (!Object.keys(body).length) return Promise.resolve(answer(false, 0, "unchanged"));
    }
    var method = id ? "PATCH" : "POST";
    return adminRequest(method, id ? "/events/" + id : "/events", body).then(function (r) {
      if (!r.ok || !r.payload) return answer(false, r.status, r.detail);
      known[r.payload.id] = r.payload;
      clear();
      return answer(true, r.status, "", { id: r.payload.id, date: r.payload.date });
    });
  }

  // --- /calendar-admin: listening and publishing ---

  var held = null; // the event being checked: {id, players, heard, signature, missing}
  var hearing = null;
  var SPOKEN = ["te", "hi"];

  function hushAdmin() {
    if (hearing) hearing.pause();
    hearing = null;
  }

  function byCode(e) {
    var rows = {};
    (e.languages || []).forEach(function (row) {
      rows[row.language] = row;
    });
    return rows;
  }

  // What the admin was shown and heard. If it differs at publish time, they check again.
  function signatureOf(e) {
    var rows = byCode(e);
    return JSON.stringify(
      ["en", "te", "hi"].map(function (code) {
        var row = rows[code] || {};
        return [row.title || "", row.text || "", !!row.has_audio];
      })
    );
  }

  function readOne(id) {
    var e = known[id];
    if (!e) return Promise.resolve({ ok: false, status: 404, detail: "" });
    return manage(e.date, e.date).then(function (r) {
      if (!r.ok) return r;
      var found = itemsOf(r).filter(function (x) {
        return x.id === id;
      })[0];
      return found ? { ok: true, event: found } : { ok: false, status: 404, detail: "" };
    });
  }

  function review(id, lang) {
    lang = lang || "en";
    if (!held || held.id !== id) hushAdmin(); // looking again must not cut off what is playing
    return readOne(id).then(function (r) {
      if (!r.ok) return answer(false, r.status, r.detail, { id: id });
      var e = r.event;
      var rows = byCode(e);
      var before = held && held.id === id ? held : null;
      var next = { id: id, players: {}, heard: {}, texts: {}, signature: signatureOf(e) };
      var wanted = SPOKEN.filter(function (code) {
        return rows[code] && rows[code].has_audio;
      });
      next.missing = SPOKEN.filter(function (code) {
        return wanted.indexOf(code) < 0;
      });
      var loads = wanted.map(function (code) {
        next.texts[code] = rows[code].text || "";
        // the same words as before: the same recording, and what was heard stays heard
        if (before && before.players[code] && before.texts[code] === next.texts[code]) {
          next.players[code] = before.players[code];
          next.heard[code] = before.heard[code];
          return Promise.resolve(true);
        }
        var path = "/events/" + id + "/renderings/" + code + "/audio";
        return fetchSound(token(), path).then(function (url) {
          if (!url) return false;
          var player = new root.Audio(url);
          player.onended = function () {
            next.heard[code] = true;
            if (held && held.players[code] === player) held.heard[code] = true;
          };
          next.players[code] = player;
          return true;
        });
      });
      return Promise.all(loads).then(function (got) {
        if (got.indexOf(false) >= 0) return answer(false, 0, "network", { id: id });
        held = next;
        var languages = ["en", "te", "hi"].map(function (code) {
          var row = rows[code] || {};
          return {
            language: code,
            title: row.title || e.titles.en,
            text: row.text || (code === "en" ? e.reminder_text : ""),
            has_audio: wanted.indexOf(code) >= 0,
            making: code !== "en" && !row.has_audio && !row.degraded_reason,
          };
        });
        return answer(true, 200, "", {
          id: id,
          title: e.titles[lang] || e.titles.en,
          languages: languages,
          missing: next.missing,
          heard: heardCodes(),
          will_send: !!e.reminder_will_be_sent,
          due: stamp(lang, e.reminder_due_at),
          published: e.status === "published",
        });
      });
    });
  }

  function hear(code) {
    var player = held && held.players[code];
    if (!player) return;
    if (hearing && hearing !== player) hearing.pause(); // only a finished one counts as heard
    hearing = player;
    start(player);
  }

  function heardCodes() {
    if (!held) return [];
    return SPOKEN.filter(function (code) {
      return held.heard[code];
    });
  }

  function heard() {
    return Promise.resolve(answer(true, 200, "", { id: held ? held.id : "", heard: heardCodes() }));
  }

  function publish(id, tick) {
    var no = function (detail, status) {
      return Promise.resolve(answer(false, status || 0, detail, { id: id }));
    };
    if (!held || held.id !== id) return no("not_heard");
    var unheard = Object.keys(held.players).filter(function (code) {
      return !held.heard[code];
    });
    if (unheard.length) return no("not_heard");
    var missing = held.missing.length > 0;
    if (missing && !tick) return no("needs_tick");
    var signature = held.signature;
    return readOne(id).then(function (r) {
      if (!r.ok) return no(r.detail, r.status);
      if (signatureOf(r.event) !== signature) return no("changed", 409);
      var body = { accept_missing_audio: missing && !!tick };
      return adminRequest("POST", "/events/" + id + "/publish", body).then(function (done) {
        if (done.ok) {
          hushAdmin();
          held = null;
          return answer(true, done.status, "", { id: id });
        }
        var detail = done.detail;
        if (/still being made/i.test(detail)) detail = "still_making";
        else if (/no audio yet/i.test(detail)) detail = "needs_tick";
        return no(detail, done.status);
      });
    });
  }

  root.satsandeshCalendar.admin = {
    boot: boot,
    setLang: setLang,
    signIn: signIn,
    signOut: signOut,
    circles: circles,
    list: list,
    fill: fill,
    clear: clear,
    save: save,
    review: review,
    hear: hear,
    heard: heard,
    publish: publish,
    hush: hushAdmin,
  };
})(typeof window !== "undefined" ? window : this);
