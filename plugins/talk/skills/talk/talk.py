# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = [
#   "aiohttp>=3.10,<4",
#   "azure-cognitiveservices-speech>=1.40,<2",
#   "faster-whisper>=1.1,<2; sys_platform == 'linux'",
#   "piper-tts>=1.3,<2; sys_platform == 'linux'",
#   "webcompanion>=1.7.1",
# ]
# ///
"""talk: a spoken conversation with a Claude Code session, one turn at a time.

    browser page: press Talk, speak, press Done -> speech to text -> the words in the text field
        -> checked, then Send -> this script -> a turn the session collects (talk_client.py doorbell)
    the session answers (talk_client.py reply)
        -> board tags go on the stage, the rest -> text to speech, the whole answer in one go,
           -> one audio file the page plays, with pause, skip back and speed buttons

    uv run --script talk.py --topic "The findings deck" --code <repo>
    uv run --script talk.py --doctor
    uv run --script talk.py --restart

One server on this machine holds every call, one per Claude Code session. A launch starts it when
none runs, opens a call on it and exits; the server exits once no call is left. The user talks in
one call at a time: that call holds the floor, and every other call's voice pauses.

A call outlives the process that serves it. Each open call keeps its state in the run folder, and a
server that stops (`--restart`, a kill, a crash) ends none of them: the next server on the port
carries them on under the same id and token, and the page and the session's doorbell reconnect.

Speech runs on Azure, and a call is refused when no Azure key is found (speech.py);
TALK_SPEECH=local runs Whisper and Piper inside this server instead (local_speech.py).
"""

from __future__ import annotations

import argparse
import asyncio
import bisect
import collections
import concurrent.futures
import datetime as dt
import difflib
import getpass
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from html import escape as html_escape, unescape as html_unescape
from pathlib import Path

# `uv run --script talk.py` runs this file by path, never through a plugin runner in bin/, so neither
# this folder nor the plugin root is importable until they are put on sys.path here.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from live_turns import TurnQueue, STALLED_AFTER  # noqa: E402
import talk_account  # noqa: E402
import talk_accounts  # noqa: E402
import talk_answerer  # noqa: E402
import talk_files  # noqa: E402
import talk_frontdesk  # noqa: E402
import talk_gate  # noqa: E402
import talk_heard  # noqa: E402
import talk_meeting  # noqa: E402
import talk_notes  # noqa: E402
import talk_peer  # noqa: E402
import talk_personas  # noqa: E402
import talk_service  # noqa: E402
import speech  # noqa: E402
import talker  # noqa: E402

from skills.stage import stage as stage_mod  # noqa: E402
from skills.stage import model as stage_model  # noqa: E402
from skills.stage import scene as stage_scene  # noqa: E402
from webcompanion import shared as webcompanion_shared  # noqa: E402
from webcompanion.visuals.flowchart import _KNOWN_ROLES as FLOWCHART_ROLES  # noqa: E402

DATA_DIR = talk_files.data_dir()  # TALK_DATA_DIR moves it (see talk_files.data_dir)
SESSIONS_DIR = DATA_DIR / "sessions"
DEFAULT_PORT = 8766
LINGER_S = 30 * 60  # after the call ends, the page can still replay its answers for this long
PAGE_GONE_S = 180.0  # an ended call whose page has not polled for this long shuts down (a backgrounded tab polls about once a minute)
END_COLLECT_S = 5.0  # a closing call waits this long for a doorbell to collect its end
END_GRACE_S = 120.0  # an ended call is kept this long for the open turn of its session to be answered or the end collected
MEETING_PAGE_GONE_S = 120.0  # meeting mode: the ears stop when no page of the note has polled for this long
LEVELS_KEPT = 3000  # the ears' sound-level readings kept (5 per second): ten minutes, to tell the microphone from the computer
MEETING_QUIET_S = 15 * 60.0  # meeting mode: the ears stop after this long with nothing said
PLAYER_TTL_S = 90.0  # the page that plays a call's answers is replaced when it has not polled for this long
STAGE_TOUCH_S = 300.0  # a polling call page touches its stage this often, far inside the daemon's idle expiry
STAGE_SETTLE_S = 5.0  # how long a reply waits for its stage shows, so their problems reach it
DEFAULT_TOPIC = "New session"   # the topic of an item the page starts (a session on screen; its folder is still notes/); the page then calls it by its first words (Call.name)
MAX_RECORDING_BYTES = 20 * 1024 * 1024  # a little over ten minutes of 16 kHz speech: all a recording sent in pieces may hold (LISTENER_MAX_BYTES)
MAX_TEXT_CHARS = 20000  # the words of one message, typed or kept in the field
IDLE_EXIT_S = 5 * 60  # the server exits after this long with no call open
HANDOVER_S = 8.0
SERVER_START_S = 30.0  # how long a launch waits for a server it started to answer
PORT_WAIT_S = 10.0
REGISTER_S = 180.0  # how long a launch waits for its call: the local engine may download its models first
HOME_COOKIE = "talk_home"
LAST_COOKIE = "talk_last"  # the note this browser had open last: Talk's address opens it again while it is open
SKILL_DIR = Path(__file__).resolve().parent
STATIC_DIR = SKILL_DIR / "static"
STATIC_TYPES = {".css": "text/css", ".js": "text/javascript", ".png": "image/png",
                ".webmanifest": "application/manifest+json"}  # the PNGs and the manifest are Talk's app icon (icons: shared-glossy/microphone)


# asyncio keeps only a weak reference to a running task: a task nothing holds may be collected before it ends (the
# Python docs' own warning). Every task started and left to run goes through background(), which holds it until it ends.
BACKGROUND: set = set()


def background(coro, loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Task:
    task = (loop or asyncio.get_running_loop()).create_task(coro)
    BACKGROUND.add(task)
    task.add_done_callback(BACKGROUND.discard)
    return task


def say(line: str) -> None:
    print(line, flush=True)


PAGE_QUIET_S = 75.0  # a page that has not polled for this long is counted gone in the note's events (a background tab polls about once a minute)


def note_event(call, event: str, **fields) -> None:
    """What happened to a note and when, so a note that looked stuck can be explained afterwards: one JSON line in
    the note's events.jsonl, and the same as one `talk: event` line in the server log, which can be followed live
    (`journalctl --user -u talk -f | grep 'talk: event'`). Events: entry (a line said, answered, a status), claude.start,
    claude.follow, claude.retry, claude.done, turn.not_picked, account.switched, page.back, page.got, page.gone, server.carried."""
    fields = {k: (v[:80] if isinstance(v, str) else v) for k, v in fields.items() if v is not None}
    say(f"talk: event {call.id} {event} " + " ".join(f"{k}={json.dumps(v) if isinstance(v, str) and ' ' in v else v}"
                                                   for k, v in fields.items()))
    folder = call.note_dir or call.out_dir
    if folder is None:
        return
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        with open(Path(folder) / "events.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps({"time": round(time.time(), 3), "event": event, **fields}) + "\n")
    except OSError as err:
        say(f"talk: could not write events.jsonl for {call.id}: {err}")


def attach_line(session: str | None, folder: str | None = None) -> str | None:
    """What to type in a terminal to continue a note's Claude session. `TALK_ATTACH_COMMAND` is the machine's own
    line, with `{id}` and `{folder}`; the default goes to the note's folder first, since a session is found from there."""
    if not session:
        return None
    template = os.environ.get("TALK_ATTACH_COMMAND")
    if template is None:
        template = "cd {folder} && claude --resume {id}" if folder else "claude --resume {id}"
    return template.replace("{folder}", shell_path(folder or ".", template)).replace("{id}", session)


def shell_path(folder: str, template: str = "") -> str:
    """A folder as a shell word, `~` for the home folder so the line reads short and still works where it is pasted
    (`~/` stays outside the quotes: the shell expands it, the rest is quoted). A template that quotes the word itself
    gets the full path, as `~` inside quotes would not expand."""
    import shlex
    home = str(Path.home())
    if re.search(r"[\"']\{folder\}", template):
        return folder
    if home != "/" and (folder == home or folder.startswith(home + "/")):
        rest = folder[len(home) + 1:]
        return "~/" + shlex.quote(rest) if rest else "~"
    return shlex.quote(folder)


def new_call_id() -> str:
    """A call id that never starts with '-' or '_', so `--call <id>` is never read as an option."""
    while True:
        call_id = secrets.token_urlsafe(16)
        if call_id[0].isalnum():
            return call_id


def code_version() -> str:
    """A hash of the code a server runs, so a launch can tell a server that runs older code."""
    digest = hashlib.sha1()
    for path in sorted([*SKILL_DIR.glob("*.py"), *(SKILL_DIR / "static").glob("*"),
                        *(SKILL_DIR.parent / "stage").glob("*.py")]):
        try:
            digest.update(path.name.encode() + path.read_bytes())
        except OSError:
            pass
    return digest.hexdigest()[:12]


# ---------------------------------------------------------------------------
# One speech queue for every call
# ---------------------------------------------------------------------------


class SpeechQueue:
    """Speech runs one job at a time, so every call shares one queue and one worker.
    Each job waits in a lane, and the worker always takes the job whose lane ranks first at that
    moment. Lanes rank: recordings to turn into text, then the answers of the call that holds the
    floor, then every other call's answers. The rank is read when a job is taken, so a call that
    takes the floor is served next."""

    def __init__(self):
        self._jobs: list[tuple] = []  # (lane, seq, future, fn, args, kwargs)
        self._cv = threading.Condition()
        self._seq = 0
        self._thread: threading.Thread | None = None
        self._closed = False

    def lane(self, rank) -> "SpeechLane":
        """`rank` is a function returning a number; the lowest goes first."""
        return SpeechLane(self, rank)

    def _submit(self, lane: "SpeechLane", fn, args, kwargs) -> concurrent.futures.Future:
        fut: concurrent.futures.Future = concurrent.futures.Future()
        with self._cv:
            if self._closed or lane.closed:
                raise RuntimeError("the speech queue is shut down")
            self._seq += 1
            self._jobs.append((lane, self._seq, fut, fn, args, kwargs))
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="speech", daemon=True)
                self._thread.start()
            self._cv.notify()
        return fut

    def _take(self):
        with self._cv:
            while not self._jobs and not self._closed:
                self._cv.wait()
            if not self._jobs:
                return None
            job = min(self._jobs, key=lambda j: (j[0].ranked(), j[1]))
            self._jobs.remove(job)
            return job

    def _work(self) -> None:
        while (job := self._take()) is not None:
            _, _, fut, fn, args, kwargs = job
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(*args, **kwargs))
            except BaseException as err:  # noqa: BLE001 - handed to whoever waits on the future
                fut.set_exception(err)

    def drop(self, lane: "SpeechLane") -> None:
        """Cancel the jobs of one lane that have not started."""
        with self._cv:
            for job in [j for j in self._jobs if j[0] is lane]:
                self._jobs.remove(job)
                job[2].cancel()

    def shutdown(self, wait: bool = False, cancel_futures: bool = True) -> None:
        with self._cv:
            self._closed = True
            for job in self._jobs:
                job[2].cancel()
            self._jobs.clear()
            self._cv.notify_all()


class SpeechLane(concurrent.futures.Executor):
    """One call's way into the shared queue; usable with loop.run_in_executor like any executor."""

    def __init__(self, queue: SpeechQueue, rank):
        self.queue, self.rank, self.closed = queue, rank, False

    def ranked(self) -> int:
        try:
            return int(self.rank())
        except Exception:  # noqa: BLE001 - a broken rank must not stop the worker
            return 9

    def submit(self, fn, /, *args, **kwargs):
        return self.queue._submit(self, fn, args, kwargs)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.closed = True
        self.queue.drop(self)


# ---------------------------------------------------------------------------
# Speech normalisation and the board
# ---------------------------------------------------------------------------


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "session"


def view_slug(title: str, kind: str, taken: bool = False, salt: str = "") -> str:
    """A stage view name for a board title: its ASCII slug, made unique by a hash of the whole title
    (and `salt`) when the title has letters the slug drops (Greek), when the slug is empty, or when it
    is `taken`."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:56].strip("-")
    sha = hashlib.sha1((title + salt).encode()).hexdigest()[:6]
    if not slug:
        return f"{kind}-{sha}"
    if taken or any(ord(c) > 127 and c.isalpha() for c in title):
        return f"{slug}-{sha}"
    return slug


def stage_view(item: dict) -> tuple[str, dict, str]:
    """A board item as a stage view: (name, source, title). The name is the one its call gave it."""
    title = item.get("title") or item["kind"]
    name = item.get("view") or view_slug(item.get("title") or "", item["kind"])
    if item["kind"] == "code":
        source = {"type": "inline", "format": "code", "path": item["path"], "start": item["start"],
                  "lines": item["lines"], "highlight": item["highlight"], "lang": item["lang"]}
    elif item["kind"] == "change":
        source = {k: item[k] for k in CHANGE_FIELDS}
    elif item["kind"] in STEPPED_KINDS or item["kind"] in ("depth", "world"):
        source = item["visual"]
    elif item["kind"] == "page":
        source = item["source"]
    else:
        source = {"type": "inline", "format": item["kind"], "body": item["body"]}
    return name, source, title


BOARD_TEXT_MAX = 1500   # a board's words kept for the page's search: enough for a table or a chart, never a whole file
_SPEC_STRUCTURE = {"id", "tone", "role", "kind", "type", "from", "to", "reply_to", "arrow", "scale", "decimal", "phase",
                   "shape", "x", "y", "col", "row", "lang", "same", "mode", "activate", "check"}


def _spec_words(node, out: list[str], key: str = "") -> None:
    """Every string and number a board spec shows, in the order it holds them: labels, notes, values and titles. Keys
    that only name a part or a style (ids, tones, arrows) are not words."""
    if isinstance(node, dict):
        for k, v in node.items():
            _spec_words(v, out, str(k))
    elif isinstance(node, list):
        for v in node:
            _spec_words(v, out, key)
    elif isinstance(node, str):
        if key not in _SPEC_STRUCTURE and node.strip():
            out.append(node.strip())
    elif isinstance(node, (int, float)) and not isinstance(node, bool) and key not in _SPEC_STRUCTURE:
        out.append(f"{node:g}")


def board_text(item: dict) -> str:
    """The words a board shows, flattened for the call page's search ("in <board>: ..."): a table's cells, a chart's
    labels and values, a diagram's step names, a code board's lines, a scene's text. Cut at BOARD_TEXT_MAX."""
    kind, body = item.get("kind"), item.get("body") or ""
    words: list[str] = []
    try:
        if kind == "table":
            words = [cell_text(c) for row in (table_header(body), *table_body_rows(body)) for c in row]
        elif kind == "code":
            words = [str(item.get("path") or ""), *(str(x) for x in item.get("lines") or [])]
        elif kind in ("change", "page"):
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            words = [str(item.get("path") or source.get("url") or source.get("path") or source.get("slug") or "")]
        elif kind == "scene":
            words = [html_unescape(re.sub(r"<[^>]*>", " ", re.sub(r"<(script|style)\b.*?</\1>", " ", body, flags=re.S | re.I)))]
        elif kind == "diagram":
            words = [body]
        elif kind == "text":
            words = [body]
        elif kind == "depth":
            words = [w for r in item["visual"].get("nodes") or [] for w in (r.get("title"), r.get("summary")) if w]
        elif kind == "world":
            words = [e.get("name") or e["id"] for e in [*(item["visual"].get("entities") or []), *(item.get("grown") or [])]]
        elif isinstance(item.get("visual"), dict):
            _spec_words(item["visual"].get("spec", item["visual"]), words)
    except (KeyError, TypeError, ValueError, AttributeError):
        words = []
    text = re.sub(r"\s+", " ", " ".join(w for w in words if w)).strip()
    if len(text) <= BOARD_TEXT_MAX:
        return text
    cut = text[:BOARD_TEXT_MAX]
    return cut[: cut.rfind(" ")] if " " in cut[BOARD_TEXT_MAX // 2:] else cut


def rebase(url: str, base: str | None) -> str:
    """The stage URL as reached from `base` (scheme and host), for a user at another machine."""
    if not base:
        return url
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    return base.rstrip("/") + parts.path + (f"?{parts.query}" if parts.query else "")


# ---------------------------------------------------------------------------
# Speech normalisation: identifiers become words, markdown disappears
# ---------------------------------------------------------------------------

# Real acronyms are left alone; everything else in caps is read as words.
ACRONYMS = {
    "API", "APIS", "SQL", "JSON", "YAML", "HTTP", "HTTPS", "URL", "UUID", "CSV", "PDF", "HTML",
    "CSS", "JWT", "REST", "GRPC", "AWS", "GCP", "CPU", "GPU", "RAM", "SDK", "CLI", "IDE", "ADR",
    "PR", "CI", "CD", "UI", "UX", "ID", "IDS", "DB", "ETL", "KPI", "OK", "NAV", "ISIN", "FX",
    "ESG", "KYC", "AML", "MVCC", "ACID", "OAUTH", "SSO", "DNS", "TCP", "UDP", "IP", "VPN",
}

_SNAKE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_+[A-Za-z0-9]+)+\b")
_CAMEL = re.compile(r"\b[a-z]+(?:[A-Z][a-z0-9]+)+\b")
_PASCAL = re.compile(r"\b(?:[A-Z][a-z0-9]+){2,}\b")
_CAPS_WORD = re.compile(r"\b[A-Z]{4,}\b")


def spoken_words(text: str) -> list[str]:
    """The words of a sentence, lowercased, without punctuation: for comparing what was heard."""
    return re.findall(r"\w+", text.lower())


# Words people cut in with. Longer ones first, so "hold on" is matched before "hold".
CUE_WORDS = ("hold on", "wait a second", "wait", "sorry", "listen", "excuse me", "stop",
             "περίμενε", "συγγνώμη", "άκου", "σταμάτα")
# Replies that mean "go on": over an answer they never become a turn.
BACKCHANNELS = {"mm", "mhm", "mm hm", "mmhm", "hmm", "uh huh", "yeah", "yes", "yep", "ok", "okay", "right", "sure",
                "i see", "got it", "alright", "go on", "continue", "ναι", "εντάξει", "μάλιστα", "συνέχισε"}


def after_keyword(text: str, keywords=CUE_WORDS) -> str | None:
    """The text after a leading cue word ("Wait, why is that?" -> "why is that?"), "" for the cue word
    alone, None when the text does not start with one."""
    for keyword in ([keywords] if isinstance(keywords, str) else keywords):
        words = spoken_words(keyword)
        if not words:
            continue
        m = re.match(r"\W*" + r"\W+".join(map(re.escape, words)) + r"\b[\s,.:;!?…-]*", text, re.IGNORECASE)
        if m:
            return text[m.end():].strip()
    return None


def is_backchannel(text: str) -> bool:
    return " ".join(spoken_words(text)) in BACKCHANNELS


# Live mode's spoken commands: the whole utterance, and the page acts on it without a turn.
COMMANDS = {"go on": "resume", "continue": "resume", "carry on": "resume", "keep going": "resume", "resume": "resume",
            "pause": "pause", "stop": "pause", "be quiet": "pause",
            "repeat": "repeat", "repeat that": "repeat", "say that again": "repeat", "come again": "repeat",
            "go back": "back", "back": "back",
            "scratch that": "withdraw", "never mind": "withdraw", "nevermind": "withdraw", "forget it": "withdraw",
            "cancel": "withdraw", "cancel that": "withdraw",
            "stop listening": "rest", "pause listening": "rest", "take a break": "rest",
            "slower": "slower", "go slower": "slower", "slow down": "slower", "speak slower": "slower", "talk slower": "slower",
            "faster": "faster", "go faster": "faster", "speed up": "faster", "speak faster": "faster", "talk faster": "faster",
            "say that again slower": "repeat_slower", "repeat that slower": "repeat_slower", "repeat slower": "repeat_slower",
            "συνέχισε": "resume", "σταμάτα": "pause", "ξαναπές το": "repeat", "πάλι": "repeat", "πίσω": "back",
            "άκυρο": "withdraw", "άσε": "withdraw", "σταμάτα να ακούς": "rest",
            "πιο αργά": "slower", "πιο γρήγορα": "faster", "ξαναπές το πιο αργά": "repeat_slower"}
COURTESY = {"please", "claude", "ok", "okay", "now", "παρακαλώ"}
# Resting: the microphone stays open but nothing reaches Claude, until one of these is said (courtesy words aside).
WAKE = {"start listening", "listen", "i m back", "im back", "i am back", "back to work", "wake up",
        "άκου", "ξεκίνα να ακούς"}


def wake_of(text: str) -> bool:
    words = spoken_words(text)
    while words and words[0] in COURTESY:
        words = words[1:]
    while words and words[-1] in COURTESY:
        words = words[:-1]
    return " ".join(words) in WAKE


def command_of(text: str) -> str | None:
    words = spoken_words(text)
    while words and words[0] in COURTESY:
        words = words[1:]
    while words and words[-1] in COURTESY:
        words = words[:-1]
    return COMMANDS.get(" ".join(words))


# A sentence that stops on one of these is a thought still going: live mode waits for the rest.
DANGLING = {"and", "but", "so", "or", "because", "um", "uh", "erm", "er", "the", "a", "an", "to", "of", "with", "if",
            "that", "then", "like", "which", "when", "is", "my", "your", "και", "αλλά", "γιατί", "ότι", "το", "η", "ο"}
LIVE_JOIN_S = 4.0  # how long a thought left hanging waits for its end before it goes as it is


def dangling(text: str) -> bool:
    words = spoken_words(text)
    return bool(words) and (words[-1] in DANGLING or text.rstrip().endswith(("...", "…", "-", "—")))


def _words_of_identifier(token: str) -> str:
    parts = [p for p in re.split(r"_+", token) if p]
    out = []
    for part in parts:
        if part.isupper() and part not in ACRONYMS:
            out.append(part.lower())
        else:
            out.append(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", part).lower() if not part.isupper() else part)
    return " ".join(out)


def _split_humps(token: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", token).lower()


NO_SENTENCE = ("a board needs a sentence: this reply held only boards or key points and nothing to say, so it was "
               "not taken as the answer; send it again with the sentence that introduces each board")
LONE_SURROGATE = re.compile("[\ud800-\udfff]")
# Whether a stage is in front of the user: a page that can show one (a wide view) reports "available", a phone-width page "none".
# With none the call is voice-only: the session is told with every turn, and a board it puts on the stage is dropped and said so.
STAGE_AVAILABLE, STAGE_NONE = "available", "none"
STAGE_REPORT_TTL_S = PLAYER_TTL_S  # a page's report counts this long after its last poll (a backgrounded tab polls about once a minute)
BOARD_DROPPED_TEXT = ("no stage is in front of the user: the call is voice-only, so {what} not shown and nothing on the stage "
                      "interrupted the voice. Say it in a sentence, and offer to show it when they are at a screen.")
_SHOW_BLOCK = re.compile(r"\[\[\s*show\b(?:(?!\[\[\s*/\s*show\s*\]\]).)*\[\[\s*/\s*show\s*\]\]", re.IGNORECASE | re.DOTALL)
CANCELLED_TEXT = ("cancelled: the user took this turn back after you collected it, so nothing was shown or said. "
                  "Stop working on it; if nothing newer is waiting, re-arm the doorbell.")
SUPERSEDED_STATUS_TEXT = ("superseded: the user replaced this question with a correction (the turn that carries "
                          "`replaces`). Stop working on it and answer the newer turn after you re-arm the doorbell.")
SUPERSEDED_TEXT = ("superseded: the user replaced this question with a correction, so your reply is kept in the "
                   "conversation tagged as replaced and was not read aloud. Answer the newer turn, which the doorbell brings.")
AMENDED_TEXT = ("superseded: the user added to this question after you collected it, so your reply is kept in the "
                "conversation tagged as replaced and was not read aloud. The turn they added is waiting or already yours: answer it "
                "with the whole question in mind.")


def clean_text(text):
    """Text from outside with each lone surrogate (a half of an emoji cut in two, or bytes decoded
    badly) replaced by U+FFFD: it cannot be written to the transcript or sent to the speech engine."""
    return LONE_SURROGATE.sub("\ufffd", text) if isinstance(text, str) else text


_MD_LINK = re.compile(r"!?\[([^\]\[]+)\]\([^)\s]+(?:\s+\"[^\"]*\")?\)")
_MD_FENCE = re.compile(r"(```.*?```)", re.DOTALL)
_MD_STRONG = re.compile(r"(?<![\w*])\*\*(?=\S)(.+?)(?<=\S)\*\*(?![\w*])|(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", re.DOTALL)
_MD_EM = re.compile(r"(?<![\w*])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![\w*])|(?<![\w])_(?=[^\s_])([^_\n]+?)(?<=[^\s_])_(?![\w])")
_MD_CODE = re.compile(r"`([^`\n]+)`")
_MD_LEAD = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|[-*\u2022][ \t]+)")


def plain_shown(text: str) -> str:
    """The text shown (captions and transcript) with the markdown a session wrote taken out, as the voice
    already does: emphasis marks, backticks, list bullets and heading marks go, a link keeps its text and
    loses its target. A fenced block is left alone, and so is every private cue mark."""
    out = []
    for i, part in enumerate(_MD_FENCE.split(text)):
        if i % 2:
            out.append(part)
            continue
        part = _MD_LINK.sub(r"\1", part)
        part = _MD_CODE.sub(r"\1", part)
        part = _MD_STRONG.sub(lambda m: m.group(1) or m.group(2), part)
        part = _MD_EM.sub(lambda m: m.group(1) or m.group(2), part)
        out.append(_MD_LEAD.sub("", part))
    return "".join(out)


_MD_LINK_TO = re.compile(r"(?<!!)\[([^\]\[]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_MD_LINE = re.compile(r"[ \t]*(?:(#{1,6})[ \t]+|([-*+\u2022])[ \t]+|(\d{1,3})[.)][ \t]+)?")


def md_marks(written: str, shown: str) -> dict | None:
    """How the page draws an answer as the markdown it was written in, while its words stay the plain text shown (the
    voice's word timings point into that text). `written` is the reply as the session wrote it, `shown` the text the
    entry keeps: every character of `shown` is one of `written`'s that survived (markers, tags, link targets and spaces
    are only ever taken out), so each is matched to the next equal character. Returns {"lines": [[start, kind, n]],
    "inline": [[start, end, styles, href]]} in `shown`'s positions: a line is "p", "h" (n: its level), "ul", "ol" (n: its
    number), "pre" (inside a fenced block) or "fence" (a fence's own line, not drawn); styles is a string of b (bold),
    i (italic), c (code) and a (a link, to href). None when the text cannot be matched, or holds no markdown."""
    if not shown:
        return None
    # Boards and tags never reach the shown text: taken out first, so no shown character is matched inside one.
    written = re.sub(r"\[\[\s*show\b(?:(?!\[\[\s*/\s*show\s*\]\]).)*\[\[\s*/\s*show\s*\]\]", "", written,
                     flags=re.IGNORECASE | re.DOTALL)
    written = re.sub(r"\[\[[^\[\]]*\]\]", "", written)
    # The attributes of every written character: its line's kind and its inline styles.
    line_kind: list[tuple[str, int]] = []   # per written character
    in_fence = False
    for line in written.splitlines(keepends=True):
        bare = line.strip()
        if bare.startswith("```"):
            kind, in_fence = ("fence", 0), not in_fence
        elif in_fence:
            kind = ("pre", 0)
        else:
            m = _MD_LINE.match(line)
            kind = (("h", len(m.group(1))) if m.group(1) else ("ul", 0) if m.group(2) else ("ol", int(m.group(3)))
                    if m.group(3) else ("p", 0))
        line_kind.extend([kind] * len(line))
    styles = [""] * len(written)
    href: list[str | None] = [None] * len(written)
    prose = [True] * len(written)
    for f in _MD_FENCE.finditer(written):
        for k in range(f.start(), f.end()):
            prose[k] = False
    for rx, mark in ((_MD_STRONG, "b"), (_MD_EM, "i"), (_MD_CODE, "c")):
        for m in rx.finditer(written):
            g = 1 if m.group(1) is not None else 2 if (m.lastindex or 0) >= 2 else 1
            if not prose[m.start()]:
                continue
            for k in range(m.start(g), m.end(g)):
                if mark not in styles[k]:
                    styles[k] += mark
    for m in _MD_LINK_TO.finditer(written):
        if prose[m.start()] and re.match(r"https?://", m.group(2)):
            for k in range(m.start(1), m.end(1)):
                styles[k] += "a"
                href[k] = m.group(2)
    # Each shown character's written one.
    at, where = 0, []
    for ch in shown:
        k = written.find(ch, at)
        if k < 0:
            return None
        where.append(k)
        at = k + 1
    lines, start = [], 0
    for n, ch in enumerate(shown + "\n"):
        if ch == "\n":
            if n > start:
                kind, num = line_kind[where[start]]
                lines.append([start, kind, num])
            start = n + 1
    inline, run = [], None
    for n, k in enumerate(where):
        key = ("".join(sorted(styles[k])), href[k]) if styles[k] and shown[n] != "\n" else None
        if run and key == tuple(run[2:4]) and n == run[1]:
            run[1] = n + 1
            continue
        if run:
            inline.append(run)
        run = [n, n + 1, *key] if key else None
    if run:
        inline.append(run)
    if not inline and all(kind == "p" for _, kind, _ in lines):
        return None
    return {"lines": lines, "inline": [[a, b, st, h] for a, b, st, h in inline]}


def speakable(text: str) -> str:
    """Make text safe to hand to a voice: EXTERNAL_ONLY -> 'external only', no markdown."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = text.replace("`", "")
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # markdown links
    text = _SNAKE.sub(lambda m: _words_of_identifier(m.group(0)), text)
    text = _CAMEL.sub(lambda m: _split_humps(m.group(0)), text)
    text = _PASCAL.sub(lambda m: _split_humps(m.group(0)), text)
    text = _CAPS_WORD.sub(lambda m: m.group(0) if m.group(0) in ACRONYMS else m.group(0).lower(), text)
    text = re.sub(r"\s*(->|=>|→)\s*", " to ", text)
    text = re.sub(r"(?m)^\s*(#+|[-*•]|\d+\.)\s+", "", text)  # headings, bullets
    text = re.sub(r"[*#>|~]", "", text)
    text = re.sub(r"(?<=\w)/(?=\w)", " or ", text)
    return re.sub(r"\s+", " ", text).strip()


def align_words(text: str, start: int, end: int, heard: list, duration: float, offset: float) -> list[list]:
    """[first char, last char, start s, end s] for every shown word of text[start:end], timed from
    the words the engine said (Azure) or heard in its audio (Whisper). A word Whisper heard differently ("Lowercasing" as "Lower
    casing", "60" as "sixty") gets a time shared out by length between its timed neighbours; with
    nothing heard, the piece's whole duration is shared out that way."""
    tokens = [(m.start(), m.end()) for m in re.finditer(r"\S+", text[start:end])]
    key = lambda word: re.sub(r"[^\w]", "", word.lower())  # noqa: E731
    shown = [key(text[start + a:start + b]) for a, b in tokens]
    said = [key(word) for word, _, _ in heard]
    times: list = [None] * len(tokens)
    for block in difflib.SequenceMatcher(None, shown, said, autojunk=False).get_matching_blocks():
        for k in range(block.size):
            times[block.a + k] = (heard[block.b + k][1], heard[block.b + k][2])
    i = 0
    while i < len(tokens):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(tokens) and times[j] is None:
            j += 1
        t0 = times[i - 1][1] if i else 0.0
        t1 = max(t0, times[j][0] if j < len(tokens) else duration)
        sizes = [tokens[k][1] - tokens[k][0] for k in range(i, j)]
        t = t0
        for k, size in zip(range(i, j), sizes):
            share = (t1 - t0) * size / (sum(sizes) or 1)
            times[k] = (t, t + share)
            t += share
        i = j
    return [[start + a, start + b, round(offset + t0, 3), round(offset + t1, 3)]
            for (a, b), (t0, t1) in zip(tokens, times)]


def growing_words(text: str, heard: list) -> list[list]:
    """The shown words of `text` timed so far, while the audio is still being made: align_words over the words heard
    yet, cut after the last shown word one of them matched, so no word is guessed a time past what is made."""
    if not heard:
        return []
    key = lambda word: re.sub(r"[^\w]", "", word.lower())  # noqa: E731
    tokens = [m.group() for m in re.finditer(r"\S+", text)]
    matcher = difflib.SequenceMatcher(None, [key(t) for t in tokens], [key(w) for w, _, _ in heard], autojunk=False)
    last = max((b.a + b.size for b in matcher.get_matching_blocks() if b.size), default=0)
    return align_words(text, 0, len(text), heard, heard[-1][2], 0.0)[:last]


class GrowingAudio:
    """An answer's audio while the engine makes it: the speech thread appends each piece, and every request for the
    file reads what is there and waits on the loop for more until it is done.

    The engine's pieces are not always the whole file: under load Azure hands its last pieces only to the finished
    result, never to its `synthesizing` event (12 December 2026: 1,440 to 5,760 bytes short, the last words of an answer
    never heard while a replay of the finished file said them). So `finish` takes the whole file and adds what the pieces
    missed before the stream ends, and a piece that comes after that is dropped, never played twice."""

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.data = bytearray()
        self.done = False
        self.topped = 0  # bytes `finish` added that no piece brought
        self._lock = threading.Lock()
        self._waiters: list[asyncio.Future] = []

    def append(self, chunk: bytes) -> None:  # the speech thread
        with self._lock:
            if self.done:
                return
            self.data += chunk
        self.loop.call_soon_threadsafe(self._wake)

    def finish(self, whole: bytes | None = None) -> None:  # any thread
        """Done. `whole`, the finished file, adds the end the pieces missed when the pieces are its start."""
        with self._lock:
            have = len(self.data)
            if whole is not None and len(whole) > have and whole.startswith(self.data):
                self.data += whole[have:]
                self.topped = len(whole) - have
            self.done = True
        self.loop.call_soon_threadsafe(self._wake)

    def _wake(self) -> None:
        waiters, self._waiters = self._waiters, []
        for fut in waiters:
            if not fut.done():
                fut.set_result(None)

    async def more(self, have: int) -> None:
        """Wait until there is more than `have` bytes, or the audio is done."""
        while len(self.data) <= have and not self.done:
            fut = self.loop.create_future()
            self._waiters.append(fut)
            await fut


BOARD_KINDS = ("code", "change", "diagram", "table", "sequence", "flowchart", "map", "bars", "graph", "scene", "page", "screen", "depth", "world")
VISUAL_KINDS = ("sequence", "flowchart", "map", "bars", "graph")  # drawn by the shared tools from a JSON spec; any other body is Mermaid
STEPPED_KINDS = VISUAL_KINDS + ("scene", "screen")  # come in with the sentences that name their parts unless verbs reveal them
LINE_KINDS = ("code", "change", "page", "screen", "depth", "world")  # one-line tags: their source is named on the tag, so no body follows
KIND_ALIASES = {"mermaid": "diagram", "flow": "diagram", "chart": "bars",
                "grid": "table", "diff": "change", "edit": "change", "file": "page", "url": "page"}
CHANGE_FIELDS = ("type", "format", "path", "rev", "hunks", "added", "removed", "more", "lang")
KEY_VIEW = "key-points"  # the one Key points view of a call
MAX_SENTENCE_WORDS = 30  # the stage shows each sentence as one caption
MAX_LEAD_SENTENCES = 1  # SKILL.md: at most one plain claim sentence before the first board, which opens on it
MAX_KEY_POINTS = 3  # [[key: ...]] points an answer keeps; more is a board: line, none are dropped
MAX_TITLE_WORDS = 5  # a board's title is the name of the picture, not its sentence
MAX_ANSWER_WORDS = 220   # past this, an answer stops being followed: say the rest in the next one
MAX_KEY_CHARS = 120
# The fixed acknowledgements the page says the moment a turn is sent, before Claude has said anything. The only words the
# user hears that this call's Claude session did not write: they carry no fact. Made once per voice and kept on disk.
ACK_PHRASES = {"en": ("Got it.", "Okay.", "Sure.", "All right.", "One moment."),
               "el": ("Εντάξει.", "Μάλιστα.", "Κατάλαβα.", "Ένα λεπτό.", "Αμέσως.")}
LEAD_MAX_WORDS = 40
LISTENER_IDLE_S = 60  # a recording whose pieces stopped coming this long ago was given up on: its recogniser is closed
LISTENER_MAX_BYTES = 16000 * 2 * 600  # ten minutes of 16 kHz speech: past this a recording's pieces are refused
STATUS_SPOKEN_CHARS = 120  # a status line is said as shown, never longer
STREAM_TELL_S = 0.25  # while an answer streams, its growing words reach the page at most this often
MAX_TABLE_ROWS = 8     # a table of more rows or columns is reported, never refused
MAX_TABLE_COLUMNS = 6
TABLE_WORD_MAX = 22     # stage.js gives a column a floor of its longest word up to this many characters; a longer word is a column the board cannot fit
_HEAD = re.compile(r"(?:(?P<show>show)(?![a-z0-9])\s*[:\-_]?\s*)?(?P<kind>[a-z][a-z0-9_]*)?(?:(?:\s*:\s*|\s+)(?P<rest>.*))?\Z",
                   re.IGNORECASE | re.DOTALL)


def parse_head(marker: str) -> tuple[str | None, str, str, str]:
    """A tag's parts: (verb, kind, rest, title). verb is 'show', '/show' or None (not a board tag).

    Forgiving: `show table`, `show: table`, `show-table`, `show_table` and a bare `table` all read the same, case is
    ignored, and mermaid, graph and flow mean diagram, grid means table. A sequence or flowchart whose body is
    not a JSON spec is read as a Mermaid diagram when the block closes. After `show`, an
    unknown kind is kept as it was written, so the board can say what it did not know.
    """
    head, _, title = marker.partition("|")
    head, title = head.strip(), title.strip()
    if re.fullmatch(r"/\s*show", head, re.IGNORECASE):
        return "/show", "", "", title
    m = _HEAD.match(head)
    if not m:  # e.g. "show chart!": still a show, of a kind the board does not know
        if head.lower().startswith("show"):
            return "show", (re.sub(r"^show\W*", "", head.lower()).split() or [""])[0], "", title
        return None, "", "", title
    kind = (m["kind"] or "").lower()
    kind = KIND_ALIASES.get(kind, kind)
    rest = (m["rest"] or "").strip()
    if m["show"] or kind in BOARD_KINDS:
        return "show", kind, rest, title
    return None, kind, rest, title


def board_block_kind(marker: str) -> str | None:
    """The kind of a tag whose body follows up to [[/show]], else None. That is a diagram or table,
    and also a kind the board does not know, so its body is kept out of the speech."""
    verb, kind, _, _ = parse_head(marker)
    if verb != "show" or kind in LINE_KINDS:
        return None
    return kind or "?"


def block_head(kind: str, body: str) -> tuple[str, str]:
    """Split a block that was never closed: (the block-shaped head, the rest, given back to speech).
    A table is the run of lines starting with '|'; a JSON spec runs to the end of its object; a
    diagram runs to its closing ``` when it began with a fence, else to the first blank line."""
    if kind != "table" and body.lstrip().startswith("{"):
        lead = len(body) - len(body.lstrip())
        try:
            _, end = json.JSONDecoder().raw_decode(body, lead)
            return body[:end], body[end:]
        except ValueError:
            pass
    lines = body.splitlines(keepends=True)
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    first = lines[i].strip() if i < len(lines) else ""
    j = i
    if kind == "table" or (kind not in BOARD_KINDS and first.startswith("|")):
        while j < len(lines) and lines[j].strip().startswith("|"):
            j += 1
    elif first.startswith("```"):
        j = i + 1
        while j < len(lines) and not lines[j].strip().startswith("```"):
            j += 1
        if j < len(lines):
            j += 1
        else:  # no closing fence either: the first blank line ends it
            j = i + 1
            while j < len(lines) and lines[j].strip():
                j += 1
    else:
        while j < len(lines) and lines[j].strip():
            j += 1
    return "".join(lines[:j]), "".join(lines[j:])


# A table's separator row, as GFM reads it: `|---|`, `|:-|-:|` and `--|--` all count.
_TABLE_SEP = re.compile(r"^\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_MERMAID_FENCE = re.compile(r"^[ \t]*```[ \t]*mermaid[ \t]*\n(?P<body>.*?)^[ \t]*```[ \t]*$\n?",
                            re.MULTILINE | re.DOTALL | re.IGNORECASE)


def untagged_boards(text: str) -> list[tuple[int, int, str, str, str]]:
    """Markdown tables and ```mermaid fences written without a tag: (start, end, kind, title, body),
    in order. Tables inside other code fences are left alone."""
    found, prev = [], 0
    for m in _MERMAID_FENCE.finditer(text):
        before = re.sub(r"(?m)^[ \t]*#+[ \t]*", "", text[prev : m.start()].replace(CUE, " "))
        before = before.strip().rstrip(":").strip()
        prev = m.end()
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", before) if s.strip()]
        title = sentences[-1].strip().rstrip(".!?:").strip()[:60] if sentences else ""
        found.append((m.start(), m.end(), "diagram", title or "Diagram", m["body"].strip()))
    fenced = [(a, b) for a, b, *_ in found]
    pos, run, in_fence = 0, [], False

    def bare(line: str) -> str:
        return line.replace(CUE, "").strip()

    def end_run():
        if len(run) >= 2 and any(_TABLE_SEP.match(bare(ln)) for _, ln in run[1:]):
            start, end = run[0][0], run[-1][0] + len(run[-1][1])
            cells = table_cells(bare(run[0][1]))
            title = " · ".join(c for c in cells if c)[:60] if not _TABLE_SEP.match(bare(run[0][1])) else ""
            found.append((start, end, "table", title or "Table",
                          "".join(ln for _, ln in run).replace(CUE, "").strip()))
        run.clear()

    for line in text.splitlines(keepends=True):
        s = bare(line)
        inside = any(a <= pos < b for a, b in fenced)
        if s.startswith("```") and not inside:
            in_fence = not in_fence
        if not inside and not in_fence and len(s) >= 2 and s.startswith("|") and s.count("|") >= 2:
            run.append((pos, line))
        else:
            end_run()
        pos += len(line)
    end_run()
    return sorted(found)


CUE = ""  # a private sentinel: where a board or point tag stood in the answer, until it is a cue
_KEY_HEAD = re.compile(r"key(?:[ \t]*points?|s)?[ \t]*:(?P<text>.*)\Z", re.IGNORECASE | re.DOTALL)


def parse_key(marker: str) -> str | None:
    """A [[key: ...]] tag's text (`key point:` and `keys:` read the same), or None when it is not one."""
    m = _KEY_HEAD.match(marker.strip())
    return " ".join(m["text"].split()) if m else None


_STOP_HEAD = re.compile(r"(?P<type>check|guess|ask|say[ \t]*(?:it[ \t]*)?back|deeper)(?![a-z0-9])[ \t]*(?::(?P<rest>.*))?\Z",
                        re.IGNORECASE | re.DOTALL)
STOP_BUTTONS = {"check": ["Go on", "Again, slower", "Another example"], "deeper": ["Go deeper", "That's enough"]}
CHECK_QUESTION = "Clear so far?"
ASK_CHOICES_MAX = 5


def parse_stop(marker: str) -> dict | None:
    """A tag that stops the voice to ask the reader: [[check]] or [[check: question]], [[guess: question |
    choice | *right choice | ...]], [[say back: question]], [[deeper]]; and [[ask: question | choice | choice]], a
    question card at the end of an answer whose press is the reader's next turn. Returns {type, question, choices,
    right, problem}: `question` is said before the answer stops, `problem` (or None) says what was wrong.
    None when the marker is not one of them."""
    m = _STOP_HEAD.match(marker.strip())
    if not m:
        return None
    kind = "sayback" if m["type"].lower().startswith("say") else m["type"].lower()
    parts = [" ".join(p.split()) for p in (m["rest"] or "").split("|")]
    question, given = parts[0], [p for p in parts[1:] if p]
    stop = {"type": kind, "question": question, "choices": STOP_BUTTONS.get(kind, []), "right": None, "problem": None}
    if kind == "check":
        stop["question"] = question or CHECK_QUESTION
    if kind == "guess":
        right = [i for i, c in enumerate(given) if c.startswith("*")]
        stop["choices"] = [c.lstrip("*").strip() for c in given]
        stop["right"] = right[0] if len(right) == 1 else None
        if not question or len(given) < 2:
            stop["problem"] = "a guess needs a question and two choices or more: [[guess: question | choice | *right | choice]]"
        elif len(right) > 1:
            stop["problem"] = "a guess marks one right choice with *, not several"
    elif kind == "ask":
        stop["choices"] = given
        if not question or len(given) < 2:
            stop["problem"] = ("an ask needs a question and two choices or more: [[ask: question | choice | choice]]; "
                               "to have the reader tap a part on a board, use [[find: question | KEY]]")
        elif len(given) > ASK_CHOICES_MAX:
            stop["problem"] = f"an ask holds at most {ASK_CHOICES_MAX} choices"
            stop["choices"] = given[:ASK_CHOICES_MAX]
    elif given:
        stop["problem"] = f"[[{m['type']}]] takes no choices: its buttons are fixed"
    if kind == "sayback" and not question:
        stop["problem"] = "a say back needs its question: [[say back: what does X mean here?]]"
    if stop["question"] and stop["question"][-1] not in ".?!…":
        stop["question"] += "?"
    return stop


def cut_words(text: str, limit: int) -> str:
    """At most `limit` characters, cut at a word boundary, with an ellipsis when cut."""
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    if " " in head and not text[limit - 1].isspace():
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:.-") + "…"


_POINT_HEAD = re.compile(r"(?P<verb>point|go)(?![a-z0-9])\s*(?P<rest>.*)\Z", re.IGNORECASE | re.DOTALL)
_POINT_TARGET = re.compile(
    r"(?:(?:(?P<old>old)\s+)?(?P<line>lines?)\s+(?P<a>\d+)(?:\s*[-–]\s*(?P<b>\d+))?"
    r"|rows?\s+(?P<rowlist>\d+(?:\s*,\s*\d+)+)"
    r"|rows?\s+(?:(?P<n>\d+)(?:\s*[-–]\s*(?P<n2>\d+))?"
    r"|\"(?P<text>[^\"]+)\"(?:\s*[,+]\s*\"(?P<text2>[^\"]+)\")?|“(?P<curly>[^”]+)”|'(?P<single>[^']+)')"
    r"|columns?\s+(?P<column>[^\[\]]+?)"
    r"|cells?\s+(?P<cell>[^\[\]]+?(?:/|,|×)[^\[\]]+?)"
    r"|edges?\s+(?P<edge>[^\[\]]+?)"
    r"|nodes?\s+(?P<node>[^\s:\[\]][^:\[\]]*?)|steps?\s+(?P<step>[^\s:\[\]][^:\[\]]*?)"
    r"|(?P<mapk>box|zone|route)(?:e?s)?\s+(?P<mapid>[^\s:\[\]][^:\[\]]*?)"
    r"|bars?\s+(?P<bar>[^\s:\[\]][^:\[\]]*?)"
    r"|(?P<mode>before|after|both|merged)"
    r"|(?P<outcome>outcome)"
    r"|parts?\s+(?P<part>[^\s:\[\]][^:\[\]]*?))\s*\Z", re.IGNORECASE)
# What a point can name, by the board it points at: a miss on a board lists only these.
POINT_FORMS_BY_KIND = {
    "code": "line N or lines A-B",
    "change": "line N or lines A-B (new line numbers), or old line N",
    "table": 'row N, rows A-B, rows 2,5, row "text", row "first cell", "second cell", column "header" (or N), '
             'cell R / C (by number or text, e.g. cell 2 / 3)',
    "diagram": "node ID",
    "flowchart": "node ID, edge A->B (a #N after it for the Nth parallel edge) or edge \"label\"",
    "sequence": "step ID, actor ID, before, after, both or outcome",
    "bars": "bar ID, row N or rows A-B",
    "graph": "node ID, before, after or both",
    "map": "box ID, zone N or route N",
    "scene": "part ID",
    "screen": "part N or part ID",
    "depth": "node ID, or ID, ID for several, or all",
    "world": "ID, ID#part or ID/node, or out, or all",
}
DRAWN_KINDS = ("bars", "graph")  # drawn by the server from a spec; a point at them names bar X or node X
POINT_FORMS = ('expected line N, lines A-B, old line N, row N, rows A-B, rows 2,5, row "text", column "header", '
               'cell R / C, node ID, edge A->B, step ID, outcome, part ID, box ID, zone N or route N')


_ATT_HEAD = re.compile(r"(?P<verb>spot|trace|find)(?![a-z0-9-])\s*(?P<rest>.*)\Z", re.IGNORECASE | re.DOTALL)
# The forms a bare key takes on each board, so `[[spot: oven]]` reads as `[[point: node oven]]` on a depth board.
ATT_FORM_BY_KIND = {"depth": "node", "diagram": "node", "flowchart": "node", "graph": "node", "screen": "part",
                    "scene": "part", "map": "box", "sequence": "step", "bars": "bar", "world": "node"}


def parse_attention(marker: str) -> dict | None:
    """A [[spot ...]], [[trace ...]] or [[find ...]] tag: {verb, title, keys, label, q, hint}, or None.
    `spot: a, b | title | body`, `trace: a > b > c`, `find: question | KEY | hint`; a board title may stand
    between the verb and the colon (`spot The tour: oven`). Keys are what [[point]] takes on that board."""
    m = _ATT_HEAD.match(marker.strip())
    if not m:
        return None
    verb, rest = m["verb"].lower(), m["rest"].strip()
    title = ""
    if not rest.startswith(":"):
        colon = rest.find(":")
        if colon < 0:
            return {"verb": verb, "title": "", "keys": [], "label": None, "q": "", "hint": ""}
        title, rest = rest[:colon].strip(), rest[colon:]
    parts = [" ".join(p.split()) for p in rest[1:].split("|")]
    out = {"verb": verb, "title": title, "keys": [], "label": None, "q": "", "hint": ""}
    if verb == "find":
        out["q"] = parts[0]
        out["keys"] = [parts[1]] if len(parts) > 1 and parts[1] else []
        out["hint"] = parts[2] if len(parts) > 2 else ""
        return out
    sep = ">" if verb == "trace" else ","
    out["keys"] = [k.strip() for k in parts[0].split(sep) if k.strip()]
    if verb == "spot" and len(parts) > 1 and parts[1]:
        out["label"] = {"t": parts[1], "s": parts[2] if len(parts) > 2 else ""}
    return out


# The tags that move a world board (design.md of the stage world, section 3), with the form each is written in.
WORLD_VERBS = ("morph", "open", "click", "scroll", "note", "grow", "fly", "time", "compare", "turn")
WORLD_NEED = {"morph": "[[morph: table | flow | hub ID | stack | timeline | zoom]]", "open": "[[open: ID]] or [[open: ID /route]]",
              "click": "[[click: ID#part]]", "scroll": "[[scroll: ID#part]]", "note": "[[note: KEY | text]] or [[note: clear]]",
              "grow": "[[grow: ID | name | from OTHER | label]]", "fly": "[[fly: ID]]", "time": "[[time: LABEL]]",
              "compare": "[[compare: KEY before | KEY after]]", "turn": "[[turn: ID /route]]"}
_WORLD_HEAD = re.compile(r"(?P<verb>" + "|".join(WORLD_VERBS) + r")(?![a-z0-9-])\s*(?P<rest>.*)\Z", re.IGNORECASE | re.DOTALL)
WORLD_KEY = re.compile(r"[\w.:#/*-]+")  # how a world key is written: an id, id#part, id/node


def parse_world(marker: str) -> dict | None:
    """A tag that moves a world board: {verb, title, parts}, or None. `morph: hub skills`, `grow: x | name | from y`;
    a board title may stand between the verb and the colon (`fly The system: store`), as on a spot."""
    m = _WORLD_HEAD.match(marker.strip())
    if not m:
        return None
    verb, rest = m["verb"].lower(), m["rest"].strip()
    title = ""
    if not rest.startswith(":"):
        colon = rest.find(":")
        if colon < 0:  # `[[morph flow]]`: no colon, so no title either
            return {"verb": verb, "title": "", "parts": [" ".join(p.split()) for p in rest.split("|")] if rest else []}
        title, rest = rest[:colon].strip(), rest[colon:]
    return {"verb": verb, "title": title, "parts": [" ".join(p.split()) for p in rest[1:].split("|")]}


def parse_point(marker: str) -> tuple[str, str] | None:
    """A [[point ...]] tag's (board title, target), or None when the tag is not a point.
    `point: lines 2-3` has no title; `point Request path: node B` names its board, and a title may
    hold a colon of its own, so the split is at the first colon whose remainder is a target."""
    m = _POINT_HEAD.match(marker.strip())
    if not m:
        return None
    rest = m["rest"].strip()
    if m["verb"].lower() == "go":
        # `go: a, b` or `go Board title: a, b`: ids hold no colon, so the ids follow the LAST colon; no colon, no title
        if rest.startswith(":"):
            rest = rest[1:].strip()
            return "", ("node " + rest if rest else "node")
        colon = rest.rfind(":")
        if colon < 0:
            return "", ("node " + rest if rest else "node")
        return rest[:colon].strip(), "node " + rest[colon + 1:].strip()
    if rest.startswith(":"):
        return "", rest[1:].strip()
    colons = [i for i, c in enumerate(rest) if c == ":"]
    for i in colons:
        if _POINT_TARGET.fullmatch(rest[i + 1 :].strip()):
            return rest[:i].strip(), rest[i + 1 :].strip()
    if colons:
        return rest[: colons[-1]].strip(), rest[colons[-1] + 1 :].strip()
    return "", rest


def fold(text: str) -> str:
    """For matching what was said against what is shown: no case, no accents (Greek tonos too)."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)).casefold().strip()


def fold_like_stage(text: str) -> str:
    """fold() as stage.js folds a row's text: no accents, lower() rather than casefold(), so a row
    the server accepts is one the stage can find."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)).lower().strip()


def split_row(row: str) -> list[str]:
    """A markdown table row's cells as written: split at pipes that are not escaped, `\\|` kept."""
    row = row.strip()
    row = row[1:] if row.startswith("|") else row
    row = row[:-1] if row.endswith("|") and not row.endswith("\\|") else row
    return [c.strip() for c in re.split(r"(?<!\\)\|", row)]


def table_cells(row: str) -> list[str]:
    """A markdown table row's cells, split at pipes that are not escaped, with `\\|` read as `|`."""
    return [c.replace("\\|", "|") for c in split_row(row)]


def table_body_rows(body: str) -> list[list[str]]:
    """The cells of every body row of the first markdown table, as the stage counts its rows:
    after the separator, every line up to the first blank one, with or without a leading pipe."""
    lines = [ln.strip() for ln in body.splitlines()]
    sep = next((i for i, ln in enumerate(lines) if _TABLE_SEP.match(ln)), None)
    if sep is None:
        return [table_cells(ln) for ln in lines if ln.startswith("|")][1:]
    rows = []
    for ln in lines[sep + 1 :]:
        if not ln:
            break
        rows.append(table_cells(ln))
    return rows


def table_first_cells(body: str) -> list[str]:
    """The first cell of every body row of the first markdown table (see table_body_rows)."""
    return [row[0] for row in table_body_rows(body)]


def table_count(body: str) -> int:
    """How many markdown tables a body holds: runs of pipe lines whose second line is a separator row with as
    many cells as the first line has (the rule the stage's parse_tables reads a table by)."""
    count, run = 0, []
    for ln in [*(x.strip() for x in body.splitlines()), ""]:
        if ln.startswith("|") or (run and _TABLE_SEP.match(ln)):
            run.append(ln)
            continue
        count += bool(len(run) >= 2 and _TABLE_SEP.match(run[1]) and len(split_row(run[1])) == len(split_row(run[0])))
        run = []
    return count


def mend_separators(title: str, body: str) -> tuple[str, list[str]]:
    """A separator row with fewer or more cells than the header above it is no table to the stage (it would be
    drawn as pipes): it is rewritten to the header's width, and a board: line says so."""
    lines, notes = body.splitlines(), []
    for i in range(1, len(lines)):
        head, sep = lines[i - 1].strip(), lines[i].strip()
        if "|" in head and _TABLE_SEP.match(sep) and not _TABLE_SEP.match(head) and len(split_row(sep)) != len(split_row(head)):
            notes.append(f'table "{title}" has a separator row of {len(split_row(sep))} cells under a header of '
                         f"{len(split_row(head))}, so it was not a table; the separator was rewritten to {len(split_row(head))} "
                         "(write one --- per header cell)")
            lines[i] = "|" + "---|" * len(split_row(head))
    return "\n".join(lines), notes


def table_header(body: str) -> list[str]:
    """The header cells of the first markdown table: the line above its separator."""
    lines = [ln.strip() for ln in body.splitlines()]
    sep = next((i for i, ln in enumerate(lines) if _TABLE_SEP.match(ln)), None)
    return table_cells(lines[sep - 1]) if sep else []


def cell_text(cell: str) -> str:
    """A markdown table cell as the stage shows it: links become their text, and code and emphasis
    marks go, so a row named by what the reader sees matches what the server checked."""
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", cell)
    t = t.replace("`", "")
    t = re.sub(r"(?<!\w)([*_]{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", t)
    return t.strip()


def spec_tool(body: str) -> str | None:
    """Which shared tool a JSON body is written for, by its keys: nodes for a flowchart, actors or
    steps for a sequence, columns and boxes for a map, a unit and bars for bars, nodes with lanes or states for a graph. None when it is not a JSON object or names none."""
    try:
        spec = json.loads(body)
    except ValueError:
        return None
    if not isinstance(spec, dict):
        return None
    if "bars" in spec and "unit" in spec:
        return "bars"
    if "nodes" in spec:
        nodes = [n for n in spec["nodes"] if isinstance(n, dict)] if isinstance(spec["nodes"], list) else []
        graph = any("lane" in n or "state" in n for n in nodes) and not any("role" in n for n in nodes)
        return "graph" if graph else "flowchart"
    if "boxes" in spec and "columns" in spec:
        return "map"
    if "actors" in spec or "steps" in spec or "compare" in spec:
        return "sequence"
    return None


def strip_trailing_commas(text: str) -> tuple[str, list[tuple[int, int]]]:
    """`text` with every comma that stands right before a } or ] (outside strings) taken out, and where each
    was as (line, column), counted from 1."""
    out, found, in_str, esc, line, col = [], [], False, False, 1, 0
    for i, c in enumerate(text):
        col += 1
        if c == "\n":
            line, col = line + 1, 0
        if in_str:
            esc = (c == "\\") and not esc
            if c == '"' and not esc:
                in_str = False
            out.append(c)
            continue
        if c == '"':
            in_str = True
        elif c == "," and re.match(r"\s*[}\]]", text[i + 1 :]):
            found.append((line, col))
            continue
        out.append(c)
    return "".join(out), found


def json_problem(kind: str, title: str, body: str, err: ValueError) -> str:
    """Why a board spec is not JSON, with where: line and column, and the text round it."""
    line, col = getattr(err, "lineno", 1), getattr(err, "colno", 1)
    lines = body.splitlines() or [""]
    near = lines[min(line, len(lines)) - 1][max(0, col - 25): col + 15].strip()
    msg = getattr(err, "msg", str(err))
    hint = (" (a double quote inside a text is written \\\"; a comma may not stand before } or ])"
            if "delimiter" in msg or "Unterminated" in msg or "Expecting" in msg else "")
    return f'{kind} "{title}" not shown: the spec is not valid JSON, {msg} at line {line} column {col}, near "{near}"{hint}'


def check_table(title: str, body: str) -> tuple[str, list[str]]:
    """A table body made ready: only its first table is kept (the stage counts the rows of one), a row with
    more or fewer cells than the header is cut or padded to it, and a table past what the stage reads
    comfortably is reported. Returns the body and what to tell the author."""
    body, notes = mend_separators(title, body)
    if table_count(body) > 1:
        lines, cut, seen = body.splitlines(), None, 0
        for i, ln in enumerate(lines):
            if not ln.strip() and seen:
                cut = i
                break
            seen += bool(ln.strip())
        if cut is not None:
            rest = " ".join(" ".join(lines[cut:]).split())
            body = "\n".join(lines[:cut])
            notes.append(f'table "{title}" holds more than one table: only the first is shown, and the stage points '
                         f'at the rows of one table, so put each in its own [[show table | title]] (left out: "{rest[:50]}…")')
    header, rows = table_header(body), table_body_rows(body)
    if header:
        fixed = []
        for n, (line, row) in enumerate(zip([ln for ln in (x.strip() for x in body.splitlines())
                                              if ln and not _TABLE_SEP.match(ln)][1:], rows), 1):
            cells = split_row(line)
            if len(cells) != len(header):
                verb = "cut to" if len(cells) > len(header) else "padded to"
                hint = " (a | inside a cell is written \\|)" if len(cells) > len(header) else ""
                notes.append(f'table "{title}" row {n} ("{cell_text(row[0])[:30]}") has {len(cells)} cell{"" if len(cells) == 1 else "s"} but the '
                             f"header has {len(header)}; {verb} {len(header)}{hint}")
                cells = (cells + [""] * len(header))[: len(header)]
                line = "| " + " | ".join(cells) + " |"
            fixed.append(line)
        if any(n.startswith(f'table "{title}" row') for n in notes):
            lines = body.splitlines()
            out, it = [], iter(fixed)
            past_sep = False
            for ln in lines:
                if past_sep and ln.strip():
                    out.append(next(it, ln))
                else:
                    out.append(ln)
                if _TABLE_SEP.match(ln.strip()):
                    past_sep = True
            body = "\n".join(out)
        if not rows:
            notes.append(f'table "{title}" not shown: it has a header but no body rows; add the rows the answer talks '
                         "about, or say it in a sentence")
            return "", notes
        if len(rows) > MAX_TABLE_ROWS or len(header) > MAX_TABLE_COLUMNS:
            notes.append(f'table "{title}" has {len(rows)} rows and {len(header)} columns: the stage reads a table '
                         f"of up to {MAX_TABLE_ROWS} rows and {MAX_TABLE_COLUMNS} columns, so cut the rows and "
                         "columns the answer does not talk about, or split it into two boards")
        long = [w for r in rows for c in r for w in cell_text(c).split() if len(w) > TABLE_WORD_MAX]
        if long:
            notes.append(f'table "{title}" has a word of {len(max(long, key=len))} characters ("{max(long, key=len)[:30]}…") that cannot wrap: '
                         f"the stage scrolls the table sideways, or on a phone shows each row as a card; use a shorter word")
    return body, notes


def file_lines(text: str) -> list[str]:
    """A file's lines as its line numbers count them: split at newlines only, so a form feed, a vertical tab or a
    U+2028 inside a line does not start a new one. A last newline ends the last line."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return lines[:-1] if lines and lines[-1] == "" else lines


def as_pointed(kind: str) -> str:
    """The kind a point looks for: a change is pointed at as code is, by its lines."""
    return "code" if kind in ("code", "change") else kind


def scene_model(item: dict) -> stage_scene.SceneModel | None:
    kind = item["kind"]
    if kind == "code":
        return stage_scene.lines_model(range(item["start"], item["start"] + len(item["lines"])))
    if kind == "change":
        return stage_scene.change_model(item["hunks"])
    if kind == "table":
        return stage_scene.rows_model([cell_text(c) for c in table_first_cells(item["body"])],
                                      [cell_text(c) for c in table_header(item["body"])])
    if kind == "sequence":
        return stage_scene.sequence_model(item["visual"]["spec"])
    if kind == "flowchart":
        return stage_scene.flowchart_spec_model(item["visual"]["spec"])
    if kind == "map":
        return stage_scene.map_model(item["visual"]["spec"])
    if kind == "bars":
        return stage_scene.bars_model(item["visual"]["spec"])
    if kind == "graph":
        return stage_scene.graph_model(item["visual"]["spec"])
    if kind == "scene":
        return stage_scene.parts_model(item["visual"]["parts"])
    if kind == "screen":
        return stage_model.screen_model(item["visual"])
    if kind == "depth":
        return stage_model.depth_model(item["visual"])
    if kind == "world":
        return stage_model.world_model(item["visual"], item.get("grown"), item.get("made"))
    return None


# A full stop after one of these does not end a sentence ("e.g. the", "Dr. Smith", "vs. the old one", "the U.S. economy").
ABBREVIATIONS = {"e.g", "i.e", "vs", "etc", "approx", "dr", "mr", "mrs", "ms", "prof", "sr", "jr", "st", "cf", "fig",
                 "viz", "resp", "al", "inc", "ltd", "co", "u.s", "u.k", "u.n", "e.u", "a.m", "p.m", "ca", "est", "dept"}
# These end a sentence when a capital letter follows ("and so on, etc. The next one"), else they do not.
ABBREVIATION_ENDS = {"etc", "inc", "ltd", "co", "a.m", "p.m", "al", "ca"}
# A Greek question mark is a semicolon (';' or U+037E): it ends a sentence only before a Greek letter, so an English clause break stays one.
_SENTENCE_END = re.compile(r"(?:[.!?…\u037e][\"')\]]*\s+|;[\"')\]]*\s+(?=[\u0370-\u03ff\u1f00-\u1fff])|\n\s*)(?=\S)")
_WORD_BEFORE_DOT = re.compile(r"(?:\A|(?<=[\s(\"'\[]))((?:[A-Za-z]\.)*[A-Za-z]+)\Z")


def sentence_starts(text: str) -> list[int]:
    """Where each sentence after the first begins. A full stop after an abbreviation (e.g., vs., approx., Dr.,
    U.S.) or an initial (J. Smith) does not end one. The one splitter of the server and of the page, which
    reads the starts of an answer's entry (`starts`) rather than splitting again."""
    starts = []
    for m in _SENTENCE_END.finditer(text):
        end = m.start()
        if text[end] == "." and end:
            word = _WORD_BEFORE_DOT.search(text[max(0, end - 24):end])
            if word:
                w = word[1].lower()
                follows_capital = text[m.end()].isupper()
                # "J. R. R. Tolkien": an initial followed by another initial. A lone "plan B. Then" ends a sentence.
                before = text[: end - len(word[1])]
                initial = len(w) == 1 and word[1].isupper() and bool(
                    re.match(r"[A-Z]\.\s", text[m.end():m.end() + 3]) or re.search(r"(?:\A|\s)[A-Z]\.\s+\Z", before))
                if initial or (w in ABBREVIATIONS and not (w in ABBREVIATION_ENDS and follows_capital)):
                    continue
        starts.append(m.end())
    return starts


def _sub_tracked(pattern: str, repl: str, text: str, marks: list[int]) -> tuple[str, list[int]]:
    """re.sub that carries positions along: a position inside a replaced span moves to the end of
    its replacement, so a cue between two spaces lands on the word after them."""
    out, new_marks, spans, last, delta = [], list(marks), [], 0, 0
    for m in re.finditer(pattern, text):
        out.append(text[last : m.start()])
        out.append(repl)
        spans.append((m.start(), m.end(), m.start() + delta, len(repl)))
        delta += len(repl) - (m.end() - m.start())
        last = m.end()
    out.append(text[last:])
    for k, p in enumerate(marks):
        shift, inside = 0, None
        for a, b, new_a, n in spans:
            if p <= a:
                break
            if p < b:
                inside = new_a + n
                break
            shift += n - (b - a)
        new_marks[k] = inside if inside is not None else p + shift
    return "".join(out), new_marks


def place_cues(shown: str) -> tuple[str, list[int]]:
    """The answer as said, with the position of every CUE in it, after the whitespace is tidied the
    way a tag taken out of a sentence needs."""
    # A tag that opened a line leaves no indent behind it: the line starts with the word after it.
    shown = re.sub(rf"(^|\n)[ \t]*({CUE}+)[ \t]+", r"\1\2", shown)
    text, marks = "", []
    for c in shown:
        if c == CUE:
            marks.append(len(text))
        else:
            text += c
    text, marks = _sub_tracked(r"(?<=\S)[ \t]{2,}(?=\S)", " ", text, marks)  # where a tag was taken out
    text, marks = _sub_tracked(r"\n{3,}", "\n\n", text, marks)
    text, marks = _sub_tracked(r"[ \t]+\n", "\n", text, marks)
    lead = len(text) - len(text.lstrip())
    text = text.strip()
    # A cue fires on the word after it: one left on the space or the line break before that word moves
    # onto it, so two cues meant for one word never stand at two places.
    marks = [min(max(0, p - lead), len(text)) for p in marks]
    return text, [p + len(text[p:]) - len(text[p:].lstrip()) for p in marks]


BLOCK_TAG = re.compile(r"\[\[([^\[\]]*)\]\]")
# `[[ -f x ]]`, `[[ $a == b ]]`: a shell test written in speech, which is no tag.
_SHELL_TEST = re.compile(r"\A\s*(?:!\s*)?(?:-[A-Za-z]\s|\$|[^\s]+\s+(?:==|!=|=~|-eq|-ne|-lt|-gt|-le|-ge)\s)")
# What a tag is: the first word of a marker is a verb (show, point, key, note, a stop, + - next all focus ...).
_TAG_WORD = re.compile(r"\A\s*/?\s*([A-Za-z]+)")
# What an unclosed `[[` must start for the rest of its line to be dropped as a lost tag: a verb of the call.
_OPENS_TAG = re.compile(r"\s*(?:/?show|point|spot|trace|find|key(?:s| points?)?|go|note|check|guess|say\s*(?:it\s*)?back|deeper|next|all|focus|[+])"
                        r"(?![A-Za-z0-9])", re.IGNORECASE)


def shell_test(inner: str) -> bool:
    return bool(_SHELL_TEST.match(inner))


def find_close(buf: str, start: int) -> int:
    """Where the `]]` closing the tag that opens at `start` is: the first outside single brackets, so
    `[[note: a[b[0]]]]` ends after the last pair and `[[key: x[i]]]` keeps its `[i]`. With the brackets
    unbalanced, the first `]]`. -1 when there is none."""
    depth, i = 0, start + 2
    while i < len(buf):
        c = buf[i]
        if c == "[":
            depth += 1
        elif c == "]":
            if depth:
                depth -= 1
            elif buf.startswith("]]", i):
                return i
        i += 1
    return buf.find("]]", start + 2)


def block_tag(buf: str, m: re.Match) -> str | None:
    """What a [[...]] inside a diagram or table block is: 'close' ([[/show]], spaced as parse_head
    allows), 'open' (a new board tag of a known kind, not glued to a word as Mermaid's A[[Sub]] is),
    or None, body text."""
    verb, kind, _, _ = parse_head(m[1].strip())
    if verb == "/show":
        return "close"
    if verb == "show" and kind in BOARD_KINDS and not (m.start() and re.match(r"\w", buf[m.start() - 1])):
        return "open"
    return None


_CLOSE_AHEAD = re.compile(r"\[\[\s*/\s*show\s*\]\]", re.IGNORECASE)


class MarkerFilter:
    """Pulls [[...]] markers out of streamed text, even when split across chunks.

    Inside a diagram or table block only [[/show]] is a marker: Mermaid's A[[Sub]] is body text.
    A new [[show ...]] there ends the block as never closed ("unclosed"), and is read as a marker.
    A shell test (`[[ -f x ]]`) is text, and a `]]` inside single brackets does not end a tag.
    """

    def __init__(self):
        self._buf = ""
        self.in_block = False
        self.dropped = ""  # set by flush(): a tag that was never closed with ]]

    def flush(self) -> str:
        """What is left at the end. A tag never closed with ]] is dropped up to the end of its line,
        and named in `dropped`; the lines after it are still said. A lone [[ that starts no tag is text."""
        rest, self.dropped = self._buf, ""
        if rest.startswith("[[") and not self.in_block and _OPENS_TAG.match(rest[2:]):
            tag, nl, after = rest.partition("\n")
            rest, self.dropped = nl + after, tag
        self._buf, self.in_block = "", False
        return rest

    def _block_text(self, out: list[tuple[str, str]]) -> bool:
        """Body text up to [[/show]]; True once the block has closed."""
        for m in BLOCK_TAG.finditer(self._buf):
            what = block_tag(self._buf, m)
            if what == "open":
                # A new board tag before any [[/show]]: the open block was never closed. The new tag
                # stays in the buffer, to be read as a marker of its own.
                if m.start():
                    out.append(("text", self._buf[: m.start()]))
                out.append(("unclosed", ""))
                self._buf, self.in_block = self._buf[m.start() :], False
                return True
            if what == "close":
                if m.start():
                    out.append(("text", self._buf[: m.start()]))
                out.append(("marker", "/show"))
                self._buf, self.in_block = self._buf[m.end() :], False
                return True
        # Hold back a tail that may be a tag split across chunks.
        keep = 0
        start = self._buf.rfind("[[")
        if start >= 0 and "]]" not in self._buf[start:]:
            keep = len(self._buf) - start
        elif self._buf.endswith("["):
            keep = 1
        if len(self._buf) - keep:
            out.append(("text", self._buf[: len(self._buf) - keep]))
        self._buf = self._buf[len(self._buf) - keep :]
        return False

    def feed_ordered(self, text: str) -> list[tuple[str, str]]:
        """Like feed, but keeps text and markers in the order they arrived. A marker that opens a block of a
        kind the board does not know, with no [[/show]] to close it, comes as "bare": nothing after it is
        taken for its body."""
        self._buf += text
        out: list[tuple[str, str]] = []
        while True:
            if self.in_block and not self._block_text(out):
                return out
            start = self._buf.find("[[")
            if start < 0:
                keep = 1 if self._buf.endswith("[") else 0
                if len(self._buf) - keep:
                    out.append(("text", self._buf[: len(self._buf) - keep]))
                self._buf = self._buf[len(self._buf) - keep :]
                return out
            if start:
                out.append(("text", self._buf[:start]))
            close = find_close(self._buf, start)
            if close < 0:
                self._buf = self._buf[start:]
                return out
            written = self._buf[start : close + 2]
            marker = self._buf[start + 2 : close].strip()
            self._buf = self._buf[close + 2 :]
            if shell_test(marker):
                out.append(("text", written))
                continue
            kind = board_block_kind(marker)
            bare = kind is not None and kind not in BOARD_KINDS and not _CLOSE_AHEAD.search(self._buf)
            out.append(("bare" if bare else "marker", marker))
            self.in_block = kind is not None and not bare


# What an author means by a tag the call does not have, for the board: line that drops it.
TAG_SYNONYMS = {
    "highlight": "[[point: lines 12-14]], [[point: row 2]] or [[point: node X]]",
    "mark": "[[point: ...]]", "emphasize": "[[point: ...]]", "emphasise": "[[point: ...]]", "underline": "[[point: ...]]",
    "circle": "[[spot: ...]]", "zoom": "[[point: ...]], or [[go: ID]] on a depth board", "look": "[[spot: ...]]", "flash": "[[spot: ...]]",
    "ring": "[[spot: ...]]", "spotlight": "[[spot: ...]]", "follow": "[[trace: A > B > C]]", "path": "[[trace: A > B > C]]",
    "pause": "[[check]] (a stop with buttons) or a sentence boundary",
    "wait": "[[check]]", "stop": "[[check]]", "beat": "a short sentence", "break": "a new sentence",
    "hide": "to leave it out? a board stays on the stage until a new one is shown, so there is nothing to hide",
    "clear": "to leave it out? a board stays on the stage until a new one is shown",
    "remove": "to leave it out? a board stays on the stage until a new one is shown",
    "reveal": "[[+ target]]", "add": "[[+ target]]", "step": "[[+ target]] or [[next]]",
    "image": "[[show diagram]], [[show table]] or [[show page]]", "chart": "[[show flowchart]] or [[show table]]",
    "picture": "[[show page]]", "slide": "[[show table]] or [[show flowchart]]",
    "takeaway": "[[key: ...]]", "summary": "[[key: ...]]", "keypoint": "[[key: ...]]", "remember": "[[key: ...]]",
    "quiz": "[[check: question]] or [[find: question | KEY]]", "seek": "[[find: question | KEY]]",
}
_KNOWN_TAG_WORDS = ["show", "point", "go", "spot", "trace", "find", "key", "note", "check", "next", "all", "focus", "deeper", "guess",
                    *WORLD_VERBS]


def looks_like_tag(marker: str) -> bool:
    """A marker that is a bare word or `word: text` (`[[highlight: x]]`, `[[pause]]`): written as a tag,
    so it is dropped from the speech rather than read aloud. A shell test or anything with operators is text."""
    if shell_test(marker):
        return False
    head = marker.split(":", 1)[0].strip()
    return bool(re.fullmatch(r"/?[A-Za-z][\w-]*(?: [A-Za-z][\w-]*){0,2}", head)) and len(head) <= 30


def unknown_tag_problem(marker: str) -> str:
    word = (_TAG_WORD.match(marker) or [None, ""])[1].lower()
    guess = TAG_SYNONYMS.get(word)
    if guess is None:
        near = difflib.get_close_matches(word, [*_KNOWN_TAG_WORDS, *TAG_SYNONYMS], n=1, cutoff=0.7)
        guess = TAG_SYNONYMS.get(near[0], f"[[{near[0]}]]") if near else None
    shown = marker if len(marker) <= 40 else marker[:39] + "…"
    hint = (f"did you mean {guess}" if guess.startswith("to ") else f"did you mean {guess}?") if guess else \
        "did you mean [[show ...]], [[point: ...]], [[key: ...]], [[+ target]] or [[next]]?"
    return f"unknown tag [[{shown}]] was left out of the speech; {hint}"


def part_label(model: stage_scene.SceneModel, key: str) -> str:
    """A part as the author wrote it, for a board: line: its label, else its id."""
    for name, k in model.names.items():
        if k == key:
            return name
    return key.split(":", 1)[-1].split("#", 1)[-1]


def point_for(key: str) -> str:
    """The [[point ...]] that lights a part, from its key."""
    if key.startswith("row#"):
        return f"[[point: row {key[4:]}]]"
    if key == stage_scene.OUTCOME:
        return "[[point: outcome]]"  # the outcome box is named "outcome", never by its key's "end"
    prefix, _, ident = key.partition(":")
    return f"[[point: {prefix} {ident}]]" if ident and prefix in ("node", "step", "box", "zone", "route", "part") else \
        f"[[point: {ident or key}]]"


def outcome_title_of(item: dict) -> str:
    visual = item.get("visual")
    spec = visual.get("spec") if isinstance(visual, dict) else None
    outcome = spec.get("outcome") if isinstance(spec, dict) else None
    return str(outcome.get("title") or "") if isinstance(outcome, dict) else ""


UNNAMED_SHOWN = 6  # the unnamed parts a board: line lists by name; the rest are counted


def unnamed_parts(model: stage_scene.SceneModel, by_order: list[str]) -> list[str]:
    """The parts of a board no sentence names: the ones the stepper put in by order. (scene.unnamed_parts takes
    sentences and answers with dicts, a different question, so it is not asked here.)"""
    return list(by_order)


def by_order_problem(title: str, model: stage_scene.SceneModel, by_order: list[str], plan: dict, sentences: list[str],
                     outcome_title: str = "") -> str:
    """Each part no sentence names, by its label, with the sentence it came in with and the tag that would
    place it. A sequence's outcome box has no sentence of its own to put a tag in: it needs a closing sentence."""
    landed = {}
    for n, steps in plan.items():
        for keys in steps:
            for k in keys:
                landed.setdefault(k, n)
    parts = unnamed_parts(model, by_order)
    groups: dict[int | None, list[str]] = {}
    closing = []
    for key in parts[:UNNAMED_SHOWN]:
        if key == stage_scene.OUTCOME:
            label = outcome_title or part_label(model, key)
            closing.append(f'end with a sentence that says "{label}" and carries {point_for(key)}')
        else:
            groups.setdefault(landed.get(key), []).append(f'"{part_label(model, key)}" {point_for(key)}')
    lines = []
    for n, tags in groups.items():
        where = f'in "{cut_words(" ".join(sentences[n].split()), 40)}"' if n is not None and n < len(sentences) else "in its sentence"
        lines.append(f"{where}: {', '.join(tags)}")
    lines += closing
    more = f"; and {len(parts) - UNNAMED_SHOWN} more" if len(parts) > UNNAMED_SHOWN else ""
    return (f'{len(parts)} of {len(model.order)} parts of "{title}" are named by no sentence, so they came in by '
            f"order, not where they are said. Say each one's words in the sentence about it, or put its tag there, "
            f"{'; '.join(lines)}{more}")


class Board:
    """What the tutor shows on the page. Code is read from disk, never retyped by the model."""

    MAX_LINES = 60

    def __init__(self, code_dir: Path | None, log: "Call", on_add=None):
        self.code_dir = code_dir.resolve() if code_dir else None
        self.log = log
        self.items: list[dict] = []
        self.open: dict | None = None  # a diagram or table whose body is still streaming in
        self.problems: list[str] = []  # tags that could not be shown as asked, for the reply's sender
        self.on_add = on_add  # puts each item on the stage
        self.cues: list[dict] = []  # this reply's cues, in tag order; a show cue gets its view once accepted
        self.spill = ""
        self.verb_name = "point"  # the word of the pointer being handled: point, or go for a depth board's camera
        self.refused: dict[str, str] = {}  # this reply's refused boards by folded title -> the title as written
        self.last_refused: str | None = None  # the title of the latest board of this reply if it was refused, else None
        self.refusal_told: set[str] = set()  # the refusals a pointer was already dropped for with a board: line
        self.found_find = False  # a [[find]] stood in this reply: it ends the answer

    def begin_reply(self) -> None:
        self.refused, self.last_refused, self.refusal_told = {}, None, set()
        self.found_find = False

    def refuse(self, title: str) -> None:
        self.refused[fold(title)] = title
        self.last_refused = title

    def refused_for(self, title: str, what: str) -> bool:
        """A pointer or verb that names a board of this reply that was refused, or names none while the latest
        board was refused, is dropped with one board: line naming the refusal: never lit on an earlier board."""
        key = fold(title) if title else None
        named = self.refused.get(key) if key else self.last_refused
        if named is None:
            return False
        tell = fold(named)
        if tell not in self.refusal_told:
            self.refusal_told.add(tell)
            self.problem(f'{what} not shown: the board "{named}" was not shown (see the board: line above), '
                         "so there is nothing on the stage to point at; fix that board and show it again")
        return True

    def marker(self, text: str, bare: bool = False) -> bool:
        """Handle a board marker; False if the marker isn't a board marker. Every show tag records a
        cue where it stood, and so does a point tag that can be shown. `bare`: a block of a kind the
        board does not know, with no [[/show]] after it, so nothing after the tag is its body."""
        att = parse_attention(text)
        if att is not None:
            self.attend(att)
            return True
        moved = parse_world(text)
        if moved is not None:
            self.world(moved)
            return True
        point = parse_point(text)
        if point is not None:
            self.verb_name = "go" if re.match(r"\s*go(?![a-z0-9])", text, re.IGNORECASE) else "point"
            self.point(*point)
            return True
        step = stage_scene.parse_verb(text)
        if step is not None:
            self.verb(step)
            return True
        verb, kind, rest, title = parse_head(text)
        if verb == "/show":
            self.spill += self.close_block()  # with no open block a stray [[/show]] is harmless
            return True
        if verb != "show":
            return False
        if kind in LINE_KINDS:
            self.spill += self.close_block()
            cue, n = self.new_cue(), len(self.items)
            add = {"code": self.add_code, "change": self.add_change, "page": self.add_page,
                   "screen": self.add_screen, "depth": self.add_depth, "world": self.add_world}[kind]
            try:
                add(rest, title)
            except Exception as err:  # noqa: BLE001  one bad board never costs the others of the answer
                self.problem(f"{kind} not shown, {type(err).__name__}: {err}")
            if len(self.items) > n:
                cue["view"] = self.items[-1]["view"]
            else:
                self.refuse(title or rest.strip() or kind)
            return True
        self.spill += self.close_block()
        title = title or rest  # [[show table: Ports]] names the board like [[show table | Ports]]
        if not kind:
            self.problem("board kind missing after show, use code, change, diagram or table")
        elif kind not in BOARD_KINDS:
            self.problem(f'unknown board kind "{kind}", use code, change, sequence, flowchart, map, bars, graph or table'
                         + ("; there is no [[/show]] after it, so the text after it was left alone" if bare else ""))
        if bare:
            return True
        self.open = {"kind": kind or "?", "title": title, "body": "", "cue": self.new_cue()}
        return True

    def new_cue(self) -> dict:
        """A cue to front a board; its view is set when the board is accepted, else it is dropped."""
        cue = {"kind": "front", "view": None}
        self.cues.append(cue)
        return cue

    def find(self, title: str, kind: str | None = None) -> dict | None:
        """The board a point means: the one titled so, or with no title the last board shown, earlier
        in this reply or else earlier in the call. Among boards of that title, one of `kind` (code
        counts a change too) wins, then one titled exactly so, then the latest."""
        if not title:  # a page has nothing to point at, so the last board shown is the last one that has
            return next((i for i in reversed(self.items) if i["kind"] != "page"), None)
        want = fold(title)

        def bare(item):
            return re.sub(r" \(first \d+ lines\)$", "", item.get("title") or "")

        found = [item for item in self.items
                 if want in (fold(item.get("title") or ""), fold(bare(item)), item["view"])]
        if kind:
            found = [i for i in found if as_pointed(i["kind"]) == kind] or found
        exact = [i for i in found if title.strip() in (i.get("title"), bare(i))]
        return (exact or found)[-1] if found else None

    def item_for(self, view: str) -> dict | None:
        return next((i for i in reversed(self.items) if i["view"] == view), None)

    def verb(self, step: stage_scene.Verb) -> None:
        if step.name in stage_scene.LATER:
            self.problem(f'"{step.name}" is not supported yet; dropped')
            return
        if self.refused_for(step.title, step.name):
            return
        item = self.find(step.title)
        if item is None:
            self.problem(f'{step.name} not shown: no board titled "{step.title}" in this call' if step.title
                         else f"{step.name} not shown: no board has been shown yet")
            return
        self.cues.append({"kind": "frame", "view": item["view"], "verb": step})

    def attend(self, att: dict) -> None:
        """[[spot ...]], [[trace ...]], [[find ...]]: the stage's attention layer on any board [[point]] reaches.
        Each key is resolved as a point at it would be (a bare key takes the board's own form: node on a depth
        board, part on a screen, box on a map), and the tag makes one frame cue whose focus is the keys and whose
        `att` tells the stage how to draw them. A key the board lacks refuses the tag with the nearest keys."""
        verb, title = att["verb"], att["title"]
        if self.refused_for(title, verb):
            return
        need = {"spot": "[[spot: KEY, KEY | title | text]]", "trace": "[[trace: A > B > C]]",
                "find": "[[find: question | KEY | hint]]"}[verb]
        if verb == "find" and not att["q"]:
            self.problem(f"find not shown: it needs a question and the part to find: {need}")
            return
        if not att["keys"] or (verb == "trace" and len(att["keys"]) < 2):
            self.problem(f"{verb} not shown: {'a trace needs two parts or more' if verb == 'trace' else 'name a part'}: {need}")
            return
        view, keys, item = None, [], None
        for raw in att["keys"]:
            got = self.attention_keys(title, raw, verb)
            if got is None:
                return
            if view is not None and got[0] != view:
                self.problem(f"{verb} not shown: its parts are on different boards; a {verb} stays on one board")
                return
            view, item = got[0], self.item_for(got[0])
            keys += [k for k in got[1] if k not in keys]
        if verb == "spot":
            data: dict = {"spot": keys}
            if att["label"]:
                data["label"] = {k: v for k, v in att["label"].items() if v}
        elif verb == "trace":
            data = {"trace": keys}
        else:
            data = {"ask": {"key": keys[0], "name": self.part_name(item, keys[0]), "q": att["q"]}}
            if att["hint"]:
                data["ask"]["hint"] = att["hint"]
        self.cues.append({"kind": "frame", "view": view, "verb": stage_scene.Verb("focus", keys=keys, att=data)})
        if verb == "find":
            self.found_find = True
            self.spill += f" {att['q']} "

    def attention_keys(self, title: str, raw: str, verb: str) -> tuple[str, list[str]] | None:
        """The board view and keys one key of an attention tag names, read as [[point]] reads it; None, with the
        point's board: line said for this verb, when it names nothing."""
        target = raw
        if not _POINT_TARGET.fullmatch(raw) or re.fullmatch(r"[\w.-]+", raw):
            item = self.attention_board(title, raw)
            if item is None:
                self.problem(f'{verb} not shown: no board titled "{title}" in this call' if title
                             else f"{verb} not shown: no board has been shown yet")
                return None
            kind = item["kind"]
            if kind == "world":
                key = self.world_key(item, raw)
                if key is None:
                    self.world_miss(item, raw, verb)
                    return None
                return item["view"], ["node:" + key]
            form = ATT_FORM_BY_KIND.get(kind)
            if kind == "map" and form:
                model = scene_model(item)
                form = next((f for f in ("box", "zone", "route") if f"{f}:{raw}" in model.keys), "box")
            if kind in ("code", "change"):
                target = (f"lines {raw}" if "-" in raw else f"line {raw}") if re.fullmatch(r"\d+(?:\s*-\s*\d+)?", raw) else raw
            elif kind == "table":
                target = f"row {raw}" if raw.isdigit() else f'row "{raw}"'
            elif form:
                target = f"{form} {raw}"
            title = title or item.get("title") or ""
        before, problems = len(self.cues), len(self.problems)
        self.verb_name = "point"
        self.point(title, target)
        new = self.cues[before:]
        del self.cues[before:]
        for i in range(problems, len(self.problems)):
            self.problems[i] = re.sub(r"\A(?:point|go) not shown", f"{verb} not shown", self.problems[i])
        frames = [c for c in new if c["kind"] == "frame"]
        if not frames:
            if len(self.problems) == problems:
                self.problem(f'{verb} not shown: could not read "{raw}"')
            return None
        return frames[-1]["view"], list(frames[-1]["verb"].keys or [])

    def attention_board(self, title: str, raw: str) -> dict | None:
        """The board a bare key means: the one titled so; with no title, the latest depth board that holds it, else
        the latest board that has parts to point at."""
        if title:
            return self.find(title)
        for item in reversed(self.items):
            if item["kind"] == "depth" and any(r["id"] == raw for r in item["visual"]["nodes"]):
                return item
            if item["kind"] == "world" and self.world_key(item, raw) is not None:
                return item
        return self.find("")

    @staticmethod
    def part_name(item: dict | None, key: str) -> str:
        """How a part reads on its board: a depth node's title, else its label in the scene."""
        if item is None:
            return key.split(":", 1)[-1]
        if item["kind"] == "depth":
            want = key.split(":", 1)[-1]
            return next((r.get("title") or want for r in item["visual"]["nodes"] if r["id"] == want), want)
        if item["kind"] == "world":
            want = key.split(":", 1)[-1]
            rows = [*({"key": e["id"], "name": e.get("name")} for e in Board.world_entities(item)), *(item["visual"].get("parts") or [])]
            return next((r.get("name") or want for r in rows if r["key"] == want), want)
        want = key.split(":", 1)[-1].split("#", 1)[0]
        visual = item.get("visual") if isinstance(item.get("visual"), dict) else {}
        spec = visual.get("spec") if isinstance(visual.get("spec"), dict) else None
        for group in ("nodes", "boxes", "steps", "actors", "bars"):
            for part in (spec or {}).get(group) or []:
                if isinstance(part, dict) and str(part.get("id")) == want:
                    label = part.get("label") or part.get("name") or part.get("title")
                    if label:
                        return str(label)
        model = scene_model(item)
        if item["kind"] == "screen":
            part = next((p for p in stage_model.screen_parts(visual) if f"part:{p['id']}" == key), None)
            if part and part["name"]:
                return part["name"]
        return part_label(model, key) if model is not None else key.split(":", 1)[-1]

    def point(self, title: str, raw: str) -> None:
        """[[point ...]]: a cue that lights up lines of code, table rows, a column or a cell, a diagram node or edge."""
        say = self.verb_name
        self.verb_name = "point"
        if self.refused_for(title, say):
            return
        named = re.match(r"nodes?\s+(?P<ids>\S.*)\Z", raw.strip(), re.IGNORECASE | re.DOTALL)
        if named and self.world_go(title, named["ids"], say):
            return
        m = _POINT_TARGET.fullmatch(raw.strip())
        if m and m["node"]:
            depth, handled = self.find_depth(title, m["node"], say)
            if handled:
                if depth is not None:
                    self.point_node(depth, depth.get("title") or "depth", m["node"], say)
                return
        elif say == "go":
            self.problem("go not shown: name a node, [[go: ID]], [[go: ID, ID]] or [[go: all]]")
            return
        if not m:
            item = self.find(title)
            if item is not None and item["kind"] in POINT_FORMS_BY_KIND:
                self.problem(f'point not shown: could not read "{raw.strip()}"; "{item.get("title") or item["kind"]}" '
                             f'is a {item["kind"]}{" board" if item["kind"] in DRAWN_KINDS else ""}, '
                             f'use {POINT_FORMS_BY_KIND[item["kind"]]}')
            else:
                self.problem(f"point not shown: {POINT_FORMS}")
            return
        row_text = m["text"] or m["curly"] or m["single"]
        wanted = ("code" if m["line"] else
                  "table" if (m["n"] or m["rowlist"] or row_text or m["cell"] or m["column"]) else
                  "scene" if m["part"] else "diagram")
        item = self.find(title, wanted)
        if item is None:
            pages = [i for i in self.items if i["kind"] == "page"]
            if not title and pages:  # the only boards shown are pages, which have nothing to light
                name = pages[-1].get("title") or "page"
                self.problem(f'point not shown: "{name}", the last board shown, is a page, which has no lines, rows '
                             "or nodes to light")
            else:
                self.problem(f'point not shown: no board titled "{title}" in this call' if title
                             else "point not shown: no board has been shown yet")
            return
        name, kind = item.get("title") or item["kind"], item["kind"]
        if kind == "page":
            self.problem(f'point not shown: "{name}" is a page, which has no lines, rows or nodes to light')
            return
        if kind in ("scene", "screen"):
            self.point_part(item, name, m)
            return
        if kind in VISUAL_KINDS:
            self.point_visual(item, name, m)
            return
        use = POINT_FORMS_BY_KIND[kind]
        if m["step"] or m["part"] or m["mapk"] or m["mode"] or m["edge"] or m["outcome"]:
            self.problem(f'point not shown: "{name}" is a {kind}; use {use}')
            return
        if as_pointed(kind) != wanted or (m["old"] and kind != "change"):
            self.problem(f'point not shown: "{name}" is a {kind}; use {use}')
            return
        if kind == "change" and m["old"]:
            # A removed line, by its number before the change.
            a, b = sorted((int(m["a"]), int(m["b"] or m["a"])))
            gone = [r["old"] for h in item["hunks"] for r in h["lines"] if r["op"] == "-"]
            if not all(n in gone for n in range(a, b + 1)):
                said = f"old line {a} is" if a == b else f"old lines {a}-{b} are"
                self.problem(f'point not shown: {said} not removed in "{name}"'
                             + (f" (removed: {', '.join(map(str, gone))})" if gone else " (it removes no line)"))
                return
            target = {"type": "keys", "keys": [f"old:{n}" for n in range(a, b + 1)]}
        elif kind == "change":
            a = int(m["a"])
            b = int(m["b"]) if m["b"] else a
            a, b = min(a, b), max(a, b)
            spans = [(min(n), max(n)) for n in ([r["new"] for r in h["lines"] if r["new"] is not None]
                                                 for h in item["hunks"]) if n]
            if not any(lo <= a and b <= hi for lo, hi in spans):
                said = f"line {a} is" if a == b else f"lines {a}-{b} are"
                shown = ", ".join(f"{lo}-{hi}" for lo, hi in spans)
                self.problem(f'point not shown: {said} not in the new lines shown in "{name}" ({shown})')
                return
            # the lines as they are shown, with any line removed between them
            target = {"type": "keys", "keys": stage_scene.resolve(scene_model(item), f"{a}-{b}", name)[0]}
        elif kind == "code":
            a = int(m["a"])
            b = int(m["b"]) if m["b"] else a
            a, b = min(a, b), max(a, b)
            first, last = item["start"], item["start"] + len(item["lines"]) - 1
            if a < first or b > last:
                said = f"line {a} is" if a == b else f"lines {a}-{b} are"
                if b < first or a > last:
                    self.problem(f'point not shown: {said} outside lines {first}-{last} of "{name}"')
                    return
                # Partly visible: the lines that are shown are lit, and the author is told which were not.
                a, b = max(a, first), min(b, last)
                self.problem(f'point clipped to lines {a}-{b}: {said} partly outside lines {first}-{last} shown of "{name}"')
            target = {"type": "lines", "a": a, "b": b}
        elif kind == "table":
            target = self.table_target(item, name, m, row_text)
            if target is None:
                return
        else:
            # The stage lights what the scene keys, so a node is one the scene found: a subgraph too.
            node, model = m["node"].strip(), scene_model(item)
            if model is None:
                self.problem(f'point not shown: "{name}" is not a graph or flowchart, so the stage cannot light a node in it')
                return
            key = next((k for k in (f"node:{node}", f"group:{node}") if k in model.keys), None)
            if key is None:
                self.problem(f'point not shown: no node {node} in "{name}"')
                return
            target = {"type": "key", "key": key}
        self.cues.append({"kind": "frame", "view": item["view"],
                          "verb": stage_scene.Verb("focus", keys=self.target_keys(item, target))})

    def table_target(self, item: dict, name: str, m: re.Match, row_text: str | None) -> dict | None:
        """What a point at a table names: a cell, a column, rows by number or list, or a row by its first
        cell (and its second, when the first is not enough). None, with a board: line, when it names nothing."""
        model, cells = scene_model(item), table_first_cells(item["body"])
        header = table_header(item["body"])
        if m["cell"]:
            # One cell, read as the scene reads it: its row by number or first cell, its column by number or header.
            keys, _ = stage_scene.resolve(model, "cell " + m["cell"], name)
            if not keys:
                self.problem(f'point not shown: no cell {m["cell"].strip()} in "{name}" '
                             f"({len(cells)} rows, columns: {', '.join(cell_text(h) for h in header) or 'none'})")
                return None
            return {"type": "key", "key": keys[0]}
        if m["column"]:
            raw = m["column"].strip().strip("\"'“”‘’").strip()
            col = int(raw) if raw.isdecimal() else model.columns.get(stage_scene.fold(raw))
            if not col or not 1 <= col <= len(header) or not cells:
                self.problem(f'point not shown: no column {m["column"].strip()} in "{name}" '
                             f"(columns: {', '.join(cell_text(h) for h in header) or 'none: the table has no header'})")
                return None
            return {"type": "keys", "keys": [f"cell#{r}.{col}" for r in range(1, len(cells) + 1)]}
        if m["rowlist"]:
            rows = sorted({int(n) for n in re.split(r"\s*,\s*", m["rowlist"])})
            if rows[-1] > len(cells) or rows[0] < 1:
                self.problem(f'point not shown: "{name}" has {len(cells)} rows, not row {rows[-1] if rows[-1] > len(cells) else rows[0]}')
                return None
            return {"type": "keys", "keys": [f"row#{n}" for n in rows]}
        if m["n"]:
            a, b = sorted((int(m["n"]), int(m["n2"] or m["n"])))
            if not 1 <= a <= b <= len(cells):
                said = f"row {a}" if a == b else f"rows {a}-{b}"
                self.problem(f'point not shown: "{name}" has {len(cells)} rows, not {said}')
                return None
            return {"type": "row", "n": a, "b": b}
        # Matched as the stage sees the row: by its first cell's text, not its markdown.
        said = cell_text(row_text)
        first = [fold_like_stage(cell_text(c)) for c in cells]
        hits = [i for i, c in enumerate(first) if c == fold_like_stage(said)]
        if m["text2"] and hits:
            second = fold_like_stage(cell_text(m["text2"]))
            body = table_body_rows(item["body"])
            both = [i for i in hits if len(body[i]) > 1 and fold_like_stage(cell_text(body[i][1])) == second]
            if not both:
                self.problem(f'point not shown: no row of "{name}" starts with "{row_text}" and then "{m["text2"]}"')
                return None
            return {"type": "row", "n": both[0] + 1, "b": both[0] + 1}
        if not hits:
            self.problem(f'point not shown: no row of "{name}" starts with "{row_text}"')
            return None
        if len(hits) > 1:
            self.problem(f'{len(hits)} rows of "{name}" start with "{row_text}": the first was lit; to light another '
                         f'name its row number ([[point: row {hits[1] + 1}]]) or its second cell '
                         f'([[point: row "{row_text}", "second cell"]])')
        return {"type": "row", "n": hits[0] + 1, "b": hits[0] + 1}

    def find_depth(self, title: str, ids_text: str, say: str) -> tuple[dict | None, bool]:
        """The depth board a `go` or `point: node` means, and whether the tag is a depth tag (handled here, found or
        refused). A title names its board; with none, the latest depth board that holds the first id. A `point` at
        an id no depth board holds falls through to the other boards (a flowchart's node); a `go` never does."""
        boards = [i for i in self.items if i["kind"] == "depth"]
        first = ids_text.split(",")[0].strip()

        def holds(item: dict) -> bool:
            return first.lower() == "all" or first in {r["id"] for r in item["visual"]["nodes"]}

        if title:
            item = self.find(title, "depth")
            if item is not None and item["kind"] == "depth":
                return item, True
            if say == "go":
                self.problem(f'go not shown: no depth board titled "{title}" in this call' if not boards else
                             f'go not shown: "{title}" is not a depth board; the depth boards are '
                             + ", ".join(f'"{b.get("title")}"' for b in boards))
                return None, True
            return None, False
        if not boards:
            if say == "go":
                self.problem("go not shown: no depth board has been shown yet")
                return None, True
            return None, False
        item = next((b for b in reversed(boards) if holds(b)), None)
        if item is not None:
            return item, True
        others = [i for i in self.items if i["kind"] in ("diagram", "flowchart", "graph")]
        if say == "point" and others:
            return None, False
        self.point_node(boards[-1], boards[-1].get("title") or "depth", ids_text, say)  # refuses, with the nearest ids
        return None, True

    def point_node(self, item: dict, name: str, ids_text: str, say: str = "point") -> None:
        """A camera cue for a depth board: every id must be a node of it (or `all`, its root), else the tag is
        refused with the three nearest ids and no cue is made."""
        rows = item["visual"]["nodes"]
        have = [r["id"] for r in rows]
        root = next((r["id"] for r in rows if r.get("parent") is None), have[0] if have else "")
        ids: list[str] = []
        for raw in ids_text.split(","):
            want = raw.strip()
            if not want:
                continue
            if want.lower() == "all":
                want = root
            elif want not in have:
                folded = {fold(r["title"]): r["id"] for r in rows if r.get("title")}
                want = folded.get(fold(want), want)
            if want not in have:
                near = difflib.get_close_matches(want, have, n=3, cutoff=0.0)
                self.problem(f'{say} not shown: no node "{want}" in "{name}"; nearest: {", ".join(near)}')
                return
            if want not in ids:
                ids.append(want)
        if not ids:
            self.problem(f'{say} not shown: name a node of "{name}"')
            return
        self.cues.append({"kind": "frame", "view": item["view"],
                          "verb": stage_scene.Verb("focus", keys=["node:" + i for i in ids])})

    def point_part(self, item: dict, name: str, m: re.Match) -> None:
        """A point at a scene's part, by its id or its name."""
        if not m["part"]:
            self.problem(f'point not shown: "{name}" is a {item["kind"]}; use part ID')
            return
        want = m["part"].strip()
        if item["kind"] == "screen" and want.isdigit():  # a screen's parts are p1, p2, ... in order: part 3 is p3
            want = "p" + want
        keys, _ = stage_scene.resolve(scene_model(item), "part " + want, name)
        if not keys:
            self.problem(f'point not shown: no part {m["part"].strip()} in "{name}"')
            return
        self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=keys)})

    def point_visual(self, item: dict, name: str, m: re.Match) -> None:
        """A point at a sequence's step, a flowchart's node or edge, a bars or graph board's part, or a map's box, zone or route step: lit by its key."""
        kind = item["kind"]
        if kind in ("bars", "graph"):
            self.point_drawn(item, name, m)
            return
        if m["column"] or m["rowlist"] or m["n"] or m["text"] or m["curly"] or m["single"] or m["cell"] or m["line"]:
            self.problem(f'point not shown: "{name}" is a {kind}; use {POINT_FORMS_BY_KIND[kind]}')
            return
        if m["edge"]:
            keys = self.edge_keys(item, name, m["edge"]) if kind == "flowchart" else None
            if keys is None and kind != "flowchart":
                self.problem(f'point not shown: "{name}" is a {kind}; use {POINT_FORMS_BY_KIND[kind]}')
            if keys:
                self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=keys)})
            return
        if m["outcome"]:
            keys = self.outcome_keys(item, name) if kind == "sequence" else None
            if keys is None and kind != "sequence":
                self.problem(f'point not shown: "{name}" is a {kind}; use {POINT_FORMS_BY_KIND[kind]}')
            if keys:
                self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=keys)})
            return
        if item["kind"] == "map":
            if not m["mapk"]:
                self.problem(f'point not shown: "{name}" is a map; use box ID, zone N or route N')
                return
            key = f'{m["mapk"].lower()}:{m["mapid"].strip()}'
            if key not in scene_model(item).keys:
                self.problem(f'point not shown: no {m["mapk"].lower()} {m["mapid"].strip()} in "{name}"')
                return
            self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=[key])})
            return
        if m["mode"]:
            key = f'mode:{"both" if m["mode"].lower() == "merged" else m["mode"].lower()}'  # merged: the old name of both
            if item["kind"] != "sequence":
                self.problem(f'point not shown: "{name}" is a {item["kind"]}; use node ID')
                return
            if key not in scene_model(item).keys:
                self.problem(f'point not shown: "{name}" has no before and after to point at; write the sequence with compare')
                return
            self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=[key])})
            return
        want = ("step", m["step"]) if item["kind"] == "sequence" else ("node", m["node"])
        if not want[1] or m["part"]:
            use = "step ID" if item["kind"] == "sequence" else "node ID"
            self.problem(f'point not shown: "{name}" is a {item["kind"]}; use {use}')
            return
        key = f"{want[0]}:{want[1].strip()}"
        if want[0] == "node" and key not in scene_model(item).keys:
            key = f"group:{want[1].strip()}"  # a subgraph of a Mermaid graph drawn as a map
        if key in scene_model(item).keys:
            keys, note = [key], None
        else:  # a label or a near id: read as the part it names, with a board: line, as bars and graph boards do
            keys, note = stage_scene.resolve(scene_model(item), f"{want[0]} {want[1].strip()}", name)
        if not keys:
            self.problem(f'point not shown: no {want[0]} {want[1]} in "{name}"')
            return
        if note:
            self.problem(note)
        self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=keys)})

    def edge_keys(self, item: dict, name: str, raw: str) -> list[str] | None:
        """The keys of a flowchart edge named `A->B` (a `#N` after it for the Nth of several between the
        same two nodes) or by its label. None, with a board: line, when no edge is named so."""
        model, spec = scene_model(item), item["visual"]["spec"]
        raw = raw.strip()
        valid = ", ".join(dict.fromkeys(f"{e['from']}->{e['to']}" for e in spec.get("edges") or []))
        pair = re.fullmatch(r"(?P<a>.+?)\s*-+>\s*(?P<b>.+?)(?:\s*#(?P<n>\d+))?", raw)
        if pair:
            keys, note = stage_scene.resolve(model, f"{pair['a'].strip()}->{pair['b'].strip()}", name)
            if pair["n"] and keys:
                n = int(pair["n"])
                if not 1 <= n <= len(keys):
                    self.problem(f'point not shown: only {len(keys)} edge(s) go {pair["a"]}->{pair["b"]} in "{name}", not #{n}')
                    return None
                keys = [keys[n - 1]]
        else:
            want, seen, keys, note = stage_scene.fold(raw.strip("\"'“”‘’")), {}, [], None
            for e in spec.get("edges") or []:
                pair_ = (e["from"], e["to"])
                key = f"edge:{pair_[0]}->{pair_[1]}#{seen.get(pair_, 0)}"
                seen[pair_] = seen.get(pair_, 0) + 1
                if want and stage_scene.fold(str(e.get("label") or "")) == want:
                    keys.append(key)
        if not keys:
            self.problem(f'point not shown: no edge {raw} in "{name}"' + (f" (its edges: {valid})" if valid else
                                                                          " (it has no edges)"))
            return None
        if note:
            self.problem(note)
        return keys

    def outcome_keys(self, item: dict, name: str) -> list[str] | None:
        """A sequence's outcome box; on a before-and-after board (which has none) the rows that differ."""
        model, spec = scene_model(item), item["visual"]["spec"]
        if stage_scene.OUTCOME in model.keys or spec.get("outcome"):
            return [stage_scene.OUTCOME]  # the key the scene names the box by
        if spec.get("compare"):
            keys = [f"step:{s['id']}" for s in spec.get("steps") or []
                    if s.get("change") in ("changed", "moved", "added", "removed") and f"step:{s['id']}" in model.keys]
            if keys:
                return keys
            self.problem(f'point not shown: "{name}" compares two flows that are the same, so no row differs')
            return None
        self.problem(f'point not shown: "{name}" has no outcome box; give the spec an outcome or use step ID')
        return None

    def point_drawn(self, item: dict, name: str, m: re.Match) -> None:
        """A point at a bars board (`bar X`, `rows A-B`, `row "label"`) or a graph's node (`node X`) or frame
        (`before`, `after`, `both`). A name that is nearly an id is read as it, with a `board:` line; one that is
        not is a `board:` line listing what the board has."""
        model, kind = scene_model(item), item["kind"]
        row_text = m["text"] or m["curly"] or m["single"]
        if kind == "graph" and m["mode"]:
            key = f'mode:{"both" if m["mode"].lower() == "merged" else m["mode"].lower()}'
            if key not in model.keys:
                self.problem(f'point not shown: "{name}" has no before and after to point at; mark a node new, ghost or struck')
                return
            keys, note = [key], None
        elif kind == "graph" and m["node"]:
            keys, note = stage_scene.resolve(model, "node " + m["node"].strip(), name)
        elif kind == "bars" and m["bar"]:
            keys, note = stage_scene.resolve(model, "bar " + m["bar"].strip(), name)
        elif kind == "bars" and m["n"]:
            keys, note = stage_scene.resolve(model, f'rows {m["n"]}' + (f'-{m["n2"]}' if m["n2"] else ""), name)
        elif kind == "bars" and row_text:
            keys, note = stage_scene.resolve(model, row_text, name)
        else:
            use = POINT_FORMS_BY_KIND[kind]
            self.problem(f'point not shown: "{name}" is a {kind} board; use {use}')
            return
        if not keys:
            have = ", ".join(k.split(":", 1)[1] for k in model.order[:8]) + (" ..." if len(model.order) > 8 else "")
            self.problem(note.replace("matches nothing; dropped", f"matches nothing; the {'bars' if kind == 'bars' else 'nodes'} are {have}")
                         if note else f'point not shown: nothing in "{name}" matches')
            return
        if note:
            self.problem(note)  # read as the nearest id
        self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb("focus", keys=keys)})

    @staticmethod
    def target_keys(item: dict, target: dict) -> list[str]:
        if target["type"] == "lines":
            return [f"line:{n}" for n in range(target["a"], target["b"] + 1)]
        if target["type"] == "keys":
            return target["keys"]
        if target["type"] == "row":
            if "n" in target:
                return [f"row#{n}" for n in range(target["n"], target.get("b", target["n"]) + 1)]
            cells = [fold_like_stage(cell_text(c)) for c in table_first_cells(item["body"])]
            return [f"row#{cells.index(fold_like_stage(target['text'])) + 1}"]
        return [target["key"]]

    def close_block(self, cut: bool = False) -> str:
        """Close the open block, and a block that put no board on the stage is remembered as refused."""
        opened, n = self.open, len(self.items)
        rest = self.close_into(cut)
        if opened is not None and len(self.items) == n:
            self.refuse(opened["title"] or opened["kind"])
        return rest

    def close_into(self, cut: bool = False) -> str:
        """Put an open diagram or table on the board, without a ``` fence the model may have wrapped it in.
        `cut`: the block was never closed with [[/show]], so only its block-shaped head is shown and
        the rest is returned, to be said after all. A block of an unknown kind is never shown."""
        if not self.open:
            return ""
        item, self.open = self.open, None
        kind, title = item["kind"], item["title"] or item["kind"]
        body, rest = item["body"], ""
        if cut:
            body, rest = block_head(kind, body)
            if kind in BOARD_KINDS:
                self.problem(f'missing [[/show]] after "{title}", closed it at the end of the {kind}')
        if kind not in BOARD_KINDS:
            gone = " ".join(body.split())
            if gone:
                self.problem(f'the body of the unknown board kind "{kind}" was left out and not said: '
                             f'"{gone[:60]}{"…" if len(gone) > 60 else ""}"')
            return rest
        body = body.strip()
        fence = re.match(r"\A```[\w+-]*[ \t]*\n", body)
        if fence:
            end = re.search(r"^[ \t]*```[ \t]*$", body[fence.end():], re.MULTILINE)
            if end:
                rest = body[fence.end() + end.end():].strip() + ("\n" + rest if rest else "")
                body = body[fence.end(): fence.end() + end.start()]
            else:
                body = body[fence.end():]
        body = re.sub(r"\n?```\Z", "", body)
        if "```" in body:
            self.problem(f'{kind} "{title}" holds a ``` fence inside it; write the {kind} without fences')
        item["body"] = body.strip()
        if not item["body"]:
            self.problem(f'empty {kind} "{title}" not shown')
            return rest
        if kind == "scene":
            try:
                item["visual"] = stage_model.scene_source(item["body"])
            except stage_model.SourceError as e:
                self.problem(f'scene "{title}" not shown: {e}')
                return rest
            for warning in stage_model.scene_warnings(item["body"]):
                self.problem(f'scene "{title}": {warning}')
            self.add(item)
            return rest
        if kind == "table":
            item["body"], notes = check_table(title, item["body"])
            for note in notes:
                self.problem(note)
            if not item["body"]:
                return rest
        if kind in (*VISUAL_KINDS, "diagram") and item["body"].startswith("{"):
            try:
                json.loads(item["body"])
            except ValueError as err:
                fixed, commas = strip_trailing_commas(item["body"])
                try:
                    json.loads(fixed)
                except ValueError:
                    self.problem(json_problem(kind, title, item["body"], err))
                    return rest
                at = ", ".join(f"line {ln} column {col}" for ln, col in commas[:3])
                self.problem(f'{kind} "{title}": a comma before a closing bracket was removed ({at}); write it without')
                item["body"] = fixed
        if kind in VISUAL_KINDS and not item["body"].startswith("{"):
            item["kind"] = kind = "diagram"
        elif kind == "diagram" and item["body"].startswith("{"):
            tool = spec_tool(item["body"])
            if tool:
                self.problem(f'"{title}" is a {tool} spec, so it was drawn as one; write [[show {tool} | ...]]')
                item["kind"] = kind = tool
        if kind == "diagram":
            if not self.from_mermaid(item, title):
                return rest
            kind = "flowchart"
        if kind in VISUAL_KINDS and "visual" not in item:
            try:
                item["visual"] = stage_model.visual_source(kind, item["body"])
            except stage_model.SourceError as e:
                other = spec_tool(item["body"])
                hint = f"; this looks like a {other} spec, write [[show {other} | ...]]" if other not in (None, kind) else ""
                self.problem(f'{kind} "{title}" not shown: {str(e).split(": ", 1)[-1]}{hint}')
                return rest
            if kind == "sequence":
                self.add_refs(item, title)
            if kind == "flowchart":
                self.check_roles(item, title)
        self.add(item)
        return rest

    def check_roles(self, item: dict, title: str) -> None:
        """A flowchart node whose `role` the drawing does not know is drawn as plain code: say so."""
        nodes = (item["visual"]["spec"].get("nodes") or [])
        unknown = sorted({str(n["role"]) for n in nodes if isinstance(n, dict) and n.get("role") is not None
                          and n["role"] not in FLOWCHART_ROLES}, key=str)
        if unknown:
            self.problem(f'flowchart "{title}": unknown role {", ".join(repr(r) for r in unknown)} on a node, drawn as '
                         f'plain code; the roles are {", ".join(sorted(FLOWCHART_ROLES))}')

    def from_mermaid(self, item: dict, title: str) -> bool:
        """A call draws no Mermaid: a graph or a state diagram becomes a flowchart, drawn as a map, in place in
        `item`; anything else is not shown, and False."""
        spec = stage_scene.mermaid_spec(item["body"])
        if spec is not None:
            try:
                visual = stage_model.visual_source("flowchart", json.dumps(spec))
            except stage_model.SourceError as e:
                self.problem(f'"{title}" not shown: {str(e).split(": ", 1)[-1]}')
                return False
            item.update(kind="flowchart", body=json.dumps(spec), visual=visual)
            return True
        self.problem(f'"{title}" not shown: a call draws no Mermaid; use a sequence, a flowchart or a table')
        return False

    def add_refs(self, item: dict, title: str) -> None:
        """A sequence's steps with a `ref` keep the lines round it, from the code folder, for their popups."""
        spec = item["visual"]["spec"]
        if not any(s.get("ref") for s in spec.get("steps") or []):
            return
        if not self.code_dir:
            self.problem(f'sequence "{title}": its refs show no code, talk was started without --code')
            return
        refs, problems = stage_model.step_refs(spec, self.code_dir)
        if refs:
            item["visual"]["refs"] = refs
        for p in problems:
            self.problem(f'sequence "{title}": {p}')

    def problem(self, text: str) -> None:
        self.problems.append(text)
        say(f"board: {text}")

    def text(self, chunk: str) -> bool:
        """Swallow text that belongs to an open diagram or table; True when swallowed."""
        if self.open is None:
            return False
        self.open["body"] += chunk
        return True

    def add_code(self, spec: str, title: str) -> None:
        m = re.match(r"(?P<path>.+?)(?::(?P<a>\d+)(?:\s*-\s*(?P<b>\d+))?)?"
                     r"(?:\s+highlight\s+(?P<ha>\d+)(?:\s*-\s*(?P<hb>\d+))?)?\s*$", spec)
        if not m:
            self.problem(f"code not shown, expected <path> or <path>:<first>-<last>: {spec}")
            return
        try:
            _, path, shown = stage_model.locate(self.code_dir, m["path"].strip())
        except stage_model.SourceError as err:
            self.problem(f"code not shown, {err}")
            return
        if not path.is_file():
            where = "" if Path(m["path"].strip()).expanduser().is_absolute() else " in the code folder"
            self.problem(f"code not shown, no such file{where}: {m['path'].strip()}")
            return
        # A bare path (or path:N) shows the file from its first line, up to the most a board holds.
        whole = not m["b"]
        a, b = (int(m["a"]), int(m["b"])) if m["b"] else (1, self.MAX_LINES)
        if a < 1 or b < a:
            self.problem(f"code not shown, bad line range {a}-{b} in {m['path'].strip()}")
            return
        raw = path.read_bytes()
        try:
            stage_model.check_binary(raw, m["path"].strip())
        except stage_model.SourceError as err:
            self.problem(f"code not shown, {err}")
            return
        all_lines = file_lines(raw.decode(errors="replace"))
        if a > len(all_lines):
            self.problem(f"code not shown, {m['path'].strip()} has only {len(all_lines)} lines")
            return
        title = title or path.name
        if whole:
            b = len(all_lines)  # the whole file, cut below only when it is more than a board holds
        if b > len(all_lines):
            b = len(all_lines)
            if not whole:
                self.problem(f"code cut at line {b}, the end of {m['path'].strip()}")
        if b - a + 1 > self.MAX_LINES:
            b = a + self.MAX_LINES - 1
            title += f" (first {self.MAX_LINES} lines)"
            self.problem(f"code cut to lines {a}-{b} of {m['path'].strip()}: at most {self.MAX_LINES} lines")
        lines = all_lines[a - 1 : b]
        try:
            stage_model.check_line_bytes(lines, m["path"].strip(), a)
        except stage_model.SourceError as err:
            self.problem(f"code not shown, {err}")
            return
        highlight = None
        if m["ha"]:
            ha, hb = int(m["ha"]), int(m["hb"] or m["ha"])
            ha, hb = min(ha, hb), max(ha, hb)
            if hb < a or ha > b:
                self.problem(f"highlight {ha}-{hb} is outside lines {a}-{b} shown of {m['path'].strip()}; not marked")
            else:
                highlight = [max(ha, a), min(hb, b)]
        self.add({"kind": "code", "title": title, "path": shown,
                  "start": a, "lines": lines, "highlight": highlight,
                  "lang": path.suffix.lstrip(".") or "text"})

    def add_change(self, spec: str, title: str) -> None:
        """[[show change: <path> [since <rev>] | title]]: what changed in a file, read from git."""
        try:
            src = stage_model.change_source(self.code_dir, spec)
        except stage_model.SourceError as err:
            self.problem(f"change not shown, {err}")
            return
        title = title or f"What changed in {Path(src['path']).name}"
        self.add({"kind": "change", "title": title, **src})

    def add_screen(self, spec: str, title: str) -> None:
        """[[show screen: <spotlight.json in the code folder> | title]]: a screen explained part by part. A sentence
        that says a part's title brings that part lit, and [[point: part 3]] or [[point: part "title"]] lights one."""
        try:
            if not spec.strip():
                raise stage_model.SourceError("expected a spotlight.json in the code folder")
            if not self.code_dir:
                raise stage_model.SourceError(f"talk was started without --code: {spec.strip()}")
            src = stage_model.parse_source("screen:" + spec.strip(), self.code_dir)
        except stage_model.SourceError as err:
            self.problem(f"screen not shown, {err}")
            return
        self.add({"kind": "screen", "title": title or src.get("title") or Path(spec.strip()).stem,
                  "visual": src, "ident": spec.strip()})

    def add_depth(self, spec: str, title: str) -> None:
        """[[show depth: <manifest.json in the code folder> | title]]: a depth document, read by zooming. It is not
        stepped by the sentences; only [[go: ID]] (or [[point: node ID]]) flies its camera."""
        try:
            if not spec.strip():
                raise stage_model.SourceError("expected a depth manifest .json in the code folder")
            if not self.code_dir:
                raise stage_model.SourceError(f"talk was started without --code: {spec.strip()}")
            src = stage_model.parse_source("depth:" + spec.strip(), self.code_dir)
        except stage_model.SourceError as err:
            self.problem(f"depth not shown, {err}")
            return
        self.add({"kind": "depth", "title": title or src.get("title") or Path(spec.strip()).stem,
                  "visual": src, "ident": spec.strip()})

    def add_world(self, spec: str, title: str) -> None:
        """[[show world: <world.json in the code folder> | title]]: one world for the call, which the voice moves through
        with go, morph, open, click, scroll, note, grow, fly, time, compare and turn. It is never stepped by the sentences."""
        try:
            if not spec.strip():
                raise stage_model.SourceError("expected a world .json in the code folder")
            if not self.code_dir:
                raise stage_model.SourceError(f"talk was started without --code: {spec.strip()}")
            src = stage_model.parse_source("world:" + spec.strip(), self.code_dir)
        except stage_model.SourceError as err:
            self.problem(f"world not shown, {err}")
            return
        self.add({"kind": "world", "title": title or src.get("title") or Path(spec.strip()).stem,
                  "visual": src, "ident": spec.strip()})

    # --- a world board: its keys, and the tags that move it -------------------------------------------------------

    @staticmethod
    def world_entities(item: dict) -> list[dict]:
        """A world's entities: those of its file, then those grown in this call."""
        rows = item["visual"].get("entities") or []
        have = {e["id"] for e in rows}
        return [*rows, *(g for g in item.get("grown") or [] if g["id"] not in have)]

    @staticmethod
    def world_key(item: dict, raw: str) -> str | None:
        """The key a world tag names, as the page knows it, or None. An entity by its id or its name; a part inside an
        entity's media by `id#part` (a page's data-part, an image's region, a table's `row:N`, a code entity's lines
        `A-B`) or `id/node` (a Zoomable's node, by its id or its title); a part a page's own script makes (`step:6`)
        by the pattern its file holds (`step:*`)."""
        want = raw.strip()
        if not want:
            return None
        rows = Board.world_entities(item)
        if want in {e["id"] for e in rows}:
            return want
        parts = item["visual"].get("parts") or []
        if want in {p["key"] for p in parts}:
            return want
        folded = fold(want)
        hit = next((e["id"] for e in rows if fold(e.get("name") or "") == folded), None)
        if hit is not None:
            return hit
        if "/" in want:
            head, tail = want.split("/", 1)
            hit = next((p["key"] for p in parts if p["key"].startswith(head + "/") and fold(p.get("name") or "") == fold(tail)), None)
            if hit is not None:
                return hit
        for pat in item["visual"].get("patterns") or []:
            if pat["key"].endswith("#A-B"):  # a code entity's lines, inside the lines it holds
                lines = re.fullmatch(re.escape(pat["key"][:-3]) + r"(\d+)(?:\s*-\s*(\d+))?", want)
                span = pat.get("lines") or [1, 10 ** 9]
                if lines and span[0] <= int(lines[1]) <= int(lines[2] or lines[1]) <= span[1]:
                    return Board.made_key(item, want)
            elif re.fullmatch(re.escape(pat["key"]).replace(r"\*", r"[^\s#/]+"), want):
                return Board.made_key(item, want)
        return None

    @staticmethod
    def made_key(item: dict, key: str) -> str:
        """A key a pattern matched (`catalog#step:6`, `code#40-58`) is kept with its board, so its scene can light it."""
        made = item.setdefault("made", [])
        if key not in made:
            made.append(key)
        return key

    def world_miss(self, item: dict, raw: str, verb: str) -> None:
        """The board: line for a key the world does not hold: the three nearest keys it does."""
        have = [e["id"] for e in Board.world_entities(item)] + [p["key"] for p in item["visual"].get("parts") or []] \
            + [p["key"] for p in item["visual"].get("patterns") or []]
        near = difflib.get_close_matches(raw.strip(), have, n=3, cutoff=0.0)
        self.problem(f'{verb} not shown: no "{raw.strip()}" in "{item.get("title") or "world"}"; nearest: {", ".join(near)}')

    def world_board(self, title: str, verb: str) -> dict | None:
        """The world a world tag moves: the one titled so, else the latest world of the call."""
        boards = [i for i in self.items if i["kind"] == "world"]
        if title:
            item = self.find(title)
            if item is not None and item["kind"] == "world":
                return item
            self.problem(f'{verb} not shown: no world board titled "{title}" in this call' if not boards else
                         f'{verb} not shown: "{title}" is not a world board; the world boards are '
                         + ", ".join(f'"{b.get("title")}"' for b in boards))
            return None
        if not boards:
            self.problem(f"{verb} not shown: no world board has been shown yet; "
                         "show one first with [[show world: world.json | title]]")
            return None
        return boards[-1]

    def is_world_note(self, marker: str) -> bool:
        """A `[[note: KEY | text]]` or `[[note: clear]]` once a world is on the stage: a note pinned in the world.
        Any other note, or any note before a world, is the conversation's note, as before."""
        if not any(i["kind"] == "world" for i in self.items):
            return False
        body = marker.split(":", 1)[1].strip() if ":" in marker else ""
        if body.lower() == "clear":
            return True
        head = body.split("|", 1)
        return len(head) == 2 and bool(WORLD_KEY.fullmatch(head[0].strip()))

    def world_go(self, title: str, ids_text: str, say: str) -> bool:
        """[[go: KEY]] (or [[point: node KEY]]) when it means a world: the latest world or depth board that holds the
        first key, a world wins only when it is that board. `out` and `all` fly the world's camera back. False when the
        tag is not about a world, so the depth board and the diagrams read it as before."""
        boards = [i for i in self.items if i["kind"] in ("depth", "world")]
        words = [w.strip() for w in ids_text.split(",") if w.strip()]
        first = words[0] if words else ""
        if title:
            item = self.find(title)
            if item is None or item["kind"] != "world":
                return False
        else:
            if not boards:
                return False

            def holds(i: dict) -> bool:
                if i["kind"] == "world":
                    return first.lower() in ("out", "all") or self.world_key(i, first) is not None
                return first.lower() == "all" or first in {r["id"] for r in i["visual"]["nodes"]}

            item = next((b for b in reversed(boards) if holds(b)), None)
            if item is None:
                others = [i for i in self.items if i["kind"] in ("diagram", "flowchart", "graph")]
                if boards[-1]["kind"] != "world" or (say == "point" and others):
                    return False
                item = boards[-1]
            elif item["kind"] != "world":
                return False
        if len(words) == 1 and first.lower() in ("out", "all"):
            self.world_cue(item, "go", {"keys": [first.lower()]}, [])
            return True
        keys: list[str] = []
        for w in words:
            k = self.world_key(item, w)
            if k is None:
                self.world_miss(item, w, say)
                return True
            if k not in keys:
                keys.append(k)
        if not keys:
            self.problem(f'{say} not shown: name a part of "{item.get("title") or "world"}": [[go: KEY]]')
            return True
        self.cues.append({"kind": "frame", "view": item["view"],
                          "verb": stage_scene.Verb("focus", keys=["node:" + k for k in keys])})
        return True

    def world_cue(self, item: dict, verb: str, args: dict, focus: list[str]) -> None:
        """One frame cue that moves the world: `att.cues` holds the verb and its args, the focus the parts it names."""
        self.cues.append({"kind": "frame", "view": item["view"], "verb": stage_scene.Verb(
            "focus", keys=["node:" + k for k in focus], att={"cues": [{"verb": verb, "args": args}]})})

    def world(self, w: dict) -> None:
        """[[morph]], [[open]], [[click]], [[scroll]], [[note]], [[grow]], [[fly]], [[time]], [[compare]] and [[turn]]:
        each is checked against the world's keys and makes one frame cue (`world_cue`); a key the world lacks refuses
        the tag with the nearest keys, and nothing moves."""
        verb, parts = w["verb"], [p for p in w["parts"]]
        if self.refused_for(w["title"], verb):
            return
        item = self.world_board(w["title"], verb)
        if item is None:
            return
        name, need = item.get("title") or "world", WORLD_NEED[verb]
        first = parts[0] if parts else ""
        if not first:
            self.problem(f"{verb} not shown: write it as {need}")
            return
        media = {e["id"]: e.get("media") for e in Board.world_entities(item)}

        def key(raw: str, entity: bool = False, page: bool = False) -> str | None:
            k = self.world_key(item, raw)
            if k is None:
                self.world_miss(item, raw, verb)
                return None
            if entity and k not in media:
                self.problem(f'{verb} not shown: "{k}" is a part, and {verb} takes an entity: {need}')
                return None
            if page and media.get(re.split(r"[#/]", k, 1)[0]) != "page":
                self.problem(f'{verb} not shown: "{k}" is not {"a part of " if not entity else ""}a live page; {need}')
                return None
            return k

        args: dict = {}
        focus: list[str] = []
        if verb == "morph":
            words = first.split()
            form = words[0].lower()
            if form not in stage_model.WORLD_FORMS:
                self.problem(f'morph not shown: no form "{words[0]}"; the forms are table, flow, hub ID, stack, timeline and zoom')
                return
            args = {"form": form}
            if form == "hub":
                if len(words) < 2:
                    self.problem("morph not shown: a hub needs the entity at its centre: [[morph: hub ID]]")
                    return
                centre = key(" ".join(words[1:]), entity=True)
                if centre is None:
                    return
                args["center"] = centre
            elif len(words) > 1:
                self.problem(f'morph: only a hub takes an entity; "{" ".join(words[1:])}" was left out')
        elif verb in ("open", "turn"):
            words = first.split(None, 1)
            eid = key(words[0], entity=True, page=True)
            if eid is None:
                return
            route = words[1].strip().lstrip("#") if len(words) > 1 else ""
            if route and not route.startswith("/"):
                self.problem(f'{verb} not shown: a route starts with a slash, as /uc/UC-05; "{words[1].strip()}" does not')
                return
            if verb == "turn" and not route:
                self.problem(f"turn not shown: it needs the route of the face to show: {need}")
                return
            args, focus = {"id": eid, **({"route": route} if route else {})}, [eid]
        elif verb in ("click", "scroll"):
            k = key(first, page=True)
            if k is None:
                return
            if "#" not in k:
                self.problem(f'{verb} not shown: "{k}" is a whole page; name a part of it: {need}')
                return
            args, focus = {"key": k}, [k]
        elif verb == "note":
            if first.lower() == "clear" and len(parts) == 1:
                args = {"clear": True}
            else:
                text = " ".join(p for p in parts[1:] if p)
                if not text:
                    self.problem(f"note not shown: it needs its words: {need}")
                    return
                k = key(first)
                if k is None:
                    return
                args = {"key": k, "text": text}
        elif verb == "grow":
            gid = first
            if not re.fullmatch(r"[\w.:-]+", gid):
                self.problem(f'grow not shown: "{gid}" cannot be an id (letters, digits, ".", ":" or "-"): {need}')
                return
            waiting = next((e for e in item["visual"].get("entities") or [] if e["id"] == gid and e.get("hidden")), None)
            if waiting is not None and gid in {g["id"] for g in item.get("grown") or []}:
                waiting = None  # grown once already in this call
            if waiting is None and (gid in media or self.world_key(item, gid) == gid):
                self.problem(f'grow not shown: "{gid}" is already in "{name}"; use [[go: {gid}]] or [[spot: {gid}]]')
                return
            gname = parts[1] if len(parts) > 1 and parts[1] else (waiting or {}).get("name", "")
            if not gname:
                self.problem(f"grow not shown: it needs the new entity's name: {need}")
                return
            rest, source = [p for p in parts[2:] if p], None
            if rest and re.match(r"from\s", rest[0], re.IGNORECASE):
                source = key(rest[0][5:], entity=True)
                if source is None:
                    return
                rest = rest[1:]
            args = {"id": gid, "name": gname, **({"from": source} if source else {}), **({"label": rest[0]} if rest else {})}
            item.setdefault("grown", []).append({"id": gid, "name": gname, "parent": None})
            focus = [gid]
        elif verb == "fly":
            k = key(first)
            if k is None:
                return
            args, focus = {"key": k}, [k]
        elif verb == "time":
            times = item["visual"].get("times") or []
            if not times:
                self.problem(f'time not shown: "{name}" has no time axis; give its world file "times"')
                return
            label = next((t for t in times if fold(t) == fold(first)), None)
            if label is None:
                near = difflib.get_close_matches(first, times, n=3, cutoff=0.0)
                self.problem(f'time not shown: no moment "{first}" in "{name}"; nearest: {", ".join(near)}')
                return
            args = {"label": label}
        elif verb == "compare":
            sides = [re.sub(r"\s+(?:before|after)\Z", "", p, flags=re.IGNORECASE) for p in parts if p]
            if len(sides) != 2:
                self.problem(f"compare not shown: it takes two keys, the before and the after: {need}")
                return
            keys = [key(p) for p in sides]
            if None in keys:
                return
            args, focus = {"keys": keys}, keys
        self.world_cue(item, verb, args, focus)

    def add_page(self, spec: str, title: str) -> None:
        """[[show page: <file in the code folder, address or session:kind/slug> | title]]: a page as a board of
        the answer, fronted when the voice reaches the tag like any other board."""
        try:
            if not spec.strip():
                raise stage_model.SourceError("expected a file in the code folder, an address or session:<kind>/<slug>")
            is_file = not spec.strip().startswith(("http://", "https://", "session:"))
            if is_file and not self.code_dir:
                raise stage_model.SourceError(f"talk was started without --code: {spec.strip()}")
            src = stage_model.parse_source(spec, self.code_dir or Path("."))
            if src["type"] not in stage_mod.PAGE_TYPES:
                raise stage_model.SourceError(f"{spec.strip()} is not a page; use [[show code: ...]] or [[show change: ...]]")
            if src["type"] == "file" and not (self.code_dir / src["path"]).is_file():
                raise stage_model.SourceError(f"no such file in the code folder: {src['path']}")
        except stage_model.SourceError as err:
            self.problem(f"page not shown, {err}")
            return
        default = src.get("url") or src.get("slug") or Path(src.get("path") or "page").name
        self.add({"kind": "page", "title": title or default, "source": src, "ident": spec.strip()})

    def add(self, item: dict) -> None:
        cue = item.pop("cue", None)
        ident = item.pop("ident", item.get("path", ""))
        item["id"] = len(self.items)
        item["view"] = self.log.view_name(item.get("title") or "", item["kind"], ident)
        # A board shown again just as it was keeps the scenes the answers before said it with; one that
        # changed starts over, since their frames name parts of the old drawing.
        before = self.item_for(item["view"])
        if before and before.get("scenes") and stage_view(before)[1] == stage_view(item)[1]:
            item["scenes"] = dict(before["scenes"])
        if cue is not None:
            cue["view"] = item["view"]
        self.items.append(item)
        self.refused.pop(fold(item.get("title") or ""), None)
        self.last_refused = None
        self.log.board_item(item)
        if self.on_add:
            self.on_add(item)


# ---------------------------------------------------------------------------
# The call: what was said, what is on the stage, and the audio of every answer
# ---------------------------------------------------------------------------


def _quiet(fn, *args, **kw) -> None:
    try:
        fn(*args, **kw)
    except Exception:  # noqa: BLE001 - a touch is best effort
        pass


def show_reviving(cwd: str, name: str, source: dict, **kw) -> dict:
    """stage.show, and when webcompanion finished the call's stage (its idle expiry), unfinish it and
    show once more: the call outlives the daemon's twelve idle hours."""
    try:
        return stage_mod.show(cwd, name, source, **kw)
    except stage_mod.wc.SlugMismatch as err:
        sid = kw.get("slug")
        if "was ended" not in str(err) or not sid or not stage_mod.wc.SID_RE.match(str(sid)):
            raise
        stage_mod.wc.request("POST", f"/s/{urllib.parse.quote(sid, safe='')}/api/unfinish"
                             + stage_mod.wc._kind_qs(stage_mod.KIND))
        say(f"talk: the stage {sid} had been finished by the daemon; reopened it")
        return stage_mod.show(cwd, name, source, **kw)


class Call:
    """Everything one call holds. The page reads it through /api/state; the session through the turns."""

    def __init__(self, args, topic: str, out_dir: Path, fresh: bool = True, voice: str | None = None):
        self.args = args
        self.topic = topic
        self.out_dir = out_dir
        self.audio_dir = out_dir / "audio"
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.live_held: dict | None = None   # a live thought left hanging, waiting for its end
        self.said_lines: dict[int, dict] = {}  # entry id -> its line in the turn queue, to take it back
        self.turn_of: dict[int, str] = {}  # entry id -> the turn id its line was offered in (TurnQueue.resolve follows merges)
        self.talker_backlog: list[dict] = []  # turns the talker answered alone, sent with the next turn
        self.talker_held: set[int] = set()  # you entries the talker answered alone or still decides on: never an addition
        self.growing: dict[str, GrowingAudio] = {}  # audio file name -> its audio while the engine still makes it
        self.acks_making: set[str] = set()  # voices whose acknowledgements are being made now
        self.ack_pool = None  # a server gives the acknowledgements a lane of their own, behind every answer
        self.listeners: dict[str, dict] = {}  # recording id -> {rec, pieces, at, broken}: speech to text while the user speaks
        self.leads: dict[str, int] = {}  # turn id -> the entry of its first sentence (reply --first), said before the rest
        self.transcript = out_dir / "transcript.md"
        if fresh:
            self.transcript.write_text(f"# {topic}\n\n_talk · {dt.datetime.now():%Y-%m-%d %H:%M} · "
                                       f"{speech.name()} voice {args.voice or speech.default_voice()}_\n\n")
        self.entries: list[dict] = []
        self.version = 0
        self.turns = TurnQueue()
        self.turn_count = 0
        self.board = Board(args.code, self, on_add=self.show_on_stage)
        self.voice = voice or args.voice or speech.default_voice()  # resolved to the engine's own name by open_call()
        self.activity: list[dict] = []
        self.owner_session = ""  # the session whose doorbell collects turns: only its tool calls are shown
        self.ended: str | None = None
        self.ended_at = 0.0
        self.closed = asyncio.Event()
        self.started = time.time()
        self.last_seen = 0.0  # the page's last poll
        self.page_gone_told = False  # the note's events say the page went quiet; the next poll says it is back
        self.page_got = -1  # the last entry a page's poll was given, for the note's events
        self.last_turn = time.time()  # the last entry of any kind: the idle clock
        self.last_doorbell = time.time()  # a doorbell's last poll: its session is still listening
        self.stage_cwd: str | None = None  # set by open_call(); None in tests means "no stage"
        self.stage_slug: str | None = None  # this call's own stage, set by open_call()
        self.stage_sid: str | None = None
        self.stage_touched = 0.0  # when the call's poll last touched its stage
        # board title -> stage view name, for this call; the Key points view's name is taken from the start
        self.view_names: dict[str, str] = {"\0keys": KEY_VIEW}
        self.keys: list[dict] = []  # every [[key: ...]] of the call, in order: {answer, text}
        self.answer_no = 0  # the number the reply being split will get
        self.repairing = False  # the reply being split mends an answer already given (see answer_boards)
        self.reply_cues: list[dict] = []  # the cues of the reply just split: {at, view, kind, n?, index?, stop?}
        self.picks: list[dict] = []  # guesses picked since the last turn, which goes with the next one
        self.reply_shows = 0  # boards of the reply being split put on the stage so far: only the first fronts
        self.reply_items: list[dict] = []
        self.stage_pending: list = []
        # Speech calls and stage shows block: they run off the loop. Stage shows one at a time,
        # since each reads the stage's layout and writes it back.
        # Speech runs one job at a time; queueing here keeps a transcription behind one answer, not four.
        self.speech_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="speech")
        self.listen_pool = self.speech_pool  # a server swaps both for lanes of its shared queue
        self.id = ""  # the call id in the page's link, set by the server that holds the call
        self.token = ""  # the key the page and the session send with every request
        self.stage_url: str | None = None
        self.heard_upto = -1  # the last answer played on the page: later ones are new to the user
        self.stage_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="stage")
        self.reply_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="reply")
        self.saved_key = None
        self.replying: set[str] = set()     # turns whose reply is being shown now: the same reply sent twice is shown once
        self._add_lock = threading.RLock()  # entries are added from the loop and from the reply thread
        self.answer_lock = asyncio.Lock()   # one reply is split and shown at a time
        # The page that plays this call's answers (/api/player claims it, /api/state?page=<id> keeps it); see claim_player.
        self.player: str | None = None
        self.player_at = 0.0
        self.live_revive: dict | None = None  # a hanging thought carried over from the last server
        # The note this call is: a folder kept after the call ends (talk_notes.py). None for a call that leaves none.
        self.note_dir: Path | None = None
        self.kind = "talked"        # how far the note got: dictated (words only), refined (a prompt made), talked (a conversation)
        self.field = ""             # the words in the page's message field, not sent: kept so a reload or a restart never loses them
        self.prompt: str | None = None  # the refined prompt, once there is one (prompt.txt)
        self.session_id: str | None = None  # the Claude session that answers this note, once one does
        self.account: str | None = None     # the account folder that session runs on
        self.account_name = ""              # its name (sandy), picked on the Start page: the header says it next to the machine
        self.account_card: dict | None = None  # the account is full and a turn is held: what the page offers (talk_accounts.card); nothing moves until the person presses a button
        self.self_answered = False  # no session owns this note: Talk runs Claude for each turn (talk_answerer.py)
        self.refining = False       # a Refine is under way: its runs may only read, until the prompt is delivered
        self.work_dir: Path | None = None  # the folder Claude runs in; None until a run names it
        self.pending_ask: dict | None = None  # the [[ask]] card of the reply being split
        self.not_picked: str | None = None  # why Claude gave no answer to the last turn (shown with "Not picked up")
        self.persona: str | None = None     # the persona that answers this note (talk_personas.py), for the note's whole life
        self.persona_name = ""              # its name as its card gave it, kept so a past note says who answered
        self.asker = ""                     # who talks in this note, as a persona is told: the proxy's proven login, else this machine's user
        self.wake = lambda: None    # a server sets it: a turn was offered
        # Hands-free: "only_me" (the page's microphone) or "meeting" (the Mac's ears, talk_ears.py); see start_meeting.
        self.handsfree: dict = {"on": False, "mode": "only_me", "since": None}
        self.meeting: "talk_meeting.Meeting | None" = None
        self.ears = None                 # the talk_ears.Ears this call holds; one call at a time may hold the ears
        self.meeting_keeper = None
        self.meeting_task: asyncio.Task | None = None
        self.meeting_runner = None       # a test's stand-in for the lean Claude of the notes keeper and the settled check
        self.frontdesk_runner = None     # the same for the front desk
        self.held: list[dict] = []       # what the front desk held back: {id, at, text}, the last HELD_KEEP
        self.held_seq = 0
        # The listening log (talk_heard.py): a row for every sound the ears or the microphone gave, in the note's folder.
        self.heard = talk_heard.HeardLog(lambda: self.note_dir or self.out_dir, on_change=self.changed)
        self.levels: collections.deque = collections.deque(maxlen=LEVELS_KEPT)  # (when, computer rms, microphone rms)
        self.separator = None            # Azure's speaker separation, a side stream of the ears' sound (start_meeting)
        self.pcm_start: float | None = None  # epoch seconds of the first byte the ears gave: the separator's times count from it
        # What each open page of this call can show: page id -> (a stage fits, when it last said so). The call has a stage in
        # front of the user while one page that is open can show it (stage_now); with every report gone it keeps its last answer.
        self.page_stage: dict[str, tuple[bool, float]] = {}
        self.stage_last = STAGE_AVAILABLE
        self.stage_told = STAGE_AVAILABLE     # what the session was last told, so a change is said once
        self.answerer_told = STAGE_AVAILABLE  # the same for the Claude that Talk runs for this note

    # -- carried over to the next server ------------------------------------

    def snapshot(self) -> dict:
        """What a server on this port needs to carry the call on after this process has gone."""
        return {"format": talk_files.CALL_FORMAT, "call": self.id, "token": self.token, "pid": os.getpid(),
                "topic": self.topic, "out": str(self.out_dir),
                "args": {"code": str(self.args.code) if self.args.code else None, "voice": self.args.voice,
                         "language": self.args.language, "idle_minutes": self.args.idle_minutes},
                "voice": self.voice, "entries": list(self.entries), "version": self.version,
                "turn_count": self.turn_count, "turns": self.turns.snapshot(), "owner_session": self.owner_session,
                "started": self.started, "last_seen": self.last_seen, "last_turn": self.last_turn,
                "stage": {"cwd": self.stage_cwd, "slug": self.stage_slug, "sid": self.stage_sid, "url": self.stage_url},
                "view_names": [[list(k) if isinstance(k, tuple) else k, v] for k, v in list(self.view_names.items())],
                "keys": list(self.keys), "board": list(self.board.items), "heard_upto": self.heard_upto,
                "picks": list(self.picks), "said_lines": [[k, v] for k, v in self.said_lines.items()],
                "turn_of": [[k, v] for k, v in self.turn_of.items()],
                "talker_held": sorted(self.talker_held), "leads": [[k, v] for k, v in self.leads.items()],
                "live_held": ({"text": self.live_held["text"], "interrupted": self.live_held["interrupted"]}
                              if self.live_held else None),
                "ended": self.ended, "ended_at": self.ended_at,
                "note": {"dir": str(self.note_dir) if self.note_dir else None, "kind": self.kind, "field": self.field,
                         "prompt": self.prompt, "session": self.session_id, "account": self.account,
                         "account_name": self.account_name, "account_card": self.account_card,
                         "self_answered": self.self_answered, "refining": self.refining,
                         "work_dir": str(self.work_dir) if self.work_dir else None,
                         "persona": self.persona, "persona_name": self.persona_name, "asker": self.asker}}

    @classmethod
    def restore(cls, state: dict) -> "Call":
        """The call a snapshot describes, on this server, with its record and transcript as they were."""
        if state.get("format") != talk_files.CALL_FORMAT:
            raise ValueError(f"state format {state.get('format')!r}")
        given = state["args"]
        args = argparse.Namespace(code=Path(given["code"]) if given.get("code") else None, voice=given.get("voice"),
                                  language=given.get("language") or "auto",
                                  idle_minutes=int(given.get("idle_minutes") or 60))
        # Its own voice is given: with none, the engine would be asked for its default, and an engine with no key this minute
        # would stop the whole server from starting.
        call = cls(args, state["topic"], Path(state["out"]), fresh=False, voice=state.get("voice"))
        call.id, call.token = state["call"], state["token"]
        call.entries = list(state["entries"])
        call.version = int(state.get("version") or 0) + 1
        call.turn_count = int(state.get("turn_count") or 0)
        call.turns.restore(state.get("turns") or {})
        call.owner_session = state.get("owner_session") or ""
        call.started = float(state.get("started") or call.started)
        call.last_seen = float(state.get("last_seen") or 0.0)
        call.last_turn = float(state.get("last_turn") or call.last_turn)
        stage = state.get("stage") or {}
        call.stage_cwd, call.stage_slug, call.stage_sid = stage.get("cwd"), stage.get("slug"), stage.get("sid")
        call.stage_url = stage.get("url")
        call.view_names = {tuple(k) if isinstance(k, list) else k: v for k, v in state.get("view_names") or []}
        call.view_names.setdefault("\0keys", KEY_VIEW)
        call.keys = list(state.get("keys") or [])
        call.board.items = list(state.get("board") or [])
        call.heard_upto = int(state.get("heard_upto", -1))
        call.picks = list(state.get("picks") or [])
        call.said_lines = {int(k): v for k, v in state.get("said_lines") or []}
        call.turn_of = {int(k): str(v) for k, v in state.get("turn_of") or []}
        call.talker_held = {int(k) for k in state.get("talker_held") or []}
        call.leads = {str(k): int(v) for k, v in state.get("leads") or []}
        call.live_revive = state.get("live_held") or None
        note = state.get("note") or {}
        call.note_dir = Path(note["dir"]) if note.get("dir") else None
        call.kind = note.get("kind") if note.get("kind") in talk_notes.KINDS else "talked"
        call.field, call.prompt = str(note.get("field") or ""), note.get("prompt")
        call.session_id, call.account = note.get("session"), note.get("account")
        call.account_name = str(note.get("account_name") or "")
        call.account_card = note["account_card"] if isinstance(note.get("account_card"), dict) else None
        call.self_answered, call.refining = bool(note.get("self_answered")), bool(note.get("refining"))
        call.work_dir = Path(note["work_dir"]) if note.get("work_dir") else None
        call.persona = str(note["persona"]) if note.get("persona") else None
        call.persona_name, call.asker = str(note.get("persona_name") or ""), str(note.get("asker") or "")
        if state.get("ended"):
            call.ended, call.ended_at = str(state["ended"]), float(state.get("ended_at") or time.time())
            call.turns.ended = call.turns.ended or {"reason": call.ended, "transcript": str(call.transcript)}
        return call

    def reoffer_open(self) -> None:
        """A server that stopped while Claude was answering a turn of a self-answered note: the run went with it, so the
        turn is offered again under its own id and the next server runs it again (the session is a file and resumes)."""
        turns = self.turns
        turns.stale_ids.clear()  # a run whose question was replaced or taken back has no one left to answer for it
        turns.cancelled_ids.clear()
        turns.notices.clear()
        ids = set(turns.open_ids) | set(turns.folded_ids)
        if not ids:
            return
        lines = [self.said_lines[e] for e, t in sorted(self.turn_of.items()) if turns.resolve(t) in ids and e in self.said_lines]
        # The turn being worked on keeps its id (its run is found by it), and what was said meanwhile stays after it.
        first = max(turns.open_ids or turns.folded_ids, key=lambda t: int(re.sub(r"\D", "", t) or 0))
        turns.open_ids.clear()
        turns.folded_ids.clear()
        for other in ids - {first}:
            turns.alias[other] = first
        if lines:
            turns.put_back({"type": "turn", "id": first, "said": lines})

    def unspoken(self) -> list[dict]:
        """Answers whose audio a previous server was still making when it went."""
        return [e for e in self.entries if e["who"] == "claude" and e.get("speech") in ("pending", "making", "streaming")]

    # -- the record ---------------------------------------------------------

    def add(self, who: str, text: str, **extra) -> dict:
        """The entry is listed only after the transcript took it, so a failed write leaves nothing
        half-added (an answer pending forever)."""
        text = clean_text(text)
        answerer = self.persona_name or "Claude"   # a persona's note names it in the transcript
        label = {"you": "You", "claude": answerer, "status": f"{answerer}, working", "note": "Note",
                 "board": "On the stage", "system": "Call"}[who]
        with self._add_lock:
            entry = {"id": len(self.entries), "who": who, "text": text, "at": time.time(), **extra}
            self.record(label, text)
            self.entries.append(entry)
            self.last_turn = entry["at"]
            self.changed()
        note_event(self, "entry", who=who, entry=entry["id"], words=len(text.split()),
                   text=text if who in ("status", "system") else None)
        return entry

    def record(self, label: str, text: str) -> None:
        with self._add_lock:
            self.transcript.parent.mkdir(parents=True, exist_ok=True)  # removed by hand while the call is open: it goes on
            with self.transcript.open("a") as f:
                f.write(f"**{label}:** {text}\n\n")

    def changed(self) -> None:
        self.version += 1

    def board_item(self, item: dict) -> None:
        """Board's hook: every item it adds is listed in the conversation, with its view and answer."""
        item["answer"] = self.answer_no
        self.add("board", item.get("title") or item["kind"], view=item["view"], kind=item["kind"],
                 answer=item["answer"], search=board_text(item), **({"repair": True} if self.repairing else {}))

    def view_name(self, title: str, kind: str, ident: str = "") -> str:
        """The stage view for a board: the same title (compared as fold() compares it, the way a point
        finds its board), kind and `ident` (a code board's path) always get the same view in this call,
        and two boards that differ in any of them never share one. An untitled board always gets a view
        of its own."""
        key = (kind, fold(title), ident) if title.strip() else f"\0{kind}{len(self.view_names)}"
        if key not in self.view_names:
            if not title.strip():
                name = f"{kind}-{hashlib.sha1(key.encode()).hexdigest()[:6]}"
            else:
                name = view_slug(title, kind)
                n = 0
                while name in self.view_names.values():
                    name = view_slug(title, kind, taken=True, salt=f"\0{kind}\0{ident}\0{n or ''}")
                    n += 1
            self.view_names[key] = name
        return self.view_names[key]

    # -- turns --------------------------------------------------------------

    def offer(self, text: str, typed: bool, interrupted: dict | None = None, live: bool = False,
              answering: str | None = None, replaces: int | None = None, refine: bool = False,
              meeting: dict | None = None) -> dict:
        """What the user said becomes a turn. `answering`: the [[say back]] question it answers. The
        guesses picked since the last turn go with it (`picks`), so Claude knows what they guessed.
        `replaces`: the entry of a question still in flight that this is a correction of (see `replace`): the
        question is set aside, and the session is told to answer this one alone."""
        self.turn_count += 1
        extra = {"interrupted": interrupted} if interrupted else {}
        if answering:
            extra["answering"] = answering
        if meeting:  # heard by the Mac's ears in a meeting: the answer is held for a gap and is told the meeting
            extra["meeting"] = True
            extra["asked_at"] = meeting.get("asked_at")
        replaced = self.replace(replaces) if replaces is not None else None
        if replaced:
            extra["replaces"] = replaces
        entry = self.add("you", text, typed=typed, **extra)
        said = {"who": "you", "text": text, **{k: v for k, v in extra.items() if k != "replaces"}}
        if refine:
            said["refine"] = True
            self.refining = True
        if replaced and replaced["turn"]:
            said["replaces"] = replaced["turn"]  # the session had it: it is told which turn to drop
        if self.picks:
            said["picks"], self.picks = self.picks, []
        if self.turns.working:  # said while Claude works on the last turn: an addition to it, not a new question
            said["while_working"] = True
        self.said_lines[entry["id"]] = said
        self.turn_of[entry["id"]] = f"t{self.turn_count}"
        if talker.enabled():
            # The talker answers first, in seconds; the turn reaches the session only when the talker hands it on.
            # Until then the line is held: it does not set aside the session's reply to an earlier turn (added_to_since).
            self.talker_held.add(entry["id"])
            entry["talker_held"] = True  # the page reads it too: a held line is no reason to skip an answer that comes after it
            background(self.talk_first(f"t{self.turn_count}", said, entry["id"]))
            return entry
        self.turns.offer(f"t{self.turn_count}", [said])
        self.wake()
        return entry

    async def talk_first(self, turn_id: str, said: dict, entry_id: int | None = None) -> None:
        """The talker's quick answer, spoken at once. The turn goes on to the session (the worker) when the talker
        says it needs it, with the talker's words beside it, or when the talker failed. A turn the talker answered
        alone reaches the session with its next turn, so the session still knows everything that was said. Only a
        line handed on is an addition to a turn the session works on: one the talker answered alone stays in
        `talker_held`, so the session's reply to the earlier turn is still said, after the talker's line."""
        words, needs = await talker.ask(self.entries, self.topic)
        if words and not self.ended:
            entry = await self.answer(words)
            if entry:
                entry["talker"] = True
                self.changed()
        lines = self.talker_backlog + [said]
        if words:
            lines.append({"who": "talker", "text": words, "handed_on": needs})
        if not needs:
            self.talker_backlog = lines
            return
        self.talker_backlog = []
        self.talker_held.discard(entry_id)
        if entry_id is not None and (held := self.you_entry(entry_id)):
            held.pop("talker_held", None)
            self.changed()
        self.turns.offer(turn_id, lines)
        self.wake()

    def pick(self, answer: int, question: str, picked: str, right: str | None) -> dict:
        """A choice picked on a [[guess]] stop. The answer plays on, so it is no turn: it goes to Claude with
        the next one. Kept in the transcript as well."""
        got = {"answer": answer, "question": question, "picked": picked}
        if right is not None:
            got["right"] = right
        self.picks.append(got)
        self.record("Picked", f"{question} {picked}" + ("" if right is None else " (right)" if picked == right else f" (right: {right})"))
        return got

    def withdraw(self, entry_id) -> bool:
        """Take back what the user said, while no doorbell has collected it."""
        said = self.said_lines.get(entry_id)
        if said is None or not self.turns.withdraw(said):
            return False
        for entry in self.entries:
            if entry["id"] == entry_id:
                entry["withdrawn"] = True
        self.refine_still()
        self.changed()
        return True

    def refine_still(self) -> None:
        """A Refine taken back or replaced is over: without this every later turn of the note would still run as one, with
        tools that may only read."""
        taken = {i for i, line in self.said_lines.items() if line.get("refine") and (e := self.you_entry(i))
                 and (e.get("withdrawn") or e.get("cancelled") or e.get("superseded"))}
        refines = [i for i, line in self.said_lines.items() if line.get("refine")]
        if refines and refines[-1] in taken:
            self.refining = False

    def withdraw_last(self) -> bool:
        """"Never mind": a thought still hanging, else the last thing said if Claude does not have it yet."""
        if self.live_held:
            self.live_held["timer"].cancel()
            self.live_held = None
            return True
        last = next((e for e in reversed(self.entries) if e["who"] == "you" and not e.get("withdrawn")), None)
        return last is not None and self.withdraw(last["id"])

    # -- a turn's life: in flight, taken back, replaced ----------------------

    def you_entry(self, entry_id) -> dict | None:
        entry = self.entries[entry_id] if isinstance(entry_id, int) and not isinstance(entry_id, bool) \
            and 0 <= entry_id < len(self.entries) else None
        return entry if entry and entry["who"] == "you" else None

    def turn_state(self, entry: dict) -> str | None:
        """Where what the user said stands: 'sent' (no doorbell has collected it), 'picked' (the session has it, no
        answer yet), or None (answered, taken back, replaced, or a line of no turn)."""
        if entry.get("withdrawn") or entry.get("cancelled") or entry.get("superseded"):
            return None
        turn = self.turn_of.get(entry["id"])
        state = self.turns.state_of(turn) if turn else None
        return {"pending": "sent", "open": "picked", "folded": "picked"}.get(state)

    def entries_of_turn(self, turn: str) -> list[dict]:
        turn = self.turns.resolve(turn)
        return [e for i, t in self.turn_of.items() if self.turns.resolve(t) == turn and (e := self.you_entry(i))]

    def mark(self, entries: list[dict], **fields) -> None:
        for entry in entries:
            entry.update(fields)
        self.refine_still()
        self.changed()

    def replace(self, entry_id) -> dict | None:
        """A correction sets aside everything the user has in flight, which is the question it names and whatever was
        added to it. What no doorbell has collected is taken back: the session never sees it. What the session has
        is superseded: it is told by the correction's own line (`replaces`, the newest collected turn) and by its
        reply, which is kept and shown but never spoken. Returns {"turn": that turn's id or None}, or None when the
        named question is not in flight (answered, taken back, replaced, no such entry)."""
        entry = self.you_entry(entry_id)
        if not entry or not self.turn_state(entry):
            return None
        flight = [e for e in self.entries if e["who"] == "you" and self.turn_state(e)]
        collected = []
        for e in flight:
            if self.turn_state(e) == "picked":
                turn = self.turns.resolve(self.turn_of[e["id"]])
                if turn not in collected:
                    collected.append(turn)
        for turn in collected:
            members = self.entries_of_turn(turn)
            if self.turns.supersede(turn):
                self.mark(members, superseded=True)
        for e in flight:
            if self.turn_state(e) == "sent" and self.withdraw(e["id"]):
                self.mark([e], superseded=True)
        return {"turn": collected[-1] if collected else None}

    def added_to_since(self, turn_id: str) -> bool:
        """True when what the user said while this turn was being worked on was collected as a later turn of its own
        (a plain Send while Claude worked: its line has `while_working`, and no `replaces`, which only a Replace
        carries): the reply to this turn is to the question as it was. An addition the user took back does not count,
        nor a line the talker answered alone or has not handed on yet (`talker_held`): live chatter never silences
        the session's reply."""
        try:
            mine = int(turn_id[1:])
        except ValueError:
            return False
        for entry in self.entries:
            if entry["who"] != "you" or entry.get("withdrawn") or entry.get("cancelled") or entry.get("superseded"):
                continue
            if entry["id"] in self.talker_held:
                continue
            if not (self.said_lines.get(entry["id"]) or {}).get("while_working"):
                continue
            later = self.turns.resolve(self.turn_of.get(entry["id"], ""))
            if later[1:].isdigit() and int(later[1:]) > mine:
                return True
        return False

    def cancel(self, entry_id) -> dict:
        """Take back a question in flight. Not collected: as `withdraw`. Collected: the turn stops counting as working,
        what was added to it while Claude worked is taken back with it, and the session learns of it from its reply
        or its next doorbell. {"cancelled": bool, "how": "withdrawn" | "cancelled", "entries": [ids]}."""
        entry = self.you_entry(entry_id)
        state = self.turn_state(entry) if entry else None
        if state == "sent":
            return {"cancelled": self.withdraw(entry_id), "how": "withdrawn", "entries": [entry_id]}
        if state != "picked":
            return {"cancelled": False}
        turn = self.turns.resolve(self.turn_of[entry_id])
        members = self.entries_of_turn(turn)
        if not self.turns.cancel(turn):
            return {"cancelled": False}
        self.mark(members, cancelled=True, withdrawn=True)
        taken = [e["id"] for e in members]
        for other in list(self.entries):  # an addition said while Claude worked on it goes with it
            if other["who"] == "you" and self.turn_state(other) == "sent" and (self.said_lines.get(other["id"]) or {}).get("while_working"):
                if self.withdraw(other["id"]):
                    self.mark([other], cancelled=True)
                    taken.append(other["id"])
        return {"cancelled": True, "how": "cancelled", "entries": taken}

    def turn_view(self) -> dict:
        """What the wait card reads: the you entries in flight with where each stands, when the session collected the
        turn and when it last showed a sign of life (wall-clock seconds), and how many replaced turns it is still busy with."""
        flight = [{"id": e["id"], "state": st} for e in self.entries if e["who"] == "you" and (st := self.turn_state(e))]

        def wall(t: float):
            return None if t == float("-inf") else time.time() - (self.turns.clock() - t)

        picked = any(f["state"] == "picked" for f in flight)
        return {"entries": flight, "earlier": len(self.turns.stale_ids),
                "collected_at": wall(self.turns.collected_at) if picked else None,
                "alive_at": wall(max(self.turns.collected_at, self.turns.last_activity)) if picked else None}

    def live_join(self, text: str, interrupted: dict | None) -> tuple[str, dict | None]:
        """What was said, after the thought it finishes, if one was left hanging."""
        held, self.live_held = self.live_held, None
        if not held:
            return text, interrupted
        held["timer"].cancel()
        return f"{held['text']} {text}".strip(), held["interrupted"] or interrupted

    # -- hands-free: the meeting's ears, and the front desk of "Only me" ------------------------------------------------

    def turn_said(self, turn_id: str) -> list[dict]:
        """The lines said in a turn, merged turns included."""
        turn_id = self.turns.resolve(turn_id)
        return [said for e, said in self.said_lines.items() if self.turns.resolve(self.turn_of.get(e, "")) == turn_id]

    def meeting_for(self, turn_id: str) -> dict | None:
        """The meeting as an answerer is told it, when this turn was asked in one that is still on."""
        m = self.meeting
        if m is None or not m.on or not any(line.get("meeting") for line in self.turn_said(turn_id)):
            return None
        return m.context(time.time())

    def meeting_release(self, force: bool = False) -> None:
        """Answers waiting for a gap may be spoken: now when the room is quiet, or `force` (the ears reported the gap)."""
        m = self.meeting
        if m is None or not m.pending:
            return
        now = time.time()
        speaking = self.ears.speaking_for() if self.ears is not None else 0.0
        if force or m.quiet_now(now, speaking):
            waiting = list(m.pending)
            m.release(now, sum(talk_meeting.duration_of(self.entries[i]) for i in waiting))
            for entry_id in waiting:
                entry = self.entries[entry_id]
                self.heard.add("meeting", "answer", talk_heard.ANSWER, text=entry["text"], at=now,
                               audio_s=round(talk_meeting.duration_of(entry), 2))
            self.changed()

    async def answer_turn(self, turn_id: str, text: str, plain: bool = False, superseded: str | None = None, **extra) -> dict:
        """An answer to a turn. A turn asked in a meeting is shown at once and held for a gap in the room (`release`); an answer
        that ends with [[quiet]], or that the room settled while it was made, is shown with a tag and never spoken."""
        show = self.answer_plain if plain else self.answer
        m = self.meeting
        lines = self.turn_said(turn_id)
        if superseded or m is None or not any(line.get("meeting") for line in lines):
            return await show(text, superseded=superseded, **extra)
        asked = [x.get("asked_at") for x in lines if x.get("meeting") and x.get("asked_at")]
        asked_at = min(asked) if asked else m.since
        question = talk_answerer.said_text(lines)
        text, quiet = talk_meeting.split_quiet(text)
        if not quiet and m.on:
            quiet = await talk_meeting.room_settled(question, text, m.lines_since(asked_at), runner=self.meeting_runner)
        if quiet:
            entry = await self.answer_unspoken(text or talk_meeting.SETTLED_TEXT, talk_meeting.SETTLED_TAG)
            if entry:
                m.settle(entry["id"])
        else:
            context = m.context(time.time())
            if context["notes"] or context["lines"]:
                newest = max(x["at"] for x in context["notes"] + context["lines"])
                extra["sources"] = list(extra.get("sources") or []) + [
                    {"title": f"From this meeting \u00b7 {talk_meeting.clock_of(newest)}", "kind": "meeting"}]
            entry = await show(text, meeting=True, asked_at=asked_at, **extra)
            if entry:
                entry["meeting"] = True
                m.answer_ready(entry["id"], question, entry["text"])
        if not self.turns.pending_id:
            m.answered()
        if entry:
            self.changed()
            self.meeting_release()
        return entry

    async def start_meeting(self, factory, name: str, spellings=()) -> None:
        """Listen to the room with the Mac's ears. Raises with the reason when they cannot start."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        post = loop.call_soon_threadsafe   # the ears may call from a thread of their own
        ears = factory(lambda wav, started, ended: post(queue.put_nowait, (wav, started, ended)),
                       lambda quiet_s: post(self.meeting_gap),
                       lambda sys_rms, mic_rms: post(self.meeting_level, sys_rms, mic_rms))
        if hasattr(ears, "on_pcm"):  # a stand-in for the ears may not have it
            ears.on_pcm = lambda pcm: self.meeting_pcm(pcm, ears)
        selftest = getattr(ears, "selftest", None)
        if selftest is not None:
            ok, why = await loop.run_in_executor(None, selftest)
            if not ok:
                raise RuntimeError(why or "the Mac's ears are not allowed to listen")
        if hasattr(ears, "on_pcm"):  # before the first sound: the separation counts its times from the first byte it is given
            await self.start_separator(loop)
        try:
            await ears.start()
        except BaseException:
            await self.stop_separator()
            raise
        self.meeting = m = talk_meeting.Meeting(name, spellings, self.note_dir or self.out_dir)
        self.meeting_keeper = talk_meeting.Keeper(m, runner=self.meeting_runner, on_change=self.changed)
        self.ears = ears
        self.meeting_task = loop.create_task(self.meeting_pump(queue))
        self.changed()

    async def start_separator(self, loop) -> None:
        """Azure's speaker separation listens to the same sound as a side stream, only to label the log's rows. Off with
        TALK_DIARIZE=0 or when the speech engine has none; whatever goes wrong, one line is said and the meeting goes on."""
        if os.environ.get("TALK_DIARIZE", "1") == "0":
            return
        language = speech.LANGUAGES.get(self.args.language)
        post = loop.call_soon_threadsafe   # the SDK calls from threads of its own
        try:
            self.separator = await loop.run_in_executor(None, speech.separator, self.meeting_speaker_from(post),
                                                        lambda why: say(f"talk: call {self.id}: speaker separation is off: {why}"),
                                                        language)
        except Exception as err:  # noqa: BLE001 - labels only: the meeting never depends on it
            self.separator = None
            say(f"talk: call {self.id}: speaker separation is off: {type(err).__name__}: {err}")

    def meeting_speaker_from(self, post):
        def spoke(start_s: float, end_s: float, speaker: str) -> None:
            if self.pcm_start is not None:
                post(self.heard.speaker_heard, self.pcm_start + start_s, self.pcm_start + end_s, speaker)
        return spoke

    async def stop_separator(self) -> None:
        separator, self.separator = self.separator, None
        self.pcm_start = None
        if separator is not None:
            separator.stop()

    def meeting_pcm(self, pcm: bytes, ears) -> None:
        """Every piece of the ears' sound, handed to the speaker separation as it comes."""
        separator = self.separator
        if separator is None:
            return
        if self.pcm_start is None:
            self.pcm_start = getattr(ears, "stream_start", None) or time.time()
        separator.write(pcm)
        if separator.failed:
            self.separator = None

    async def stop_meeting(self) -> None:
        await self.stop_separator()
        ears, self.ears = self.ears, None
        task, self.meeting_task = self.meeting_task, None
        if task is not None:
            task.cancel()
        if ears is not None:
            try:
                await ears.stop()
            except Exception as err:  # noqa: BLE001 - the ears are gone either way
                say(f"talk: call {self.id}: the ears did not stop cleanly: {err}")
        m = self.meeting
        if m is not None:
            m.on = False
            m.pending = []
            m.yielded = False
        self.changed()

    def stop_meeting_soon(self) -> None:
        if self.ears is None:
            return
        try:
            background(self.stop_meeting())
        except RuntimeError:
            pass

    def meeting_gap(self) -> None:
        """The ears report quiet after speech: what waits is spoken, and the notes are kept when enough came."""
        if self.meeting is None or not self.meeting.on:
            return
        self.meeting_release(force=True)
        if self.meeting_keeper is not None:
            self.meeting_keeper.on_gap()

    def meeting_level(self, sys_rms: float, mic_rms: float) -> None:
        m = self.meeting
        if m is None or not m.on:
            return
        m.ears["level"] = round(float(max(sys_rms or 0.0, mic_rms or 0.0)), 4)
        self.levels.append((time.time(), sys_rms or 0.0, mic_rms or 0.0))
        # The ears never keep listening on their own: no page has polled for two minutes, or nothing was said for fifteen.
        now, why = time.time(), ""
        if self.last_seen and now - self.last_seen > MEETING_PAGE_GONE_S:
            why = "the meeting stopped: no page of this note was open"
        elif now - max(m.last_speech_end or 0.0, m.since or 0.0) > MEETING_QUIET_S:
            why = "the meeting stopped: nothing was said for fifteen minutes"
        if why and self.ears is not None:
            m.ears.update(ok=False, why=why)
            say(f"talk: call {self.id}: {why}")
            self.stop_meeting_soon()
        # Talking over her is judged on words (meeting_heard), never on the sound level: the ears hear her own voice too.

    async def meeting_pump(self, queue: asyncio.Queue) -> None:
        """Each utterance the ears cut, heard in order."""
        while True:
            wav, started, ended = await queue.get()
            try:
                await self.meeting_heard(wav, started, ended)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - one bad utterance never stops the meeting
                traceback.print_exc()
                say(f"talk: call {self.id}: a meeting utterance was lost: {type(err).__name__}: {err}")

    async def meeting_heard(self, wav: bytes, started: float, ended: float) -> None:
        m = self.meeting
        if m is None or not m.on:
            return
        m.last_speech_end = max(m.last_speech_end, ended)
        language = speech.LANGUAGES.get(self.args.language)
        loop = asyncio.get_running_loop()
        try:
            text, confidence = await loop.run_in_executor(self.listen_pool, speech.transcribe_detailed, wav, language)
        except speech.SpeechError as err:
            if not (talk_heard.too_many_transcriptions(err) and self.separator is not None):
                self.heard.add("meeting", "lost", talk_heard.lost_why(err), at=started, audio_s=round(max(ended - started, 0.0), 2),
                               source=talk_heard.source_of(self.levels, started, ended))
                self.changed()
                raise
            # The Azure key allows fewer transcriptions at a time than the meeting and the speaker separation need together:
            # the separation gives way, and this utterance is heard again.
            await self.stop_separator()
            say(f"talk: call {self.id}: speaker separation is off: the Azure key allows one transcription at a time")
            self.heard.add("meeting", "lost", talk_heard.SEPARATION_OFF, at=started)
            text, confidence = await loop.run_in_executor(self.listen_pool, speech.transcribe_detailed, wav, language)
        text = clean_text(text).strip()
        if self.ended or not m.on:
            return
        sound = {"mode": "meeting", "at": started, "audio_s": round(max(ended - started, 0.0), 2), "confidence": confidence,
                 "source": talk_heard.source_of(self.levels, started, ended)}
        if not text:
            self.heard.add(verdict="nowords", why=talk_heard.NO_WORDS, **sound)
            return
        last = next((e for e in reversed(self.entries) if e["who"] == "claude" and e.get("meeting")), None)
        echo = bool(last) and self.echo_of(text, last["id"], len(last["text"]) // 2)
        ctx = m.ctx(ended, echo=echo, backchannel=is_backchannel(text))
        ctx.voice_playing = ctx.voice_playing or m.voice_playing(started)
        verdict = talk_meeting.classify(text, ctx)
        say(f"talk: call {self.id} heard ({verdict.kind}{' ' + verdict.command if verdict.command else ''}): {text[:160]!r}")
        # Logged before anything returns or acts, so a dropped line is in the log too.
        self.heard.add(verdict=talk_heard.verdict_name(verdict), why=talk_heard.meeting_why(verdict, text, ctx), text=text, **sound)
        if verdict.kind in ("echo", "dropped"):
            return
        if verdict.kind != "command" and (m.voice_playing(started) or m.voice_playing(ended)) and len(text.split()) >= 3:
            m.talked_over(ended, 2.0)   # someone spoke over her: she ends the sentence and stops, until "<name>, go on"
        if verdict.kind == "command":
            self.meeting_command(verdict.command, ended)
        elif verdict.kind == "window":
            m.window_until = ended + talk_meeting.WINDOW_S
            m.log("window", at=ended)
        elif verdict.question():
            entry = self.offer(verdict.text, typed=False, live=True, meeting={"asked_at": started})
            if verdict.kind == "addition" and m.open:
                m.open["at"] = ended
            else:
                m.ask(ended, entry["id"], verdict.text)
        else:
            m.hear(verdict.text, started)
        self.changed()

    def meeting_command(self, command: str, now: float) -> None:
        m = self.meeting
        m.log("command", at=now, command=command)
        if command == "stop":
            m.stop_voice(now)
        elif command == "pause":
            m.paused = True
        elif command == "listen":
            m.paused = False
        elif command == "go_on":
            m.yielded = False

    async def front_desk(self, text: str) -> str:
        """send, hold or skip for a sentence heard in hands-free "Only me"."""
        recent = [{"who": e["who"], "text": e["text"]} for e in self.entries
                  if e["who"] in ("you", "claude") and not e.get("withdrawn") and not e.get("superseded")][-6:]
        last = next((e for e in reversed(self.entries) if e["who"] == "claude"), None)
        ago = time.time() - (last["at"] + talk_meeting.duration_of(last)) if last else None
        return await talk_frontdesk.decide(
            text, recent, self.persona_name or "Claude", spellings=talk_personas.spellings_of(self.persona) if self.persona else (),
            answered_ago=ago, asked_back=bool(last) and last["text"].rstrip().endswith("?"), is_command=command_of,
            runner=self.frontdesk_runner)

    def hold(self, text: str) -> dict:
        self.held_seq += 1
        item = {"id": self.held_seq, "at": time.time(), "text": text}
        self.held.append(item)
        del self.held[:-talk_frontdesk.HELD_KEEP]
        self.changed()
        return item

    def take_held(self, held_id) -> dict | None:
        item = next((h for h in self.held if h["id"] == held_id), None)
        if item is not None:
            self.held.remove(item)
            self.changed()
        return item

    def live_hold(self, text: str, interrupted: dict | None) -> None:
        timer = asyncio.get_running_loop().call_later(LIVE_JOIN_S, self.live_flush)
        self.live_held = {"text": text, "interrupted": interrupted, "timer": timer}

    def live_flush(self) -> None:
        """No end came for a hanging thought: it goes as it is."""
        held, self.live_held = self.live_held, None
        if held and not self.ended:
            self.offer(held["text"], typed=False, interrupted=held["interrupted"], live=True)

    def set_voice(self, voice: str) -> None:
        """Read the next answers in `voice`. Answers already made keep theirs; the acknowledgements are made in it if new."""
        if voice == self.voice:
            return
        self.voice = voice
        self.changed()

    def ack_dir(self, voice: str | None = None) -> Path:
        """Where the acknowledgements of a voice are kept, for every call on this machine."""
        return DATA_DIR / "acks" / re.sub(r"[^\w.-]", "_", voice or self.voice)

    @staticmethod
    def ack_stem(lang: str, phrase: str) -> str:
        # The phrase's own hash names its file: a phrase changed in ACK_PHRASES is made again, never served stale.
        return f"{lang}-{hashlib.sha1(phrase.encode()).hexdigest()[:10]}"

    def acks(self) -> dict:
        """The acknowledgements made in this call's voice, by language: {"en": ["ack/<voice>/en-....mp3", ...], "el": [...]}."""
        folder, out = self.ack_dir(), {}
        slug = folder.name
        have = {p.stem: p.name for p in folder.iterdir() if p.suffix in (".mp3", ".wav")} if folder.is_dir() else {}
        for lang, phrases in ACK_PHRASES.items():
            # The voice is in the address, so a page that cached one voice's files never plays them for another.
            out[lang] = [f"ack/{slug}/{have[self.ack_stem(lang, ph)]}" for ph in phrases if self.ack_stem(lang, ph) in have]
        return out

    def want_acks(self) -> None:
        """Make the acknowledgements in this call's voice once, in the background, behind every answer; each one made
        is billed, so a phrase already on disk is never made again."""
        voice = self.voice
        if voice in self.acks_making:
            return
        folder = self.ack_dir(voice)
        have = {p.stem for p in folder.iterdir() if p.suffix in (".mp3", ".wav")} if folder.is_dir() else set()
        missing = [(lang, ph) for lang, phrases in ACK_PHRASES.items() for ph in phrases if self.ack_stem(lang, ph) not in have]
        if not missing:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.acks_making.add(voice)

        async def make() -> None:
            try:
                for lang, phrase in missing:
                    made = await loop.run_in_executor(self.ack_pool or self.speech_pool, speech.speak, phrase, voice)
                    folder.mkdir(parents=True, exist_ok=True)
                    path = folder / f"{self.ack_stem(lang, phrase)}.{made.ext}"
                    part = path.with_suffix(".part")
                    part.write_bytes(made.audio)
                    part.replace(path)
                    self.changed()
            except Exception as err:  # noqa: BLE001
                say(f"speech: the acknowledgements were not made: {type(err).__name__}: {err}")
            finally:
                self.acks_making.discard(voice)

        background(make(), loop)

    def add_status(self, text: str) -> dict:
        """Claude's status line: shown, and said once in the call's voice (the page decides whether it is a moment to
        say it: never over an answer or while the user speaks). Its audio is made at once, ahead of other calls."""
        entry = self.add("status", text[:STATUS_SPOKEN_CHARS], audio=None, speech="pending")
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return entry

        async def make() -> None:
            try:
                made = await loop.run_in_executor(self.speech_pool, speech.speak, speakable(entry["text"]), self.voice)
                path = self.audio_dir / f"{entry['id']:04d}.{made.ext}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(made.audio)
                entry.update(audio=f"audio/{path.name}", speech="ready")
            except Exception as err:  # noqa: BLE001
                entry.update(speech="failed")
                say(f"speech: a status line was not said: {type(err).__name__}: {err}")
            self.changed()

        background(make(), loop)
        return entry

    def without_lead(self, turn_id: str, text: str) -> str:
        """The rest of an answer whose first sentence was said already (reply --first): when the rest starts with that
        sentence again, it is taken off, so it is never said twice."""
        lead = next((e for e in self.entries if e["id"] == self.leads.get(turn_id)), None)
        if not lead:
            return text
        words = lambda t: re.findall(r"\w+", t.lower())  # noqa: E731
        want = words(lead["text"])
        if not want:
            return text
        for m in re.finditer(r"\S+", text):
            got = words(text[:m.end()])
            if got == want:
                return text[m.end():].lstrip()
            if len(got) > len(want) or got != want[:len(got)]:
                break
        return text

    def interruption(self, entry_id, at) -> dict | None:
        """What the user had heard of an answer when they cut in: its number and its last words before
        `at`, a character offset into its text. None when the page named no answer this call holds."""
        try:
            entry_id, at = int(entry_id), int(at)
        except (TypeError, ValueError):
            return None
        n = 0
        for entry in self.entries:
            if entry["who"] == "claude":
                n += 1
                if entry["id"] == entry_id:
                    heard = entry["text"][:max(0, at)].rstrip()
                    tail = heard[-160:]
                    return {"answer": n, "heard": ("…" if len(tail) < len(heard) else "") + tail,
                            "rest_unheard": at < len(entry["text"].rstrip())}
        return None

    def echo_of(self, text: str, entry_id, at) -> bool:
        """Mostly the answer's own words from around where it was playing: the microphone heard the
        speaker, not the user."""
        entry = next((e for e in self.entries if e["who"] == "claude" and str(e["id"]) == str(entry_id)), None)
        if entry is None:
            return False
        try:
            at = int(at)
        except (TypeError, ValueError):
            return False
        # Echo repeats a run of the answer's words in order; a question that borrows a few of them does not.
        near, said = spoken_words(entry["text"][max(0, at - 400):at + 400]), spoken_words(text)
        run = 0
        for i in range(len(said)):
            for j in range(len(near)):
                k = 0
                while i + k < len(said) and j + k < len(near) and said[i + k] == near[j + k]:
                    k += 1
                run = max(run, k)
        return run >= 4 and run >= 0.6 * len(said)

    def collected(self) -> None:
        self.activity = []
        self.changed()

    def record_activity(self, body: dict) -> bool:
        """One tool call from the answering session. The hook runs in every session on this machine:
        the doorbell's own call names the session that answers, and every other session is ignored."""
        session = str(body.get("session_id", ""))
        if body.get("doorbell"):
            self.owner_session = session or self.owner_session
            return True
        if session != self.owner_session:
            return False
        self.turns.note_activity()  # alive, even through tools the page does not list
        now = time.monotonic()
        if body.get("phase") == "stop":  # the session stopped (or failed): nothing of it is still running
            for item in self.activity:
                if item["state"] == "running":
                    item["state"], item["seconds"] = "done", round(now - item["started"], 1)
            self.changed()
            return True
        if not body.get("label"):
            return False
        if body.get("phase") == "end":
            for item in reversed(self.activity):
                if item["tool"] == body.get("tool") and item["state"] == "running":
                    item["state"], item["seconds"] = "done", round(now - item["started"], 1)
                    break
            self.changed()
            return True
        self.activity.append({"label": str(body["label"])[:80], "tool": str(body.get("tool", "")),
                              "state": "running", "started": now, "seconds": None})
        self.changed()
        return True

    def busy(self, within: float) -> bool:
        """A turn is being worked on, and the session made a tool call within the last `within` seconds."""
        return self.turns.working and time.monotonic() - self.turns.last_activity < within

    def activity_view(self) -> list[dict]:
        now = time.monotonic()
        return [{"label": a["label"], "state": a["state"],
                 "seconds": a["seconds"] if a["seconds"] is not None else round(now - a["started"], 1)}
                for a in self.activity[-8:]]

    # -- answers ------------------------------------------------------------

    def split_reply(self, text: str, repair_of: int | None = None) -> str:
        """Take the markers out of a reply: board tags go to the stage, notes to the record.
        Returns what is left, the text that is shown and read aloud. Where each board or point tag
        stood becomes a cue in `reply_cues`, so the stage can follow the voice. `repair_of`: the answer
        number a board-only reply mends (`answer_boards`): its boards belong to that answer, are shown whole
        with a chip and no cue, and the words, points and verbs it holds are dropped."""
        count = sum(1 for e in self.entries if e["who"] == "claude")
        self.answer_no = count + 1 if repair_of is None else repair_of
        self.repairing = repair_of is not None
        self.board.cues, self.reply_shows, self.reply_items = [], 0, []
        if repair_of is not None and repair_of != count:
            self.reply_shows = 1  # an earlier answer's board never takes the stage from the answer being heard
        self.board.begin_reply()
        self.pending_ask = None
        keys_before = len(self.keys)
        shown = ""
        ended = [False, False]  # a [[find]] has been said, so the answer is over; and whether that was told

        def take(text: str) -> None:
            # The rest of a block never closed with [[/show]] is taken again, so its own tags still work.
            nonlocal shown
            markers = MarkerFilter()
            for kind, chunk in markers.feed_ordered(text) + [("text", markers.flush())]:
                if ended[0] and (kind != "text" or chunk.strip()):
                    # The reader is tapping the board: nothing more is said or shown in this answer.
                    if not ended[1]:
                        ended[1] = True
                        self.board.problem("find ends the answer: the reader is now looking for the part, so what came "
                                           "after the find tag was left out; say it in the next answer")
                    continue
                if kind == "unclosed":
                    take(self.board.close_block(cut=True))
                elif kind in ("marker", "bare"):
                    if chunk.lower().startswith("note:") and not self.board.is_world_note(chunk):
                        self.add("note", chunk[5:].strip())
                        continue
                    key = parse_key(chunk)
                    if key is not None:
                        shown += self.add_key(key)
                        continue
                    stop = parse_stop(chunk)
                    if stop is not None:
                        shown += self.add_stop(stop)
                        continue
                    absorb()  # a key stands inside a table row, a point or a verb after one
                    before = len(self.board.cues)
                    if not self.board.marker(chunk, bare=kind == "bare"):
                        if looks_like_tag(chunk):
                            self.board.problem(unknown_tag_problem(chunk))
                        else:
                            shown += f"[[{chunk}]]"
                    shown += CUE * (len(self.board.cues) - before)
                    spill, self.board.spill = self.board.spill, ""
                    if spill:
                        take(" " + spill)
                    if self.board.found_find:
                        ended[0] = True
                elif not self.board.text(chunk):
                    shown += chunk
            rest = self.board.close_block(cut=True)
            if rest:
                take(rest)
            if markers.dropped:
                self.board.problem(f"a tag was not closed with ]]: {markers.dropped[:40]}")

        def absorb() -> None:
            """Tables and Mermaid written without a tag go on the stage, never into the speech. Done before
            each tag is read, so a point after an untagged table finds it."""
            nonlocal shown
            swaps = []
            for start, end, kind, title, body in untagged_boards(shown):  # in order: cues are made in order
                item = {"kind": kind, "title": title, "body": body}
                if kind == "diagram" and not self.board.from_mermaid(item, title):
                    swaps.append((start, end, ""))
                    continue
                self.board.problem(f"{kind} shown without a tag; wrap it in [[show {kind} | title]] next time")
                cue = self.board.new_cue()
                self.board.add({**item, "cue": cue, "ident": f"untagged-{len(self.board.items)}"})
                swaps.append((start, end, CUE + "\n"))
            for start, end, board in reversed(swaps):
                shown = shown[:start] + board + CUE * shown[start:end].count(CUE) + shown[end:]

        take(text)
        absorb()
        clean = plain_shown(shown)  # the markers are gone and the tables are on the stage: only prose is left
        if clean != shown:
            shown = clean
            self.board.problem("markdown in the answer (emphasis, backticks, bullets or link targets) was shown as "
                               "plain text; the answer is spoken and captioned, so write plain sentences")
        placed = list(zip([i for i, c in enumerate(shown) if c == CUE], self.board.cues))  # the i-th CUE is the i-th cue
        shown, marks = place_cues(shown)
        timed = [(at, cue) for (_, cue), at in zip(placed, marks) if cue["view"] or cue["kind"] == "stop"]
        if self.repairing:
            # The answer was said already: a point or verb has no sentence to stand in, so the board is shown whole.
            if any(cue["kind"] == "frame" for _, cue in timed):
                self.board.problem("points and verbs are dropped in a board repair: the answer was said already, "
                                   "so the board is shown whole")
            timed = []
        else:
            timed = self.compile_scenes(shown, timed)
        self.reply_cues = [{"at": at, **{k: v for k, v in cue.items() if v is not None}} for at, cue in timed]
        self.check_length(shown)
        self.check_stops(shown)
        boards = [c for c in self.reply_cues if c["kind"] == "front"]  # a key belongs after its sentence
        if len(boards) >= 2 and all(c["at"] == len(shown) for c in boards):
            self.board.problem("all boards were placed after the last sentence, so the stage cannot follow "
                               "the voice; put each tag before the sentence about it")
        if len(self.keys) > keys_before:
            self.show_keys(len(self.keys) - keys_before)
        self.check_shape(len(self.keys) - keys_before, shown)
        items, self.reply_items = self.reply_items, []
        for item in items:
            self.put_on_stage(item)
        return shown

    def check_length(self, shown: str) -> None:
        """An answer is followed one short sentence at a time: a long sentence or a long answer is reported."""
        bounds = [0, *sentence_starts(shown), len(shown)]
        long = [shown[a:b].strip() for a, b in zip(bounds, bounds[1:]) if len(shown[a:b].split()) > MAX_SENTENCE_WORDS]
        if long:
            what = "1 sentence is" if len(long) == 1 else f"{len(long)} sentences are"
            first = " ".join(long[0].split()[:10])
            self.board.problem(f"{what} over {MAX_SENTENCE_WORDS} words, and the stage shows each sentence as one caption: "
                               f'split {"it" if len(long) == 1 else "them"} (it starts "{first}…")')
        words = len(shown.split())
        if words > MAX_ANSWER_WORDS:
            self.board.problem(f"this answer is {words} words: keep an answer under {MAX_ANSWER_WORDS} words, "
                               "and say the rest in the next one")

    def check_shape(self, keys: int, shown: str = "") -> None:
        """Three nudges on the shape of an answer, each one board: line; nothing is ever dropped for them."""
        front = next((c for c in self.reply_cues if c["kind"] == "front"), None)
        if front is not None:
            before = shown[:front["at"]]
            lead = (1 if before.strip() else 0) + sum(1 for st in sentence_starts(before) if st < len(before.rstrip()))
            if lead > MAX_LEAD_SENTENCES:
                self.board.problem(f"the first board comes after {lead} sentences: put it after at most {MAX_LEAD_SENTENCES} "
                                   "claim sentence, so the stage opens on the first sentence and not after a lead-in")
        if keys > MAX_KEY_POINTS:
            self.board.problem(f"{keys} key points in one answer: keep at most {MAX_KEY_POINTS}, the ones worth "
                               "keeping, and say the rest")
        long = []
        for item in self.reply_items:
            title = re.sub(r" \(first \d+ lines\)$", "", item.get("title") or "")
            if len(title.split()) > MAX_TITLE_WORDS:
                long.append(title)
        if long:
            more = f" (and {len(long) - 1} more)" if len(long) > 1 else ""
            self.board.problem(f'board title "{long[0]}"{more} is {len(long[0].split())} words: keep a board title to '
                               f"{MAX_TITLE_WORDS} words, it names the picture and the voice says the rest")

    def split_reply_safely(self, text: str) -> str:
        """split_reply, but a board that breaks never costs the answer: the turn is already taken, so
        the words are said without the boards and a board: line says why."""
        try:
            return self.split_reply(text)
        except Exception as e:
            traceback.print_exc()
            self.board.open, self.board.spill, self.board.cues = None, "", []
            self.reply_cues, self.reply_items = [], []
            self.board.problem(f"the boards of this answer failed ({type(e).__name__}: {e}), so it is said without them")
            text = re.sub(r"\[\[\s*show\b(?:(?!\[\[\s*/\s*show\s*\]\]).)*\[\[\s*/\s*show\s*\]\]", "", text,
                          flags=re.IGNORECASE | re.DOTALL)
            return re.sub(r"\[\[[^\[\]]*\]\]", "", text).strip()

    def compile_scenes(self, shown: str, timed: list) -> list:
        runs: dict[str, list] = {}
        for at, cue in timed:
            if cue["kind"] == "frame":
                view_runs = runs.setdefault(cue["view"], [])
                if view_runs and view_runs[-1][0] == at:
                    view_runs[-1][1].append(cue)
                else:
                    view_runs.append([at, [cue]])
        fronts = [(at, cue["view"]) for at, cue in timed if cue["kind"] == "front"]
        starts = sentence_starts(shown)
        # A stop's question names no part: a guess that brought in the part it asks about would give its answer away.
        named = shown
        for at, cue in timed:
            q = cue["kind"] == "stop" and cue["stop"]["question"]
            begin = shown.rfind(q, 0, at) if q else -1
            if begin >= 0:
                named = named[:begin] + " " * len(q) + named[begin + len(q):]
        auto: set[str] = set()  # the boards that came in with the sentences said about them
        for i, (at, view) in enumerate(fronts):
            item = self.board.item_for(view)
            own = runs.get(view, [])
            reveals = any(c["verb"].name in ("+", "next", "all") for _, cues in own for c in cues)
            # A sequence or flowchart comes in with the sentences that name its parts unless its verbs reveal
            # it themselves: a point brings in what it lights, and the sentences bring in the rest.
            stepped = item is not None and item["kind"] not in ("depth", "world") and (view not in runs or (item["kind"] in STEPPED_KINDS and not reveals))
            model = scene_model(item) if stepped else None
            if model is None or at >= len(shown):
                continue
            end = fronts[i + 1][0] if i + 1 < len(fronts) else len(shown)
            bounds = [at] + [s for s in starts if at < s < end]
            sentences = [named[a:b] for a, b in zip(bounds, bounds[1:] + [end])]
            title = item.get("title") or item["kind"]
            # The board's own points, by the sentence they stand in: each is the reveal for its sentence.
            pointed: dict[int, list[str]] = {}
            first_run: dict[int, tuple] = {}
            for pos, cues in own:
                if at <= pos < end:
                    n = bisect.bisect_right(bounds, pos) - 1
                    first_run.setdefault(n, (pos, cues))
                    for c in cues:
                        v = c["verb"]
                        keys = v.keys if v.keys is not None else [
                            k for t in v.targets if t.lower() != "none" for k in stage_scene.resolve(model, t, title)[0]]
                        pointed.setdefault(n, []).extend(keys)
            plan, by_order = stage_scene.auto_steps(model, sentences, pointed)
            if not plan and not own:
                # a small diagram shows whole; each sentence that names a part draws it as being said ("say")
                says = stage_scene.said_parts(model, sentences)
                for n, keys in says.items():
                    cue = {"kind": "frame", "view": view, "verb": stage_scene.Verb("say", keys=keys)}
                    own.append([bounds[n], [cue]])
                    timed.append((bounds[n], cue))
                if says:
                    runs[view] = sorted(own, key=lambda run: run[0])
                continue
            if not plan:
                continue
            auto.add(view)
            if item["kind"] not in STEPPED_KINDS:
                self.board.problem(f'"{title}" has {len(model.order)} elements and no verbs, '
                                   "so it came in with the sentences said about it (dump); tag the word that names each thing")
            elif by_order:
                self.board.problem(by_order_problem(title, model, by_order, plan, sentences, outcome_title_of(item)))
            for n, reveals in plan.items():
                brought = [{"kind": "frame", "view": view, "verb": stage_scene.Verb("+", keys=keys)} for keys in reveals]
                pos, cues = first_run.get(n, (bounds[n], None))
                if cues is not None:  # with the point, before it: the point is what is said
                    cues[:0] = brought
                else:
                    own.append([pos, brought])
                timed.extend((pos, cue) for cue in brought)
            runs[view] = sorted(own, key=lambda run: run[0])
        for view, view_runs in runs.items():
            item = self.board.item_for(view)
            title = item.get("title") or item["kind"]
            model = scene_model(item)
            if model is None:
                built, notes = None, [f'verbs step flowcharts, code, changes and tables for now; "{title}" is shown whole']
            else:
                built, notes = stage_scene.compile_scene(model, [[c["verb"] for c in cues] for _, cues in view_runs], title)
            for note in notes:
                self.board.problem(note)
            for n, (_, cues) in enumerate(view_runs, 1):
                for k, cue in enumerate(cues):
                    cue.pop("verb")
                    cue["n"] = n if built and k == 0 else None
            if built:
                # Each answer keeps its own scene on the board, under its number: its cues count frames in
                # that scene, so a replay of an earlier answer steps the scene it was said with.
                item["scene"] = {**built, "auto": True} if view in auto else built
                item.setdefault("scenes", {})[str(self.answer_no)] = item["scene"]
                if not any(i is item for i in self.reply_items):
                    self.reply_items.append(item)
        timed = [(at, cue) for at, cue in timed if cue["kind"] != "frame" or cue.get("n")]
        timed.sort(key=lambda t: t[0])
        return timed

    def add_key(self, text: str) -> str:
        """[[key: ...]]: a takeaway kept for the whole call, on the Key points board. Silent: it returns
        only the CUE where it stood, which lights it up on the board when the voice gets there."""
        if not text:
            self.board.problem("key point empty, not kept")
            return ""
        if len(text) > MAX_KEY_CHARS:
            self.board.problem("key point too long, keep it under 12 words")
            text = cut_words(text, MAX_KEY_CHARS)
        self.keys.append({"answer": self.answer_no, "text": text})
        self.record("Key point", text)
        self.board.cues.append({"kind": "key", "view": KEY_VIEW, "index": len(self.keys)})
        return CUE

    def add_stop(self, stop: dict) -> str:
        """A stop: its question is said, then the voice waits for the reader on a card of buttons. Returns
        the question with the CUE after it, where the answer pauses."""
        problem = stop.pop("problem")
        if problem:
            self.board.problem(problem)
            if stop["type"] == "ask" and len(stop["choices"]) >= 2 and stop["question"]:
                pass  # too many choices were cut: the card stands
            elif stop["type"] != "check" and stop["type"] != "deeper":
                return f" {stop['question']} " if stop["question"] else ""
        if stop["type"] == "ask":
            # A question card is not a pause in the voice: the answer says its question and ends, and the card stays under
            # it until the reader presses a choice (a turn) or says something else.
            self.pending_ask = {"question": stop["question"], "choices": list(stop["choices"])}
            self.record("Ask", f"{stop['question']} " + " / ".join(stop["choices"]))
            return f" {stop['question']} "
        self.board.cues.append({"kind": "stop", "view": None, "stop": {k: v for k, v in stop.items() if v is not None}})
        self.record("Stop", f"{stop['type']}: {stop['question']}".rstrip(": "))
        return (f" {stop['question']}" if stop["question"] else "") + CUE + " "

    def check_stops(self, shown: str) -> None:
        """A say back hands the answer to the reader: what follows it waits for their reply, so it is reported."""
        for cue in self.reply_cues:
            if cue["kind"] == "stop" and cue["stop"]["type"] == "sayback" and shown[cue["at"]:].strip():
                self.board.problem("[[say back]] hands over to the reader, and Claude's next answer checks what "
                                   "they say: end the answer at it, and say the rest after")
                break

    def show_keys(self, added: int) -> None:
        """After a reply that added key points: one chip for the reply, and the Key points board, updated
        in the background so the board in front stays on the explanation."""
        self.add("board", f"Key points: +{added}", view=KEY_VIEW, kind="points", answer=self.answer_no,
                 added=added, search=" ".join(k["text"] for k in self.keys[-added:])[:BOARD_TEXT_MAX])
        if not self.stage_cwd:
            return
        source = {"type": "inline", "format": "points",
                  "items": [{"n": i + 1, "text": k["text"], "answer": k["answer"]} for i, k in enumerate(self.keys)]}
        cwd, slug, owner = self.stage_cwd, self.stage_sid or self.stage_slug, self.stage_owner()

        def show():
            show_reviving(cwd, KEY_VIEW, source, title="Key points", slug=slug, background=True,
                          extra={"kind": "points", "pinned": True}, owner=owner)

        self.stage_pending.append(self.stage_pool.submit(show))

    async def answer(self, text: str, superseded: str | None = None, **extra) -> dict:
        """Show an answer at once, then read it aloud in the background. `superseded`: the answer to a turn the user
        has since replaced ("correction") or added to ("addition"): its words are kept in the conversation with the
        tag, never read aloud and no board of it goes on the stage, so it cannot speak over the newer answer."""
        if superseded:
            return await self.answer_unspoken(text, superseded)
        dropped, tags, voice_only = 0, 0, self.stage_now() == STAGE_NONE
        if voice_only:
            text, dropped, tags = self.without_boards(text)
        # Off the loop: a change tag reads git, and the page's polls and audio must not wait for it.
        # One reply at a time, from its split to its entry: two replies at once would interleave their
        # boards and take the same answer number.
        async with self.answer_lock:
            boards, keys = len(self.board.items), len(self.keys)
            shown = await asyncio.get_running_loop().run_in_executor(self.reply_pool, self.split_reply_safely, text)
            if voice_only:
                dropped += len(self.board.items) - boards   # a table written with no tag is a board too
            if dropped or tags:
                self.board.problem(BOARD_DROPPED_TEXT.format(
                    what="the board tags were" if not dropped else "the board was" if dropped == 1 else f"the {dropped} boards were"))
            if not shown:
                if len(self.board.items) > boards or len(self.keys) > keys:
                    self.board.problem(NO_SENTENCE)
                return {}
            # Every key the speech thread sets exists already, so a page poll never sees the entry change size.
            if self.pending_ask:
                extra["ask"] = self.pending_ask
            entry = self.add("claude", shown, audio=None, speech="pending", cues=self.reply_cues, words=[],
                             speech_started=None, speech_estimate=None, marks=md_marks(text, shown),
                             starts=sentence_starts(shown), **extra)  # where each sentence after the first begins: the page reads these
        background(self.speak(entry, self.voice))  # the voice of the moment it was said
        return entry

    async def answer_plain(self, text: str, superseded: str | None = None, **extra) -> dict:
        """An answer whose words came from outside (a persona): shown and read aloud as plain words. No tag in it is
        read, so nothing of it reaches the stage or the key points. {} when no sentence is left, as `answer` does."""
        shown = re.sub(r"[ \t]{2,}", " ", plain_shown(clean_text(str(text or "")))).strip()
        if not shown:
            return {}
        async with self.answer_lock:
            self.answer_no = sum(1 for e in self.entries if e["who"] == "claude") + 1
            if superseded:
                return self.add("claude", shown, audio=None, speech="skipped", cues=[], words=[], speech_started=None,
                                speech_estimate=None, starts=sentence_starts(shown), superseded=True,
                                superseded_kind=superseded, **extra)
            entry = self.add("claude", shown, audio=None, speech="pending", cues=[], words=[], speech_started=None,
                             speech_estimate=None, starts=sentence_starts(shown), marks=md_marks(str(text or ""), shown), **extra)
        background(self.speak(entry, self.voice))
        return entry

    async def answer_boards(self, text: str, number: int) -> tuple[int, str]:
        """Mend answer `number` with boards alone: the boards a reply holds are put on the stage and listed with
        that answer (a chip each, `repair` on the entry), shown whole with no cue. Nothing is said: no answer
        number, turn or speech is used, and any words, points or verbs in `text` are dropped with a board: line.
        A board of the same title that was refused before simply was never listed, so the new one takes its place.
        Returns (shown boards, error): the error is set, and nothing listed, when no board was shown."""
        if self.stage_now() == STAGE_NONE:
            self.board.problem(BOARD_DROPPED_TEXT.format(what="the boards were"))
            return 0, ""
        async with self.answer_lock:
            answers = [e for e in self.entries if e["who"] == "claude"]
            if not 1 <= number <= len(answers):
                return 0, f"no answer {number} in this call: it holds {len(answers)}"
            if answers[number - 1].get("superseded"):
                return 0, f"answer {number} was set aside and never shown on the stage: say what is needed in a new answer"
            boards, from_problem = len(self.board.items), len(self.board.problems)
            try:
                shown = await asyncio.get_running_loop().run_in_executor(
                    self.reply_pool, lambda: self.split_reply(text, repair_of=number))
            except Exception as err:  # noqa: BLE001
                traceback.print_exc()
                self.board.open, self.board.spill, self.board.cues = None, "", []
                self.reply_cues, self.reply_items = [], []
                self.board.problem(f"the boards of this repair failed ({type(err).__name__}: {err})")
                shown = ""
            finally:
                self.repairing = False
            added = len(self.board.items) - boards
            if added and shown.strip():
                self.board.problem("a board repair says nothing: its words were dropped, the answer was said already")
            if not added:
                new = self.board.problems[from_problem:]
                return 0, new[0] if new else "no board in the reply: send [[show ...]] ... [[/show]] for answer " + str(number)
            return added, ""

    async def answer_unspoken(self, text: str, kind: str) -> dict:
        """An answer kept but not spoken: the markers are taken out (no board reaches the stage, no key point is
        kept), the words stay. Its speech is `skipped` until the reader asks for it (/api/speak). {} when no
        sentence is left, as `answer` does."""
        text = re.sub(r"\[\[\s*show\b(?:(?!\[\[\s*/\s*show\s*\]\]).)*\[\[\s*/\s*show\s*\]\]", "", clean_text(text),
                      flags=re.IGNORECASE | re.DOTALL)
        shown = re.sub(r"[ \t]{2,}", " ", plain_shown(re.sub(r"\[\[[^\[\]]*\]\]", "", text))).strip()
        if not shown:
            return {}
        async with self.answer_lock:
            return self.add("claude", shown, audio=None, speech="skipped", cues=[], words=[], speech_started=None,
                            speech_estimate=None, starts=sentence_starts(shown), superseded=True, superseded_kind=kind,
                            marks=md_marks(text, shown))

    async def speak(self, entry: dict, voice: str | None = None) -> None:
        """Read the whole answer in one request, so it plays without a pause or a click between
        sentences. An engine that streams (Azure) hands the audio over as it is made: from its first piece the entry
        is `streaming`, its `audio` names the file with `?live=1` (the audio route serves it as it grows, and the page
        plays it at once) and its `words` grow as their timings arrive. When the audio is complete the entry is `ready`
        with every word timed and `audio` the plain file, which the page can seek in. An engine that does not stream
        makes it whole first, while the page shows a progress bar from `speech_started` and `speech_estimate`."""
        loop = asyncio.get_running_loop()
        text = entry["text"]
        spoken = speakable(text)
        name = f"{entry['id']:04d}.mp3"
        grow = GrowingAudio(loop)
        heard: list = []
        told = [0.0]

        def tell(force: bool = False):
            # A poll a few times a second is enough for the page to follow the words; never a change per word.
            now = time.monotonic()
            if force or now - told[0] >= STREAM_TELL_S:
                told[0] = now
                loop.call_soon_threadsafe(self.changed)

        def on_audio(chunk: bytes):
            first = not grow.data
            grow.append(chunk)
            if first:
                self.growing[name] = grow
                entry.update(audio=f"audio/{name}?live=1", speech="streaming", speech_first=round(time.time(), 3))
                tell(force=True)

        def on_word(words: list):
            heard.extend(words)
            entry["words"] = growing_words(text, heard)
            tell()

        def make():
            # Runs when the queue gets to it: the bar starts now, not while the job waits its turn.
            started = time.time()
            entry.update(speech="making", speech_started=started, speech_estimate=speech.estimate(spoken))
            loop.call_soon_threadsafe(self.changed)
            made = speech.speak(spoken, voice or self.voice, on_audio=on_audio, on_word=on_word)
            speech.learn(spoken, time.time() - started)
            return made

        made = None
        try:
            made = await loop.run_in_executor(self.speech_pool, make)
            path = self.audio_dir / (name if grow.data else f"{entry['id']:04d}.{made.ext}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(made.audio)
            entry.update(audio=f"audio/{path.name}", speech="ready",
                         words=align_words(text, 0, len(text), made.words, made.duration, 0.0))
        except Exception as err:  # noqa: BLE001
            entry.update(speech="failed", speech_error=str(err) or type(err).__name__)
            say(f"speech: {type(err).__name__}: {err}")
        finally:
            grow.finish(made.audio if made is not None and grow.data else None)
            if grow.topped:
                say(f"speech: {name} streamed {len(grow.data) - grow.topped} of {len(grow.data)} bytes; the end came only with the finished file and was added")
            self.growing.pop(name, None)
        self.changed()

    # -- the stage ----------------------------------------------------------

    def show_on_stage(self, item: dict) -> None:
        """Board's hook: a board item goes on the stage once its reply is split, with its frames."""
        self.reply_items.append(item)

    def put_on_stage(self, item: dict) -> None:
        """Put a board item on the stage, on the stage thread. A failure is a board problem."""
        if not self.stage_cwd or self.stage_now() == STAGE_NONE:
            return
        name, source, title = stage_view(item)
        cwd, slug, owner = self.stage_cwd, self.stage_sid or self.stage_slug, self.stage_owner()
        extra = {"answer": item.get("answer", self.answer_no), "kind": item["kind"]}
        if item.get("scene"):
            extra["scene"] = item["scene"]
        if item.get("scenes"):
            extra["scenes"] = item["scenes"]
        # Only a reply's first board comes to the front now; its cues front the others as the voice
        # reaches them.
        more = {"background": True} if self.reply_shows else {}
        self.reply_shows += 1

        def show():
            show_reviving(cwd, name, source, title=title, slug=slug, extra=extra, owner=owner, **more)

        fut = self.stage_pool.submit(show)
        self.stage_pending.append(fut)

    def stage_owner(self) -> str:
        return f"talk call {self.id or '?'}"

    async def ensure_stage(self) -> bool:
        """A note made from the page has no stage until a board needs one: make it now, in the note's folder. The page
        sees `stage_url` in its next state and puts the stage up. False when the daemon could not make it."""
        if self.stage_cwd:
            return True
        folder = str(self.work_dir or self.args.code or talk_answerer.home_dir(DATA_DIR))
        try:
            row = await asyncio.get_running_loop().run_in_executor(None, make_stage, self.id, self.topic, folder)
        except CallError as err:
            say(f"talk: call {self.id}: no stage: {err}")
            return False
        self.stage_cwd, self.stage_slug, self.stage_sid = folder, row["slug"], row["sid"]
        self.stage_url = rebase(row["url"], os.environ.get("TALK_STAGE_BASE"))
        self.changed()
        return True

    async def answer_prompt(self, prompt: str, lead: str = "", shown=None) -> dict:
        """The refined prompt: an answer that is not spoken (its words are the prompt, bare, for Copy), kept as the
        note's prompt, and a text board on the stage. `lead` is a plain sentence Claude put beside it, said as its own answer first.
        `shown()` is called once the prompt is in the call, before its board: making a stage can take seconds, and a server
        that stops meanwhile must not leave the turn to be answered again."""
        if lead.strip():
            await self.answer(lead.strip())
        async with self.answer_lock:
            count = sum(1 for e in self.entries if e["who"] == "claude")
            entry = self.add("claude", prompt, audio=None, speech="skipped", cues=[], words=[], speech_started=None,
                             speech_estimate=None, starts=[], prompt=True)
            self.answer_no = count + 1
        self.refining = False
        self.set_prompt(prompt)
        if shown is not None:
            shown()
        if self.stage_now() != STAGE_NONE and await self.ensure_stage():   # voice-only: the prompt stays in the conversation, no board
            item = {"kind": "text", "title": "Refined prompt", "body": prompt}
            self.reply_items = []
            self.board.add(item)
            self.reply_shows = 0
            for board in self.reply_items:
                self.put_on_stage(board)
            self.reply_items = []
            await self.stage_settled()
        return entry

    def touch_stage(self) -> None:
        """An open call's page polling keeps its stage in use, so the daemon's idle expiry never ends it."""
        now = time.time()
        sid = self.stage_sid
        if not sid or now - self.stage_touched < STAGE_TOUCH_S:
            return
        self.stage_touched = now
        self.stage_pool.submit(lambda: _quiet(stage_mod.wc.get_items, sid, kind=stage_mod.KIND))

    async def stage_settled(self, timeout: float | None = None) -> None:
        """Wait a little for this reply's stage shows; a show still running is carried to the next
        reply, so its failure is reported there rather than lost."""
        timeout = STAGE_SETTLE_S if timeout is None else timeout
        pending, self.stage_pending = self.stage_pending, []
        if not pending:
            return
        done, not_done = await asyncio.get_running_loop().run_in_executor(
            None, lambda: concurrent.futures.wait(pending, timeout=timeout))
        for fut in pending:
            if fut in done and not fut.cancelled() and fut.exception():
                self.board.problem(f"not shown on the stage: {fut.exception()}")
        if not_done:
            self.stage_pending = [f for f in pending if f in not_done] + self.stage_pending
            self.board.problem(f"{len(not_done)} board(s) still going onto the stage after {timeout:g} s; "
                               "a failure shows with the next reply")

    # -- the end ------------------------------------------------------------

    def set_field(self, text: str) -> bool:
        """The words in the page's message field. Kept with the note, so words dictated or typed and never sent
        are not lost. Returns whether they changed."""
        text = clean_text(str(text or ""))[:MAX_TEXT_CHARS]
        if text == self.field:
            return False
        self.field = text
        self.last_turn = time.time()  # typing or dictating is the user being here: the idle clock starts again
        return True

    def set_prompt(self, text: str) -> None:
        """The refined prompt: kept as the note's prompt.txt, and the note is a refined one (unless Claude talked in it)."""
        self.prompt = clean_text(str(text or "")).strip() or None
        if self.prompt and self.kind == "dictated":
            self.kind = "refined"
        if self.note_dir is not None:
            if self.prompt:
                talk_notes.write_text(self.note_dir / "prompt.txt", self.prompt + "\n")
            else:
                (self.note_dir / "prompt.txt").unlink(missing_ok=True)
        self.changed()

    def note_json(self) -> dict:
        """note.json: what the Notes list shows, and what a row needs to continue the note."""
        return {"id": self.id, "kind": self.kind, "title": self.topic,
                "first_words": talk_notes.first_words_of(self.entries, self.field),
                "started": self.started, "updated": max(self.last_turn, self.started),
                "state": "ended" if self.ended else "open", "ended": self.ended or None,
                "ended_at": self.ended_at or None, "session": self.session_id,
                "folder": str(self.work_dir or self.args.code) if (self.work_dir or self.args.code) else None,
                "account": self.account, "account_name": self.account_name or None,
                "persona": self.persona_view(),
                "out": str(self.out_dir), "has_prompt": bool(self.prompt)}

    def persona_view(self) -> dict | None:
        """The persona that answers this note, as a page says it: its id and its name."""
        return {"id": self.persona, "name": self.persona_name or self.persona} if self.persona else None

    def end(self, reason: str) -> None:
        if self.ended:
            return
        if self.field.strip():
            self.record("You, not sent", self.field.strip())  # words dictated or typed and never sent stay in the transcript
        self.ended, self.ended_at = reason, time.time()
        self.handsfree = {**self.handsfree, "on": False}
        self.stop_meeting_soon()
        self.add("system", f"The call ended: {reason}.")
        self.turns.finish(reason, str(self.transcript))
        if self.id:
            talk_files.mark_ended(talk_files.call_file(self.id), os.getpid())
        say(f"talk: call ended ({reason}). Transcript {self.transcript}")

    def player_now(self) -> str | None:
        """The page that plays this call's answers now, or None when none holds the claim."""
        if self.player and time.time() - self.player_at > PLAYER_TTL_S:
            self.player = None
        return self.player

    def claim_player(self, page: str, take: bool = False, release: bool = False) -> str | None:
        """One page of a call plays its answers by itself, so a second tab of the same call stays quiet.
        A page asks with its own random id: it gets the claim when none holds it, when the holder has not
        polled for PLAYER_TTL_S, or when `take` (the user pressed play or Talk in that page). Returns the
        page that holds it. The state payload carries it as `player` (a page id or null), and a page keeps
        its claim alive by polling /api/state?page=<its id>. `release`: the holder is leaving (its page was
        closed or reloaded), so the claim is free at once instead of after PLAYER_TTL_S; anyone else's release
        changes nothing."""
        page = str(page)[:64]
        holder = self.player_now()
        if release:
            if holder is not None and holder == page:
                self.player = None
                self.changed()
            return self.player_now()
        if page and (holder is None or take or holder == page):
            if holder != page:
                self.changed()
            self.player, self.player_at = page, time.time()
        return self.player_now()

    def report_stage(self, page: str, fits: bool) -> None:
        """A page of this call says whether a stage fits on it now (its width), with every poll and when it opens."""
        page = str(page)[:64]
        if not page:
            return
        self.page_stage[page] = (bool(fits), time.time())
        self.stage_now()

    def drop_stage_report(self, page: str) -> None:
        """A page is closing: what it said no longer counts."""
        if self.page_stage.pop(str(page)[:64], None) is not None:
            self.stage_now()

    def stage_now(self) -> str:
        """STAGE_AVAILABLE while at least one open page can show a stage, STAGE_NONE when every open page cannot. With no page
        reporting (none yet, or all gone) the last answer stands, and a call nobody has reported on has a stage."""
        now = time.time()
        for page, (_, at) in list(self.page_stage.items()):
            if now - at > STAGE_REPORT_TTL_S:
                del self.page_stage[page]
        if self.page_stage:
            state = STAGE_AVAILABLE if any(fits for fits, _ in self.page_stage.values()) else STAGE_NONE
            if state != self.stage_last:
                self.stage_last = state
                self.changed()
        return self.stage_last

    def tell_stage(self, who: str) -> tuple[str, bool]:
        """(the state, whether it differs from what the attribute `who` (stage_told, answerer_told) holds); the state is then told."""
        state, was = self.stage_now(), getattr(self, who)
        setattr(self, who, state)
        return state, state != was

    def without_boards(self, text: str) -> tuple[str, int, int]:
        """A reply for a voice-only call: its boards and the tags that steer them (points, verbs, key points) taken out, its
        words and its question cards (stops, [[ask]], [[note]]) kept. Returns (the text, boards taken out, other tags taken out)."""
        text = clean_text(text)
        boards = len(_SHOW_BLOCK.findall(text))
        text = _SHOW_BLOCK.sub("", text)
        tags = 0

        def keep(m):
            nonlocal tags
            body = m.group(1).strip()
            if body.lower().startswith("note:") or parse_stop(body) is not None:
                return m.group(0)
            tags += 1
            return ""
        return re.sub(r"\[\[([^\[\]]*)\]\]", keep, text), boards, tags

    def name(self) -> str:
        """What the note is called on the page: its topic, or for an item started as "New session" its first words once there
        are some, as the Notes list calls it (12 December 2026: every row of the Sessions popover said "New session")."""
        if self.topic == DEFAULT_TOPIC:
            return talk_notes.first_words_of(self.entries) or self.topic
        return self.topic

    def view(self) -> dict:
        return {"v": self.version, "name": self.name(), "stage": self.stage_now(), "entries": self.entries, "working": self.turns.working,
                "stalled": self.turns.stalled, "listening": self.turns.listening, "activity": self.activity_view() if self.turns.working else [],
                "turn": self.turn_view(), "ended": self.ended, "heard_upto": self.heard_upto, "acks": self.acks(),
                "field": self.field, "stage_url": self.stage_url, "session": self.session_id,
                "attach": attach_line(self.session_id, str(self.work_dir or self.args.code or "") or None),
                "self_answered": self.self_answered, "not_picked": self.not_picked, "persona": self.persona_view(),
                "account_name": self.account_name, "account_card": self.account_card,
                "heard_rev": self.heard.rev, **self.handsfree_view()}

    def handsfree_view(self) -> dict:
        """What the page reads of hands-free: the mode, the meeting (notes, heard lines), which answers may be spoken, a
        yielded voice and what the front desk held back."""
        m, now = self.meeting, time.time()
        meeting = m.view(now) if m is not None else {
            "on": False, "paused": False, "name": "", "since": None, "notes": [], "heard": [], "open": False,
            "ears": {"ok": True, "why": "", "level": 0.0}, "stop": 0}
        release = {str(e["id"]): (m is None or not m.on or e["id"] in m.released)
                   for e in self.entries if e["who"] == "claude" and e.get("meeting")}
        return {"handsfree": dict(self.handsfree), "meeting": meeting, "release": release,
                "yield": bool(m is not None and m.on and m.yielded), "held": list(self.held)}


# ---------------------------------------------------------------------------
# HTTP: the page, the session's doorbell and replies, the activity hook
# ---------------------------------------------------------------------------


def script_json(config: dict) -> str:
    """JSON to stand inside a page's <script>: no `<` is left, as `</script>` would close it and `<!--<script>` would
    keep it from ever closing."""
    return json.dumps(config).replace("<", "\\u003c")


def same(given: str, kept: str) -> bool:
    """Two secrets compared in constant time. What came from outside may hold any byte: it is then not the same, no error."""
    return secrets.compare_digest(given.encode("utf-8", "surrogateescape"), kept.encode("utf-8", "surrogateescape"))


def stage_preconnect(stage_url: str | None) -> str:
    """A preconnect hint to the stage's origin, so the embedded stage starts its handshake with the page."""
    if not stage_url:
        return ""
    parts = urllib.parse.urlsplit(stage_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return f'\n<link rel="preconnect" href="{html_escape(parts.scheme + "://" + parts.netloc)}">'


class Server:
    """Every open call on this machine, and what they share: one speech queue, and the floor.

    The floor is the call the user is talking in. Pressing Talk, sending text or playing an answer
    takes it. Every other call's page then pauses its voice, and only the call holding the floor
    plays new answers on its own. The other calls keep working and keep their answers, which show
    as new on the switcher until they are played."""

    def __init__(self, token: str, port: int = 0, home_key: str | None = None):
        self.token, self.port = token, port
        self.home_key = home_key or secrets.token_urlsafe(24)  # the cookie that opens the list of calls
        self.calls: dict[str, Call] = {}
        self.gone_tokens: set[str] = set()  # calls closed since: their session hears that they ended
        self.gone_transcripts: dict[str, str] = {}  # a closed call's token -> its transcript, told in the 410
        self.floor: str | None = None
        self.floor_n = 0  # counts every change of floor, so a page can tell an old answer from a new one
        self.speech = SpeechQueue()
        self.code = code_version()
        self.service = False  # launchd runs it: it stays with no call, and a launch restarts it through launchd
        self.warm: set[str] = set()  # voices loaded since this server started
        self.empty_since = time.time()
        self.registering = 0
        self.tasks: list[asyncio.Task] = []
        self.stop = asyncio.Event()
        self.handing_over = False
        self.inflight = 0
        self.answerers: dict[str, asyncio.Task] = {}  # call id -> the task running Claude for its turns
        self.ears_factory = None  # a test's stand-in for talk_ears.Ears(on_utterance, on_silence, on_level)

    def open_count(self) -> int:
        return self.registering + sum(1 for c in self.calls.values() if not c.ended)

    def add(self, call: Call, call_id: str | None = None, token: str | None = None,
            stage_url: str | None = None) -> Call:
        call.id = call_id or call.id or new_call_id()
        call.token = token or call.token or secrets.token_urlsafe(24)
        call.stage_url = stage_url if stage_url is not None else call.stage_url
        own = call.speech_pool
        call.speech_pool = self.speech.lane(lambda: 1 if self.floor == call.id else 2)
        call.listen_pool = self.speech.lane(lambda: 0)
        call.ack_pool = self.speech.lane(lambda: 5)  # behind every call's answers
        own.shutdown(wait=False)
        self.calls[call.id] = call
        call.wake = lambda c=call: self.wake(c)
        return call

    # -- Claude answers a note no session owns (talk_answerer.py) --------------------------------------------

    def wake(self, call: Call) -> None:
        """A turn was offered on `call`: when no session owns the note, Claude is run for it. One run at a time for a
        call; a turn sent meanwhile is picked up when the run ends."""
        if not call.self_answered or call.ended or self.handing_over or self.stop.is_set():
            return
        task = self.answerers.get(call.id)
        if task is not None and not task.done():
            return
        self.answerers[call.id] = asyncio.get_running_loop().create_task(self.answer_turns(call))

    async def answer_turns(self, call: Call) -> None:
        try:
            while not call.ended and not self.handing_over:
                event = await call.turns.next(timeout=0)
                if event is None or event["type"] != "turn":
                    break
                call.collected()
                self.save_state(call)
                try:
                    answered = await self.run_turn(call, event)
                except Exception as err:  # noqa: BLE001 - said on the page, never a turn that is worked on for ever
                    traceback.print_exc()
                    answered = call.turns.reply_state(event["id"]) == "answered" or self.not_picked(
                        call, event, f"answering failed: {type(err).__name__}: {err}")
                if not answered:
                    break  # not picked up: the page offers Send again; nothing is retried by itself
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            traceback.print_exc()
            say(f"talk: call {call.id}: answering failed: {type(err).__name__}: {err}")

    def not_picked(self, call: Call, event: dict, why: str, card: dict | None = None) -> bool:
        """The run gave no answer: the turn is waiting again and counts as not picked up at once, with the reason. A turn
        the user has since replaced or taken back is not offered again: True, so the one that stands is answered."""
        turns = call.turns
        if turns.reply_state(event["id"]) in ("superseded", "cancelled"):
            turns.accept_reply(event["id"], final=True)
            say(f"talk: call {call.id}: a turn replaced meanwhile ended with no answer: {why}")
            call.changed()
            self.save_state(call)
            return True
        turns.put_back(event)
        turns.offered_at = turns.clock() - STALLED_AFTER - 1
        turns.last_activity = float("-inf")
        call.not_picked = why
        call.account_card = card   # the account is full: the page offers another, and the person's words stay as the turn
        say(f"talk: call {call.id}: not picked up: {why}")
        note_event(call, "turn.not_picked", turn=event.get("id"), why=why)
        call.changed()
        self.save_state(call)
        return False

    async def run_turn(self, call: Call, event: dict) -> bool:
        """One turn: run Claude for it and put its answer in the call. True when an answer was shown."""
        turn_id, said = event["id"], event["said"]
        words = talk_answerer.said_text(said)
        if not words:
            call.turns.accept_reply(turn_id, final=True)
            return True
        if call.persona:
            return await self.run_persona_turn(call, event, words)
        asked = any(line.get("refine") for line in said)
        refine = asked or call.refining
        folders = talk_answerer.project_folders()
        message = talk_answerer.refine_message(words, folders) if asked else words
        cwd = Path(call.work_dir or call.args.code or talk_answerer.home_dir(DATA_DIR))
        if not cwd.is_dir():
            return self.not_picked(call, event, f"the note's folder is gone: {cwd}")
        call.work_dir = cwd
        account = call.account or os.environ.get("CLAUDE_CONFIG_DIR") or None
        argv = talk_answerer.claude_command()
        stage, stage_changed = call.tell_stage("answerer_told")

        meeting = call.meeting_for(turn_id)  # asked in a meeting: the answerer is told the notes and the last 15 minutes

        def plan_for(session, text):
            if meeting:
                text = talk_answerer.meeting_message(text, meeting)
            return talk_answerer.plan(call.id, session, words, cwd, refine=refine, message=text, account=account,
                                      voice_only=stage == STAGE_NONE, stage_back=stage_changed and stage == STAGE_AVAILABLE,
                                      meeting=bool(meeting))

        # A run an earlier server started for this very turn and did not finish is followed, never started again (talk_answerer.py).
        run_dir = (call.note_dir or call.out_dir) / "run"
        held = talk_answerer.held_run(run_dir)
        if held is not None and held.record.get("turn") != turn_id:
            # A run whose turn is answered, taken back or replaced. One still going is ended: two runs must not work at once.
            await asyncio.get_running_loop().run_in_executor(None, talk_answerer.stop, held)
            talk_answerer.clear(run_dir)
            held = None
        said_texts = [str(line.get("text") or "").strip() for line in said if line.get("who") in (None, "you")]
        extra, restarted = [], False
        call.not_picked = None
        call.changed()
        if held is None:
            full = await self.account_full(call, account)
            if full:
                return self.not_picked(call, event, f"{full['account']} is full", card=full)
            if call.account_card:
                call.account_card = None
            if not talk_answerer.command_found(argv):
                return self.not_picked(call, event, f"{argv[0]} was not found: set TALK_CLAUDE_COMMAND to the command that starts Claude")
            plan = plan_for(call.session_id, message)
            plan.run_dir, plan.turn, plan.said = run_dir, turn_id, said_texts
            if plan.first:
                await self.prepare_folder(call, cwd, plan.env)
            try:
                held = talk_answerer.begin(plan, run_dir)
            except OSError as err:
                return self.not_picked(call, event, f"{argv[0]} did not start: {err.strerror or err}")
            note_event(call, "claude.start", turn=turn_id, pid=held.record.get("pid"), session=plan.session)
        else:
            note_event(call, "claude.follow", turn=turn_id, pid=held.record.get("pid"), session=held.record.get("session"))  # words added after the run began: the run answers its own, the rest is the next turn
            known = [t.strip() for t in held.record.get("said") or []]
            extra = [line for line in said if line.get("who") in (None, "you") and str(line.get("text") or "").strip() not in known]
            own = [line for line in said if line not in extra]
            if own:  # what is run again when this run was cut off is its own words, never the ones that get a turn after it
                words = talk_answerer.said_text(own)
                message = talk_answerer.refine_message(words, folders) if any(line.get("refine") for line in own) else words
            else:
                extra = []
        follow = lambda: talk_answerer.follow(  # noqa: E731
            held, on_status=lambda w: call.add_status(w), on_alive=call.turns.note_activity,
            cancelled=lambda: turn_id in call.turns.cancelled_ids)
        result = await follow()
        if result.died and turn_id not in call.turns.cancelled_ids:  # cut off: one more run of the same session, never from scratch
            if held.record.get("retried"):
                talk_answerer.clear(run_dir)
                return self.not_picked(call, event, "Claude's run was cut off twice by a restart and is not run again by itself: "
                                                    "open the note's session to see what it did, then send again")
            if not held.record.get("session"):
                talk_answerer.clear(run_dir)
                return self.not_picked(call, event, "Claude's run was cut off before it had a session to continue")
            again = plan_for(held.record["session"], talk_answerer.CONTINUE_MESSAGE + message)
            again.run_dir, again.turn, again.said, again.retried = run_dir, turn_id, said_texts, True
            say(f"talk: call {call.id}: Claude's run was cut off; running it once more with --resume {again.session}")
            try:
                held = talk_answerer.begin(again, run_dir)
            except OSError as err:
                return self.not_picked(call, event, f"{argv[0]} did not start: {err.strerror or err}")
            restarted = True
            note_event(call, "claude.retry", turn=turn_id, pid=held.record.get("pid"), session=again.session)
            result = await follow()
        note_event(call, "claude.done", turn=turn_id, session=result.session, error=result.error,
                   died=result.died or None, words=len(result.text.split()),
                   secs=round(time.time() - float(held.record.get("started") or time.time())))
        if result.session and not result.error:  # a run that failed leaves no session worth resuming
            call.session_id, call.account = result.session, account
        if turn_id in call.turns.cancelled_ids:  # the user took the turn back while Claude worked: the answer is dropped
            talk_answerer.clear(run_dir)
            call.turns.accept_reply(turn_id, final=True)
            self.save_state(call)
            return True
        if result.error:
            talk_answerer.clear(run_dir)
            card = await self.account_full(call, account, limit=True) if result.limit else None
            return self.not_picked(call, event, result.error, card=card)
        state = call.turns.reply_state(turn_id)
        text = (talk_answerer.RESTARTED_NOTE + " " if restarted else "") + result.text
        prompt, around = talk_answerer.split_prompt(text)
        superseded = None
        if state == "superseded":
            superseded = "correction"
        elif (call.turns.pending_id and call.turns.pending_id != turn_id) or call.added_to_since(turn_id) or extra:
            superseded = "addition"  # the person said more meanwhile: this answer is kept, the next covers the addition
        if superseded:
            entry = await call.answer(prompt or text, superseded=superseded)
        elif prompt:
            def taken():
                talk_answerer.clear(run_dir)
                call.turns.accept_reply(turn_id, final=True)
                self.save_state(call)

            entry = await call.answer_prompt(prompt, around, taken)
        else:
            entry = await call.answer_turn(turn_id, text)
            if entry and call.kind == "dictated" and not call.refining:  # a question card of a refine is no conversation
                call.kind = "talked"
        talk_answerer.clear(run_dir)  # the answer is in the call: the run's files are of no use
        if not entry:
            return self.not_picked(call, event, "Claude's answer had no words to show")
        call.turns.accept_reply(turn_id, final=True)
        if extra:  # said while the run was cut over by a restart: a turn of its own, answered next
            rest_id = f"{turn_id}r"
            for e, line in call.said_lines.items():
                if line in extra:
                    call.turn_of[e] = rest_id
            call.turns.offer(rest_id, extra)
        self.save_state(call)
        await call.stage_settled()
        return True

    async def account_full(self, call: Call, account: str | None, limit: bool = False) -> dict | None:
        """The card to show when the account this note runs on is full, else None. `limit`: a run just failed on the account's
        usage limit, so the card is made whatever the reading says (a reading that lags). A fresh reading is taken, never the cache.
        With one account on the machine there is nothing to offer and the run fails as any run does."""
        rows = await talk_accounts.read(fresh=True)
        row = talk_accounts.of_folder(rows, account) if account else next((r for r in rows if r["default"]), None)
        if row is None or not (limit or row["full"]):
            return None
        return talk_accounts.card(rows, row, "limit" if limit else "full")

    async def prepare_folder(self, call: Call, cwd: Path, env: dict) -> None:
        """Before Claude first runs in a note's folder: the machine's folder command (TALK_FOLDER_COMMAND) is run for it, when
        the folder is Talk's own home or a project folder Talk offers. It never holds a note up: a failure is only said."""
        if not talk_answerer.folder_command() or not talk_answerer.folder_offered(cwd, talk_answerer.home_dir(DATA_DIR)):
            return
        why = await asyncio.get_running_loop().run_in_executor(None, talk_answerer.prepare_folder, cwd, env)
        if why:
            say(f"talk: call {call.id}: the folder command did not finish for {cwd}: {why}")

    async def run_persona_turn(self, call: Call, event: dict, words: str) -> bool:
        """One turn of a note a persona answers: its words are posted to the persona's service (talk_personas.py) and the
        answer is shown as plain words, with its sources and what the persona kept. True when an answer was shown."""
        turn_id = event["id"]
        name = call.persona_name or call.persona
        persona = talk_personas.find(call.persona)
        if persona is None:
            return self.not_picked(call, event, f"{name} is not set up on this computer: TALK_PERSONAS names the personas")
        call.not_picked = None
        call.changed()
        result = await talk_personas.ask(
            persona, words, thread=call.id, turn=f"{call.id}:{turn_id}", asker=call.asker,
            on_status=lambda w: call.add_status(w), on_alive=call.turns.note_activity,
            cancelled=lambda: turn_id in call.turns.cancelled_ids, meeting=call.meeting_for(turn_id))
        if turn_id in call.turns.cancelled_ids:  # the user took the turn back while the persona worked: the answer is dropped
            call.turns.accept_reply(turn_id, final=True)
            self.save_state(call)
            return True
        if result.error:
            return self.not_picked(call, event, f"{name} did not answer: {result.error}")
        extra = {k: v for k, v in (("sources", result.sources), ("stored", result.stored)) if v}
        superseded = None
        if call.turns.reply_state(turn_id) == "superseded":
            superseded = "correction"
        elif (call.turns.pending_id and call.turns.pending_id != turn_id) or call.added_to_since(turn_id):
            superseded = "addition"  # the person said more meanwhile: this answer is kept, the next covers the addition
        if result.ask and not superseded:
            extra["ask"] = result.ask
        entry = await call.answer_turn(turn_id, result.text, plain=True, superseded=superseded, **extra)
        if not entry:
            return self.not_picked(call, event, f"{name}'s answer had no words to show")
        if call.kind == "dictated" and not superseded:
            call.kind = "talked"
        call.turns.accept_reply(turn_id, final=True)
        self.save_state(call)
        return True

    def by_token(self, token: str) -> Call | None:
        if not token:
            return None
        return next((c for c in self.calls.values() if same(token, c.token)), None)

    def is_server(self, token: str) -> bool:
        return bool(token) and same(token, self.token)

    def take_floor(self, call: Call, heard=None) -> int:
        """`call` is where the user talks now. `heard` is the answer whose playing took the floor."""
        if self.floor != call.id:
            self.floor, self.floor_n = call.id, self.floor_n + 1
        if isinstance(heard, int) and not isinstance(heard, bool) and heard > call.heard_upto:
            call.heard_upto = heard
        return self.floor_n

    def summary(self, call: Call) -> dict:
        return {"id": call.id, "topic": call.name(), "ended": bool(call.ended),
                "working": call.turns.working and not call.ended,
                "stalled": call.turns.stalled and not call.ended,
                "unheard": sum(1 for e in call.entries if e["who"] == "claude" and e["id"] > call.heard_upto),
                "floor": self.floor == call.id, "started": call.started,
                "last_at": call.entries[-1].get("at", call.started) if call.entries else call.started}

    def summaries(self) -> list[dict]:
        return sorted((self.summary(c) for c in self.calls.values()), key=lambda s: s["started"])

    def stamp(self, call: Call) -> tuple[str, list[dict]]:
        """The page's version of its state, which also moves when the floor or another call changes."""
        others = [s for s in self.summaries() if s["id"] != call.id]
        sig = hashlib.sha1(json.dumps([others, self.floor, self.floor_n, call.player_now(), call.turns.stalled]).encode()).hexdigest()[:8]
        return f"{call.version}.{sig}", others

    def view(self, call: Call) -> dict:
        v, others = self.stamp(call)
        return {**call.view(), "v": v, "floor_call": self.floor, "floor_n": self.floor_n, "calls": others,
                "now": time.time(), "player": call.player_now()}

    def write_call_file(self, call: Call) -> None:
        talk_files.write_private(talk_files.call_file(call.id), {
            "port": self.port, "token": call.token, "call": call.id, "path": f"/c/{call.id}", "pid": os.getpid(),
            "out": str(call.out_dir), "stage_sid": call.stage_sid, "format": talk_files.CALL_FORMAT})

    def save_state(self, call: Call, force: bool = False) -> None:
        """Write the call's state file when anything in it has changed since it was last written."""
        key = (call.version, call.turns.state_key(), call.owner_session, call.heard_upto, bool(call.last_seen),
               self.floor == call.id, self.floor_n, call.ended, len(call.picks), call.field, call.kind, call.prompt,
               call.session_id)
        if key == call.saved_key and not force:
            return
        try:
            snapshot = {**call.snapshot(), "floor": self.floor == call.id, "floor_n": self.floor_n}
            talk_files.write_private(talk_files.state_file(call.id), snapshot)
            if call.note_dir is not None:  # the record that stays after the call is closed: no token in it
                talk_notes.write(call.note_dir.parent, call.note_dir.name, call.note_json(), snapshot)
        except (RuntimeError, OSError, TypeError, ValueError) as err:
            say(f"talk: call {call.id}: its state was not saved: {err}")
            return
        call.saved_key = key

    def save_calls(self) -> None:
        for call in list(self.calls.values()):
            self.save_state(call)

    def adopt(self, call: Call, state: dict) -> Call:
        """Carry on a call a previous server on this port left open: same id, token, record and stage."""
        if call.note_dir is None:  # opened by code from before notes: it becomes one from here on
            call.note_dir = talk_notes.note_dir(DATA_DIR / "notes", call.id)
        self.add(call, call.id, call.token, call.stage_url)
        if call.self_answered and not call.ended:
            call.reoffer_open()
            call.wake()
        if state.get("floor"):
            self.floor = call.id
        self.floor_n = max(self.floor_n, int(state.get("floor_n") or 0))
        self.write_call_file(call)
        if call.ended:
            # An ended call whose page may still read its record: kept for the rest of its linger, and its
            # page gets a fresh PAGE_GONE_S to come back.
            talk_files.mark_ended(talk_files.call_file(call.id), os.getpid())
            call.last_seen = time.time()
        self.save_state(call, force=True)
        self.keep(call)
        loop = asyncio.get_running_loop()
        if call.live_revive:
            call.live_hold(call.live_revive["text"], call.live_revive.get("interrupted"))
            call.live_revive = None
        for entry in call.unspoken():
            entry.update(speech="pending", speech_started=None, speech_estimate=None)
            background(call.speak(entry), loop)
        say(f"talk: call {call.id} carried over{' (ended, kept for its page)' if call.ended else ''}: {call.topic}")
        note_event(call, "server.carried", pid=os.getpid(), entries=len(call.entries),
                   page_seen_ago=round(time.time() - call.last_seen) if call.last_seen else None)
        return call

    async def hand_over(self) -> None:
        """Stop taking requests, let the ones running finish, and leave every open call's state for the
        next server on this port. Nothing is ended: the call goes on when that server starts."""
        self.handing_over = True
        for task in list(self.answerers.values()):
            task.cancel()  # a run in progress ends with this server; the next one runs the turn again (reoffer_open)
        for call in self.calls.values():
            if not call.ended:
                call.turns.suspend()
        deadline = time.time() + HANDOVER_S
        while self.inflight and time.time() < deadline:
            await asyncio.sleep(0.05)
        for call in list(self.calls.values()):
            self.save_state(call, force=True)

    def write_files(self) -> None:
        """This server's file and its calls' files, written again whenever one is missing or names
        another process: the session and the launch find the server only through them."""
        mine = os.getpid()
        if (talk_files.read(talk_files.server_file(self.port)) or {}).get("pid") != mine:
            talk_files.write_private(talk_files.server_file(self.port), {
                "port": self.port, "token": self.token, "pid": mine, "code": self.code,
                "activity_script": str(SKILL_DIR / "talk_activity.py")})
        for call in list(self.calls.values()):
            if not call.ended and (talk_files.read(talk_files.call_file(call.id)) or {}).get("pid") != mine:
                self.write_call_file(call)

    def keep(self, call: Call) -> None:
        """Watch a call until it closes, then let it go. A call still open when the server stops is
        left for the next one."""
        async def run():
            await watch(call)
            if call.ended:
                await self.close(call)
        self.tasks.append(asyncio.get_running_loop().create_task(run()))

    async def close(self, call: Call) -> None:
        if self.calls.get(call.id) is not call:
            return
        if self.handing_over:
            return  # the server is going: an ended call its page may still read is carried to the next one
        # A doorbell already waiting gets the end at once; a few seconds more cover one re-arming now.
        # A session still answering a turn is not at its doorbell: its reply (refused with the transcript)
        # or its next doorbell is how it learns of the end, so the call is kept for that, for END_GRACE_S.
        try:
            await asyncio.wait_for(call.turns.end_collected.wait(), END_COLLECT_S)
        except asyncio.TimeoutError:
            if call.turns.open_ids and not self.handing_over:
                try:
                    await asyncio.wait_for(call.turns.end_collected.wait(), END_GRACE_S)
                except asyncio.TimeoutError:
                    pass
        answering = self.answerers.get(call.id)
        if answering is not None and not answering.done():
            # Claude is still on a turn sent before the end: its answer belongs in the note, so the call is let go after it.
            await asyncio.wait({answering})
            if self.handing_over:
                return
        self.save_state(call, force=True)  # the note's last word: closing the call never removes its folder
        self.calls.pop(call.id, None)
        self.gone_tokens.add(call.token)
        self.gone_transcripts[call.token] = str(call.transcript)
        if self.floor == call.id:
            self.floor = None
        talk_files.remove_if_pid(talk_files.call_file(call.id), os.getpid())
        talk_files.remove_if_pid(talk_files.state_file(call.id), os.getpid())
        for pool in (call.speech_pool, call.listen_pool, call.stage_pool, call.reply_pool):
            pool.shutdown(wait=False, cancel_futures=True)
        if not self.calls:
            self.empty_since = time.time()
        if call.stage_sid:
            try:
                await asyncio.get_running_loop().run_in_executor(None, stage_mod.wc.finish_session, call.stage_sid)
            except stage_mod.DAEMON_ERRORS as err:
                say(f"talk: call {call.id}: its stage {call.stage_slug} was not ended: {err}")
        say(f"talk: call {call.id} closed; {len(self.calls)} open")


def build_app(server: Server):
    from aiohttp import web

    def token_of(request) -> str:
        return request.headers.get("X-Talk-Token", "")

    def call_of(request) -> Call | None:
        return server.by_token(token_of(request))

    def forbidden():
        return web.json_response({"error": "forbidden"}, status=403)

    def refused(request):
        """A request no open call takes: 410 for a call that has closed since, else 403."""
        if token_of(request) in server.gone_tokens:
            return web.json_response({"error": "the call has ended",
                                      "transcript": server.gone_transcripts.get(token_of(request), "")}, status=410)
        return forbidden()

    async def read_json(request, default=None):
        """The request's JSON body. A body that is not JSON is a 400 for the caller, never a 500 traceback;
        with `default`, an empty or unreadable body is that instead."""
        try:
            return await request.json()
        except (ValueError, UnicodeDecodeError):
            if default is not None:
                return default
            raise web.HTTPBadRequest(text=json.dumps({"error": "the body is not valid JSON"}),
                                     content_type="application/json") from None

    def parse_wait(raw: str) -> float:
        """A doorbell's wait, 0 to 60 s. Not a finite number (abc, nan, inf) is a 400: a nan would hang it."""
        try:
            wait = float(raw)
        except ValueError:
            wait = float("nan")
        if wait != wait or wait in (float("inf"), float("-inf")):
            raise web.HTTPBadRequest(text=json.dumps({"error": f"wait must be a number of seconds, not {raw!r}"}),
                                     content_type="application/json")
        return min(max(wait, 0.0), 60.0)

    def by_link(request) -> Call | None:
        return server.calls.get(request.match_info.get("call", ""))

    peer = talk_peer.from_env(DATA_DIR / "peer_notes.json")   # the gateway's other server; None unless TALK_PEER_URL is set

    def may_list(request) -> bool:
        """The list of calls is for whoever has opened one of them: that page set the cookie. A gateway on this machine
        (a request of its own, straight from here, saying so) lists them too."""
        return (same(request.cookies.get(HOME_COOKIE, ""), server.home_key)
                or call_of(request) is not None or server.is_server(token_of(request))
                or (request.headers.get(talk_peer.GATEWAY_HEADER) == "1" and direct(request)))

    @web.middleware
    async def handover_gate(request, handler):
        if server.handing_over:
            return web.json_response({"error": "the talk server is restarting; try again in a moment"}, status=503)
        server.inflight += 1
        try:
            return await handler(request)
        finally:
            server.inflight -= 1

    @web.middleware
    async def owner_gate(request, handler):
        """A request that came through the proxy passes only for a login the setting lists, by the proxy's signed
        identity (talk_gate.py). Not set: no gate. A request straight from this machine is not asked."""
        if talk_gate.enabled() and not direct(request) and not talk_gate.admits(request.headers):
            return web.json_response({"error": "this login may not use talk here"}, status=403)
        return await handler(request)

    def owns(note_id: str) -> bool:
        """This server holds the call, or keeps the note's folder. An id of another shape is no one's: main answers it."""
        if not re.fullmatch(r"[\w-]+", note_id):
            return True
        return note_id in server.calls or talk_notes.note_dir(DATA_DIR / "notes", note_id).is_dir()

    @web.middleware
    async def peer_gate(request, handler):
        """The gateway: what main cannot serve because the call or note belongs to the peer goes there, after main's own
        gate (owner_gate, before this) has admitted it. Pages, static files and the lists are always main's own."""
        if peer is None:
            return await handler(request)
        path, parts = request.path, request.path.split("/")
        if len(parts) > 2 and parts[1] in ("c", "n") and parts[2]:
            if not owns(parts[2]) and (parts[1] == "c" or may_open(request)):
                return await peer.forward(request)
        elif path.startswith("/api/notes/") and len(parts) == 4:
            if not owns(parts[3]) and may_open(request):
                return await peer.forward(request)
        elif path == "/api/start" and request.method == "POST":
            if may_open(request) and request.headers.get("X-Talk-Page") == "1":
                raw = await request.read()
                try:
                    body = json.loads(raw) if raw else {}
                except (ValueError, UnicodeDecodeError):
                    body = {}
                named = body.get("machine") if isinstance(body, dict) else None
                if named and isinstance(named, str) and named != machine_name():
                    if named != peer.name:
                        return web.json_response({"error": f"no machine {named[:40]!r}"}, status=400)
                    return await peer.forward(request, raw)
        elif path.startswith("/api/") and not any(path == p or path.startswith(p + "/") for p in talk_peer.LOCAL_API):
            tok = token_of(request)
            if tok and not (server.by_token(tok) or server.is_server(tok) or tok in server.gone_tokens):
                return await peer.forward(request)   # a call this server never had: the peer's
            note = request.query.get("note")
            if path == "/api/heard" and note and not owns(note) and may_open(request):
                return await peer.forward(request)
        return await handler(request)

    async def machines(request):
        """The machines a new note may run on, each with the personas it offers: a persona is set up on one machine
        only (the Mac's Mandy), so the page lists the assistants of the machine picked."""
        if not may_open(request):
            return forbidden()
        own = [p.public() for p in await talk_personas.cards()]
        rows = [{"name": machine_name(), "here": True, "up": True, "personas": own,
                 "accounts": talk_accounts.public(await talk_accounts.read())}]
        if peer is not None:
            up = await peer.up()
            rows.append({"name": peer.name, "here": False, "up": up, "personas": await peer.personas() if up else [],
                         "accounts": await peer.accounts() if up else []})
        return web.json_response({"machines": rows})

    async def account_switch(request):
        """POST {account: <name>}: the person pressed the button of the card, so this note goes on in that account. Its session
        resumes there (every account's projects folder is one), the held turn runs again without being said again, and the header
        names the new account. A name this machine does not list is 400; a full account, or a note that has no account (a
        persona's, or one a session owns), is 409. Nothing calls this by itself."""
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.persona or not call.self_answered:
            return web.json_response({"error": "this note has no Claude account to change"}, status=409)
        body = await read_json(request)
        name = str(body.get("account") or "") if isinstance(body, dict) else ""
        chosen = next((a for a in await talk_accounts.read(fresh=True) if a["name"] == name), None)
        if chosen is None:
            return web.json_response({"error": f"no account {name[:40]!r} is set up here"}, status=400)
        if chosen["full"]:
            return web.json_response({"error": f"{chosen['name']} is full until {talk_accounts.until(chosen)}. Pick another account."}, status=409)
        call.account, call.account_name, call.account_card, call.not_picked = chosen["config_dir"], chosen["name"], None, None
        note_event(call, "account.switched", to=chosen["name"])
        call.changed()
        server.save_state(call, force=True)
        server.wake(call)   # the turn held for the full account is picked up again, on this one
        return web.json_response({"account": chosen["name"]})

    async def accounts_list(request):
        """The Claude accounts this server offers a new note, with their use of the week: what a gateway asks for to list
        them on its own start page. Empty with one account."""
        if not may_open(request):
            return forbidden()
        return web.json_response({"accounts": talk_accounts.public(await talk_accounts.read())})

    async def personas_list(request):
        """The personas this server offers a new note: what a gateway asks for to list them on its own start page."""
        if not may_open(request):
            return forbidden()
        return web.json_response({"personas": [p.public() for p in await talk_personas.cards()]})

    async def gone(request):
        return web.Response(text=GONE_PAGE, status=404, content_type="text/html", headers={"Cache-Control": "no-store"})

    def direct(request) -> bool:
        """The request came straight to this port from this machine, not through a proxy that forwards another
        machine's (a proxy adds a forwarded-for header)."""
        peer = request.transport.get_extra_info("peername") if request.transport else None
        host = peer[0] if peer else ""
        forwarded = any(request.headers.get(h) for h in ("X-Forwarded-For", "Forwarded", "X-Forwarded-Host"))
        return host in ("127.0.0.1", "::1") and not forwarded

    def may_open(request) -> bool:
        """The idle page, the Notes page and the route that starts a call. The one place that says who may: the
        browser on this machine, or one that has opened a call page here (its cookie). With owner logins listed
        (talk_gate.py) the cookie is not enough: the proxy's signed login decides, in `owner_gate`."""
        if talk_gate.enabled():  # owner_gate has let in only this machine's own requests and the listed logins
            return True
        return may_list(request) or direct(request)

    def locked():
        return web.Response(text=HOME_LOCKED, status=404, content_type="text/html", headers={"Cache-Control": "no-store"})

    def with_cookie(resp):
        resp.set_cookie(HOME_COOKIE, server.home_key, max_age=30 * 86400, httponly=True, samesite="Lax", path="/")
        return resp

    def page_config(**own) -> dict:
        """What every page of the app knows before it asks: the speech settings, never a call."""
        return {"topic": "", "token": "", "call": "", "stageUrl": None, "language": "auto",
                "languages": list(speech.LANGUAGES), "engine": speech.name(wait=False), "voice": speech.default_voice(wait=False),
                "voices": speech.voices(wait=False), "talker": talker.enabled(), "machine": machine_name(),
                "account": talk_account.view(), **own}

    def page_html(config: dict, stage_url: str | None = None, app: str = "") -> str:
        """`app` is the persona the address is for: the page is then that persona's app, by its name and icon."""
        html = PAGE.replace("__PRECONNECT__", stage_preconnect(stage_url)).replace("__CONFIG__", script_json(config))
        if app:
            html = html.replace("/static/apple-touch-icon.png", "/static/persona-apple-touch-icon.png").replace(
                "/static/manifest.webmanifest", f"/app/{app}.webmanifest").replace(
                "<title>Talk</title>", f"<title>{html_escape(config.get('app') or app)}</title>")
        return html

    async def personas_config(chosen: str = "") -> dict:
        """The personas a new note may be answered by, each with its card as its service gives it now (asked when
        the page is built, never polled), and the one the address chose. None is set up: nothing is added to the page."""
        listed = [p.public() for p in await talk_personas.cards()]
        if not listed:
            return {"personaMissing": chosen} if chosen else {}
        known = next((p for p in listed if p["id"] == chosen), None)
        return {"personas": listed, **({"persona": chosen} if known else {"personaMissing": chosen} if chosen else {})}

    async def home(request):
        """The page with no call: nothing starts until the first press of the microphone or a typed Send. `/p/<id>` is
        the same page with that persona chosen to answer the note the first press makes."""
        if not may_open(request):
            return locked()
        app = host_persona(request.host)
        last = resumable(request, app)
        if last is not None:  # coming back to Talk (the app's icon, the address) opens the note left open; ?new=1 starts one
            raise web.HTTPFound(f"/c/{last.id}")
        chosen = str(request.match_info.get("persona") or app).lower()
        personas = await personas_config(chosen)
        if app:
            personas["app"] = next((p["name"] for p in personas.get("personas", []) if p["id"] == app), app.title())
        config = page_config(idle=True, kind="dictated", topic=DEFAULT_TOPIC, notes="/notes", **personas)
        return with_cookie(web.Response(text=page_html(config, app=app), content_type="text/html",
                                        headers={"Cache-Control": "no-store"}))

    def resumable(request, app) -> Call | None:
        """The note this browser had open last, when Talk's plain address is opened again and that note is still open here:
        not for `?new=1` (New session), not for `/p/<id>` (a persona picked by hand), not for a note of another persona's app."""
        if request.query.get("new") or request.match_info.get("persona"):
            return None
        call = server.calls.get(request.cookies.get(LAST_COOKIE, ""))
        if call is None or call.ended or (call.persona or "") != (app or ""):
            return None
        return call

    async def app_manifest(request):
        """A persona's own app: Talk's manifest under the persona's name and icon, for a home screen link to its address."""
        persona = talk_personas.find(str(request.match_info["persona"]).lower())
        if persona is None:
            return web.Response(status=404)
        card = next((p for p in await talk_personas.cards() if p.id == persona.id), persona)
        name = card.name or persona.id.title()
        manifest = {**json.loads(STATIC["manifest.webmanifest"]), "name": name, "short_name": name,
                    "description": card.about or f"Ask {name}.", "background_color": "#6d48dd", "theme_color": "#6d48dd",
                    "icons": [{"src": "/static/persona-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                              {"src": "/static/persona-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                              {"src": "/static/persona-maskable-512.png", "sizes": "512x512", "type": "image/png",
                               "purpose": "maskable"}]}
        return web.json_response(manifest, content_type="application/manifest+json")

    def asker_of(request) -> str:
        """Who a persona is told is asking: the login the proxy vouches for, else this machine's user."""
        login = talk_gate.proven_login(request.headers, talk_gate.read_key()) if talk_gate.enabled() else ""
        if login:
            return login
        try:
            return getpass.getuser()
        except (KeyError, OSError):
            return ""

    async def notes_page(request):
        if not may_open(request):
            return locked()
        return with_cookie(web.Response(text=NOTES_PAGE, content_type="text/html", headers={"Cache-Control": "no-store"}))

    def note_row(note: dict) -> dict:
        """A note as the list says it: from the call itself while the server holds it open, else from its folder.
        A folder that says open with no call on this server behind it is a call that was cut off: it is ended."""
        live = server.calls.get(note.get("id", ""))
        if live is not None and live.note_dir is not None:
            note = live.note_json()
        row = {k: note.get(k) for k in ("id", "kind", "title", "first_words", "started", "updated", "state", "ended",
                                        "session", "folder", "has_prompt", "persona")}
        if live is not None and not live.ended:
            summary = server.summary(live)
            row["call"] = {k: summary[k] for k in ("unheard", "working", "stalled", "floor")}
        elif row["state"] == "open":
            row.update(state="ended", ended=row["ended"] or "the server stopped")
        row["attach"] = attach_line(row["session"], row.get("folder"))
        return row

    async def notes_list(request):
        if not may_open(request):
            return forbidden()
        loop = asyncio.get_running_loop()
        found = await loop.run_in_executor(None, talk_notes.scan, DATA_DIR / "notes")
        rows = [note_row(n) for n in found]
        if peer is not None:   # a gateway lists the peer's notes beside its own, newest first; else each computer lists its own
            rows = [{**r, "machine": machine_name()} for r in rows] + await peer.note_rows()
            rows.sort(key=lambda r: (float(r.get("updated") or 0), r.get("id") or ""), reverse=True)
        return web.json_response({"notes": rows, "other": os.environ.get("TALK_OTHER_NOTES_URL") or None})

    async def note_get(request):
        """One note, whole: its row, its entries, the words not sent, its prompt, and the text to copy."""
        if not may_open(request):
            return forbidden()
        note_id = request.match_info["id"]
        live = server.calls.get(note_id)
        loop = asyncio.get_running_loop()
        if live is not None and live.note_dir is not None:
            read = {"note": live.note_json(), "entries": list(live.entries), "field": live.field,
                    "prompt": live.prompt or "", "text": talk_notes.plain_text(live.topic, live.entries, live.field)}
        else:
            read = await loop.run_in_executor(None, talk_notes.read, DATA_DIR / "notes", note_id)
        if read is None:
            return web.json_response({"error": "no such note"}, status=404)
        return web.json_response({**read, "note": note_row(read["note"])})

    async def note_page(request):
        """A past note: the call page with nothing to say to, its conversation drawn from its folder. A note whose
        call is still open is that call's page."""
        if not may_open(request):
            return locked()
        note_id = request.match_info["id"]
        live = server.calls.get(note_id)
        if live is not None and not live.ended:
            raise web.HTTPFound(f"/c/{note_id}")
        loop = asyncio.get_running_loop()
        read = await loop.run_in_executor(None, talk_notes.read, DATA_DIR / "notes", note_id)
        if read is None:
            return await gone(request)
        row = note_row(read["note"])
        config = page_config(readonly=True, note=row, topic=row["first_words"] or row["title"] or ("Session" if row["kind"] == "talked" else "Note"), kind=row["kind"], notes="/notes")
        return with_cookie(web.Response(text=page_html(config), content_type="text/html",
                                        headers={"Cache-Control": "no-store"}))

    async def start_call(request):
        """The first press of the microphone, or a typed Send, on the page with no call: make the call, with no Claude
        session behind it and no stage until a board needs one. The custom header keeps another site's form from
        making calls: a browser sends it only from this page's own script."""
        if not may_open(request) or request.headers.get("X-Talk-Page") != "1":
            return forbidden()
        # Read whatever the body holds: the gateway has already read it once (to see the machine named), which leaves can_read_body False.
        body = await read_json(request, {})
        body = body if isinstance(body, dict) else {}
        language = str(body.get("language") or "auto")
        persona, voice = None, body.get("voice") or None
        if body.get("persona"):
            # The page names a persona by its id only, and only one the setting lists is taken: a page never gives an address.
            found = talk_personas.find(str(body["persona"]))
            if found is None:
                return web.json_response({"error": f"no persona {str(body['persona'])[:40]!r} is set up here"}, status=400)
            persona = await talk_personas.card(found)
            if not persona.available:
                return web.json_response({"error": f"{persona.name} cannot answer now: {persona.why}"}, status=409)
            if persona.voice and any(v["id"] == persona.voice for v in speech.voices(wait=False)):
                voice = persona.voice   # the persona's own voice, when this engine has it
        chosen = None
        if body.get("account") and persona is None:
            # An account is named by its name only, and only one this machine lists is taken. A full one is refused: the person
            # picks another, nothing is picked for them.
            chosen = next((a for a in await talk_accounts.read() if a["name"] == str(body["account"])), None)
            if chosen is None:
                return web.json_response({"error": f"no account {str(body['account'])[:40]!r} is set up here"}, status=400)
            if chosen["full"]:
                return web.json_response({"error": f"{chosen['name']} is full until {talk_accounts.until(chosen)}. Pick another account."}, status=409)
        made = await make_note(language, voice, DEFAULT_TOPIC, "dictated", persona=persona, asker=asker_of(request))
        if isinstance(made, web.Response):
            return made
        call = made
        if chosen is not None:
            call.account, call.account_name = chosen["config_dir"], chosen["name"]
            server.save_state(call, force=True)
        if isinstance(body.get("page"), str) and isinstance(body.get("stage"), bool):
            call.report_stage(body["page"], body["stage"])  # the first turn may come before the page's first poll
        # The person who pressed the microphone is talking here now: this note holds the floor, so the poll of the page that made it
        # never finds another call holding it and stops the recording it has just begun.
        floor_n = server.take_floor(call)
        resp = web.json_response({"call": call.id, "token": call.token, "path": f"/c/{call.id}", "topic": call.topic,
                                  "voice": call.voice, "floor_n": floor_n, "persona": call.persona_view(),
                                  "account": call.account_name or None})
        # A note started on the home page never loads its own page (the address is only rewritten), so the browser is told here
        # which note it has open: Talk's address opens it again.
        resp.set_cookie(LAST_COOKIE, call.id, max_age=30 * 86400, httponly=True, samesite="Lax", path="/")
        return resp

    async def make_note(language: str, voice: str | None, topic: str, kind: str, folder: Path | None = None,
                        persona: talk_personas.Persona | None = None, asker: str = ""):
        """A call with no Claude session behind it, answered by Claude runs that Talk starts (talk_answerer.py).
        Returns the call, or the refusing response."""
        body = {"topic": topic, "kind": kind, "staged": False, "voice": voice, "page": True,
                "language": language if language in speech.LANGUAGES else "auto"}
        if folder is not None:
            body["code"] = str(folder)
        resp = await register_call(server, body)
        if resp.status != 200:
            return resp
        call = server.calls[json.loads(resp.text)["call"]]
        call.self_answered = True
        if folder is not None:
            call.work_dir = folder
        if persona is not None:
            call.persona, call.persona_name, call.asker = persona.id, persona.name or persona.id, asker
        server.save_state(call, force=True)
        return call

    async def start_work(request):
        """Start work from a refined prompt: a new note in a project folder, with the prompt as its first turn. With no
        folder named, the folders the prompt names are offered as a card (a single match is taken); the answer is
        a name from that same list, so a page never makes Claude run in a folder Talk did not offer."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request, {}) if request.can_read_body else {}
        body = body if isinstance(body, dict) else {}
        if call.persona:
            return web.json_response({"error": "a persona's note starts no work: Start work is for a note Claude answers"}, status=409)
        prompt = (call.prompt or "").strip()
        if not prompt:
            return web.json_response({"error": "this note has no refined prompt to start work from"}, status=409)
        folders = await asyncio.get_running_loop().run_in_executor(None, talk_answerer.project_folders)
        if not folders:
            return web.json_response({"error": "no project folders: TALK_PROJECT_ROOTS names the folders that hold them"},
                                     status=409)
        named = str(body.get("folder") or "")
        chosen = next((f for f in folders if f.name == named), None) if named else None
        if named and chosen is None:
            return web.json_response({"error": f"{named} is not one of the project folders"}, status=400)
        if chosen is None:
            named_once = talk_answerer.folder_matches(folders, prompt, whole=True)
            if len(named_once) == 1:  # only a folder the prompt names whole is taken without asking
                chosen = named_once[0]
            else:
                matches = talk_answerer.folder_matches(folders, prompt)
                offered = (matches if len(matches) >= 2 else folders)[:talk_answerer.PROJECT_CHOICES_MAX]
                return web.json_response({"ask": {"question": "Which project?", "choices": [f.name for f in offered]}})
        made = await make_note(call.args.language, call.voice, talk_notes.first_words(prompt, 48) or DEFAULT_TOPIC,
                               "talked", chosen.path)
        if not isinstance(made, Call):
            return made
        made.set_prompt(prompt)
        made.offer(prompt, typed=True)
        server.save_state(made, force=True)
        return web.json_response({"call": made.id, "path": f"/c/{made.id}", "folder": chosen.name})

    async def field(request):
        """The words in the page's message field, kept with the note."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request, {}) if request.can_read_body else {}
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return web.json_response({"error": "text is the words in the field"}, status=400)
        return web.json_response({"saved": call.set_field(body["text"])})

    async def calls_list(request):
        if not may_list(request):
            return forbidden()
        rows = server.summaries()
        if peer is not None:
            rows = [{**r, "machine": machine_name()} for r in rows] + await peer.call_rows()
        return web.json_response({"calls": rows})

    async def page(request):
        call = by_link(request)
        if call is None:
            return await gone(request)
        config = {"topic": call.topic, "token": call.token, "call": call.id, "stageUrl": call.stage_url,
                  "language": call.args.language, "languages": list(speech.LANGUAGES),
                  "engine": speech.name(wait=False), "voice": call.voice, "voices": speech.voices(wait=False),
                  "talker": talker.enabled(), "kind": call.kind,
                  "selfAnswered": bool(call.self_answered),   # Talk's own Claude answers it: no stage until a board needs one
                  "personaOf": call.persona_view(), "accountName": call.account_name,
                  "account": talk_account.view(),   # which key speaks and who pays: the vault entry's id, never the key
                  "machine": machine_name()}   # a note's own page names its machine too, as the page with no call does
        html = PAGE.replace("__PRECONNECT__", stage_preconnect(call.stage_url)).replace(
            "__CONFIG__", script_json(config))
        resp = web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})
        resp.set_cookie(HOME_COOKIE, server.home_key, max_age=30 * 86400, httponly=True, samesite="Lax", path="/")
        resp.set_cookie(LAST_COOKIE, call.id, max_age=30 * 86400, httponly=True, samesite="Lax", path="/")
        return resp

    async def audio(request):
        call = by_link(request)
        if call is None or not re.fullmatch(r"\d{4}\.(wav|mp3)", request.match_info["name"]):
            return web.Response(status=404)
        grow = call.growing.get(request.match_info["name"])
        if grow is not None and not grow.done:
            # Still being made: what is there now, then each piece as it comes, until the engine is done. No length and
            # no ranges: the page plays it straight through and seeks in the finished file.
            resp = web.StreamResponse(headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store"})
            await resp.prepare(request)
            sent = 0
            while True:
                if len(grow.data) > sent:
                    chunk = bytes(grow.data[sent:])
                    sent += len(chunk)
                    await resp.write(chunk)
                elif grow.done:
                    break
                else:
                    await grow.more(sent)
            await resp.write_eof()
            return resp
        path = call.audio_dir / request.match_info["name"]
        if not path.is_file():
            return web.Response(status=404)
        return web.FileResponse(path, headers={"Cache-Control": "no-store"})

    async def ack(request):
        """One acknowledgement in the call's voice, as acks() lists it."""
        call = by_link(request)
        name, voice = request.match_info["name"], request.match_info["voice"]
        if call is None or not re.fullmatch(r"(?:en|el)-[0-9a-f]{10}\.(?:wav|mp3)", name) or not re.fullmatch(r"[\w.-]+", voice) \
                or voice.startswith("."):
            return web.Response(status=404)
        path = DATA_DIR / "acks" / voice / name
        if not path.is_file():
            return web.Response(status=404)
        return web.FileResponse(path, headers={"Cache-Control": "max-age=86400"})

    async def voice_sample(request):
        """A few words in one of the offered voices, made once and kept: each one made is billed."""
        call = by_link(request)
        if call is None:
            return web.Response(status=404)
        return await make_sample(request.match_info["voice"], call.speech_pool)

    async def home_voice_sample(request):
        """The same sample for the page with no call yet, whose settings offer the voices too: only for those who may
        open that page."""
        if not may_open(request):
            return refused(request)
        return await make_sample(request.match_info["voice"], None)

    async def make_sample(voice: str, pool):
        offered = {v["id"]: v for v in speech.voices()}
        if voice not in offered:
            return web.Response(status=404)
        folder = DATA_DIR / "voices"
        found = sorted(folder.glob(f"{voice}.*")) if folder.is_dir() else []
        if not found:
            name = offered[voice]["name"]
            try:
                made = await asyncio.get_running_loop().run_in_executor(
                    pool, speech.speak, f"Hi, I am {name}. Γεια σας, με λένε {name}.", voice)
            except speech.SpeechError as err:
                return web.json_response({"error": str(err)}, status=502)
            folder.mkdir(parents=True, exist_ok=True)
            found = [folder / f"{voice}.{made.ext}"]
            found[0].write_bytes(made.audio)
        return web.FileResponse(found[0], headers={"Cache-Control": "max-age=86400"})

    async def set_voice(request):
        """The page's voice picker: the next answers are read in the voice chosen."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request, {})
        voice = body.get("voice") if isinstance(body, dict) else None
        if voice not in {v["id"] for v in speech.voices()}:
            return web.json_response({"error": "not a voice this engine offers"}, status=400)
        call.set_voice(voice)
        return web.json_response({"voice": call.voice})

    async def static(request):
        body = STATIC.get(request.match_info["name"])
        if body is None:
            return web.Response(status=404)
        return web.Response(body=body, content_type=STATIC_TYPES[Path(request.match_info["name"]).suffix],
                            headers={"Cache-Control": "no-cache"})

    async def state(request):
        call = call_of(request)
        if call is None:
            return refused(request)
        now = time.time()
        if call.page_gone_told or not call.last_seen or now - call.last_seen > PAGE_QUIET_S:
            note_event(call, "page.back", page=request.query.get("page"),
                       gap=round(now - call.last_seen) if call.last_seen else None,
                       agent=request.headers.get("User-Agent", "")[:80])
            call.page_gone_told = False
        call.last_seen = now
        call.touch_stage()
        page = request.query.get("page")
        if page and call.player == page:  # the playing page's poll keeps its claim
            call.player_at = call.last_seen
        if page and request.query.get("stage") in ("0", "1"):  # whether a stage fits on this page, said with every poll
            call.report_stage(page, request.query["stage"] == "1")
        since = request.query.get("v")
        v, _ = server.stamp(call)
        if since is not None and since == v:
            return web.json_response({"v": v, "same": True})
        last = len(call.entries) - 1
        if last > call.page_got:
            got = [e for e in call.entries[call.page_got + 1:] if e["who"] == "claude"]
            if got:  # the page now holds an answer: whether an answer reached the phone can be read from the events
                note_event(call, "page.got", entry=got[-1]["id"], page=request.query.get("page"))
            call.page_got = last
        return web.json_response(server.view(call))

    async def heard(request):
        """The listening log (talk_heard.py): `?since=<rev>` gives the rows that moved since, the last version of each, and the
        call's current `rev`. The call's own token reads a call, ended or not; a past note, which has no token, is read from its
        folder with `?note=<id>` by whoever may open the notes."""
        try:
            since = int(request.query.get("since", "0"))
        except ValueError:
            return web.json_response({"error": "since is a revision number"}, status=400)
        call = call_of(request)
        if call is not None:
            return web.json_response(call.heard.since(since))
        note_id = request.query.get("note")
        if not note_id or not may_open(request):
            return refused(request)
        live = server.calls.get(note_id)
        if live is not None:
            return web.json_response(live.heard.since(since))
        folder = talk_notes.note_dir(DATA_DIR / "notes", note_id)
        if not folder.is_dir():
            return web.json_response({"error": "no such note"}, status=404)
        return web.json_response(await asyncio.get_running_loop().run_in_executor(None, talk_heard.read, folder, since))

    async def heard_name(request):
        """Give a speaker label of the listening log a name: {"speaker": "Speaker 3", "name": "Ana"}; an empty name takes it
        away. Raises heard_rev. Only on a call that is still open: an ended call or a past note answers 409."""
        call = call_of(request)
        body = await read_json(request, {})
        body = body if isinstance(body, dict) else {}
        if call is None:
            if body.get("note") or request.query.get("note"):
                return web.json_response({"error": "a past note's speaker names cannot be changed"}, status=409)
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=409)
        speaker, name = body.get("speaker"), body.get("name", "")
        if not isinstance(speaker, str) or not speaker.strip() or len(speaker) > talk_heard.NAME_MAX or not isinstance(name, str):
            return web.json_response({"error": "speaker is a label such as \"Speaker 3\"; name is words, empty to remove"}, status=400)
        call.heard.name_speaker(speaker.strip(), name)
        server.save_state(call)
        return web.json_response(call.heard.since(0))

    async def listen_piece(request):
        """A piece of a recording still being made (16 kHz mono 16-bit PCM, no header), for speech to text while the user
        speaks: ?rid=<recording>&seq=<n, from 0>&lang=. Answers {stream: false} when the engine only takes a whole
        recording, and the page stops sending pieces. ?cancel=1 gives the recording up. Done sends the whole recording
        to /api/listen with the same rid and the number of pieces sent, and gets the words heard meanwhile."""
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=410)
        q = request.query
        rid, loop = q.get("rid", ""), asyncio.get_running_loop()
        if not re.fullmatch(r"[\w-]{4,40}", rid):
            return web.json_response({"error": "name the recording: ?rid=<id>"}, status=400)
        now = time.monotonic()
        for old, held in list(call.listeners.items()):  # recordings given up on without a word
            if now - held["at"] > LISTENER_IDLE_S:
                call.listeners.pop(old, None)
                loop.run_in_executor(None, held["rec"].cancel)
        if q.get("cancel") == "1":
            held = call.listeners.pop(rid, None)
            if held:
                loop.run_in_executor(None, held["rec"].cancel)
            return web.json_response({"ok": True})
        try:
            seq = int(q.get("seq", ""))
        except ValueError:
            return web.json_response({"error": "seq is the piece's number, from 0"}, status=400)
        pcm = await request.read()
        held = call.listeners.get(rid)
        if held is None:
            if seq != 0:
                return web.json_response({"stream": False})
            lang = q.get("lang", call.args.language)
            language = speech.LANGUAGES.get(lang, speech.LANGUAGES.get(call.args.language))
            try:
                rec = await loop.run_in_executor(None, speech.listener, language)
            except Exception as err:  # noqa: BLE001 - Done sends the whole recording, whatever went wrong here
                say(f"speech: no speech to text while speaking: {err}")
                rec = None
            if rec is None:
                return web.json_response({"stream": False})
            held = call.listeners[rid] = {"rec": rec, "pieces": 0, "bytes": 0, "at": now, "broken": False}
        held["at"] = now
        if held["broken"] or seq != held["pieces"] or held["bytes"] + len(pcm) > LISTENER_MAX_BYTES:
            held["broken"] = True  # Done falls back to the whole recording
            return web.json_response({"stream": False})
        held["pieces"] += 1
        held["bytes"] += len(pcm)
        try:
            held["rec"].write(pcm)
        except Exception as err:  # noqa: BLE001 - as above: the whole recording is heard at Done
            say(f"speech: a piece of a recording was not heard: {type(err).__name__}: {err}")
            held["broken"] = True
            return web.json_response({"stream": False})
        # The words heard so far, for the page to show in the user's bubble while they speak.
        so_far = getattr(held["rec"], "heard_so_far", None)
        if not so_far:
            return web.json_response({"ok": True})
        partial = so_far()
        out = {"ok": True, "partial": partial}
        if "interrupted" in q:  # said over an answer: the page shows the words only when they are not the voice's own echo
            out["echo"] = bool(partial.strip()) and call.echo_of(partial, q.get("interrupted"), q.get("at"))
        return web.json_response(out)

    async def heard_meanwhile(call: Call, q, wav: bytes, language) -> tuple[str, float | None]:
        """The words of a recording and the engine's confidence in them (None when it gives none): from its recogniser, which
        heard it while the user spoke, when every piece reached it; else from the whole recording, as before."""
        loop = asyncio.get_running_loop()
        held = call.listeners.pop(q.get("rid", ""), None) if q.get("rid") else None
        if held is not None:
            if not held["broken"] and str(held["pieces"]) == q.get("pieces"):
                try:
                    text = await loop.run_in_executor(None, held["rec"].finish)
                    return text, getattr(held["rec"], "confidence", None)
                except Exception as err:  # noqa: BLE001 - whatever the engine raises, the whole recording is still here
                    say(f"speech: the words heard while speaking were lost, so the whole recording is heard again: {err}")
            else:
                loop.run_in_executor(None, held["rec"].cancel)
        return await loop.run_in_executor(call.listen_pool, speech.transcribe_detailed, wav, language)

    async def listen(request):
        """A recording from the page, as a 16 kHz mono WAV, becomes a turn; with draft=1 only its words come back.
        With ?rid=<recording>&pieces=<n> the words come from what was recognised while the user spoke (listen_piece)."""
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=410)
        lang = request.query.get("lang", call.args.language)
        language = speech.LANGUAGES.get(lang, speech.LANGUAGES.get(call.args.language))
        wav = await request.read()
        try:
            text, confidence = await heard_meanwhile(call, request.query, wav, language)
        except Exception as err:  # noqa: BLE001 - whatever the engine raises reaches the page as words
            print(f"listen: {call.id} speech failed: {type(err).__name__}: {err}", flush=True)
            return web.json_response({"error": str(err) or type(err).__name__}, status=502)
        # Every utterance heard, with what was playing when it was said, so a voice cut short can be matched to the words that cut it.
        print(f"listen: {call.id} live={request.query.get('live')} interrupted={request.query.get('interrupted')} "
              f"at={request.query.get('at')} resting={request.query.get('resting')} gate={request.query.get('gate')} "
              f"bytes={len(wav)} text={text[:160]!r}", flush=True)
        q = request.query
        draft = q.get("draft") == "1"  # dictation into the field: no hands-free decision, so nothing for the listening log
        mode = "only_me" if q.get("hf") == "only_me" else "live"
        audio_s = talk_heard.wav_seconds(wav)

        def log(verdict: str, why: str, words: str = text) -> None:
            if not draft:
                call.heard.add(mode, verdict, why, text=words.strip(), at=time.time() - (audio_s or 0.0), audio_s=audio_s,
                               confidence=confidence)

        if not text.strip():
            log("nowords", talk_heard.NO_WORDS)
            return web.json_response({"text": ""})
        if draft:  # Talk: the words go back to the text field, to be checked before Send
            return web.json_response({"text": text})
        # Live mode: the user spoke over an answer. Its own words heard back are an echo, not a turn;
        # "mm-hm" means go on; with cue words, only words that start with one interrupt, and a cue word
        # alone means "stop and listen".
        live = q.get("live") == "1"
        # Resting: heard here and dropped, never offered to Claude, except the words that wake the page.
        if live and q.get("resting") == "1":
            if wake_of(text):
                log("command", "The words that wake the page from its rest.")
                return web.json_response({"text": "", "command": "wake"})
            log("paused", talk_heard.RESTING)
            return web.json_response({"text": "", "resting": True})
        if "interrupted" in q and call.echo_of(text, q.get("interrupted"), q.get("at")):
            log("echo", talk_heard.ECHO)
            return web.json_response({"text": "", "echo": True})
        # A spoken command is acted on by the page and is no turn. "Never mind" takes back what Claude
        # does not have yet; once it does, the words go to Claude as said.
        command = command_of(text) if live else None
        if command == "withdraw" and call.withdraw_last():
            log("command", "\"Never mind\": takes back what she does not have yet.")
            return web.json_response({"text": "", "command": "withdraw", "withdrawn": True})
        if command and command != "withdraw":
            log("command", talk_heard.COMMAND)
            return web.json_response({"text": "", "command": command})
        if "interrupted" in q and is_backchannel(text):
            log("backchannel", talk_heard.BACKCHANNEL)
            return web.json_response({"text": "", "backchannel": True})
        if q.get("keyword"):
            rest = after_keyword(text)
            if rest is None:
                log("ignored", talk_heard.IGNORED)
                return web.json_response({"text": text, "ignored": True})
            if not rest:
                log("window", talk_heard.KEYWORD_ALONE)
                return web.json_response({"text": "", "keyword": True})
            text = rest
        if live and q.get("hf") == "only_me" and talk_frontdesk.enabled() and not call.live_held:
            # Hands-free alone: a front desk decides whether the sentence was meant for the answerer.
            verdict = await call.front_desk(text)
            if verdict == "skip":
                log("skipped", talk_heard.FRONT_DESK_SKIPPED)
                return web.json_response({"text": "", "frontdesk": "skip"})
            if verdict == "hold":
                log("held", talk_heard.FRONT_DESK_HELD)
                return web.json_response({"text": "", "frontdesk": "hold", "held": call.hold(text)})
        interrupted = call.interruption(q.get("interrupted"), q.get("at")) if "interrupted" in q else None
        if server.handing_over:  # past the last save: the page keeps the turn and sends it to the next server
            return web.json_response({"error": "the talk server is restarting; try again in a moment"}, status=503)
        if live:
            # A thought that stops on "and", "um", "the"... waits a few seconds for the rest of it, unless the page says it
            # already waited its whole pause (settled=1: Send on pause counts the chosen delay down on the field, so the hold
            # would stack on it and the turn would go later than the pause the user chose).
            text, interrupted = call.live_join(text, interrupted)
            if dangling(text) and q.get("settled") != "1":
                log("held", talk_heard.DANGLING)
                call.live_hold(text, interrupted)
                return web.json_response({"text": text, "held": True})
        answering = q.get("answering", "").strip()[:400] or None  # live: the [[say back]] question it answers
        log("sent", talk_heard.SENT)
        return web.json_response({"text": text, "entry": call.offer(text, typed=False, interrupted=interrupted, live=live,
                                                                    answering=answering)})

    async def handsfree(request):
        """Hands-free on or off, and its mode: {on, mode: "only_me" | "meeting", name?}. "meeting" starts the Mac's ears
        for this call (one call at a time holds them: 409; no grant or no binary: 503 with the reason)."""
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=410)
        body = await read_json(request, {})
        body = body if isinstance(body, dict) else {}
        on, mode = body.get("on"), body.get("mode", "only_me")
        if not isinstance(on, bool) or mode not in ("only_me", "meeting"):
            return web.json_response({"error": "on is true or false; mode is only_me or meeting"}, status=400)
        name = str(body.get("name") or "").strip()[:40] or call.persona_name or "Claude"
        if on and mode == "meeting":
            if not (call.ears is not None and call.meeting is not None and call.meeting.name == name):
                other = next((c for c in server.calls.values() if c is not call and c.ears is not None and not c.ended), None)
                if other is not None:
                    return web.json_response({"error": f"the Mac's ears are in use by another call ({other.topic})"}, status=409)
                factory = server.ears_factory
                if factory is None:
                    try:
                        import talk_ears  # lazily: a server runs without it
                        factory = talk_ears.Ears
                    except ImportError:
                        return web.json_response({"error": "the Mac's ears are not installed on this computer"}, status=503)
                if call.ears is not None:
                    await call.stop_meeting()
                spellings = talk_personas.spellings_of(call.persona) if call.persona else ()
                try:
                    await call.start_meeting(factory, name, spellings)
                except Exception as err:  # noqa: BLE001 - the reason reaches the page
                    return web.json_response({"error": str(err) or type(err).__name__}, status=503)
        elif call.ears is not None:
            await call.stop_meeting()
        kept = call.handsfree["since"] if call.handsfree["on"] and on else None
        call.handsfree = {"on": on, "mode": mode, "since": (kept or time.time()) if on else None}
        call.changed()
        server.save_state(call)
        return web.json_response({"handsfree": call.handsfree})

    async def held_send(request):
        """Offer a sentence the front desk held back after all: {id}."""
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=410)
        body = await read_json(request, {})
        item = call.take_held(body.get("id") if isinstance(body, dict) else None)
        if item is None:
            return web.json_response({"error": "no such held sentence"}, status=404)
        entry = call.offer(item["text"], typed=False, live=True)
        server.save_state(call)
        return web.json_response({"text": item["text"], "entry": entry})

    async def withdraw(request):
        """Undo: take back what was said, while Claude does not have it yet."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request) if request.can_read_body else {}
        entry = body.get("entry") if isinstance(body, dict) else None
        if not isinstance(entry, int) or isinstance(entry, bool):
            return web.json_response({"error": "name the entry to take back"}, status=400)
        return web.json_response({"withdrawn": call.withdraw(entry)})

    async def cancel(request):
        """Take back a question that is in flight: not collected, as /api/withdraw; collected, the turn is cancelled
        and the session is told. {"entry": the you entry's id}."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request) if request.can_read_body else {}
        entry = body.get("entry") if isinstance(body, dict) else None
        if not isinstance(entry, int) or isinstance(entry, bool):
            return web.json_response({"error": "name the entry to take back"}, status=400)
        done = call.cancel(entry)
        server.save_state(call)
        return web.json_response(done)

    async def typed(request):
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=410)
        body = await read_json(request)
        raw = body.get("text", "") if isinstance(body, dict) else ""
        if not isinstance(raw, str):
            return web.json_response({"error": "text must be a string"}, status=400)
        text = clean_text(raw).strip()
        if not text:
            return web.json_response({"error": "nothing to send"}, status=400)
        if server.handing_over:
            return web.json_response({"error": "the talk server is restarting; try again in a moment"}, status=503)
        spoken = isinstance(body, dict) and body.get("spoken") is True  # said with Talk, then checked in the field
        answering = str(body.get("answering") or "").strip()[:400] or None  # the [[say back]] question it answers
        replaces = body.get("replaces") if isinstance(body, dict) else None
        if replaces is not None and (not isinstance(replaces, int) or isinstance(replaces, bool)):
            return web.json_response({"error": "replaces names the entry of the question to replace"}, status=400)
        refine = isinstance(body, dict) and body.get("refine") is True  # the Refine button: the words go through the recipe
        if refine and call.persona:
            return web.json_response({"error": "a persona's note has no Refine: Refine is for a note Claude answers"}, status=409)
        if len(text) > MAX_TEXT_CHARS:  # refused, never cut without a word: the page keeps what was typed
            return web.json_response({"error": f"too long to send at once: {len(text)} characters, the most is {MAX_TEXT_CHARS}"},
                                     status=400)
        entry = call.offer(text, typed=not spoken, answering=answering, replaces=replaces, refine=refine)
        server.save_state(call)
        return web.json_response({"text": text, "entry": entry, **({"replaced": "replaces" in entry} if replaces is not None else {})})

    async def speak_again(request):
        """The play button of an answer whose speech failed: read it again, as it was first, in the background."""
        call = call_of(request)
        if call is None:
            return refused(request)
        if call.ended:
            return web.json_response({"error": "the call has ended"}, status=410)
        body = await read_json(request)
        n = body.get("entry") if isinstance(body, dict) else None
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n < len(call.entries) \
                or call.entries[n]["who"] != "claude":
            return web.json_response({"error": "name an answer of Claude's to read again"}, status=404)
        entry = call.entries[n]
        if entry.get("speech") in ("pending", "making", "streaming"):
            return web.json_response({"ok": True, "speech": entry["speech"]})
        if entry.get("speech") not in ("failed", "skipped"):  # skipped: a replaced answer, read when the reader asks
            return web.json_response({"error": "this answer was read already"}, status=409)
        entry.update(speech="pending", speech_started=None, speech_estimate=None)
        entry.pop("speech_error", None)
        call.changed()
        background(call.speak(entry))
        return web.json_response({"ok": True, "speech": "pending"})

    async def picked(request):
        """A choice picked on a [[guess]] stop: {answer, i (the stop's place among the answer's stops), choice}."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request)
        body = body if isinstance(body, dict) else {}
        answers = [x for x in call.entries if x["who"] == "claude"]  # answer n is the n-th Claude entry
        n = body.get("answer")
        e = answers[n - 1] if isinstance(n, int) and 0 < n <= len(answers) else None
        stops = [c["stop"] for c in (e or {}).get("cues", []) if c["kind"] == "stop"]
        i, choice = body.get("i"), body.get("choice")
        if not isinstance(i, int) or not 0 <= i < len(stops) or stops[i]["type"] != "guess":
            return web.json_response({"error": "no such guess"}, status=404)
        stop = stops[i]
        if not isinstance(choice, int) or not 0 <= choice < len(stop["choices"]):
            return web.json_response({"error": "no such choice"}, status=400)
        right = stop["choices"][stop["right"]] if "right" in stop else None
        got = call.pick(body["answer"], stop["question"], stop["choices"][choice], right)
        server.save_state(call)
        return web.json_response({"pick": got})

    async def trace(request):
        """The page reports why an answer's voice stopped before its end (POST {why, at, length, ...}). Only logged, as one
        `trace:` line in the server log, so an early stop seen on a real device can be explained from the log."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request)
        record = body.pop("record", None) if isinstance(body, dict) else None
        print(f"trace: {call.id} {json.dumps(body)[:600]}", flush=True)
        # The whole record (the page's last events) goes to trace.jsonl beside the server log, one JSON line per stop.
        try:
            with open(talk_files.run_dir() / "trace.jsonl", "a", encoding="utf-8") as out:
                out.write(json.dumps({"time": time.time(), "call": call.id, **(body if isinstance(body, dict) else {}), "record": record}) + "\n")
        except OSError as err:
            print(f"trace: could not write trace.jsonl: {err}", flush=True)
        return web.json_response({"ok": True})

    async def player(request):
        """The page that plays the call's answers by itself. POST {page: <the page's own id, kept across a
        reload>, take?: true} claims it (take: the user pressed play or Talk there), {page, release: true} gives it up
        (the holder's page is closing); the answer and every
        /api/state carry `player`, the id of the page that holds it, or null. A page plays by itself only
        when `player` is its own id; it keeps the claim by polling /api/state?page=<id>."""
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request)
        body = body if isinstance(body, dict) else {}
        page = body.get("page")
        if not isinstance(page, str) or not page.strip():
            return web.json_response({"error": "name the page: {page: <id>}"}, status=400)
        if body.get("release") is True:
            call.drop_stage_report(page.strip())
        return web.json_response({"player": call.claim_player(page.strip(), take=body.get("take") is True,
                                                              release=body.get("release") is True)})

    async def floor(request):
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request, {}) if request.can_read_body else {}
        heard = body.get("heard") if isinstance(body, dict) else None
        return web.json_response({"floor_n": server.take_floor(call, heard)})

    async def stop(request):
        call = call_of(request)
        if call is not None:
            call.end("ended from the page")
        return web.json_response({})

    async def close(request):
        call = call_of(request)
        if call is not None:
            call.end("ended from the page")
            call.closed.set()
        return web.json_response({})

    def stage_fields(call: Call) -> dict:
        """What every turn tells the session about the stage: `stage` ("available" or "none"), and with "none" (or a change
        back) `stage_note`, the instruction; `stage_changed` when it differs from what the session was last told."""
        state, changed = call.tell_stage("stage_told")
        fields = {"stage": state}
        if state == STAGE_NONE:
            fields["stage_note"] = talk_answerer.VOICE_ONLY_NOTE
        elif changed:
            fields["stage_note"] = talk_answerer.STAGE_BACK_NOTE
        if changed:
            fields["stage_changed"] = True
        return fields

    async def stage_state(request):
        """Whether a stage is in front of the user: {stage: "available" | "none"} (stage.py asks before it puts a board up)."""
        call = call_of(request)
        if call is None:
            return refused(request)
        return web.json_response({"stage": call.stage_now()})

    async def next_turn(request):
        call = call_of(request)
        if call is None:
            return refused(request)
        wait = parse_wait(request.query.get("wait", "25"))
        call.last_doorbell = time.time()
        event = await call.turns.next(timeout=wait)
        call.last_doorbell = time.time()
        if event is None:
            return web.Response(status=204)
        if event["type"] == "superseded":
            return web.json_response({"error": "a newer doorbell is waiting"}, status=409)
        if request.transport is None or request.transport.is_closing():
            call.turns.put_back(event)
            return web.Response(status=499)
        if event["type"] == "turn":
            call.collected()
            server.save_state(call)
            event = {**event, **stage_fields(call)}
            if (told := call.meeting_for(event["id"])):  # asked in a meeting: the session is told it with the turn
                event["meeting"] = told
        return web.json_response(event)

    async def activity(request):
        """The activity hook runs in every session on this machine. A doorbell names its call and so
        makes its session that call's owner; every other event goes to the calls that session owns."""
        call = call_of(request)
        if call is None and not server.is_server(token_of(request)):
            return forbidden()
        body = await read_json(request)
        body = body if isinstance(body, dict) else {}
        if call is not None:
            return web.json_response({"recorded": call.record_activity(body)})
        if body.get("doorbell"):
            target = server.calls.get(str(body.get("call") or ""))
            if target is None and not body.get("call") and len(server.calls) == 1:
                target = next(iter(server.calls.values()))
            return web.json_response({"recorded": bool(target and target.record_activity(body))})
        session = str(body.get("session_id", ""))
        owned = [c for c in server.calls.values() if session and c.owner_session == session]
        return web.json_response({"recorded": any([c.record_activity(body) for c in owned])})

    async def post_reply(request):
        call = call_of(request)
        if call is None:
            return refused(request)
        body = await read_json(request)
        if not isinstance(body, dict):
            return web.json_response({"error": "a JSON object is required"}, status=400)
        status, text, end = clean_text(str(body.get("status", ""))).strip(), clean_text(str(body.get("text", ""))), bool(body.get("end"))
        if status and end:
            return web.json_response({"error": "a status cannot end the call; send the wrap-up with end"},
                                     status=400)
        if call.ended:
            call.turns.end_collected.set()  # the session knows now: nothing is left to keep the call for
            return web.json_response({"error": "the call has ended", "transcript": str(call.transcript)}, status=410)
        if "first" in body:
            return await reply_first(call, body)
        if not status and not text.strip() and not end:
            return web.json_response({"error": "nothing to say: the reply is empty"}, status=400)
        board_for = body.get("board_for")
        if board_for is not None:
            # Boards for an answer already given: shown with it, nothing said, no number or turn used.
            if status or end or body.get("say"):
                return web.json_response({"error": "board_for takes only boards: no status, say or end"}, status=400)
            if not isinstance(board_for, int) or isinstance(board_for, bool):
                return web.json_response({"error": "board_for is an answer number"}, status=400)
            problems_from = len(call.board.problems)
            added, error = await call.answer_boards(text, board_for)
            new = call.board.problems[problems_from:]
            if error:
                return web.json_response({"error": error, "board_problems": new}, status=400)
            server.save_state(call)
            await call.stage_settled()
            return web.json_response({"ok": True, "boards": added, "board_problems": call.board.problems[problems_from:]})
        if end and not str(body.get("id", "")).strip():
            # The session ends the call with no turn to answer: the user asked for it in the terminal.
            if text.strip():
                await call.answer(text)
                await call.stage_settled()
            call.end("wrapped up by Claude")
            return web.json_response({"ok": True})

        def refused_reply(problems_from: int):
            """A reply with no sentence is no answer: the turn stays open for the one sent again."""
            new = call.board.problems[problems_from:]
            error = next((p for p in new if p == NO_SENTENCE or p.startswith(BOARD_DROPPED_TEXT[:30])),
                         "nothing to say: the reply has no sentence to show or say")
            return web.json_response({"error": error, "board_problems": new}, status=400)

        if body.get("say"):
            # An answer with no turn: the session puts right an answer that went wrong, or shows what the
            # user asked for in the terminal. It is shown and said like any reply.
            if status:
                return web.json_response({"error": "say takes an answer, not a status"}, status=400)
            problems_from = len(call.board.problems)
            if not await call.answer(text):
                return refused_reply(problems_from)
            await call.stage_settled()
            return web.json_response({"ok": True, "board_problems": call.board.problems[problems_from:]})
        turn_id = str(body.get("id", ""))
        result = call.turns.accept_reply(turn_id, final=False) if status else call.turns.reply_state(turn_id)
        if result == "unknown":
            return web.json_response({"error": "no such turn in this call"}, status=404)
        if result == "cancelled" and (status or not end):
            # The user took this turn back after it was collected: told, never shown or said. Nothing is dropped
            # unseen: the session learns it here and stops.
            call.turns.accept_reply(turn_id, final=not status)
            server.save_state(call)
            return web.json_response({"ok": True, "cancelled": True, "ignored": CANCELLED_TEXT})
        if status:
            if result == "superseded":
                return web.json_response({"ok": True, "superseded": True, "ignored": SUPERSEDED_STATUS_TEXT})
            if result != "ok":
                return web.json_response({"ok": True, "ignored": "the turn was already answered; status not shown"})
            call.add_status(status)
            server.save_state(call)
            return web.json_response({"ok": True})
        problems_from = len(call.board.problems)
        if result in ("answered", "cancelled"):
            if not end:
                return web.json_response({"ok": True, "ignored": "the turn was already answered; this reply was "
                                                                 "not shown or said again"})
            # The wrap-up of a turn already answered still ends the call, and is said.
            if text.strip():
                await call.answer(text)
                server.save_state(call)
                await call.stage_settled()
            call.end("wrapped up by Claude")
            return web.json_response({"ok": True, "board_problems": call.board.problems[problems_from:]})
        if result == "superseded":
            # The user replaced this question while it was being worked on: the reply is kept with its tag, never
            # spoken. A reply with no sentence is refused as any is, and consumes no answer number.
            if not await call.answer(text, superseded="correction"):
                return refused_reply(problems_from)
            call.turns.accept_reply(turn_id, final=True)
            server.save_state(call)
            if end:
                call.end("wrapped up by Claude")
            return web.json_response({"ok": True, "superseded": True, "note": SUPERSEDED_TEXT})
        # A turn the user has added to since (said while Claude worked, collected or not yet) is answered, but the
        # answer is to the question as it was: it is kept and never spoken, and the next answer covers the addition.
        amended = "addition" if (call.turns.pending_id and call.turns.pending_id != turn_id) or call.added_to_since(turn_id) else None
        follows = {}
        if turn_id in call.leads:
            # Its first sentence was said already (reply --first): the rest goes on from there, never says it again.
            text = call.without_lead(turn_id, text)
            follows = {"follows": call.leads[turn_id]}
            if not text.strip():
                call.turns.accept_reply(turn_id, final=True)
                server.save_state(call)
                if end:
                    call.end("wrapped up by Claude")
                return web.json_response({"ok": True, "note": "the first sentence was the whole answer: nothing more was said"})
        if turn_id in call.replying:
            return web.json_response({"ok": True, "ignored": "a reply to this turn is being shown already; this one was not "
                                                             "shown or said"})
        call.replying.add(turn_id)
        try:
            shown = await call.answer_turn(turn_id, text, superseded=amended, **follows)
        finally:
            call.replying.discard(turn_id)
        if not shown:
            return refused_reply(problems_from)  # no answer number is consumed, the turn is still open
        call.turns.accept_reply(turn_id, final=True)
        server.save_state(call)  # the answer is in the record: a crash now must not lose it
        if amended:
            if end:
                call.end("wrapped up by Claude")
            return web.json_response({"ok": True, "superseded": True, "note": AMENDED_TEXT})
        await call.stage_settled()
        if end:
            call.end("wrapped up by Claude")
        return web.json_response({"ok": True, "board_problems": call.board.problems[problems_from:]})

    async def reply_first(call: Call, body: dict):
        """reply --first: the answer's first sentence, said at once while the session writes the rest. The turn stays open
        for the rest, which goes on from there (`follows`) and never says it again (Call.without_lead)."""
        first, turn_id = clean_text(str(body.get("first") or "")).strip(), str(body.get("id", ""))
        if any(body.get(k) for k in ("status", "text", "end", "say")) or body.get("board_for") is not None:
            return web.json_response({"error": "first takes the answer's first sentence alone: send the rest as the reply"},
                                     status=400)
        if not first:
            return web.json_response({"error": "first is empty: send the answer's first sentence"}, status=400)
        if "[[" in first:
            return web.json_response({"error": "the first sentence is said before any board: no [[...]] tag in it; put "
                                               "boards and points in the rest"}, status=400)
        if len(first.split()) > LEAD_MAX_WORDS:
            return web.json_response({"error": f"the first sentence is over {LEAD_MAX_WORDS} words: send one short "
                                               "sentence, the verdict, and the rest as the reply"}, status=400)
        result = call.turns.reply_state(turn_id)
        if result == "unknown":
            return web.json_response({"error": "no such turn in this call"}, status=404)
        if result == "cancelled":
            call.turns.accept_reply(turn_id, final=False)
            server.save_state(call)
            return web.json_response({"ok": True, "cancelled": True, "ignored": CANCELLED_TEXT})
        if result == "superseded":
            return web.json_response({"ok": True, "superseded": True, "ignored": SUPERSEDED_STATUS_TEXT})
        if result != "ok":
            return web.json_response({"ok": True, "ignored": "the turn was already answered; the first sentence was not said"})
        if turn_id in call.leads:
            return web.json_response({"ok": True, "ignored": "this turn's first sentence was said already: send the rest "
                                                             "as the reply"})
        if (call.turns.pending_id and call.turns.pending_id != turn_id) or call.added_to_since(turn_id):
            return web.json_response({"ok": True, "ignored": "the user added to this question since it was collected: the "
                                                             "first sentence was not said; send the whole reply"})
        entry = await call.answer(first, lead=True)
        if not entry:
            return web.json_response({"error": "nothing to say: the first sentence has no words"}, status=400)
        call.leads[turn_id] = entry["id"]
        server.save_state(call)
        return web.json_response({"ok": True, "first": True})

    async def health(request):
        if not server.is_server(token_of(request)):
            return forbidden()
        return web.json_response({"code": server.code, "calls": len(server.calls), "pid": os.getpid(),
                                  "open": server.open_count(), "engine": speech.name(wait=False), "handover": True,
                                  "service": server.service})

    async def register(request):
        if not server.is_server(token_of(request)):
            return forbidden()
        body = await read_json(request)
        return await register_call(server, body if isinstance(body, dict) else {})

    async def quit_server(request):
        """Stop the server. With handover, open calls are left for the next server rather than refused."""
        if not server.is_server(token_of(request)):
            return forbidden()
        body = await read_json(request, {}) if request.can_read_body else {}
        handover = isinstance(body, dict) and bool(body.get("handover"))
        if server.registering or (server.open_count() and not handover):
            return web.json_response({"error": "calls are open"}, status=409)
        server.stop.set()
        return web.json_response({})

    app = web.Application(client_max_size=MAX_RECORDING_BYTES, middlewares=[owner_gate, peer_gate, handover_gate])
    if peer is not None:
        async def close_peer(_app):
            await peer.close()
        app.on_cleanup.append(close_peer)
    app.add_routes([
        web.get("/", home),
        web.get("/p/{persona}", home),
        web.get("/app/{persona}.webmanifest", app_manifest),
        web.get("/notes", notes_page),
        web.get("/sessions", notes_page),   # the same list under the word the page uses
        web.get("/api/notes", notes_list),
        web.get("/api/notes/{id}", note_get),
        web.get("/n/{id}", note_page),
        web.post("/api/start", start_call),
        web.post("/api/field", field),
        web.post("/api/start-work", start_work),
        web.get("/api/calls", calls_list),
        web.post("/api/calls", register),
        web.get("/api/health", health),
        web.get("/api/machines", machines),
        web.get("/api/personas", personas_list),
        web.get("/api/accounts", accounts_list),
        web.post("/api/account", account_switch),
        web.post("/api/quit", quit_server),
        web.get("/c/{call}", page),
        web.get("/c/{call}/audio/{name}", audio),
        web.get("/c/{call}/voice/{voice}", voice_sample),
        web.get("/voice/{voice}", home_voice_sample),
        web.get("/c/{call}/ack/{voice}/{name}", ack),
        web.get("/static/{name}", static),
        web.get("/api/state", state),
        web.get("/api/heard", heard),
        web.post("/api/heard/name", heard_name),
        web.post("/api/listen", listen),
        web.post("/api/listen/piece", listen_piece),
        web.post("/api/say", typed),
        web.post("/api/pick", picked),
        web.post("/api/speak", speak_again),
        web.post("/api/handsfree", handsfree),
        web.post("/api/held/send", held_send),
        web.post("/api/withdraw", withdraw),
        web.post("/api/cancel", cancel),
        web.post("/api/floor", floor),
        web.post("/api/player", player),
        web.post("/api/trace", trace),
        web.post("/api/voice", set_voice),
        web.post("/api/stop", stop),
        web.post("/api/close", close),
        web.get("/api/turn", next_turn),
        web.get("/api/stage", stage_state),
        web.post("/api/reply", post_reply),
        web.post("/api/activity", activity),
    ])
    return app


async def watch(call: Call) -> None:
    """End a call nobody talks in and no session listens to; close an ended one once its page is gone.
    While the session's doorbell keeps polling, a quiet call stays open however long the user is away."""
    while not call.closed.is_set():
        await asyncio.sleep(1)
        now = time.time()
        if call.last_seen and not call.page_gone_told and now - call.last_seen > PAGE_QUIET_S:
            call.page_gone_told = True
            note_event(call, "page.gone", quiet=round(now - call.last_seen),
                       working=bool(call.turns.open_ids or call.turns.pending_id) or None)
        if not call.ended:
            idle = call.args.idle_minutes * 60
            # An open page is someone there: a call is quiet only when no turn, no doorbell and no page poll has come.
            if (now - max(call.last_turn, call.last_doorbell, call.last_seen) > idle
                and not call.turns.waiters and not call.busy(idle)):
                call.end(f"nothing was said and no session listened for {call.args.idle_minutes} minutes")
        elif now - call.ended_at > LINGER_S or (now - call.last_seen > PAGE_GONE_S if call.last_seen
                                                 else now - call.ended_at > PAGE_GONE_S):
            call.closed.set()


def warm_up(voice: str) -> None:
    """Load the voice and the word-timing model, or open Azure's connection: seconds the first time."""
    try:
        speech.speak("Ready.", voice)
    except speech.SpeechError as err:
        say(f"speech: warm-up failed: {err}")


class CallError(Exception):
    """A call could not be opened; the message says why, for the session to relay."""


def make_stage(call_id: str, topic: str, folder: str) -> dict:
    """A stage of its own for a call, in `folder`: the daemon's row. Blocks. Raises CallError when it cannot be made."""
    slug = stage_mod.wc.slugify(f"{stage_mod.PRIVATE_SLUG_PREFIX}{call_id[:8]}")
    try:
        row = stage_mod.ensure_stage(folder, slug=slug, title=f"Talk · {topic}")
    except stage_mod.wc.SlugMismatch as err:
        raise CallError(f"talk could not open this call's stage: {err}")
    except stage_mod.DAEMON_ERRORS + (ValueError,) as err:
        raise CallError(f"talk needs the webcompanion daemon for its stage: {err}")
    if row.get("slug", slug) != slug or not row.get("sid"):
        raise CallError(f"the stage for this call came back as {row.get('slug')!r} (sid {row.get('sid')!r}), not {slug!r}")
    return row


def open_call(args, topic: str, out_dir: Path | None, cwd: Path, stage_base: str | None = None,
              kind: str = "talked", staged: bool = True, noted: bool = True) -> tuple[Call, list[str]]:
    """Make a call: its record, a stage of its own and its voice. Blocks, so a server runs it off the loop.
    Returns the call and the lines its launch prints.

    `out_dir` None: the call's files go in its note folder (`notes/<call id>`), which a call keeps
    after it ends. `staged` False: no stage until a board needs one (a note made from the page's microphone)."""
    call_id = new_call_id()
    note_dir = talk_notes.note_dir(DATA_DIR / "notes", call_id) if noted else None
    if out_dir is None:
        out_dir = note_dir or SESSIONS_DIR / call_id
    stage_cwd = stage_row = None
    if staged:
        # The same folder `stage.py show` falls back to (the git root), so both reach one stage.
        stage_cwd = str(args.code) if args.code else stage_mod.repo_root(Path(cwd))
        # A stage of its own for every call, so one call's boards never land among another's.
        stage_row = make_stage(call_id, topic, stage_cwd)
    call = Call(args, topic, out_dir)
    call.id = call_id
    call.note_dir = note_dir
    call.kind = kind if kind in talk_notes.KINDS else "talked"
    if stage_row:
        call.stage_cwd, call.stage_slug, call.stage_sid = stage_cwd, stage_row["slug"], stage_row["sid"]
        call.stage_url = rebase(stage_row["url"], stage_base)
    call.voice, problem = speech.resolve_voice(args.voice)
    lines = [f"Speech {speech.name()}, voice {args.voice or call.voice}"
             + (f" (profile {call.voice})" if args.voice and call.voice != args.voice else "")]
    if problem:
        lines.append(f"speech: {problem}")
    return call, lines


async def register_call(server: Server, body: dict):
    """POST /api/calls from a launch: open a call on this server and tell the launch where it is."""
    from aiohttp import web

    if server.stop.is_set():
        return web.json_response({"error": "the talk server is stopping; run again"}, status=503)
    server.registering += 1
    server.empty_since = time.time()
    try:
        return await _register_call(server, body)
    finally:
        server.registering -= 1
        server.empty_since = time.time()


async def _register_call(server: Server, body: dict):
    from aiohttp import web

    def refuse(status: int, error: str):
        return web.json_response({"error": error}, status=status)

    topic = str(body.get("topic") or "").strip()
    if not topic:
        return refuse(400, "a call needs a topic")
    language = str(body.get("language") or "auto")
    if language not in speech.LANGUAGES:
        return refuse(400, f"unknown language {language}")
    code = Path(body["code"]) if body.get("code") else None
    if code is not None and not code.is_dir():
        return refuse(400, f"--code: not a folder: {code}")
    args = argparse.Namespace(code=code, voice=body.get("voice") or None, language=language,
                              idle_minutes=int(body.get("idle_minutes") or 60))
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(None, lambda: speech.ensure_running(say=say))
    except Exception as err:  # noqa: BLE001 - whatever stops an engine starting is the speech engine's trouble, never a bare HTTP 500
        again = "try again" if body.get("page") else "run again"   # a page presses a button; a launch runs the command again
        if not isinstance(err, speech.SpeechError):
            err = speech.SpeechError(f"the speech engine could not start ({err})")
        hint = speech.fix()
        return refuse(503, f"{err}. {hint}, then {again}." if hint else f"{err}, then {again}.")
    try:
        out = Path(body["out"]) if body.get("out") else None
        call, lines = await loop.run_in_executor(
            None, lambda: open_call(args, topic, out, Path(body.get("cwd") or Path.cwd()), body.get("stage_base"),
                                    kind=str(body.get("kind") or "talked"), staged=body.get("staged") is not False))
    except CallError as err:
        return refuse(502, str(err))
    server.add(call)
    path = f"/c/{call.id}"
    server.write_call_file(call)
    server.save_state(call, force=True)
    server.keep(call)
    if call.voice not in server.warm:
        # The first speech opens Azure's connection or loads the local models: pay that before the first answer.
        server.warm.add(call.voice)
        loop.run_in_executor(call.speech_pool, warm_up, call.voice)
    say(f"talk: call {call.id} opened: {topic}; {len(server.calls)} open")
    return web.json_response({"call": call.id, "path": path, "stage_url": call.stage_url,
                              "stage_cwd": call.stage_cwd, "stage_slug": call.stage_slug,
                              "stage_sid": call.stage_sid, "lines": lines})


def home_key() -> str:
    """The list-of-calls cookie, kept across servers so a page opened yesterday still opens the list."""
    path = talk_files.run_dir() / "home.json"
    key = (talk_files.read(path) or {}).get("key")
    if not key:
        key = secrets.token_urlsafe(24)
        talk_files.write_private(path, {"key": key})
    return key


def drop_stale_call(call_id: str, data: dict) -> None:
    if data.get("stage_sid"):
        try:
            stage_mod.wc.finish_session(data["stage_sid"])
        except stage_mod.DAEMON_ERRORS as err:
            say(f"talk: stale call {call_id}: its stage {data['stage_sid']} was not ended: {err}")
    talk_files.call_file(call_id).unlink(missing_ok=True)
    talk_files.state_file(call_id).unlink(missing_ok=True)


def drop_stale_calls(port: int) -> None:
    """Calls a server that was on this port before left behind and the next one cannot carry on: those
    that had ended, and those written by code that kept no state. Their stages are ended and their
    files removed. Another port's are not ours."""
    for stale in talk_files.call_ids():
        data = talk_files.read(talk_files.call_file(stale)) or {}
        if data.get("port") != port:
            continue
        state = talk_files.read(talk_files.state_file(stale))
        if not (talk_files.adoptable(data) and state) and not talk_files.lingering(data, state, LINGER_S):
            drop_stale_call(stale, data)


def wait_for_exit(pid) -> None:
    """A previous server may still be on its way out after letting go of the port: let it finish."""
    if not pid or pid == os.getpid():
        return
    deadline = time.time() + PORT_WAIT_S
    while talk_files.pid_alive(pid) and time.time() < deadline:
        time.sleep(0.1)
    if talk_files.pid_alive(pid):
        say(f"talk: the previous server, pid {pid}, has not exited; carrying its calls over anyway")


def adopt_calls(server: Server) -> list[Call]:
    """Carry on every open call a previous server on this port left behind; end the rest. Runs before
    the loop serves a request, so no page or doorbell is refused for a call that is about to be adopted."""
    drop_stale_calls(server.port)
    adopted, waited = [], set()
    for call_id in talk_files.call_ids():
        data = talk_files.read(talk_files.call_file(call_id)) or {}
        if data.get("port") != server.port or call_id in server.calls:
            continue
        if data.get("pid") not in waited:  # once: after a reboot the pid may be another program's, the same for every call
            waited.add(data.get("pid"))
            wait_for_exit(data.get("pid"))
        data = talk_files.read(talk_files.call_file(call_id)) or {}
        state = talk_files.read(talk_files.state_file(call_id)) or {}
        try:
            if (not (talk_files.adoptable(data) or talk_files.lingering(data, state, LINGER_S))
                    or state.get("call") != call_id or state.get("token") != data.get("token")):
                raise ValueError("its files do not match")
            call = Call.restore(state)
        except (KeyError, TypeError, ValueError, OSError) as err:
            say(f"talk: call {call_id} could not be carried over: {err}")
            drop_stale_call(call_id, data)
            continue
        adopted.append(server.adopt(call, state))
    return adopted


async def run_server(port: int, stay: bool = False) -> int:
    """The one talk server of this machine: it holds every call, and exits once none is left, unless
    it stays (launchd runs it as a service, and would only start it again)."""
    from aiohttp import web

    server = Server(secrets.token_urlsafe(24), port, home_key=home_key())
    server.service = stay
    runner = web.AppRunner(build_app(server), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
    except OSError as err:
        holder = port_holder(port)
        say(f"talk: port {port} is in use{f' by pid {holder}' if holder else ''}: {err}")
        await runner.cleanup()
        return 1
    loop = asyncio.get_running_loop()
    # Chosen off the loop: TALK_AZURE_KEY_COMMAND may take seconds, and no request should wait on it.
    loop.run_in_executor(None, speech.name)
    adopt_calls(server)
    server.write_files()
    say(f"talk: server on port {port}, pid {os.getpid()}, code {server.code}, {len(server.calls)} call(s) carried over")
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, server.stop.set)
    try:
        while not server.stop.is_set():
            try:
                await asyncio.wait_for(server.stop.wait(), 1)
            except asyncio.TimeoutError:
                pass
            server.write_files()
            server.save_calls()
            if not stay and not server.calls and not server.registering and time.time() - server.empty_since > IDLE_EXIT_S:
                say(f"talk: no call for {IDLE_EXIT_S // 60} minutes, stopping")
                break
    finally:
        await server.hand_over()
        for call in list(server.calls.values()):
            call.closed.set()
        if server.tasks:
            await asyncio.wait(server.tasks, timeout=8)
        talk_files.remove_if_pid(talk_files.server_file(port), os.getpid())
        server.speech.shutdown()
        await runner.cleanup()
    return 0


# ---------------------------------------------------------------------------
# Launch: start the server if none runs, then open a call on it
# ---------------------------------------------------------------------------


def server_request(info: dict, method: str, path: str, body: dict | None = None, timeout: float = 10.0) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{info['port']}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Talk-Token": info.get("token", ""), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read() or b"{}")


def server_health(info: dict | None) -> dict | None:
    if not info or not info.get("port"):
        return None
    try:
        return server_request(info, "GET", "/api/health", timeout=3)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def running_server(port: int) -> dict | None:
    """The talk server on `port` that answers with the token in its file: this code's file, else the
    one file a server on older code wrote for every port."""
    for path in (talk_files.server_file(port), talk_files.legacy_server_file()):
        info = talk_files.read(path)
        if info and info.get("port") == port and server_health(info):
            return info
    return None


def port_held(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def port_holder(port: int) -> str:
    """The pid(s) listening on `port`, comma separated, or "" when lsof cannot say."""
    try:
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return ",".join(out.stdout.split())


def port_answer(port: int) -> str:
    """What answers a request without a token on `port`: 'talk' (403 forbidden, as every talk server
    answers it), 'busy' (no answer in time), or 'other'."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3):
            return "other"
    except urllib.error.HTTPError as err:
        try:
            body = json.loads(err.read() or b"{}")
        except ValueError:
            body = {}
        return "talk" if err.code == 403 and isinstance(body, dict) and body.get("error") == "forbidden" else "other"
    except (TimeoutError, socket.timeout):
        return "busy"
    except urllib.error.URLError as err:
        return "busy" if isinstance(err.reason, (TimeoutError, socket.timeout)) else "other"
    except OSError:
        return "other"


def port_report(port: int) -> str:
    """Who holds `port` when no server this launch can reach does, and what to do about it."""
    who = {"talk": "a talk server this launch has no token for (its run file is missing or stale)",
           "busy": "a server that does not answer within 3 s",
           "other": "a program that is not a talk server"}[port_answer(port)]
    holder = port_holder(port)
    fix = f"stop it with `kill {holder.replace(',', ' ')}`" if holder else "stop it"
    return f"port {port} is held by {who}, pid {holder or 'unknown'}; {fix}, or pass --port <another port>"


def spawn_server(port: int, log_path: Path) -> subprocess.Popen:
    """Start the server detached from this launch, so it outlives the session that started it."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as log:
        return subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve", "--port", str(port)],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True, cwd=str(SKILL_DIR))


def start_server(port: int) -> dict:
    """The server of this machine, started when none answers. A server on older code is replaced when
    it holds no call; while it holds calls, new calls join it and it updates once they have ended."""
    info = running_server(port)
    if info is None and port_held(port):
        deadline = time.time() + PORT_WAIT_S
        while info is None and port_held(port) and time.time() < deadline:
            time.sleep(0.5)
            info = running_server(port)
        if info is None and port_held(port):
            raise SystemExit(f"talk: {port_report(port)}")
    if info:
        health = server_health(info) or {}
        if health.get("code") == code_version():
            return info
        if health.get("open", health.get("calls")):
            later = (", or now with `talk.py --restart`, which keeps them open" if health.get("handover") else "")
            say(f"talk: the server (pid {health.get('pid')}) runs older code {health.get('code')} and has calls "
                f"open, so this call joins it; it updates once they have all ended{later}")
            return info
        if health.get("service") and talk_service.installed():
            return service_up(port, restart=True)
        try:
            server_request(info, "POST", "/api/quit")
        except urllib.error.HTTPError as err:
            if err.code == 409:
                say(f"talk: the server (pid {health.get('pid')}) runs older code {health.get('code')} and a call "
                    "opened on it meanwhile, so this call joins it; it updates once they have all ended")
                return info
        except (urllib.error.URLError, OSError, ValueError):
            pass
        deadline = time.time() + 10
        while server_health(info) and time.time() < deadline:
            time.sleep(0.2)
        if server_health(info):
            raise SystemExit(f"talk: the server on port {port} (pid {health.get('pid')}, older code "
                             f"{health.get('code')}) did not stop when asked; stop it with `kill {health.get('pid')}`")
    return bring_up(port)


def bring_up(port: int) -> dict:
    """With the service installed, launchd starts the server, with the settings in its plist; without
    it, this launch starts one, with this session's environment."""
    return service_up(port) if talk_service.installed() else spawn_and_wait(port)


def service_up(port: int, restart: bool = False) -> dict:
    """Ask launchd for the server, and wait for one that answers. With restart, the running service
    stops first (its calls are handed over) and only a server with another pid counts."""
    before = (server_health(running_server(port)) or {}).get("pid") if restart else None
    try:
        talk_service.kickstart(restart)
    except (talk_service.ServiceError, OSError, subprocess.TimeoutExpired) as err:
        raise SystemExit(f"talk: {err}")
    deadline = time.time() + SERVER_START_S + (HANDOVER_S if restart else 0)
    while time.time() < deadline:
        info = running_server(port)
        if info and (server_health(info) or {}).get("pid") not in (None, before):
            return info
        time.sleep(0.2)
    raise SystemExit(f"talk: the service {talk_service.name()} did not answer within {SERVER_START_S:.0f} s "
                     f"(log {talk_files.run_dir() / 'server.log'})")


def spawn_and_wait(port: int) -> dict:
    log_path = talk_files.run_dir() / "server.log"
    proc = spawn_server(port, log_path)
    deadline = time.time() + SERVER_START_S
    while time.time() < deadline:
        info = running_server(port)
        if info:
            return info
        if proc.poll() is not None:
            # Another launch may have started a server at the same moment: use that one.
            info = running_server(port)
            if info:
                health = server_health(info) or {}
                if health.get("code") != code_version():
                    say(f"talk: joined the server another launch reached first, pid {health.get('pid')}, "
                        f"which runs older code {health.get('code')}")
                return info
            if port_held(port):
                raise SystemExit(f"talk: the server did not start: {port_report(port)}")
            tail = log_path.read_text(errors="replace").strip().splitlines()[-3:]
            raise SystemExit(f"talk: the server did not start: {' / '.join(tail) or 'no output'} (log {log_path})")
        time.sleep(0.2)
    raise SystemExit(f"talk: the server did not answer within {SERVER_START_S:.0f} s (log {log_path})")


def restart_server(port: int) -> int:
    """Replace the server on `port` with one on this code, carrying its open calls over: their links,
    pages and doorbells keep working. A server on code that would end its calls when stopped is left
    alone while it holds any."""
    info = running_server(port)
    if info is None:
        if port_held(port):
            raise SystemExit(f"talk: {port_report(port)}")
        info = bring_up(port)
        health = server_health(info) or {}
        say(f"talk: no server was running; started pid {health.get('pid')}, "
            f"{health.get('open', 0)} call(s) carried over")
        return 0
    health = server_health(info) or {}
    open_now = health.get("open", health.get("calls")) or 0
    if open_now and not health.get("handover"):
        say(f"talk: the server (pid {health.get('pid')}, code {health.get('code')}) would end its {open_now} open "
            "call(s) if stopped, so it was not restarted; it updates once they have ended")
        return 2
    if health.get("service") and talk_service.installed():
        info = service_up(port, restart=True)
    else:
        stopped = stop_server(port, info, health)
        if stopped:
            return stopped
        info = bring_up(port)
    new = server_health(info) or {}
    say(f"talk: restarted on port {port}: pid {new.get('pid')}, code {new.get('code')}, "
        f"{new.get('open', 0)} call(s) carried over")
    return 0


def stop_server(port: int, info: dict, health: dict) -> int:
    """Stop the server, its open calls kept for the next one; 0 once the port is free, else 2."""
    try:
        server_request(info, "POST", "/api/quit", {"handover": True})
    except urllib.error.HTTPError as err:
        try:
            message = json.loads(err.read()).get("error")
        except (OSError, ValueError, AttributeError):
            message = None
        say(f"talk: the server (pid {health.get('pid')}) refused to stop: {message or f'HTTP {err.code}'}; "
            "nothing was changed")
        return 2
    except (urllib.error.URLError, OSError, ValueError):
        pass
    deadline = time.time() + PORT_WAIT_S + HANDOVER_S
    while (server_health(info) or port_held(port)) and time.time() < deadline:
        time.sleep(0.2)
    if server_health(info) or port_held(port):
        say(f"talk: the server (pid {health.get('pid')}) did not stop when asked; nothing was changed. "
            f"`kill {health.get('pid')}` stops it" + (" and keeps its calls for the next server" if health.get("handover") else ""))
        return 2
    return 0


def install_service(port: int) -> int:
    """Run the server under launchd from now on. A server a session started is stopped first, its
    calls handed over to the service, so its environment stops mattering at once."""
    info = running_server(port)
    health = (server_health(info) or {}) if info else {}
    if info and not health.get("service"):
        if (health.get("open", health.get("calls")) or 0) and not health.get("handover"):
            say(f"talk: the server (pid {health.get('pid')}) would end its open calls if stopped; "
                "install the service once they have ended")
            return 2
        stopped = stop_server(port, info, health)
        if stopped:
            return stopped
    elif info is None and port_held(port):
        raise SystemExit(f"talk: {port_report(port)}")
    try:
        spec = talk_service.install(Path(__file__).resolve(), port, talk_files.run_dir() / "server.log")
    except (talk_service.ServiceError, OSError, subprocess.TimeoutExpired) as err:
        say(f"talk: the service was not installed: {err}")
        return 2
    info = service_up(port)
    new = server_health(info) or {}
    deadline = time.time() + 25  # the engine is chosen off the loop: the key command may take a while
    while not new.get("engine") and time.time() < deadline:
        time.sleep(0.5)
        new = server_health(info) or new
    env = spec["EnvironmentVariables"]
    speech_from = (f"key from `{env['TALK_AZURE_KEY_COMMAND']}`" if env.get("TALK_AZURE_KEY_COMMAND")
                   else f"TALK_SPEECH={env.get('TALK_SPEECH')}")
    say(f"talk: installed {talk_service.plist_path()}; launchd runs the server (pid {new.get('pid')}, "
        f"{new.get('open', 0)} call(s) carried over), speaking with {new.get('engine') or 'an engine still being chosen'} "
        f"({speech_from})")
    say("talk: install it again after the speech settings change; a session's own environment no longer matters")
    return 0


def uninstall_service(port: int) -> int:
    if not talk_service.uninstall():
        say("talk: the service was not installed")
        return 0
    say(f"talk: removed {talk_service.LABEL}; its open calls are kept, and the next launch starts a server itself")
    return 0


def launch(args) -> int:
    info = start_server(args.port)
    body = {"topic": args.topic, "code": str(args.code) if args.code else None,
            "out": str(args.out.resolve()) if args.out else None,  # none: the call's files go in its note folder
            "voice": args.voice, "language": args.language, "idle_minutes": args.idle_minutes,
            "stage_base": args.stage_base, "cwd": str(Path.cwd())}
    try:
        got = server_request(info, "POST", "/api/calls", body, timeout=REGISTER_S)
    except urllib.error.HTTPError as err:
        try:
            message = json.loads(err.read()).get("error")
        except (OSError, ValueError, AttributeError):
            message = None
        say(f"talk: {message or f'the server refused the call: HTTP {err.code}'}")
        return 2
    except (urllib.error.URLError, OSError) as err:
        say(f"talk: the server stopped answering: {err}")
        return 1
    for line in got.get("lines", []):
        say(line)
    local = f"http://127.0.0.1:{info['port']}{got['path']}"
    say(f"Open {local}")
    if args.url_base:
        say(f"Link {args.url_base.rstrip('/')}{got['path']}")
    say(f"Stage {got['stage_url']} (folder {got['stage_cwd']}, slug {got['stage_slug']}, "
        f"sid {got.get('stage_sid') or got['stage_slug']})")
    say(f"Call {got['call']}")
    if args.url_base:
        say(f"Calls {args.url_base.rstrip('/')}/")
    if not args.no_open:
        open_page(local)
    return 0


def open_page(url: str) -> None:
    """Open the page the way the session's own `open` would. On macOS, Python's
    webbrowser goes through AppleScript to whichever Chrome window had focus,
    which skips the Claude launcher's browser-shim (env libexec/claude/
    browser-shim/open) and could land in another account's Chrome. The `open`
    first on PATH is that shim inside a launched session."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    webbrowser.open(url)


# ---------------------------------------------------------------------------
# Doctor: the speech engine, a round trip through it, the stage's daemon
# ---------------------------------------------------------------------------


def doctor(args) -> int:
    ok = True
    try:
        chosen = speech.engine().NAME
        if speech.key_failure and chosen != "Azure":
            say(f"[--] TALK_AZURE_KEY_COMMAND is set but gave no key: {speech.key_failure}")
        info = speech.ensure_running(say=say)
        say(f"[ok] {speech.describe(info)}")
    except speech.SpeechError as err:
        say(f"[FAIL] {err}")
        return 1
    for line in talk_account.lines(talk_account.view()):
        say(line)
    phrase = "The doorbell is ready."
    voice, problem = speech.resolve_voice(args.voice)
    say(f"[--] voice: {problem}" if problem else f"[ok] voice {voice}")
    try:
        t = time.time()
        made = speech.speak(phrase, voice, wav=True)
        say(f"[ok] text to speech in {time.time() - t:.1f}s, {len(made.words)} words timed")
        t = time.time()
        heard = speech.transcribe(made.audio, "en")
        good = "doorbell" in heard.lower()
        ok &= good
        say(f"[{'ok' if good else 'FAIL'}] speech to text heard {heard!r} in {time.time() - t:.1f}s")
        if chosen == "Azure":
            accepted, why = talk_account.probe(speech.transcribe, made.audio)
            say(talk_account.concurrency_line(accepted, talk_account.CONCURRENT, why))
    except speech.SpeechError as err:
        ok = False
        say(f"[FAIL] {err}")
    problem = stage_mod.daemon_status()
    ok &= not problem
    say(f"[FAIL] webcompanion daemon (the stage): {problem}" if problem else "[ok] webcompanion daemon (the stage)")
    info = running_server(args.port)
    health = server_health(info) if info else None
    if health:
        stale = "" if health.get("code") == code_version() else (
            "; it runs older code: `talk.py --restart` updates it and keeps its calls" if health.get("handover")
            else "; it runs older code and updates once its calls end")
        say(f"[ok] talk server on port {args.port}, pid {health.get('pid')}, "
            f"{health.get('open', health.get('calls'))} call(s) open{stale}")
        holder = port_holder(args.port)
        if holder and str(health.get("pid")) not in holder.split(","):
            ok = False
            say(f"[FAIL] the server file names pid {health.get('pid')}, but pid {holder} listens on port {args.port}")
        engine = health.get("engine")
        if engine and engine != "choosing" and engine != speech.name():
            say(f"[--] the server speaks with {engine}, while this environment would choose {speech.name()}; "
                "it changes when the server restarts")
    elif port_held(args.port):
        ok = False
        say(f"[FAIL] no talk server this launch can reach, yet {port_report(args.port)}")
    else:
        say(f"[--] no talk server on port {args.port}; the first call starts it")
    say("all checks passed" if ok else "some checks failed")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A spoken conversation with a Claude Code session.")
    parser.add_argument("--topic", help="what the call is about (required unless --doctor)")
    parser.add_argument("--code", type=Path, help="the folder [[show code: ...]] reads from, and the stage's folder")
    parser.add_argument("--out", type=Path, help="where the transcript and audio go (default: the call's note folder, which stays after the call)")
    parser.add_argument("--voice", default=os.environ.get("TALK_VOICE"),
                        help="an Azure neural voice (default en-US-AvaMultilingualNeural), or with TALK_SPEECH=local "
                             "a Piper voice (default en_US-amy-medium)")
    parser.add_argument("--language", choices=list(speech.LANGUAGES), default=os.environ.get("TALK_LANGUAGE", "auto"),
                        help="the language the page listens for first; auto detects it; the page can switch "
                             "(default auto)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("TALK_PORT", DEFAULT_PORT)))
    parser.add_argument("--url-base", default=os.environ.get("TALK_URL_BASE"),
                        help="this server's https address (scheme and host), as the browser reaches it; "
                             "printed as the Link line")
    parser.add_argument("--stage-base", default=os.environ.get("TALK_STAGE_BASE"),
                        help="the webcompanion daemon's address as reached from the browser "
                             "(scheme and host); default: the daemon's own")
    parser.add_argument("--no-open", action="store_true", help="don't open the page in the default browser")
    parser.add_argument("--idle-minutes", type=int, default=60, help="end the call after this long with no turn and no doorbell")
    parser.add_argument("--doctor", action="store_true", help="check the speech engine with a round trip, and the stage")
    parser.add_argument("--restart", action="store_true",
                        help="replace the running server with one on this code, keeping its open calls")
    parser.add_argument("--serve", action="store_true",
                        help="run the server that holds every call of this machine; a launch starts it itself")
    parser.add_argument("--stay", action="store_true", help="with --serve: keep running with no call (launchd)")
    parser.add_argument("--install-service", action="store_true",
                        help="run the server under launchd, with this shell's speech settings (macOS)")
    parser.add_argument("--uninstall-service", action="store_true", help="stop running the server under launchd")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.serve:
        return asyncio.run(run_server(args.port, stay=args.stay))
    if args.install_service:
        return install_service(args.port)
    if args.uninstall_service:
        return uninstall_service(args.port)
    if args.restart:
        return restart_server(args.port)
    if args.code:
        args.code = args.code.expanduser().resolve()
        if not args.code.is_dir():
            parser.error(f"--code: not a folder: {args.code}")
    if args.doctor:
        return doctor(args)
    if not args.topic:
        parser.error("--topic is required")
    return launch(args)


def machine_name(environ=None) -> str:
    """The name of this machine as Talk's page shows it beside the title, so the pages of two machines are told apart:
    TALK_MACHINE_NAME, else the host's short name."""
    env = os.environ if environ is None else environ
    return (env.get("TALK_MACHINE_NAME") or "").strip()[:24] or socket.gethostname().split(".")[0]


def host_persona(host: str, environ=None) -> str:
    """The persona an address is for: the first label of the host names a persona that is set up (`mandy.mac...` opens
    Talk on Mandy, as `/p/mandy` does, and is installed as Mandy's own app). Any other host: none."""
    label = (host or "").split(":")[0].split(".")[0].lower()
    return label if label and talk_personas.find(label, environ) else ""


GONE_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Talk</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#F5F6F8;color:#1B2230;
font:15px/1.6 Inter,system-ui,-apple-system,sans-serif;padding:0 16px}main{max-width:420px}h1{font-size:18px;margin:0 0 6px}
p{margin:0;color:#667085}</style></head><body><main><h1>This call link is not active</h1>
<p>The call may have ended, or the link is incomplete. Ask the Claude session for the current link.</p></main></body></html>"""


# The call page and the list of calls live in static/. All of it is read once, when the server
# starts, so a page reloaded after a git pull still gets markup and code of one version; a launch
# replaces a server whose code is stale (code_version).
PAGE = (STATIC_DIR / "call.html").read_text()
NOTES_PAGE = (STATIC_DIR / "notes.html").read_text()
STATIC = {path.name: path.read_bytes() for path in STATIC_DIR.iterdir() if path.suffix in STATIC_TYPES}
# The backdrop looks are a page file the package carries (webcompanion.shared), served here beside the call page's own.
STATIC["backdrop.min.css"] = webcompanion_shared.read_static("backdrop.min.css").encode("utf-8")


HOME_LOCKED = GONE_PAGE.replace("This call link is not active", "Open Talk on its own computer").replace(
    "The call may have ended, or the link is incomplete. Ask the Claude session for the current link.",
    "Talk opens in a browser on the computer it runs on, or in one that has opened a call's link.")
assert HOME_LOCKED != GONE_PAGE


if __name__ == "__main__":
    sys.exit(main())
