"""Claude as the answerer of a note that no session owns.

A note made from the page has no Claude Code session behind it. When a turn is sent (Send, a Refine, a press on a
question card), Talk runs Claude itself, one run for each turn:

    $TALK_CLAUDE_COMMAND -p --session-id <new id> --name talk-<call8>-<slug> ...     the first turn
    $TALK_CLAUDE_COMMAND -p --resume <id> ...                                         every later turn

in the note's working folder. Nothing runs between turns and nothing is written to a session's inbox: the session is
a file, so a restart loses nothing and `claude --resume <id>` in a terminal shows every turn. What Claude says on
stdout is the answer. This file builds the command and the prompt and reads the run; it knows nothing of the server.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
RECIPE = SKILL_DIR / "references" / "refine.md"
PROJECT_CHOICES_MAX = 8      # an ask card holds at most this many folders
STATUS_EVERY_S = 15.0        # a run in progress tells the turn queue it is alive this often
NO_ANSWER = "Claude ended the turn with no words"

RULES = (
    "You are answering inside Talk, a page where a person dictates and types notes to you. Your words are shown in a "
    "narrow panel and may be read aloud: write plain sentences in short paragraphs, with no markdown, no bullet "
    "symbols, no code fences and no tables. Answer what was asked and stop. When you need the person to choose "
    "before you can go on, end your message with one question card, written exactly as "
    "[[ask: the question | first choice | second choice]] (two to five choices, a few words each); the page says the "
    "question itself, so write nothing before the card and nothing after it. You may use your tools in the working folder when the person asks for work."
)
# What every turn tells Claude about the stage (the call page reports whether a stage fits on it, Server.stage_fields): a call with no
# stage in front of the user is voice-only. A session answering a /talk call gets the same words in its TALK_TURN's `stage_note`.
VOICE_ONLY_NOTE = (
    "No stage is in front of the user: they are only listening and speaking, so this call is voice-only. Answer for the ear: "
    "short, spoken sentences, with no code, tables, lists or \"as you can see\". Put nothing on the stage: no [[show]], [[point]] "
    "or [[key]] tag. When the content truly needs a picture or code, say so in one sentence and offer to show it when they are at a screen."
)
STAGE_BACK_NOTE = "A stage is in front of the user again: boards may be used as before."
REFINE_RULES = (
    "This turn belongs to a Refine: follow the recipe given in the message. You may only read: you have no tool "
    "that edits, runs or fetches."
)


@dataclass
class Folder:
    name: str
    path: Path


@dataclass
class Result:
    text: str = ""
    session: str | None = None
    error: str | None = None
    turns: int = 0


@dataclass
class Plan:
    """One run of Claude for one turn: what to start and where."""
    argv: list[str]
    cwd: Path
    env: dict = field(default_factory=dict)
    session: str = ""
    first: bool = True


# ---- the command ------------------------------------------------------------------------------------------------

def claude_command(environ=None) -> list[str]:
    """`$TALK_CLAUDE_COMMAND` split like a shell line (it may be a launcher with arguments), else `claude`."""
    environ = os.environ if environ is None else environ
    raw = (environ.get("TALK_CLAUDE_COMMAND") or "").strip()
    return shlex.split(raw) if raw else ["claude"]


def command_found(argv: list[str]) -> bool:
    return bool(argv) and (shutil.which(argv[0]) is not None or Path(argv[0]).expanduser().is_file())


def slug_of(text: str, words: int = 4) -> str:
    kept = re.findall(r"[a-z0-9]+", str(text or "").lower())[:words]
    return "-".join(kept)[:32] or "note"


def session_name(call_id: str, text: str) -> str:
    """`talk-<first 8 of the call id>-<slug of the first words>`: the name the session shows in Claude's own lists."""
    return f"talk-{str(call_id)[:8]}-{slug_of(text)}"


def home_dir(data_dir: Path) -> Path:
    """The folder a note works in when it names none: Talk's own, made on first use."""
    folder = Path(os.environ.get("TALK_HOME_DIR") or data_dir / "home").expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ---- the project folders ------------------------------------------------------------------------------------------

