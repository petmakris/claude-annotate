"""Claude as the answerer of a note that no session owns.

A note made from the page has no Claude Code session behind it. When a turn is sent (Send, a Refine, a press on a
question card), Talk runs Claude itself, one run for each turn:

    $TALK_CLAUDE_COMMAND -p --session-id <new id> --name talk-<call8>-<slug> ...     the first turn
    $TALK_CLAUDE_COMMAND -p --resume <id> ...                                         every later turn

in the note's working folder. Nothing runs between turns and nothing is written to a session's inbox: the session is
a file, so a restart loses nothing and `claude --resume <id>` in a terminal shows every turn. What Claude says on
stdout is the answer. This file builds the command and the prompt and reads the run; it knows nothing of the server.

A run outlives the server that started it. Claude is started in a session of its own, writing to files in the note's
`run/` folder, with a record of it (`run.json`: the turn, the session, the process) written at once. A server that
stops (a restart to load new code) leaves the run going; the next server finds the record and follows the same run to
its result, so the turn is never run again and its side effects never happen twice. Only a run that really died (no
exit code was written: it went with the server, or with the machine) is run once more, with `--resume` and a message that
says it was cut off, never from scratch; a run that dies twice is left to the person.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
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
    limit: bool = False    # the run failed because the account is out of its usage (see hit_limit)
    died: bool = False     # the process went away with no exit code and no result: it was cut off, it did not fail by itself


@dataclass
class Plan:
    """One run of Claude for one turn: what to start and where."""
    argv: list[str]
    cwd: Path
    env: dict = field(default_factory=dict)
    session: str = ""
    first: bool = True
    run_dir: Path | None = None   # where the run's files and record are kept; None: a folder made for the run and removed after
    turn: str = ""                # the turn this run answers, and the words in it, written into the record
    said: list = field(default_factory=list)
    retried: bool = False         # the run before this one was cut off: this is the one more run it gets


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
    keep_memory_off(folder)
    return folder


def keep_memory_off(folder: Path) -> None:
    """Talk's own folder says `autoMemoryEnabled: false` in its `.claude/settings.local.json`, so a terminal that continues a note
    here (the attach line) keeps Claude's auto-memory off as the runs Talk starts do (they set CLAUDE_CODE_DISABLE_AUTO_MEMORY).
    A value already in the file stays; a project folder is the person's own and gets nothing."""
    path = folder / ".claude" / "settings.local.json"
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(data, dict) or "autoMemoryEnabled" in data:
            return
        data["autoMemoryEnabled"] = False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n")
    except (OSError, ValueError):
        pass


# ---- the project folders ------------------------------------------------------------------------------------------

def project_roots(environ=None) -> list[Path]:
    """The folders whose subfolders are projects: `TALK_PROJECT_ROOTS` (separated like PATH), else `~/projects`."""
    environ = os.environ if environ is None else environ
    raw = (environ.get("TALK_PROJECT_ROOTS") or "").strip()
    roots = [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()] if raw else [Path("~/projects").expanduser()]
    return [r for r in roots if r.is_dir()]


def _changed_at(folder: Path) -> float:
    try:
        return folder.stat().st_mtime
    except OSError:  # removed since it was listed
        return 0.0


def project_folders(environ=None) -> list[Folder]:
    """Every project folder, newest change first. A name taken by two roots keeps the first."""
    found, seen = [], set()
    for root in project_roots(environ):
        try:
            children = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            continue
        for p in sorted(children, key=_changed_at, reverse=True):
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

def meeting_message(words: str, ctx: dict) -> str:
    """The message of a meeting turn: the meeting so far (notes, the last 15 minutes said), then the question."""
    import talk_meeting
    return talk_meeting.context_text(ctx) + "\n\n[The question, said to you by name.]\n" + words


def plan(call_id: str, session: str | None, text: str, cwd: Path, *, refine: bool = False, message: str | None = None,
         environ=None, account: str | None = None, voice_only: bool = False, stage_back: bool = False,
         meeting: bool = False) -> Plan:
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
    if meeting:
        import talk_meeting
        rules += " " + talk_meeting.RULES
    argv += ["--append-system-prompt", rules]
    if refine:
        # `--tools` and `--add-dir` take any number of values: written as one word each, so the prompt is never read as one
        argv += ["--tools=Read,Grep,Glob"] + [f"--add-dir={root}" for root in project_roots(environ)]
    argv += ["--", message if message is not None else text]  # after `--`: a note that starts with a dash is still the prompt
    env = dict(environ)
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"   # what a person tells a note is for the note, never kept in Claude's memory files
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


