// One more reminder, made through the API, with the three browsers watched from before it is due.
import { ELDERS, istDay, log, makeEvent, managed, publish, sleep, voiced, watcher } from "./lib.mjs";

const due = Date.now() + 60000;
const event = await makeEvent(`Watch ${new Date(due).toISOString().slice(11, 19)}`, {
  date: istDay(1),
  reminder_due_at: new Date(due).toISOString(),
});
await voiced(event.id);
log("publish:", (await publish(event.id)).status);
const w = await watcher();
await sleep(due - Date.now() + Number(process.env.AFTER_S || 90) * 1000);
for (const who of ELDERS) {
  const n = w.first(who, event.id);
  log(who, "notices:", w.count(who, event.id), n ? `first seen ${((n.firstSeen - due) / 1000).toFixed(1)} s after due: ${n.title}` : "");
}
await w.stop();
log("reminder state:", (await managed(event.id)).reminder_state);
