# Design decisions — `contracts/ai/` and `services/ai/mock/`

Decisions I made unilaterally while these were unblocked-but-unreviewed. Anything
here is a candidate for "why did you do it this way" in PR review — that's the
point of writing it down before the meeting, not after.

## 1. Language code standard: BCP-47, not any model's native code

`LanguageCode` uses BCP-47 primary subtags (`en`, `hi`, `te`) as the **wire**
contract. This is not what any of the four models natively speaks:

- faster-whisper uses its own short codes (mostly BCP-47-like, but not
  guaranteed for every language).
- IndicTrans2 uses FLORES-200 codes (`eng_Latn`, `hin_Deva`, `tel_Telu`).
- Indic-TTS/VITS uses per-voice model ids, not language codes at all.

So a per-model mapping table is genuinely required regardless of which standard
the contract picks — there is no standard all four models agree on. Given that,
the contract should speak the standard the *client* already knows (BCP-47 is
what HTTP `Accept-Language`, browsers, and most chat UIs use), not leak any one
model's internal vocabulary into the interface. The mapping
(`LanguageCode -> model-native code`) is Week 2 service-layer work, one function
per model family, not part of the contract. If IndicTrans2 is swapped for a
different MT model later, or Indic-TTS for a different TTS engine, the contract
does not change — only the mapping table does.

## 2. Enum, not a bare string, for language and every other closed set

`LanguageCode`, `AudioFormat`, `ModerationLabel`, `ModerationAction`,
`DegradedReason`, and `ErrorCode` are all closed Pydantic enums, never plain
`str` fields. A typo (`"telugu"` instead of `"te"`) fails validation at the
contract boundary instead of silently mis-routing a message three services
downstream. The cost is that adding a value later is a contract change, not a
config change — see Open Questions on how the team wants to handle that for
Tamil/Kannada.

## 3. Tamil and Kannada are not in the enum

Per the brief: stretch goals must not be assumed anywhere. The most literal way
to guarantee that is to make it impossible to construct a request or response
that claims Tamil/Kannada support — they are absent from `LanguageCode`, not
present-but-flagged. Downstream code that does `LanguageCode.TELUGU` etc. can't
accidentally reference a language that isn't shipped. Cost: adding `ta`/`kn`
later is additive for producers (old code still validates) but breaks any
consumer doing exhaustive `match`/`if-elif` chains over the enum without a
fallback branch — flagged in Open Questions.

## 4. Envelope is a standalone proposal, not a base class

`contracts/ai/envelope.py` exists so my own tests and the mock server can
round-trip a realistic message shape without a real gateway existing yet, but no
request/response model here imports it, subclasses it, or is validated against
it. The gateway owner defines the real envelope; my payloads are designed to
nest inside whatever that turns out to be. `test_payload_modules_do_not_import_envelope`
in `test_contracts_envelope.py` enforces this mechanically so it can't drift by
accident as the contracts evolve.

## 5. `contract_version` lives on every top-level payload, not on nested objects

`VersionedModel` (stamping `contract_version`) is the base for every
request/response/decision/error, but *not* for nested value objects
(`AudioRef`, `StageTiming`, `DegradedMode`, `RenderResult`). A `RenderResult`
inside a `RenderResponse` doesn't need its own independent version stamp — it's
never validated or transmitted on its own, only as part of its parent. Versioning
every nested object would be noise without adding any information a consumer
could act on differently.

## 6. `DegradedMode` is per-`RenderResult`, not just top-level on `RenderResponse`

`RenderRequest` fans out to multiple target languages in one call. If TTS is
skipped for Telugu under VRAM pressure while Hindi succeeds fully, a single
top-level `degraded` flag can't express that — the caller would have to guess
which language(s) are affected. Each `RenderResult` carries its own `degraded`;
`RenderResponse.degraded` is kept too, as a cheap "did anything in this batch
degrade" check for callers who don't need per-language granularity.

