"""The console's layout decisions, checked on the rendered component tree.

Each was measured in a browser first (320, 375, 768, 1440 and 1920px, with data on screen);
these stop a later change quietly undoing one. They cannot see pixels: the screenshots in the
PR are the evidence that the result looks right.
"""

from __future__ import annotations

from admin_console import admin_console as queue
from admin_console.org import circles, members, ui


def _text(component) -> str:
    """Every prop of the rendered tree as one searchable string."""
    return str(component.render())


def test_the_review_queue_has_the_same_header_as_the_other_pages():
    """It had its own plain "Moderator console" header and colours, and one link to the rest."""
    text = _text(queue.index())
    assert "Moderator console" not in text
    for label, _ in ui.NAV:
        assert label in text
    assert '"aria-current":"page"' in text


def test_the_queue_uses_the_console_palette_for_its_neutral_colours():
    for name in ("ink", "muted", "line", "card", "page"):
        assert queue.COLOR[name] == ui.COLOR[name]


def test_release_and_block_are_big_enough_for_a_finger():
    """Radix's default button is 32px tall; they sit side by side, where a miss is costly."""
    assert queue.TOUCH["min_height"] == "48px"
    text = _text(queue.detail(queue.State.rows[0]))
    assert text.count("48px") >= 3  # Back to the queue, Release, Block


def test_on_a_phone_the_four_links_share_two_rows_evenly():
    nav_style = _text(ui.nav_bar("/"))
    assert "minmax(0, 1fr) minmax(0, 1fr)" in nav_style


def test_on_a_wide_screen_the_links_do_not_stretch_across_it():
    """Each link had `flex: 1 1 auto`, so four links spread over 1,900px."""
    assert "1 1 auto" not in _text(ui.nav_bar("/"))


def test_members_and_circles_go_side_by_side_on_a_large_screen():
    for page in (members.members_page, circles.circles_page):
        text = _text(page())
        assert "min-width: 1200px" in text
        assert "1280px" in text


def test_on_a_phone_the_cards_keep_their_order():
    """Columns stack in source order below 1200px: the form before the list on Members, and an
    opened circle above the list on Circles (where pressing Open must show it at the top)."""
    text = _text(members.members_page())
    assert text.index('"Add a person"') < text.index('"Everyone"')
    text = _text(circles.circles_page())
    assert (
        text.index('"Share this circle"')
        < text.index('"All circles"')
        < text.index('"Make a new circle"')
    )


def test_reading_text_stops_at_a_comfortable_line_length():
    assert ui.FRAME_STYLE["& p.rt-Text"]["max_width"] == ui.READING_WIDTH == "70ch"


def test_the_new_circle_placeholder_fits_a_320px_phone():
    """The old placeholder, "For example: Evening Satsang", was cut off at 320px."""
    text = _text(circles.circles_page())
    assert "Example: Evening Satsang" in text
    assert "For example: Evening Satsang" not in text


def test_an_empty_queue_says_what_will_appear_and_how_to_check():
    text = _text(queue.index())
    assert "Nothing is waiting for review." in text
    assert "Open this page again to check for new ones." in text
