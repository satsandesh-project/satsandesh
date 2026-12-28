# Translation eval set (M4)

The 13 typed Telugu sentences from `infra/ai/mt_compare/` (#150), with English and Hindi references,
and two mechanical checks on any translator's output:

- **Protected terms:** satsang, bhajan, puja, prasad and temple must survive in English and Hindi.
- **Respectful register:** Hindi must not address the reader as तू or तुम.

```bash
python -m services.ai.eval.translation.check infra/ai/mt_compare/results/base_mt.json infra/ai/mt_compare/results/base_render.json
```

Run from the repo root. It exits 1 on any failure; on those two files the one failure is #3, where
*satsang* became *chess*.

## Limits

- **No native reader has checked the sentences or references** (`native_reader_checked` in
  `set.json`). `REVIEW_SHEET.md` is for that.
- Passing means these checks found nothing, not that the translation is right. Meaning, tense and
  invented content need a person.
- A term spelt another way (भजनों is fine, "devotional song" is not) is reported as lost.
- Informal verb forms with no pronoun (आओ) are not caught.
- aarti and darshan are not covered: none of the 13 sentences uses them.
- Telugu input is typed, so speech recognition is not tested.
