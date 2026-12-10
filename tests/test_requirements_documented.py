"""The requirement must be stated before someone installs, not after.

A user with no python3 had no way to know the plugin needed it: the word
does not appear in the README or in either marketplace description.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_readme_states_requirements_before_install():
    text = ROOT / "README.md"
    body = text.read_text(encoding="utf-8")
    assert "## Requirements" in body, "README needs a Requirements section"
    assert body.index("## Requirements") < body.index("## Install"), \
        "requirements must appear before install instructions"
    section = body[body.index("## Requirements"):body.index("## Install")]
    for token in ("python3", "3.9", "bash", "curl", "node"):
        assert token in section, f"Requirements section must mention {token!r}"
    assert "pip install" in section, \
        "say there is nothing to pip install — it is the question everyone asks"


def test_both_plugin_descriptions_name_the_python_requirement():
    plugins = json.loads(
        (ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )["plugins"]
    for plugin in plugins:
        assert "Python 3.9" in plugin["description"], \
            f"{plugin['name']} description must state the Python requirement"


def test_the_test_tools_install_ready_made_on_every_python():
    """The pinned numpy has no ready-made build for 3.13 or newer, and compiling it fails or takes minutes."""
    from packaging.requirements import Requirement
    lines = [ln for ln in (ROOT / "requirements-test.txt").read_text().splitlines() if ln and not ln.startswith("#")]
    numpy = [r for r in map(Requirement, lines) if r.name == "numpy"]
    for python, want in (("3.9", "==2.0.2"), ("3.12", "==2.0.2"), ("3.13", "==2.3.5"), ("3.14", "==2.3.5")):
        assert [str(r.specifier) for r in numpy if not r.marker or r.marker.evaluate({"python_version": python})] == [want]


def test_every_file_asks_for_one_webcompanion():
    """A lower floor lets uv start a script with a package that lacks what it imports."""
    import re
    import subprocess
    asks = re.compile(r"webcompanion>=([\d.]+)")
    floor = asks.search((ROOT / "requirements-test.txt").read_text()).group(1)
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    other = {}
    for name in tracked:
        f = ROOT / name
        # docs/superpowers holds the dated designs and plans: what was true on their day.
        if name.startswith("docs/superpowers/") or f.suffix not in ("", ".md", ".py", ".sh", ".txt") or not f.is_file():
            continue
        found = set(asks.findall(f.read_text(encoding="utf-8", errors="replace"))) - {floor}
        if found:
            other[name] = sorted(found)
    assert other == {}
