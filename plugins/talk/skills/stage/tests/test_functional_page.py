"""Guards of functional defects found in a sweep of the stage's page (10 December 2026): a board the page could not
read, one it cannot draw, the keyboard's place in a sequence, what a screen reader gets of a board, odd ids and cells."""
from __future__ import annotations

import pytest

from skills.stage import scene
from skills.stage.tests.stage_page import StagePage, needs_node, visual
from skills.stage.tests.test_compare import flat, step
from skills.stage.tests.test_stage_page import SPOP, _scene

pytestmark = needs_node

SEQ = {"actors": [{"id": "a", "label": "App"}, {"id": "b", "label": "Bank"}],
       "steps": [step("s1", "a", "b", "asks"), step("s2", "b", "a", "answers", "event", reply_to="s1")]}


def table(body):
    return {"type": "inline", "format": "table", "body": body}


def outline(page, name):
    page.send({"type": "stage:outline", "view": name})
    page.open().run()
    return next(m for m in page.posted if m["type"] == "stage:outline")["lines"]


def test_a_board_whose_read_failed_is_read_again_when_the_stream_comes_back(tmp_path):
    page = StagePage(tmp_path).show("one", table("| a |\n|---|\n| 1 |"), title="One").open()
    page.js("const get = window.WebCompanion.api.fetchJSON; window.WebCompanion.api.fetchJSON = async () => { throw new Error('no connection'); };")
    page.show("two", table("| b |\n|---|\n| 2 |"), title="Two").check("!!pane('two')")
    page.js("window.WebCompanion.api.fetchJSON = get;")
    # the stream is back and replays where every item is
    page.js("for (const [anchor, it] of Object.entries(store)) window.__delta({ kind: 'item', anchor, version: it.version, initial: true });")
    page.check("!!pane('two') && selected('two')")
    assert page.run() == [False, True]


def test_one_board_that_cannot_be_drawn_never_stops_the_others(tmp_path):
    page = StagePage(tmp_path).show("good", table("| a |\n|---|\n| kept |"), title="Good")
    page.show("bad", {"type": "inline", "format": "visual", "tool": "flowchart", "spec": {"nodes": 3}}, title="Bad").open()
    page.check("pane('bad').textContent.includes('could not be drawn')")
    page.send({"type": "stage:front", "view": "good", "manual": True}).check("pane('good').textContent.includes('kept')")
    assert page.run() == [True, True]


def test_a_link_to_a_place_with_a_percent_sign_does_not_break_the_board(tmp_path):
    page = StagePage(tmp_path).show("t", table("| a |\n|---|\n| [half](#50%) |"), title="T").open()
    assert page.check("pane('t').querySelector('td a').getAttribute('href')").run() == ["#md-50"]


def test_a_pipe_inside_code_in_a_cell_keeps_the_rows_other_cells(tmp_path):
    page = StagePage(tmp_path).show("t", table("| type | means |\n|---|---|\n| `int|None` | may be missing |\n| `a\\|b` | either |"), title="T").open()
    page.check("[...pane('t').querySelectorAll('td')].map((c) => c.textContent)")
    assert page.run() == [["int|None", "may be missing", "a|b", "either"]]


def test_a_flowchart_whose_ids_hold_quotes_is_drawn(tmp_path):
    spec = {"nodes": [{"id": 'the "main" one', "label": "Main"}, {"id": "b\\c", "label": "Other"}],
            "edges": [{"from": 'the "main" one', "to": "b\\c"}]}
    page = StagePage(tmp_path).show("f", visual("flowchart", spec), title="F").open()
    page.check("pane('f').querySelectorAll('.m-node').length").check("!!pane('f').querySelector('.m-line').getAttribute('d')")
    assert page.run() == [2, True]


def test_a_step_id_is_text_never_markup(tmp_path):
    spec = {**SEQ, "steps": [{**SEQ["steps"][0], "id": '"><b class="forged">'},
                             {**SEQ["steps"][1], "reply_to": '"><b class="forged">'}]}
    page = StagePage(tmp_path).show("q", visual("sequence", spec), title="Q").open()
    assert page.check("[pane('q').querySelectorAll('.ln-actbar').length, pane('q').querySelectorAll('.forged').length]").run() == [[1, 0]]


