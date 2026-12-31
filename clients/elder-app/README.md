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

## The speaker's cards (Week 12)

A short line the speaker sends appears under the player, in each listener's language
(`elder_app/pages/satsang_cards.py`, `assets/satsang_cards.js`: polls `GET /sessions/<id>/captions/current` about
every 4 s). The speaker writes, previews, shows and takes it down in a box on `/satsang-queue` and
`/satsang-admin` (`satsang_speaker_cards.py`). A card is held back by the stream's delay (15 s, gateway
`CARD_DELAY_S`) and lasts 2 minutes. Tests: `pytest tests/test_satsang_cards*.py tests/test_satsang_speaker_cards.py`
(Node). Run for real in headless Chrome: `infra/satsang/GATE_WEEK12.md`. Not covered: a phone, the sound heard,
and the Telugu and Hindi wording (unread).