def project_roots(environ=None) -> list[Path]:
    """The folders whose subfolders are projects: `TALK_PROJECT_ROOTS` (separated like PATH), else `~/projects`."""
    environ = os.environ if environ is None else environ
    raw = (environ.get("TALK_PROJECT_ROOTS") or "").strip()
    roots = [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()] if raw else [Path("~/projects").expanduser()]
    return [r for r in roots if r.is_dir()]


def project_folders(environ=None) -> list[Folder]:
    """Every project folder, newest change first. A name taken by two roots keeps the first."""
    found, seen = [], set()
    for root in project_roots(environ):
        try:
            children = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            continue
        for p in sorted(children, key=lambda q: -q.stat().st_mtime):
            if p.name not in seen:
                seen.add(p.name)
                found.append(Folder(p.name, p))
    return found


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) > 2}


def folder_matches(folders: list[Folder], text: str, whole: bool = False) -> list[Folder]:
    """The folders the words name: a folder whose whole name is in the text, and (unless `whole`) one that shares a word
    of its name with it. Best first; empty when the text names none."""
    flat = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    have = _words(text)
    scored = []
    for f in folders:
        name = re.sub(r"[^a-z0-9]+", " ", f.name.lower()).strip()
        if not name:
            continue
        score = 3 if re.search(rf"\b{re.escape(name)}\b", flat) else 0 if whole else len(_words(f.name) & have)
        if score:
            scored.append((score, f))
    return [f for _, f in sorted(scored, key=lambda s: -s[0])]


# ---- the prompt ---------------------------------------------------------------------------------------------------

def said_text(said: list[dict]) -> str:
    """What the person said in a turn, in order: their lines as words, a guess they picked noted after it."""
    parts = []
    for line in said or []:
        if line.get("who") not in (None, "you"):
            continue
        text = str(line.get("text") or "").strip()
        if text:
            parts.append(text)
    return "\n\n".join(parts)


def recipe_text() -> str:
    return RECIPE.read_text()


def refine_message(text: str, folders: list[Folder]) -> str:
    """The first message of a refine: the recipe, the folders Claude may read, and the note."""
    listing = "\n".join(f"- {f.name}: {f.path}" for f in folders[:60]) or "(no project folders are set up)"
    return (f"{recipe_text().strip()}\n\nThe project folders you may read (name: path):\n{listing}\n\n"
            f"The note to refine, as dictated or typed (it may hold speech-recognition mistakes):\n\n{text}")


def tilde(text: str) -> str:
    """The home folder written as `~` wherever a path starts with it, so a prompt never carries the home path of the machine
    it was written on (and a screen shows the short form). `/home/x` is changed, `/home/xy` is not."""
    home = str(Path.home())
    if not home or home == "/":
        return text
    return re.sub(r"(?<![\w/.\-])" + re.escape(home) + r"(?![\w.\-])", "~", str(text or ""))


def split_prompt(text: str) -> tuple[str | None, str]:
    """`[[prompt]] ... [[/prompt]]` in an answer: (the prompt, the words around it), or (None, the text)."""
    m = re.search(r"\[\[\s*prompt\s*\]\](.*?)\[\[\s*/\s*prompt\s*\]\]", str(text or ""), re.S | re.I)
    if not m:
        return None, str(text or "")
    body = tilde(m.group(1).strip("\n").strip())
    around = (str(text)[: m.start()] + " " + str(text)[m.end():]).strip()
    return (body or None), around


# ---- the run ------------------------------------------------------------------------------------------------------

