// Three events due at the same moment: one for the circle (te and hi), one cancelled before it is
// due, one edited before it is due. The circle's one doubles as the control: the watcher must see it.
import { ELDERS, api, istDay, log, makeEvent, managed, publish, sleep, state, voiced, watcher } from "./lib.mjs";

const due = Date.now() + 100000;
const when = { date: istDay(1), reminder_due_at: new Date(due).toISOString() };
const tag = new Date(due).toISOString().slice(11, 19);

const circle = await makeEvent(`Circle ${tag}`, { ...when, circle_id: state().circle_id });
const cancelled = await makeEvent(`Cancelled ${tag}`, when);
const edited = await makeEvent(`Edited ${tag}`, when);
for (const e of [circle, cancelled, edited]) {
  await voiced(e.id);
  log("publish", e.titles.en, "->", (await publish(e.id)).status);
}
const w = await watcher();
log("cancel ->", (await api("admin", "POST", `/events/${cancelled.id}/cancel`)).status);
const patched = await api("admin", "PATCH", `/events/${edited.id}`, { place: "The garden hall" });
log("edit ->", patched.status, "| status is now:", patched.body.status);

for (const who of ELDERS) {
  const listed = (await api(who, "GET", `/events?from=${istDay(1)}&to=${istDay(1)}`)).body.items.map((e) => e.id);
  const direct = (await api(who, "GET", `/events/${circle.id}`)).status;
  log(who, "circle event in their list:", listed.includes(circle.id), "| GET by address:", direct);
}

await sleep(due - Date.now() + 40000);
log("circle   ", JSON.stringify(w.counts(circle.id)), "| state:", (await managed(circle.id)).reminder_state);
log("cancelled", JSON.stringify(w.counts(cancelled.id)), "| state:", (await managed(cancelled.id)).reminder_state);
log("edited   ", JSON.stringify(w.counts(edited.id)), "| status:", (await managed(edited.id)).status);

const again = await publish(edited.id);
log("republish the edited one ->", again.status);
const republished = Date.now();
await sleep(30000);
log("edited   ", JSON.stringify(w.counts(edited.id)), "| state:", (await managed(edited.id)).reminder_state);
const n = w.first("te", edited.id);
if (n) log("te got it", ((n.firstSeen - republished) / 1000).toFixed(1), "s after republishing");
log("cancelled, at the end", JSON.stringify(w.counts(cancelled.id)));
await w.stop();
