# AI latency report

Generated 2026-12-16T10:00:31+00:00 by `services/ai/tools/latency_report.py`.

## Machine

|  |  |
|---|---|
| CPU | Intel(R) Xeon(R) CPU E5-2620 v4 @ 2.10GHz |
| Logical cores | 16 |
| RAM | 31.2 GB |
| OS | Linux-5.4.0-152-generic-x86_64-with-glibc2.41 |
| Python | 3.11.16 |
| Thread / speed env vars (this shell) | none set |

The thread settings are those of the shell that ran this tool. The services were started separately; they only share them if they were started from the same shell.

## Method

Client-side timing of the real services over HTTP, one request at a time, the way the gateway calls them: ASR (`/v1/transcribe`), then the MT pivot (`/v1/pivot`) on that ASR's own transcript, then render (`/v1/render`) for the other two languages of {en, hi, te} in one request. Moderation was not run.

- Runs: 5 per clip and chain, interleaved across clips.
- Clips (counts and durations only; no file names, no transcripts):
  - en: 3 clip(s), 20.1-28.2 s each, 71 s in total
  - hi: 3 clip(s), 23.8-28.3 s each, 80 s in total
  - te: 3 clip(s), 28.3-29.4 s each, 86 s in total
- ASR for te/hi: IndicConformer, decoder `both`; faster-whisper on the same clips was skipped (`--skip-whisper-compare`).
- English: faster-whisper; the pivot is a passthrough (not timed), then render.
- **Cold** = the first request this tool sent to that service URL. **Warm** = every later request to it, whichever language it carried, so a service already warmed by another language has no cold row. p50/p90 are over warm, successful calls only.
- Elapsed time is measured by this tool's own clock around the HTTP request. Failures and timeouts are listed with their elapsed time and are not in p50/p90.
- Render of the `en` target is text-only by design (there is no English voice), so a degraded flag on it is expected.
- The end-to-end total is the sum of the timed stages for one chain run.

Services used:

- `whisper` at `http://guna-lat-speech:8002`: faster-whisper-small-int8@1.2.1
- `indic-ctc` at `http://guna-lat-indic-ctc:8004`: ai4bharat/indic-conformer-600m-multilingual-onnx-ctc, decode_mode=ctc
- `indic-rnnt` at `http://guna-lat-indic-rnnt:8004`: ai4bharat/indic-conformer-600m-multilingual-onnx-rnnt, decode_mode=rnnt
- `mt` at `http://guna-lat-mt:8004`: ai4bharat/indictrans2-indic-en-dist-200M@indictranstoolkit-1.1.1
- `render` at `http://guna-lat-render:8005`: model version not reported

**Percentile caveat:** with few samples p90 is close to the worst value. With n=5 it is interpolated between the two largest values (60% of the way to the worst); read it as 'about the worst case seen', not as a stable tail estimate. Each table shows its n.

## Results by language and stage

### en

| chain | stage | ok / failed | cold (s) | warm n | p50 (s) | p90 (s) | max (s) | service-reported (s) | RTF |
|---|---|---|---|---|---|---|---|---|---|
| faster-whisper | asr | 15 / 0 | 3.86 | 14 | 3.97 | 6.05 | 6.18 | 3.97 | 0.19 |
| faster-whisper | pivot | passthrough | - | - | - | - | - | - | - |
| faster-whisper | render | 15 / 0 | - | 15 | 12.77 | 13.32 | 13.39 | 12.77 | - |

`service-reported` is the median `duration_ms` the service returned for warm calls (for render, the sum over the target languages). `RTF` = elapsed / audio duration, median over warm calls.

Service-reported `stage_timings` (median over warm calls):

| chain | stage | reported stage | median (s) |
|---|---|---|---|
| faster-whisper | asr | decode | 0.001 |
| faster-whisper | asr | inference | 3.968 |
| faster-whisper | asr | postprocess | 0.000 |
| faster-whisper | render | render.hi | 6.557 |
| faster-whisper | render | render.te | 6.282 |

### hi

| chain | stage | ok / failed | cold (s) | warm n | p50 (s) | p90 (s) | max (s) | service-reported (s) | RTF |
|---|---|---|---|---|---|---|---|---|---|
| IndicConformer CTC | asr | 15 / 0 | - | 15 | 1.58 | 1.66 | 1.75 | 1.57 | 0.06 |
| IndicConformer CTC | pivot | 15 / 0 | - | 15 | 3.61 | 4.38 | 4.40 | 3.60 | - |
| IndicConformer CTC | render | 15 / 0 | - | 15 | 5.68 | 6.09 | 6.17 | 5.68 | - |
| IndicConformer RNNT | asr | 15 / 0 | - | 15 | 2.62 | 3.02 | 3.31 | 2.61 | 0.10 |
| IndicConformer RNNT | pivot | 15 / 0 | - | 15 | 3.61 | 4.33 | 4.40 | 3.60 | - |
| IndicConformer RNNT | render | 15 / 0 | - | 15 | 5.48 | 5.92 | 6.17 | 5.48 | - |

