// /family-setup and /my-photo (Week 13): one global, `window.SatFamily` = { start, startMyPhoto, fit }.
// Plain JavaScript on purpose, so tests/js/family_setup.test.js can run this very file under Node + jsdom.
//
//   start(config)         The family member's wizard, drawn into #<config.root>: the name, an optional
//                         photo, the language, the circles, then the QR the elder's phone scans.
//   startMyPhoto(config)  A person's own photo: see it, change it, remove it.
//   fit(w, h, max)        The size a photo is shrunk to (long side at most `max`, shape kept).
//
// The words come from the page (config.texts, in Telugu, Hindi and English); the language is
// localStorage["sat_prefs"].lang, and who is asking is localStorage["satsandesh_my_id"], sent only as the
// Authorization header. The gateway address is config.gateway.
//
// THE SIGN-IN CODE (claim_code) lives in one JavaScript variable and nowhere else: not Reflex State, not
// localStorage or sessionStorage, not a cookie, not the page's text. Only the QR picture, which the
// gateway drew, is put on the page. Nothing is ever written to storage by this file.
//
// Everything on the screen is made with textContent, never innerHTML: a circle's name comes from the
// gateway and is shown as text.
//
// Controls carry data-action / data-field / data-input / data-role / data-note / data-step attributes so
// tests (and the headless-browser walk-through) can find them without depending on the words.
(function (root) {
  "use strict";

  var MAX_PX = 1024; // a phone photo is 3 to 8 MB; the gateway takes 2 MB, and the network is slow
  var QUALITY = 0.85;
  var LANGS = ["te", "hi", "en"];
  var DAY_MS = 86400000;

  // ---------------------------------------------------------------------------------- small pure parts

  function fit(w, h, max) {
    var longSide = Math.max(w, h);
    if (longSide <= max) return { w: w, h: h };
    var scale = max / longSide;
    return { w: Math.max(1, Math.round(w * scale)), h: Math.max(1, Math.round(h * scale)) };
  }

  function language() {
    try {
      var prefs = JSON.parse(root.localStorage.getItem("sat_prefs") || "null");
      if (prefs && LANGS.indexOf(prefs.lang) >= 0) return prefs.lang;
    } catch (e) {}
    return "en";
  }

  function identity() {
    try {
      return root.localStorage.getItem("satsandesh_my_id") || "";
    } catch (e) {
      return "";
    }
  }

  function myName() {
    try {
      return (root.localStorage.getItem("satsandesh_my_name") || "").trim();
    } catch (e) {
      return "";
    }
  }

  function fill(template, vars) {
    return String(template).replace(/\{(\w+)\}/g, function (m, key) {
      return vars && key in vars ? String(vars[key]) : m;
    });
  }

  function uuidFallback() {
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
      var r = (Math.random() * 16) | 0;
      return (c === "x" ? r : (r & 3) | 8).toString(16);
    });
  }

  // ---------------------------------------------------------------------------------- the browser's own parts

  // Shrink a photo in the browser: upright (the phone's rotation tag applied), at most MAX_PX on the long
  // side, as a JPEG. A real camera photo is not sent as it is.
  async function shrink(file) {
    var source, w, h;
    if (typeof root.createImageBitmap === "function") {
      try {
        source = await root.createImageBitmap(file, { imageOrientation: "from-image" });
      } catch (e) {
        source = null;
      }
    }
    if (source) {
      w = source.width;
      h = source.height;
    } else {
      var url = root.URL.createObjectURL(file);
      var img = new root.Image();
      await new Promise(function (ok, no) {
        img.onload = ok;
        img.onerror = no;
        img.src = url;
      });
      root.URL.revokeObjectURL(url);
      source = img;
      w = img.naturalWidth;
      h = img.naturalHeight;
    }
    if (!w || !h) throw new Error("not a picture");
    var size = fit(w, h, MAX_PX);
    var canvas = root.document.createElement("canvas");
    canvas.width = size.w;
    canvas.height = size.h;
    var ctx = canvas.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, size.w, size.h);
    ctx.drawImage(source, 0, 0, size.w, size.h);
    var blob = await new Promise(function (ok) {
      canvas.toBlob(ok, "image/jpeg", QUALITY);
    });
    if (!blob) throw new Error("could not make a JPEG");
    if (source.close) source.close();
    return blob;
  }

  function defaults(deps) {
    deps = deps || {};
    return {
      uuid:
        deps.uuid ||
        function () {
          return root.crypto && root.crypto.randomUUID ? root.crypto.randomUUID() : uuidFallback();
        },
      now: deps.now || Date.now,
      back:
        deps.back ||
        function () {
          root.history.back();
        },
      imaging: Object.assign(
        {
          shrink: shrink,
          url: function (blob) {
            return root.URL.createObjectURL(blob);
          },
          revoke: function (url) {
            try {
              root.URL.revokeObjectURL(url);
            } catch (e) {}
          },
        },
        deps.imaging || {}
      ),
    };
  }

  // ---------------------------------------------------------------------------------- drawing helpers

  function el(tag, props, text) {
    var n = root.document.createElement(tag);
    props = props || {};
    if (props.style) Object.assign(n.style, props.style);
    var attrs = props.attrs || {};
    Object.keys(attrs).forEach(function (k) {
      n.setAttribute(k, attrs[k]);
    });
    if (text != null) n.textContent = text;
    return n;
  }

  function theme(cfg) {
    var c = cfg.colors || {};
    return {
      ink: c.ink || "#2A2118",
      muted: c.muted_ink || "#6E6047",
      primary: c.deep_green || "#2F5D50",
      primaryInk: c.card_cream || "#FFFCF6",
      accent: c.saffron_pressed || "#8A3E0F",
      card: c.card_cream || "#FFFCF6",
      tint: c.green_tint || "#EAF1EC",
      border: c.warm_border || "#EADCC4",
      canvas: c.cream_canvas || "#F7F0E3",
    };
  }

  function makeUi(cfg) {
    var k = theme(cfg);
    var ui = {};
    ui.title = function (text) {
      return el("h1", { style: { fontSize: "30px", lineHeight: "1.25", margin: "8px 0 18px", fontWeight: "800", color: k.ink } }, text);
    };
    ui.para = function (text, extra) {
      return el("p", { style: Object.assign({ fontSize: "22px", lineHeight: "1.4", margin: "10px 0", color: k.ink }, extra || {}) }, text);
    };
    ui.note = function (key, text, bad) {
      var n = el(
        "div",
        {
          attrs: { "data-note": key, role: bad === false ? "status" : "alert" },
          style: { fontSize: "21px", lineHeight: "1.4", margin: "12px 0", padding: "12px 14px", borderRadius: "14px", background: bad === false ? k.tint : "#FBE9E4", color: bad === false ? k.primary : "#8A1C1C", fontWeight: "600" },
        },
        text
      );
      return n;
    };
    ui.button = function (action, label, kind, disabled) {
      var primary = kind === "primary";
      var b = el(
        "button",
        {
          attrs: { type: "button", "data-action": action },
          style: {
            display: "block", width: "100%", minHeight: "72px", margin: "12px 0", padding: "12px 16px",
            fontSize: "24px", fontWeight: "800", borderRadius: "20px", cursor: "pointer", textAlign: "center",
            border: "3px solid " + (primary ? k.primary : k.border),
            background: primary ? k.primary : k.card, color: primary ? k.primaryInk : k.ink,
          },
        },
        label
      );
      b.disabled = !!disabled;
      if (disabled) b.style.opacity = "0.5";
      return b;
    };
    ui.hiddenFile = function (name, capture) {
      var attrs = { type: "file", accept: "image/*", "data-input": name, tabindex: "-1", "aria-hidden": "true" };
      if (capture) attrs.capture = capture;
      return el("input", { attrs: attrs, style: { position: "absolute", width: "1px", height: "1px", opacity: "0", overflow: "hidden" } });
    };
    ui.k = k;
    return ui;
  }

  function api(cfg, method, path, extra) {
    extra = extra || {};
    var headers = Object.assign({ Authorization: "Bearer " + identity() }, extra.headers || {});
    return root.fetch(cfg.gateway + path, { method: method, headers: headers, body: extra.body });
  }

  function mount(cfg) {
    var node = root.document.getElementById(cfg.root);
    if (node) node.textContent = "";
    return node;
  }

  // ---------------------------------------------------------------------------------- /family-setup

  function start(cfg, depsIn) {
    var deps = defaults(depsIn);
    var T = cfg.texts[language()] || cfg.texts.en;
    var ui = makeUi(cfg);
    var rootEl = mount(cfg);
    if (!rootEl) return Promise.resolve();
    if (!identity()) {
      rootEl.appendChild(ui.para(T.need_id));
      return Promise.resolve();
    }
    var circlesList = [];
    var S = fresh();

    function fresh() {
      return {
        step: "name", name: "", photo: null, photoUrl: "", consent: false, lang: "",
        ticked: {}, requestId: "", sent: [], alreadyMade: false, busy: false, result: null, photoFailed: false, codeDead: false, note: "",
      };
    }

    function dropPhoto() {
      if (S.photoUrl) deps.imaging.revoke(S.photoUrl);
      S.photo = null;
      S.photoUrl = "";
      S.consent = false;
    }

    function tr(text, vars) {
      return fill(text, vars);
    }

    function render() {
      rootEl.textContent = "";
      var screen = el("section", { attrs: { "data-step": S.step } });
      rootEl.appendChild(screen);
      ({ name: drawName, photo: drawPhoto, language: drawLanguage, circles: drawCircles, qr: drawQr })[S.step](screen);
    }

    function addBack(screen, to) {
      var b = ui.button("back", T.back, "plain", S.busy);
      b.addEventListener("click", function () {
        if (S.busy) return;
        S.step = to;
        S.note = "";
        render();
      });
      screen.appendChild(b);
    }

    // ---- 1. the name
    function drawName(screen) {
      screen.appendChild(ui.title(T.name_q));
      var none = circlesList.length === 0;
      if (none) screen.appendChild(ui.note("no_circles", T.no_circles));
      var field = el("input", {
        attrs: { type: "text", "data-field": "name", maxlength: "80", autocomplete: "off", "aria-label": T.name_label, enterkeyhint: "next" },
        style: { width: "100%", boxSizing: "border-box", minHeight: "76px", fontSize: "30px", padding: "8px 14px", borderRadius: "18px", border: "3px solid " + ui.k.border, background: ui.k.card, color: ui.k.ink },
      });
      field.value = S.name;
      screen.appendChild(field);
      var next = ui.button("next", T.next, "primary", none || !S.name.trim());
      field.addEventListener("input", function () {
        S.name = field.value;
        var ok = !none && S.name.trim() !== "";
        next.disabled = !ok;
        next.style.opacity = ok ? "1" : "0.5";
      });
      next.addEventListener("click", function () {
        if (none || !S.name.trim()) return;
        S.step = "photo";
        render();
      });
      screen.appendChild(next);
    }

    // ---- 2. the photo (optional)
    function drawPhoto(screen) {
      screen.appendChild(ui.title(T.photo_q));
      // "environment" is the BACK camera: the family member is photographing someone else, not themself.
      var take = ui.hiddenFile("take", "environment");
      var choose = ui.hiddenFile("choose", "");
      [take, choose].forEach(function (input) {
        input.addEventListener("change", function () {
          onPicked(input);
        });
        screen.appendChild(input);
      });
      if (!S.photoUrl) {
        var bt = ui.button("take", T.take, "primary", false);
        bt.addEventListener("click", function () {
          take.click();
        });
        var bc = ui.button("choose", T.choose, "plain", false);
        bc.addEventListener("click", function () {
          choose.click();
        });
        screen.appendChild(bt);
        screen.appendChild(bc);
      } else {
        screen.appendChild(
          el("img", { attrs: { "data-role": "preview", src: S.photoUrl, alt: "" }, style: { display: "block", width: "100%", maxHeight: "50vh", objectFit: "contain", borderRadius: "18px", background: ui.k.tint, margin: "6px 0 12px" } })
        );
        var again = ui.button("again", T.take_again, "plain", false);
        again.addEventListener("click", function () {
          take.click();
        });
        screen.appendChild(again);
        var row = el("label", { style: { display: "flex", alignItems: "flex-start", gap: "14px", margin: "12px 0", fontSize: "21px", lineHeight: "1.4", color: ui.k.ink } });
        var tickbox = el("input", { attrs: { type: "checkbox", "data-field": "consent" }, style: { width: "34px", height: "34px", flex: "0 0 34px", marginTop: "2px" } });
        tickbox.checked = S.consent;
        row.appendChild(tickbox);
        row.appendChild(el("span", {}, T.consent));
        screen.appendChild(row);
        var use = ui.button("next", T.use_photo, "primary", !S.consent);
        tickbox.addEventListener("change", function () {
          S.consent = tickbox.checked;
          use.disabled = !S.consent;
          use.style.opacity = S.consent ? "1" : "0.5";
        });
        use.addEventListener("click", function () {
          if (!S.consent) return;
          S.step = "language";
          render();
        });
        screen.appendChild(use);
      }
      if (S.note === "photo_bad") screen.appendChild(ui.note("photo_bad", T.photo_bad));
      var skip = ui.button("skip", T.skip, "plain", false);
      skip.addEventListener("click", function () {
        dropPhoto();
        S.step = "language";
        S.note = "";
        render();
      });
      screen.appendChild(skip);
      addBack(screen, "name");
    }

    function onPicked(input) {
      var file = input.files && input.files[0];
      if (!file) return;
      Promise.resolve()
        .then(function () {
          return deps.imaging.shrink(file);
        })
        .then(function (blob) {
          dropPhoto();
          S.photo = blob;
          S.photoUrl = deps.imaging.url(blob);
          S.note = "";
          render();
        })
        .catch(function () {
          S.note = "photo_bad";
          render();
        });
    }

    // ---- 3. the language, each button written in its own script
    function drawLanguage(screen) {
      screen.appendChild(ui.title(T.lang_q));
      LANGS.forEach(function (code) {
        var b = ui.button("language", cfg.languages[code], S.lang === code ? "primary" : "plain", false);
        b.setAttribute("data-lang", code);
        b.setAttribute("aria-pressed", S.lang === code ? "true" : "false");
        b.setAttribute("lang", code);
        b.style.fontSize = "30px";
        b.addEventListener("click", function () {
          S.lang = code;
          S.step = "circles";
          S.note = "";
          render();
        });
        screen.appendChild(b);
      });
      addBack(screen, "photo");
    }

    // ---- 4. the circles, only the family member's own
    function drawCircles(screen) {
      screen.appendChild(ui.title(T.circles_q));
      var submit = ui.button("submit", S.busy ? T.sending : T.make, "primary", S.busy || !anyTicked());
      circlesList.forEach(function (circle) {
        var row = el("label", { attrs: { "data-row": circle.id }, style: { display: "flex", alignItems: "center", gap: "16px", minHeight: "72px", margin: "10px 0", padding: "10px 16px", fontSize: "25px", fontWeight: "700", borderRadius: "18px", border: "3px solid " + ui.k.border, background: ui.k.card, color: ui.k.ink } });
        var box = el("input", { attrs: { type: "checkbox", "data-circle": circle.id }, style: { width: "36px", height: "36px", flex: "0 0 36px" } });
        box.checked = !!S.ticked[circle.id];
        box.disabled = S.busy;
        box.addEventListener("change", function () {
          S.ticked[circle.id] = box.checked;
          var any = anyTicked();
          submit.disabled = S.busy || !any;
          submit.style.opacity = submit.disabled ? "0.5" : "1";
        });
        row.appendChild(box);
        row.appendChild(el("span", {}, circle.name));
        screen.appendChild(row);
      });
      if (S.note) screen.appendChild(ui.note(S.note, T[S.note]));
      submit.addEventListener("click", onSubmit);
      screen.appendChild(submit);
      addBack(screen, "language");
    }

    function anyTicked() {
      return circlesList.some(function (c) {
        return S.ticked[c.id];
      });
    }

    async function onSubmit() {
      if (S.busy) return;
      var chosen = circlesList.filter(function (c) {
        return S.ticked[c.id];
      });
      if (!chosen.length) return;
      if (!chosen.some(function (c) { return c.kind === "group"; })) {
        S.note = "need_group";
        render();
        return;
      }
      S.busy = true;
      S.note = "";
      // One id for the whole setup, kept for every retry: a retry is the same person, never a second one.
      if (!S.requestId) S.requestId = deps.uuid();
      render();
      var body = {
        client_request_id: S.requestId,
        name: S.name.trim(),
        preferred_language: S.lang,
        circle_ids: chosen.map(function (c) { return c.id; }),
        photo_consent: !!(S.photo && S.consent),
      };
      var me = myName();
      if (me) body.my_name = me;
      var raw = JSON.stringify(body);
      if (S.sent.indexOf(raw) < 0) S.sent.push(raw);
      var resp;
      try {
        resp = await api(cfg, "POST", "/onboarding/family", { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      } catch (e) {
        return failed("err_network");
      }
      if (resp.status === 201 || resp.status === 200) {
        try {
          S.result = await resp.json();
        } catch (e) {
          return failed("err_generic");
        }
        S.photoFailed = false;
        S.codeDead = false;
        // 200 is the person an earlier try made. If what was sent has changed since, say so: the
        // gateway keeps what it was first given, and a new request id would make a second person.
        S.alreadyMade = resp.status === 200 && S.sent.length > 1;
        if (S.photo && S.consent) await sendPhoto();
        S.busy = false;
        S.step = "qr";
        S.note = "";
        render();
        return;
      }
      failed({ 403: "err_forbidden", 429: "err_limit", 409: "err_claim_gone" }[resp.status] || "err_generic");
    }

    function failed(note) {
      S.busy = false;
      S.note = note;
      render();
    }

    async function sendPhoto() {
      try {
        var resp = await api(cfg, "PUT", "/onboarding/family/" + S.result.user_id + "/photo", { headers: { "Content-Type": "image/jpeg" }, body: S.photo });
        S.photoFailed = !resp.ok;
      } catch (e) {
        S.photoFailed = true;
      }
    }

    // ---- 5. the QR
    function drawQr(screen) {
      var res = S.result;
      if (S.alreadyMade) screen.appendChild(ui.note("already_made", tr(T.already_made, { name: res.name })));
      if (!S.codeDead) {
        screen.appendChild(ui.title(T.qr_title));
        screen.appendChild(
          el("img", {
            attrs: { "data-role": "qr", src: res.qr_png, alt: T.qr_title },
            style: { display: "block", width: "100%", maxWidth: "380px", margin: "4px auto 12px", padding: "14px", boxSizing: "border-box", background: "#FFFFFF", borderRadius: "18px", border: "3px solid " + ui.k.border, imageRendering: "pixelated" },
          })
        );
        var days = Math.ceil((Date.parse(res.expires_at) - deps.now()) / DAY_MS);
        var lasts = days >= 2 ? tr(T.qr_lasts, { n: days }) : T.qr_lasts_short;
        screen.appendChild(el("p", { attrs: { "data-role": "expiry" }, style: { fontSize: "21px", margin: "8px 0", textAlign: "center", color: ui.k.muted } }, lasts));
      }
      if (S.photoFailed) {
        screen.appendChild(ui.note("photo_failed", T.photo_failed));
        var retry = ui.button("retryphoto", T.photo_retry, "plain", S.busy);
        retry.addEventListener("click", async function () {
          if (S.busy) return;
          S.busy = true;
          await sendPhoto();
          S.busy = false;
          render();
        });
        screen.appendChild(retry);
      }
      if (S.note) screen.appendChild(ui.note(S.note, T[S.note]));
      if (!S.codeDead) {
        var newCode = ui.button("newcode", T.new_code, "plain", S.busy);
        newCode.addEventListener("click", onNewCode);
        screen.appendChild(newCode);
      }
      var another = ui.button("another", T.another, "primary", S.busy);
      another.addEventListener("click", function () {
        if (S.busy) return;
        dropPhoto();
        S = fresh();
        render();
      });
      screen.appendChild(another);
    }

    async function onNewCode() {
      if (S.busy) return;
      S.busy = true;
      S.note = "";
      var resp;
      try {
        resp = await api(cfg, "POST", "/onboarding/family/" + S.result.user_id + "/claim");
      } catch (e) {
        S.busy = false;
        S.note = "err_network";
        render();
        return;
      }
      S.busy = false;
      if (resp.status === 200) {
        try {
          S.result = await resp.json();
        } catch (e) {
          S.note = "err_generic";
        }
      } else if (resp.status === 409) {
        S.codeDead = true; // a dead code is not left on the screen
        S.note = "err_claim_gone";
      } else {
        S.note = resp.status === 403 ? "err_forbidden" : "err_generic";
      }
      render();
    }

    // ---- go
    return load();

    // A list that did not come is not an empty one: "you are in no circle" would send them away.
    function load() {
      rootEl.textContent = "";
      rootEl.appendChild(ui.para(T.loading));
      return api(cfg, "GET", "/circles")
        .then(function (resp) {
          return resp.ok ? resp.json() : null;
        })
        .catch(function () {
          return null;
        })
        .then(function (list) {
          if (!Array.isArray(list)) return showLoadFailed();
          circlesList = list;
          render();
        });
    }

    function showLoadFailed() {
      rootEl.textContent = "";
      rootEl.appendChild(ui.note("circles_failed", T.circles_failed));
      var again = ui.button("reload", T.try_again, "plain", false);
      again.addEventListener("click", load);
      rootEl.appendChild(again);
    }
  }

  // ---------------------------------------------------------------------------------- /my-photo

  function startMyPhoto(cfg, depsIn) {
    var deps = defaults(depsIn);
    var T = cfg.texts[language()] || cfg.texts.en;
    var ui = makeUi(cfg);
    var rootEl = mount(cfg);
    if (!rootEl) return Promise.resolve();
    if (!identity()) {
      rootEl.appendChild(ui.para(T.need_id));
      return Promise.resolve();
    }
    var url = "";
    var note = "";
    var busy = false;

    function render() {
      rootEl.textContent = "";
      var screen = el("section", { attrs: { "data-step": "my-photo" } });
      rootEl.appendChild(screen);
      screen.appendChild(ui.title(T.mp_title));
      var input = ui.hiddenFile("change", "");
      input.addEventListener("change", function () {
        onPicked(input);
      });
      screen.appendChild(input);
      if (url) {
        screen.appendChild(el("img", { attrs: { "data-role": "photo", src: url, alt: T.mp_title }, style: { display: "block", width: "100%", maxWidth: "380px", margin: "4px auto 12px", borderRadius: "18px", background: ui.k.tint, objectFit: "cover", aspectRatio: "1 / 1" } }));
        screen.appendChild(ui.para(T.mp_seen, { fontSize: "20px", color: ui.k.muted, textAlign: "center" }));
      } else {
        screen.appendChild(ui.para(T.mp_none));
      }
      if (note) screen.appendChild(ui.note(note, T[note]));
      var change = ui.button("change", T.mp_change, "primary", busy);
      change.addEventListener("click", function () {
        if (!busy) input.click();
      });
      screen.appendChild(change);
      if (url) {
        var remove = ui.button("remove", T.mp_remove, "plain", busy);
        remove.addEventListener("click", onRemove);
        screen.appendChild(remove);
      }
      var back = ui.button("back", T.back, "plain", false);
      back.addEventListener("click", function () {
        deps.back();
      });
      screen.appendChild(back);
    }

    async function onPicked(input) {
      var file = input.files && input.files[0];
      if (!file || busy) return;
      busy = true;
      note = "";
      try {
        var blob = await deps.imaging.shrink(file);
        var resp = await api(cfg, "PUT", "/me/photo", { headers: { "Content-Type": "image/jpeg" }, body: blob });
        if (!resp.ok) throw new Error("refused");
        var out = await resp.json();
        url = cfg.gateway + out.photo_url;
      } catch (e) {
        note = "mp_err";
      }
      busy = false;
      render();
    }

    async function onRemove() {
      if (busy) return;
      busy = true;
      note = "";
      try {
        var resp = await api(cfg, "DELETE", "/me/photo");
        if (!resp.ok) throw new Error("refused");
        url = "";
      } catch (e) {
        note = "mp_err";
      }
      busy = false;
      render();
    }

    return api(cfg, "GET", "/me/photo")
      .then(function (resp) {
        if (resp.status === 200) return resp.json();
        if (resp.status !== 404) note = "mp_err";
        return null;
      })
      .catch(function () {
        note = "mp_err";
        return null;
      })
      .then(function (out) {
        if (out && out.photo_url) url = cfg.gateway + out.photo_url;
        render();
      });
  }

  root.SatFamily = { start: start, startMyPhoto: startMyPhoto, fit: fit };
})(typeof window !== "undefined" ? window : globalThis);
