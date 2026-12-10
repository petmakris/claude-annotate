"""The talker: a fast Claude that answers in the call at once, while the session (the worker) does real work.

On by default; TALK_TALKER=0 turns it off. Each turn goes to the talker first. It answers from the
call's transcript alone, in a few spoken sentences, and ends with [[worker]] when the turn needs the worker: files,
code, tools, anything to check. Then the turn goes to the session as today, with the talker's words beside it, so the
session adds what is new and never repeats them. The talker runs `claude -p` with no tools, no MCP servers and no
settings, so it starts in about two seconds.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil

MODEL = os.environ.get("TALK_TALKER_MODEL", "claude-sonnet-5-5")
TIMEOUT_S = 20.0
HISTORY = 40  # the last entries of the call the talker reads
WORKER_TAG = re.compile(r"\[\[\s*worker\s*\]\]", re.IGNORECASE)

RULES = """You are the voice of a Claude Code session in a spoken call with its user. Your words are read aloud at once.
Behind you works the worker: the same Claude with the user's files, code, tools, history and the internet. It is slow.

Answer the user's last turn now, in one to three short spoken sentences. Plain words, no markdown, no lists, no code.
Answer in the language the user spoke.

What you may answer yourself:
- anything already said in the call's transcript (repeat it, explain it, compare it, give an opinion on it),
- general knowledge that does not depend on the user's own projects, files, tickets or data,
- small talk, thanks, a go-ahead, a clarifying question.

Everything else goes to the worker: the user's code, files, git, tickets, documents, messages, numbers, anything to
check, look up, run, build or change. For such a turn say in one sentence what the worker is checking, optionally ask
one useful question while it works, and end your answer with the tag [[worker]].

Never state a fact about the user's projects that is not in the transcript. Never say the worker found something it
did not. When unsure, hand it to the worker. When the user asks for something to be made or changed, hand it to the
worker."""


def claude_bin() -> str:
    """The claude program: on PATH, else where its installer puts it, since a service runs without a login PATH."""
    found = shutil.which("claude")
    if found:
        return found
    local = os.path.expanduser("~/.local/bin/claude")
    return local if os.path.exists(local) else "claude"


def enabled() -> bool:
    """Off unless TALK_TALKER is 1, true, yes or on. Off by default since 6 December 2026: its quick answers often had nothing
    real to say ("Glad you like it", "I'm having the worker check..."), and the user wants every answer from the session."""
    return os.environ.get("TALK_TALKER", "").strip().lower() in ("1", "true", "yes", "on")


def transcript(entries: list[dict], topic: str) -> str:
    """The call so far, as the talker reads it: who said what, the boards by title, the worker's status lines."""
    lines = [f"Topic of the call: {topic}", ""]
    for e in entries[-HISTORY:]:
        who, text = e.get("who"), (e.get("text") or "").strip()
        if not text or e.get("withdrawn"):
            continue
        if who == "you":
            lines.append(f"User: {text}")
        elif who == "claude":
            lines.append(f"{'You (talker)' if e.get('talker') else 'Worker'}: {text}")
        elif who == "board":
            lines.append(f"(On the stage: {text})")
        elif who == "status":
            lines.append(f"(Worker is {text})")
    return "\n".join(lines)


def split(reply: str) -> tuple[str, bool]:
    """The words to say, and whether the worker is needed."""
    needs = bool(WORKER_TAG.search(reply))
    return WORKER_TAG.sub("", reply).strip(), needs


async def ask(entries: list[dict], topic: str) -> tuple[str, bool]:
    """The talker's answer to the last turn: (words, needs the worker). On any failure: ("", True), so the worker
    answers as it does without a talker."""
    prompt = transcript(entries, topic) + "\n\nAnswer the user's last turn now."
    cmd = [claude_bin(), "-p", "--model", MODEL, "--output-format", "text", "--tools", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "",
           "--system-prompt", RULES]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, cwd=os.path.expanduser("~"))
        out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), TIMEOUT_S)
    except (OSError, asyncio.TimeoutError) as error:
        print(f"talker: {type(error).__name__}: {error}", flush=True)
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        return "", True
    if proc.returncode != 0:
        print(f"talker: claude exited {proc.returncode}: {err.decode(errors='replace').strip()[:200]}", flush=True)
        return "", True
    return split(out.decode(errors="replace"))