## 7. `RenderRequest.target_languages` dedupes silently instead of rejecting

Originally spec'd as reject-on-duplicate; changed to dedupe-preserving-order on
explicit instruction. Rationale: the caller assembling target languages for a
circle (e.g. from receiver profiles) may easily produce duplicates without it
being a caller bug worth failing the whole request over — two receivers who both
prefer Hindi is a normal case, not malformed input.

## 8. No confidence→action threshold enforced in the schema

`ModerationDecision.action` (`ALLOW`/`NUDGE`/`HOLD`/`BLOCK`) is independent of
`label` and `confidence` at the type level — nothing in the schema forces
`confidence < X` to imply `action == HOLD`. That threshold is a policy decision
tied to `policy_version`, which the brief says changes weekly; hardcoding it in
Pydantic validation would mean a schema change (and a `contract_version` bump)
every time the policy prompt is tuned. Enforcement belongs in the service layer,
versioned by `policy_version`, not in the wire contract.

## 9. `nudge_text`/`nudge_language` are separate fields from `rationale`

`rationale` is English, written for moderators/ops reading logs. `nudge_text` is
sender-facing and must be in the sender's own language — conflating the two
would force a choice between an English-only audit trail and an English-only
(unreadable) nudge for an elder user. Both fields default to `None` when no
nudge is produced (`ALLOW`/`BLOCK` decisions).

## 10. Audio is a reference (`AudioRef`), never inline bytes

Week 1 has no gateway and no blob storage. `AudioRef.uri` is an unconstrained
string today (a local file path in the mock server, `s3://...`-shaped in the
fixture examples) because there is no agreed storage layer yet to validate
against. This is intentionally loose — see Open Questions, this is the one most
likely to need a real format constraint once storage is decided.

## 11. Root-level files created out of necessity, not convention

Nothing existed before this work: no `CLAUDE.md`, no `contracts/` directory, no
packaging config anywhere in the repo. To keep `services/ai/` and `contracts/ai/`
testable completely standalone (per the brief) without creating any file inside
another member's future directory, `contracts/` and `services/` are left as
PEP 420 namespace packages (no `__init__.py` at those levels) and all tooling
config (`pyproject.toml`, `.gitignore`, `conftest.py`) lives inside `services/ai/`
only. No root-level `pyproject.toml`, `pytest.ini`, or `.gitignore` was created.
The one file touched outside my two owned directories was moving the repo itself
from `Documents/SatSandesh` to `Projects/SatSandesh` before any other member's
directories existed — flagged here for visibility, not something to defend in
review of the contracts themselves.

## 12. Hindi Piper voice swapped from `pratham` to `rohan` — avoids the CC BY-NC-SA restriction entirely

Originally flagged in `docs/RENDER_ENVIRONMENT_SPIKE.md` and PR #78: the
default Hindi voice, `hi_IN-pratham-medium`, is trained on AI4Bharat's
`indicnlp_corpus` under CC BY-NC-SA 4.0 (non-commercial, share-alike).
`hi_IN-priyamvada-medium` uses the same corpus under the same license, so it
wasn't a fix. `hi_IN-rohan-medium` is trained on IIT Madras's IndicTTS
"Hindi Mono Male" data instead, under IIT Madras's own EULA, which is
commercially permissive (requires retaining IIT Madras's copyright notice on
redistribution, no NC restriction).

**Decision:** switched `RENDER_VOICE_HI`'s default to `hi_IN-rohan-medium`.
Passed the same human intelligibility check `pratham` went through (two
Hindi test phrases, confirmed acceptable by the project owner). This removes
the non-commercial restriction entirely rather than scoping around it — it
stays correct even if the project moves beyond the capstone or gets a public
Apache-2.0 release (the Month-3 exit gate). `NOTICE` carries the required
IIT Madras attribution for both `rohan` (Hindi) and `maya` (Telugu, same
IndicTTS source, which was missing the same notice until this change).

