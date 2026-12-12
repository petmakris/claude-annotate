"""A persona: a named answerer that lives in another service and is reached by its address.

A note can be answered by a session that listens, by Talk's own Claude run (talk_answerer.py), or by a persona. A
persona is any service that offers two routes:

    GET  <address>/persona   -> {"id", "name", "about", "holds", "placeholder", "voice"?}      its card
    POST <address>/ask       <- {"text", "thread", "turn", "asker", "door": "talk"}
                             -> lines of JSON: {"type": "status", "words"}, {"type": "alive"} (at least every 15 s)
                                and last, once, {"type": "answer", "ok", "text", "sources": [...], "stored": [...]}

`thread` is the note's id, so a note is one conversation for the persona; `turn` names the turn, so a turn asked again
after a restart is answered once. Closing the connection stops the run.

The setting `TALK_PERSONAS` lists them as `id=address` pairs, separated by spaces or commas. An address that is not
on this machine needs a token: `TALK_PERSONA_<ID>_TOKEN_COMMAND` is the command that prints it (a `-` in the id is a
`_` in the name), sent as `Authorization: Bearer`. Without one such a persona is listed as not available.

What a persona answers is text from outside: its words are shown plain (no board, scene or prompt tag of it is acted
on), at most one question card is kept, and a source is a link only when it is http or https. This file reads the
setting, fetches cards and runs one ask; it knows nothing of the server.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from urllib.parse import urlsplit

ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
CARD_TIMEOUT_S = 1.5
SILENCE_S = 60.0             # no line from the persona for this long: the run has failed
STATUS_EVERY_S = 15.0        # a run in progress tells the turn queue it is alive this often
TOKEN_TIMEOUT_S = 10.0
MAX_SOURCES = 8
MAX_STORED = 8
MAX_ANSWER = 20000
MAX_CHOICES = 5
NO_ANSWER = "the persona ended the turn with no words"

_ASK = re.compile(r"\[\[\s*ask\s*:\s*([^\[\]]*?)\s*\]\]\s*$", re.I)


@dataclass
class Persona:
    id: str
    url: str
    token_command: str = ""
    name: str = ""
    about: str = ""
    holds: str = ""
    placeholder: str = ""
    voice: str = ""
    spellings: tuple = ()   # other ways a recogniser writes its name, from its card (a meeting hears it by them)
    available: bool = False
    why: str = ""

    def public(self) -> dict:
        """What a page may know: never the address or the token command."""
        return {"id": self.id, "name": self.name or self.id, "about": self.about, "holds": self.holds,
                "placeholder": self.placeholder, "available": self.available, "why": self.why}


@dataclass
class Result:
    text: str = ""
    ask: dict | None = None
    sources: list[dict] = field(default_factory=list)
    stored: list[dict] = field(default_factory=list)
    error: str | None = None


# ---- the setting ----------------------------------------------------------------------------------------------------

def token_variable(persona_id: str) -> str:
    return "TALK_PERSONA_" + persona_id.upper().replace("-", "_") + "_TOKEN_COMMAND"


def web_address(url: str) -> bool:
    """An http or https address with a host. One that cannot be read (a bracket left open) is none, never an error."""
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def configured(environ=None) -> list[Persona]:
    """The personas the setting lists, in its order. A pair that is not `id=http(s) address` is left out."""
    environ = os.environ if environ is None else environ
    found, seen = [], set()
    for pair in re.split(r"[\s,]+", (environ.get("TALK_PERSONAS") or "").strip()):
        pid, _, url = pair.partition("=")
        pid, url = pid.strip().lower(), url.strip().rstrip("/")
        if not ID.match(pid) or pid in seen or not web_address(url):
            continue
        seen.add(pid)
        found.append(Persona(id=pid, url=url, token_command=(environ.get(token_variable(pid)) or "").strip()))
    return found


def find(persona_id: str, environ=None) -> Persona | None:
    return next((p for p in configured(environ) if p.id == str(persona_id or "").lower()), None)


def on_this_machine(url: str) -> bool:
    """Whether the address is this machine's own: `localhost` or a loopback address. A name is never looked up."""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def refusal(p: Persona) -> str:
    """Why this persona may not be asked at all, or "". An address on another machine needs a token."""
    if not on_this_machine(p.url) and not p.token_command:
        return f"its address is on another computer and {token_variable(p.id)} is not set"
    return ""


