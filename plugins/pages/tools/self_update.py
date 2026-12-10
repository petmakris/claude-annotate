#!/usr/bin/env python3
"""Keep glasshouse checkouts on the latest main, driven by events, never by a timer.

One event calls this:

- **A push to main.** `.githooks/pre-push` starts `self_update.py all --wait <sha>`
  in the background once the suite passed. It waits until GitHub holds the pushed commit,
  updates this machine's own checkout, then every other machine named in
  `GLASSHOUSE_UPDATE_HOSTS` (ssh aliases separated by spaces, exported by the env repo) over ssh.
  Without that variable it updates this computer only and says so in one line.

`here` never blocks the work that called it and never goes over local work: on another branch,
with uncommitted changes, with local commits, or without network, it says so in one line and
leaves the checkout as it is. It always exits 0. `CLAUDE_ANNOTATE_NO_UPDATE=1` turns it off;
it is also off inside pytest.

`@claude fleet-update` (env repo) runs `all` by hand.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence

REPO = Path(__file__).resolve().parents[3]  # tools/ is in plugins/pages/ of the checkout


FETCH_TIMEOUT = 20


def home_checkout() -> Path:
    """The machine's own checkout, which skills run from (a push may come from a worktree)."""
    p = Path(os.environ.get("GLASSHOUSE_HOME") or os.environ.get("CLAUDE_ANNOTATE_HOME") or REPO).expanduser()
    return p if (p / ".git").exists() else REPO


def _git(repo: Path, *args: str, timeout: int = FETCH_TIMEOUT) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout)


def _out(repo: Path, *args: str) -> str:
    r = _git(repo, *args)
    return r.stdout.strip() if r.returncode == 0 else ""


def disabled() -> bool:
    return bool(os.environ.get("CLAUDE_ANNOTATE_NO_UPDATE") or os.environ.get("PYTEST_CURRENT_TEST"))


def _busy(repo: Path) -> str:
    """Why this checkout must not move now, or ""."""
    branch = _out(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        return f"on branch {branch or '?'}, not main"
    status = _git(repo, "status", "--porcelain", "--untracked-files=no")
    if status.returncode != 0:
        return "could not read its state"
    return "uncommitted changes" if status.stdout.strip() else ""


def here(repo: Path = REPO, say=print, force: bool = False) -> bool:
    """Fast-forward this checkout to origin/main when that is safe. True when HEAD moved."""
    if disabled() and not force:
        return False
    try:
        if not (repo / ".git").exists():
            return False
        why = _busy(repo)
        if why:
            say(f"glasshouse: {why}; not updating")
            return False
        if _git(repo, "fetch", "-q", "origin", "main").returncode != 0:
            say("glasshouse: could not reach origin; using the checkout as it is")
            return False
        # The fetch takes seconds and other sessions work in this checkout: what was true before it may not be now.
        why = _busy(repo)
        if why:
            say(f"glasshouse: {why}; not updating")
            return False
        ahead = _out(repo, "rev-list", "--count", "origin/main..HEAD")
        behind = _out(repo, "rev-list", "--count", "HEAD..origin/main")
        if ahead not in ("", "0"):
            say(f"glasshouse: {ahead} local commit(s) not on origin; not updating")
            return False
        if behind in ("", "0"):
            return False
        old = _out(repo, "rev-parse", "HEAD")
        if _git(repo, "merge", "--ff-only", "-q", "origin/main").returncode != 0:
            say("glasshouse: fast-forward failed; using the checkout as it is")
            return False
        new = _out(repo, "rev-parse", "HEAD")
        say(f"glasshouse: updated {old[:7]}..{new[:7]} ({behind} commit(s))")
        return True
    except (OSError, subprocess.SubprocessError) as e:
        say(f"glasshouse: update skipped ({e.__class__.__name__})")
        return False


def wait_for_origin(repo: Path, sha: str, tries: int = 24, pause: float = 5.0) -> bool:
    """Wait until origin's main is `sha` or holds it (the push landed). False when it never does."""
    for _ in range(tries):
        try:
            if _out(repo, "ls-remote", "origin", "refs/heads/main").split("\t")[0] == sha:
                return True
            # A later push may have landed on top of it already.
            if (_git(repo, "fetch", "-q", "origin", "main").returncode == 0
                    and _git(repo, "merge-base", "--is-ancestor", sha, "FETCH_HEAD").returncode == 0):
                return True
        except subprocess.TimeoutExpired:
            pass  # a slow network is one failed try, never the end of the wait
        time.sleep(pause)
    return False


def update_hosts(env: Optional[dict] = None) -> List[str]:
    """The ssh alias of every other machine to update, from `GLASSHOUSE_UPDATE_HOSTS` (`CLAUDE_ANNOTATE_UPDATE_HOSTS`, its old name, still read)."""
    env = os.environ if env is None else env
    seen: List[str] = []
    for host in (env.get("GLASSHOUSE_UPDATE_HOSTS") or env.get("CLAUDE_ANNOTATE_UPDATE_HOSTS") or "").split():
        if host not in seen:
            seen.append(host)
    return seen


# What each other machine runs: this script when its checkout has it, else a plain fast-forward
# pull (a checkout from before this script existed), which then brings the script along.
REMOTE = (
    "cd ~/projects/glasshouse && if [ -f plugins/pages/tools/self_update.py ]; "
    "then CLAUDE_ANNOTATE_NO_UPDATE= python3 plugins/pages/tools/self_update.py here; "
    "else git pull -q --ff-only && echo 'pulled (no self_update.py there yet)'; fi"
)


def everywhere(repo: Path = REPO, say=print, env: Optional[dict] = None) -> int:
    status = 0
    here(repo, say=say, force=True)
    hosts = update_hosts(env)
    if not hosts:
        say("glasshouse: GLASSHOUSE_UPDATE_HOSTS is not set; updated this computer only")
    for host in hosts:
        name = host
        try:
            r = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, REMOTE],
                capture_output=True, text=True, timeout=120,
            )
            text = (r.stdout + r.stderr).strip()
            say(f"{name}: {text or ('up to date' if r.returncode == 0 else f'exit {r.returncode}')}")
            status |= int(r.returncode != 0)
        except (OSError, subprocess.SubprocessError) as e:
            say(f"{name}: not reached ({e.__class__.__name__})")
            status = 1
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("here", help="fast-forward this checkout when it is safe (the default)")
    a = sub.add_parser("all", help="this checkout, then every machine in GLASSHOUSE_UPDATE_HOSTS")
    a.add_argument("--wait", default="", help="first wait until origin's main is this commit (after a push)")
    a.add_argument("--since", default="", help=argparse.SUPPRESS)  # an older pre-push hook still passes it
    args = ap.parse_args(argv)
    if disabled():
        print("glasshouse: updating is turned off here; nothing updated")
        return 0
    if args.cmd == "all":
        repo = home_checkout()
        if args.wait and not wait_for_origin(repo, args.wait):
            print(f"glasshouse: origin never showed {args.wait[:7]}; nothing updated")
            return 1
        return everywhere(repo)
    here(REPO, force=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
