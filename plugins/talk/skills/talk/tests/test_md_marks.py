"""An answer is drawn as the markdown it was written in (md_marks), while its words stay the plain text the voice times."""
from call_page import needs_node
from helpers import make_args, talk

WRITTEN = ("Here is **the plan**:\n\n## Steps\n\n- first `run` it\n- then see [docs](https://example.org)\n1. one\n\n"
           "```py\nx = 1\n```\nDone.")


def test_marks_name_each_lines_kind_and_each_styled_run_in_the_shown_texts_positions():
    shown = talk.plain_shown(WRITTEN)
    marks = talk.md_marks(WRITTEN, shown)
    kinds = [(shown[s:shown.find("\n", s) if "\n" in shown[s:] else None], k, n) for s, k, n in marks["lines"]]
    assert kinds == [("Here is the plan:", "p", 0), ("Steps", "h", 2), ("first run it", "ul", 0), ("then see docs", "ul", 0),
                     ("1. one", "ol", 1), ("```py", "fence", 0), ("x = 1", "pre", 0), ("```", "fence", 0), ("Done.", "p", 0)]
    runs = [(shown[a:b], st, h) for a, b, st, h in marks["inline"]]
    assert runs == [("the plan", "b", None), ("run", "c", None), ("docs", "a", "https://example.org")]


def test_a_board_between_two_lines_does_not_take_the_lines_kind(tmp_path):
    import asyncio
    call = talk.Call(make_args(), "T", tmp_path / "out")
    call.speak = lambda *a, **k: asyncio.sleep(0)
    text = "Intro here.\n[[show table | T]]\n| a | b |\n|---|---|\n| item | 1 |\n[[/show]]\n- item one\n- item two"
    entry = asyncio.run(call.answer(text))
    lines = [(entry["text"][s:].split("\n")[0], k) for s, k, _ in entry["marks"]["lines"]]
    assert lines == [("Intro here.", "p"), ("item one", "ul"), ("item two", "ul")]


def test_plain_prose_and_unmatched_text_carry_no_marks():
    assert talk.md_marks("Just a sentence.", "Just a sentence.") is None
    assert talk.md_marks("abc", "abd") is None
    assert talk.md_marks("see [x](javascript:alert(1))", "see x") is None   # only http(s) links become links


def test_an_answer_entry_keeps_its_marks(tmp_path):
    import asyncio
    call = talk.Call(make_args(), "T", tmp_path / "out")

    async def go():
        call.speak = lambda *a, **k: asyncio.sleep(0)
        return await call.answer("Two things:\n\n- **first** one\n- second one")

    entry = asyncio.run(go())
    assert entry["text"] == "Two things:\n\nfirst one\nsecond one"
    assert [k for _, k, _ in entry["marks"]["lines"]] == ["p", "ul", "ul"]
    assert [(entry["text"][a:b], st) for a, b, st, _ in entry["marks"]["inline"]] == [("first", "b")]


# ---- the page draws the marks (call-shell.js richNodes), one span per word in order ----------------------------------------

def _words(text):
    import re
    return [[m.start(), m.end(), 0.5 * n, 0.5 * n + 0.4] for n, m in enumerate(re.finditer(r"\S+", text))]


@needs_node
def test_the_page_draws_lists_code_and_bold_and_keeps_one_span_per_word_in_order(tmp_path):
    from test_call_answers import YOU, claude, page_with
    shown = talk.plain_shown(WRITTEN)
    entry = claude(1, shown, words=_words(shown), marks=talk.md_marks(WRITTEN, shown))
    page = page_with(tmp_path, [YOU, entry]).js("await advance(1500);")
    page.check("[...document.querySelectorAll('.a .at.md .mdh')].map(h => h.textContent)")
    page.check("[...document.querySelectorAll('.a .at.md .mdl li')].map(h => h.textContent)")
    page.check("[...document.querySelectorAll('.a .at.md pre code')].map(h => h.textContent)")
    page.check("[...document.querySelectorAll('.a .at.md strong')].map(h => h.textContent)")
    page.check("[...document.querySelectorAll('.a .at.md a')].map(h => [h.textContent, h.getAttribute('href')])")
    page.check("[...document.querySelectorAll('.a .w')].map(s => Number(s.dataset.i))")
    page.check("[...document.querySelectorAll('.a .w')].map(s => s.textContent).join(' ')")
    out = page.run()
    assert out[0] == ["Steps"]
    assert out[1] == ["first run it", "then see docs", "1. one"]
    assert out[2] == ["x = 1"]
    assert "".join(out[3]) == "the plan"   # a styled run is cut at each word: every word stays one span
    assert out[4] == [["docs", "https://example.org"]]
    n = len(_words(shown))
    assert out[5] == list(range(n))
    assert out[6].split(" ") == shown.split()
