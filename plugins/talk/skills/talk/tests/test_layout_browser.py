"""Talk's pages laid out in a real headless Chromium (layout_browser.py): phone and desktop, light and dark. The
invariants are generic, so they keep holding when the header or the start page is redesigned. Without Chromium for
Playwright every test here skips and names the command that installs it."""
import pytest

import talk  # noqa: F401  (conftest puts the skill on the path)
from layout_browser import SCHEMES, STATES, VIEWPORTS, measure_all


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    root = tmp_path_factory.mktemp("layout")
    mp = pytest.MonkeyPatch()
    mp.setattr(talk, "DATA_DIR", root / "talk-data")   # the notes of this run, never the real ones
    try:
        return measure_all(root)
    finally:
        mp.undo()


CASES = [(s, z, c) for s in STATES for z in VIEWPORTS for c in SCHEMES]
IDS = ["-".join(c) for c in CASES]


def broken(pages, case, invariant):
    return pages[case][invariant]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_nothing_is_wider_than_the_window_and_the_page_does_not_scroll_sideways(pages, case):
    assert broken(pages, case, "sideways") == []


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_the_header_controls_do_not_overlap_and_stay_inside_the_header(pages, case):
    assert broken(pages, case, "header") == []


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_the_message_bar_controls_do_not_overlap_and_stay_inside_the_bar(pages, case):
    assert broken(pages, case, "bar") == []


@pytest.mark.parametrize("case", [c for c in CASES if c[0] in ("call", "plus-sheet", "settings", "past-note")], ids=lambda c: "-".join(c))
def test_a_clamped_question_shows_whole_lines_only(pages, case):
    assert broken(pages, case, "clamp") == []


def test_the_clamp_check_sees_the_bubble_as_it_was_before_the_fix_that_gave_it_a_border(pages):
    """The rule of a43c5ed~1 (the bottom space as padding), put back on the loaded page: half of the seventh line shows."""
    assert pages["before-a43c5ed"]["clamp"], "the invariant no longer detects a line cut at the bottom of a clamped bubble"


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_every_control_of_the_header_and_the_bar_is_at_least_32_px(pages, case):
    assert broken(pages, case, "small") == []


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_answers_and_question_bubbles_are_not_cut_at_the_side(pages, case):
    assert broken(pages, case, "clipped") == []


@pytest.mark.parametrize("case", [c for c in CASES if c[0] in ("start", "call", "plus-sheet", "settings")], ids=lambda c: "-".join(c))
def test_the_checks_see_something_to_measure(pages, case):
    """A selector that matches nothing would make every invariant pass; the header and the bar must be found."""
    assert pages[case]["seen"]["header"] >= 2 and pages[case]["seen"]["bar"] >= 1


@pytest.mark.parametrize("case", [c for c in CASES if c[0] in ("call", "past-note")], ids=lambda c: "-".join(c))
def test_the_clamped_question_is_found_on_the_pages_that_have_one(pages, case):
    assert pages[case]["seen"]["clamp"] >= 1


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_an_open_popover_has_a_solid_ground_so_the_page_never_shows_through(pages, case):
    assert broken(pages, case, "seethrough") == []


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_a_chip_beside_the_title_shows_its_whole_word_or_is_hidden(pages, case):
    assert pages[case]["squeezed"] == []


def test_a_crowded_phone_header_hides_a_chip_rather_than_squeezing_it(pages):
    got = pages["chips-crowded"]
    assert got["squeezed"] == [] and got["sideways"] == [] and got["header"] == []
