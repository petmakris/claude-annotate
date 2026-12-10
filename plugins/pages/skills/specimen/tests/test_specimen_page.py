import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_redraw_keeps_the_comment_being_written_and_a_reconnect_shows_what_changed():
    suite = Path(__file__).parent / "js" / "specimen_page.test.mjs"
    done = subprocess.run(["node", str(suite)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
