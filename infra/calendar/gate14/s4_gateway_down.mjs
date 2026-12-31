// The gateway is stopped over the reminder's time. Started again the same day it sends once; if the
// day has passed it sends nothing. "The next day" is made by moving the event's times (and its job's)
// in the TEST database, not the server's clock.
import { compose, istDay, log, makeEvent, managed, publish, ready, sleep, sql, voiced, watcher } from "./lib.mjs";

const tag = new Date().toISOString().slice(11, 19);

// same day
const due = Date.now() + 75000;
const same = await makeEvent(`Same day ${tag}`, { date: istDay(1), reminder_due_at: new Date(due).toISOString() });
await voiced(same.id);
log("publish ->", (await publish(same.id)).status);
const w = await watcher();
compose("stop gateway");
log("gateway stopped", Math.round((due - Date.now()) / 1000), "s before the reminder is due");
await sleep(due - Date.now() + 60000);
log("60 s after due, still stopped:", JSON.stringify(w.counts(same.id)));
compose("start gateway");
await ready();
const back = Date.now();
log("gateway ready again");
await sleep(30000);
const n = w.first("te", same.id);
log("same day:", JSON.stringify(w.counts(same.id)),
  n ? `| te saw it ${((n.firstSeen - back) / 1000).toFixed(1)} s after ready` : "", "| state:", (await managed(same.id)).reminder_state);
compose("restart gateway");
await ready();
await sleep(30000);
log("after one more restart:", JSON.stringify(w.counts(same.id)));

// next day
const later = await makeEvent(`Next day ${tag}`, {
  date: istDay(1),
  reminder_due_at: new Date(Date.now() + 3600000).toISOString(),
});
await voiced(later.id);
log("publish ->", (await publish(later.id)).status);
compose("stop gateway");
sql(`update events set date = '${istDay(0)}', reminder_due_at = now() - interval '1 day' where id = '${later.id}';
  update jobs set next_attempt_at = now() - interval '1 day'
   where job_type = 'event_reminder' and payload->>'event_id' = '${later.id}';`);
log("moved to yesterday:", sql(`select e.date, to_char(e.reminder_due_at at time zone 'Asia/Kolkata', 'YYYY-MM-DD HH24:MI'),
  j.status from events e join jobs j on j.payload->>'event_id' = e.id::text and j.job_type = 'event_reminder'
  where e.id = '${later.id}'`).join(" "));
compose("start gateway");
await ready();
await sleep(30000);
log("next day:", JSON.stringify(w.counts(later.id)), "| state:", (await managed(later.id)).reminder_state);
log("job:", sql(`select status, attempts from jobs where job_type = 'event_reminder' and payload->>'event_id' = '${later.id}'`)[0],
  "| delivery rows:", sql(`select count(*) from event_deliveries where event_id = '${later.id}'`)[0]);
log("log line:", compose("logs --since 2m gateway")
  .split("\n").filter((l) => l.includes("event reminder missed")).map((l) => l.slice(l.indexOf("event reminder missed")))[0]);
await w.stop();