ROW = "pane('q').querySelector('.ln-row[data-step=\"s1\"]')"
KEY = "const key = (el, k) => el.dispatchEvent(new Event('keydown', { bubbles: true, key: k }));"


def test_the_keyboard_keeps_its_place_when_a_sequence_is_drawn_again(tmp_path):
    built = _scene(scene.sequence_model(SEQ), [["next"], ["next"]], "Q")
    page = StagePage(tmp_path).show("q", visual("sequence", SEQ), title="Q", extra={"scene": built}).open()
    page.js(KEY + f"{ROW}.focus(); key({ROW}, 'Enter');")
    page.check(f"[!!pane('q').querySelector('.ln-pop'), document.activeElement === {ROW}]")
    page.js("key(document.activeElement, 'Escape');").check(f"[!!pane('q').querySelector('.ln-pop'), document.activeElement === {ROW}]")
    page.send({"type": "stage:frame", "view": "q", "n": 1}).check(f"document.activeElement === {ROW}")
    # pressed with the pointer it is let go, so Space is the call's again
    page.js(f"{ROW}.dispatchEvent(new Event('pointerdown', {{ bubbles: true }})); {ROW}.focus(); {ROW}.click();")
    page.check(f"[!!pane('q').querySelector('.ln-pop'), document.activeElement === {ROW}]")
    assert page.run() == [[True, True], [False, True], True, [True, False]]


def test_the_text_of_a_sequence_says_who_calls_whom(tmp_path):
    lines = outline(StagePage(tmp_path).show("q", visual("sequence", SEQ), title="Q").open(), "q")
    assert any("App" in ln and "Bank" in ln and "asks" in ln for ln in lines)


def test_the_text_of_a_compare_board_holds_no_empty_places(tmp_path):
    source = {"type": "inline", "format": "visual", "tool": "sequence", "spec": flat()}
    lines = outline(StagePage(tmp_path).show("q", source, title="Q").open(), "q")
    assert any("Report service" in ln and "Service client" in ln for ln in lines)


def test_the_text_of_a_board_of_two_tables_reads_both(tmp_path):
    body = "| name | age |\n|---|---|\n| Ada | 3 |\n\n| town |\n|---|\n| Bern |"
    assert outline(StagePage(tmp_path).show("t", table(body), title="T").open(), "t") == ["name: Ada; age: 3", "town: Bern"]


@pytest.mark.parametrize("source, want", [
    ({"type": "inline", "format": "text", "body": "Say this."}, ["Say this."]),
    ({"type": "inline", "format": "points", "items": [{"n": 1, "answer": 1, "text": "First"}, {"n": 2, "answer": 1, "text": "Second"}]},
     ["1First", "2Second"]),
    ({"type": "inline", "format": "code", "path": "a.py", "start": 4, "lines": ["x = 1", "y = 2"], "highlight": None, "lang": "py"},
     ["4x = 1", "5y = 2"])])
def test_the_text_of_words_key_points_and_code_is_read_too(tmp_path, source, want):
    assert outline(StagePage(tmp_path).show("w", source, title="W").open(), "w") == want


def test_a_lone_greek_letter_does_not_make_an_english_board_greek(tmp_path):
    page = StagePage(tmp_path).show("d", table("| Δ latency | 5 μs |\n|---|---|\n| σ | 2 |"), title="D")
    page.show("g", table("| Βάση | 5 |\n|---|---|\n| x | 2 |"), title="G").open()
    page.send({"type": "stage:front", "view": "d", "manual": True})
    assert page.check("['d', 'g'].map((n) => pane(n).getAttribute('lang'))").run() == [[None, "el"]]


def test_an_arrow_of_a_graph_is_named_by_its_nodes_labels(tmp_path):
    spec = {"nodes": [{"id": "n1", "label": "base"}, {"id": "n2", "label": "tip"}], "edges": [{"from": "n1", "to": "n2"}]}
    page = StagePage(tmp_path).show("g", visual("graph", spec), title="G").open()
    page.js("pane('g').querySelector('[data-key^=\"edge:\"]').dispatchEvent(new Event('click', { bubbles: true }));").check(SPOP)
    assert page.run()[0][1] == "Base to tip"
