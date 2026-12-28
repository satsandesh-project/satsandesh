"""The weekly print digest as a PDF (contracts/chat/digest.py): large type, one script per page.

`render_pdf` takes the content, not the database, so it is tested alone. Three bundled Noto Sans
fonts (app/fonts/, SIL Open Font License) cover English, Telugu and Hindi. Telugu and Devanagari
join letters into shapes the font only draws correctly when the text is SHAPED, which is why this
uses fpdf2 with uharfbuzz and not a library that places one glyph per character. Each language's
own font is the main one and the others are fallbacks, so an announcement written in Telugu in a
Hindi digest still prints.

The same content gives the same bytes: the creation date is the week's, not the clock's.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from pathlib import Path

from contracts.chat.digest import DigestContent, DigestItem
from fpdf import FPDF

FONT_DIR = Path(__file__).parent / "fonts"
# fpdf2's name for a family -> the file stem.
FAMILIES = {"latin": "NotoSans", "te": "NotoSansTelugu", "hi": "NotoSansDevanagari"}
MAIN_FONT = {"en": "latin", "te": "te", "hi": "hi"}

TITLE_PT, HEADING_PT, BODY_PT, SMALL_PT = 36, 28, 24, 18

TEXTS = {
    "en": {
        "announcements": "Announcements",
        "thoughts": "Thought for the Day",
        "empty": "Nothing was posted this week.",
        "original": "(original language)",
        "page": "Page",
    },
    "te": {
        "announcements": "ప్రకటనలు",
        "thoughts": "నేటి ఆలోచన",
        "empty": "ఈ వారం ఏమీ పోస్ట్ చేయలేదు.",
        "original": "(అసలు భాషలో)",
        "page": "పేజీ",
    },
    "hi": {
        "announcements": "घोषणाएँ",
        "thoughts": "आज का विचार",
        "empty": "इस सप्ताह कुछ भी पोस्ट नहीं किया गया।",
        "original": "(मूल भाषा में)",
        "page": "पृष्ठ",
    },
}


class _Page(FPDF):
    label = ""

    def footer(self) -> None:
        self.set_y(-15)
        self.set_font(self.main, "", SMALL_PT - 4)
        self.cell(0, 8, f"{self.label} {self.page_no()} / {{nb}}", align="C")


def _build(content: DigestContent) -> _Page:
    pdf = _Page(format="A4")
    for family, stem in FAMILIES.items():
        pdf.add_font(family, "", str(FONT_DIR / f"{stem}-Regular.ttf"))
        pdf.add_font(family, "B", str(FONT_DIR / f"{stem}-Bold.ttf"))
    pdf.main = MAIN_FONT[content.language]
    pdf.set_fallback_fonts(["latin", "te", "hi"])
    pdf.set_text_shaping(True)
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, margin=22)
    pdf.alias_nb_pages()
    pdf.label = TEXTS[content.language]["page"]
    pdf.set_title(f"SatSandesh {content.week}")
    pdf.set_author("SatSandesh")
    pdf.set_creator("SatSandesh")
    pdf.set_lang(content.language)
    pdf.set_creation_date(datetime.combine(content.week_end, time(), tzinfo=UTC))
    return pdf


def _heading(pdf: _Page, text: str, size: int) -> None:
    pdf.set_font(pdf.main, "B", size)
    pdf.multi_cell(0, size * 0.55, text, new_x="LMARGIN", new_y="NEXT", align="L")


def _item(pdf: _Page, item: DigestItem, language: str) -> None:
    # Kept whole: an announcement never starts at the foot of one page and ends on the next.
    with pdf.unbreakable():
        pdf.set_text_color(60, 60, 60)
        pdf.set_font(pdf.main, "", SMALL_PT)
        note = "" if item.translated else f"   {TEXTS[language]['original']}"
        pdf.cell(0, 9, f"{item.when:%d/%m/%Y}{note}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        pdf.set_font(pdf.main, "", BODY_PT)
        pdf.multi_cell(0, BODY_PT * 0.5, item.text, new_x="LMARGIN", new_y="NEXT", align="L")
        pdf.ln(7)


def _section(pdf: _Page, title: str, items: list[DigestItem], language: str) -> None:
    if not items:
        return
    pdf.ln(3)
    _heading(pdf, title, HEADING_PT)
    pdf.ln(4)
    for item in items:
        _item(pdf, item, language)


def render_pdf(content: DigestContent) -> bytes:
    pdf = _build(content)
    texts = TEXTS[content.language]
    pdf.add_page()
    _heading(pdf, "SatSandesh", TITLE_PT)
    pdf.set_font(pdf.main, "", HEADING_PT - 6)
    span = f"{content.week_start:%d/%m/%Y} – {content.week_end:%d/%m/%Y}"
    pdf.cell(0, 12, span, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)
    if not content.announcements and not content.thoughts:
        pdf.set_font(pdf.main, "", BODY_PT)
        pdf.multi_cell(0, BODY_PT * 0.5, texts["empty"], new_x="LMARGIN", new_y="NEXT", align="L")
    _section(pdf, texts["thoughts"], content.thoughts, content.language)
    _section(pdf, texts["announcements"], content.announcements, content.language)
    return bytes(pdf.output())
