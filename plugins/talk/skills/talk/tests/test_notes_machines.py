"""The notes page with two machines (static/notes.html): a tag on each row, a filter, the notes of a machine that is asleep faded with
its state said and a line above the list; with one machine (or a server with no /api/machines) none of that shows. Run under node on
the page's own script, with the small DOM the call page's tests use."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from webcompanion.testing import DOM_SHIM as SHIM

STATIC = Path(__file__).resolve().parents[1] / "static"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

MAIN = {"name": "main", "here": True, "up": True}
LAPTOP = {"name": "laptop", "here": False, "up": True}
NOTES = [{"id": "a", "kind": "talked", "first_words": "on main", "updated": 3, "state": "ended", "has_prompt": False, "machine": "main", "reachable": True},
         {"id": "b", "kind": "talked", "first_words": "on laptop", "updated": 2, "state": "ended", "has_prompt": False, "machine": "laptop", "reachable": True},
         {"id": "c", "kind": "talked", "first_words": "also laptop", "updated": 1, "state": "ended", "has_prompt": False, "machine": "laptop", "reachable": True}]
ASLEEP = [dict(n, reachable=False) if n["machine"] == "laptop" else n for n in NOTES]
READ = ("const rows = () => [...document.querySelectorAll('#list li')], "
        "look = () => rows().map(li => [li.dataset.id, li.className, (li.querySelector('.mtag') || {}).textContent || '', li.querySelector('.state').textContent]);")


def run_page(machines, notes, steps):
    """The notes page opened with /api/machines answering `machines` (a list, or a status) and /api/notes `notes`; `steps` is
    JavaScript that pushes what it reads onto `out`."""
    html = (STATIC / "notes.html").read_text()
    script = html.split("<script>")[-1].split("</script>")[0].replace(":not(:disabled)", "")
    machines_reply = "{ok: false, status: %d, json: async () => ({})}" % machines if isinstance(machines, int) else \
        "{ok: true, json: async () => (%s)}" % json.dumps({"machines": machines})
    code = """import { install, settle, advance, setBody, document, ShimEvent } from %s;
install({ width: 1300, url: "http://127.0.0.1:8000/notes" });
const asked = [];
globalThis.fetch = async (p) => { asked.push(String(p)); return String(p).startsWith("/api/machines") ? %s : {ok: true, json: async () => ({notes: globalThis.NOTES})}; };
globalThis.NOTES = %s;
setBody(%s); document.hidden = false;
globalThis.page = {}; (0, eval)(%s + "; Object.assign(page, {refresh});");
await advance(100); const out = [];
%s
%s
process.stdout.write(JSON.stringify(out)); process.exit(0);""" % (json.dumps(SHIM.as_uri()), machines_reply, json.dumps(notes), json.dumps(html), json.dumps(script), READ, steps)
    done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout)


def test_with_two_machines_each_row_has_a_tag_with_its_machines_name_and_the_filter_shows(tmp_path):
    out = run_page([MAIN, LAPTOP], NOTES, "out.push(look(), [$f().hidden, [...$f().children].map(b => [b.textContent, b.getAttribute('aria-pressed')])]);".replace("$f()", "document.getElementById('filter')"))
    rows, filt = out
    assert [[r[0], r[2]] for r in rows] == [["a", "main"], ["b", "laptop"], ["c", "laptop"]]
    assert filt == [False, [["All", "true"], ["main", "false"], ["laptop", "false"]]]


def test_the_filter_filters_and_all_brings_everything_back(tmp_path):
    steps = ("const f = document.getElementById('filter'); const press = async (i) => { f.children[i].click(); await advance(100); };"
             "await press(2); out.push(rows().map(li => li.dataset.id), [...f.children].map(b => b.getAttribute('aria-pressed')));"
             "await press(1); out.push(rows().map(li => li.dataset.id));"
             "await press(0); out.push(rows().map(li => li.dataset.id), document.getElementById('empty').hidden);")
    assert run_page([MAIN, LAPTOP], NOTES, steps) == [["b", "c"], ["false", "false", "true"], ["a"], ["a", "b", "c"], True]


def test_a_note_of_a_machine_that_is_asleep_is_faded_says_so_and_a_line_says_why(tmp_path):
    steps = "out.push(look(), [document.getElementById('asleep').hidden, document.getElementById('asleep').textContent]);"
    rows, line = run_page([MAIN, dict(LAPTOP, up=False)], ASLEEP, steps)
    assert rows[0][1:] == ["", "main", rows[0][3]] and "off" not in rows[0][1].split()
    for row in rows[1:]:
        assert "off" in row[1].split() and row[3] == "laptop asleep" and row[2] == "laptop"
    assert line == [False, "laptop is asleep. Its sessions and notes open when it wakes up."]


def test_the_line_is_gone_when_every_machine_answers(tmp_path):
    rows, line = run_page([MAIN, LAPTOP], NOTES, "out.push(look(), document.getElementById('asleep').hidden);")
    assert line is True and all("off" not in r[1].split() for r in rows)


def test_with_one_machine_or_none_listed_nothing_of_machines_shows(tmp_path):
    notes = [{k: v for k, v in n.items() if k not in ("machine", "reachable")} for n in NOTES]
    for machines in ([MAIN], 404, []):
        steps = "out.push(look(), document.getElementById('filter').hidden, document.getElementById('filter').children.length, document.getElementById('asleep').hidden);"
        rows, hidden, kids, asleep = run_page(machines, notes, steps)
        assert all(r[1] == "" and r[2] == "" for r in rows) and (hidden, kids, asleep) == (True, 0, True), machines
    # one machine whose notes carry a machine name anyway: still no tag
    rows = run_page([MAIN], NOTES, "out.push(look());")[0]
    assert all(r[2] == "" for r in rows)


def test_the_page_asks_for_the_machines_once_at_load(tmp_path):
    asked = run_page([MAIN, LAPTOP], NOTES, "out.push(asked.filter(p => p.startsWith('/api/machines')).length);")
    assert asked == [1]
