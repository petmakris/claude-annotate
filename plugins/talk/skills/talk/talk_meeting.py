"""Hands-free in a meeting: what the Mac's ears hear is sorted by `classify`, kept as heard lines, and a lean Claude keeps notes.

Pure parts first (no I/O, so every rule is a plain test): `classify` decides what one heard line is, `Meeting` holds the state
a call carries (notes, heard lines, the open question, what is released to be spoken), `Keeper` writes the notes when a gap comes.
The server (talk.py) owns the ears, the speech engine and the turns; this file knows none of them.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

HEARD_KEEP = 400            # heard lines kept in the state
HEARD_SHOWN = 30            # the last ones a page is given
CONTEXT_S = 900.0           # the answerer is given the last 15 minutes of heard lines
CONTEXT_LINES = 200
ECHO_AFTER_S = 1.0          # her own voice is still in the room this long after it ended
WINDOW_S = 6.0              # the name alone opens a window for the question
ADDITION_S = 8.0            # "and ..." joins an open question this long
FOLLOW_UP_S = 20.0          # after her answer, a question or an instruction is for her without her name
GAP_S = 1.5                 # quiet this long after speech: an answer may be spoken, notes may be kept
KEEP_LINES = 4              # new heard lines that make a keep worth a call
NOTE_WORDS = 15
KEEPER_MODEL = os.environ.get("TALK_KEEPER_MODEL", "claude-haiku-5-5")

RULES = ("You were called by name in a meeting, and your answer is spoken to the room. Answer as a hook, not a lecture: "
         "the verdict first, then the one fact that matters most or surprises, in as few words as it takes (one short "
         "sentence is best, two at most). Leave every detail out, so the room asks for it if it wants it; a good answer "
         "makes the next question obvious. Never hold back the answer itself to make people ask: only the detail. Stop right "
         "after the hook. A lecture: \"Not yet. The migration waits for a sign-off planned for Thursday, and the report reads "
         "from the migrated tables, so...\"; a hook: \"No: one sign-off blocks it, and it isn't ours.\" An \"I don't know\" is "
         "one sentence too, with at most the one thing you do know. Start "
         "with the subject (\"About the income model: ...\"). Never name who asked: voices are not told apart. Say "
         "\"I don't know\" when neither the meeting nor your own knowledge holds it. End with [[quiet]] when the room already "
         "settled the question and you agree.")
QUIET = re.compile(r"\[\[\s*quiet\s*\]\]", re.IGNORECASE)
SETTLED_TAG = "settled by the room"
SETTLED_TEXT = "The room settled this."


# ---- words ---------------------------------------------------------------------------------------------------------------

def words_of(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


_ENDINGS = ("ie", "ee", "ey", "y", "i")


def sound_key(word: str) -> str:
    """How a recogniser may spell a name, folded: Mandy, Mandi, Mandie and Mindy share one key."""
    w = re.sub(r"[^a-z]", "", word.lower())
    for end in _ENDINGS:
        if len(w) > len(end) + 2 and w.endswith(end):
            w = w[:-len(end)]
            break
    w = re.sub(r"[aeiou]", "a", w)
    return re.sub(r"a+", "a", w) + "|"


def is_name(word: str, name: str, spellings=()) -> bool:
    """`word` is the answerer's name. Claude only as written (Clod and Cloud are common words); another name by its listed
    spellings and by sound."""
    w, n = word.lower(), name.lower()
    if w == n or w in {s.lower() for s in spellings}:
        return True
    if n == "claude" or len(n) < 4:
        return False
    return sound_key(w) == sound_key(n)


_WORD = re.compile(r"[^\W_][\w'’]*")
_TAIL = re.compile(r"[\s,.:;!?…-]*")
LEADS = ("hey", "ok", "okay")


def name_lead(text: str, name: str, spellings=()) -> tuple[bool, str]:
    """(the text starts with her name, optionally after hey/ok/okay; what follows it). A name later in a sentence is nothing."""
    pos = len(text) - len(text.lstrip(" \t\r\n.,;:!?…-\"'“”"))
    m = _WORD.match(text, pos)
    if not m:
        return False, text
    if m.group().lower() in LEADS:
        pos = m.end()
        pos += _TAIL.match(text, pos).end() - pos
        m = _WORD.match(text, pos)
        if not m:
            return False, text
    if not is_name(m.group().strip("'’"), name, spellings):
        return False, text
    end = m.end()
    if text[end:end + 2].lower() in ("'s", "’s"):
        return False, text
    return True, text[end + (_TAIL.match(text, end).end() - end):].strip()


COMMANDS = {"stop": "stop", "stop talking": "stop", "be quiet": "stop",
            "stop listening": "pause", "pause listening": "pause",
            "listen again": "listen", "start listening": "listen", "resume listening": "listen",
            "go on": "go_on", "carry on": "go_on", "continue": "go_on", "keep going": "go_on", "go ahead": "go_on"}


def command_after_name(rest: str) -> str | None:
    words = [w for w in words_of(rest) if w != "please"]
    return COMMANDS.get(" ".join(words))


_ASK_FIRST = {"what", "whats", "why", "how", "when", "where", "who", "whom", "whose", "which", "is", "are", "was", "were",
              "do", "does", "did", "can", "could", "would", "will", "should", "shall", "has", "have", "had", "may", "might",
              "isn't", "aren't", "don't", "doesn't", "won't", "wouldn't", "couldn't", "shouldn't",
              "τι", "πώς", "πως", "γιατί", "πότε", "πού", "ποιος", "ποια", "ποιο", "μπορείς", "είναι"}
_INSTRUCTION = {"tell", "show", "explain", "give", "list", "summarize", "summarise", "say", "repeat", "check", "find", "open",
                "add", "remove", "make", "describe", "compare", "calculate", "look", "read", "search", "remind", "note",
                "write", "send", "set", "put", "create", "draft", "clarify", "define", "name", "spell", "translate",
                "πες", "δείξε", "εξήγησε", "βρες", "γράψε"}
_NOT_NAMES = {"well", "so", "ok", "okay", "yes", "yeah", "no", "now", "right", "also", "and", "but", "actually", "sorry",
              "thanks", "thank", "hmm", "oh", "hey", "then", "anyway", "first", "second", "finally", "however", "maybe",
              "honestly", "basically", "look", "listen", "see", "wait", "alright", "great", "good", "fine", "sure"}


def asks_or_instructs(text: str) -> bool:
    """A question or an instruction: it ends in a question mark, or starts like one."""
    if text.rstrip().endswith(("?", "؟", ";")) and len(words_of(text)) >= 2:
        return True
    words = words_of(text)
    return bool(words) and (words[0] in _ASK_FIRST or words[0] in _INSTRUCTION) and len(words) >= 2


def names_someone_else(text: str, name: str, spellings=()) -> bool:
    """The line starts with another person's name: a capitalised first word and a comma ("John, can you ...")."""
    m = re.match(r"\W*([A-ZΑ-Ω][\w'’-]*)\s*,", text)
    if not m:
        return False
    first = m.group(1)
    return first.lower() not in _NOT_NAMES and not is_name(first, name, spellings)


