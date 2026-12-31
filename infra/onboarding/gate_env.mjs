// Settings and helpers for gate_week13.mjs: the test stack's address, how to run SQL in it over ssh,
// direct gateway calls, and the Python helper. Nothing here holds a secret.
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const HERE = fileURLToPath(new URL(".", import.meta.url));
export const APP = process.env.APP || "http://localhost:18080";
export const OUT = process.env.OUT;
export const PHOTO_4MB = process.env.PHOTO_4MB;
export const PHOTO_SMALL = process.env.PHOTO_SMALL;
const PY = process.env.PY || "python";
const SSH_HOST = process.env.SSH_HOST; // e.g. user@host of the machine running the stack
const STACK_DIR = process.env.STACK_DIR; // the worktree the stack was started from, on that machine
if (!OUT || !PHOTO_4MB || !PHOTO_SMALL || !SSH_HOST || !STACK_DIR) {
  throw new Error("set OUT, PHOTO_4MB, PHOTO_SMALL, SSH_HOST and STACK_DIR");
}
mkdirSync(OUT + "/shots", { recursive: true });

export const results = { kind: "MACHINE RUN (headless Chrome, not a person)", started_at: new Date().toISOString(), times: [], checks: [] };

export function check(name, ok, detail = "") {
  results.checks.push({ name, ok: !!ok, detail: String(detail) });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail === "" ? "" : "  [" + detail + "]"}`);
}

export function save() {
  results.finished_at = new Date().toISOString();
  writeFileSync(OUT + "/results.json", JSON.stringify(results, null, 2));
}

let lap = Date.now();
export function startClock() { lap = Date.now(); }
export function step(name) {
  const now = Date.now();
  const seconds = Math.round((now - lap) / 100) / 10;
  lap = now;
  results.times.push({ step: name, seconds });
  console.log(`TIME  ${name}: ${seconds} s`);
}

export function remote(command) {
  return execFileSync("ssh", ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", SSH_HOST,
    `cd ${STACK_DIR} && ${command}`], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
}

export function sql(statement) {
  return remote(`docker compose -p w13 --env-file w13.env exec -T postgres psql -U satsandesh -d satsandesh -tAc "${statement}"`);
}

export async function api(path, { who, method = "GET", json, bytes, origin } = {}) {
  const headers = {};
  if (who) headers.Authorization = "Bearer " + who;
  if (origin) headers.Origin = origin;
  let body;
  if (json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  if (bytes) { headers["Content-Type"] = "image/jpeg"; body = bytes; }
  const r = await fetch(APP + path, { method, headers, body });
  const type = r.headers.get("content-type") || "";
  const data = type.includes("json") ? await r.json() : Buffer.from(await r.arrayBuffer());
  return { status: r.status, data, type };
}

export function helper(...args) {
  return execFileSync(PY, [HERE + "gate_week13_helpers.py", ...args], { encoding: "utf8" }).trim();
}

export function inspectBytes(name, bytes) {
  const file = `${OUT}/${name}.jpg`;
  writeFileSync(file, bytes);
  return JSON.parse(helper("inspect", file));
}
