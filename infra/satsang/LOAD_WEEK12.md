# Load, Week 12: 60 listeners polling a card, and what else one gateway can take

**Result:** the speaker's cards are not a load problem at 60 listeners: 60 people polling about every 4 s is
**14 requests a second, median 14 ms, 99th percentile 30 ms, no errors**, about 13% of what one gateway process
serves. A wider read (other endpoints, message writes, up to 60 at once) showed **no stall and no error**
anywhere; latency rises smoothly because one process queues, as it should. This is **one slice of the proposal's
load test, not the whole of it** (below).

## What was run, and where

| | |
|---|---|
| Where | a throwaway stack of mine on the shared server (compose project `cap12`, removed afterwards: 28 containers on the host before and after, identical lists) |
| What was under test | the gateway (`4be1bfa`, **one uvicorn process**) and its Postgres 16. No Caddy, no TLS, no AI service, no WebSocket |
| Data | 60 listeners, a speaker, a moderator, one live satsang with one card up; a nearly empty database (30 tables) |
| The generator | `gate12/load/load.py`, standard library only, in a `python:3.11-slim` container on the same Docker network, so **no network latency**; each client has its own token and sends the last ETag back |
| Modes | `AUTH_MODE=legacy` (a UUID is the token) and `AUTH_MODE=jwt`; the card poll cost the same in both |

Raw output, scripts and seed are in `gate12/load/`; no token or key is in any of them.

## The card poll (`GET /sessions/{id}/captions/current`), as fast as it will go

| Clients | Requests a second | Median | 95th | Max | Errors |
|---|---|---|---|---|---|
| 1 | 81 | 12 ms | 14 ms | 52 ms | 0 |
| 8 | 106 | 73 ms | 100 ms | 191 ms | 0 |
| 16 | 115 | 138 ms | 181 ms | 264 ms | 0 |
| 32 | 108 | 292 ms | 376 ms | 489 ms | 0 |
| 60 | 100 | 590 ms | 706 ms | 921 ms | 0 |

(legacy sign-in; signed tokens: 81, 104, 113, 106, 99 a second: the same). Throughput stops rising near 100 to 115 a
second (one process, about 9 ms of work per poll), and past that each extra client only waits longer.

## The realistic case: 60 listeners, one poll about every 4 s (plus or minus a second), for 60 s

| Sign-in | Requests | A second | Median | 95th | 99th | Max | Errors | Answers |
|---|---|---|---|---|---|---|---|---|
| legacy | 901 | 13.9 | 14.3 ms | 23.0 ms | 29.7 ms | 96 ms | 0 | 60 new, 841 "unchanged" (304) |
| jwt | 899 | 13.9 | 14.5 ms | 23.4 ms | 36.6 ms | 127 ms | 0 | 60 new, 839 "unchanged" |

So 60 listeners use about 13% of one gateway's poll capacity; the card poll alone would carry about 400 listeners.
**That is not a promise for 400**: chat, uploads and the AI pipeline share the same process.

## Other reads and message writes, closed loop (signed tokens)

| What | 8 clients | 16 | 32 | 60 |
|---|---|---|---|---|
| `GET /me` | 220 a second, median 36 ms | 223, 70 ms | 227, 137 ms | 228, 257 ms |
| `GET /circles` | 173, 44 ms | 183, 84 ms | 169, 187 ms | 158, 369 ms |
| `GET /sessions` | 130, 59 ms | 138, 113 ms | 127, 249 ms | 120, 491 ms |
| `POST /messages` (text, to one person) | 45, 175 ms | 47, 333 ms | 44, 717 ms | 45 (59 writers), 1.3 s |

Zero errors in every cell. A message write costs about 22 ms of work. **Realistic writes: 59 people each sending a
message about every 10 s for 60 s: 5.0 a second, median 28 ms, 95th 64 ms, 99th 138 ms, max 221 ms, 0 errors.**
After all of it, the gateway's log and Postgres's log each held zero error, timeout or terminated-session lines.

## What this does NOT show

- **The proposal's load test** (300 registered, 60 concurrent, **one full bhajan room**): not run. This is the
  gateway's HTTP side only.
- **WebSockets** (the chat's live connections hold a database session and live in one process's memory), **voice
  uploads** (and Week 14's ffmpeg), **the AI pipeline**, a database with real history, Caddy and TLS, and real
  phones on 3G. Any of them could be where it gives way.
- **An earlier measurement says otherwise and I could not reproduce it.** In Week 11 I recorded that the gateway
  "stalls above about 15 concurrent plain reads" on the gate stack (real AI pipeline on, a live satsang, Postgres
  logging idle-in-transaction terminations). Here, on the endpoints above, 16, 32 and 60 concurrent clients did not.
  I do not know why they differ; do not treat the stall as closed.
- **More than one gateway process.** Throughput is one process's, and the WebSocket manager keeps connections in
  that process's memory, so simply starting more workers would break live delivery. A bigger load needs a design,
  not a flag.
- **The card poll is dearer than it needs to be.** It does about 9 ms of work against 4 ms for `/me`
  (a user lookup, the card, its renderings); trimming it would buy headroom. Not done: nothing measured needs it.
