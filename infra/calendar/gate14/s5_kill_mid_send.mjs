// The gateway is killed in the middle of a send and started again: nobody may get the reminder twice.
// Three pushes take under a second, so a TEMPORARY trigger in the test database holds each person's
// "delivered" mark for 6 seconds; the kill then lands between the first person and the second.
import { istDay, log, makeEvent, managed, publish, ready, sleep, sql, ssh, compose, voiced, watcher } from "./lib.mjs";

sql(`create or replace function gate_slow() returns trigger language plpgsql as
  $$ begin perform pg_sleep(6); return new; end $$;
  create or replace trigger gate_slow before update on event_deliveries for each row
  when (old.status = 'pending' and new.status = 'delivered') execute function gate_slow();`);

const due = Date.now() + 40000;
const event = await makeEvent(`Restart ${new Date(due).toISOString().slice(11, 19)}`, {
  date: istDay(1),
  reminder_due_at: new Date(due).toISOString(),
});
await voiced(event.id);
log("publish ->", (await publish(event.id)).status);
const w = await watcher();
const rows = () =>
  sql(`select status || ':' || count(*) from event_deliveries where event_id = '${event.id}' group by status`).join(" ");
const jobs = () =>
  sql(`select job_type || '=' || status from jobs where payload->>'event_id' = '${event.id}'
       and job_type <> 'event_render' order by created_at`).join(" ");

log(ssh(`for i in $(seq 1 200); do
  n=$(echo "select count(*) from event_deliveries where event_id = '${event.id}' and status = 'delivered'" |
      docker exec -i w14-postgres-1 sh -c 'psql -At -U "$POSTGRES_USER" -d "$POSTGRES_DB"')
  if [ "$n" -ge 1 ]; then sleep 2; docker kill w14-gateway-1 >/dev/null; echo "gateway killed with $n delivered"; break; fi
  sleep 0.5
done`).trim());
await sleep(8000);
log("while down: browsers", JSON.stringify(w.counts(event.id)), "| rows", rows(), "| jobs", jobs());

compose("start gateway");
await ready();
const back = Date.now();
log("gateway ready again");
const total = () => Object.values(w.counts(event.id)).reduce((a, b) => a + b, 0);
let minute = 0;
while (total() < 3 && Date.now() - back < 9 * 60000) {
  await sleep(5000);
  if (Date.now() - back > (minute + 1) * 60000) {
    minute += 1;
    log(`${minute} min after restart: browsers`, JSON.stringify(w.counts(event.id)), "| jobs", jobs());
  }
}
log("the rest had arrived", ((Date.now() - back) / 1000).toFixed(0), "s after the restart (or gave up)");
await sleep(60000);
log("at the end: browsers", JSON.stringify(w.counts(event.id)), "| rows", rows(), "| jobs", jobs());
log("state:", (await managed(event.id)).reminder_state);
sql("drop trigger gate_slow on event_deliveries; drop function gate_slow();");
log("trigger removed");
await w.stop();