def read_token(p: Persona) -> str | None:
    """What the token command prints, or None when it fails. No command: "" (no token is sent)."""
    if not p.token_command:
        return ""
    try:
        done = subprocess.run(shlex.split(p.token_command), capture_output=True, text=True, timeout=TOKEN_TIMEOUT_S)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    token = done.stdout.strip()
    return token if done.returncode == 0 and token else None


async def headers_for(p: Persona) -> dict | None:
    """The headers of a request to the persona, or None when its token could not be read."""
    token = await asyncio.get_running_loop().run_in_executor(None, read_token, p)
    if token is None:
        return None
    return {"Authorization": f"Bearer {token}"} if token else {}


# ---- the card -------------------------------------------------------------------------------------------------------

_cards: dict[tuple[str, str], dict] = {}   # (id, address) -> the last card seen, so a persona that is down keeps its name


def _line(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _with_card(p: Persona, card: dict) -> Persona:
    p.name = _line(card.get("name"), 40) or p.id
    p.about, p.holds = _line(card.get("about"), 200), _line(card.get("holds"), 200)
    p.placeholder, p.voice = _line(card.get("placeholder"), 60), _line(card.get("voice"), 80)
    listed = card.get("spellings")
    p.spellings = tuple(s for s in (_line(x, 40) for x in listed[:8]) if s) if isinstance(listed, list) else ()
    return p


async def card(p: Persona, timeout: float = CARD_TIMEOUT_S) -> Persona:
    """The persona with its card filled in and whether it can be asked now. Never raises."""
    import aiohttp

    known = _cards.get((p.id, p.url))
    if known:
        _with_card(p, known)
    else:
        p.name = p.id
    no = refusal(p)
    if no:
        p.available, p.why = False, no
        return p
    headers = await headers_for(p)
    if headers is None:
        p.available, p.why = False, "its token could not be read"
        return p
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as http:
            async with http.get(p.url + "/persona", headers=headers, allow_redirects=False) as resp:
                if resp.status != 200:
                    p.available, p.why = False, f"its service answered {resp.status}"
                    return p
                got = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError):
        p.available, p.why = False, "its service is not running"
        return p
    if not isinstance(got, dict):
        p.available, p.why = False, "its service gave no card"
        return p
    _cards[(p.id, p.url)] = got
    _with_card(p, got)
    p.available, p.why = True, ""
    return p


async def cards(environ=None) -> list[Persona]:
    """Every configured persona with its card, asked at the same time."""
    listed = configured(environ)
    return list(await asyncio.gather(*(card(p) for p in listed))) if listed else []


# ---- what a persona says is text from outside -----------------------------------------------------------------------

def clean_answer(text) -> tuple[str, dict | None]:
    """(the words to show, the question card or None). One `[[ask: question | choice | choice]]` at the very end is kept
    as a card (two to five choices) and its question is said; every other tag is made plain words, so no board,
    scene or prompt of a persona is ever acted on."""
    text = str(text or "")[:MAX_ANSWER].strip()
    ask = None
    m = _ASK.search(text)
    if m:
        parts = [_line(part, 200) for part in m.group(1).split("|")]
        question, choices = parts[0], [c[:60] for c in parts[1:] if c][:MAX_CHOICES]
        if question and len(choices) >= 2:
            ask = {"question": question, "choices": choices}
            text = (text[:m.start()].rstrip() + " " + question).strip()
    text = re.sub(r"\]{2,}", "]", re.sub(r"\[{2,}", "[", text))   # a run of brackets too: "[[[[" must not leave a tag behind
    return text, ask


def clean_sources(sources) -> list[dict]:
    """The sources as links a page may show: http or https only, short titles, at most MAX_SOURCES."""
    kept = []
    for s in sources if isinstance(sources, list) else []:
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "").strip()
        title = _line(s.get("title"), 80)
        if not web_address(url) or not title:
            continue
        one = {"title": title, "kind": _line(s.get("kind"), 24), "url": url[:2000]}
        detail = _line(s.get("detail"), 40)
        if detail:
            one["detail"] = detail
        kept.append(one)
        if len(kept) == MAX_SOURCES:
            break
    return kept


