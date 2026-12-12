"""The listening log: one row for every sound a call's ears or microphone gave, with what became of it and why.

Rows are appended to `heard.jsonl` in the call's note folder. A row changed later (a speaker label that arrives late) is
appended again with the same `n` and a higher `rev`: when the file is read, the last version of each `n` wins. `rev` counts
every add and update in the call, so a page asks for `?since=<rev>` and gets only what moved.

Pure parts and plain files: the server (talk.py) decides what each sound is and calls `HeardLog.add` with the verdict; this file
knows neither the ears nor the speech engine. Times are epoch seconds.
"""

from __future__ import annotations

import json
import threading
import time
import wave
from io import BytesIO
from pathlib import Path

import talk_meeting

FILE = "heard.jsonl"
NAMES_FILE = "speakers.json"  # {"Speaker 3": "Ana"}: the names given to speaker labels in this call
NAME_MAX = 40

# The engine's own word for what became of a sound, and the group the page colours it by.
GROUPS = {
    "call": "reached", "addition": "reached", "followup": "reached", "sent": "reached",
    "heard": "kept",
    "command": "control", "window": "control", "held": "control",
    "echo": "dropped", "dropped": "dropped", "paused": "dropped", "skipped": "dropped", "nowords": "dropped",
    "backchannel": "dropped", "ignored": "dropped", "lost": "dropped",
    "answer": "answer",
}
MODES = ("meeting", "only_me", "live")

# One plain sentence for each reason the meeting classifier gives (kind, why), for a line it kept or dropped.
MEETING_WHY = {
    ("echo", "her answer repeated"): "Repeats her own answer from the speakers.",
    ("echo", "her own voice"): "Her own voice, still in the room.",
    ("dropped", "paused"): "Listening is paused.",
    ("dropped", "backchannel"): "A short sound of agreement, not a question.",
    ("call", "name"): "Her name at the start.",
    ("call", "window"): "Said right after her name alone.",
    ("window", "name alone"): "Her name alone: the next words are the question.",
    ("addition", "and"): "Starts with \"and\": adds to the open question.",
    ("followup", "20 s window"): f"Within {talk_meeting.FOLLOW_UP_S:g} s of her answer.",
}

# What the front desk and the page's own rules decided in "Only me" and live mode: a fixed sentence for each, never a model's.
FRONT_DESK_SKIPPED = "The front desk judged it not meant for the assistant."
FRONT_DESK_HELD = "The front desk was unsure it was meant for the assistant, so it waits for you."
DANGLING = "The sentence stops mid-thought, so it waits a few seconds for its end."
SENT = "Sent to the assistant."
COMMAND = "A spoken command, not a question."
ECHO = "Repeats her own answer from the speakers."
BACKCHANNEL = "A short sound of agreement, not a question."
IGNORED = "Does not start with the keyword."
KEYWORD_ALONE = "The keyword alone: the question comes next."
RESTING = "Listening is paused."
NO_WORDS = "Sound with no words in it."
ANSWER = "Her answer, played to the room."


def group_of(verdict: str) -> str:
    return GROUPS[verdict]


def wav_seconds(wav: bytes) -> float | None:
    """The length of a WAV recording in seconds; None when it is not one."""
    try:
        with wave.open(BytesIO(wav)) as w:
            return round(w.getnframes() / w.getframerate(), 2)
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def meeting_why(verdict: talk_meeting.Verdict, text: str, ctx: talk_meeting.Ctx) -> str:
    """The plain sentence for what the classifier made of a line. A kept line says why it was not for her."""
    if verdict.kind == "command":
        return f"Her name, then the command \"{verdict.command}\"."
    said = MEETING_WHY.get((verdict.kind, verdict.why))
    if said:
        return said
    if verdict.kind == "heard":
        after = ctx.answer_ended_at is not None and 0 <= ctx.now - ctx.answer_ended_at <= talk_meeting.FOLLOW_UP_S
        if after and talk_meeting.asks_or_instructs(text) and talk_meeting.names_someone_else(text, ctx.name, ctx.spellings):
            return "Starts with another person's name, so not a follow-up."
        if after:
            return "Within 20 s of her answer, but not a question or an instruction."
        return "Not said to her: no name, kept for the notes."
    return (verdict.why[:1].upper() + verdict.why[1:] + ".") if verdict.why else f"Judged {verdict.kind}."


