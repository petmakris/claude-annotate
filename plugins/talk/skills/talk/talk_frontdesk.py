"""The front desk of hands-free "Only me": for each sentence heard, decide whether it was meant for the answerer.

`skip`: too short to be a turn (counting, "ok"); `send`: a turn; `hold`: probably not meant for it (music, another person,
the user talking to themselves), kept in `call.held` with a way to send it anyway. Pure rules first; a lean Claude (the
talker's way, no tools) decides the rest within a short budget and any failure means `send`.
"""

from __future__ import annotations

import os
import re

import talk_meeting as meeting

MODEL = os.environ.get("TALK_FRONTDESK_MODEL", "claude-haiku-5-5")
TIMEOUT_S = float(os.environ.get("TALK_FRONTDESK_TIMEOUT", "1.5"))
FOLLOW_UP_S = meeting.FOLLOW_UP_S
SHORT_WORDS = 3
HELD_KEEP = 5

RULES = """You are the front desk of a voice assistant that listens all the time while its owner is alone (walking, at the gym,
at a desk). The microphone also hears music, other people and the owner talking to themselves. For the last sentence heard,
decide whether the owner is talking TO the assistant (a question, a request, an instruction, a reply to what it just said, a
thought they want help with) or not (a song, a conversation with someone else, a phone call, muttering, counting, a remark to
no one). When in doubt, it is for the assistant. Reply with exactly one word: SEND or HOLD."""


def enabled() -> bool:
    return os.environ.get("TALK_FRONTDESK", "1").strip().lower() not in ("0", "false", "no", "off")


def quick(text: str, name: str, spellings=(), answered_ago: float | None = None, asked_back: bool = False,
          is_command=None) -> str | None:
    """The decision that needs no model, else None. The name starting the sentence sends it; a sentence of at most three words
    that is no question and no command is skipped; within 20 s after an answer it is sent. `asked_back`: the last answer
    ended in a question, so a short reply is for it."""
    named, _ = meeting.name_lead(text, name, spellings)
    if named:
        return "send"
    short = len(meeting.words_of(text)) <= SHORT_WORDS
    follows = answered_ago is not None and 0 <= answered_ago <= FOLLOW_UP_S
    question = text.rstrip().endswith("?") or meeting.asks_or_instructs(text)
    command = bool(is_command(text)) if is_command else False
    if short and not question and not command and not (follows and asked_back):
        return "skip"
    if follows:
        return "send"
    return None


def prompt_for(text: str, recent: list[dict], name: str) -> str:
    out = [f"The assistant's name is {name}.", "", "The last few turns:"]
    for turn in recent[-6:]:
        who = "Owner" if turn.get("who") == "you" else "Assistant"
        out.append(f"{who}: {str(turn.get('text') or '').strip()[:300]}")
    if len(out) == 3:
        out.append("(none yet)")
    out += ["", f"The sentence just heard: {text}", "", "SEND or HOLD?"]
    return "\n".join(out)


async def decide(text: str, recent: list[dict], name: str, *, spellings=(), answered_ago: float | None = None,
                 asked_back: bool = False, is_command=None, runner=None, timeout: float | None = None) -> str:
    """"send", "hold" or "skip" for one live sentence. Never raises; a model that fails or is too slow means "send"."""
    got = quick(text, name, spellings, answered_ago, asked_back, is_command)
    if got:
        return got
    run = runner or meeting.lean_claude
    try:
        raw = await run(RULES, prompt_for(text, recent, name), MODEL, timeout or TIMEOUT_S)
    except Exception:  # noqa: BLE001 - a front desk that fails lets the sentence through
        return "send"
    return "hold" if raw and re.match(r"\W*hold\b", raw, re.IGNORECASE) else "send"
