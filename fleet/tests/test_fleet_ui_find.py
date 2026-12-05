"""The Sessions tab's day list, folds, search and preview: `ui/sessions-find.js` run under node (skipped without it),
the page code's rules, and the server reaching a row from either of the page's two lists."""
import json
import os
import re
import shutil
import subprocess

import pytest

from fleet_testkit import fleet  # noqa: F401  (puts fleet/ on sys.path)

import fleet_sessions_api as sapi  # noqa: E402

FLEET = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(FLEET, "ui")


def read(name):
    with open(os.path.join(UI, name)) as f:
        return f.read()


def sf(expr):
    """The value of `expr` (JavaScript, with SF in scope) as JSON, from sessions-find.js under node."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = "const SF = require(%s); process.stdout.write(JSON.stringify(%s));" % (json.dumps(os.path.join(UI, "sessions-find.js")), expr)
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


TODAY = "2026-12-05"  # a Saturday


def row(key, day, time, title="", fold=None, **kw):
    return dict(key=key, day=day, time=time, title=title, fold=fold if fold is not None else day + "|" + title, **kw)


def test_days_are_named_today_yesterday_then_weekday_then_week():
    days = ["2026-12-05", "2026-12-04", "2026-12-03", "2026-11-29", "2026-11-28", "2026-11-23", "2025-11-27"]
    got = sf("%s.map((d) => SF.heading(SF.groupKey(d, %r), %r))" % (json.dumps(days), TODAY, TODAY))
    assert got == ["Today", "Yesterday · Fri 4 Dec", "Thursday 3 Dec", "Sunday 29 Nov", "Week of 23 Nov",
                   "Week of 23 Nov", "Week of 24 Nov 2025"]


def test_the_day_list_is_newest_first_with_one_heading_per_day_and_repeats_folded():
    rows = [row("a", "2026-12-04", "05:26", "Claude Voice acceptance test"),
            row("b", "2026-12-05", "17:00", "bulldozer-skill-redesign"),
            row("c", "2026-12-04", "05:20", "Claude Voice acceptance test"),
            row("d", "2026-12-04", "22:19", "mealy-watch-sync-help"),
            row("e", "2026-12-04", "04:00", ""), row("f", "2026-12-04", "03:00", "")]
    got = sf("SF.dayGroups(%s, %r).map((g) => [g.heading, g.count, g.items.map((i) => i.rows.map((r) => r.key).join('+'))])"
             % (json.dumps(rows), TODAY))
    # the two acceptance tests fold into one item, newest first; rows with no title never fold
    assert got == [["Today", 1, ["b"]], ["Yesterday · Fri 4 Dec", 5, ["d", "a+c", "e", "f"]]]


def test_the_time_column_says_the_time_today_the_weekday_this_week_and_the_date_before():
    rows = [row("a", "2026-12-05", "09:15"), row("b", "2026-12-04", "22:19"), row("c", "2026-11-20", "08:00")]
    assert sf("%s.map((r) => SF.when(r, %r))" % (json.dumps(rows), TODAY)) == ["09:15", "Fri 4", "20 Nov"]


def test_a_hit_line_lights_whole_words_that_start_with_a_searched_word_in_any_case_and_without_accents():
    got = sf("SF.hitParts('Fortunately, my Garmin watch; garmins, agarmin. Το Γαρμίν', ['garmin', 'γαρμιν'])")
    assert [p["text"] for p in got if p["hit"]] == ["Garmin", "garmins", "Γαρμίν"]
    assert "".join(p["text"] for p in got) == "Fortunately, my Garmin watch; garmins, agarmin. Το Γαρμίν"


def test_the_page_loads_the_helpers_before_its_code_and_asks_the_hub_for_real_chats_and_for_what_was_said():
    html, js = read("index.html"), read("app.js")
    assert html.index('src="/sessions-find.js"') < html.index('src="/app.js"')
    assert '"/api/sessions?limit=2000&hidden=" + (S.hidden ? "1" : "0")' in js
    assert '"&find=" + encodeURIComponent(q)' in js
    # the box searches what was said; search by meaning is its own button, never the box's Enter
    assert 'id="s-meaning"' in html and 'type="button" id="s-meaning"' in html
    assert 'placeholder="Search what was said in every session"' in html


def test_the_hidden_switch_is_kept_in_this_browser_and_off_by_default():
    js = read("app.js")
    assert 'hidden: false' in js and 'localStorage.getItem(HIDDEN_KEY) === "1"' in js
    assert 'toggleSwitch("Show hidden sessions"' in js


def test_the_preview_says_where_it_left_off_before_anything_else():
    js = read("app.js")
    block = js[js.index("function renderCard()"):js.index("async function loadMachines()")]
    order = [block.index(s) for s in ('"s-left"', '"Found"', '"First ask"', '"Last answer"', '"Open", (b) => openSession', '"Wrap up"')]
    assert order == sorted(order)


def test_every_column_of_a_row_has_a_header_and_a_width_at_each_size():
    js, css = read("app.js"), read("app.css")
    head = re.search(r'const head = el\("div", \{ class: "s-row s-head".*?\]\.map', js, re.S).group(0)
    cols = re.findall(r'\["(\w+)", ', head)
    assert cols == ["state", "name", "fold", "machine", "account", "owner", "where", "folder", "seen", "held", "asks", "acts"]
    # each --cols lists one width per column that is shown at that size
    hidden = {1040: {"where", "folder", "held", "asks"}, 720: {"where", "owner", "folder", "account", "held", "asks"}}
    widths = re.findall(r"\.s-list \{ --cols: ([^;]+); \}", css)
    assert len(widths) == 4
    count = lambda w: len(re.findall(r"minmax\([^)]*\)|\d+px|\d+fr", w))  # noqa: E731
    assert [count(w) for w in widths] == [12, 12, 12 - len(hidden[1040]), 12 - len(hidden[720])]


class Feed:
    """The page's lists, by query: every row (switch on) and only the real chats (switch off)."""

    def __init__(self, every, real):
        self.every, self.real, self.asked = every, real, []

    def get(self, query=None, fresh=False):
        self.asked.append((dict(query or {}), fresh))
        return {"rows": self.real if (query or {}).get("hidden") == "0" else self.every}


def test_the_page_can_act_on_an_old_chat_that_only_the_real_chats_list_holds():
    old = {"key": "here:11111111-2222-3333-4444-555555555555", "sid": "11111111-2222-3333-4444-555555555555"}
    feed = Feed(every=[], real=[old])
    assert sapi.find_row(feed, old["key"]) is old
    assert [q.get("hidden") for q, _ in feed.asked] == [None, "0"]


def test_search_by_meaning_reads_both_of_the_pages_lists(monkeypatch):
    a, b = {"key": "here:a"}, {"key": "here:b"}
    seen = []
    monkeypatch.setattr(sapi, "search", lambda q, rows: seen.append(sorted(r["key"] for r in rows)) or {"hits": []})
    assert sapi.post("/api/sessions/search", {"query": "x"}, Feed(every=[a], real=[a, b]))[0] == 200
    assert seen == [["here:a", "here:b"]]