`hi_IN-pratham-medium` is no longer used anywhere in this service.

## 13. ASR hardening: no-speech guard (IndicConformer), optional RNNoise denoise, Whisper VAD

**Evidence (Part A, IndicConformer 600M, run offline from the cached weights):** on 3 s of
digital silence and 3 s of white noise the model returns non-empty text in CTC mode
(silence: te `అ`, hi `అ है`; noise: te `అ`); RNNT mode and a 2 s 440 Hz tone returned empty
text. CTC has no "no speech" output, so silence/noise can decode to a stray token. The
full table is in the PR description.

**Decisions:**
- **IndicConformer gets a pre-inference no-speech guard**
  (`speech_indicconformer/no_speech.py`): whole-clip RMS < 0.003, or averaged spectral
  flatness > 0.5, returns `text=""` with `detected_language` set to the caller's hint
  (empty text is valid in `TranscribeResponse`; the language is still required). Pure
  numpy, no new dependency, no model. Deliberately conservative: it only catches input that
  cannot be speech. Checked against the 15 local bake-off recordings: only one was gated, a
  loud broadband noise file (flatness 0.65). `ASR_NO_SPEECH_GUARD=off` disables it; thresholds are `ASR_NO_SPEECH_MIN_RMS` / `ASR_NO_SPEECH_MAX_FLATNESS`, and each gated clip is logged. A
  Silero/VAD-based gate would be stronger on noisy speech-free audio; not added, because it
  means a new dependency for a case no one has measured yet.
- **Denoise is optional and off by default** (`ASR_DENOISE=off|rnnoise`), shared by both
  services via `speech/denoise.py` (IndicConformer re-exports it, as it does the decode
  helpers). RNNoise only runs at 48 kHz, so audio goes 16k → 48k → RNNoise → 16k with a
  small numpy FIR resampler (no scipy/soxr). `pyrnnoise` is the optional `denoise` extra,
  imported lazily; an enabled-but-missing extra fails at startup, not per request. A denoise
  error at request time falls back to the original audio. Pipeline order:
  **denoise → no-speech guard → ASR**. When denoise runs, the response gets an extra
  `denoise` stage timing (absent when off, so existing consumers see no change).
  Off by default because denoisers can hurt ASR on clean audio; `tools/denoise_ab.py`
  exists to measure that per recording before anyone turns it on.
- **faster-whisper** now transcribes with `vad_filter=True` and
  `condition_on_previous_text=False`, and drops segments with `no_speech_prob >
  ASR_NO_SPEECH_THRESHOLD` (0.6) **and** `avg_logprob < -1.0` (both, as in Whisper's own
  skip rule). `ASR_VAD_FILTER=false` restores the old behaviour.

**Not decided:** whether `rnnoise` should become the default. That needs a Telugu/Hindi
A/B on real noisy recordings, which this change does not have.


## 14. ASR language: auto-detect restricted to en/hi/te; hint override ships off

**Problem (#134):** with no `language_hint`, faster-whisper auto-detected any of its ~99
languages and picked `nn`/`si`/`ur` for Indian-accented speech. The app then answered
`UNSUPPORTED_LANGUAGE` and the gateway held the note.

**Decisions:**
- **No hint:** the engine calls `WhisperModel.detect_language` (faster-whisper 1.2.1 returns
  `(best_language, best_prob, [(code, prob), ...])`, codes already stripped of `<|..|>`),
  keeps only `en`/`hi`/`te`, takes the highest-probability one, and transcribes with that
  language passed explicitly. Detection alone can no longer produce `UNSUPPORTED_LANGUAGE`.
  Probabilities are not renormalised over the three; the full top-3 and the supported three
  are logged at INFO for staging debugging.
- **A hint outside en/hi/te** is still `UNSUPPORTED_LANGUAGE`: that is the caller's error,
  not something to guess around.
- **`detected_language` stays truthful:** the hint when it was forced, otherwise the language
  actually decoded.
- **`ASR_HINT_MODE=force|tiebreak`, default `force`.** `force` is today's behaviour (no
  detection pass, so no extra latency). `tiebreak` decodes the declared language unless
  another of the three is more probable by more than `ASR_HINT_OVERRIDE_MARGIN` (default
  0.5, a probability gap in [0, 1], validated at startup). It costs one extra encoder pass.

