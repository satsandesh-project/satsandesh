// The site's ONE service worker. Keep it small and generic: other features add to this file, they
// do not add a second worker. It shows whatever the gateway pushes:
//     { "title": "...", "body": "...", "data": { "url": "/satsang/<id>" } }
// and a tap opens `data.url`, but only if it is a path on our own site (or has our own origin);
// anything else opens the app's home page. It has no `fetch` handler and no cache, so a bad version
// cannot strand a phone on old pages. Tell the owner of /sing before changing its scope or adding
// caching. A service worker cannot play audio: the page it opens has to.
(function () {
  "use strict";

  function text(value, fallback) {
    return typeof value === "string" && value ? value : fallback;
  }

  function ours(url) {
    var origin = self.location.origin;
    var home = origin + "/";
    if (typeof url !== "string" || !(url.charAt(0) === "/" || url.indexOf(origin + "/") === 0)) return home;
    try {
      // resolved and compared again: "//evil.example" and "/\evil.example" also start with "/"
      var target = new URL(url, origin);
      return target.origin === origin ? target.href : home;
    } catch (e) {
      return home;
    }
  }

  self.addEventListener("push", function (event) {
    var message = {};
    try {
      message = (event.data && event.data.json()) || {};
    } catch (e) {
      message = {};
    }
    event.waitUntil(
      self.registration.showNotification(text(message.title, "SatSandesh"), {
        body: text(message.body, ""),
        data: { url: message.data && message.data.url },
      })
    );
  });

  self.addEventListener("notificationclick", function (event) {
    var target = ours(event.notification.data && event.notification.data.url);
    event.notification.close();
    event.waitUntil(
      self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (pages) {
        for (var i = 0; i < pages.length; i++) {
          if (pages[i].url === target) return pages[i].focus();
        }
        return self.clients.openWindow(target);
      })
    );
  });
})();
