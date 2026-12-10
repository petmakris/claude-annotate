"""plugins/pages/bin/pages-run, called from a user's folder that holds files of the same names as the plugin's."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "plugins" / "pages" / "bin" / "pages-run"


def run(cwd, *args, **env):
    base = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV", "UV_PYTHON")}
    return subprocess.run([str(BIN), *args], cwd=cwd, env={**base, **env}, capture_output=True, text=True, timeout=120)


@pytest.fixture()
def theirs(tmp_path):
    """A user's repository with a `skills` package and a `json.py` of its own."""
    (tmp_path / "skills" / "annotate").mkdir(parents=True)
    (tmp_path / "skills" / "__init__.py").write_text("")
    (tmp_path / "skills" / "annotate" / "__init__.py").write_text("")
    (tmp_path / "json.py").write_text("raise SystemExit('the json.py of the user ran')\n")
    return tmp_path


def test_a_helper_runs_the_plugins_code_not_the_users(theirs):
    r = run(theirs, "progress", "--help")
    assert r.returncode == 0, r.stderr
    assert "--sid" in r.stdout


def test_a_python_snippet_runs_the_plugins_code_not_the_users(theirs):
    r = run(theirs, "python", "-c", "import json, skills.annotate.progress as p; print(json.dumps(p.__file__))")
    assert r.returncode == 0, r.stderr
    assert str(ROOT) in r.stdout


def test_a_helper_gets_its_arguments_and_its_exit_code(tmp_path):
    r = run(tmp_path, "progress", "--sid", "x", "--no-such flag")
    assert r.returncode == 2 and "unrecognized arguments: --no-such flag" in r.stderr


def test_a_script_still_imports_the_file_beside_it(tmp_path):
    (tmp_path / "mine.py").write_text("X = 'beside'\n")
    (tmp_path / "go.py").write_text("import mine; print(mine.X)\n")
    assert run(tmp_path, "python", str(tmp_path / "go.py")).stdout == "beside\n"


def test_a_python_version_pinned_in_the_users_folder_is_not_the_plugins(tmp_path):
    # A version no machine has, so the pin would fail whatever is installed.
    (tmp_path / ".python-version").write_text("3.99\n")
    r = run(tmp_path, "progress", "--help")
    assert r.returncode == 0, r.stderr


def test_the_users_virtual_environment_is_not_the_plugins(tmp_path):
    venv = tmp_path / "venv"
    subprocess.run(["uv", "venv", "-q", str(venv)], check=True, cwd=tmp_path)
    r = run(tmp_path, "python", "-c", "import sys; print(sys.path)", VIRTUAL_ENV=str(venv))
    assert r.returncode == 0 and str(venv) not in r.stdout, r.stdout + r.stderr
