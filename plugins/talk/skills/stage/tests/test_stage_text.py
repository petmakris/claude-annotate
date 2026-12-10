"""A text board (format `text`): words as written, wrapped at the board's width, with Copy. Talk puts a refined prompt on the
stage this way. Page logic only, under node (stage_page.py): nothing is laid out here."""
from __future__ import annotations

from skills.stage.tests.stage_page import StagePage, needs_node

pytestmark = needs_node

PROMPT = "**Goal:** Fix the cart total.\n\n**Tasks:**\n1. Handle coupons.\n2. Add a test.\n\nDone means: `pytest` passes."


def text_source(body=PROMPT):
    return {"type": "inline", "format": "text", "body": body}


def test_a_text_board_shows_every_line_as_plain_words_never_as_markup(tmp_path):
    page = StagePage(tmp_path).show("refined-prompt", text_source("<b>not bold</b>\n" + PROMPT), title="Refined prompt").open()
    page.check("(() => { const p = pane('refined-prompt').querySelector('.prose'); return [p.textContent, p.querySelector('b'), p.tabIndex]; })()")
    page.check("pane('refined-prompt').querySelector('[role=figure]')?.getAttribute('aria-label')")
    got = page.run()
    assert got[0] == ["<b>not bold</b>\n" + PROMPT, None, 0]  # the words are text: a tag in them is shown, not drawn
    assert got[1] == "Refined prompt" and page.errors == []


def test_a_text_board_says_its_length_and_has_a_copy_button_that_copies_the_words(tmp_path):
    page = StagePage(tmp_path).show("refined-prompt", text_source(), title="Refined prompt").open()
    page.js("globalThis.copied = []; navigator.clipboard = {writeText: async (t) => { copied.push(t); }};")
    page.check("pane('refined-prompt').querySelector('.vmeta')?.textContent")
    page.js("[...pane('refined-prompt').querySelectorAll('button')].find((b) => b.textContent === 'Copy').click(); await advance(50);")
    page.check("copied")
    meta, copied = page.run()
    assert meta and meta.startswith("Text · ") and meta.endswith(" words")
    assert copied == [PROMPT]
