// Hold to ask the speaker: one global, `window.satsangAsk` = { press, release, cancel, status }.
// Plain JavaScript on purpose, so tests/test_satsang_ask.py can run this very file under Node.
//
//   press()    The big button's own pointerdown. Opens the microphone and records. It listens for
//              the release on the whole window, so a finger that drifts off the button still sends.
//   release()  The finger lifted: upload the recording (POST /media), then ask
//              (POST /sessions/{id}/questions). Under a second is not a question.
//   cancel()   Throw the recording away (the browser took the touch, or the page is left).
//   status()   { state, note, seconds, question, lang }, polled by the page once a second. It also
//              reads the asker's own questions when there is something to learn: once on arrival,
//              then every 8 s while one is still waiting (OPEN_QUESTIONS, Week 11, D8).
//
//   state: idle | starting | recording | sending
//   note : "" | too_short | press_again | no_mic | unsupported | no_identity | already_open |
//          over | limit | too_long | network | server
//
// The state is also written on the page (body[data-satsang-ask]) the moment it changes, so the
// button can change colour at once instead of at the next poll.
//
// The satsang's own sound is left alone: this script never touches its <audio> element. It asks
// for echo cancellation because that sound may be coming out of the phone's speaker.
//
// The address and satsang id come from #satsang-ask-config (data-gateway, data-session). The
// asker's id is read from this browser and sent only as the Authorization header.
(function (root) {
  "use strict";

  var MIN_MS = 1000;
  var MAX_MS = 20000; // the gateway accepts 30 s; this stops well inside it
  var POLL_MS = 8000;
  // [what MediaRecorder is asked for, what the gateway is told it got]
  var TYPES = [
    ["audio/webm;codecs=opus", "webm_opus"],
    ["audio/webm", "webm_opus"],
    ["audio/ogg;codecs=opus", "ogg_opus"],
  ];

  var generation = 0; // bumped by every press() and cancel(): a late microphone is thrown away
  var s = fresh("");

  function fresh(session) {
    return {
      session: session,
      state: "idle",
      note: "",
      question: null,
      held: false,
      startedAt: 0,
      recorder: null,
      stream: null,
      timer: null,
      looked: false, // the asker's questions have been read at least once
      lookedAt: null,
      looking: false,
    };
  }

  function become(current, state) {
    if (current.state === state) return;
    current.state = state;
    var body = root.document.body;
    if (body) body.setAttribute("data-satsang-ask", state);
  }

  function config() {
    var el = root.document.getElementById("satsang-ask-config");
    return (el && el.dataset) || {};
  }

  function sync() {
    var session = config().session || "";
    if (session !== s.session) {
      cancel();
      s = fresh(session);
    }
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

  function onUp() {
    release();
  }

  function onCancel() {
    cancel();
  }

  function listen(on) {
    var method = on ? "addEventListener" : "removeEventListener";
    root[method]("pointerup", onUp);
    root[method]("pointercancel", onCancel);
  }

  function press() {
    sync();
    if (s.state !== "idle") return;
    s.note = "";
    if (!identity()) {
      s.note = "no_identity";
      return;
    }
    var type = supported();
    if (!type) {
      s.note = "unsupported";
      return;
    }
    var mine = ++generation;
    var current = s;
    become(current, "starting");
    current.held = true;
    listen(true);
    root.navigator.mediaDevices
      .getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      .then(
        function (stream) {
          if (mine !== generation) return stopTracks(stream);
          if (!current.held) {
            stopTracks(stream);
            become(current, "idle");
            current.note = "press_again";
            return;
          }
          record(current, stream, type);
        },
        function () {
          if (mine !== generation) return;
          listen(false);
          become(current, "idle");
          current.note = "no_mic";
        }
      );
  }

  function record(current, stream, type) {
    var chunks = [];
    var recorder = new root.MediaRecorder(stream, { mimeType: type[0] });
    recorder.ondataavailable = function (e) {
      if (e.data && e.data.size > 0) chunks.push(e.data);
    };
    current.stream = stream;
    current.recorder = recorder;
    current.format = type[1];
    current.mime = type[0];
    current.chunks = chunks;
    recorder.start();
    current.startedAt = root.Date.now();
    become(current, "recording");
    current.timer = root.setTimeout(release, MAX_MS);
  }

  function release() {
    var current = s;
    if (current.state === "starting") {
      current.held = false; // the microphone is not open yet: see press()
      listen(false);
      return;
    }
    if (current.state !== "recording") return;
    listen(false);
    root.clearTimeout(current.timer);
    var ms = Math.min(MAX_MS, root.Date.now() - current.startedAt);
    if (ms < MIN_MS) {
      discard(current);
      current.note = "too_short";
      return;
    }
    become(current, "sending");
    current.recorder.onstop = function () {
      stopTracks(current.stream);
      send(current, new root.Blob(current.chunks, { type: current.mime }), ms);
    };
    current.recorder.stop();
  }

  function discard(current) {
    var recorder = current.recorder;
    if (recorder && recorder.state === "recording") {
      recorder.onstop = null;
      recorder.ondataavailable = null;
      recorder.stop();
    }
    stopTracks(current.stream);
    current.recorder = null;
    current.stream = null;
    become(current, "idle");
  }

  function cancel() {
    if (s.state === "sending") return; // already on its way
    generation += 1;
    listen(false);
    if (s.timer !== null) root.clearTimeout(s.timer);
    discard(s);
  }

  function noteFor(status, detail) {
    if (status === 401) return "no_identity";
    if (status === 409) {
      if (/open question/.test(detail)) return "already_open";
      if (/limit|too many/.test(detail)) return "limit";
      if (/is over|not yet live/.test(detail)) return "over";
    }
    if (status === 413 || (status === 422 && /media_ref|too long/.test(detail))) return "too_long";
    return "server";
  }

  async function detailOf(resp) {
    try {
      var body = await resp.json();
      return body && typeof body.detail === "string" ? body.detail : "";
    } catch (e) {
      return "";
    }
  }

  function shown(item) {
    if (!item || item.status === "withdrawn") return null;
    return {
      status: item.status,
      questions_ahead: item.questions_ahead == null ? null : item.questions_ahead,
      notice_text: item.notice_text || "",
      notice_language: item.notice_language || "",
    };
  }

  async function send(current, blob, ms) {
    var gateway = config().gateway || "";
    var authorization = "Bearer " + identity();
    try {
      var upload = await root.fetch(
        gateway + "/media?format=" + current.format + "&duration_ms=" + ms,
        { method: "POST", headers: { Authorization: authorization }, body: blob }
      );
      if (!upload.ok) {
        current.note = noteFor(upload.status, await detailOf(upload));
        return;
      }
      var stored = await upload.json();
      var body = {
        media_ref: { uri: stored.uri, format: stored.format, duration_ms: stored.duration_ms },
      };
      // Declared only once the person has chosen: the default before that is not something
      // they said, and the speech step does better guessing than being told wrong.
      if (prefs().locked) body.source_lang = lang();
      var answer = await root.fetch(gateway + "/sessions/" + current.session + "/questions", {
        method: "POST",
        headers: { Authorization: authorization, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!answer.ok) {
        current.note = noteFor(answer.status, await detailOf(answer));
        if (current.note === "already_open") current.looked = false; // go and see it
        return;
      }
      current.question = shown(await answer.json());
      current.looked = true;
      current.lookedAt = root.Date.now();
    } catch (e) {
      current.note = "network";
    } finally {
      become(current, "idle");
    }
  }

  function open(question) {
    return !!question && (question.status === "received" || question.status === "queued");
  }

  async function look() {
    var current = s;
    if (current.looking || current.state !== "idle" || !current.session || !identity()) return;
    if (current.looked && !open(current.question)) return;
    if (current.lookedAt !== null && root.Date.now() - current.lookedAt < POLL_MS) return;
    current.looking = true;
    current.lookedAt = root.Date.now();
    try {
      var resp = await root.fetch(
        (config().gateway || "") + "/sessions/" + current.session + "/questions/mine",
        { headers: { Authorization: "Bearer " + identity() } }
      );
      if (resp.ok) {
        var body = await resp.json();
        var items = body && Array.isArray(body.items) ? body.items : [];
        current.question = shown(items[items.length - 1]);
        current.looked = true;
      }
    } catch (e) {
      // keep what was last known; the next turn tries again
    } finally {
      current.looking = false;
    }
  }

  function status() {
    sync();
    var result = {
      state: s.state,
      note: s.note,
      seconds: s.state === "recording" ? Math.floor((root.Date.now() - s.startedAt) / 1000) : 0,
      question: s.question,
      lang: lang(),
    };
    look();
    return result;
  }

  root.satsangAsk = { press: press, release: release, cancel: cancel, status: status };
})(typeof window !== "undefined" ? window : this);