def verdict_name(verdict: talk_meeting.Verdict) -> str:
    """The log's word for a classifier verdict: a dropped line is `paused` or `backchannel`, by its reason."""
    if verdict.kind == "dropped":
        return "paused" if verdict.why == "paused" else "backchannel"
    return verdict.kind


def source_of(levels, start: float, end: float, slack: float = 0.2) -> str | None:
    """`computer` or `mic`: which input carried more energy while a sound lasted, from the readings (time, sys rms, mic rms) the
    ears gave. A reading stands for the 0.2 s before it. None when there is none, or both were the same."""
    sys_e = mic_e = 0.0
    seen = False
    for at, sys_rms, mic_rms in levels:
        if start <= at <= end + slack:
            sys_e += float(sys_rms or 0.0) ** 2
            mic_e += float(mic_rms or 0.0) ** 2
            seen = True
    if not seen or sys_e == mic_e:
        return None
    return "computer" if sys_e > mic_e else "mic"


def read_names(folder: Path | None) -> dict:
    """The names given to speaker labels in a call's `speakers.json`; empty when there are none."""
    if folder is None:
        return {}
    try:
        names = json.loads((Path(folder) / NAMES_FILE).read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in names.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(names, dict) else {}


def read(folder: Path | None, since: int = 0) -> dict:
    """The rows of a call's `heard.jsonl` with `rev` above `since`, the last version of each, the highest `rev`, and the
    speakers' `names` (always the whole map)."""
    last: dict[int, dict] = {}
    if folder is not None:
        try:
            lines = (Path(folder) / FILE).read_text().splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                row = json.loads(line)
                if isinstance(row, dict) and isinstance(row.get("n"), int) and row.get("rev", 0) >= last.get(row["n"], {}).get("rev", 0):
                    last[row["n"]] = row
            except ValueError:
                continue  # a line cut short by a crash
    rev = max((r.get("rev", 0) for r in last.values()), default=0)
    names = read_names(folder)
    return {"rows": sorted((r for r in last.values() if r.get("rev", 0) > since), key=lambda r: r["n"]), "rev": rev,
            "names": names}


SEPARATION_OFF = ("Speaker labels are off for this meeting: the Azure key allows one transcription at a time, "
                  "and the words come first.")


def too_many_transcriptions(err: Exception) -> bool:
    """Azure's answer when a key's concurrent transcriptions are used up (error 4429): a free key allows one."""
    return "4429" in str(err) or "concurrent transcriptions" in str(err)


def lost_why(err: Exception) -> str:
    """The reason a sound never became words, in one line."""
    if too_many_transcriptions(err):
        return "Azure refused it: the key allows fewer transcriptions at a time."
    return f"Azure could not turn it into words: {str(err).split('. ')[0][:120]}."


class HeardLog:
    """One call's listening log: rows kept in memory, each add or update also appended to the note folder's file.
    `folder` is a function, since a call learns its note folder after it is made; `on_change` is called after every add or
    update (the page's state version moves)."""

    SEGMENTS_KEPT = 300

    def __init__(self, folder, on_change=None, clock=time.time):
        self.folder, self.on_change, self.clock = folder, on_change, clock
        self._lock = threading.RLock()
        self._rows: dict[int, dict] = {}
        self._rev = 0
        self._names: dict[str, str] = {}
        self._loaded = False
        self._segments: list[tuple[float, float, str]] = []  # (start, end, speaker) the speaker separation gave

    def _load(self) -> None:
        """A server that carries on a call another one left reads what is already in the file."""
        if self._loaded:
            return
        self._loaded = True
        found = read(self.folder())
        self._rev = found["rev"]
        self._names = found["names"]
        for row in found["rows"]:
            self._rows[row["n"]] = row

    @property
    def rev(self) -> int:
        with self._lock:
            self._load()
            return self._rev

    def _write(self, row: dict) -> None:
        folder = self.folder()
        if folder is None:
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            with (Path(folder) / FILE).open("a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def add(self, mode: str, verdict: str, why: str, text: str = "", at: float | None = None, audio_s: float | None = None,
            confidence: float | None = None, source: str | None = None, speaker: str | None = None) -> dict:
        """Log one sound. Returns the row as stored."""
        with self._lock:
            self._load()
            self._rev += 1
            row = {"n": max(self._rows, default=0) + 1, "rev": self._rev, "at": round(at if at is not None else self.clock(), 2),
                   "mode": mode, "text": text, "audio_s": audio_s, "confidence": confidence, "source": source,
                   "speaker": speaker, "verdict": verdict, "group": group_of(verdict), "why": why}
            self._rows[row["n"]] = row
            if speaker is None and mode == "meeting":
                self._label(row)
            self._write(row)
        if self.on_change is not None:
            self.on_change()
        return dict(row)

    def update(self, n: int, **fields) -> dict | None:
        """Change a row: it is written again with the next `rev`. None when there is no such row or nothing changed."""
        with self._lock:
            self._load()
            row = self._rows.get(n)
            if row is None or all(row.get(k) == v for k, v in fields.items()):
                return None
            self._rev += 1
            row.update(fields, rev=self._rev)
            self._write(row)
        if self.on_change is not None:
            self.on_change()
        return dict(row)

    def since(self, rev: int = 0) -> dict:
        """{"rows": rows above `rev`, "rev": the current one}, as GET /api/heard answers."""
        with self._lock:
            self._load()
            return {"rows": [dict(r) for _, r in sorted(self._rows.items()) if r["rev"] > rev], "rev": self._rev,
                    "names": dict(self._names)}

    def name_speaker(self, speaker: str, name: str) -> bool:
        """Give a speaker label a name, or take it away with an empty one. Raises `rev`, so a page asks again. False when
        nothing changed."""
        name = " ".join(str(name).split())[:NAME_MAX]
        with self._lock:
            self._load()
            if self._names.get(speaker, "") == name:
                return False
            if name:
                self._names[speaker] = name
            else:
                self._names.pop(speaker, None)
            self._rev += 1
            folder = self.folder()
            if folder is not None:
                try:
                    Path(folder).mkdir(parents=True, exist_ok=True)
                    (Path(folder) / NAMES_FILE).write_text(json.dumps(self._names, ensure_ascii=False))
                except OSError:
                    pass
        if self.on_change is not None:
            self.on_change()
        return True

    # -- who was speaking: Azure's separation arrives after the words, or before them
    def speaker_heard(self, start: float, end: float, speaker: str) -> None:
        """The separation said `speaker` spoke between `start` and `end`: every meeting row it overlaps is labelled with the
        speaker that covers most of it."""
        with self._lock:
            self._load()
            self._segments.append((start, end, speaker))
            del self._segments[:-self.SEGMENTS_KEPT]
            touched = [r for r in self._rows.values() if r["mode"] == "meeting" and r.get("audio_s")
                       and r["at"] < end and r["at"] + r["audio_s"] > start]
        for row in touched:
            with self._lock:
                label = self._speaker_of(row)
            if label:
                self.update(row["n"], speaker=label)

    def _speaker_of(self, row: dict) -> str | None:
        start, end = row["at"], row["at"] + (row.get("audio_s") or 0)
        covered: dict[str, float] = {}
        for s, e, who in self._segments:
            span = min(end, e) - max(start, s)
            if span > 0:
                covered[who] = covered.get(who, 0.0) + span
        return max(covered, key=covered.get) if covered else None

    def _label(self, row: dict) -> None:
        """A row logged after the separation already spoke of its time."""
        if row.get("audio_s"):
            row["speaker"] = self._speaker_of(row)
