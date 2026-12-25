"""Text size and strong colours, for every page of the elder app.

`GET /me/settings` carries `font_scale` (100-200, a percent), `high_contrast` and
`data_saver`. This script is
the one place they are applied. It runs on every page load (one line in `elder_app.py`'s
`head_components`): it applies what the phone last saved at once, so there is no flash of small
text, then asks the gateway and applies that. The /settings page calls `window.satApplyDisplay`
after each save so the change shows immediately.

Text size is the page's root font size, so everything sized in rem or em grows with it. Text
written in fixed px does not; the main app mixes both. That is a limit of the app, not of this
script. Strong colours are a contrast filter on the whole page.

`data_saver` (Week 14, low-bandwidth mode) is kept the same way, on the phone, so it still holds
when the network is gone: `window.satDataSaver()` reads it when the chat draws a voice note,
which then waits to be tapped instead of downloading in advance.
"""

from __future__ import annotations

import json
import os

GATEWAY_PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "http://localhost")
STORAGE_KEY = "sat_display"
MIN_SCALE, MAX_SCALE = 100, 200

_SCRIPT = """
(function () {
  var KEY = __KEY__;
  function read() {
    try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { return {}; }
  }
  function apply(s) {
    var scale = Math.min(__MAX__, Math.max(__MIN__, Number(s.font_scale) || __MIN__));
    var root = document.documentElement;
    root.style.fontSize = scale === __MIN__ ? "" : scale + "%";
    root.classList.toggle("sat-hc", !!s.high_contrast);
    root.classList.toggle("sat-saver", !!s.data_saver);
  }
  var style = document.createElement("style");
  style.textContent = "html.sat-hc { filter: contrast(1.35); }";
  document.head.appendChild(style);
  window.satApplyDisplay = function (s) {
    var kept = {
      font_scale: s.font_scale, high_contrast: !!s.high_contrast, data_saver: !!s.data_saver,
    };
    try { localStorage.setItem(KEY, JSON.stringify(kept)); } catch (e) {}
    apply(kept);
  };
  window.satDataSaver = function () { return !!read().data_saver; };
  apply(read());
  var id = "";
  try { id = localStorage.getItem("satsandesh_my_id") || ""; } catch (e) {}
  if (!id) return;
  fetch(__GATEWAY__ + "/me/settings", { headers: { Authorization: "Bearer " + id } })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (s) { if (s) window.satApplyDisplay(s); })
    .catch(function () {});
})();
"""


def display_script() -> str:
    return (
        _SCRIPT.replace("__KEY__", json.dumps(STORAGE_KEY))
        .replace("__GATEWAY__", json.dumps(GATEWAY_PUBLIC_URL))
        .replace("__MIN__", str(MIN_SCALE))
        .replace("__MAX__", str(MAX_SCALE))
    )
