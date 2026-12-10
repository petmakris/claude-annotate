"""The pre-push hook: it blocks a push whose suite fails, says why, and never blocks one whose suite passed."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".githooks" / "pre-push"
SHA = "1" * 40
PUSH = f"refs/heads/main {SHA} refs/heads/main {'2' * 40}\n"

# Stands in for uv: it writes down each run and fails the one whose words hold $FAIL.
UV = """#!/bin/sh
echo "$*" >> "$RUNS"
case "$*" in *"${FAIL:-nothing-fails}"*) echo "BROKEN: $FAIL"; exit 1 ;; esac
echo "ok"
"""


@pytest.fixture()
def push(tmp_path):
    repo, fakes = tmp_path / "a repo", tmp_path / "bin"
    (repo / ".githooks").mkdir(parents=True)
    (repo / "sub").mkdir()
    fakes.mkdir()
    shutil.copy(HOOK, repo / ".githooks" / "pre-push")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_"))}
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    for name, body in (("uv", UV), ("python3", '#!/bin/sh\necho "$*" >> "$UPDATES"\n')):
        (fakes / name).write_text(body)
        (fakes / name).chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env.update(PATH=f"{fakes}:{env['PATH']}", HOME=str(home), RUNS=str(tmp_path / "runs"), UPDATES=str(tmp_path / "updates"))

    def run(refs=PUSH, cwd=repo, **extra):
        return subprocess.run([str(repo / ".githooks" / "pre-push")], cwd=cwd, env={**env, **extra}, input=refs,
                              capture_output=True, text=True, timeout=30)
    run.tmp, run.repo = tmp_path, repo
    return run


def test_a_green_suite_lets_the_push_through_from_any_folder(push):
    for cwd in (push.repo, push.repo / "sub"):
        r = push(cwd=cwd)
        assert r.returncode == 0, r.stderr
    assert "pytest plugins/pages" in (push.tmp / "runs").read_text()


@pytest.mark.parametrize("fails", ["compileall", "pytest plugins/pages -q --collect-only", "pytest tests -q --collect-only",
                                   "pytest plugins/talk -q -p", "pytest tests -q -p"])
def test_a_failing_run_blocks_the_push_and_says_what_failed(push, fails):
    r = push(FAIL=fails)
    assert r.returncode == 1
    assert f"BROKEN: {fails}" in r.stderr
    assert "Push blocked." in r.stderr


def test_a_home_that_cannot_hold_the_log_never_blocks_a_passed_push(push):
    r = push(HOME="/dev/null")
    assert r.returncode == 0, r.stderr


def test_deleting_main_starts_no_update(push):
    r = push(refs=f"(delete) {'0' * 40} refs/heads/main {SHA}\n")
    assert r.returncode == 0, r.stderr
    assert "update once GitHub has" not in r.stderr


def test_pushing_main_starts_the_update_and_a_branch_does_not(push):
    assert "update once GitHub has 1111111" in push().stderr
    r = push(refs=f"refs/heads/x {SHA} refs/heads/x {SHA}\n")
    assert r.returncode == 0 and "update once GitHub has" not in r.stderr
