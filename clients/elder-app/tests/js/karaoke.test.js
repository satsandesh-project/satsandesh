// The timing logic of the bhajan karaoke player (assets/karaoke.js), no DOM and no dependencies:
//   node --test tests/js/karaoke.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const k = require(path.join(__dirname, "..", "..", "assets", "karaoke.js"));

const session = { songs: [
  { song_id: "a", offset_s: 0, duration_s: 100 },
  { song_id: "b", offset_s: 105, duration_s: 40 },
] };

test("the session knows which song plays and how far into it", () => {
  assert.deepEqual(k.songAt(session, 0), { index: 0, songPos: 0 });
  assert.deepEqual(k.songAt(session, 99.5), { index: 0, songPos: 99.5 });
  assert.equal(k.songAt(session, 102), null, "the gap between songs plays nothing");
  assert.deepEqual(k.songAt(session, 110), { index: 1, songPos: 5 });
  assert.equal(k.songAt(session, 145), null, "after the last song");
});

const song = { duration_s: 30, lines: [
  { t: 1, end: 5, phase: "lead", text: "राधे गोविंदा राधे गोपाला" },
  { t: 5.3, end: 9, phase: "you", text: "राधे गोविंदा", words: [{ t: 5.3, e: 7 }, { t: 7, e: 9 }] },
  { t: 12, phase: "lead", text: "नटवर नंद" },
] };

test("words without their own times share the line evenly", () => {
  const timed = k.timeLines(song);
  assert.deepEqual(timed[0].wt, [[1, 2], [2, 3], [3, 4], [4, 5]]);
  assert.deepEqual(timed[1].wt, [[5.3, 7], [7, 9]], "given word times are used");
  const last = timed[2].wt;
  assert.equal(last[0][0], 12);
  assert.ok(Math.abs(last[1][1] - (30 - 0.4)) < 1e-9, "a line with no end runs to just before the song's end");
});

test("the current line is the last one that has started", () => {
  const timed = k.timeLines(song);
  assert.equal(k.lineAt(timed, 0.5), -1);
  assert.equal(k.lineAt(timed, 1), 0);
  assert.equal(k.lineAt(timed, 6), 1);
  assert.equal(k.lineAt(timed, 20), 2);
});

test("each word fills from 0 to 1 as it is sung, left to right", () => {
  const line = k.timeLines(song)[0];
  assert.deepEqual(k.fills(line, 0), [0, 0, 0, 0]);
  assert.deepEqual(k.fills(line, 2.5), [1, 0.5, 0, 0]);
  assert.deepEqual(k.fills(line, 9), [1, 1, 1, 1]);
});

test("the clock offset comes from the fastest round trip", () => {
  // local 1000 -> server says 5100 -> local 1200 (rtt 200): offset 4000
  // local 2000 -> server says 6020 -> local 2040 (rtt 40): offset 4000
  assert.equal(k.clockOffset([[1000, 5100, 1200], [2000, 6020, 2040]]), 4000);
  assert.equal(k.clockOffset([]), 0);
});
