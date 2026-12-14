// Water-like rings spreading out from the orange circle when it is tapped, with a small press
// "bounce". The rings are drawn on top of the page and ignore taps, so they never get in the way.
(function () {
  if (window.__satRipple) return;
  window.__satRipple = true;

  var style = document.createElement("style");
  style.textContent =
    ".sat-ring{position:fixed;pointer-events:none;z-index:60;box-sizing:border-box;" +
    "border:3px solid #b5541a;border-radius:50%;opacity:0;" +
    "animation:sat-ring .9s cubic-bezier(.2,.6,.35,1) forwards}" +
    "@keyframes sat-ring{0%{transform:scale(.55);opacity:.8}100%{transform:scale(2.6);opacity:0}}" +
    "[data-ripple].sat-pop{animation:sat-pop .35s ease-out}" +
    "@keyframes sat-pop{0%{transform:scale(1)}40%{transform:scale(.88)}100%{transform:scale(1)}}" +
    "@media (prefers-reduced-motion:reduce){.sat-ring,[data-ripple].sat-pop{animation:none}}";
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

  document.addEventListener("click", function (event) {
    var dot = event.target.closest && event.target.closest("[data-ripple]");
    if (!dot) return;
    var box = dot.getBoundingClientRect();
    [0, 160, 320].forEach(function (delay) { ring(box, delay); });
    dot.classList.remove("sat-pop");
    void dot.offsetWidth; // restart the bounce on a quick second tap
    dot.classList.add("sat-pop");
  }, true);
})();
