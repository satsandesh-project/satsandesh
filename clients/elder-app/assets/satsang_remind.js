// The reminder, both ends: one global, `window.satsangRemind`
// = { check, enable, status, load, hear, hush, reminderStatus }.
//
//   check()   When the satsang list opens. It NEVER asks for permission and registers nothing; if this
//             phone is already subscribed it tells the gateway again (the gateway forgets a
//             subscription the push service calls dead).
//   enable()  Called by the button's own click, not through the Reflex server: iOS only shows the
//             permission question when it is asked during the touch itself.
//   status()  { state }: checking | off | working | on | denied | unsupported | unavailable |
//             failed | no_identity. The words are chosen in Python (satsang_common.py).
//
//   load(id)  A satsang's reminder, once it has been sent: its words in the elder's language and,
//             when there is speech, the sound, fetched ahead so hear() can start it in the tap.
//   hear() / hush()      play it (from the button's own click) / stop it.
//   reminderStatus()     { session, text, audio }
//
// The gateway's address comes from #satsang-remind-config (data-gateway).
(function (root) {
  "use strict";

  var state = "checking";
  var held = { session: "", text: "", audio: false };
  var player = null;
  var soundUrl = null;

  function supported() {
    return !!(root.navigator && root.navigator.serviceWorker && root.PushManager && root.Notification);
  }

  function identity() {
    try {
      return root.localStorage.getItem("satsandesh_my_id") || "";
    } catch (e) {
      return "";
    }
  }

  function gateway() {
    var config = root.document.getElementById("satsang-remind-config");
    return (config && config.dataset && config.dataset.gateway) || "";
  }

  function keyBytes(key) {
    var base64 = key.replace(/-/g, "+").replace(/_/g, "/");
    while (base64.length % 4) base64 += "=";
    var raw = root.atob(base64);
    var out = new root.Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  function sameKey(subscription, wanted) {
    var keyHeld = subscription.options && subscription.options.applicationServerKey;
    if (!keyHeld) return true; // a browser that does not say: leave the subscription alone
    var bytes = new root.Uint8Array(keyHeld);
    if (bytes.length !== wanted.length) return false;
    for (var i = 0; i < wanted.length; i++) if (bytes[i] !== wanted[i]) return false;
    return true;
  }

  function tellGateway(subscription) {
    var told = subscription.toJSON();
    return root
      .fetch(gateway() + "/push/subscribe", {
        method: "POST",
        headers: { Authorization: "Bearer " + identity(), "Content-Type": "application/json" },
        body: JSON.stringify({ endpoint: told.endpoint, keys: told.keys }),
      })
      .then(function (resp) {
        return resp.ok ? "on" : "failed";
      });
  }

  function subscribe() {
    var registration, wanted;
    return root.navigator.serviceWorker
      .register("/sw.js")
      .then(function () {
        return root.navigator.serviceWorker.ready;
      })
      .then(function (ready) {
        registration = ready;
        return root.fetch(gateway() + "/push/vapid-public-key");
      })
      .then(function (resp) {
        if (!resp.ok) return "unavailable";
        return resp.json().then(function (body) {
          wanted = keyBytes(body.public_key);
          return registration.pushManager
            .getSubscription()
            .then(function (existing) {
              if (existing && sameKey(existing, wanted)) return existing;
              var gone = existing ? existing.unsubscribe() : Promise.resolve();
              return gone.then(function () {
                return registration.pushManager.subscribe({
                  userVisibleOnly: true,
                  applicationServerKey: wanted,
                });
              });
            })
            .then(tellGateway);
        });
      });
  }

  function set(next) {
    state = next;
  }

  function enable() {
    if (state === "working") return;
    if (!supported()) return set("unsupported");
    if (!identity()) return set("no_identity");
    set("working");
    // asked here, inside the tap: nothing may be awaited first
    var asked = root.Notification.permission === "granted" ? Promise.resolve("granted") : root.Notification.requestPermission();
    Promise.resolve(asked)
      .then(function (answer) {
        if (answer === "denied") return "denied";
        if (answer !== "granted") return "off";
        return subscribe();
      })
      .then(set, function () {
        set("failed");
      });
  }

  function check() {
    if (state === "working") return;
    if (!supported()) return set("unsupported");
    if (!identity()) return set("no_identity");
    if (root.Notification.permission === "denied") return set("denied");
    if (root.Notification.permission !== "granted") return set("off");
    set("checking"); // the script outlives a visit: not the last visit's answer
    root.navigator.serviceWorker
      .getRegistration("/")
      .then(function (registration) {
        return registration ? registration.pushManager.getSubscription() : null;
      })
      .then(function (existing) {
        return existing ? tellGateway(existing) : "off";
      })
      .then(set, function () {
        set("off");
      });
  }

  function hush() {
    if (player) player.pause();
  }

  function load(sessionId) {
    if (sessionId !== held.session) {
      hush();
      if (soundUrl) root.URL.revokeObjectURL(soundUrl);
      player = soundUrl = null;
      held = { session: sessionId, text: "", audio: false };
    }
    if (!sessionId || !identity()) return;
    var auth = { headers: { Authorization: "Bearer " + identity() } };
    root
      .fetch(gateway() + "/sessions/" + encodeURIComponent(sessionId) + "/reminder", auth)
      .then(function (resp) {
        return resp.ok ? resp.json() : null; // 404 until the reminder has been sent
      })
      .then(function (body) {
        if (!body || held.session !== sessionId) return null;
        held.text = body.text || "";
        if (!body.audio_url || soundUrl) return null;
        return root
          .fetch(gateway() + body.audio_url, auth)
          .then(function (resp) {
            return resp.ok ? resp.blob() : null;
          })
          .then(function (blob) {
            if (!blob || held.session !== sessionId) return;
            soundUrl = root.URL.createObjectURL(blob);
            player = new root.Audio(soundUrl);
            held.audio = true;
          });
      })
      .catch(function () {
        // no signal: the screen still says when the satsang is, and load() is asked again
      });
  }

  function hear() {
    if (!player) return;
    var started = player.play();
    if (started && started.catch) started.catch(function () {});
  }

  root.satsangRemind = {
    check: check,
    enable: enable,
    status: function () {
      return { state: state };
    },
    load: load,
    hear: hear,
    hush: hush,
    reminderStatus: function () {
      return { session: held.session, text: held.text, audio: held.audio };
    },
  };
})(typeof window !== "undefined" ? window : this);