# What claude -p says when the account has no usage left: a result line with is_error true and one of these as its text
# ("Claude AI usage limit reached|<time>", "You've hit your limit · resets 3pm", "5-hour limit reached ∙ resets 3pm").
LIMIT_WORDS = re.compile(r"limit reached|hit your [\w -]{0,20}limit|usage limit|out of (extra )?usage", re.I)


def hit_limit(text: str) -> bool:
    return bool(LIMIT_WORDS.search(text or ""))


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
    return Result(text=text, session=event.get("session_id") or None, error=error, turns=turns,
                  limit=bool(error) and hit_limit(error))


# ---- the run, which outlives the server -------------------------------------------------------------------------------

RECORD, OUT, ERR, EXIT = "run.json", "out.jsonl", "err.txt", "exit"
POLL_S = 0.25
STOP_GRACE_S = 3.0           # a run told to stop has this long before it is killed
# `sh -c WRAPPER <run folder> <command...>`: the command writes its stdout and stderr to files in the run folder, and its
# exit code is written there when it ends, whoever is watching (the server that started it may be gone by then).
WRAPPER = ('"$@" >"$0/out.jsonl" 2>"$0/err.txt" </dev/null; code=$?; echo $code >"$0/exit.tmp" && mv "$0/exit.tmp" "$0/exit"')
RESTARTED_NOTE = "Talk restarted while this was being worked on and Claude's run was cut off, so Claude picked it up again from where it stopped."
CONTINUE_MESSAGE = (
    "Talk restarted while you were answering the message below, and your run was cut off. Look at what you already did "
    "in this session and in the working folder first, and do only what is still left: never repeat a step that already "
    "took effect (a file written, a command run, a message sent). Then answer the person as usual.\n\n"
    "The person's message was:\n\n")


@dataclass
class Held:
    """A run that was started for a turn and whose result has not been taken: its folder, its record, and the process when this
    server started it (a server that found it after a restart has only the record)."""
    dir: Path
    record: dict
    proc: "subprocess.Popen | None" = None


def read_record(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / RECORD).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_record(folder: Path, record: dict) -> None:
    tmp = folder / (RECORD + ".tmp")
    tmp.write_text(json.dumps(record))
    os.replace(tmp, folder / RECORD)


def clear(folder: Path) -> None:
    """The result of the run was taken: its files are of no use."""
    shutil.rmtree(folder, ignore_errors=True)


def held_run(folder: Path | None) -> Held | None:
    record = read_record(folder) if folder else None
    return Held(folder, record) if record and folder else None


def process_alive(record: dict, folder: Path) -> bool:
    """The run's process is still going: its pid answers and its command line names the run's folder, so a pid that was given to
    another program since is not taken for it."""
    try:
        pid = int(record.get("pid"))
        os.kill(pid, 0)
    except PermissionError:
        pass
    except (OSError, ValueError, TypeError):
        return False
    try:
        # -ww: the whole line. Cut at a screen's width (macOS with no terminal, or COLUMNS set) it loses the folder, and a run
        # that is going would be taken for dead and started a second time.
        line = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return str(folder) in line


