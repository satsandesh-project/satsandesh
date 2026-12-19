# The Week 11 gate (2026-12-12)

> "the speaker sees moderated, translated questions in order"

The standard is `infra/ai/GATE_WEEK8.md`: PASS, PASS WITH A QUALIFIER or FAIL, with the evidence and the date. A green
test run is not evidence for a clause about people and phones.

## Verdict

| Clause | Verdict | Why |
|---|---|---|
| the speaker sees **moderated** questions | **FAIL** (not demonstrated) | The path that keeps a question back works with a **scripted** verdict: the off-policy question never reached the queue and is recorded as `BLOCK`. No real classifier has judged a question. |
| **translated** questions | **FAIL** (not demonstrated) | Every translation on the stack was a fixed string. No speech recognition or translation model has run on a question, in any language. |
| **in order** | **PASS WITH A QUALIFIER** | Telugu asked first and Hindi second appeared in that order in headless Chrome; unit tests cover a slow question arriving late and taking its own place. Two questions, no real load. |
| **The clause as a whole** | **FAIL, 2026-12-12** | The screens and the pipeline fit together on one machine with stand-ins for the AI, the microphone, the satsang's sound and both people. |

The gate as asked (a satsang published by `ffmpeg`, real recorded Telugu and Hindi speech, on a throwaway stack built
from `main`) **was not run**:

- Docker Desktop on this machine does not start: its backend crashes on a stale socket
  (`remove .../Docker/run/dockerInference: The file cannot be accessed by the system`, a file dated 10 Dec). So there was
  no media server and no AI containers. The dialog's own offer, "Reset to factory defaults", would delete images and
  volumes and was not taken.
- There are no recordings of a person asking a question, in any language, on this machine or in the repository.
- The translation models are gated (they need a Hugging Face token and accepted terms) and several GB to download; this
  machine has 7.6 GB of RAM. Whether they fit was not tried.

## What was run instead, and on what

2026-12-12, Windows laptop, **no containers**: the gateway from `feat/m2-w11-questions-api` (#208) with its real job
worker, real Postgres 16, the elder app from `feat/m2-w11-qa-screens` (#209), **headless Chrome 158** with its **built-in
fake microphone** (a tone, not speech), and a **scripted AI** over HTTP (a fixed sentence per declared language, a fixed
English "translation", `BLOCK` on one keyword). The satsang was put on the air by calling the ingest hook: **nothing
published and nothing played**. Three separate browser contexts: the speaker, a Telugu asker, a Hindi asker. Button
presses were real mouse events. **None of this is from `main`**: #206, #207, #208, #209 and #172 are not merged.

### The speaker's page (raw text, English-speaking speaker)

```
[en] Swami, what is dharma? (asked in Telugu)
Lakshmi · just now
▶ Hear it
✓ Answered
[en] Swami, what is dharma? (asked in Hindi)
Sunita · just now
▶ Hear it
✓ Answered
```

`[en]` is the scripted render's prefix. "Hear it" fetched the recording with the token and played it (2.4 s of it).

### What each asker saw

```
Telugu, waiting   మీ ప్రశ్న వక్త దగ్గరకు చేరింది. | వక్తకు చేరడానికి ఒక నిమిషం లేదా ఎక్కువ పట్టవచ్చు. వక్త కొంచెం తర్వాత సమాధానం ఇవ్వవచ్చు.
Hindi, waiting    आपका प्रश्न वक्ता के पास पहुँच गया है। | आपसे पहले के प्रश्न: 1 | वक्ता तक पहुँचने में एक मिनट या उससे अधिक लग सकता है, ...
Telugu, answered  వక్త మీ ప్రశ్నకు సమాధానం ఇచ్చారు.
Telugu, blocked   మీ ప్రశ్న వక్తకు పంపబడలేదు. | మీరు మళ్లీ అడగవచ్చు.
Telugu, 250 ms    మాట్లాడేంత సేపు బటన్‌ను పట్టుకునే ఉండండి.
```

### The off-policy question

Absent from the queue (one card before, one after; the word is nowhere on the page), and recorded:

```
 status  | never_queued | actor_kind | action | policy_version
---------+--------------+------------+--------+----------------
 blocked | t            | classifier | BLOCK  | scripted
```

### Release of the button to the card on the speaker's page

| | run 1 | run 2 |
|---|---|---|
| Telugu | 5.4 s | 4.6 s |
| Hindi | 2.4 s | 2.3 s |

**These say nothing about the real delay.** Each scripted stage took 0.3 s; most of the figure is the job poll and the
page's 5 s refresh. The only real evidence about speech is a message, not a question: 74 to 120 s for a 30 s Telugu
note on a 16-CPU host (OPEN_QUESTIONS #27).

### The sound while the microphone is open

A 90 s tone in the listen screen's own `<audio>` element: it advanced **5.1 s in 5.2 s** while recording (5.0 in 5.0
before and after), was not paused, kept volume 1 and raised no media events. **Desktop Chrome only.** A phone's
operating system can duck or re-route sound when a microphone opens, and no page can observe that.

### A killed gateway, mid-question (the real worker)

Moderation was held at 30 s, the gateway process was killed while that call was in flight, and started again.

```
AI calls for the one question, both processes (seconds since the first)
  0.0  transcribe te
  0.3  pivot
  0.6  moderate        <- in flight when the process was killed
 30.5  moderate        <- the restarted worker, after the 20 s lease lapsed
 30.9  render en
job: status done, attempts 2      question: queued      events: classifier ALLOW x1
```

`transcribe` and `pivot` were not repeated. One killed process on one laptop, not a container kill.

## What this run found and changed

- The button gave no sign for up to a second after a press (its words follow a 1 s poll). It now changes colour at once.
- The gateway's "not sent" sentence repeated the status line. Only what it adds is shown.
- `?since=` cannot be the speaker page's cursor (OPEN_QUESTIONS, Week 11 phase 8).

## What still needs a person

1. **A phone.** Hold-to-ask with a real microphone and a real satsang playing: does the sound duck, move to the earpiece,
   or leak into the question? Android Chrome and an iPhone (below iOS 18.4 a spoken question is expected to be refused:
   the gateway takes no MP4; not tested).
2. **Recorded speech** in Telugu and Hindi, plus one off-policy question, through the real models.
3. **A native speaker** judging the translations, and reading the Telugu and Hindi on both screens.
4. **A real speaker reading the queue while talking.** Nobody has. Is 34 px enough; is pasting a token workable?
5. The end-to-end time from asking to appearing, on the real stack (D7 asks for it before any pilot).

## What would turn the FAIL around

Docker working again on this machine (or another machine), three short recordings, a decision to use the Hugging Face
token and download the models, and then the gate as asked: `ffmpeg` publishing to the media server, the same three
browsers, real speech.

## Update 2026-12-14 — still FAIL

Nothing below changes a verdict: the speech, the translations and the classifier are still stand-ins.

- **The end of a satsang, now seen** in headless Chrome (scripted AI, fake microphone, a moderator's end request; #208
  and #209 merged on a local branch, not `main`). One question was with the speaker, one still being checked. Both
  askers were told in their own language that the satsang ended before it was read, and the ask button went away. The
  speaker's page kept only the cleared one. The slow job finished afterwards and added nothing: that row is `unanswered`,
  `queued_at` empty, no verdict recorded.
- **Asked at the very moment it ends:** a test on two database connections, both orders and both ways of ending. The
  second waits, then the question is closed by the end or refused with 409. It fails when the lock is removed.
- **Hindi listeners** now get the list and listen screens in Hindi (before: English with a Hindi ask button). No native
  reader has checked it.
