"""Runs the page suite of the round, live updates and search under pytest; skips without node."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SUITE = Path(__file__).with_name("round_page.test.mjs")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_round_page_suite_passes():
    proc = subprocess.run(["node", str(SUITE)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    m = re.search(r"(\d+)/(\d+) passed", proc.stdout)
    assert m and m.group(1) == m.group(2) and int(m.group(2)) == 11, proc.stdout


def test_every_comment_box_waits_for_its_pictures():
    """The card and the selection's box add a comment through the same wait the composer is run with."""
    static = SUITE.parents[1] / "static"
    cards, selection = (static / "script-cards.js").read_text(), (static / "selection.js").read_text()
    assert 'submitBtn.addEventListener("click", () => afterUploads(ta, () => {' in cards
    assert selection.count("afterUploads(ta, commit)") == 2 and "commit();" not in selection