def plan(call_id: str, session: str | None, text: str, cwd: Path, *, refine: bool = False, message: str | None = None,
         environ=None, account: str | None = None, voice_only: bool = False, stage_back: bool = False) -> Plan:
    """The command for one turn. `text` is what the person said (it names the session); `message` is what Claude is
    given when that differs (a refine wraps the words in the recipe). A note with no session yet starts one (`--session-id`, `--name`); one that has
    resumes it. A refine reads only: its tools are cut down to Read, Grep and Glob. `voice_only`: no stage is in front of the
    user, so Claude answers for the ear (VOICE_ONLY_NOTE); `stage_back`: it was voice-only on the last turn and is not now."""
    environ = os.environ if environ is None else environ
    first = not session
    session = session or str(uuid.uuid4())
    argv = claude_command(environ) + ["-p", "--output-format", "stream-json", "--verbose"]
    argv += ["--session-id", session, "--name", session_name(call_id, text)] if first else ["--resume", session]
    rules = RULES + (" " + REFINE_RULES if refine else "") + (" " + VOICE_ONLY_NOTE if voice_only else "") + (" " + STAGE_BACK_NOTE if stage_back else "")
    argv += ["--append-system-prompt", rules]
    if refine:
        # `--tools` and `--add-dir` take any number of values: written as one word each, so the prompt is never read as one
        argv += ["--tools=Read,Grep,Glob"] + [f"--add-dir={root}" for root in project_roots(environ)]
    argv += ["--", message if message is not None else text]  # after `--`: a note that starts with a dash is still the prompt
    env = dict(environ)
    if account:
        env["CLAUDE_CONFIG_DIR"] = account
    return Plan(argv=argv, cwd=cwd, env=env, session=session, first=first)


STATUS_WORDS = {"Read": "Reading a file", "Grep": "Searching the folder", "Glob": "Looking for files",
                "Bash": "Running a command", "Edit": "Editing a file", "Write": "Writing a file",
                "MultiEdit": "Editing a file", "WebFetch": "Reading a page", "WebSearch": "Searching the web",
                "Task": "Asking a helper", "Agent": "Asking a helper"}


def status_of(event: dict) -> str | None:
    """A few words for what Claude is doing, from a stream event: its tool calls, never its thoughts."""
    if event.get("type") != "assistant":
        return None
    for block in (event.get("message") or {}).get("content") or []:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            return STATUS_WORDS.get(str(block.get("name")), "Working")
    return None


def read_event(line: str) -> dict | None:
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def result_of(event: dict) -> Result:
    """The result line of a run. A refused turn reports success with no turns and no words, so the text is read."""
    text = str(event.get("result") or "").strip()
    turns = int(event.get("num_turns") or 0)
    error = None
    if event.get("is_error") or str(event.get("subtype") or "success") != "success":
        error = text or str(event.get("subtype") or "Claude reported an error")
        text = ""
    elif not text or turns == 0:
        error, text = NO_ANSWER, ""
    return Result(text=text, session=event.get("session_id") or None, error=error, turns=turns)


async def run(p: Plan, on_status=None, on_alive=None, cancelled=None) -> Result:
    """Run the plan to its end. `on_status(words)` hears each new tool status, `on_alive()` is called every
    STATUS_EVERY_S while Claude works, and `cancelled()` returning true stops the run. Never raises for a run
    that failed: the failure is the result's `error`."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *p.argv, cwd=str(p.cwd), env=p.env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=1 << 24)
    except OSError as err:
        return Result(error=f"{p.argv[0]} did not start: {err.strerror or err}")
    final: Result | None = None
    last_status, last_alive = None, 0.0
    stderr_task = asyncio.ensure_future(proc.stderr.read())
    try:
        while True:
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), 1.0)
            except asyncio.TimeoutError:
                raw = None
            now = asyncio.get_running_loop().time()
            if on_alive and now - last_alive >= STATUS_EVERY_S:
                last_alive = now
                on_alive()
            if cancelled and cancelled():
                proc.terminate()
                break
            if raw is None:
                continue
            if not raw:
                break
            event = read_event(raw.decode(errors="replace"))
            if not event:
                continue
            if event.get("type") == "result":
                final = result_of(event)
            elif on_status:
                words = status_of(event)
                if words and words != last_status:
                    last_status = words
                    on_status(words)
        await proc.wait()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
        raise
    finally:
        if proc.returncode is None:
            proc.kill()
    err = (await stderr_task).decode(errors="replace").strip()
    if final is None:
        why = err.splitlines()[-1] if err else f"{p.argv[0]} ended with code {proc.returncode} and no result"
        return Result(error=why)
    if final.session is None:
        final.session = p.session
    return final
