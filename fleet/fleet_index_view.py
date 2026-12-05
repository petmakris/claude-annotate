"""What a row of the session index says to a reader, worked out from its durable facts each time it is read.

Nothing here is stored: `real`, `hidden_by`, `hidden_why`, `day`, `time`, `title`, `title_was` and `fold` follow
from the row's kind, how it was started (`entrypoint`), its prompts (`turns`, `first_prompt`), its name and the
title the hub made once (`short_title`). Contract: `fleet/docs/session-index.md`, section 19.
Stdlib only, Python 3.9+, no fleet imports.
"""
import time

# why a row is not a real chat, in the order the rules are tried
HIDDEN_WHY = {
    "voice": "a Claude Voice topic",
    "job": "a detached job",
    "worker": "a script's one-shot call",
    "tool": "started by a program, not typed in a terminal or the app",
    "empty": "no prompt",
}
SENTENCE_SOURCES = ("prompt", "registry")  # a name taken from what was typed
SENTENCE_WORDS = 7       # a name of more words than this reads as a sentence, whatever its source
TITLE_MAX = 60           # a sentence shown before the hub made a title is cut to this


def hidden_by(row):
    """None for a real chat, else why not: voice, job, worker, tool or empty.

    - `kind` voice, job or worker: the recorder's facts (section 2.4).
    - tool: Claude Code says a program started it (`entrypoint` sdk-cli, sdk-ts, sdk-py: `claude -p` or the SDK).
    - empty: nobody asked anything (`turns` 0; or, before the turns are known, no first prompt and no name)."""
    kind = row.get("kind")
    if kind in ("voice", "job", "worker"):
        return kind
    if str(row.get("entrypoint") or "").startswith("sdk"):
        return "tool"
    turns = row.get("turns")
    if turns == 0:
        return "empty"
    if turns is None and not row.get("first_prompt") and not row.get("name"):
        return "empty"
    return None


def is_sentence(row):
    name = " ".join(str(row.get("name") or "").split())
    if not name:
        return False
    return row.get("name_source") in SENTENCE_SOURCES or len(name.split()) > SENTENCE_WORDS or name.endswith("…")


def _cut(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def title_of(row):
    """(title, title_was): the short title every surface shows, and the sentence it stands for ("" when the title
    is the name itself). A name of its own (renamed, a job's, a topic's) is the title. A sentence gives way to the
    title the hub made once (`short_title`); until then it is cut."""
    name = " ".join(str(row.get("name") or "").split())
    made = " ".join(str(row.get("short_title") or "").split())
    if name and not is_sentence(row):
        return name, ""
    if made:
        return made, name or _cut(row.get("first_prompt"), TITLE_MAX)
    if name:
        return _cut(name, TITLE_MAX), ""
    return _cut(row.get("first_prompt"), TITLE_MAX), ""


def last_at(row):
    """When the session was last seen: its end, else the hub's last change."""
    return row.get("ended") or row.get("updated") or row.get("started") or 0


def view(row):
    """The derived fields of one row. Day and time are in this machine's (the hub's) local time."""
    why = hidden_by(row)
    title, was = title_of(row)
    at = last_at(row)
    t = time.localtime(at) if at else None
    day = time.strftime("%Y-%m-%d", t) if t else ""
    return {"real": why is None, "hidden_by": why, "hidden_why": HIDDEN_WHY.get(why) if why else None,
            "day": day, "time": time.strftime("%H:%M", t) if t else "", "title": title, "title_was": was,
            "fold": "%s|%s" % (day, " ".join(title.lower().split()))}


FIELDS = ("real", "hidden_by", "hidden_why", "day", "time", "title", "title_was", "fold")
