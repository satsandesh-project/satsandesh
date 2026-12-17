// The first-visit journey of the orange dot. It sits between the three languages; a tap on one sends
// it gliding to the right before the page changes. It waits there through the "Is this right?" and
// name screens, then slides up into its place in the header while
// the home page's parts rise into view. Screens only mark where it belongs (data-dot); this draws it.
(function () {
  if (window.__satIntro) return;
  window.__satIntro = true;

  var MOVE_MS = 900;
  var LEAD_MS = 750; // the dot is most of the way there before the first page changes

  var style = document.createElement("style");
  style.textContent =
    ".sat-fly{position:fixed;z-index:70;width:52px;height:52px;border-radius:16px;" +
    "background:#b4531a;display:flex;align-items:center;justify-content:center;pointer-events:none;" +
    "box-shadow:0 6px 18px rgba(180,83,26,.28);" +
    "transition:left .9s cubic-bezier(.45,0,.2,1),top .9s cubic-bezier(.45,0,.2,1),box-shadow .9s}" +
    ".sat-fly span{width:20px;height:20px;border-radius:50%;background:#f6d68a}" +
    ".sat-fly.sat-landing{box-shadow:none}" +
    "body.sat-flying [data-dot=home]{visibility:hidden}" +
    "@keyframes sat-rise{from{opacity:0;translate:0 34px}to{opacity:1;translate:0 0}}" +
    "@keyframes sat-fade{from{opacity:0}to{opacity:1}}" +
    "body.sat-reveal [data-reveal=thought],body.sat-reveal [data-reveal=grid]>*" +
    "{animation:sat-rise .6s ease-out both}" +
    "body.sat-reveal [data-reveal=thought]{animation-delay:.35s}" +
    "body.sat-reveal [data-reveal=grid]>:nth-child(1){animation-delay:.55s}" +
    "body.sat-reveal [data-reveal=grid]>:nth-child(2){animation-delay:.7s}" +
    "body.sat-reveal [data-reveal=grid]>:nth-child(3){animation-delay:.85s}" +
    "body.sat-reveal [data-reveal=grid]>:nth-child(4){animation-delay:1s}" +
    "body.sat-reveal [data-tour]{animation:sat-fade .5s ease 1.7s both}" +
    "@media (prefers-reduced-motion:reduce){.sat-fly{transition:none}" +
    "body.sat-reveal [data-reveal],body.sat-reveal [data-reveal]>*," +
    "body.sat-reveal [data-tour]{animation:none}}";
  document.head.appendChild(style);

  var dot = null;
  var landing = false;
  var leaving = null; // the timer that runs while the first page waits for the dot

  function put(el) {
    var box = el.getBoundingClientRect();
    dot.style.left = box.left + "px";
    dot.style.top = box.top + "px";
  }

  function drop() {
    if (dot) dot.remove();
    dot = null;
    landing = false;
    document.body.classList.remove("sat-flying");
  }

  function step() {
    if (!document.body) return;
    var spot =
      document.querySelector("[data-dot=choose]") || document.querySelector("[data-dot=side]");
    var home = document.querySelector("[data-dot=home]");
    if (leaving) {
      if (spot && spot.getAttribute("data-dot") === "choose") return; // hold it on the right
      clearTimeout(leaving);
      leaving = null;
    }
    if (spot) {
      if (!dot) {
        dot = document.createElement("div");
        dot.className = "sat-fly";
        dot.setAttribute("aria-hidden", "true");
        dot.appendChild(document.createElement("span"));
        put(spot); // appears in place, without flying in from a corner
        document.body.appendChild(dot);
        document.body.classList.add("sat-flying");
      }
      landing = false;
      dot.classList.remove("sat-landing");
      put(spot);
    } else if (dot && home) {
      put(home);
      if (!landing) {
        landing = true;
        dot.classList.add("sat-landing");
        document.body.classList.add("sat-reveal");
        setTimeout(function () { if (landing) drop(); }, MOVE_MS + 60);
        setTimeout(function () { document.body.classList.remove("sat-reveal"); }, 2600);
      }
    } else if (dot) {
      drop();
    }
  }

  var passing = false; // the held-back tap, being let through

  document.addEventListener(
    "click",
    function (event) {
      if (passing || !(event.target instanceof Element)) return;
      var button = event.target.closest("button[lang]");
      var spot = document.querySelector("[data-dot=choose]");
      if (!button || !spot || !dot) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (leaving) return; // one language at a time
      // To the right edge of the page's column, level with where the next screen keeps it (the
      // screens are centred, so that is a little above the middle).
      var column = spot.parentElement.getBoundingClientRect();
      dot.style.left = column.right - 52 + "px";
      dot.style.top = Math.max(16, window.innerHeight / 2 - 102) + "px";
      // if the next screen never comes, the dot goes back between the languages
      leaving = setTimeout(function () { leaving = null; step(); }, 6000);
      setTimeout(function () {
        passing = true;
        button.click();
        passing = false;
      }, window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : LEAD_MS);
    },
    true
  );

  new MutationObserver(step).observe(document.documentElement, { childList: true, subtree: true });
  window.addEventListener("resize", step);
  window.addEventListener("scroll", step, true);
  setInterval(function () { if (dot) step(); }, 150); // fonts loading can shift a spot
})();