`service-reported` is the median `duration_ms` the service returned for warm calls (for render, the sum over the target languages). `RTF` = elapsed / audio duration, median over warm calls.

Service-reported `stage_timings` (median over warm calls):

| chain | stage | reported stage | median (s) |
|---|---|---|---|
| IndicConformer CTC | asr | decode | 0.001 |
| IndicConformer CTC | asr | inference | 1.573 |
| IndicConformer CTC | asr | postprocess | 0.000 |
| IndicConformer CTC | render | render.en | 0.000 |
| IndicConformer CTC | render | render.te | 5.678 |
| IndicConformer RNNT | asr | decode | 0.001 |
| IndicConformer RNNT | asr | inference | 2.612 |
| IndicConformer RNNT | asr | postprocess | 0.000 |
| IndicConformer RNNT | render | render.en | 0.000 |
| IndicConformer RNNT | render | render.te | 5.477 |

### te

| chain | stage | ok / failed | cold (s) | warm n | p50 (s) | p90 (s) | max (s) | service-reported (s) | RTF |
|---|---|---|---|---|---|---|---|---|---|
| IndicConformer CTC | asr | 15 / 0 | 1.44 | 14 | 1.61 | 1.79 | 2.33 | 1.60 | 0.06 |
| IndicConformer CTC | pivot | 15 / 0 | 4.33 | 14 | 4.13 | 4.32 | 4.43 | 4.13 | - |
| IndicConformer CTC | render | 15 / 0 | 5.42 | 14 | 5.32 | 6.59 | 6.72 | 5.31 | - |
| IndicConformer RNNT | asr | 15 / 0 | 2.54 | 14 | 2.72 | 2.84 | 2.99 | 2.71 | 0.09 |
| IndicConformer RNNT | pivot | 15 / 0 | - | 15 | 4.03 | 4.13 | 4.23 | 4.03 | - |
| IndicConformer RNNT | render | 15 / 0 | - | 15 | 5.21 | 6.44 | 6.55 | 5.21 | - |

`service-reported` is the median `duration_ms` the service returned for warm calls (for render, the sum over the target languages). `RTF` = elapsed / audio duration, median over warm calls.

Service-reported `stage_timings` (median over warm calls):

| chain | stage | reported stage | median (s) |
|---|---|---|---|
| IndicConformer CTC | asr | decode | 0.001 |
| IndicConformer CTC | asr | inference | 1.599 |
| IndicConformer CTC | asr | postprocess | 0.000 |
| IndicConformer CTC | render | render.en | 0.000 |
| IndicConformer CTC | render | render.hi | 5.313 |
| IndicConformer RNNT | asr | decode | 0.001 |
| IndicConformer RNNT | asr | inference | 2.707 |
| IndicConformer RNNT | asr | postprocess | 0.000 |
| IndicConformer RNNT | render | render.en | 0.000 |
| IndicConformer RNNT | render | render.hi | 5.208 |

## End-to-end total per clip

Sum of the timed stages for one run of the chain. A run counts only if every stage succeeded; 'cold' runs (any stage was a first call) are listed apart from warm ones.

| lang | chain | clip | audio (s) | ok / failed runs | cold run (s) | warm n | p50 (s) | p90 (s) |
|---|---|---|---|---|---|---|---|---|
| en | faster-whisper | en-1 | 20.10 | 5 / 0 | 16.31 | 4 | 16.00 | 16.13 |
| en | faster-whisper | en-2 | 22.90 | 5 / 0 | - | 5 | 16.70 | 16.87 |
| en | faster-whisper | en-3 | 28.18 | 5 / 0 | - | 5 | 19.31 | 19.37 |
| hi | IndicConformer CTC | hi-1 | 23.78 | 5 / 0 | - | 5 | 11.71 | 11.89 |
| hi | IndicConformer CTC | hi-2 | 27.86 | 5 / 0 | - | 5 | 10.92 | 11.13 |
| hi | IndicConformer CTC | hi-3 | 28.26 | 5 / 0 | - | 5 | 9.53 | 9.63 |
| hi | IndicConformer RNNT | hi-1 | 23.78 | 5 / 0 | - | 5 | 12.62 | 12.70 |
| hi | IndicConformer RNNT | hi-2 | 27.86 | 5 / 0 | - | 5 | 11.74 | 11.90 |
| hi | IndicConformer RNNT | hi-3 | 28.26 | 5 / 0 | - | 5 | 11.34 | 11.59 |
| te | IndicConformer CTC | te-1 | 28.26 | 5 / 0 | 11.19 | 4 | 11.22 | 11.41 |
| te | IndicConformer CTC | te-2 | 28.34 | 5 / 0 | - | 5 | 12.49 | 12.77 |
| te | IndicConformer CTC | te-3 | 29.38 | 5 / 0 | - | 5 | 9.53 | 9.67 |
| te | IndicConformer RNNT | te-1 | 28.26 | 5 / 0 | 11.50 | 4 | 11.63 | 11.63 |
| te | IndicConformer RNNT | te-2 | 28.34 | 5 / 0 | - | 5 | 12.94 | 13.30 |
| te | IndicConformer RNNT | te-3 | 29.38 | 5 / 0 | - | 5 | 10.91 | 10.94 |
| en | faster-whisper | **all clips** | - | 15 / 0 | 16.31 | 14 | 16.77 | 19.33 |
| hi | IndicConformer CTC | **all clips** | - | 15 / 0 | - | 15 | 10.92 | 11.74 |
| hi | IndicConformer RNNT | **all clips** | - | 15 / 0 | - | 15 | 11.74 | 12.63 |
| te | IndicConformer CTC | **all clips** | - | 15 / 0 | 11.19 | 14 | 11.22 | 12.50 |
| te | IndicConformer RNNT | **all clips** | - | 15 / 0 | 11.50 | 14 | 11.63 | 12.98 |

