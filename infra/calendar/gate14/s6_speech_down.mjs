// The speech service is stopped: the admin must see it, and nothing may be published by accident.
// Then it is started again. Driven through /calendar-admin.
import { button, compose, istDay, log, managed, api, audioState, page, publish, sleep, sql, watcher } from "./lib.mjs";

const name = `Speech down ${new Date().toISOString().slice(11, 19)}`;
compose("stop render");
log("render stopped");

const admin = await page("admin");
await admin.go("/calendar-admin");
await admin.until(`!!document.getElementById("cal-date")`, "the form");
await sleep(3000);
await admin.js(`const set = (i, v) => (document.getElementById(i).value = v);
  set("cal-date", "${istDay(1)}"); set("cal-title-en", "${name}");
  set("cal-sentence", "Tomorrow is the full moon. Please come to the prayer hall."); true`);
await admin.tap(button("Save and check"), "save");
await admin.until(`!!document.getElementById("cal-review")`, "the review step", 60000);
const w = await watcher();
const review = `document.getElementById("cal-review")`;
const screen = () => admin.js(`(() => { const r = ${review}; if (!r) return "no review open";
  const publish = [...r.querySelectorAll("button")].find((b) => b.textContent.trim() === "Publish");
  const says = ["still being made", "There is no recording", "No recording for", "Publish without these recordings"]
    .filter((s) => r.innerText.includes(s));
  return "page says: [" + says.join("; ") + "] | tick box: " + !!r.querySelector("#cal-accept-missing") +
    " | Publish disabled: " + publish.disabled; })()`);
const id = (await api("admin", "GET", `/events/manage?from=${istDay(1)}&to=${istDay(1)}`)).body.items.find(
  (e) => e.titles.en === name
).id;
const job = () =>
  sql(`select status || ' after ' || attempts || ' attempts' from jobs
       where job_type = 'event_render' and payload->>'event_id' = '${id}'`)[0];

await sleep(5000);
log("at first:", await screen(), "| job", job());
await sleep(175000);
log("3 min later:", await screen(), "| job", job());
await admin.shot(`speech-down-${process.env.TAG || "run"}`);
log("audio:", audioState(await managed(id)).join(" "));
const refused = await publish(id);
log("publish without accepting ->", refused.status, refused.body.detail);
log("status:", (await managed(id)).status, "| notices:", JSON.stringify(w.counts(id)));

compose("start render");
log("render started again");
await sleep(60000);
log("1 min later:", audioState(await managed(id)).join(" "), "| job", job());
const patched = await api("admin", "PATCH", `/events/${id}`, {
  reminder_text: "Tomorrow is the full moon. Please come to the prayer hall in the evening.",
});
log("the sentence edited ->", patched.status);
await sleep(30000);
log("30 s later:", audioState(await managed(id)).join(" "), "| status:", (await managed(id)).status);
await w.stop();
admin.close();
