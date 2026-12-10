"""tools/audit_tests.py: it starts from a commit that exists, sees a file that moved, stops a bug that never ends, and
runs each plugin's suite alone."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("audit_tests_tool", ROOT / "tools" / "audit_tests.py")
at = importlib.util.module_from_spec(spec)
spec.loader.exec_module(at)
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
BODY = "".join(f"x{i} = {i}\n" for i in range(30))


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    """A repository of two plugins; `repo.git(...)` runs git in it."""
    root = tmp_path / "repo"
    for d in ("plugins/pages/skills/draw", "plugins/talk/skills/side", "plugins/talk/skills/stage/tests"):
        (root / d).mkdir(parents=True)
    (root / "plugins/talk/skills/side/old.py").write_text(BODY)
    (root / "plugins/pages/skills/draw/draw.py").write_text(BODY)
    (root / "plugins/talk/skills/stage/tests/test_x.py").write_text("")

    class Repo:
        path = root

        @staticmethod
        def git(*args):
            return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                                  check=True, capture_output=True, text=True, env=ENV).stdout.strip()

        @classmethod
        def commit(cls):
            cls.git("add", "-A")
            cls.git("commit", "-q", "-m", "x")
            return cls.git("rev-parse", "HEAD")
    Repo.git("init", "-q", "-b", "main")
    Repo.first = Repo.commit()
    monkeypatch.setattr(at, "ROOT", root)
    monkeypatch.setattr(at, "MARKER", root / "last-audit")
    return Repo


def test_a_marker_naming_a_commit_that_is_gone_is_not_a_crash(repo, capsys):
    (repo.path / "last-audit").write_text("68fde5ec8182d71519ff47fd7111d9b17eae4406\n")
    base = at.last_audit()
    assert repo.git("rev-parse", base) == repo.first
    assert "68fde5e is not in this repository" in capsys.readouterr().err


def test_a_marker_naming_a_commit_that_exists_is_the_base(repo):
    (repo.path / "last-audit").write_text(repo.first + "\n")
    assert at.last_audit() == repo.first


def test_a_file_that_moved_is_audited_on_the_lines_that_changed(repo):
    repo.git("mv", "plugins/talk/skills/side/old.py", "plugins/talk/skills/side/new.py")
    (repo.path / "plugins/talk/skills/side/new.py").write_text(BODY.replace("x3 = 3\n", "x3 = 4\n"))
    repo.commit()
    assert at.changed_lines(repo.first) == {"plugins/talk/skills/side/new.py": {4}}


def test_a_skill_with_no_tests_runs_its_plugins_suite_and_never_both(repo):
    assert at.tests_for("plugins/pages/skills/draw/draw.py") == ["plugins/pages"]
    assert at.tests_for("plugins/talk/skills/stage/stage.py") == ["plugins/talk/skills/stage/tests"]


def test_a_bug_that_never_ends_is_killed_with_all_it_started(tmp_path, monkeypatch):
    # The runner starts a child that holds its output open, as uv does with pytest.
    child = tmp_path / "pid"
    code = (f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            f"open({str(child)!r}, 'w').write(str(p.pid)); p.wait()")
    monkeypatch.setattr(at, "PYTEST", [sys.executable, "-c", code])
    monkeypatch.setattr(at, "RUN_LIMIT_S", 2)
    t0 = time.time()
    status, _, last = at.run_tests(tmp_path, [])
    assert status == "fail" and "still running" in last and time.time() - t0 < 20
    for _ in range(50):
        try:
            os.kill(int(child.read_text()), 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise AssertionError("the tests it started are still running")


@pytest.mark.parametrize("paths, want", [([], [["plugins/pages"], ["plugins/talk"]]),
                                         (["plugins/talk/skills/stage/tests"], [["plugins/talk/skills/stage/tests"]])])
def test_redundant_measures_each_plugin_alone(repo, tmp_path, monkeypatch, paths, want):
    fakes, log = tmp_path / "bin", tmp_path / "runs"
    fakes.mkdir()
    (fakes / "uv").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
    (fakes / "uv").chmod(0o755)
    monkeypatch.setitem(at.ENV, "PATH", f"{fakes}:{os.environ['PATH']}")
    monkeypatch.setenv("PATH", f"{fakes}:{os.environ['PATH']}")

    class Args:
        out = str(tmp_path / "out")
    Args.paths = paths
    assert at.redundant(Args) == 0
    runs = [ln.split() for ln in log.read_text().splitlines() if " -m pytest " in ln]
    assert [[w for w in r if w.startswith("plugins/")] for r in runs] == want
    assert [next(w for w in r if w.startswith("--cov=")) for r in runs] == [
        f"--cov={'/'.join(w[0].split('/')[:2])}/skills" for w in want]
    assert all(r[r.index("--python") + 1] == "3.12" for r in runs)