def starts_with_addition(text: str) -> str | None:
    """The words after a leading "and", "also" or "and also"; None when the line starts with none of them."""
    m = re.match(r"\W*(?:and\s+also|and|also)\b[\s,.:;!?…-]*", text, re.IGNORECASE)
    return text[m.end():].strip() if m else None


# ---- the classifier ------------------------------------------------------------------------------------------------------

@dataclass
class Ctx:
    """What `classify` knows besides the words. Times are epoch seconds."""
    name: str = "Claude"
    spellings: tuple = ()
    now: float = 0.0
    paused: bool = False
    voice_playing: bool = False        # her voice is playing now
    voice_ended_at: float | None = None  # when it last stopped
    echo: bool = False                 # the words repeat her last answer (Call.echo_of)
    backchannel: bool = False          # "mm", "ok" (is_backchannel)
    window_until: float = 0.0          # the name alone was said: the next line is the question until this time
    open_at: float | None = None       # a question waits for its answer; when its last line came
    answer_ended_at: float | None = None  # when her last answer finished playing


@dataclass
class Verdict:
    kind: str       # echo | dropped | command | call | window | addition | followup | heard
    text: str = ""  # the question's words (call, addition, followup), else the line
    command: str = ""  # stop | pause | listen | go_on, for kind command
    why: str = ""

    def question(self) -> bool:
        return self.kind in ("call", "addition", "followup")


