"""The list page (static/notes.html) is one list with two tabs: Sessions (kind "talked", picked first) and Notes (kind "dictated" or
"refined"), each with its count, the machine filter and the tags applying inside the tab (12 December 2026). Run under node on the
page's own script, as test_notes_machines.py does."""
import json

import pytest

from test_notes_machines import LAPTOP, MAIN, run_page


def item(i, kind, machine=None, words=None):
    row = {"id": i, "kind": kind, "first_words": words or f"{kind} {i}", "updated": 10 - len(i), "state": "ended", "has_prompt": False}
    if machine:
        row.update(machine=machine, reachable=True)
    return row


MIXED = [item("t1", "talked", "main"), item("t2", "talked", "laptop"), item("d1", "dictated", "main"), item("r1", "refined", "laptop"), item("d2", "dictated", "laptop")]
TABS = "const tabs = () => [...document.getElementById('tabs').children].map(b => [b.dataset.tab, b.textContent, b.getAttribute('aria-pressed')]);"


def test_sessions_come_first_and_picked_with_the_talked_items_and_the_notes_tab_holds_dictated_and_refined():
    steps = (TABS + "out.push(tabs(), rows().map(li => li.dataset.id));"
             "document.getElementById('tabs').children[1].click(); await advance(100); out.push(tabs(), rows().map(li => li.dataset.id));"
             "document.getElementById('tabs').children[0].click(); await advance(100); out.push(rows().map(li => li.dataset.id));")
    first, ids, second, note_ids, back = run_page([], MIXED, steps)
    assert first == [["sessions", "Sessions2", "true"], ["notes", "Notes3", "false"]]
    assert ids == ["t1", "t2"]
    assert second == [["sessions", "Sessions2", "false"], ["notes", "Notes3", "true"]]
    assert sorted(note_ids) == ["d1", "d2", "r1"] and back == ["t1", "t2"]


def test_the_machine_filter_applies_inside_the_tab_and_the_counts_follow_it():
    steps = (TABS + "const f = document.getElementById('filter'); f.children[2].click(); await advance(100);"
             "out.push(tabs(), rows().map(li => li.dataset.id));"
             "document.getElementById('tabs').children[1].click(); await advance(100); out.push(tabs(), rows().map(li => li.dataset.id));")
    tabs, ids, tabs2, ids2 = run_page([MAIN, LAPTOP], MIXED, steps)
    assert tabs == [["sessions", "Sessions1", "true"], ["notes", "Notes2", "false"]] and ids == ["t2"]
    assert sorted(ids2) == ["d2", "r1"] and tabs2[1][2] == "true"


def test_each_tab_has_its_own_heading_count_and_empty_line_and_no_select_is_used():
    steps = ("const say = () => [document.getElementById('count').textContent, document.getElementById('empty').hidden, document.getElementById('emptytext').textContent];"
             "out.push(say()); document.getElementById('tabs').children[1].click(); await advance(100); out.push(say());")
    only_notes = [item("d1", "dictated")]
    first, second = run_page([], only_notes, steps)
    assert first[0] == "" and first[1] is False and first[2].startswith("No sessions yet")
    assert second == ["1 note", True, "No notes yet. A note is words you dictated or typed that nobody answered."]
    html = (__import__("pathlib").Path(__file__).resolve().parents[1] / "static" / "notes.html").read_text()
    assert "<select" not in html and "<h1>Sessions</h1>" in html and "New session" in html and "New note" not in html
