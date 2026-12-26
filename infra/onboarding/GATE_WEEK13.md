# The Week 13 gate (2026-12-26)

> "a family member sets up an elder in under two minutes; large contact photos in every chat list"

The standard is `infra/ai/GATE_WEEK8.md`: PASS, PASS WITH A QUALIFIER or FAIL, with the evidence and the date. A green
test run is not evidence for a clause about people and phones.

## Verdict

| Clause | Verdict | Why |
|---|---|---|
| A family member sets up an elder in under two minutes | **NOT YET RUN** | No real person has done it. Headless Chrome cannot pass this: it types instantly, does not hesitate, has no camera and "scans" by opening a link. Run `REAL_RUN_CHECKLIST.md`. |
| Large contact photos in every chat list | **FAIL, 2026-12-26: the change has not merged** | It is not written. It is in M1's file (`elder_app.py`) and waits for M1's answer. In the machine run both phones' chat lists were **empty**: they are this phone's saved contacts and do not read `GET /people`. |

## The machine run (not a person)

2026-12-26. A stack built from `feat/m2-w13-family-screens-v2` (`845984e`) as compose project `w13`, from a git
worktree on the shared server: the real gateway, Postgres 16 (migrated to `f2a6c9d3e817`), the elder app, Caddy, and
the **AI stub** (nothing here uses AI). Reached from a laptop through an SSH tunnel, so the app's address was
`http://localhost:18080`. **Two separate headless Chrome profiles** (390 x 844, touch), "family" and "elder". Legacy
sign-in mode, as the app uses today. The photo was a **generated** 4.1 MB drawing with a GPS position and a rotation
tag, never a person. Repeat it with `gate_week13.mjs`. **None of this is on `main`**: #285-#288 are not merged.

### Time per step (machine)

| Step | Seconds |
|---|---|
| page open to the name screen | 1.1 |
| name | 0.3 |
| 4 MB photo chosen to preview (shrunk in the browser) | 0.6 |
| consent tick and "Use this photo" | 0.3 |
| language | 0.2 |
| circles | 0.3 |
| tap to QR shown (account made, photo uploaded) | 0.3 |
| elder: open the link, one tap, Home drawn (includes a fixed 1.5 s wait before the tap) | 4.8 |
| **throttled** (400 ms added, 400 kbit/s): double tap to QR, photo included | 2.1 |

These say the software does not spend the two minutes. They say nothing about how long a person takes.

### What was checked: 22 passed, 2 failed

| Check | Result |
|---|---|
| the elder lands on Home, signed in as the person set up, in Telugu | pass |
| Group chats shows exactly the two chosen circles, not the third | pass |
| **the elder's chat list shows the family member** | **FAIL** (needs the faces change) |
| **the family member's chat list shows the elder's face** | **FAIL** (needs the faces change) |
| `GET /people` itself returns each to the other, the elder with a photo link | pass |
| `/my-photo` shows the elder the photo the family member added | pass |
| the stored photo: 512 x 512 JPEG, upright, no GPS, no EXIF | pass |
| a GPS photo sent **straight** to the gateway (the browser's shrinking also drops EXIF, so that alone proves nothing about the server) is stored without it | pass |
| no file in the server's photo folder has any EXIF; the 4 MB file sent straight is a 413 | pass |
| a stranger: 404 for the photo without its key, for changing it, for a new code; not in their `/people` | pass |
| the QR a second time: refused in words, signs nobody in, 410 | pass |
| the sign-in code: not in the page, storage or address; in no gateway, Caddy or elder-app log line | pass |
| the QR on screen is, pixel for pixel, the code of `<elder app>/claim#claim=<code>` | pass |
| throttled connection, double tap: one request, one elder | pass |

Before and after: 28 containers on the server, the same list; no `w13` container, volume or image left.

## Found, to watch in the real run

- **A tour bubble covers the elder's first Home** ("double-tap the orange circle"). It is the app's own first-run tour,
  not part of this work, and it is the first thing a new elder sees after scanning.
- #279 (M1, open) adds a consent screen. Once it merges, a new elder has one more step before Home: run the timing again.
- In legacy sign-in mode the "moderator or admin" rule is only as strong as the secrecy of a moderator's id
  (`services/gateway/OPEN_QUESTIONS.md` 57). A gate pass would not change that.

## Not run

No real phone, no real camera, no real person, no mobile network, no HTTPS, not on staging. The Telugu and Hindi on
the new screens have not been read by a native speaker.