def classify(text: str, ctx: Ctx) -> Verdict:
    """What one heard line is, in this order: her own voice; a command; a call by name; the question after a name said alone;
    an addition to the open question; a follow-up in the 20 s after her answer; otherwise a heard line."""
    text = text.strip()
    named, rest = name_lead(text, ctx.name, ctx.spellings)
    command = command_after_name(rest) if named else None
    playing = ctx.voice_playing or (ctx.voice_ended_at is not None and 0 <= ctx.now - ctx.voice_ended_at <= ECHO_AFTER_S)
    # Her own voice comes back through the Mac's sound and the room: a line that repeats her answer is dropped, and so is a
    # fragment of two words or less while she speaks. Anything longer said while she speaks is the room talking over her:
    # it is kept (talk.py then makes her yield), never thrown away for its timing alone.
    if ctx.echo and not command:
        return Verdict("echo", text, why="her answer repeated")
    if playing and not command and len(text.split()) < 3:
        return Verdict("echo", text, why="her own voice")
    if ctx.paused:
        if command == "listen":
            return Verdict("command", text, command="listen")
        return Verdict("dropped", text, why="paused")
    if command:
        return Verdict("command", text, command=command)
    if named:
        return Verdict("call", rest, why="name") if rest else Verdict("window", "", why="name alone")
    if ctx.window_until and ctx.now <= ctx.window_until and not ctx.backchannel:
        return Verdict("call", text, why="window")
    if ctx.open_at is not None and ctx.now - ctx.open_at <= ADDITION_S:
        more = starts_with_addition(text)
        if more:
            return Verdict("addition", more, why="and")
    if (ctx.answer_ended_at is not None and 0 <= ctx.now - ctx.answer_ended_at <= FOLLOW_UP_S
            and asks_or_instructs(text) and not names_someone_else(text, ctx.name, ctx.spellings)):
        return Verdict("followup", text, why="20 s window")
    if ctx.backchannel:
        return Verdict("dropped", text, why="backchannel")
    return Verdict("heard", text)


# ---- the state a call carries --------------------------------------------------------------------------------------------

