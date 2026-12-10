"""plugins/pages/tools/self_update.py: what another session does meanwhile, a slow network and the off switch."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "plugins" / "pages" / "tools" / "self_update.py"
spec = importlib.util.spec_from_file_location("self_update_safety", SCRIPT)
su = importlib.util.module_from_spec(spec)
spec.loader.exec_module(su)
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args], check=True,
                          capture_output=True, text=True, env=ENV).stdout.strip()


@pytest.fixture()
def world(tmp_path):
    """(up, here): a clone that pushes, and the clone under test, one commit behind origin."""
    origin, up, here = tmp_path / "origin.git", tmp_path / "up", tmp_path / "here"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=ENV)
    subprocess.run(["git", "clone", "-q", str(origin), str(up)], check=True, env=ENV, capture_output=True)
    git(up, "checkout", "-q", "-B", "main")
    for n, text in enumerate(("one", "two")):
        (up / "README").write_text(text)
        git(up, "add", "README")
        git(up, "commit", "-q", "-m", text)
        git(up, "push", "-q", "origin", "main")
        if n == 0:
            subprocess.run(["git", "clone", "-q", str(origin), str(here)], check=True, env=ENV)
    return up, here


def during_the_fetch(monkeypatch, act):
    real = su._git

    def fake(repo, *args, **kw):
        out = real(repo, *args, **kw)
        if args[0] == "fetch":
            act()
        return out
    monkeypatch.setattr(su, "_git", fake)


def test_a_branch_checked_out_while_it_fetches_is_not_moved(world, monkeypatch):
    _, here = world
    before, said = git(here, "rev-parse", "HEAD"), []
    during_the_fetch(monkeypatch, lambda: git(here, "checkout", "-q", "-b", "work"))
    assert su.here(here, say=said.append, force=True) is False
    assert git(here, "rev-parse", "HEAD") == before
    assert "on branch work" in said[-1]


def test_an_edit_made_while_it_fetches_stops_the_update(world, monkeypatch):
    _, here = world
    (here / "other").write_text("x")
    said = []

    def edit():
        git(here, "add", "other")
    during_the_fetch(monkeypatch, edit)
    assert su.here(here, say=said.append, force=True) is False
    assert "uncommitted changes" in said[-1]


def test_a_checkout_whose_state_cannot_be_read_is_not_touched(world, monkeypatch):
    _, here = world
    before, said, real = git(here, "rev-parse", "HEAD"), [], su._git

    def fake(repo, *args, **kw):
        if args[0] == "status":
            return subprocess.CompletedProcess(args, 128, "", "fatal")
        return real(repo, *args, **kw)
    monkeypatch.setattr(su, "_git", fake)
    assert su.here(here, say=said.append, force=True) is False
    assert git(here, "rev-parse", "HEAD") == before


def test_a_slow_network_is_one_failed_try_of_the_wait(world, monkeypatch):
    up, here = world
    real, tries = su._git, []

    def fake(repo, *args, **kw):
        tries.append(args[0])
        if len(tries) == 1:
            raise subprocess.TimeoutExpired("git", 20)
        return real(repo, *args, **kw)
    monkeypatch.setattr(su, "_git", fake)
    assert su.wait_for_origin(here, git(up, "rev-parse", "HEAD"), tries=2, pause=0) is True


def test_a_push_that_another_one_landed_on_top_of_still_counts(world):
    up, here = world
    assert su.wait_for_origin(here, git(up, "rev-parse", "HEAD~1"), tries=1, pause=0) is True
    assert su.wait_for_origin(here, "3" * 40, tries=1, pause=0) is False


@pytest.mark.parametrize("cmd", ["here", "all"])
def test_the_off_switch_turns_the_command_off(world, tmp_path, cmd):
    _, here = world
    tools = here / "plugins" / "pages" / "tools"
    tools.mkdir(parents=True)
    (tools / "self_update.py").write_text(SCRIPT.read_text())
    before = git(here, "rev-parse", "HEAD")
    env = {k: v for k, v in ENV.items() if not k.startswith(("GLASSHOUSE_", "CLAUDE_ANNOTATE_", "PYTEST_"))}
    run = lambda **e: subprocess.run([sys.executable, str(tools / "self_update.py"), cmd], env={**env, **e},  # noqa: E731
                                     capture_output=True, text=True, timeout=60)
    r = run(CLAUDE_ANNOTATE_NO_UPDATE="1")
    assert r.returncode == 0 and git(here, "rev-parse", "HEAD") == before
    run()
    assert git(here, "rev-parse", "HEAD") != before
