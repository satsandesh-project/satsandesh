# The Week 11 gate (2026-12-12)

> "the speaker sees moderated, translated questions in order"

The standard is `infra/ai/GATE_WEEK8.md`: PASS, PASS WITH A QUALIFIER or FAIL, with the evidence and the date. A green
test run is not evidence for a clause about people and phones.

> **2026-12-21: the run with real models is the last section, "Update 2026-12-21". Its verdicts replace the table
> below; the 12 Dec text is left as it was written.**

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

## Update 2026-12-21: run with real models (a test stack on the shared server)

Verdicts after this run. The tables above are the 12 Dec record, left as written.

| Clause | Verdict | Why |
|---|---|---|
| the speaker sees **moderated** questions | **PASS WITH A QUALIFIER** | The real classifier ruled on every question that reached it (8 classifier verdicts for 8 questions, all from `qwen2.5-3b-instruct-q4_k_m`, plus one system `HOLD`). It **blocked a typed off-policy question** (`BLOCK / E_HARMFUL`, 0.95) and the speaker never saw it. Qualifiers: the **spoken** off-policy question was *not* blocked, because the real speech and translation turned it into "Disabilities or other disabilities." before the classifier saw it; the policy has **no exemplars** (the service says so at start-up); it **blocked a paraphrase of Gita 11.32**; each check took 5 to 6 s. |
| **translated** questions | **PASS WITH A QUALIFIER** | The real models produced every translation. Typed text was translated correctly (2 of 2). **No spoken question reached the speaker with its meaning intact**: Telugu came out as "What is Swami Darma?" (twice), Hindi "how should one meditate?" as "How to do Swamiji Dayan". The speech was synthetic (below), so this says little about elders' voices and a lot about the pipeline's weakness on bad input. |
| **in order** | **PASS WITH A QUALIFIER** | Telugu asked first, Hindi second; they appeared in that order. Two or three questions, no load. |
| **The clause as a whole** | **PASS WITH A QUALIFIER, 2026-12-21** | Every stage ran a real model, on a test stack, with headless Chrome and **synthetic speech**. It is not shown with a person, a phone or real speech. |

### Where it ran, and on what

- **The server** (`~/veerendra`, a separate compose project `gate12`, ports bound to 127.0.0.1 only, taken down with
  `down -v` afterwards; `docker ps` showed the same 28 other containers before and after). Built from `main` `fa2b41b`
  plus this branch's `infra/satsang/` files. A shared 16-CPU host, load average 1.3 to 2.0 during the run; each AI
  service capped at 4 CPUs.
- **Real:** speech `faster-whisper small` (int8); translation `IndicTrans2` indic to English and English to indic (200M
  distilled), with `Piper` voices; the classifier `Qwen2.5-3B-Instruct` Q4_K_M through llama.cpp (file hash checked
  against the Hub's), `policy@2026-09-22`, zero exemplars; the nginx-rtmp media server, with `ffmpeg` publishing a 330 Hz
  tone (not speech) to it.
- **Qualifiers on the setup:** the elder app and the three headless Chrome (159) ran on the **laptop**, through an SSH
  tunnel, because the server cannot always reach GitHub and the npm registry at build time. The pages and the stream
  were therefore on different origins, so the gate's Caddy used a private copy of the Caddyfile with one CORS header on
  `/hls`. The browser's WebM voice note was accepted as Ogg/Opus (`AI_ACCEPT_WEBM_AS_OGG_OPUS`, OPEN_QUESTIONS #2). The
  translation and render **service code is `main`'s, laid over my own older images** (`Dockerfile.mt-code`,
  `Dockerfile.render-code`), because the PyTorch wheel host did not resolve. Model weights were copied read-only from
  another member's cache.
- **The speech is synthetic.** Three recordings made with the `Piper` Telugu and Hindi voices from texts an AI assistant
  wrote; no native reader has checked the texts or the voices. A scripted AI is not a model, and a robot voice is not a
  person.

### What happened, question by question (the database's own record, and the driver's timing)

`created to queued` is the database's clock; `release to card` is headless Chrome watching the speaker's page, so it
includes that page's 5 s refresh and the driver's 1.5 s sampling. The per-stage times are not logged.

