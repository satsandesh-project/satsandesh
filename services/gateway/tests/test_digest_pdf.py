"""The digest PDF: the file itself, Telugu and Hindi included, and the empty week."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from contracts.chat.digest import DigestContent, DigestItem
from fontTools.ttLib import TTFont

from app import digest_pdf
from app.digest_pdf import FAMILIES, FONT_DIR, MAIN_FONT, TEXTS, render_pdf

WHEN = datetime(2026, 12, 15, 9, 30, tzinfo=UTC)
SAMPLES = {
    "te": "ఈ ఆదివారం సత్సంగం సాయంత్రం ఆరు గంటలకు ఆలయ ప్రాంగణంలో జరుగుతుంది. భక్తి, క్షమ, సేవ.",
    "hi": "इस रविवार शाम छह बजे मंदिर प्रांगण में सत्संग होगा। श्रद्धा, क्षमा और सेवा।",
    "en": "Satsang is this Sunday at six in the evening. Everyone is welcome.",
}


def _item(text, language, *, translated=True, kind="announcement"):
    return DigestItem(kind=kind, when=WHEN, text=text, language=language, translated=translated)


def _content(language="te", announcements=(), thoughts=()):
    return DigestContent(
        week="2026-W51",
        week_start=date(2026, 12, 14),
        week_end=date(2026, 12, 20),
        timezone="Asia/Kolkata",
        language=language,
        announcements=list(announcements),
        thoughts=list(thoughts),
    )


@pytest.fixture
def printed(monkeypatch):
    """Every string the writer draws, in order."""
    lines: list[str] = []
    for name in ("cell", "multi_cell"):
        original = getattr(digest_pdf._Page, name)

        def wrapper(self, *args, _original=original, **kwargs):
            lines.append(str(kwargs.get("text", args[2] if len(args) > 2 else "")))
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(digest_pdf._Page, name, wrapper)
    return lines


@pytest.mark.parametrize("language", ["te", "hi", "en"])
def test_each_language_makes_a_pdf_with_its_own_font_inside(language):
    content = _content(language, [_item(SAMPLES[language], language)])

    data = render_pdf(content)

    assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
    assert FAMILIES[MAIN_FONT[language]].encode() in data, "the script's font is embedded"


@pytest.mark.parametrize("language", ["te", "hi", "en"])
def test_every_character_printed_has_a_glyph_in_a_bundled_font(language):
    """A character no font has prints as an empty box, silently: found here instead."""
    wanted = set(SAMPLES[language]) | set("".join(TEXTS[language].values())) | set("0123456789/ –")
    covered: set[int] = set()
    for stem in FAMILIES.values():
        covered |= set(TTFont(FONT_DIR / f"{stem}-Regular.ttf").getBestCmap())

    assert {c for c in wanted if ord(c) not in covered and not c.isspace()} == set()


def test_a_telugu_announcement_in_a_hindi_digest_still_prints():
    content = _content("hi", [_item(SAMPLES["te"], "te", translated=False)])

    data = render_pdf(content)

    assert b"NotoSansTelugu" in data and b"NotoSansDevanagari" in data


def test_the_same_week_gives_the_same_bytes():
    content = _content(
        "te", [_item(SAMPLES["te"], "te")], [_item(SAMPLES["te"], "te", kind="thought")]
    )

    assert render_pdf(content) == render_pdf(content)


def test_an_empty_week_is_a_calm_page_not_an_error(printed):
    data = render_pdf(_content("te"))

    assert data.startswith(b"%PDF-")
    assert TEXTS["te"]["empty"] in printed
    assert TEXTS["te"]["announcements"] not in printed
    assert TEXTS["te"]["thoughts"] not in printed


def test_a_section_with_nothing_is_left_out_and_the_other_stays(printed):
    render_pdf(_content("en", thoughts=[_item("Be kind.", "en", kind="thought")]))

    assert "Thought for the Day" in printed
    assert "Announcements" not in printed
    assert TEXTS["en"]["empty"] not in printed


def test_an_untranslated_item_says_its_language_is_the_original(printed):
    render_pdf(_content("en", [_item(SAMPLES["te"], "te", translated=False)]))

    assert any(TEXTS["en"]["original"] in line for line in printed)


def test_a_long_week_runs_over_pages_and_numbers_them(printed):
    items = [_item(SAMPLES["en"] * 4, "en") for _ in range(12)]

    render_pdf(_content("en", items))

    assert "Page 1 / {nb}" in printed and "Page 2 / {nb}" in printed  # {nb} is filled in later
