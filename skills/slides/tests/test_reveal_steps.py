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
