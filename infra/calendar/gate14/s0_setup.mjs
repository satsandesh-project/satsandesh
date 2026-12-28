// Each elder turns reminders on from /calendar; the admin signs in on /calendar-admin.
import { ELDERS, log, page, sleep, state, sql } from "./lib.mjs";

const s = state();
const REMIND = { te: "నాకు గుర్తు చేయండి", hi: "मुझे याद दिलाएँ", en: "Remind me" };

for (const who of ELDERS) {
  const p = await page(who);
  await p.go("/");
  await p.js(`localStorage.setItem("satsandesh_my_id", ${JSON.stringify(s.people[who])});
    localStorage.setItem("sat_prefs", JSON.stringify({lang: "${who}"})); true`);
  await p.go("/calendar");
  await p.tap(
    `[...document.querySelectorAll("button")].find((b) => b.textContent.includes(${JSON.stringify(REMIND[who])}))`,
    "remind me"
  );
  await p.until(`window.satsangRemind.status().state === "on"`, "reminders on", 60000);
  log(who, "reminders on; page errors:", p.errors.length);
  p.close();
}
await sleep(1000);
log("push subscriptions in the database:", sql("select count(*) from push_subscriptions")[0]);

const admin = await page("admin");
await admin.go("/calendar-admin");
await admin.until(`!!document.getElementById("cal-token")`, "sign in");
await sleep(1000);
await admin.js(`document.getElementById("cal-token").value = ${JSON.stringify(s.admin_token)}; true`);
await admin.tap(
  `[...document.querySelectorAll("button")].find((b) => b.textContent.includes("Sign in"))`,
  "sign in button"
);
await admin.until(`!!document.getElementById("cal-date")`, "the form");
await sleep(5000);
log("circle choices offered to the admin:",
  await admin.js(`[...document.getElementById("cal-circle").options].map((o) => o.textContent).join(" | ")`));
await admin.shot("admin-signed-in");
admin.close();
