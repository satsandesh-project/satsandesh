// The screen path, second half: s1_publish.mjs tapped each notification as it arrived and left in
// s1.json the address the worker's click handler asked for. Open it: one tap there plays that
// person's language.
import { readFileSync } from "node:fs";
import path from "node:path";
import { DIR, ELDERS, button, log, page, sleep } from "./lib.mjs";

const { id, hashes, asked } = JSON.parse(readFileSync(path.join(DIR, "s1.json"), "utf8"));
const PLAY = { te: "సందేశాన్ని వినండి", hi: "संदेश सुनें", en: "Hear the reminder" };

for (const who of ELDERS) {
  log(who, "the click handler asked to open:", asked[who] || "nothing: no notification was tapped");
  if (!asked[who]) continue;
  const p = await page(who);
  await p.go(new URL(asked[who]).pathname);
  if (who === "en") {
    await p.until(`!!document.querySelector("h1")`, "the event");
    await sleep(3000);
    log(who, "play button:", await p.js(`!!(${button(PLAY.en)})`), "| sounds started:", await p.js(`window.__players.length`));
    log(who, "page text:", (await p.js(`document.body.innerText`)).replace(/\s+/g, " ").slice(0, 240));
  } else {
    await p.until(`!!(${button(PLAY[who])})`, "the play button");
    await sleep(2000);
    log(who, "sounds before the tap:", await p.js(`window.__players.length`));
    await p.tap(button(PLAY[who]), "play");
    const first = await p.js(`window.__players.at(-1).currentTime`);
    await sleep(1200);
    const second = await p.js(`window.__players.at(-1).currentTime`);
    const heard = await p.js(`fetch(window.__players.at(-1).src).then((r) => r.arrayBuffer())
      .then((b) => crypto.subtle.digest("SHA-256", b))
      .then((d) => [...new Uint8Array(d)].map((x) => x.toString(16).padStart(2, "0")).join(""))`);
    const which = Object.keys(hashes).find((k) => hashes[k] === heard) || "neither";
    log(who, "one tap: currentTime", first.toFixed(2), "->", second.toFixed(2), "| the recording is the admin's:", which);
  }
  await p.shot(`event-${who}`);
  log(who, "page errors:", p.errors.length, "| event", id.slice(-6));
  p.close();
}
