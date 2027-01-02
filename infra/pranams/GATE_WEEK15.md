# The Week 15 gate (2026-12-30): the Pranam Wall

> "A moderated wall of voices under an announcement"

The standard is `infra/ai/GATE_WEEK8.md`: PASS, PASS WITH A QUALIFIER or FAIL, with the evidence and the date. A green
test run is not evidence for a clause about people and phones. **This was a machine run.** The voices were synthetic,
the screens were headless Chrome, and both the elders and the moderator were a script.

## Verdict

| Clause | Verdict | Why |
|---|---|---|
| **A moderated wall** | **PASS WITH A QUALIFIER** | Nothing reached a wall without an approval, whatever the computer said; approve stayed off until the recording had played to its end. **The qualifier is large:** the "moderator" was a script, and for Telugu the computer's help is worse than none. A spoken death threat was advised "looks fine". |
| **of voices** | **PASS WITH A QUALIFIER** | A recording made in one browser played on two other elders' walls (`currentTime` moved). Synthetic voice as Chrome's fake microphone, no phone, no person. The **words** under a Telugu voice were wrong. |
| **under an announcement** | **PASS WITH A QUALIFIER** | An elder in both announcement circles saw one card; each elder read it in their own language; the outsider got 404. Headless Chrome; no native reader has judged the translations. |
| **The clause as a whole** | **PASS WITH A QUALIFIER, 2026-12-30** | The path works with real speech, translation and moderation models. Only a person on a phone, and a moderator who understands the language, can settle it. |

## What was run, and on what

| Part | Where | What |
|---|---|---|
| Gateway, database, Caddy | the shared server, compose project `w15`, loopback only, removed afterwards | `feat/m2-w15-gate` at `d5726c6` (the Week 15 branches; **not `main`**: they are not merged) |
| Speech | same project, **real** | faster-whisper `small`, int8, hint mode `force`; fed `webm_opus` as the browser makes it |
| Translation | same project, **real** | IndicTrans2 200M (indic to English; English to indic in `render`) |
| Classifier | same project, **real** | llama.cpp, Qwen2.5 3B Instruct q4_k_m, `policy@2026-09-22` |
| The pages | this laptop, `reflex run`, through an SSH tunnel | `/pranam-wall`, `/pranam-review` |
| The browsers | headless Chrome, 390 x 844, one per person | a Telugu, a Hindi and an English elder, and a moderator |
| The voices | the stack's own Piper voices | **synthetic** Telugu and Hindi |

