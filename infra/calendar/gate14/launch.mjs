// Seeds the throwaway stack, starts one headless Chrome per person and STAYS RUNNING: the
// notification permission lasts only while this process holds the browsers.
//   node launch.mjs
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { APP, DIR, PORTS, browser, compose, log, sleep } from "./lib.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CHROME = process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";

mkdirSync(DIR, { recursive: true });
const stateFile = path.join(DIR, "state.json");
if (!existsSync(stateFile)) {
  const out = compose("exec -T gateway python -", readFileSync(path.join(HERE, "seed.py"), "utf8"));
  const line = out.split("\n").find((l) => l.startsWith("{"));
  if (!line) throw new Error("seeding printed no people");
  writeFileSync(stateFile, line);
  log("seeded: one admin, three elders (te, hi, en), a circle of te and hi");
}

const held = [];
for (const [who, port] of Object.entries(PORTS)) {
  spawn(
    CHROME,
    ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${path.join(DIR, "chrome-" + who)}`,
     "--no-first-run", "--mute-audio", "--autoplay-policy=document-user-activation-required", "about:blank"],
    { stdio: "ignore" }
  );
  for (let i = 0; ; i++) {
    try {
      const b = await browser(who);
      await b.send("Browser.grantPermissions", { origin: APP, permissions: ["notifications"] });
      held.push(b);
      break;
    } catch (e) {
      if (i > 100) throw e;
      await sleep(200);
    }
  }
}
log("four browsers are up");
setInterval(() => {}, 1 << 30);
