// How the app answers a finger:
//  * everything tappable pushes in a little, like a real button;
//  * things that open another page (marked data-go) wait a moment, so the push is seen first;
//  * a choice in the side menu turns green before its page opens;
//  * the orange circle also sends out water-like rings. The rings ignore taps.
// It also notes a tap on anything else, so the circle's "tap twice" starts over.
(function () {
  if (window.__satRipple) return;
  window.__satRipple = true;

  var style = document.createElement("style");
  style.textContent =
    ".sat-ring{position:fixed;pointer-events:none;z-index:60;box-sizing:border-box;" +
    "border:3px solid #b5541a;border-radius:50%;opacity:0;" +
    "animation:sat-ring .9s cubic-bezier(.2,.6,.35,1) forwards}" +
    "@keyframes sat-ring{0%{transform:scale(.55);opacity:.8}100%{transform:scale(2.6);opacity:0}}" +
    // "scale", not "transform": it leaves any movement the element already has alone
    ".sat-press{transition:scale .16s ease-out,filter .16s ease-out!important}" +
    ".sat-press.sat-down{scale:.93;filter:brightness(.93);transition-duration:.07s!important}" +
    ".sat-chosen,.sat-chosen *{background-color:#2f5d50!important;color:#fff!important}" +
    "@media (prefers-reduced-motion:reduce){.sat-ring{animation:none}" +
    ".sat-press.sat-down{scale:1}}";
  document.head.appendChild(style);

  function ring(box, delay) {
    var el = document.createElement("span");
    el.className = "sat-ring";
    el.setAttribute("aria-hidden", "true");
    el.style.left = box.left + "px";
    el.style.top = box.top + "px";
    el.style.width = box.width + "px";
    el.style.height = box.height + "px";
    el.style.animationDelay = delay + "ms";
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 900 + delay + 100);
  }

  var PRESS_MIN_MS = 140; // a quick tap still shows the push for this long
  var GO_DELAY_MS = 170;  // a page opens this long after the tap
  var MENU_DELAY_MS = 350; // a menu choice stays green this long first

  // The whole thing that reacts to a tap: a button or link, else the outermost box that shows the
  // pointing hand (the app's clickable tiles and rows).
  function tappable(node) {
    if (!(node instanceof Element)) return null;
    var found = node.closest("button,a[href],[role=button],[data-go]");
    for (var el = node; !found && el && el !== document.body; el = el.parentElement) {
      if (getComputedStyle(el).cursor !== "pointer") continue;
      var up = el.parentElement;
      if (!up || getComputedStyle(up).cursor !== "pointer") found = el;
    }
    if (!found || found.disabled) return null;
    var box = found.getBoundingClientRect(); // a page-wide backdrop is not a button
    if (box.width > innerWidth * 0.9 && box.height > innerHeight * 0.5) return null;
    return found;
  }

  var pressed = null;
  var pressedAt = 0;

  function push(el) {
    release(0);
    pressed = el;
    pressedAt = Date.now();
    el.classList.add("sat-press", "sat-down");
  }

  function release(wait) {
    var el = pressed;
    if (!el) return;
    pressed = null;
    setTimeout(function () { el.classList.remove("sat-down"); }, wait);
  }

  function lift() {
    release(Math.max(0, PRESS_MIN_MS - (Date.now() - pressedAt)));
  }

  document.addEventListener("pointerdown", function (event) {
    var el = event.button === 0 && tappable(event.target);
    if (el) push(el);
  }, true);
  document.addEventListener("pointerup", lift, true);
  document.addEventListener("pointercancel", lift, true); // the finger turned into a scroll
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" && event.key !== " ") return;
    var el = tappable(event.target);
    if (el) { push(el); lift(); }
  }, true);

  var waiting = new WeakSet(); // tapped, not yet gone
  var replay = new WeakSet();  // the held-back tap, being let through

  document.addEventListener("click", function (event) {
    if (!(event.target instanceof Element)) return;

    var dot = event.target.closest("[data-ripple]");
    if (dot) {
      var box = dot.getBoundingClientRect();
      [0, 160, 320].forEach(function (delay) { ring(box, delay); });
      return;
    }
    if (tappable(event.target)) window.__satOtherTap = true;

    var go = event.target.closest("[data-go]");
    if (!go) return;
    if (replay.has(go)) { replay.delete(go); return; }
    // "open in a new tab" and the like are left to the browser
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (waiting.has(go)) return;
    waiting.add(go);
    var inMenu = go.getAttribute("data-go") === "menu";
    if (inMenu) go.classList.add("sat-chosen");
    setTimeout(function () {
      waiting.delete(go);
      replay.add(go);
      go.click();
      replay.delete(go);
      // stays green while the menu slides away, then is ready for next time
      if (inMenu) setTimeout(function () { go.classList.remove("sat-chosen"); }, 400);
    }, inMenu ? MENU_DELAY_MS : GO_DELAY_MS);
  }, true);
})();