60 render result(s) came back with `degraded.active` set.

## Against the proposal target

The target is end-to-end p90 under 10 s for a 30 s note. Measured here as the p90 of warm, fully successful chain runs, per language and ASR chain, for the clips described under Method (their actual durations are listed there; they are not guaranteed to be 30 s).

- en / faster-whisper: end-to-end p90 **19.33 s** over 14 warm run(s) -> **MISSED** (target < 10 s).
- hi / IndicConformer CTC: end-to-end p90 **11.74 s** over 15 warm run(s) -> **MISSED** (target < 10 s).
- hi / IndicConformer RNNT: end-to-end p90 **12.63 s** over 15 warm run(s) -> **MISSED** (target < 10 s).
- te / IndicConformer CTC: end-to-end p90 **12.50 s** over 14 warm run(s) -> **MISSED** (target < 10 s).
- te / IndicConformer RNNT: end-to-end p90 **12.98 s** over 14 warm run(s) -> **MISSED** (target < 10 s).

**Target missed for en / faster-whisper, hi / IndicConformer CTC, hi / IndicConformer RNNT, te / IndicConformer CTC, te / IndicConformer RNNT.**

## Context: earlier numbers on `main` (indicative only)

These are the numbers already on `main`, in `infra/ai/GATE_WEEK8.md` ("The p90" and its
2026-10-08 follow-up). They are here for orientation only.

| Earlier measurement | Value |
|---|---|
| faster-whisper, Hindi 30 s note, whole pipeline, n=8 | p90 29.4 s |
| faster-whisper, Telugu 30 s note, whole pipeline, n=8 | p90 119.9 s |
| faster-whisper, ASR call alone, 33.5 s Telugu note, n=8 | p50 79.9 s, worst 130.3 s |

**Those used synthetic speech, on a different machine** (a shared 16-CPU server with a load
average of about 3-5 from other stacks, `ASR_CPU_THREADS=4`). This report uses real recordings
on the machine described above, so the comparison is **indicative only**: it is not a
like-for-like benchmark and neither set of numbers proves the other wrong.

## What this does not show

- **One speaker.** All clips are one person's voice. Nothing here says how other voices, accents
  or ages behave, and real elder voices were not tested.
- **One machine.** The numbers are for the machine above, with the thread settings above. A
  different CPU, a limited container or a GPU will give different numbers.
- **No concurrency.** One request at a time. The services queue, so with several notes at once
  the wait is longer (the 10th of ten simultaneous notes waits about ten times a single note).
- **No gateway.** Client-side timing of the services' own HTTP APIs, with no gateway, queue,
  retry or network hop. This is not the production path's end-to-end time.
- **No accuracy claim.** Transcripts are not stored, read or scored. A fast wrong transcript
  looks the same as a fast right one here.
- **Warm means "after the tool's first call to that URL".** It does not mean steady state under
  load, and a service that was already used before the run has no cold row at all.

## Notes added by hand (not generated by the tool)

- The source recordings were 8 kHz and were upsampled to 16 kHz. Two of the Telugu clips peak at 0 dB.
- The services were already warm from a smoke test, so the "cold" rows are not true cold starts.
- The server was shared with other stacks. Its load during the run was not recorded.
- The clips are 20-29 s long, not 30 s.
- No thread or quantisation tuning was applied.
- Separately from these runs, one garbled Telugu transcript from an older recording made the MT pivot loop (651 characters out of 192, about 14-22 s). It is fixed in a separate PR. It did not occur in these 9 clips (maximum pivot time 4.4 s).
- CTC vs RNNT: speed favours CTC (ASR about 1.6 s vs 2.7 s). Accuracy has not been compared yet, so no default is chosen here.
- The 10 s target is missed in every language. That is the honest result.