**Why `tiebreak` ships off:** a forced hint decodes English speech as invented Hindi words
(Kshitiz's second run on #134), so `force` is demonstrably wrong for a mislabelled clip.
But the default stays `force` until there are measurements: how often Whisper-small
mis-detects real Telugu/Hindi (it can rank `en` above the true language on accented or noisy
speech, so `tiebreak` could override a correct hint), what margin separates the cases, and
the latency of the extra pass. 0.5 is a conservative guess, not a measured value. Changing
the default needs a labelled en/hi/te set run through both modes.

**Out of scope:** `speech_indicconformer` needs a hint and cannot detect; it is unchanged.

## 15. Demo console records in the browser as a 16 kHz PCM16 WAV, not MediaRecorder

**Context:** the demo console needs the audience-facing laptop's own microphone, not the console PC's. `MediaRecorder` is the obvious browser API, but it produces webm/opus, and `contracts/ai/common.py` `AudioFormat` carries only `wav_pcm16`, `ogg_opus` and `mp3`. There is no `webm_opus`.

**Decisions:**
- The page captures raw samples (`getUserMedia` + AudioWorklet, ScriptProcessor fallback), downsamples to 16 kHz mono and encodes a PCM16 WAV in JavaScript. The console validates the header and writes it where the existing `/pipeline/transcribe` already reads, so the ASR contract and services are unchanged.
- The console has its own render port (`DEMO_RENDER_PORT`, default 8006) and never imports render's `Settings` (it raises without `HF_TOKEN`). Demo ports: ASR 8002, MT 8004, console 8005, render 8006. The launcher sets `ASR_PORT=8002` because IndicConformer defaults to 8004 (MT) and render to 8005 (console).
- Rendered audio is served only for names matching `^render-[0-9a-f]{32}-(te|hi)\.wav$` that resolve inside the render output directory.

**Not decided:** adding `webm_opus` to the contract (would let the gateway accept browser recordings directly, but needs an ffmpeg decode path and is outside this change).


## 15. Demo console: English speech goes to its own faster-whisper service; an English reply is text only

**Context:** the console only handled Telugu and Hindi. English speech needs an ASR, and English is already the MT pivot.

**Decisions:**
- English notes are routed by the declared speaker language to a separate `speech.app` (faster-whisper) child on :8007, not by swapping the model behind :8002. IndicConformer and faster-whisper keep their own ports, so a failure of one leaves the other working. The console's routing is one function, `asr_upstream_for`, mirroring the gateway's per-language transcribe URLs.
- An English note skips MT: the transcript is the pivot. `POST /pipeline/translate` with `en` returns the text with `skipped: true` and calls nothing.
- An English reply does not call render. Render only translates into, and has voices for, Telugu and Hindi, and `RenderResult.audio` is required. The console speaks it itself with the Windows built-in voice (`demo_console/english_tts.py`, `--en-voice windows|off`, WAV in a gitignored `_audio/`, own strict name whitelist). This is a **demo-only, Windows-only** stopgap, not a product decision: the product needs a licensed Piper English voice in render, a separate task. When the voice cannot run, the reply is text only with a degraded marker `NO_ENGLISH_VOICE`, never an error.
- With `--asr whisper` (fallback as the main ASR) that service also serves English; no second whisper is started.
- The page language is client-only and independent of the speaker language. All page text is in `static/i18n/{en,te,hi}.json`; te/hi are unreviewed and listed in `NEEDS_NATIVE_REVIEW.md`.

**Not decided:** the product English voice (licence and voice choice); whether the launcher should default to starting five processes on a machine with less than ~8 GB free (the demo measured about 5.5 GB working set).


## 16. MT pivot: bounded output length, n-gram repeat block, and a repetition flag

**Context:** on a garbled Telugu ASR transcript of 192 characters, `/v1/pivot` returned 651 characters in which one phrase repeated until the generation cap (a decoder loop). That call took 13.8 s to 22.5 s on two runs, against 6.2 s to 6.5 s for a 138-character input, which inflates the Telugu p90. The old call used `max_length=256` for generation, `num_beams=5` and no repetition control.

**Decisions** (all in `services/ai/mt/`, contract unchanged):
- Output cap: `max_new_tokens = min(MT_MAX_LENGTH, ceil(input_tokens x MT_MAX_NEW_TOKENS_RATIO) + MT_MAX_NEW_TOKENS_MARGIN)`, defaults 2.0 and 16, replacing the fixed `max_length` in `generate()`.
- `no_repeat_ngram_size`, env `MT_NO_REPEAT_NGRAM_SIZE`, default 8 (0 = off). 4 was tried first and changed 4 of the 20 FLORES sample outputs (legitimate repeats such as "men's Standing Super-G" were blocked), so it was softened; 8 changed none of the 20 and ended the loop on the garbled input.
- Post-check `find_repeated_phrase` (`guards.py`): a phrase of 1 to 8 words repeated back to back `MT_REPEAT_MIN_REPEATS` (default 3; a single word needs one more) times. A hit is reported through the existing `degraded` field: `active=true`, `reason=none`, `detail="repetition_detected"`. `DegradedReason` has no repetition member and adding one is a contract change, so `reason` stays `none`. The text is not altered. The gateway does not read pivot's `degraded` today.

**Not verified:**
- Translation correctness. The English before and after was compared by eye on the author's machine only, not by a bilingual reader, so "better" is not established; only "no longer loops" and "the 20 FLORES outputs did not change" are.
- Real clip text is not in the repo; the tests use a synthetic repeated phrase and a mocked model.
- The ratio of 2.0 is a guess for Telugu and Hindi into English, checked on three inputs and 20 sentences, not tuned on a corpus. A long, valid translation that needs more than 2x the input tokens would be cut short.
- Speed: the one garbled input went from 22.5 s to 4.5 s (older run 13.8 s), but this is single runs on one machine, not a latency measurement.

**Not decided:** whether the gateway should act on `repetition_detected` (retry, drop the pivot, or hold the message); a dedicated `DegradedReason` for it (contract change).


## 17. `asr_compare` scoring: NFC + punctuation-strip, code-point CER, no digit conversion

`tools/asr_compare.py` can score engines against a `references.csv` (`--refs`, `--audio-dir`).
Choices that change the numbers:

- **Normalisation is deliberately thin:** NFC, punctuation (Unicode `P*`, so danda included) to
  space, apostrophes dropped, whitespace collapsed, casefold for English only. Digits are not
  converted between scripts and nothing is spelling-normalised: converting would hide real
  engine differences (a model that writes `123` for a spoken Telugu number is making a choice
  we want to see), and any spelling-variant table would be our guess about Telugu/Hindi
  orthography. The cost: reference typing style leaks into the score (see the README).
- **CER counts Unicode code points after NFC, not grapheme clusters.** No new dependency, and
  stable across Python versions, but a Telugu conjunct is several units, so Indic CER is not
  comparable with Latin CER.
- **Non-speech clips (`ns_*`) are not averaged.** An empty reference makes WER undefined, so
  they are counted as `empty ok` / `hallucinated` per engine instead of being given a number.
- **Averages are unweighted per clip, per language and per denoise variant**, and clips with
  no reference are excluded and counted, so a missing row can never look like a perfect score.
- **Models reload per language** when a folder mixes languages (the loaders take the language at
  load time); simpler than changing the engine interface, and it only costs load time.


## 18. Default IndicConformer decoder for te/hi: RNNT

**Status: Proposed (needs team review).** Not implemented: no setting, compose file or code
changes in this entry. (Note: this file already has two entries numbered 15; this is the next
number after the highest, 17.)

**Proposal:** run IndicConformer in RNNT mode, not CTC, as the default for Telugu and Hindi.
Today the default is CTC (`DECODE_MODE`, `services/ai/speech_indicconformer/settings.py`),
chosen for speed only.

**Latency (from `docs/AI_LATENCY_REPORT.md`):**
- ASR p50: about 1.6 s (CTC) vs about 2.7 s (RNNT).
- End-to-end p90: te 12.50 s (CTC) vs 12.98 s (RNNT); hi 11.74 s (CTC) vs 12.63 s (RNNT).
- The 10 s end-to-end target is already missed with either decoder, so this choice does not
  decide whether the target is met.

**Accuracy evidence (weak, read with the caveats):**
- Both decoders transcribed the same 9 clips: 6 Telugu and 3 Hindi, one speaker, 8 kHz source
  audio upsampled to 16 kHz.
- The A/B text was generated blind, but the key was visible to the author when judging, so the
  judgement is not independent.
- The comparison was made by the author only. It has NOT been reviewed by native Telugu or
  Hindi readers.
- Observed: in several clips (Telugu and Hindi) CTC had spurious or doubled vowel marks,
  dropped characters and some garbled words. RNNT was cleaner on those clips and about the
  same on the rest.
- This is a small sample and a non-native judgement. No WER/CER was measured.

**Cost accepted:** about 1 s more ASR time per voice note.

**Known issue, not understood:** on one older noisy Telugu clip RNNT returned an empty
transcript. It is repeatable. The response was HTTP 200 and inference ran, so it is not the
no-speech guard (see entry 13). CTC returned a garbled sentence for the same clip. The cause is
inside the remote model code (`trust_remote_code`), which is not in this repo. The response does
not mark the empty result (`degraded` is always `ok`). The gateway holds an empty transcript
for a person ("No speech was recognised in the voice note."), so the note is not delivered
automatically. Entry 13 already records the opposite behaviour on silence and white noise:
CTC returns stray tokens where RNNT returns empty.

**Proposed, NOT implemented:** when RNNT returns empty text, fall back to CTC, but only if the
CTC text is long enough to look like speech, and report it as `DegradedReason.model_fallback`.
Risk: CTC emits stray tokens on true silence, so the length check has to hold; its threshold is
not chosen. Whether CTC can run in the same service process as RNNT is not verified (today
`DECODE_MODE` is per process, so it may need two processes).

**Not verified:**
- How often RNNT returns empty on real notes.
- Other speakers, noisy audio, elder speech.
- Any WER/CER measurement against references.
- Native Telugu/Hindi reader judgement.
- Whether CTC can run in the same service process.

**Follow-ups (not in this PR):**
- Set the default decode mode where it is configured (service settings, infra compose).
- M2 to confirm gateway routing.
- Measure the empty-result rate.
- Get native readers to confirm the accuracy comparison.

### Follow-up measurements (23 Dec 2026)

The text above is unchanged. These measurements partly answer its **Not verified** list (the
empty-result rate, WER/CER against references, noisy audio); they do not settle it, and the
status stays **Proposed**.

**What was run:** `services/ai/tools/asr_compare.py` (the empty-transcript counts were added in
#259), `indic-ctc` vs `indic-rnnt`, on:
- FLEURS test clips: 20 Telugu and 20 Hindi (CC BY 4.0), read studio speech;
- the author's 6 phone-quality recordings (3 Telugu, 3 Hindi);
- the 1 old noisy Telugu clip from the known issue above.

**Empty results:**
- RNNT: 1 of 24 Telugu clips (the old noisy recording), 0 of 23 Hindi clips.
- CTC: 0 empty on every clip.
- Noisy runs: 0 of 80 noisy clips per decoder came back empty, at 10, 5, 0 and -5 dB. Added
  white noise does not trigger it.
- Cause on the one recording: unknown. How often it happens on real voice notes: unknown.

**Clean read speech** (20 clips per language), mean WER / CER:

| Language | CTC | RNNT |
|---|---|---|
| hi | 9.3% / 2.7% | 8.3% / 2.7% |
| te | 19.1% / 7.8% | 18.9% / 7.6% |

On clean speech the two decoders are about equal.

**Noisy speech** (the first 10 clips per language; seeded white noise, one noise draw per clip),
mean WER, CTC -> RNNT:

| Noise level | hi | te |
|---|---|---|
| 10 dB | 14.2 -> 12.3 | 14.7 -> 13.1 |
| 5 dB | 19.0 -> 17.2 | 19.8 -> 17.3 |
| 0 dB | 25.1 -> 24.1 | 27.5 -> 24.5 |
| -5 dB | 39.8 -> 32.7 | 50.5 -> 44.2 |

RNNT has the lower mean WER in all eight cells. On characters the picture is mixed in Telugu: at
0 dB CER is 8.2% for RNNT and 8.0% for CTC, and at -5 dB it is 26.0% for RNNT and 24.5% for CTC,
so RNNT is slightly worse on characters there. In Hindi RNNT is equal or better on characters at
every level.

**Limits, in plain words:**
- This is read studio speech, not elders and not real voice notes.
- The noise is artificial white noise, not the noise of a home or a street.
- There are only 10 clips per noise cell, so a difference in a single cell may be chance.
- The noisy set (10 clips) is easier than the 20-clip clean set, so the noisy and clean
  numbers must not be compared with each other.
- The references are the dataset's normalized text, so the absolute Telugu WER is probably
  inflated by spelling conventions (see entry 17). Compare the decoders with each other, not
  the number with any target.
- No native Telugu or Hindi reader has judged any of this.

**Conclusion:** RNNT is no worse than CTC on clean speech and has the lower word error in noise.
The cost is about 1 s more ASR per voice note (see the latency report above). This data does
not justify the CTC fallback proposed above for empty RNNT results: one empty result in 47
clips, on a recording that was already known. Add a counter for empty transcripts in the
service during the pilot instead, so the real rate is measured before building a fallback.

## 19. `webm_opus` added to `AudioFormat`; contract 0.1.0 -> 0.2.0

Resolves the **Not decided** line of entry 15 (the demo console one): `contracts/ai/common.py`
`AudioFormat` now has `webm_opus`, which is what a browser `MediaRecorder` produces
(`audio/webm;codecs=opus`). Entry 15 is left as written; it was true when written.

- **Decode path:** both ASR services (`speech/`, `speech_indicconformer/`) send everything that
  is not `wav_pcm16` to `decode_via_ffmpeg`, so `webm_opus` uses the same path as `ogg_opus` and
  `mp3`. That function passes no input-format flag to ffmpeg, so ffmpeg probes the bytes: the
  declared format is not trusted. WebM sent under an old `ogg_opus` label still decodes.
- **Why a version bump:** the rule in `contracts/ai/common.py` is "bump when any field is added,
  renamed, retyped or removed". An enum member is a new allowed value, so it is bumped as well.
  Additive: every 0.1.0 payload still parses. `OPEN_QUESTIONS.md` #8 (semver or flat string) is
  still open; this does not answer it.
- **`contract_version` is not checked by anything:** it is a plain `str` on `VersionedModel`,
  with no exact-match or major-version comparison in the AI services, the mock or the gateway
  client. Callers that still send `0.1.0` keep working.
- **Not changed here:** the gateway stopgap `AI_ACCEPT_WEBM_AS_OGG_OPUS` stays until this
  merges; turning it off is a separate gateway change.
- **Not verified:** real browser recordings (tests remux a small Opus file into WebM), other
  speakers, and Safari/Firefox container variants.
