// The Week 13 MACHINE run (GATE_WEEK13.md): the family onboarding flow on a real stack, with two separate
// headless Chrome profiles, "family" and "elder". It is not a person, a camera or a phone: the "scan"
// is the elder's browser opening the link the QR encodes (checked pixel for pixel against the QR).
//   OUT=... PHOTO_4MB=... PHOTO_SMALL=... PY=... SSH_HOST=... STACK_DIR=... node gate_week13.mjs
import { randomUUID } from "node:crypto";
import { writeFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { Phone } from "./cdp.mjs";
import { APP, OUT, PHOTO_4MB, api, check, helper, results, save, sql, startClock, step } from "./gate_env.mjs";
import { checkAfter } from "./gate_checks.mjs";

const FAMILY = randomUUID();
const LABEL = { chats: "చాట్‌లు", groups: "గ్రూప్ చాట్‌లు" };

async function seed() {
  const names = [["Evening bhajan group", "group"], ["Sharma family", "group"], ["Temple announcements", "announcement"]];
  const ids = [];
  for (const [name, kind] of names) {
    const r = await api("/circles", { who: FAMILY, method: "POST", json: { name, kind } });
    if (r.status >= 300) throw new Error("could not make a circle: " + r.status);
    ids.push(r.data.id);
  }
  // What an admin does: make the family member a moderator. Their name stays the gateway's "Test Elder".
  sql(`UPDATE users SET role='moderator' WHERE id='${FAMILY}'`);
  return ids;
}

async function signedIn(phone, id, name, lang) {
  await phone.go(APP + "/");
  await phone.eval(`(localStorage.clear(), localStorage.setItem("satsandesh_my_id", "${id}"),
    localStorage.setItem("satsandesh_my_name", "${name}"),
    localStorage.setItem("sat_prefs", JSON.stringify({lang: "${lang}", locked: true})), 1)`);
}

async function fillSetup(f, name, circles, timed) {
  const mark = timed ? step : () => {};
  await f.type('input[data-field="name"]', name);
  await f.click('[data-action="next"]');
  await f.waitFor('[data-step="photo"]');
  mark("family: name");
  await f.setFile('input[data-input="take"]', PHOTO_4MB);
  await f.waitFor('img[data-role="preview"]');
  mark("family: 4 MB photo chosen to preview (shrunk in the browser)");
  await f.click('input[data-field="consent"]');
  await f.click('[data-action="next"]');
  await f.waitFor('[data-step="language"]');
  mark("family: consent tick and use photo");
  await f.click('[data-action="language"][data-lang="te"]');
  await f.waitFor('[data-step="circles"]');
  mark("family: language");
  for (const id of circles) await f.click(`[data-circle="${id}"]`);
  mark("family: circles");
}

export async function makeSetup(f, name, circles, timed) {
  const seen = f.net.length;
  await fillSetup(f, name, circles, timed);
  return { seen };
}

async function main() {
  const family = new Phone("family", 9341, OUT);
  const elder = new Phone("elder", 9342, OUT);
  const phones = [family, elder];
  try {
    await family.start();
    await elder.start();
    const [evening, sharma, news] = await seed();
    await signedIn(family, FAMILY, "Ravi", "en");

    // ------------------------------------------------------------ the family member's phone
    startClock();
    await family.go(APP + "/family-setup");
    await family.waitFor('[data-step="name"]');
    step("family: page open to the name screen");
    const { seen } = await makeSetup(family, "Lakshmi Devi", [evening, news], true);
    await family.click('[data-action="submit"]');
    await family.waitFor('img[data-role="qr"]');
    step("family: tap to QR shown (account made, photo uploaded)");
    await family.shot("family_qr");
    const post = family.net.slice(seen).find((r) => r.method === "POST" && r.url.endsWith("/onboarding/family"));
    const out = await family.body(post);
    const put = family.net.slice(seen).find((r) => r.method === "PUT" && r.url.includes("/photo"));
    check("the account was made (201)", post.status === 201, post.status);
    check("the photo upload was accepted (200)", put && put.status === 200, put && put.status);
    const link = `${APP}/claim#claim=${out.claim_code}`;
    writeFileSync(OUT + "/qr.png", Buffer.from(out.qr_png.split(",")[1], "base64"));
    check("the QR on screen encodes exactly <elder app>/claim#claim=<code>", helper("qr", link, OUT + "/qr.png") === "MATCH");
    const page = await family.eval("document.documentElement.outerHTML + JSON.stringify([localStorage, sessionStorage]) + location.href");
    check("the code is not in the page, storage or address", !page.includes(out.claim_code));

    // ------------------------------------------------------------ the elder's phone "scans" it
    startClock();
    await elder.go(link);
    await elder.waitFor("button");
    await sleep(1500); // the page has to be interactive before a tap counts
    await elder.shot("elder_claim");
    await elder.eval(`document.querySelector("button").click()`);
    await elder.until(`location.pathname === "/" && localStorage.getItem("satsandesh_my_id") === "${out.user_id}"`, "signed in on Home");
    await elder.until(`document.body.innerText.includes("${LABEL.groups}")`, "Home drawn in Telugu");
    step("elder: open the link, one tap, Home drawn");

    await checkAfter({ family, elder, FAMILY, out, link, circles: { evening, sharma, news }, LABEL, makeSetup, signedIn });
    const errors = phones.flatMap((p) => p.errors);
    check("no script errors on either phone", errors.length === 0, errors.join(" | ").slice(0, 300));
  } catch (err) {
    results.error = err.message;
    console.log("DRIVER ERROR:", err.message);
    for (const p of phones) await p.shot("error_" + p.name).catch(() => {});
  } finally {
    save();
    phones.forEach((p) => p.stop());
    const failed = results.checks.filter((c) => !c.ok).length;
    console.log(`${results.checks.length - failed} passed, ${failed} failed${results.error ? ", run did NOT finish" : ""}`);
    process.exit(results.error ? 1 : 0);
  }
}

main();