def clean_stored(stored) -> list[dict]:
    kept = []
    for s in stored if isinstance(stored, list) else []:
        if isinstance(s, dict) and _line(s.get("id"), 24):
            kept.append({"id": _line(s.get("id"), 24), "kind": _line(s.get("kind"), 24), "title": _line(s.get("title"), 120)})
        if len(kept) == MAX_STORED:
            break
    return kept


def result_of(event: dict) -> Result:
    """The answer line of a run. `ok: false` carries its reason in `text`; an answer with no words is an error."""
    text, ask = clean_answer(event.get("text"))
    if event.get("ok") is False:
        return Result(error=_line(text, 300) or "the persona could not answer")
    if not text:
        return Result(error=NO_ANSWER)
    return Result(text=text, ask=ask, sources=clean_sources(event.get("sources")), stored=clean_stored(event.get("stored")))


# ---- one ask --------------------------------------------------------------------------------------------------------

class _Stopped(Exception):
    """The ask is over before its answer: the turn was taken back, or the persona is silent."""


def spellings_of(persona_id: str, url: str = "") -> tuple:
    """The spellings a persona's last card listed for its name (empty when none was seen)."""
    for (known_id, _), got in _cards.items():
        if known_id == persona_id and isinstance(got.get("spellings"), list):
            return tuple(s for s in (_line(x, 40) for x in got["spellings"][:8]) if s)
    return ()


async def ask(p: Persona, text: str, *, thread: str, turn: str, asker: str, on_status=None, on_alive=None,
              cancelled=None, silence: float = SILENCE_S, meeting: dict | None = None) -> Result:
    """Ask the persona one turn and read its answer. `on_status(words)` hears each new status, `on_alive()` is called
    every STATUS_EVERY_S while lines keep coming, and `cancelled()` returning true closes the connection, which stops
    the persona's run. Never raises for a run that failed: the failure is the result's `error`."""
    import aiohttp

    no = refusal(p)
    if no:
        return Result(error=no)
    headers = await headers_for(p)
    if headers is None:
        return Result(error="its token could not be read")
    headers = {**headers, "Accept": "application/x-ndjson"}
    body = {"text": text, "thread": thread, "turn": turn, "asker": asker, "door": "talk"}
    if meeting:  # a meeting turn: {name, notes, lines, rules}; a persona that ignores it still answers
        body["meeting"] = meeting
    loop = asyncio.get_running_loop()
    final: Result | None = None
    last_status, last_alive, last_line = None, 0.0, loop.time()
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=5.0)

    async def step(coro):
        """One wait on the persona, asked about every second whether the turn was taken back or the silence is too long. The
        wait itself is never cut and started again: half a line already read would be lost with it."""
        task = asyncio.ensure_future(coro)
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=1.0)
                if cancelled and cancelled():
                    raise _Stopped("cancelled")
                if done:
                    return task.result()
                if loop.time() - last_line > silence:
                    raise _Stopped(f"it said nothing for {int(silence)} seconds")
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    try:
        async with aiohttp.ClientSession(timeout=timeout) as http:
            resp = await step(http.post(p.url + "/ask", json=body, headers=headers, allow_redirects=False))
            async with resp:
                if resp.status != 200:
                    try:
                        said = await step(resp.json(content_type=None))
                    except (ValueError, aiohttp.ClientError):
                        said = None
                    why = _line(said.get("error"), 300) if isinstance(said, dict) else ""
                    return Result(error=why or f"its service answered {resp.status}")
                while True:
                    raw = await step(resp.content.readline())
                    if not raw:
                        break
                    last_line = now = loop.time()
                    if on_alive and now - last_alive >= STATUS_EVERY_S:
                        last_alive = now
                        on_alive()
                    try:
                        event = json.loads(raw.decode(errors="replace"))
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("type") == "answer":
                        final = result_of(event)
                        break
                    if event.get("type") == "status" and on_status:
                        words = _line(event.get("words"), 80)
                        if words and words != last_status:
                            last_status = words
                            on_status(words)
    except _Stopped as stop:
        return Result(error=str(stop))
    except asyncio.CancelledError:
        raise
    except (aiohttp.ClientConnectorError, ConnectionRefusedError):
        return Result(error="its service is not running")
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as err:
        return Result(error=f"the connection to its service broke ({type(err).__name__})")
    return final or Result(error="its service ended the answer before it was whole")
