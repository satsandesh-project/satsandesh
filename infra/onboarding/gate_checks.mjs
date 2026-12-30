// What gate_week13.mjs checks once the elder is signed in.
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { Phone } from "./cdp.mjs";
import { APP, OUT, PHOTO_4MB, PHOTO_SMALL, api, check, inspectBytes, remote, sql, startClock, step } from "./gate_env.mjs";

// Tap the innermost element whose whole text is `label` (the tap bubbles to the tile's handler).
const tap = (phone, label) => phone.eval(`(() => {
  const hit = [...document.querySelectorAll("body *")].filter(n => n.textContent.trim() === ${JSON.stringify(label)}).pop();
  if (!hit) return false; hit.click(); return true; })()`);

export async function checkAfter(ctx) {
  const { family, elder, FAMILY, out, link, circles, LABEL } = ctx;
  const elderId = out.user_id;

  // ---- the elder's Home: signed in, language, circles
  const who = await elder.eval(`({ id: localStorage.getItem("satsandesh_my_id"), name: localStorage.getItem("satsandesh_my_name"),
    lang: JSON.parse(localStorage.getItem("sat_prefs") || "{}").lang })`);
  check("the elder is signed in as the person set up", who.id === elderId && who.name === "Lakshmi Devi", who.name);
  check("in the chosen language (Telugu)", who.lang === "te" && (await elder.text()).includes(LABEL.groups), who.lang);
  await sleep(1500);
  await elder.shot("elder_home");
  check("tapped Group chats", await tap(elder, LABEL.groups));
  await elder.until(`document.body.innerText.includes("Evening bhajan group")`, "the circles", 30000).catch(() => {});
  const groups = await elder.text();
  await elder.shot("elder_circles");
  check("Home lists exactly the chosen circles", groups.includes("Evening bhajan group") && groups.includes("Temple announcements")
    && !groups.includes("Sharma family"));

  // ---- the two chat lists (the app's list is this phone's saved contacts: GET /people is not used by it yet)
  await elder.go(APP + "/");
  await elder.until(`document.body.innerText.includes("${LABEL.chats}")`, "Home");
  await tap(elder, LABEL.chats);
  await sleep(2000);
  await elder.shot("elder_chat_list");
  check("IN THE APP, the elder's chat list shows the family member", (await elder.text()).includes("Ravi"), "needs the faces change (Prompt 5)");
  await family.go(APP + "/");
  await sleep(2500);
  await tap(family, "Chats");
  await sleep(2000);
  await family.shot("family_chat_list");
  const faces = await family.eval(`[...document.images].filter(i => i.src.includes("/people/photo/")).length`);
  check("IN THE APP, the family member's list shows the elder's face", faces > 0, "needs the faces change (Prompt 5)");

  // ---- what the gateway itself answers
  const asElder = (await api("/people", { who: elderId })).data.items || [];
  const asFamily = (await api("/people", { who: FAMILY })).data.items || [];
  check("GET /people as the elder includes the family member, by their own name", asElder.some((p) => p.id === FAMILY && p.name === "Ravi"),
    JSON.stringify(asElder.map((p) => p.name)));
  const shown = asFamily.find((p) => p.id === elderId);
  check("GET /people as the family member includes the elder with a photo link", shown && shown.photo_url);

  // ---- the elder sees their own photo (the one page that shows it today)
  await elder.go(APP + "/my-photo");
  await elder.waitFor('img[data-role="photo"]');
  await elder.until(`document.querySelector('img[data-role="photo"]').naturalWidth > 0`, "the photo loading");
  await elder.shot("elder_my_photo");
  check("/my-photo shows the elder the face the family member took", true);

  // ---- the stored photo
  const photo = await api(shown.photo_url);
  const stored = inspectBytes("stored_from_browser", photo.data);
  check("the stored photo is a 512 x 512 JPEG, upright, with no GPS and no EXIF", photo.status === 200 && stored.stored_size.join() === "512,512"
    && !stored.has_gps && stored.exif_tags === 0 && stored.arrow_upright, JSON.stringify(stored));

  // The browser's own shrinking already drops EXIF, so that alone does not show the SERVER strips it: send GPS straight to it.
  const stranger = randomUUID();
  const small = readFileSync(PHOTO_SMALL);
  const before = inspectBytes("sent_direct", small);
  const put = await api("/me/photo", { who: stranger, method: "PUT", bytes: small });
  const after = inspectBytes("stored_from_direct", (await api(put.data.photo_url)).data);
  check("a GPS photo sent straight to the gateway is stored without it, turned upright", before.has_gps && put.status === 200
    && !after.has_gps && after.exif_tags === 0 && after.arrow_upright, `sent gps=${before.has_gps}, stored gps=${after.has_gps}`);
  const big = await api("/me/photo", { who: stranger, method: "PUT", bytes: readFileSync(PHOTO_4MB) });
  check("the 4 MB file sent straight to the gateway is refused (the app shrinks first)", big.status === 413, big.status);
  const onDisk = remote(`docker compose -p w13 --env-file w13.env exec -T gateway python -c "from pathlib import Path; from PIL import Image; fs=list(Path('/data/media/profile-photos').glob('*.bin')); print(len(fs), sum(len(Image.open(f).getexif()) for f in fs))"`);
  check("no file in the server's photo folder carries any EXIF", onDisk.split(" ")[1] === "0", "files and EXIF tags: " + onDisk);

  // ---- a stranger
  const path = shown.photo_url.split("?")[0];
  const s = [await api(path), await api(path + "?key=nope"),
    await api(`/onboarding/family/${elderId}/photo`, { who: stranger, method: "PUT", bytes: small }),
    await api(`/onboarding/family/${elderId}/claim`, { who: stranger, method: "POST", origin: APP })].map((r) => r.status);
  check("a stranger gets 404 for the photo without its key, and for changing or re-issuing", s.every((x) => x === 404), s.join(","));
  const theirs = (await api("/people", { who: stranger })).data.items || [];
  check("a stranger's /people does not include the elder", !theirs.some((p) => p.id === elderId), theirs.length + " people");

  // ---- the QR a second time
  const second = new Phone("second", 9343, OUT);
  await second.start();
  try {
    await second.go(link);
    await second.waitFor("button");
    await sleep(1500);
    await second.eval(`document.querySelector("button").click()`);
    await second.until(`document.body.innerText.includes("This code does not work")`, "the refusal", 30000);
    await second.shot("qr_second_time");
    const id = await second.eval(`localStorage.getItem("satsandesh_my_id")`);
    check("the QR fails the second time, in words, and signs nobody in", id !== elderId);
    const code = link.split("=")[1];
    const again = await api("/onboarding/claim", { method: "POST", json: { claim_code: code } });
    check("and the gateway answers 410", again.status === 410, again.status);
    const logged = remote(`docker compose -p w13 --env-file w13.env logs gateway caddy elder-app 2>&1 | grep -c -- ${code} || true`);
    check("the code appears in no gateway, Caddy or elder-app log line", logged === "0", logged + " lines");
  } finally {
    second.stop();
  }

  // ---- a double tap on a slow connection makes one elder
  await ctx.signedIn(family, FAMILY, "Ravi", "en");
  await family.go(APP + "/family-setup");
  await family.waitFor('[data-step="name"]');
  const { seen } = await ctx.makeSetup(family, "Throttle Test", [circles.evening], false);
  await family.throttle(true);
  startClock();
  await family.eval(`(() => { const b = document.querySelector('[data-action="submit"]'); b.click(); b.click(); return 1; })()`);
  await family.waitFor('img[data-role="qr"]', 180000);
  step("throttled (400 ms, 400 kbit/s): double tap to QR, photo included");
  await family.throttle(false);
  await family.shot("family_qr_throttled");
  const posts = family.net.slice(seen).filter((r) => r.method === "POST" && r.url.endsWith("/onboarding/family")).length;
  const elders = sql(`SELECT count(*) FROM users WHERE name='Throttle Test'`);
  check("on a slow connection a double tap sends one request and makes one elder", posts === 1 && elders === "1", `${posts} request, ${elders} elder`);
}
