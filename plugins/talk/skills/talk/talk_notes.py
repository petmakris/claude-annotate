"""Notes: what a call leaves behind, one folder each, kept after the call ends.

    <data folder>/notes/<call id>/
        note.json       kind, title, first words, times, state, the Claude session and folder that answer it
        state.json      the call's record as the server saves it (entries, boards, turns), with no token
        transcript.md   the conversation as plain text, written as it happens
        events.jsonl    what happened and when (a line said, Claude started and finished, the page got the answer or went quiet), from talk.note_event
        prompt.txt      the refined prompt, once there is one
        audio/          the answers' speech

A call is a note that is open. Closing the call never removes the folder. The list of notes is built by
scanning the `note.json` files, so there is no index to fall out of step with the folders.

talk.py writes a note as the call changes and reads it back for the Notes page; this file holds the shapes
and the folder, and knows nothing of the server.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

NOTE_FORMAT = 1
KINDS = ("dictated", "refined", "talked")  # how far a note got: words only, a prompt made, a conversation
FIRST_WORDS_MAX = 80
SECRET_KEYS = ("token", "pid")  # a note is read by people and sessions with cat: it never holds the call's key


def safe_id(note_id: str) -> str:
    """A folder name for a call id: only the name, never a path."""
    name = Path(str(note_id)).name
    return name if name not in ("", ".", "..") else "_"


def note_dir(root: Path, note_id: str) -> Path:
    return root / safe_id(note_id)


def first_words(text: str, limit: int = FIRST_WORDS_MAX) -> str:
    """The start of what was said, on one line, cut at a word."""
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(flat) <= limit:
        return flat
    cut = flat[:limit].rsplit(" ", 1)[0] or flat[:limit]
    return cut.rstrip(" ,;:.-") + "…"


def first_words_of(entries: list[dict], field: str = "") -> str:
    """The first thing the user said: their first turn, else the words waiting in the field."""
    for entry in entries or []:
        if entry.get("who") == "you" and str(entry.get("text") or "").strip():
            return first_words(entry["text"])
    return first_words(field)


def plain_text(topic: str, entries: list[dict], field: str = "") -> str:
    """The note as text to copy: each turn on its own paragraph, then the words not yet sent."""
    lines = []
    for entry in entries or []:
        who = entry.get("who")
        text = str(entry.get("text") or "").strip()
        if not text or entry.get("superseded") and who == "claude":
            continue
        if who == "you":
            lines.append(f"You: {text}")
        elif who == "claude":
            lines.append(f"Claude: {text}")
    if str(field or "").strip():
        lines.append(f"You (not sent): {field.strip()}")
    return "\n\n".join(lines)


def state_for_disk(snapshot: dict) -> dict:
    """The call's snapshot without what opens the call: the note is a record, not a way in."""
    return {k: v for k, v in snapshot.items() if k not in SECRET_KEYS}


def write_text(path: Path, text: str) -> None:
    # Imported here: talk_client and the activity hook import this folder by path, and only talk.py writes a note.
    from webcompanion import atomic
    atomic.write_text_atomic(path, text, mode=0o600)


def write(root: Path, note_id: str, note: dict, state: dict | None = None) -> Path:
    """note.json (and state.json when given) of a note, each whole or not at all."""
    folder = note_dir(root, note_id)
    write_text(folder / "note.json", json.dumps({"format": NOTE_FORMAT, **note}, indent=1))
    if state is not None:
        write_text(folder / "state.json", json.dumps(state_for_disk(state)))
    return folder


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read(root: Path, note_id: str) -> dict | None:
    """One note: its note.json, with the entries and the words in the field from state.json."""
    folder = note_dir(root, note_id)
    note = read_json(folder / "note.json")
    if note is None:
        return None
    state = read_json(folder / "state.json") or {}
    prompt = read_text(folder / "prompt.txt")
    return {"note": note, "entries": state.get("entries") or [], "field": state.get("field") or "",
            "prompt": prompt, "text": plain_text(note.get("title") or "", state.get("entries") or [], state.get("field") or "")}


def read_text(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


def scan(root: Path) -> list[dict]:
    """Every note's note.json, newest change first. A folder with no readable note.json is not a note."""
    try:
        folders = [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return []
    notes = []
    for folder in folders:
        note = read_json(folder / "note.json")
        if note and note.get("id") == folder.name:
            notes.append(note)
    return sorted(notes, key=lambda n: (float(n.get("updated") or 0), n.get("id", "")), reverse=True)
