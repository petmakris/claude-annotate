"""bin/ide-review-run: the one command every ask_diff, walkthrough and app_map reference calls.

Claude Code puts `<plugin root>/bin` on PATH (for --plugin-dir and marketplace installs alike), so a script there is
callable by name from any directory.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BIN = REPO / "bin" / "ide-review-run"


def _run(*args, cwd, env=None):
    base = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    return subprocess.run([str(BIN), *args], cwd=cwd, env={**base, **(env or {})},
                          capture_output=True, text=True, timeout=60)


def test_it_is_executable():
    assert BIN.is_file() and os.access(BIN, os.X_OK)


def test_it_runs_a_module_from_any_directory(tmp_path):
    for cmd in ("ask_diff.push", "walkthrough.push"):
        r = _run(cmd, "--help", cwd=tmp_path)
        assert r.returncode == 0, (cmd, r.stderr)
        assert "--cwd" in r.stdout, cmd


def test_an_unknown_command_names_the_real_ones(tmp_path):
    r = _run("nope", cwd=tmp_path)
    assert r.returncode != 0
    assert "root" in r.stderr and "python" in r.stderr


def test_no_python_is_a_sentence_not_a_traceback(tmp_path):
    r = _run("ask_diff.push", "--help", cwd=tmp_path, env={"PATH": "/nonexistent"})
    assert r.returncode != 0
    assert "python3 was not found" in r.stderr


def test_no_uv_is_a_sentence_not_a_traceback(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(shutil.which("python3"))
    r = _run("ask_diff.push", "--help", cwd=tmp_path, env={"PATH": str(bin_dir)})
    assert r.returncode != 0
    assert "uv was not found" in r.stderr
    assert "webcompanion" in r.stderr and "/doctor" in r.stderr


def test_every_helper_runs_under_uv_with_the_webcompanion_floor():
    text = BIN.read_text()
    assert "WEBCOMPANION='webcompanion>=1.2'" in text
    assert text.count("uv run -q --no-project --with \"$WEBCOMPANION\" python") == 2


def test_root_prints_the_plugin_root(tmp_path):
    r = _run("root", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert Path(r.stdout.strip()).resolve() == REPO.resolve()


def test_python_runs_with_the_plugin_root_importable(tmp_path):
    r = _run("python", "-c", "import skills.ask_diff.push, os; print(os.getcwd())", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert Path(r.stdout.strip()).resolve() == tmp_path.resolve()


def test_a_bare_name_is_not_a_command(tmp_path):
    # `diff` exists only as skills/ask_diff/diff.py; without the skill prefix it resolves to nothing.
    r = _run("diff", cwd=tmp_path)
    assert r.returncode == 2
    assert "not a command" in r.stderr


def test_dot_dot_cannot_walk_out_of_skills(tmp_path):
    r = _run("..bin.ide-review-run", cwd=tmp_path)
    assert r.returncode == 2