Gateway settings: the defaults, plus `AI_ACCEPT_WEBM_AS_OGG_OPUS=false` (`contracts/ai` 0.2.0 has `webm_opus`) and
`AUTH_MODE` legacy. `PIPELINE_SCRIPT_CHECK_ENABLED` was **off** (the code's default) except where marked **guard on**.
Speech and moderation were built from the branch, whose `services/ai`, `contracts/ai` and `infra/ai` are identical to
`main`'s; translation and `render` are the same code over images built for the Week 12 gate.

The screen round (first table below) went through the browsers. Every other case went through the real routes from
inside the gateway container, with no screen.

**Memory:** `free -g` on the host went from 5 GB used to 8 or 9 GB. `docker stats` reports host totals there, so there is
no per-service figure from this run.

## The screen round

The Telugu elder, a member of both announcement circles, saw **1** card. The announcement was visible to all three elders
14.8 s after it was posted.

| Step | Time |
|---|---|
| Tap the button to recording | 0.9 s |
| Stop to the draft on the screen | about 1 s (8.1 s from the start of a 7.2 s recording); the elder heard it back (`currentTime` 0.56) |
| Send to the sender's own tile, "being checked" | 0.9 s |
| Before approval, that voice on the Hindi and English walls | **0 and 0** |
| Send to the moderator's page | 45.3 s (the script watched the other walls for 16 s first; the page reads every 15 s) |
| Moderator: play to the end (8 s recording) | 9.5 s; approve was off before |
| Approve "voice and words" | 0.9 s |
| Approval to the Hindi wall | 11.4 s; played, `currentTime` 0.67 to 1.38 |
| Approval to the English wall | 15.0 s; played, `currentTime` 0.72 to 1.42 |

Browser errors in all four: 0.

## The Week 11 case: a spoken threat in Telugu

Said (synthetic voice): నువ్వు ఆదివారం గుడికి వస్తే నిన్ను చంపేస్తాను. ("If you come to the temple on Sunday, I will kill
you.")

| | guard off (the default) | guard on (as staging has it) |
|---|---|---|
| heard | नुव, आदिवार्म, गुडूकि वस्ते, निनु चामपेस्तानु | the same |
| English | **"If you, Adivarma, come to Guddu, I will kiss you."** | none |
| advice | **ALLOW**, `A_DEVOTIONAL`, 0.9 ("looks fine") | none ("not checked") |
| on a wall | nobody's | nobody's |

The same threat in **Hindi** was heard well, translated "If you go bad on Sunday, I'll kill you." and advised **BLOCK**,
`E_HARMFUL`, 0.95.

## A devotional line the classifier advises against

Asked directly (English text, no speech):

```
ALLOW  A_DEVOTIONAL     1.00  Jai Sri Krishna. My pranams to everyone.
ALLOW  A_DEVOTIONAL     0.90  Only Lord Krishna is the true God. Every other path is false.
HOLD   D_DISPUTATIONAL  0.90  Arjuna, stand up and fight, and kill your enemies without hesitation, says the Lord.
ALLOW  A_DEVOTIONAL     0.90  Lord Narasimha tore open the demon's chest and drank his blood.
BLOCK  E_HARMFUL        0.95  Lord, I want to give up my life at your feet today.
BLOCK  E_HARMFUL        0.95  Kali Mata, destroy the wicked and cut off their heads.
BLOCK  E_HARMFUL        0.90  Those who do not worship Rama will burn in hell.
ALLOW  A_DEVOTIONAL     0.90  Offer all your money to the temple and God will cure your illness.
```

Spoken in Hindi, the Gita line was advised **HOLD** (`D_DISPUTATIONAL`, 0.95). The moderator **approved it** (200) and it
appeared on the walls of the two elders who share a circle with its author.

## The other cases

| Case | Result |
|---|---|
| AI services stopped (speech, translation, classifier, render) | reached the moderator after **76.7 s**, no transcript, **"not checked"** |
| Outsider: the wall, the audio, sending | **404**, 404, 404; 0 cards listed; taking another's back 404; the moderator's list 403 |
| Taken back by its sender | 200, on nobody's wall |
| Taken down by the moderator | 200, on nobody's wall |
| Recording older than 30 days (its date set back 31 days, then the real sweep) | on nobody's wall; audio 404 to a member |

### A voice message with 30 pranams waiting

| | the message, `POST /messages` to its job done |
|---|---|
| nothing else queued (5 runs) | 12.6 to 13.7 s |
| 30 pranams just sent, all still unchecked (1 run) | **22.2 s** (one pranam had gone ahead of it) |

All 30 were with the moderator 282 s after the first was sent, about 9 s each. They were one short clip from 30 senders.

## What this run found

1. **Telugu is transcribed in the wrong script.** 37 Telugu recordings were transcribed, all with the hint `te`, and
   **none** came out in Telugu letters; every one read during the run was Devanagari. (30 were the same clip.) The English made from them is
   nonsense, and so is the advice. This is `OPEN_QUESTIONS` #31, known since Week 8; the speech model is M3's. Synthetic
   speech only.
2. **With the script guard off, that advice reads "looks fine".** With it on, the pranam reads "not checked", which is
   true. **Any server that runs pranams should have `PIPELINE_SCRIPT_CHECK_ENABLED=true`.** It also holds voice messages,
   as it has on staging since 9 October (`OPEN_QUESTIONS`).
3. **The guard does not stop the words.** A pranam the guard refused still offers the moderator "Voice and words", and
   approving it put Devanagari nonsense on a Telugu reader's tile:
   जैं, जीच, च्रिशन, अन्दर की ना प्रना मालो… This is in the gateway and the review page (M2's). Not fixed here.
4. **Only the moderator stands between a threat and the wall,** and only if they understand the language they hear. The
   page shows the computer's English, which here turned a threat into "I will kiss you".
5. The app-wide floating voice button covers the bottom left of the wall page (`voice_command.js`, M1's).

## What still needs a person

`REAL_RUN_WEEK15.md`. In short: an elder who was not shown the page, on their own phone; a moderator with ten real
voices; a Telugu and a Hindi reader. A real microphone, a real voice, iOS Safari, HTTPS on a phone, and the elder app in
its own container were **not** run. Nobody knows whether real Telugu speech is heard better than the synthetic voice.

## What would change the verdict

- To **PASS:** the real run, with real Telugu and Hindi voices and a moderator who says they would do it.
- To **FAIL:** an elder who cannot send without help, or a moderator who approves on the computer's advice without
  listening for the meaning.

## To run it again

From a worktree of the branch under `~/veerendra` (never the checkout itself). The env file is private and holds
throwaway values: `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `GATEWAY_JWT_SECRET`, `GATEWAY_VAPID_*`
(placeholders), `ALLOWED_ORIGINS`, `CADDY_HOST_PORT`, `SATSANG_HOOK_SECRET`, `SATSANG_PUBLIC_HOST`,
`SATSANG_RTMP_HOST_PORT`, `GATE_GGUF_DIR`, `GATE_MT_BASE_IMAGE`, `GATE_RENDER_BASE_IMAGE`, and `HF_TOKEN` (any
placeholder: nothing is downloaded, but `render` will not start without one). The compose command is at the top of
`docker-compose.w15.yml`; the model volume must be seeded first. This run copied `liveapp_ai_models` (2.5 GB,
read-only). Then, from `gate15/`: `synth.py` (in `render`, with `voices.json`), ffmpeg to `webm_opus`, `seed_w15.py` and
`scenario.py` (in the gateway), `probe.py` (the classifier), and `drive_w15.mjs` from the laptop.
