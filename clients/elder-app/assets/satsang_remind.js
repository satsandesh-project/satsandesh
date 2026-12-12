// "Remind me": one global, `window.satsangRemind` = { check, enable, status }.
//
//   check()   When the satsang list opens. It NEVER asks for permission and registers nothing; if this
//             phone is already subscribed it tells the gateway again (the gateway forgets a
//             subscription the push service calls dead).
//   enable()  Called by the button's own click, not through the Reflex server: iOS only shows the
//             permission question when it is asked during the touch itself.
//   status()  { state }: checking | off | working | on | denied | unsupported | unavailable |
//             failed | no_identity. The words are chosen in Python (satsang_common.py).
//
// The gateway's address comes from #satsang-remind-config (data-gateway).
(function (root) {
  "use strict";

  var state = "checking";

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
    var held = subscription.options && subscription.options.applicationServerKey;
    if (!held) return true; // a browser that does not say: leave the subscription alone
    var bytes = new root.Uint8Array(held);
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
            .then(function (held) {
              if (held && sameKey(held, wanted)) return held;
              var gone = held ? held.unsubscribe() : Promise.resolve();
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
    root.navigator.serviceWorker
      .getRegistration("/")
      .then(function (registration) {
        return registration ? registration.pushManager.getSubscription() : null;
      })
      .then(function (held) {
        return held ? tellGateway(held) : "off";
      })
      .then(set, function () {
        set("off");
      });
  }

  root.satsangRemind = {
    check: check,
    enable: enable,
    status: function () {
      return { state: state };
    },
  };
})(typeof window !== "undefined" ? window : this);
