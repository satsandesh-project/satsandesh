// The month view at twice the text size, on a 390 px wide screen, in Telugu and Hindi.
import { api, log, page, sleep } from "./lib.mjs";

// the size is the person's own setting on the server: the page takes it from there
for (const who of ["te", "hi"]) {
  log(who, "PATCH /me/settings font_scale 200 ->", (await api(who, "PATCH", "/me/settings", { font_scale: 200 })).status);
  const p = await page(who);
  await p.go("/");
  await sleep(2500);
  await p.go("/calendar");
  await p.until(`!!document.querySelector('[id^="event-on-"]')`, "the month's events");
  await sleep(2500);
  log(who, "text size", await p.js(`getComputedStyle(document.documentElement).fontSize`),
    "| page width (390 = no sideways scroll):", await p.js(`document.documentElement.scrollWidth`),
    "| smallest day cell (w x h px):", await p.js(`(() => {
      const cells = [...document.querySelectorAll("button, div")]
        .filter((e) => /^\\d{1,2}[◆✕]?$/.test(e.textContent) && e.getBoundingClientRect().width < 100 && e.getBoundingClientRect().width > 0);
      return Math.round(Math.min(...cells.map((c) => c.getBoundingClientRect().width))) + " x " +
        Math.round(Math.min(...cells.map((c) => c.getBoundingClientRect().height))); })()`),
    "| page errors:", p.errors.length);
  await p.shot(`month-200-${who}`);
  await api(who, "PATCH", "/me/settings", { font_scale: 100 });
  p.close();
}
