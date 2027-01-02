# clients/elder-app/

**Owner:** Student 1 (Product & elder experience)

Reflex-based installable PWA — the elder client. Voice-first, large
touch targets, two-taps-to-anything, local-language UI with audio labels.

Status: bilingual (Telugu/English) home screen and chat screen live,
wired to the real gateway (`POST /session` + `ws://.../ws`) with genuine
send/receive against the shared circle, verified end-to-end with two
concurrent real sessions (persistence across reload + live push to an
already-open tab, no refresh needed). Voice-note recording works
(real `MediaRecorder` capture + local playback) but doesn't send
anywhere yet -- no backend endpoint for voice notes exists. See
`elder_app/elder_app.py`'s module docstring for the shared-circle vs.
per-contact-thread scope note, and `elder_app/gateway_ws_proof.py` for
the original connect/reconnect-with-backoff reference this was built on.

## Satsang screens (Week 10)

`/satsang` (what is on) and `/satsang/<id>` (one big listen button) live in `elder_app/pages/satsang_*.py`.
The player is plain JS (`assets/satsang_player.js`, with hls.js vendored in `assets/vendor/`).
Tests: `pytest tests/test_satsang_elder.py tests/test_satsang_player.py` (the player and the request
run under Node; without Node they are skipped, and pytest says so). Not covered by any test: a real
phone, an iPhone, and the Telugu and Hindi wording. Read the module docstring of `satsang_common.py` first.
Reminders: the list's "Remind me" button (`assets/satsang_remind.js`) and the site's one worker (`assets/sw.js`).
Ask M1/M2 before changing the worker's scope or adding caching: a bad one sticks on phones.

## Questions to the speaker (Week 11)

While a satsang is live, `/satsang/<id>` has a hold-to-ask button (`assets/satsang_ask.js`), and
`/satsang-queue` shows the speaker what is waiting (sign in with a signed token). Tests:
`pytest tests/test_satsang_ask*.py tests/test_satsang_queue.py` (Node). An iPhone older than iOS 18.4
is expected not to record a format the gateway takes (not tested). Telugu and Hindi are unread.

## Ask a moderator to review (Week 13)

On the sender's own held or blocked message the chat shows **Ask a moderator to review**, once, and
says until when ("After that this message is deleted": a message nobody asks about is deleted 72 hours
after the hold, `contracts/chat/appeals.py`). It opens a box for the reason and posts
`POST /messages/{id}/appeal`. The answer arrives as the gateway's status frame (the message goes out,
or a new notice says it stays set aside). The words are `appeal_*` in `TEXTS` (en, te, hi). Tests:
`pytest tests/test_chat_appeals.py` (Node, jsdom). **The Telugu and Hindi sentences are unread** by a
native speaker; "moderator" is written in each script as it sounds.

## Low-bandwidth mode (Week 14)

**Settings > Data saver** (`users.data_saver`, kept on the phone too so it holds offline): voice notes are
not downloaded until tapped ("Tap to load and play") and nothing plays by itself. The recorder asks
the browser for 24 kbps mono Opus, and the gateway stores every voice note as about 75 KB per 30 s
(`app/transcode.py`). The three menu pictures were shrunk from 956 KB to 70 KB for everyone.
`tools/check_bundle_size.py <built folder>` fails above 15 MB (CI builds the app and runs it; it was
5.6 MB). Tests: `pytest tests/test_data_saver.py tests/test_bundle_size.py` (the first uses Node).
The Telugu and Hindi sentences are unread by a native speaker.


## Consent and My data (Week 15)

**`/agree`** is the first-run screen: the wording in the person's own language, a big **Listen**
button (the voice is fetched only when it is pressed) and a big **Agree** button; nothing is
pre-ticked. Once a person has a name, the main page asks `GET /me/consent` and sends them there if
they have not agreed to the current wording, which includes everyone who joined before this existed;
if that cannot be asked (no network) nothing is blocked. **`/mydata`** (linked from Settings) saves a
copy of the person's data as one file, or asks to be erased (two presses, an optional reason), shows
"waiting", a declined request with the note written for them, and a way to take it back. When an
approval closes the account the old token gets a 401; a small mark on the phone (a request was sent)
turns that 401 into "your data was erased" and clears this phone's identity so the app starts fresh.
Tests: `pytest tests/test_consent_mydata.py` (browser scripts run under Node). The Telugu and Hindi
sentences, and the consent wording the gateway makes, are unread by a native speaker.
