# Prompt Journal — Kshitiz (M1, elder client)

Per `docs/CONVENTIONS.md`'s rule ("a prompt journal entry added under
`docs/journal/<your-name>.md` for anything notable") — this file didn't
exist yet; starting it here rather than adding to `docs/prompt-journal.md`,
which is Veerendra's own file (`# Prompt Journal — Student 2 (Platform &
backbone)`), not a shared one.

## Week 5 — accessibility pass, and a real review that caught two real bugs

**What shipped (PR #45):** two Month-1 server-side features that were
never reachable from the client — quiet hours (`GET`/`PATCH
/me/settings`, blocked on Veerendra building that endpoint; the client
side is written against the contract shape and fails soft until it
exists) and tap-and-hold-to-hear audio labels on five buttons (Back,
Send, the Satsang tab, +Add someone, quiet-hours Save), backed by the
existing `GET /audio-labels/{label}` endpoint from Week 4. Undo was
already fully wired — nothing to add there.

**Veerendra reviewed it and requested changes — for real reasons, not
nitpicks.** Two confirmed bugs:

1. **Double-fire.** The original wiring kept each button's existing
   `on_click` alongside new `on_mouse_down`/`on_mouse_up` handlers for the
   hold-to-preview gesture. Didn't think this through carefully enough at
   the time: a mouseup on the same element the mousedown started on
   *always* fires a click in the browser, no matter how long the press
   lasted. So holding "Send" long enough to hear it say "Send" also
   actually sent the message — the exact opposite of what a preview
   affordance is supposed to guarantee. Confirmed the mechanism myself
   before fixing it, not just taken on the review's word.

   Fixed by removing every `on_click` on these five buttons and routing
   the real action through `on_mouse_up` only, gated on a JS check
   (`AUDIO_LABEL_HOLD_RELEASE_JS`) that reports "short" (timer never
   fired — safe to run the real action) or "held" (the preview already
   played — suppress it). Added a real regression test for this
   (`tests/test_state.py`) — 14 tests, all passing, covering both branches
   for all five buttons plus the settings-load parsing.

2. **Telugu silently gets English audio.** The gateway's audio-label
   catalog only ever had `en`/`hi` entries; the client only offers
   `en`/`te`. So a Telugu-preference elder holding a button would always
   get the English clip with no error, no indication. Checked
   `services/gateway/app/audio_labels.py` before agreeing this was
   real: today it's a placeholder sine-tone stub either way (not real
   speech yet, per that file's own Week-4-phase docstring), so it's
   currently inaudible as a difference — but it's a genuine, latent
   correctness gap that would silently break the moment real TTS lands.
   Added `te` entries for all five labels (`services/gateway/`, flagged
   to Veerendra as touching his lane since this repo's ownership of that
   path is still the CODEOWNERS `*` fallback, not solely mine).

Four smaller things the review also caught, all fixed: no tests existed
for the new feature (added, see above); the same three-line
`on_mouse_down`/`up`/`leave` block was hand-copied across all five
buttons (collapsed into one `hold_to_hear()` helper); the audio blob's
object URL was never released (`URL.revokeObjectURL` now runs on
playback end or failure); and this journal entry itself, which the
team's own convention already asked for and I hadn't done yet.

**A CI gap noticed along the way, not fixed here.** Running the new
`tests/test_state.py` showed root `pyproject.toml`'s `testpaths =
["tests"]` means plain `pytest` from the repo root won't discover
`clients/elder-app/tests/` at all — same class of blind spot Veerendra's
PR #51 just found and fixed for `services/gateway/`'s 206 tests. Left
this one for a follow-up rather than expanding this PR's scope further;
noting it here so it isn't lost.

**Process note, since it's directly relevant to this same PR:** the
Reflex client-side tooling on my own Windows machine hits a genuine
upstream bug in `@react-router/dev` (`restartWithMergedOptions` crash,
reproduced on a clean venv, persists after upgrading reflex) that stops
`reflex run` from ever serving locally here. Verified this PR's changes
by instantiating every touched component directly in Python instead
(catches render/prop errors, not visual/interaction bugs) — which is
exactly why a real human review caught what that verification couldn't:
the double-fire bug is an interaction bug, invisible to a component
render check. Worth remembering next time I'm tempted to treat "it
compiles" as "it works."

## Week 6 — voice capture: record, upload, send

**What shipped:** the mic button already recorded and previewed locally
since Month 1 (per this file's own module docstring: "It does not send
anywhere: there is no backend endpoint for voice notes yet"). Week 6
closes that gap for real — upload to the actual `POST /media`
(`services/gateway/app/media.py`, merged this week via #61/#63, not a
mock) and send as a genuine `kind: "voice"` message over the same WS
path text messages already use.

**Design choices, and why:**

- **Moved the mic button and recording banner from the Home screen into
  the chat screen.** They floated on Home with no send target before —
  which is exactly why sending was never wired up; there was nothing to
  send *to*. Now they live where `current_contact_id`/`current_circle_id`
  actually gives a real destination.
- **Reused `sendMessageFrame` rather than building a parallel voice-send
  path.** Its signature changed from a bare `text` argument to a
  `payload` object (`{kind, text}` for text, `{kind, media_ref}` for
  voice) — one function, one pending/ack/status/resend machinery for
  both kinds, instead of two codepaths that could drift.
- **"Upload with progress" is stage progress (recording → uploading →
  sent/failed), not a byte-percentage bar.** Checked PR #63's own
  numbers first: ~100KB for a 30-second note. A progress bar for a
  sub-second upload wouldn't show anything meaningful; clear stage
  feedback is what actually matters at this size. Documented as a
  deliberate scope call, not a shortcut I'm hiding.
- **Retry: one silent retry, then a manual "tap to retry" that keeps the
  recording.** Mirrors `app/auth.py`'s own retry-once-then-surface
  pattern server-side. The recording survives a failed upload — losing
  the whole note to one dropped request would be a real elder-hostile
  failure mode on the networks this app targets.
- **Voice playback in the thread is a plain `<audio>` element, nothing
  more.** Speed control, autoplay, "original always one tap away" are
  explicitly Week 7's job ("Receiver experience"), not this week's
  ("Voice capture" — sending, not receiving nicely).

**Verification:** every touched component instantiated directly in a
throwaway venv (same limitation as Week 5 — `reflex run` still doesn't
serve locally here), plus 9 tests in `tests/test_state.py` (4 carried
over from Week 5, 5 new): the upload/send state transitions
(uploading → ok clears the recording; uploading → failure keeps it for
retry; discard resets both fields). The upload and retry logic itself
lives in JS (`UPLOAD_AND_SEND_VOICE_JS_TEMPLATE`) and isn't practical to
unit test headless, same reasoning as Week 5's click-guard — this is the
Python-side coverage that's actually possible without a browser.

**Caught my own mistake before it shipped:** first draft of the
structural on_click regression test (from Week 5) started failing after
this change — not because of a real regression, but because it checked
for *any* `on_mouse_down`, which now also matched the mic button's own
`on_mouse_down=start_recording` (correctly has no `on_click` — it's a
press-and-hold record control, not a tap action). Fixed by checking for
the specific `start_audio_label_hold` handler instead of any
`on_mouse_down` at all, so the test means what it says again.

## Week 7 — language and TTS preferences; a real gap flagged before coding

**Stopped before building the whole task.** Week 7's "text and audio
together" needs translated renderings — a message shown in the
receiver's own language, with audio. Checked first: `contracts/chat/`
has no shape for this at all, and the client never talks to
`services/ai/` directly, only the gateway — so there was nothing
concrete, real or mock, to build that part against. M2's own Week 7 task
is exactly what would define how renderings reach the client, and it
doesn't exist yet either. Asked rather than either inventing a
contract shape solo or building UI with no data behind it — user chose:
build the genuinely independent parts now, leave the rendering-dependent
part as a tracked gap rather than guessing at someone else's contract.

**What shipped instead:** the two parts of Week 7 that never needed the
renderings gap at all — a content-language picker (en/hi/te, the
language incoming voice notes should be translated into) at onboarding
and in settings, and a TTS on/off toggle. Both fold into the same
settings card and `/me/settings` PATCH Week 5 already built (still
pending M2's real endpoint — same "fails soft" note as before, one more
field on an already-waiting request).

**A naming decision worth recording:** `preferred_language_input` is
deliberately a *different* field from `State.language` (this app's own
UI chrome toggle, en/te only, unchanged since Month 1). Conflating them
would mean a Telugu-reading elder couldn't ask for English audio, or
vice versa — the two are genuinely different questions ("what language
do you read this app in" vs "what language do you want incoming voice
notes translated into"), and LanguageCode's three values (en/hi/te)
don't even match the UI chrome's two. Defaults `preferred_language_input`
to whatever UI language is active at join time, as a sensible starting
point, without ever forcing the two to stay in sync afterward.

**Renamed `quiet_hours_card` → `settings_card`, `save_quiet_hours` →
`save_settings`.** Week 7 extends the same card and the same PATCH
call with two more fields — a card called "quiet hours" holding a
language picker would be actively misleading, more so than the small
churn of renaming its handful of call sites (fixed in the same commit,
including a stale `she` pronoun for Veerendra a Week-5-era comment had
never caught).

**Verification:** same approach as Weeks 5–6 — every touched component
instantiated in a throwaway venv (`reflex run` still doesn't serve
locally here), plus 6 new tests in `tests/test_state.py` (15 total):
parsing the two new fields from a settings response, leaving them alone
when the server hasn't sent them yet (must not silently reset a
join-time choice), the two setters clearing the saved flag, and
`join_circle` actually including the settings-save call so the picked
language persists past the onboarding screen.

## 2026-10-03 — Weeks 5/6 audit against the dependency map: touch screens and upload progress

Re-read M1's Week 5 and Week 6 deliverables in the Month 2-3 dependency map
against the code, rather than against the PRs that built them. Two real gaps,
both invisible on a laptop:

**Hold-to-record and hold-to-hear were mouse-only.** The mic button and the five
buttons that read their label aloud used `on_mouse_down`/`up`/`leave`. A phone or
tablet fires `mousedown` only after a tap is released, so on a touch screen the mic
recorded for zero seconds and no hold was ever seen -- on exactly the devices the
elders use. Reflex 0.9.9 has no touch or pointer triggers (checked the installed
package), so `TOUCH_HOLD_SHIM_JS` translates touchstart/touchend into the mouse
events those buttons already handle, keyed on a `data-sat-hold` attribute
("press" for the mic, which owns the whole gesture; "label" for the others, which
keep the browser's normal tap/click). CSS stops text selection and the long-press
menu from cancelling the hold.

**Voice upload had no progress display** (the Week 6 line says "upload with
progress and retry"). It now uses `XMLHttpRequest` (fetch cannot report upload
progress) and a progress bar written straight to the DOM, and makes three
attempts (1s, 2s pauses) instead of two.

**Verification:** on my own demo stack (port 18300, not the shared 8095) with the
browser pane at 375x812, synthetic touch events: a 100 ms tap on a label button
fetched nothing, a 700 ms hold fetched `/audio-labels/circle`, and the guard flag
and timer were clear afterwards; a 1.6 s touch hold on the mic recorded a 21 KB
clip; the upload bar went 0% -> 100% with `role=progressbar`; with the first two
upload attempts forced to fail, the third succeeded and the message sent. 3 new
tests in `tests/test_state.py` (18 total) pass in the app's own container.

**Not verified:** a real finger on a real phone, and the real microphone -- the
demo is plain HTTP, where `getUserMedia` is blocked, so recording was tested with
a stubbed audio stream. Synthetic touch events are not the same as a physical
touch; the first real-device check is still owed.

## 2026-10-03 — Week 7 part 2: the receiver experience

The dependency map's Week 7 M1 line: text and audio together, original always one
tap away, 0.8-1.2x speed control, opt-in autoplay, language pick that holds, per-user
TTS on/off. Part 1 (#68) did the pickers; this is the screen itself. It builds
against `MessageOut.renderings` / `transcript` (#83, #86), which the gateway will
fill from #87/#88.

**What a message shows.** If it carries a rendering in the receiver's content
language: that text, plus its audio when speech is on, plus a button to flip to the
original (the voice note itself and its transcript). If not (same language, or none
made): the original, as before. A degraded rendering says so ("No audio for this
message", "Approximate translation") instead of looking broken. With speech off the
audio and its note disappear and the text stays -- the useful mode for an elder who
finds audio hard to follow.

**Playback was broken against the real gateway, independent of any of this.** The
old `<audio src=GATEWAY/media/id>` cannot send the `Authorization` header that `GET
/media/{id}` has always required, so every received voice note would have been
refused. Audio is now fetched with the token and played from a blob URL (cached per
media id; a failed load shows a tap-to-retry line).

**Speed and autoplay.** 0.8x / 1x / 1.2x buttons (44 px targets), remembered on the
device. Autoplay is opt-in (off by default) from the settings card, and starts only
the newest voice message from someone else. `renderCurrentThread` rebuilds the whole
thread on every update, which used to cut off a playing note; the playing note now
resumes where it was.

**"Holds".** The gateway's `/me/settings` still doesn't exist, so the preferences
(content language, speech on/off, autoplay) are also kept in localStorage; they
survive a reload on this device. Server values still win once the endpoint exists.

**Verification:** on my demo stack (port 18300) at 375x812 against the real gateway:
my own two voice notes played from blob URLs with real durations; speed 1.2x applied
to every player and was saved; injected incoming messages (the gateway doesn't emit
renderings yet) showed the translated view, the original + transcript view, the
no-rendering fallback, the "approximate" and "no audio" notes, and speech-off; autoplay
started the marked message at 1.2x and kept playing across a re-render (0.44 s -> 0.87
s on a new element); a bogus media id showed the retry line; language + autoplay held
across a reload. 5 new tests in `tests/test_state.py` (20 total) pass in the app's
container.

**Not verified:** a real translated message end to end (needs #87/#88 deployed; I
used injected messages), a real phone, and the Telugu strings -- I wrote them and they
need a native reader's eye before the pilot. Blob URLs live for the page's lifetime;
fine for a session of voice notes, worth a revoke-on-leave later.

## 2026-10-04 — Settings that hold, a timezone, and honest status labels

Veerendra's review of #96 (`/me/settings`) and #91 turned up three client gaps. All were
mine, none were visible until the gateway side existed.

**Save on change.** The content language and speech on/off reached the gateway only when the
Save button was pressed. That was harmless while the endpoint did not exist (localStorage held
the choice). Now the gateway's value wins on load, so an elder who picked Hindi and did not
press Save would have been put back to Telugu on the next visit -- and the pipeline renders
into the stored language, so no Hindi rendering either. Picking either now saves it
immediately. Language, speech and timezone only: a half-typed quiet-hours time must never be
saved by a tap on a language button. A failed save is silent; the choice is already applied
and kept locally, and Save still works.

**Timezone.** `is_quiet_hours` returns False for a user with no timezone (it refuses to assume
UTC), and the app sent none, so an elder's carefully saved quiet-hours window would have been
stored and never enforced. Every settings write now carries
`Intl.DateTimeFormat().resolvedOptions().timeZone`.

**Held / blocked labels.** A message the pipeline or a moderator set aside fell through
`statusLabel()` to "Sending... (tap to cancel)", with a tap the gateway answers 409. They now
read "Waiting for review" and "Not sent" (neither invites a tap; only `pending` can be
cancelled). There is no wire surface to tell the sender *why* yet; the labels say only what is
true. While there: the status words were English only even in the Telugu UI; they now follow
the UI language.

**Not mine, noticed on the way:** `/audio-labels/*` was never routed through Caddy, so the
hold-to-hear buttons got the elder app's 404 page on staging since Week 5. My own check only
confirmed the request *fired*, never what came back -- a test that asserts the call and not
the answer. #96 adds the route; I checked the response afterwards (200, audio/wav).

**Verification:** on my demo stack (port 18300) with #96's branch merged in locally: picking
Hindi with no Save press stored `hi` and `Asia/Calcutta` for that user in Postgres; switching
speech off stored `tts_on=false`; clearing localStorage and reloading brought Hindi and
speech-off back from the gateway. Injected held / blocked / pending / sent messages showed the
right labels in English and Telugu, and the held bubble is not clickable. 4 new tests (28
total) pass in the app's container.

**Not verified:** the labels against a *real* held message (the pipeline is off and needs the
real services); the Telugu words, which need a native reader before the pilot (same as the
rest). `Asia/Calcutta` is the old IANA alias the browser reports; the gateway accepted it.

## 2026-10-04 — "Copy" copied nothing, because staging is plain HTTP

Reported from using staging: the Copy buttons next to "Your ID" and a circle's ID did nothing
and said nothing. Cause: the buttons used `navigator.clipboard.writeText`, and the browser only
provides `navigator.clipboard` on a secure page (HTTPS or localhost). On plain HTTP it is
`undefined`, so the call threw, a `catch` swallowed it, and the button looked like it had been
ignored. It is the same family of problem as the microphone: staging is HTTP, and the browser
withholds the powerful APIs.

Why I missed it: every test I have run is on `localhost` or a page where I stubbed the
platform, and the unit tests assert strings in the JS, not behaviour on the real origin. The
bug was invisible to everything except actually using the shared staging URL.

Fix: use the clipboard API when it exists, else put the text in an off-screen textarea and run
the browser's copy command (works on any page when it follows a tap). When both fail the button
now says "Not copied" instead of staying silent, and the ID text selects with one tap
(`user-select: all`) so a long-press copy works whatever happens.

**Verification:** on my demo (plain HTTP, `isSecureContext` false, `navigator.clipboard`
undefined) a real click showed "Copied!" and the browser's `copy` event carried exactly the
ID on screen; no leftover textarea. A *script-dispatched* click showed "Not copied" -- browsers
only allow the copy command after a real tap -- which is the honest failure path and also why
my first attempt looked like the fix had failed. 2 new tests (32 total).

**Not verified:** a real phone (the copy command and long-press behave differently per OS);
the circle-ID button was not clicked separately, but it runs the same script and handler.

## 2026-10-06 — "Sent" was a local timer, not a fact

Reading Veerendra's load proof (#110): with the pipeline on, one Telugu note takes 6 to 60 s, and a
burst of ten took up to minutes. That exposed a lie in the elder app. It flipped "Sending... (tap to
cancel)" to "Sent" with its own timer 31 s after sending, without asking the server. The undo window
ending only means the server is now *free* to deliver; with the pipeline on, delivery waits for
transcription, translation and moderation, and the message may be held for a person or fail closed.
So the sender was told "Sent" about a message that had not gone out, and the cancel tap was still
offered after the window.

Fix: after the window the label reads "Processing..." (English and Telugu), the cancel tap goes away,
and the app asks `GET /messages` every 5 s (up to 5 minutes) for the real status, merging only the
status. It polls rather than using the WebSocket `sync.request` because that frame replaces the whole
thread, which would drop messages still in flight. A pending message loaded after a reload keeps being
followed. Held, blocked, sent and delivered now come from the server, not from a clock.

**Verification:** on my demo stack with `PIPELINE_ENABLED=true` and a 45 s job-poll interval (so a
message really stays pending past the window) against the stub AI service (which fails closed to a
hold): "Sending... (tap to cancel)" until 30 s, "Processing..." from 32 s to 36 s, then "Waiting for
review" at 38 s; the gateway log shows the status polls. 1 new test (33 total) in the app's container.

**Not verified:** a message that stays pending for minutes and then becomes `sent`/`delivered` (the demo
fails closed to a hold; a real success path needs the real services); a flaky network during polling;
the Telugu word ("ప్రాసెస్ అవుతోంది...") needs a native reader.

**Noticed, not mine:** the gateway lets a sender cancel a message that is still `pending` after the
undo window if the pipeline is holding it (`DELETE /messages/{id}` only checks `status == pending`).
The client no longer offers it, but the server still accepts it.

## 2026-10-08 — The first live run, and a one-time language choice

The pipeline went live on staging at 13:51 IST. Of 8 voice notes, 3 were held: the speech step
guessed Norwegian, Sinhala and Urdu, the speech service refused a language outside en/hi/te, and
the gateway held the note. The cause on my side: the app declared no language on a voice note
(it did on text), so the speech step had to guess. Telugu above about 9 seconds also came out
garbled; that is the speech model (issue #134), not the app.

What I changed: a language screen shown once to anyone who has not chosen, after the name screen.
Telugu, Hindi or English, each in its own script, a confirm step ("Is this right?") because the
choice is fixed for now, and a read-only "Your language" line in settings instead of the old picker.
The choice means both the language the person speaks and the one they read, so a voice note now
declares it (`source_lang`, only once chosen: the unchosen default is not something they said),
which is what #133's fallback and #130's per-language routing both key on.

Reading: a Telugu or Hindi reader gets the message in their language with a button that swaps to
the English version; an English reader gets the English text, no button, and a play button for the
real recording. The English version has to come from the gateway as an `en` rendering; until it
does, the button falls back to the sender's own words as before.

**Verification:** 44 tests pass (10 new: confirm then fixed, a saved lock read back and not moved by
the server, the lock kept across a prefs sync, voice declares the language only once chosen, reader
behaviour per language); lint clean; the four page components build. **Not verified:** in a
browser, and with a real note; the Telugu strings need a native reader.

## 2026-10-11 — Showing the sender what the system told them, and the language screen for a screen reader

The gateway has served a sender's notice since #114 (`moderation_notice` on a message the author
reads, `notice_text` on the live status frame), but the app never drew it: a held note showed only
"Waiting for review". It now shows the notice under the status line of the sender's own message, in
the language the gateway wrote it in. It is kept from the loaded thread, the live frame and the
status poll. A frame with no notice does not wipe one (a delivery frame carries none), but the notice
is cleared when the message leaves held or blocked, because the old reason would then describe a state
it is no longer in. Nothing about why (label, confidence, model) ever reaches the app.

The language screen got the accessibility attributes it lacked: each name carries its own `lang`, the
two titles are headings, and the step from "choose" to "is this right?" is announced.

**Verification:** 48 tests (2 new for the notice, 1 for the screen); lint clean; the screen builds and
the attributes are in the rendered output. **Not verified:** in a browser, with a real held note, or with
an actual screen reader or keyboard; the wording of the notice itself is the gateway's and M4's (#18).

## 2026-12-24 — Appeals and the 72-hour quarantine: the contract and the mock (Week 13)

**Asked for:** start the next unbuilt feature of my plan: appeals and the 72-hour quarantine, contract first with the mock.

**Produced:** `contracts/chat/appeals.py` (0.28.0), the author-only `quarantine_until` and `appeal_status` on `MessageOut`, the mock routes (`POST/GET /messages/{id}/appeal`, `GET /moderation/appeals`, `POST /moderation/appeals/{id}/resolve`), golden fixtures and 19 tests.

**Decided differently:** the plan says `/console/appeals`; I used `/moderation/appeals`, beside the routes the console already calls. A held message is purged after 72 hours like a blocked one, as the user decided: a hold nobody reviewed in 72 hours is deleted, so the console must show its time left.

**Verified by:** contract and mock tests, lint. **Not verified:** the real gateway (next PR), a browser.

**Where it ran:** local

## 2026-12-24 — Appeals and the 72-hour quarantine: the gateway (Week 13)

**Asked for:** build the gateway side of the appeals contract on top of #264.

**Produced:** migration `9c4e7a1b3d52` (`appeals` table, `messages.quarantine_until`, `messages.purged_at`, the text/voice check relaxed for a purged row), the sender's and the console's routes (`app/appeals.py`), the clock started in the one place a message becomes held or blocked (`set_message_status`), author-only `quarantine_until` and `appeal_status` on reads and the sync frame, the purge (`app/quarantine.py`, run on the retention timer), and the 30-day media sweep sparing the audio of a message under an open appeal. Releasing a message that is under appeal answers the appeal as overturned. 26 new tests.

**Corrected:** my first test run used a stale edit (a variable I had renamed away); the full suite caught it.

**Decided differently:** a held message is purged after 72 hours like a blocked one (the project owner's choice); the sender's outcome wording is a placeholder for M4 and a native reader to replace (`app/appeal_notices.py`).

**Verified by:** the full gateway suite (only the job-queue tests this laptop always fails), lint, the migration up, down and up. **Not verified:** the console and elder screens (not built yet), a real WebSocket, real storage over 72 hours.

**Where it ran:** local

## 2026-12-24 — Appeals and the 72-hour quarantine: the console screen (Week 13)

**Asked for:** the console's appeals screen, on top of the gateway PR.

**Produced:** the Appeals page (`/appeals`, `clients/admin-console/admin_console/appeals/`): open appeals least-time-left first, each with the message as sent and in English, why it was held or blocked, the sender's reason, a note box, and two big buttons (send the message / keep it held or blocked). A new "Appeals" link in the nav. The review queue's items now say how long their original is kept ("about 9 hours left", in a warning colour under 12 hours), because a hold nobody reviews is deleted at 72 hours. It uses the review queue's own connection and token; sample data when no gateway is set. 24 new tests, including the real mock routes end to end.

**Corrected:** two of my first tests asserted things the code does not do (an exact request body, a helper that did not exist); the run caught both.

**Verified by:** all 226 console tests, lint, and the page opened in a browser (desktop and a 360px phone): chose an appeal, typed a note, pressed Send, saw the confirmation and the card leave. **Not verified:** against the real gateway (the gateway PR is not merged yet), a screen reader.

**Where it ran:** local, sample data

## 2026-12-24 — Appeals and the 72-hour quarantine: the elder app button (Week 13)

**Asked for:** the elder app's "Ask a moderator to review" button.

**Produced:** in the chat script (`clients/elder-app/elder_app/elder_app.py`): on the sender's own held or blocked message, a large button and a line saying until when it can be asked and that the message is deleted after; a reason box (kept if the thread is redrawn while typing); `POST /messages/{id}/appeal` with the login token; "A moderator will look at this" once sent; and the answer, taken from the gateway's status frame (message goes out = "looked again and it was sent"; a new notice with the message still set aside = refused, shown as the gateway's own notice). Texts in English, Telugu and Hindi. 16 jsdom tests plus 4 plain ones.

**Corrected:** my own first version had no answer path at all (the status frame carries no appeal field); I read the frame rules and made the answer follow from the frame instead of adding a second fetch.

**Decided differently:** the button shows on a held message too, not only a blocked one (the contract allows it, and an open appeal also stops the 72-hour deletion).

**Verified by:** all 613 elder tests, with jsdom installed at the CI's pinned version; a mutation check (breaking a sentence made a test fail); the page opened in a browser at phone width with the box, the typing and the open and answered states. **Not verified:** against the real gateway (not merged), the real elder app (the harness drew the script alone), a screen reader, and native reading of the Telugu and Hindi.

**Where it ran:** local

## 2026-12-24 — Low-bandwidth mode: the gateway (Week 14)

**Asked for:** start Week 14, low-bandwidth mode.

**Produced:** voice is stored as small Opus for everyone (`app/transcode.py`, ffmpeg, mono 20 kbps constrained VBR): the sender's recording on `POST /media`, and the spoken translation the render service makes (a WAV, about 45 KB a second) when the pipeline stores it. A 30-second note is about 75 KB against the plan's 90 KB. If ffmpeg is missing, cannot read the bytes, times out, or saves less than a tenth on Opus that is already small, the bytes are stored as sent. A per-user switch, `users.data_saver` (migration `d8f3a2c6e194`, contract 0.29.0, `GET/PATCH /me/settings`), for the elder app to act on. ffmpeg added to the gateway image and to the CI gateway job.

**Corrected:** my first rule re-encoded Opus that was already small and the test showed a second pass saved only a few bytes while costing quality: it now needs a tenth saved. Two existing tests and the satsang reminder's audio route assumed the render service's audio is a WAV; the route had no content type for WebM and sent `application/octet-stream`.

**Decided differently:** compression is for everyone, not only data-saver users, because the plan's "done when" is a property of the voice note; the switch is for what the phone downloads. Rendering audio goes to WebM, the container the app already plays from its own recorder.

**Verified by:** real ffmpeg on 30 s of audio: 128 kbps WebM to under 90 KB, a WAV to under 90 KB, both decode; the upload route stores and serves the small copy and a retry is still one copy; fake bytes are stored as sent; the whole gateway suite, migration up/down/up, lint. **Not verified:** speech recognition accuracy on 20 kbps audio (no real Telugu recording to compare; needs Guna or Veerendra), the Docker image build, a real phone.

**Where it ran:** local

## 2026-12-24 — Low-bandwidth mode: the elder app (Week 14)

**Asked for:** the elder app half of low-bandwidth mode, on top of the gateway PR.

**Produced:** **Settings > Data saver** (a whole-row switch, saved to `users.data_saver`, kept on the phone with the display settings so it holds with no network). With it on, a voice note shows "Tap to load and play" and downloads only when tapped, and a new voice note never starts by itself. The recorder asks for 24 kbps mono Opus (falls back to the browser's own way). The three menu pictures went from 956 KB to 70 KB (384 px, a 256-colour palette, checked side by side) for everyone. `tools/check_bundle_size.py` and a CI step that builds the app and fails above 15 MB; the real build is 5.6 MB.

**Corrected:** the test render of the chat script only held English and Telugu, so my Hindi check read English; fixed for every chat test. Node's Telugu output broke Python's Windows decoding of it, so the runners now read it as UTF-8.

**Decided differently:** the plan says the switch "shrinks images", but the app has only those three pictures, so I shrank them for everyone rather than hide them for some; the switch itself changes audio.

**Verified by:** all 623+ elder tests with jsdom at the CI's pinned version (the saver: nothing downloaded on open, one note fetched on tap, none twice, no autoplay, the three languages); a real `reflex export` build measured at 5.6 MB; the icons compared side by side. **Not verified:** on a real phone or network, the recorder's 24 kbps on a real device (the test checks the code, not a recording), the new CI step on GitHub (it ran here, not there), a native reading of the Telugu and Hindi.

**Where it ran:** local

## 2026-12-24 — Consent and "my data": the contract and the mock (Week 15, part 1)

**Asked for:** Week 15 of the plan: plainly worded consent as text and audio, erasure on request, an export, an erasure queue in the console.

**Decided with you:** the Telugu and Hindi consent, and its voice, are made once from the English by the translation and speech service, saved, and never change for that version (the service cannot read out a Telugu text I write by hand). If it is down, the app shows my own hand-written text with no voice and saves nothing.

**Produced:** `contracts/chat/consent.py` (the English wording, a version name, the text with its voice, accepting) and `contracts/chat/mydata.py` (an erasure request, the admin queue and decision, the export), contract 0.30.0, two new audit actions (`erasure.approve`, `erasure.decline`), 14 golden fixtures, and a mock of every route (`contracts/chat/mock/consent.py`). The erasure rules are written in the contract's docstring, taken from the team's own security checklist: the account is disabled, what the person wrote or said is deleted, the bare message rows, the moderation trail and the audit log stay (the audit log with names replaced), and other people's messages to them stay with their senders.

**Chose:** an admin or moderator cannot be erased until the role is taken away (so the organisation cannot lock itself out), an admin cannot decide their own request, a decline must carry a note the person can read, and accepting the consent twice returns the first agreement so a retry on a weak network cannot fail. The API does not yet refuse people who have not agreed: everyone who signed up before this week has not, and the other lanes' tests sign in with bare ids.

**Verified by:** 22 mock tests, and seven deliberate breaks (no self-decision check, messages kept, erased token still works, old version accepted, role not checked, reason kept, reason in the audit log) each failed a test. **Not verified:** the real gateway (next PR), any real Telugu or Hindi wording.

**Where it ran:** local

## 2026-12-24 — Consent and "my data": the real gateway (Week 15, part 2)

**Asked for:** the second part of Week 15: the gateway side of consent, an erasure request, the admin's decision and the export.

**Produced:** `app/consent.py` (the wording per language, its voice, accepting), `app/mydata.py` (asking, withdrawing, the export, and the admin queue and decision), `app/erasure.py` (what erasing a person does), a migration (`users.erased_at`, `consents`, `consent_texts`, `erasure_requests`), and a change in `app/auth.py` so a closed account's token, signed or bare-id, is refused with a 401. Telugu and Hindi wording is made once by the render service, text and voice together, saved under the version, and not saved at all unless both came back; if the service is down the person gets my hand-written text with no voice, and the service is not asked again for two minutes so a slow call is not made once per person.

**Chose:** erasing is one transaction, so it all happens or none of it does; the files are deleted after the commit, and a file that cannot be deleted is logged, not allowed to undo the erasure. The audit log is kept with the person's name replaced: the table refuses UPDATE, so each row is deleted and put back with the same id and time inside the purge window, and the window is closed again straight after. A satsang question is emptied, not deleted (the schema requires a typed question to have its words), and a waiting one is withdrawn; its close time comes from the database clock because the schema needs it not to be before the creation time. A test compares every table that points at a person with the lists in `app/erasure.py`, so a new table cannot be forgotten. I also corrected the contract's note: after an approval the old token gets a 401, so the app treats a 401 after a pending request as "your data was removed".

**Verified by:** 42 new gateway tests (17 consent, 25 erasure and my data) against a real Postgres, 20 deliberate breaks of the code (renderings kept, files kept, account not closed, name kept, other people's messages erased, audit log not rewritten, purge window left open, roles not checked, own request decided, decline without a note, erased token accepted in both modes, half a result saved, no cool-down, first agreement overwritten, old version accepted and more) each failed a test, and the migration up, down and up with one head. **Not verified:** any real Telugu or Hindi wording (a native speaker must read it before real use), the render service itself (faked, as in the thoughts tests), the console and the elder app (next PRs).

**Where it ran:** local

## 2026-12-24 — Consent and "my data": the console erasure queue (Week 15, part 3)

**Asked for:** an erasure queue in the admin console.

**Produced:** the Erasure page (`/erasure`, in the navigation): the waiting requests oldest first, each with the person's own reason and counts of what erasing them would delete (never the content), and two choices. Erasing asks twice: the first button only opens a box that says it cannot be undone and what goes, and only "Yes, erase it all" erases. Declining needs a note the person reads in their own app. It uses the organisation pages' admin connection; the 403 message now also mentions erasure requests.

**Chose:** a request that someone else already decided shows a calm "decided first, list refreshed" message, but the gateway's other 409 (the person is still an admin or moderator) is NOT taken for that: its own words reach the admin, because "someone else decided" would send them looking for the wrong thing.

**Verified by:** 23 tests (the sample source, the gateway source through the chat mock, the page's state, and that the events that erase and decline are wired only to the second-look and decline buttons); 8 deliberate breaks (no second look, decline without a note, newest first, any 409 as a conflict, wrong status asked for, note dropped, the gateway's words hidden, the first button wired straight to erase) each failed a test; the whole console suite passes (248 + 1); and I used the page in the browser on the sample data: list, the second look, and an erase with its result message. **Not verified:** against the real gateway with a real admin token (the console talks to the chat mock in the tests), the page on a phone-sized screen.

**Where it ran:** local

## 2026-12-24 — Consent and "my data": the elder app (Week 15, part 4)

**Asked for:** the first-run consent screen with a play button, and a "My data" page.

**Produced:** `/consent` (the wording in the person's language, Listen, Agree), `/mydata` (download a copy, ask to be erased, see "waiting" or the decline note, take it back), a link to it from Settings, and a check in the main page that sends anyone who has not agreed to the consent screen once they have a name. If the check cannot be made (no network) nothing is blocked.

**Chose:** the voice is fetched only when Listen is pressed, never on its own, and from the path the gateway gives with the words (the mock and the real gateway use different paths); the button is called "Agree" because the wording itself says "press Agree"; asking to be erased takes two presses; after an approval the old token gets a 401, so the page keeps a small mark on the phone saying a request was sent and reads a 401 after that mark as "your data was erased", then clears this phone's identity so the app starts fresh. A 401 with no such mark is only "please sign in".

**Verified by:** 42 new tests (the browser scripts run under Node, and the pages' state); 16 deliberate breaks (the check never sends anyone, or blocks someone who agreed, the voice fetched on load, no sign-in sent with the voice, no version sent, a stale version taken as agreed, a double tap sending twice, a 401 never read as erased, asking without the second press, asking while one waits, the mark never set, the identity kept, the reason not trimmed, a new or a returning person not checked) each failed a test; the whole elder suite passes (672); and I used the real pages in the browser against the chat mock: the gate sent a named person who had not agreed to `/consent`, Listen fetched the voice, Agree recorded the agreement, an erasure request went "waiting", and after an admin approved it the page said the data was erased and the phone's identity was gone. **Not verified:** the voice actually playing out loud (the browser pane has no speakers; the test only checks the file was fetched and `play()` called), the real gateway and render service (only the mock), a real phone, and the download file opening on one. Telugu and Hindi sentences unread by a native speaker.

**Where it ran:** local

## 2026-12-25 — Fixes from Veerendra's review of the appeals, low-bandwidth and consent PRs

**Asked for:** fix what the review of #265, #266, #268 and #275 found in my own work.

**Produced:** the 72-hour purge now locks and re-checks each message, a purged message can never change status, and the downgrade says why it cannot run. The console says an open appeal keeps the original. ffmpeg reads only the declared container, at most two run at once, and waiting cannot outlast the database's idle limit. Erasure closes open appeals and WebSockets, and the audit-log exception is written down.

**Found along the way (my own bugs, not in the review):** a release waiting on a purged message would have delivered it empty; a message still in the pipeline could get its transcript, translation or spoken audio written back after its author was erased; and my own ffmpeg queue could have failed an upload.

**Chose:** merged each fix forward up the stacked branches, no rebase. The pipeline holds the author's row while it writes, which erasure takes first, so one of them always waits.

**Verified by:** new tests for each fix, each fix deliberately broken to see a test fail; gateway, console and elder suites at the top of the stack (only the job-queue tests this laptop fails at random). **Not verified:** a staging run, the server image build, and transcription accuracy on the 20 kbps copy.

**Where it ran:** local

## 2026-12-27 — Consent and "my data" behind the web server

**Asked for:** commit and push the fix to #279.

**Found (my own bug, Week 15):** behind Caddy, the app and the gateway share one address, and the consent and "my data" paths were never sent to the gateway, so those screens got the app's "not found" page. The app's consent page was also on `/consent`, the gateway's own address. The tests missed it because they run without the web server.

**Produced:** Caddy routes for consent and "my data" with matching checks in `tls_check.py`, the app's consent page moved to `/agree`, the download button now saves the zip with the voice recordings, and tests that read the Caddyfile.

**Verified by:** the elder suite (678 passed, 2026-12-25) and the consent and "my data" tests again today; removing the `/me/export*` route made a test fail. **Not verified:** `tls_check.py`, a running Caddy, or a browser.

**Where it ran:** local
