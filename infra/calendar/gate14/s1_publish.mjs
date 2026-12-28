// The screen path, first half: the admin types an event with a reminder a few minutes ahead, listens
// to both languages and publishes, and each elder's service worker is watched for the push.
import { createHash } from "node:crypto";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { API, DIR, ELDERS, api, audioState, button, istDay, log, managed, page, sleep, state, watcher } from "./lib.mjs";

const s = state();
const LEAD_MIN = Number(process.env.LEAD_MIN || 3);
const due = new Date(Math.ceil((Date.now() + LEAD_MIN * 60000) / 60000) * 60000);
const dueTyped = new Date(due.getTime() + 330 * 60000).toISOString().slice(0, 16); // India time
const name = `Gita Jayanti ${due.toISOString().slice(11, 16)}`;

const admin = await page("admin");
await admin.go("/calendar-admin");
await admin.until(`!!document.getElementById("cal-date")`, "the form");
await sleep(3000);
await admin.js(`const set = (i, v) => (document.getElementById(i).value = v);
  set("cal-date", "${istDay(1)}"); set("cal-place", "Main prayer hall");
  set("cal-title-en", "${name}"); set("cal-title-te", "గీతా జయంతి"); set("cal-title-hi", "गीता जयंती");
  set("cal-sentence", "Tomorrow is Gita Jayanti. Please come to the prayer hall at six in the evening.");
  document.getElementById("cal-due-other").click(); set("cal-due", "${dueTyped}"); true`);
await admin.tap(button("Save and check"), "save");
const saved = Date.now();

const review = `document.getElementById("cal-review")`;
const playButtons = `[...${review}.querySelectorAll("button")].filter((b) => b.textContent.trim().endsWith("Play"))`;
const publishButton = `[...${review}.querySelectorAll("button")].find((b) => b.textContent.trim() === "Publish")`;
await admin.until(`!!${review} && ${playButtons}.length === 2`, "both voices on the review", 240000);
log("save to both voices playable on the admin's screen:", ((Date.now() - saved) / 1000).toFixed(1), "s");
log("publish disabled before listening:", await admin.js(`${publishButton}.disabled`));

const id = (await api("admin", "GET", `/events/manage?from=${istDay(1)}&to=${istDay(1)}`)).body.items.find(
  (e) => e.titles.en === name
).id;
const made = await managed(id);
log("audio:", audioState(made).join(" "));
const hashes = {};
for (const code of ["te", "hi"]) {
  log(`${code} words:`, made.languages.find((l) => l.language === code).text);
  const r = await fetch(`${API}/events/${id}/renderings/${code}/audio`, {
    headers: { Authorization: "Bearer " + s.admin_token },
  });
  hashes[code] = createHash("sha256").update(Buffer.from(await r.arrayBuffer())).digest("hex");
}

await admin.shot("admin-review");
for (let n = 0; n < 2; n++) {
  await admin.tap(`${playButtons}[${n}]`, "hear " + n);
  await sleep(700);
  log(`admin's player ${n}:`, await admin.js(
    `(() => { const p = window.__players.at(-1); return p && {at: +p.currentTime.toFixed(2), of: +p.duration.toFixed(2)}; })()`
  ));
  await admin.until(`window.__players.at(-1).ended`, "the recording finishing", 60000);
  await sleep(1500);
}
await admin.until(`!${publishButton}.disabled`, "publish turning on", 15000);
await admin.tap(publishButton, "publish");
await admin.until(`!${review}`, "published");
const after = await managed(id);
log("status:", after.status, "| reminder:", after.reminder_state, "| due:", after.reminder_due_at,
  "| seconds until due:", Math.round((due.getTime() - Date.now()) / 1000));
admin.close();

const w = await watcher({ click: id });
await sleep(1500);
log("notices before the due time:", JSON.stringify(w.counts(id)));
await sleep(Math.max(0, due.getTime() - Date.now()) + 30000);
for (const who of ELDERS) {
  const n = w.first(who, id);
  log(who, "arrived:", w.count(who, id), n ? `${((n.firstSeen - due.getTime()) / 1000).toFixed(1)} s after due` : "");
}
await w.stop();
// for s1_tap.mjs, which follows the notification from here
writeFileSync(path.join(DIR, "s1.json"), JSON.stringify({ id, hashes, asked: w.asked }));
log("reminder state:", (await managed(id)).reminder_state, "| event", id.slice(-6));
