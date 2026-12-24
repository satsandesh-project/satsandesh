# Week 12 gate: the speaker's translated cards, with real models

**Verdict: PASS WITH A QUALIFIER.**

- **Passes:** a speaker writes a card in a box, sees what each language will read, shows it, and
  listeners reading Telugu and Hindi see it in their own language about 18 to 22 s later (15 s of
  that is the stream's delay, by design), with a sound button on a tap. A card replaces the one
  before without a gap, comes down when taken down or after two minutes, survives the translation
  service being down (it falls back to the speaker's own words and says so), and a listener who
  joins late gets the card that is up. Translation and the voice were **real models**, not scripted
  ones.
- **The qualifier:** this was headless Chrome on a laptop against a test stack, not a phone and not
  a person. Nobody who reads Telugu or Hindi has judged the translations (one of them is plainly
  wrong, finding 2), a speaker has not used the box while speaking, and the sound was never heard,
  only seen to start. See "What still needs a person".
- **The run found a real defect** that none of the unit tests could (finding 1): listeners were left
  with an empty screen for about 15 to 19 s between two cards. It is fixed and this document
  records the run before and after.

## Where it ran, and on what

| Part | Where | What |
|---|---|---|
| Gateway, database, media server, Caddy | the shared server, compose project `cap12` (mine; started from `~/veerendra`, removed afterwards) | gateway from the `feat/m2-w12-captions-api` branch: `864a54e` for the first run, `4be1bfa` (the fix) for the runs after it |
| Translation (`mt`) and render | same project, **real** | IndicTrans2 indic to English and English to indic (200M distilled), Piper voices for Telugu and Hindi; weights copied read-only into my own volume |
| The stream | same project, **real** HLS | ffmpeg on the server published a 220 Hz tone through the real media server; the satsang went live through the real publish hook, and both listeners' pages played the stream (`currentTime > 1 s`) |
| The pages | this laptop, `reflex run` from the `feat/m2-w12-captions-screens` branch (`e1abcce` first run, `29533ad` after) | the speaker's box on `/satsang-queue`, the listen page for the listeners |
| The browsers | this laptop, headless Chrome, one process per person | a speaker, a Telugu listener, a Hindi listener, and a second Telugu listener who joins late |
| The link | an SSH tunnel to Caddy on the server | the laptop pages call the gateway at `localhost:18080` |

Not started, because cards do not use them: speech recognition and the moderation classifier
(cards have no classifier, W12-8). A mock AI service (`ai-services`) was up because Caddy waits for
it; **cards never called it**: the translations below are real model output (one is wrong in the
way a real model is wrong, finding 2), not the mock's `[hi] ...` placeholders.

Needed to run it, and not part of the product: the gateway's allowed origins had to include the
laptop page's address (`http://localhost:3010`), because the pages and the gateway were on different
origins; the first attempt failed with "No connection" for that reason. The gate override files
are those of the Week 11 gate (`docker-compose.gate.yml` and the `*-code` Dockerfiles, copied here
unchanged); this run also started `render`, which the Week 11 run did not, and used a private
Caddyfile with a CORS header on `/hls` as before.

## What was done

1. **Main run** (6 cards, speaker in Telugu, two listeners): English short, Telugu typed in the
   speaker's own language (no language chosen), Hindi typed with Hindi chosen, a Sanskrit verse
   marked "another language", a 136-character English card, and an English card taken down by the
   speaker. For each: when the speaker's list shows it ready, when each listener's page first shows
   it, when the sound button appears, what replaces the card before it.
2. **Render down**: I stopped the render container (mine), made an English card, showed it before it
   was ready, and watched both listeners for 80 s; then started render again and watched 150 s more.
3. **Late joiner**: a card was up; a third browser (Telugu) opened the page afterwards.
4. **Before and after** the fix in finding 1: the main run was done at `864a54e` and again at `4be1bfa`.
5. The two-minute expiry was watched once, on the pre-fix run (below).

The driver, the seed script, the report script and the raw results of every run are in
`infra/satsang/gate12/` (no token and no stream key in any of them).

## Results (raw, seconds after the speaker clicked "Show to listeners")

After the fix (gateway `4be1bfa`, pages `29533ad`; both listeners heard the real stream before the
first card). "text" is when the card first showed on that listener's page; "sound" is when the
"hear it" button appeared (before it, the page says the sound is getting ready).

| Card | Ready for the speaker | Telugu listener: text / sound | Hindi listener: text / sound |
|---|---|---|---|
| c1 English, short | 6.5 s | 20.8 / 23.8 | 19.6 / 21.4 |
| c2 Telugu typed (speaker's own) | 3.8 s | 17.6 / no sound (own words) | 18.2 / 21.3 |
| c3 Hindi typed | 3.2 s | 20.0 / 21.9 | 17.6 / no sound (own words) |
| c4 Sanskrit, as typed | 0.2 s | 17.7 / none, with the note "these are the speaker's own words" | 19.5 / none, same note |
| c5 English, 136 characters | 6.3 s | 20.1 / 20.7 | 18.3 / 19.5 |
| c6 English | 5.8 s | 17.7 / 18.9 | 20.1 / 22.5 |

Reading: **17.6 to 22.5 s** from the click to the words on a listener's page. Fifteen seconds is
the stream's delay (W12-6); the rest, 2.6 to 7.5 s, is the page's 4 s poll plus its 1 s tick and
a second of jitter. Preparing a card (pivot to English, one render per language) took 0.2 s for a
card needing no translation, 3.2 to 3.8 s for a short one, 6.3 to 6.5 s for the long one. These are
one run each; they are not a measurement of spread.

**Replacement:** in the after-fix run no listener's screen was ever empty between two cards: the old
card stayed until the new one appeared (c2 to c6, both listeners).

**Take-down (c6):** the card left the Telugu listener's screen 20.0 s, and the Hindi listener's
17.6 s, after the speaker clicked "Take it down" (15 s hold, then at most one poll).

**Sound on a tap** (Telugu listener, c5): the page's state went `ready` to `playing` on the click.
That is the page's own state; **I did not hear it**, headless Chrome cannot tell me it was audible,
and it played over a tone stream, not a voice.

**Expiry** (pre-fix run, c5): the card left the Telugu page 99.5 s, and the Hindi page 102.6 s, after
the watch began. The watch began roughly 20 s after the card had appeared (the driver waited out the
show interval and tapped the sound first), so the card was up for roughly 120 s, which fits the 120 s
lifetime. That "roughly" is my arithmetic from the driver's sequence, not a timestamp.

**Render down:** render stopped at 05:47:49 UTC, started again at 05:49:19 UTC. The speaker's box,
8 s after making the card, said "being translated", with both languages "still being translated".
Both listeners got the card in the speaker's own English at 17.7 s (Hindi) and 21.9 s (Telugu) with
"translating..." in their language, and, at 38.9 s (Hindi) and 42.0 s (Telugu), a plain line saying
the translation is not ready and these are the speaker's own words. At 80 s the speaker's box said
both languages "could not be translated, so listeners get your own words". **After render came back
the card was never translated** (150 s watched); it ran out its lifetime in the speaker's own words.

**Late joiner:** the page took 11.4 s to load and reach the "Listen" tap (a development build of the
page; not a number for a phone). The card was on the page 1.8 s after the stream started playing,
with 97 s of its 120 left.

**Before the fix** (gateway `864a54e`, pages `e1abcce`, same scenario): the old card left both
listeners' screens 1.8 to 5.5 s after the speaker clicked Show, and the new one appeared 17.6 to
22.0 s after: **an empty screen of 14.1 to 18.9 s between cards** (c2 to c5, both listeners).
The take-down left the screen 2.5 s (Hindi) and 6.2 s (Telugu) after the click: well ahead of the
stream the card was about.

**Checks:** 0 error lines in the gateway log over all runs; 0 page errors from the speaker's page;
the listeners' pages logged one React development warning about `componentWillMount`, which comes from
the page library in development mode and was there before this work; the real cards ended as 19
cleared and 1 shown (the late-joiner card, taken down by the satsang's end at teardown).

## Findings

1. **The take-down and the replacement were not held back by the stream's delay.** Found by this
   run; no unit test could have, because my own test said "a clear takes it down at once". The show
   waited 15 s so listeners would see the card when they hear the words; the old card did not wait,
   so for about 15 to 19 s listeners saw nothing, and a card the speaker took down vanished while
   they were still hearing about it. **Fixed** in the gateway (`ee7da1d`; a replaced card stays up
   until the new one is visible, a cleared card until its take-down reaches the stream and never past
   its lifetime, a draft never shown is still thrown away at once; the poll's ETag now includes the
   card's status so a take-down is re-read), in the mock (`4be1bfa`, `6bcd6ce`), and in the page
   (it asks at once when a card runs out, once per card, instead of waiting for its next turn).
   Ten tests were red for the right reasons first and four deliberate breaks are each caught
   (details in the API and screens PRs).
2. **A scripture translation came out wrong, and the listener has no way to know.** The Hindi card
   "karm karo, phal ki chinta mat karo" (do your duty, do not worry about the fruit of action)
   reached the Telugu listener as "work, do not worry about fruits" (`పండ్ల`, the fruit you eat);
   the English the translation was made from was "Today's verse: Do the deed, do not worry about the
   fruit". The **speaker** saw that English line in the box and could have caught it; the listener
   sees only the Telugu. The same pivot also printed stray combining marks in "Bhagavad-gi ̄ ta ̄" for
   a Telugu card. This is what W12-8 expected of a 200M translation model on scripture: it is why the
   speaker's box shows the English, and why a verse should be sent as typed (Sanskrit, c4) rather
   than translated. It needs a Telugu and a Hindi reader's judgement, which I cannot give.
3. **A card made while render is down is never translated afterwards.** After render came back, the
   card stayed in the speaker's own words until it expired. The speaker has to make it again.
   That is the fallback working as designed (W12-3), not a recovery; whether it should retry is a
   decision for you (OPEN_QUESTIONS, "Week 12 gate").
4. **Listeners wait 17.6 to 22.5 s for a card.** 15 s of it is the design (W12-6, predicted, never
   measured on a phone). The rest could be shortened by polling faster, at the price of more reads;
   not changed.
5. **Cards in the speaker's own language and as-typed cards have no sound**, by design (nothing is
   rendered for them). A Telugu listener of a Telugu card sees the words and no button.
6. **The sound has not been heard.** The page's state says `playing` after the tap; no ear has
   confirmed it, and nobody has heard it over a real stream with a real speaker's voice (the stream
   in this run was a tone).
7. **My driver misread the first run.** It counted an empty live region as a card, which made the
   take-down look broken until I read the raw observations; the first result file is kept as
   `results_w12_main_attempt1_observer_bug.json` out of the repository and not used. The numbers
   above are from the corrected driver.

## What still needs a person

- **A phone.** Safari on an iPhone and Chrome on an Android phone: that the sound starts on the tap,
  that 40 px type is readable, that the card does not push the ask button out of reach, on the
  campus network.
- **A Telugu reader and a Hindi reader** to judge the translations and the words around the card
  (every Telugu and Hindi sentence on these screens is unread by a native reader), and the verse in
  finding 2 in particular.
- **A speaker using the box while speaking.** Is writing, previewing and showing a card quick enough
  mid-discourse? The box was driven by a script.
- **The sound over a real voice**, tapped while the speaker is talking.
- **Many listeners, beyond the cards.** The card poll at 60 listeners was measured afterwards (`LOAD_WEEK12.md`: 14 requests a
  second, median 14 ms, no errors). Still open: the same with chat, WebSockets, voice uploads and the AI pipeline on
  one gateway, and a bhajan room.
- **The admin page's box.** `/satsang-admin` carries the same box and its tests pass, but I drove only
  `/satsang-queue` in the browser.
- **A moderator.** Moderators cannot make cards (W12-1); that is untested in a browser.

## Teardown

Compose project `cap12` was removed with `down -v` (containers, network and volumes), my ffmpeg
publisher was stopped by its process id, the test identities and the environment file were deleted
from the server. Containers on the host before: 28; after: 28; the two lists are identical, and
nothing named `cap12` is left. The laptop's tunnel, pages and Chrome processes were stopped by
their process ids. The images built for this (`cap12-*`) are still on the server.

## To run it again

On the server, from `~/veerendra` (a worktree of the gateway branch): the compose files named in
`docker-compose.gate.yml`, `-p <your own project name>`, `up -d --no-build postgres gateway mt render
satsang caddy`, with `ALLOWED_ORIGINS` including the pages' origin and the weights volume seeded
(`HF_HUB_OFFLINE`). Then `seed_w12.py` inside the gateway container, publish with ffmpeg to the ingest
address it returns, tunnel Caddy to the laptop, `reflex run` from `clients/elder-app` with
`GATEWAY_PUBLIC_URL=http://localhost:18080`, and `node infra/satsang/gate12/drive_w12.mjs main`
(or `renderdown`, `late`) with a `people12.json` of the seeded ids and test tokens beside it.
