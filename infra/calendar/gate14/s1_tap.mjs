// The screen path, second half: for the event s1_publish.mjs left in s1.json, each service worker's
// own click handler chooses a page, and one tap there plays that person's language.
import { readFileSync } from "node:fs";
import path from "node:path";
import { APP, DIR, ELDERS, browser, button, log, notices, page, sleep } from "./lib.mjs";

const { id, hashes } = JSON.parse(readFileSync(path.join(DIR, "s1.json"), "utf8"));
const PLAY = { te: "సందేశాన్ని వినండి", hi: "संदेश सुनें", en: "Hear the reminder" };

// Headless Chrome cannot tap a system notification: run the worker's own click handler on it and
// record the address it asks to open.
async function clickNotification(who, p) {
  await p.send("ServiceWorker.enable");
  await p.send("ServiceWorker.startWorker", { scopeURL: APP + "/" }); // it sleeps when idle
  const b = await browser(who);
  let worker;
  for (let i = 0; i < 50 && !worker; i++) {
    await sleep(100);
    worker = (await b.send("Target.getTargets")).targetInfos.find((t) => t.type === "service_worker");
  }
  const { sessionId } = await b.send("Target.attachToTarget", { targetId: worker.targetId, flatten: true });
  const clicked = await b.send(
    "Runtime.evaluate",
    {
      awaitPromise: true,
      returnByValue: true,
      expression: `(async () => {
        const n = (await self.registration.getNotifications()).find((x) => x.data.url === "/calendar/${id}");
        let asked = null;
        self.clients.openWindow = (u) => { asked = u; return Promise.resolve(null); };
        self.dispatchEvent(new NotificationEvent("notificationclick", { notification: n }));
        await new Promise((r) => setTimeout(r, 1500));
        return asked;
      })()`,
    },
    sessionId
  );
  b.close();
  return clicked.result.value;
}

for (const who of ELDERS) {
  const p = await page(who);
  await p.go("/calendar");
  await sleep(1500);
  const shown = await notices(p, id);
  log(who, "notification:", shown.length, JSON.stringify(shown[0]));
  const opens = await clickNotification(who, p);
  log(who, "the click handler asks to open:", opens);
  await p.go(new URL(opens).pathname);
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
  log(who, "page errors:", p.errors.length);
  p.close();
}
