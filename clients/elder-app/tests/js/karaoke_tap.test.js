// The "tap to time" logic of /sing-admin (assets/karaoke_tap.js), no DOM and no dependencies:
//   node --test tests/js/karaoke_tap.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const k = require(path.join(__dirname, "..", "..", "assets", "karaoke_tap.js"));
const player = require(path.join(__dirname, "..", "..", "assets", "karaoke.js"));

test("one sung line per line, blank lines skipped", () => {
  const r = k.parseLyrics("  ॐ नमः शिवाय  \n\n\r\nहर हर   महादेव\n");
  assert.deepEqual(r.lines, ["ॐ नमः शिवाय", "हर हर महादेव"]);
  assert.deepEqual(r.errors, []);
});

test("(3) at the end means the line is sung three times", () => {
  assert.deepEqual(k.parseLyrics("शिव शंभो (3)\nहर (x2)").lines, ["शिव शंभो", "शिव शंभो", "शिव शंभो", "हर", "हर"]);
  const bad = k.parseLyrics("ok\nशिव (0)\nहर (25)");
  assert.deepEqual(bad.lines, ["ok"]);
  assert.deepEqual(bad.errors.map((e) => [e.line, e.kind]), [[2, "repeat"], [3, "repeat"]]);
});

test("[ First words ... ] goes back to the earlier line, with or without a count", () => {
  const r = k.parseLyrics("Om Namah Shivaya Om\nHara Hara Mahadeva\n[ om namah ... ]\n[ Hara Hara… ] (2)");
  assert.deepEqual(r.lines, [
    "Om Namah Shivaya Om", "Hara Hara Mahadeva", "Om Namah Shivaya Om", "Hara Hara Mahadeva", "Hara Hara Mahadeva",
  ]);
  const missing = k.parseLyrics("Om\n[ Shambho ... ]\n[ ... ]");
  assert.deepEqual(missing.errors.map((e) => [e.line, e.kind]), [[2, "back"], [3, "back"]]);
});

test("a line too long for the contract is caught before saving", () => {
  assert.equal(k.parseLyrics("x".repeat(301)).errors[0].kind, "long");
});

test("quick taps: the lead takes half the gap, your turn the other half", () => {
  const lines = k.buildLines(["a b", "c d"], [2, 10], [null, 10.05], 20);
  assert.deepEqual(lines, [
    { t: 2, end: 6, phase: "lead", text: "a b" },
    { t: 6, end: 10, phase: "you", text: "a b" },
    { t: 10, end: 15, phase: "lead", text: "c d" },
    { t: 15, end: 20, phase: "you", text: "c d" },
  ]);
});

test("held taps: your turn starts at the release and lasts as long as the lead", () => {
  const lines = k.buildLines(["a", "b"], [2, 12], [5, 14], 30);
  assert.deepEqual(lines[0], { t: 2, end: 5, phase: "lead", text: "a" });
  assert.deepEqual(lines[1], { t: 5, end: 8, phase: "you", text: "a" }, "same 3 s as the lead");
  assert.deepEqual(lines[3], { t: 14, end: 16, phase: "you", text: "b" });
});

test("your turn is squeezed into a short pause, and left out when there is hardly any", () => {
  const squeezed = k.buildLines(["a", "b"], [0, 6], [4, null], 12);
  assert.deepEqual(squeezed[1], { t: 4, end: 6, phase: "you", text: "a" });
  const none = k.buildLines(["a", "b"], [0, 5], [4.6, null], 12);
  assert.deepEqual(none.map((l) => l.phase), ["lead", "lead", "you"]);
});

test("a release past the next tap is ignored", () => {
  assert.equal(k.buildLines(["a", "b"], [0, 4], [9, null], 10)[0].end, 2);
});

test("the built lines suit the contract and the elders' player", () => {
  const sung = k.parseLyrics("राधे गोविंदा (2)\nगोपाला").lines;
  const song = { duration_s: 40, lines: k.buildLines(sung, [1.234, 9, 20], [4, null, null], 40) };
  const starts = song.lines.map((l) => l.t);
  assert.deepEqual(starts, [...starts].sort((a, b) => a - b), "in time order");
  assert.ok(starts[starts.length - 1] < song.duration_s);
  song.lines.forEach((l) => assert.ok(l.end >= l.t));
  assert.equal(song.lines[0].t, 1.23, "rounded to hundredths");
  const timed = player.timeLines(song);
  assert.equal(timed[player.lineAt(timed, 5)].phase, "you");
  // The lead line runs 1.23 to 4: two words, 1.385 s each.
  const f = player.fills(timed[0], 1.23 + 1.385 * 1.5);
  assert.equal(f[0], 1);
  assert.ok(Math.abs(f[1] - 0.5) < 1e-9, "fills evenly across the line");
});

test("what stops a save", () => {
  assert.equal(k.problem([], [], 10), "tap_err_lyrics");
  assert.equal(k.problem(["a", "b"], [1], 10), "tap_err_not_done");
  assert.equal(k.problem(["a"], [11], 10), "tap_err_audio");
  assert.equal(k.problem(["a"], [1], Infinity), "tap_err_audio");
  assert.equal(k.problem(Array(201).fill("a"), Array.from({ length: 201 }, (_, i) => i), 900), "tap_err_too_many");
  assert.equal(k.problem(["a"], [1], 10), "");
});

test("an existing song comes back as the lyrics and taps it was made from", () => {
  const sung = ["शिव", "शिव", "हर", "शिव"];
  const taps = [1, 5, 9, 13], releases = [3, null, 11, null];
  const lines = k.buildLines(sung, taps, releases, 20);
  const back = k.fromSong({ lines: lines });
  assert.equal(back.text, "शिव (2)\nहर\nशिव");
  assert.deepEqual(k.parseLyrics(back.text).lines, sung);
  assert.deepEqual(back.taps, taps);
  assert.deepEqual(k.buildLines(sung, back.taps, back.releases, 20), lines, "saving it again changes nothing");
});

test("changing the lyrics keeps the taps up to the first changed line", () => {
  assert.equal(k.keptTaps(["a", "b", "c"], ["a", "b", "x", "c"], [1, 2, 3]), 2);
  assert.equal(k.keptTaps(["a", "b"], ["a", "b", "c"], [1, 2]), 2);
  assert.equal(k.keptTaps([], ["a"], []), 0);
});
