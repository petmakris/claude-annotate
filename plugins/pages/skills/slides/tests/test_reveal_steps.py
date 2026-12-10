"""deck.js: the extra 'whole slide' press exists only on slides where a reveal fades something back."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DECK_JS = Path(__file__).resolve().parent.parent / "framework" / "deck.js"


def _fades_back(cases):
    src = DECK_JS.read_text()
    fn = re.search(r"function fadesBack\(sl\) \{.*?\}\n", src, re.S)
    assert fn, "deck.js has no fadesBack"
    js = fn.group(0) + """
const mk = c => ({ closest: s => c.underFocus ? {} : null,
                   querySelector: s => (c.hasFocus || c.hasDim) ? {} : null });
console.log(JSON.stringify(%s.map(c => fadesBack(mk(c)))));
""" % json.dumps(cases)
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_only_a_slide_that_fades_gets_the_extra_whole_slide_press():
    cases = [{}, {"underFocus": True}, {"hasFocus": True}, {"hasDim": True}]
    assert _fades_back(cases) == [False, True, True, True]
    assert "keys.length + (fadesBack(sl) ? 1 : 0)" in DECK_JS.read_text()


def _stepping(selectors):
    src = DECK_JS.read_text()
    start = src.index("  const STEP_IN = ")
    end = src.index("  function scopeRevealRules()")
    js = src[start:end] + """
console.log(JSON.stringify(%s.map(s => steppingSelector(s))));
""" % json.dumps(selectors)
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_reveal_rule_gets_a_copy_for_the_slide_stepped_in_the_scrolling_view():
    IN = ":is(.slide.stepping, .slide.stepping *)"
    OUT = ":not(.slide.stepping, .slide.stepping *)"
    got = _stepping([
        "body.present .frag",
        "body.present #one-tool:has(.hs-m1.frag-on) .hs-wiki",
        "body.present .x::before",
        "body.present .focus .frag.frag-on.frag-past, body.present .frag-dim",
        "body:not(.present) [data-out]",
        "body.present .slide.current",
        "body.present .slide",
        "body.present .present-bar",
        "body.present .step-ctl",
        ".plain .rule",
    ])
    assert got[0] == {"add": "body:not(.present) .frag" + IN, "keep": None}
    assert got[1]["add"] == "body:not(.present) #one-tool:has(.hs-m1.frag-on) .hs-wiki" + IN
    assert got[2]["add"] == "body:not(.present) .x" + IN + "::before"
    assert got[3]["add"] == "body:not(.present) .focus .frag.frag-on.frag-past" + IN + ", body:not(.present) .frag-dim" + IN
    # the scrolling view's finished state stops applying inside the stepping slide
    assert got[4] == {"add": "", "keep": "body:not(.present) [data-out]" + OUT}
    # the harness's own rules (the slide box, the bars, the control) get no copy
    assert [g["add"] for g in got[5:9]] == ["", "", "", ""]
    assert got[9] == {"add": "", "keep": None}


def test_the_step_control_is_hidden_while_presenting_and_in_print():
    css = (DECK_JS.parent / "deck.css").read_text()
    assert "body.present .step-ctl{display:none}" in css
    assert "@media print{.step-ctl{display:none}}" in css


def test_reveal_on_scroll_has_a_switch_and_never_reaches_print():
    js = DECK_JS.read_text()
    css = (DECK_JS.parent / "deck.css").read_text()
    assert "Reveal on scroll" in js and "aria-pressed" in js
    assert "localStorage.setItem(SR_KEY" in js
    # the copied reveal rules are screen-only, and print lets go of the pins
    assert "'@media screen{\\n' + extra.join('\\n')" in js
    assert "@media print{.pin-wrap{height:auto!important}.slide.pinned{position:relative!important;top:auto!important}}" in css
    # present mode turns the pins off and exit brings them back
    assert "srWas = srOn;\n    srDisable();" in js and "if (srWas) { srWas = false; srEnable(); }" in js


def test_reveal_on_scroll_follows_the_scroll_and_overlaps_neighbouring_steps():
    js = DECK_JS.read_text()
    fn = re.search(r"const SR_OVERLAP = [\d.]+;.*?\n", js)
    win = re.search(r"  function srWindow\(N, k\) \{.*?\}\n", js)
    assert fn and win, "deck.js has no SR_OVERLAP or srWindow"
    out = subprocess.run(["node", "-e", fn.group(0) + win.group(0) +
                          "console.log(JSON.stringify([1,3,6].map(N => Array.from({length:N}, (_, k) => srWindow(N, k)))))"],
                         capture_output=True, text=True, check=True).stdout
    for wins in json.loads(out):
        assert wins[0][0] == 0 and abs(wins[-1][1] - 1) < 1e-9
        # each step starts before the one before it has finished
        assert all(b[0] < a[1] for a, b in zip(wins, wins[1:]))
    # the scroll seeks paused animations; CSS transitions on the slide are off so they cannot fight them
    assert "an.pause();" in js and "a.currentTime = t * 1000" in js
    assert ".slide.scrubbing,.slide.scrubbing *{transition:none!important}" in (DECK_JS.parent / "deck.css").read_text()


def test_reveal_on_scroll_shows_a_progress_rail_beside_the_slide_instead_of_the_step_pill():
    js = DECK_JS.read_text()
    css = (DECK_JS.parent / "deck.css").read_text()
    # the rail rides in a sticky box after the slide, so the browser moves it with the slide
    assert "sl.after(p.railBox);" in js and ".sr-railbox{position:sticky" in css
    assert "document.body.dataset.railPlace || 'right'" in js
    # its present-mode rule is never copied onto the stepping slide, and it never prints
    assert "step-ctl|sr-rail)\\b" in js
    assert "body.present .sr-rail{display:none}" in css and "@media print{.sr-rail{display:none}}" in css
    assert ".reveal-scroll .step-ctl{display:none!important}" in css


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_find_in_page_and_typing_an_f_do_not_start_the_presentation():
    src = DECK_JS.read_text()
    start = src.index("  window.addEventListener('keydown', (e) => {")
    handler = src[start:src.index("  window.addEventListener('resize', () => { on ? fit()")]
    js = """
let did = [], on = false, stepping = -1, hear;
const window = { addEventListener: (_, f) => { hear = f; } }, document = {};
const enter = () => did.push("present"), exit = () => did.push("leave"), stepSlide = () => did.push("move");
%s
const press = (key, more = {}) => {
  did = []; let kept = true;
  hear({ key, target: { tagName: "BODY" }, preventDefault() { kept = false; }, ...more });
  return did.join() + (kept ? "" : "!");
};
console.log(JSON.stringify([press("f"), press("f", { metaKey: true }), press("f", { ctrlKey: true }),
  press("f", { target: { tagName: "TEXTAREA" } }), press("ArrowLeft", { altKey: true }), press("ArrowLeft")]));
""" % handler
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout or "null") == ["present!", "", "", "", "", "move!"], out.stderr