def begin(p: Plan, folder: Path) -> Held:
    """Start the run in a session of its own, writing to files in `folder`, and record it. Raises OSError when it cannot start."""
    clear(folder)
    folder.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(["sh", "-c", WRAPPER, str(folder), *p.argv], cwd=str(p.cwd), env=p.env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    record = {"turn": p.turn, "said": p.said, "session": p.session, "first": p.first, "pid": proc.pid, "argv0": p.argv[0],
              "cwd": str(p.cwd), "started": time.time(), "retried": p.retried}
    write_record(folder, record)
    return Held(folder, record, proc)


def ended(h: Held) -> bool:
    if (h.dir / EXIT).exists():
        return True
    if h.proc is not None:
        return h.proc.poll() is not None
    return not process_alive(h.record, h.dir)


def stop(h: Held) -> None:
    """End the run and everything it started (it has a process group of its own)."""
    pid = h.record.get("pid")
    if not pid or ended(h):
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(int(pid), sig)
        except OSError:
            return
        deadline = time.time() + (STOP_GRACE_S if sig == signal.SIGTERM else 1.0)
        while time.time() < deadline:
            if h.proc is not None:
                h.proc.poll()
            if ended(h):
                return
            time.sleep(0.05)


def _last_line(path: Path) -> str:
    try:
        lines = path.read_text(errors="replace").strip().splitlines()
    except OSError:
        return ""
    return lines[-1] if lines else ""


async def follow(h: Held, on_status=None, on_alive=None, cancelled=None) -> Result:
    """Read the run until it ends. `on_status(words)` hears each new tool status, `on_alive()` is called every STATUS_EVERY_S while
    Claude works, and `cancelled()` returning true stops the run. Never raises for a run that failed: the failure is the result's
    `error`. A server that is stopped while it follows (the task is cancelled) leaves the run going."""
    offset, pending, final, last_status, last_alive = 0, b"", None, None, 0.0
    replay = True   # the first read may hold a whole run's lines: only the last status is told

    def read() -> None:
        nonlocal offset, pending, final, last_status
        try:
            with open(h.dir / OUT, "rb") as f:
                f.seek(offset)
                chunk = f.read()
        except OSError:
            return
        offset += len(chunk)
        *lines, pending = (pending + chunk).split(b"\n")
        for raw in lines:
            event = read_event(raw.decode(errors="replace"))
            if not event:
                continue
            if event.get("type") == "result":
                final = result_of(event)
            elif on_status:
                words = status_of(event)
                if words and words != last_status:
                    last_status = words
                    if not replay:
                        on_status(words)

    while True:
        read()
        if replay:
            replay = False
            if last_status and on_status:
                on_status(last_status)
        done = ended(h)
        if done:
            read()
            if pending.strip():
                pending += b"\n"
                read()
            break
        now = asyncio.get_running_loop().time()
        if on_alive and now - last_alive >= STATUS_EVERY_S:
            last_alive = now
            on_alive()
        if cancelled and cancelled():
            await asyncio.get_running_loop().run_in_executor(None, stop, h)
            return Result()
        await asyncio.sleep(POLL_S)
    if final is not None:
        if final.session is None:
            final.session = h.record.get("session") or None
        return final
    argv0 = h.record.get("argv0") or "claude"
    err = _last_line(h.dir / ERR)
    try:
        code = int((h.dir / EXIT).read_text().strip())
    except (OSError, ValueError):
        # No exit code was written: the run did not end by itself, it was cut off (it went with the server, or with the machine)
        return Result(error=err or f"{argv0} was cut off before it finished", died=True)
    if code in (126, 127):
        return Result(error=f"{argv0} did not start: {err or 'not found'}")
    return Result(error=err or f"{argv0} ended with code {code} and no result", limit=hit_limit(err or ""))


async def run(p: Plan, on_status=None, on_alive=None, cancelled=None) -> Result:
    """Run the plan to its end (`begin`, then `follow`). With no `p.run_dir` the run's files are kept in a folder made for it and
    removed after; with one, the caller takes the result and then `clear`s the folder."""
    folder = p.run_dir or Path(tempfile.mkdtemp(prefix="talk-run-"))
    try:
        try:
            held = begin(p, folder)
        except OSError as err:
            return Result(error=f"{p.argv[0]} did not start: {err.strerror or err}")
        return await follow(held, on_status, on_alive, cancelled)
    finally:
        if p.run_dir is None:
            clear(folder)


# ---- what Talk asks of a folder before Claude first runs in it ------------------------------------------------------------

FOLDER_COMMAND_S = 20.0


def folder_command(environ=None) -> list[str]:
    """`$TALK_FOLDER_COMMAND` split like a shell line: a command a machine's setup names, run with a note's folder as its last
    argument before Claude first runs there (the owner's setup marks the folder trusted, so a terminal that continues the note
    does not ask). Empty when none is set."""
    environ = os.environ if environ is None else environ
    raw = (environ.get("TALK_FOLDER_COMMAND") or "").strip()
    return shlex.split(raw) if raw else []


def folder_offered(folder: Path, home: Path, environ=None) -> bool:
    """A folder Talk itself chose for a note: its own home folder, or a project folder it offers (a child of a project root).
    Never a folder a request named."""
    here = folder.resolve()
    return here == home.resolve() or any(here.parent == root.resolve() for root in project_roots(environ))


def prepare_folder(folder: Path, env: dict, environ=None) -> str | None:
    """Run the machine's folder command for `folder`; None when it ran (or none is set), else why it did not. Blocking: call it off
    the event loop. The note is never held up by it: a failure is only reported."""
    argv = folder_command(environ)
    if not argv:
        return None
    try:
        done = subprocess.run([*argv, str(folder)], cwd=str(folder), env=env, capture_output=True, text=True, timeout=FOLDER_COMMAND_S,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as err:
        return f"{argv[0]} did not run: {err}"
    if done.returncode:
        return f"{argv[0]} ended with code {done.returncode}: {(done.stderr or done.stdout).strip()[-200:]}"
    return None
