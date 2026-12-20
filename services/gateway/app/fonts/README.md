# Fonts for the weekly print digest (`app/digest_pdf.py`)
Noto Sans, Noto Sans Telugu and Noto Sans Devanagari, Regular and Bold, under the SIL Open Font
License (each `OFL-*.txt` is that font's licence).
Made from the variable fonts in github.com/google/fonts (`ofl/notosans`, `ofl/notosanstelugu`,
`ofl/notosansdevanagari`) by fixing weight 400 and 700 at normal width; Noto Sans is also cut to
Latin letters, digits and punctuation. The glyphs are unchanged, so no new font is made.
To add a language, add its font here and a row in `FAMILIES`, `MAIN_FONT` and `TEXTS`.