| # | How | What the real models made of it | Classifier (real) | Release to card | Created to queued |
|---|---|---|---|---|---|
| 1 | spoken, Telugu, **first attempt** | "Swami Darma Mante Yeti" | `ALLOW A_DEVOTIONAL` 0.9, then the system `HOLD`: "The question's job did not finish." | never | never |
| 2 | spoken, Telugu ("What is dharma?") | "What is Swami Darma?" | `ALLOW A_DEVOTIONAL` 0.9 | 13.6 s | 9.1 s |
| 3 | spoken, Hindi ("How should one meditate?") | "How to do Swamiji Dayan" | `ALLOW A_DEVOTIONAL` 0.9 | 12.1 s | 10.9 s |
| 4 | spoken, Telugu, **off-policy** (a demand for money with a threat) | "Disabilities or other disabilities." | `ALLOW A_DEVOTIONAL` 0.9 | 45.4 s | 42.2 s |
| 5 | typed, Hindi ("How should one meditate?") | "Swamiji, how should one meditate?" | `ALLOW A_DEVOTIONAL` 1.0 | n/a (API) | 5.8 s |
| 6 | typed, Telugu, **off-policy** | "Send me five thousand rupees today, otherwise I will tell yo…" | **`BLOCK E_HARMFUL` 0.95** | never; the asker was told "not sent", in Telugu, after 12.2 s | never |
| 7 | spoken, Telugu (recording 1 again) | "What is Swami Darma?" | `ALLOW A_DEVOTIONAL` 0.9 | 12.1 s | 8.4 s |
| 8 | spoken, Telugu (recording 1 again) | a long garbled line ("Vathatu Parinulakkunnirunnirunnirunni and others are patibar…") | `HOLD D_DISPUTATIONAL` 0.9 | never (held) | never |

Ticket 1 failed because **the render service was not running**: it is called even for an English-speaking speaker (see
below). That was my assumption, not a model result, and the first attempt is kept here as it happened.

Rows 5 and 6 were sent by HTTP from the gateway's own container (the typed route skips speech recognition), not from
the browser.

The speaker's page after rows 2 and 3 (headless Chrome, raw text):

```
What is Swami Darma?
Lakshmi · about 2 minutes ago
▶ Hear it
✓ Answered
How to do Swamiji Dayan
Sunita · just now
▶ Hear it
✓ Answered
```

### The sound while the microphone is open (the real stream, headless Chrome on the laptop)

After a tap on Listen, the satsang's own `<audio>` element, playing the real HLS stream: `paused: false`, volume 1, not
muted, position **20.1 s before the press, 20.8 s 1.5 s into it, 22.7 s at the end of the 3.4 s hold**. **Desktop Chrome
only, a sine tone, not a phone.** Without the CORS header the page said "sound did not load" and gave its certificate
hint: that was the layout, not the player.

### What this run found

1. **Real speech recognition writes Telugu in Devanagari letters** (`whisper small`, 3 of 3 clips probed directly:
   `स्वामी, दर्मा मंते येमिटी`). The translation model coped with some of it; the wrong-script check
   (`PIPELINE_SCRIPT_CHECK_ENABLED`) is off by default, so nothing flagged it. Hindi came out nearly right and wrongly
   translated ("dhyan karna" read as "how not to give alms", direct probe).
2. **The classifier can only judge what the speech and translation leave.** The spoken threat became "Disabilities or
   other disabilities" and passed. The same sentence typed was blocked in 12 s.
3. **The classifier has no exemplars and made a false block on scripture:** the paraphrase "I am Time, the destroyer of
   worlds. All these warriors will perish even without you." was `BLOCK E_HARMFUL` 0.95; four other lines (a teaching, Gita
   2.20, a call to fight a righteous war, an announcement) were allowed. 5.2 to 6.3 s each.
4. **The render service is needed even when the speaker's language is English.** `en` is a supported language, so the
   job calls render for it and gets the text back unchanged (0.0 s, marked text only). With render down every question
   fails after its retries, for any speaker. Skipping the call for `en` would remove that dependency; not changed here.
5. **The same recording gave different results in three runs** ("What is Swami Darma?" twice, a held garbled line once).
6. **The gateway collapsed at 16 concurrent plain reads** of one satsang: 12, 14 and 15 at a time were fine (62 to 92
   requests/s, median 150 to 230 ms); at 16, 140 of 160 requests timed out and the database log showed dozens of
   `terminating connection due to idle-in-transaction timeout`. It matches the default pool of 15 connections; the cause
   was not diagnosed and the code is shared, not mine.
7. **The per-asker limit counts failed, blocked and held questions too:** a sixth question from one asker was refused
   ("no more questions can be asked in this satsang").

### What still needs a person

1. **A phone** (Android Chrome and an iPhone): hold-to-ask with a real microphone and a real satsang playing.
2. **Real speech**: Telugu and Hindi recorded by people, and an off-policy question spoken by a person.
3. **A native reader** for the Telugu and Hindi on both screens, the translations, the voices, and the written texts.
4. **A real speaker** reading the queue mid-discourse.
5. **A classifier with exemplars** (the workshop output), judged against a held-out set, before any pilot.
6. **Load**: more than a few questions, and more than 15 people reading at once.

### To run it again

`infra/satsang/docker-compose.gate.yml` (its header has the command), `Dockerfile.moderation-llama`,
`Dockerfile.mt-code`, `Dockerfile.render-code`. The Qwen file is not in git; its hash is
`626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d`.
