"""The Claude subscriptions a new note may run on, and how full each is.

The use of each account comes from the machine's own command, `@claude account status --json` (env), found on PATH:
Talk reads no file of that tool. A command that is missing, slow or failing means one account, so the Start page shows no
account choice and a note runs as it always did. The reading is kept for CACHE_SECONDS, so opening the page never asks the
command each time; it is read when the page asks, never on a timer.

The page names an account by its name only: the folder (CLAUDE_CONFIG_DIR) is looked up here, never taken from the page.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import shutil
import time

COMMAND = ("@claude", "account", "status", "--json")
CACHE_SECONDS = 60
TIMEOUT = 10
FULL_AT = 99.0   # percent of the week: from here an account is full and cannot be picked

_cache: dict = {"at": 0.0, "rows": []}


def parse(text: str) -> list[dict]:
    """The command's JSON, as rows the page may see: name, percent, resets_at, full, default. Anything else is dropped."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    rows = []
    for a in data if isinstance(data, list) else []:
        if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not a["name"] or not isinstance(a.get("config_dir"), str):
            continue
        pct = a.get("percent")
        pct = float(pct) if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None
        reset = a.get("resets_at")
        reset = float(reset) if isinstance(reset, (int, float)) and not isinstance(reset, bool) else None
        rows.append({"name": a["name"], "config_dir": a["config_dir"], "percent": pct, "resets_at": reset,
                     "full": bool(a.get("full")) or (pct is not None and pct >= FULL_AT), "default": bool(a.get("default"))})
    return rows


async def run_command() -> str:
    exe = shutil.which(COMMAND[0])
    if not exe:
        return ""
    try:
        proc = await asyncio.create_subprocess_exec(exe, *COMMAND[1:], stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except (OSError, asyncio.TimeoutError):
        try:
            proc.kill()
        except (NameError, ProcessLookupError, OSError):
            pass
        return ""
    return out.decode("utf-8", "replace") if proc.returncode == 0 else ""


async def read(environ=None, fresh: bool = False) -> list[dict]:
    """With `fresh`, the command is asked again whatever the cache holds (before a turn runs, and when an account is switched).
    The accounts of this machine (with their folders), or [] when there is one account or none can be read. The account
    this server's own environment names (CLAUDE_CONFIG_DIR) is the default, since that is what a note with no pick runs on."""
    env = os.environ if environ is None else environ
    if fresh or time.monotonic() - _cache["at"] > CACHE_SECONDS or not _cache["at"]:
        rows = parse(await run_command())
        _cache.update(at=time.monotonic(), rows=rows if len(rows) > 1 else [])
    rows = [dict(r) for r in _cache["rows"]]
    own = os.path.realpath(os.path.expanduser(env.get("CLAUDE_CONFIG_DIR") or "")) if env.get("CLAUDE_CONFIG_DIR") else ""
    if own and any(os.path.realpath(r["config_dir"]) == own for r in rows):
        for r in rows:
            r["default"] = os.path.realpath(r["config_dir"]) == own
    return rows


def public(rows: list[dict]) -> list[dict]:
    """What a page is told: never the folder."""
    return [{k: v for k, v in r.items() if k != "config_dir"} for r in rows]


def forget() -> None:
    _cache.update(at=0.0, rows=[])


def until(row: dict) -> str:
    ts = row.get("resets_at")
    return datetime.datetime.fromtimestamp(ts).strftime("%a %H:%M") if ts else "its reset"


def of_folder(rows: list[dict], folder: str | None) -> dict | None:
    """The row whose folder is `folder`; None for no folder or one no row has."""
    if not folder:
        return None
    want = os.path.realpath(os.path.expanduser(folder))
    return next((r for r in rows if os.path.realpath(r["config_dir"]) == want), None)


def card(rows: list[dict], row: dict, why: str) -> dict:
    """What the page needs to offer a note whose account is full: the account, when it opens again, and each other account that
    has room (name and share of the week; never a folder). `why` is "limit" (a run was refused) or "full" (the reading says so)."""
    return {"account": row["name"], "until": row.get("resets_at"), "why": why,
            "others": [{"name": r["name"], "percent": r.get("percent"), "resets_at": r.get("resets_at")}
                       for r in rows if r["name"] != row["name"] and not r["full"]]}