def clock_of(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def shorten(text: str, words: int = NOTE_WORDS) -> str:
    parts = str(text or "").split()
    return " ".join(parts[:words])


def split_quiet(text: str) -> tuple[str, bool]:
    """The answer without its [[quiet]] tag, and whether it had one: the room settled it, so it is not spoken."""
    quiet = bool(QUIET.search(text))
    return QUIET.sub("", text).strip(), quiet


class Meeting:
    """One call's meeting: its heard lines and notes, the question that waits, and what may be spoken."""

    def __init__(self, name: str, spellings=(), folder: Path | None = None, clock=time.time):
        self.name, self.spellings = name, tuple(spellings)
        self.folder, self.clock = folder, clock
        self.on = True
        self.paused = False
        self.since = clock()
        self.notes: list[dict] = []     # {"at", "text"}
        self.heard: list[dict] = []     # {"id", "at", "text"}
        self.seq = 0
        self.window_until = 0.0
        self.open: dict | None = None   # the question that waits: {"at": its last line, "entry": the you entry}
        self.released: set[int] = set()  # answers whose voice may play
        self.pending: list[int] = []    # answers ready, waiting for a gap
        self.yielded = False
        self.stops = 0                  # counts "stop" commands, for a page that must cut at once
        self.voice_start = self.voice_end = 0.0
        self.answer_ended_at: float | None = None
        self.last_speech_end = 0.0
        self.ears = {"ok": True, "why": "", "level": 0.0}
        self.kept_upto = 0              # heard ids a keep has taken
        self.qa: list[dict] = []        # {"question", "answer"} not kept yet

    # -- files
    def log(self, kind: str, **fields) -> None:
        if self.folder is None:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with (self.folder / "meeting.jsonl").open("a") as f:
                f.write(json.dumps({"kind": kind, **fields}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # -- the classifier's view
    def voice_playing(self, now: float) -> bool:
        return self.voice_start <= now < self.voice_end

    def ctx(self, now: float, echo: bool = False, backchannel: bool = False) -> Ctx:
        return Ctx(name=self.name, spellings=self.spellings, now=now, paused=self.paused,
                   voice_playing=self.voice_playing(now), voice_ended_at=self.voice_end or None, echo=echo,
                   backchannel=backchannel, window_until=self.window_until,
                   open_at=self.open["at"] if self.open else None, answer_ended_at=self.answer_ended_at)

    # -- heard lines
    def hear(self, text: str, at: float) -> dict:
        self.seq += 1
        line = {"id": self.seq, "at": at, "text": text}
        self.heard.append(line)
        del self.heard[:-HEARD_KEEP]
        self.log("heard", **line)
        return line

    def lines_since(self, at: float) -> list[dict]:
        return [line for line in self.heard if line["at"] > at]

    def unkept(self) -> list[dict]:
        return [line for line in self.heard if line["id"] > self.kept_upto]

    # -- the question that waits
    def ask(self, at: float, entry: int | None, text: str) -> None:
        self.window_until = 0.0
        self.open = {"at": at, "entry": entry}
        self.log("question", at=at, text=text)

    def answered(self) -> None:
        self.open = None

    def is_open(self, now: float) -> bool:
        return self.open is not None or now <= self.window_until

    # -- her voice
    def answer_ready(self, entry: int, question: str = "", answer: str = "") -> None:
        self.pending.append(entry)
        self.qa.append({"question": question, "answer": answer})
        self.log("answer", entry=entry, question=question, text=answer)

    def quiet_now(self, now: float, speaking_for: float) -> bool:
        return speaking_for <= 0 and now - self.last_speech_end >= GAP_S

    def release(self, now: float, seconds: float) -> list[int]:
        """The answers waiting may be spoken now; `seconds` is how long they take. Returns the ones released."""
        out, self.pending = self.pending, []
        if out:
            self.released.update(out)
            self.yielded = False
            self.voice_start = now
            self.voice_end = max(now, self.voice_end) + seconds
            self.answer_ended_at = self.voice_end
        return out

    def settle(self, entry: int) -> None:
        """An answer the room settled: never played, never held."""
        self.released.add(entry)

    def stop_voice(self, now: float) -> None:
        """"<name>, stop": the voice is cut. Nothing waiting is spoken either."""
        self.stops += 1
        self.yielded = True
        self.voice_end = min(self.voice_end, now)
        if self.pending:
            self.released.update(self.pending)  # shown, never read out
            self.pending = []

    def talked_over(self, now: float, speaking_for: float) -> bool:
        """Speech over her voice for more than a second: she finishes the sentence and stops, until "<name>, go on"."""
        if self.voice_playing(now) and speaking_for > 1.0 and not self.yielded:
            self.yielded = True
            return True
        return False

    # -- what a page and an answerer are given
    def view(self, now: float) -> dict:
        return {"on": self.on, "paused": self.paused, "name": self.name, "since": self.since, "notes": list(self.notes),
                "heard": self.heard[-HEARD_SHOWN:], "open": self.is_open(now), "ears": dict(self.ears), "stop": self.stops}

    def context(self, now: float) -> dict:
        """The notes and the last 15 minutes of heard lines, as an answerer is told them."""
        lines = [{"at": x["at"], "text": x["text"]} for x in self.heard if now - x["at"] <= CONTEXT_S][-CONTEXT_LINES:]
        return {"name": self.name, "notes": [dict(n) for n in self.notes], "lines": lines, "rules": RULES}


def context_text(ctx: dict) -> str:
    """The meeting as words, for an answerer that is given a message (Claude run by Talk)."""
    out = ["[The meeting so far.]"]
    if ctx.get("notes"):
        out.append("Notes kept:")
        out += [f"- {clock_of(n['at'])} {n['text']}" for n in ctx["notes"]]
    if ctx.get("lines"):
        out.append("Said in the room, last 15 minutes (voices are not told apart):")
        out += [f"{clock_of(x['at'])} {x['text']}" for x in ctx["lines"]]
    if len(out) == 1:
        out.append("Nothing has been said yet.")
    return "\n".join(out)


def duration_of(entry: dict) -> float:
    """How long an answer plays: its last word's end when known, else a guess from its length."""
    words = entry.get("words") or []
    try:
        if words:
            return float(words[-1][2])
    except (TypeError, ValueError, IndexError, KeyError):
        pass
    return max(1.0, len(str(entry.get("text") or "")) / 14.0)


# ---- a lean Claude -------------------------------------------------------------------------------------------------------

async def lean_claude(system: str, prompt: str, model: str, timeout: float) -> str | None:
    """`claude -p` as talker.py runs it: no tools, no MCP servers, no settings. The words it printed, or None on any failure."""
    import talker
    cmd = [talker.claude_bin(), "-p", "--model", model, "--output-format", "text", "--tools", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "", "--system-prompt", system]
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, cwd=os.path.expanduser("~"))
        out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout)
    except (OSError, asyncio.TimeoutError) as error:
        print(f"meeting: lean claude {model}: {type(error).__name__}: {error}", flush=True)
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        return None
    if proc.returncode != 0:
        print(f"meeting: lean claude exited {proc.returncode}: {err.decode(errors='replace').strip()[:200]}", flush=True)
        return None
    return out.decode(errors="replace")


# ---- the notes -----------------------------------------------------------------------------------------------------------

KEEPER_RULES = """You keep the notes of a meeting you are listening to. You are given the notes so far (numbered) and the new lines
people said (voices are not told apart, and the recogniser makes mistakes).

Write a sentence only for: a decision, a task someone took, an open question, a contradiction, a correction. Otherwise write
nothing. Each sentence is plain words, at most 15 words, in the language the meeting is in. Never invent a name, a number or a
date that was not said. The notes are generic: no sections, no tables, no tickets, no counters, shaped for no kind of meeting.
When a new line corrects a note, replace that note instead of adding a second one.

Answer with only a JSON list. Each item is either a string (a new note) or {"replace": <note number>, "text": "<the corrected
sentence>"}. Answer [] when nothing is worth keeping."""


def keeper_prompt(notes: list[dict], lines: list[dict], qa: list[dict]) -> str:
    out = ["Notes so far:"]
    out += [f"{i}. {n['text']}" for i, n in enumerate(notes)] or ["(none)"]
    out += ["", "New lines:"]
    out += [f"{clock_of(x['at'])} {x['text']}" for x in lines]
    for pair in qa:
        out.append(f"(Someone asked you: {pair['question']} You answered: {pair['answer']})")
    out += ["", "Answer with the JSON list."]
    return "\n".join(out)


def parse_notes(raw: str | None) -> list:
    """The items of the model's JSON list (strings and replace objects); [] for anything else."""
    if not raw:
        return []
    start = raw.find("[")
    if start < 0:
        return []
    try:
        got, _ = json.JSONDecoder().raw_decode(raw[start:])
    except ValueError:
        return []
    return [x for x in got if isinstance(x, str) or (isinstance(x, dict) and "text" in x)] if isinstance(got, list) else []


class Keeper:
    """Writes a meeting's notes. Event-driven: `on_gap` is called when quiet follows speech; with at least KEEP_LINES new heard
    lines (or a question and its answer) it makes one lean Claude call, never two at once. What arrives meanwhile rides on the
    next keep."""

    def __init__(self, meeting: Meeting, runner=None, model: str | None = None, on_change=None, timeout: float = 60.0):
        self.m, self.runner = meeting, runner or lean_claude
        self.model, self.on_change, self.timeout = model or KEEPER_MODEL, on_change, timeout
        self.busy = False
        self.task: asyncio.Task | None = None

    def due(self) -> bool:
        return not self.busy and not self.m.paused and (len(self.m.unkept()) >= KEEP_LINES or bool(self.m.qa))

    def on_gap(self) -> asyncio.Task | None:
        if not self.due():
            return None
        self.busy = True   # at once, so a second gap before the task starts makes no second call
        self.task = asyncio.get_running_loop().create_task(self.keep())
        return self.task

    async def keep(self) -> list[dict]:
        """One keep: the notes it added or changed. Never raises."""
        self.busy = True
        m = self.m
        lines, qa = m.unkept(), list(m.qa)
        try:
            raw = await self.runner(KEEPER_RULES, keeper_prompt(m.notes, lines, qa), self.model, self.timeout)
        except Exception as err:  # noqa: BLE001 - a failed keep leaves the lines for the next one
            print(f"meeting: the notes keeper failed: {type(err).__name__}: {err}", flush=True)
            raw = None
        finally:
            self.busy = False
        if raw is None:
            return []
        m.kept_upto = max([m.kept_upto] + [x["id"] for x in lines])
        del m.qa[:len(qa)]
        at = (lines[-1]["at"] if lines else m.clock())
        changed = []
        for item in parse_notes(raw):
            if isinstance(item, str):
                text = shorten(item)
                if text:
                    note = {"at": at, "text": text}
                    m.notes.append(note)
                    m.log("note", **note)
                    changed.append(note)
                continue
            index, text = item.get("replace"), shorten(item.get("text"))
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(m.notes) and text:
                m.notes[index] = {"at": m.notes[index]["at"], "text": text}
                m.log("note_replace", index=index, text=text)
                changed.append(m.notes[index])
        if changed and self.on_change:
            self.on_change()
        return changed


# ---- the room settled it -------------------------------------------------------------------------------------------------

SETTLED_RULES = """You decide whether to speak an answer in a meeting. Someone asked you a question; while you worked, people in
the room kept talking. You are given the question, your answer and what was said since. Reply SETTLED when the room already
answered the question and agrees with your answer (so speaking it would repeat them), and SPEAK when anyone's words leave the
question open, or your answer adds a fact or differs. One word only."""


async def room_settled(question: str, answer: str, lines: list[dict], runner=None, model: str | None = None,
                       timeout: float = 8.0) -> bool:
    """True when the lines said after the question already settle it and agree with the answer. False on any doubt or failure."""
    if not lines:
        return False
    prompt = (f"Question: {question}\nYour answer: {answer}\nSaid since:\n"
              + "\n".join(f"{clock_of(x['at'])} {x['text']}" for x in lines))
    try:
        raw = await (runner or lean_claude)(SETTLED_RULES, prompt, model or KEEPER_MODEL, timeout)
    except Exception:  # noqa: BLE001
        return False
    return bool(raw) and raw.strip().lower().startswith("settled")
