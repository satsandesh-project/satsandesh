# The Week 14 gate (2026-12-28)

> "Festival and event calendar": festival reminders arrive as spoken audio, in each user's language; a month view
> in large type

The standard is `infra/ai/GATE_WEEK8.md`: PASS, PASS WITH A QUALIFIER or FAIL, with the evidence and the date. A green
test run is not evidence for a claim about people and phones.

## Verdict

| Claim | Verdict | Why |
|---|---|---|
| Festival reminders arrive as spoken audio | **NOT YET RUN** | No reminder has reached a real phone and no person has heard one. What the machine saw: the notification carries **words**, and the voice plays only after the person taps the notification **and then** the play button (a service worker cannot play sound). Whether an elder does both is the question for `REAL_RUN_CHECKLIST.md`. |
| In each user's language | **NOT YET RUN** | Telugu and Hindi words and voices were made by the real models, but no native listener has judged them. **English has text only**: no voice is made for it. |
| The month view in large type | **NOT YET RUN by a person**; the machine found one problem | Checked by the machine run only (headless Chrome, 390 px wide, Telugu and Hindi, the account's text size at 200%): no sideways scroll, day cells 50 x 52 px. **On the first screen the app's floating voice button covers the 27th and 28th** (the 28th was today, with an event). Nothing is covered at 100%. The pictures were looked over by the AI assistant that wrote the pages, not by a person. |

## The machine run (not a person)

2026-12-28. Compose project `w14`, from a git worktree on the shared server: the real gateway, Postgres 16 (migrated
to `e3b7c5a90d14`), Caddy, and the **real `render` service** (IndicTrans2 en-indic 200M and Piper voices
`te_IN-maya`, `hi_IN-rohan`) from the Week 12 gate's image with this branch's code over it, offline, with a read-only
copy of staging's weights. A reminder starts from the admin's English sentence, so no speech recognition or moderation
is involved. The elder app ran on a laptop and reached the stack through an SSH tunnel (`http://localhost:3010`).
**Four headless Chrome profiles** (390 x 844): Telugu, Hindi and English elders, and an admin, all made up. Push went
through **Google's real push service**. Files: `gate14/`. **None of this is on `main`.**

Two sessions. The first ran `feat/m2-w14-events-screens` (`73ab23e`) and found the speech-down fault. The second ran
this branch with the fix (`f131ca8`): the screen path, circle, cancel, edit, gateway stopped and killed mid-send were
all run again. The table below is the result on the fixed code; the month view was checked in the first session, and
its pages have not changed since.

### Times and memory (machine)

| Measure | Result |
|---|---|
| "Save and check" to both voices playable on the admin's screen (6 runs, one short sentence, model loaded) | 5.0 to 5.5 s |
| length of that reminder, Telugu / Hindi | about 6.6 s / 5.2 s |
| `render` from start to ready, weights on disk | 7.3 s |
| reminder due to notification in the browser | 2.8 to 4.7 s |
| peak memory: `render` / gateway / Postgres / Caddy (from each process tree, over 6 minutes) | 1524 / 148 / 133 / 45 MiB |

### What was checked

| Check | Result |
|---|---|
| the admin types an event on the screen; "Publish" stays off until both recordings have played to the end | pass |
| each intended reader's service worker receives the push | pass: in the last session every intended reader got each of 5 sends. Two earlier sends showed nothing in a browser (below) |
| the worker's own click handler asks to open `/calendar/<id>` | pass (all three) |
| nothing plays before a tap; **one** tap plays that person's language (`currentTime` 0.4 to 1.6 s; the bytes are the recording the admin heard) | pass (Telugu, Hindi) |
| the English reader gets the words, no play button, no sound | pass |
| a circle event reaches its members only; for the other reader it is not in the list and its address is a 404 | pass |
| a cancelled event reaches nobody | pass |
| an edited event goes back to draft, sends nothing at its time, and sends once when published again | pass |
| gateway stopped over the due time, started the same day: sent once, and not again after another restart | pass |
| started "the next day" (the event's and job's times moved in the test database): nothing sent, shown as missed, logged | pass |
| gateway killed after 1 of 3 pushes and started again: each person exactly once | pass; the other two waited **290 s** |
| speech service down: nothing published or sent | pass |
| speech service down: the admin sees it | **FAIL at `73ab23e`**; pass with the fix on this branch |
| the admin can choose a circle on the screen | **FAIL** |
| month view at 200%: no sideways scroll, day cells at least 44 px (100% was measured earlier, against the mock) | pass |
| at 200%, no day cell is covered on the first screen | **FAIL** |

**How the machine "tapped" and counted.** Headless Chrome cannot tap a system notification. Each service worker was
held attached with `showNotification` wrapped, so every call was recorded, and the worker's own `notificationclick`
handler was run on the notification as it was shown, with `clients.openWindow` replaced to record the address; that
page was then opened. To interrupt a send that takes under a second, a temporary trigger in the test database held
each "delivered" mark for 6 s.

## Found

1. **The circle list is empty behind Caddy** (open, needs a decision). `/calendar-admin` asks `GET /admin/circles`, and
   Caddy deliberately routes no `/admin*` (`docker-compose.console.yml`), so the only choice offered is "Everyone".
   Circle events work when made through the API. `/satsang-admin` asks `/admin/users` for its speaker list and is cut
   off the same way.
2. **With the speech service down, the admin page said "still being made" for ever** (fixed on this branch). The
   render job gives up after 5 attempts, about 75 s of waiting, and nothing said so. The gateway now reports
   `tts_skipped`, and the page offers "publish without these recordings". **There is no retry button**: after an outage
   the admin changes the sentence, which makes the voices again.
3. **Two earlier sends showed nothing in a browser, and it cannot be said which side lost them.** The first send of the
   day (none of the three, looked at 20, 46 and 108 s after due) and a later one (the English browser only). Both were
   read from the browser's notification list, and entries were then seen to vanish from that list within about 15 s of
   arriving, so the push may have arrived and been dropped. The gateway logged no push failure. The first send's
   conditions were repeated (new subscriptions, five minutes idle, nobody attached) and all three browsers had it.
4. **The floating voice button covers day cells at 200%** (`voice_command.js`, Sainathan's).
5. A restart in the middle of a send delays the rest by the job lease, up to 5 minutes. Nobody is told twice.
6. For the readers: the title was typed "గీతా జయంతి" and the translation spelled it "గీత జయంతి". The place is one
   string for every language, so it shows in English on the Telugu and Hindi pages.
7. **Before this is deployed:** my standing stack on the server runs no `render` service, so a reminder there would
   have no voice.

## Not run

No real phone, no locked screen, no real person, no native reader, no HTTPS (so the root certificate was never
installed on a phone), no mobile network, not on staging.

## Repeat it

Start the stack with the command at the top of `gate14/docker-compose.gate.yml` and the elder app with
`GATEWAY_PUBLIC_URL` set to it. Set `GATE_DIR` (outside the repo: it will hold sign-ins) and `GATE_HOST`, keep
`node gate14/launch.mjs` running, then `s0_setup`, `s1_publish`, `s1_tap`, `s3` to `s7`. `memory.sh` runs on the server.
`s2_watch` sends one more reminder with all three browsers watched.
