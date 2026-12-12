"""Which speech engine talk uses, and the one way talk.py calls it.

Azure speech when its key is found: AZURE_SPEECH_KEY (and AZURE_SPEECH_REGION) in the environment,
else the output of TALK_AZURE_KEY_COMMAND, a command that prints the key (with TALK_AZURE_REGION for
its region). Without a key, and without TALK_SPEECH=local, talk does not start: there is no other engine to
fall back to. TALK_SPEECH=local picks faster-whisper and Piper in this process (local_speech.py), never chosen
by itself.

Every answer is made in one request, never piece by piece: pieces joined together pause and click
at every seam. An engine that sets STREAMS (Azure) hands that one request's audio over as it is made, so
the page plays an answer while the rest of it is still being made; the others make it whole, and the page
shows a progress bar timed by estimate() and learn() meanwhile.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field

LANGUAGES = {"auto": None, "en": "en", "el": "el"}  # what the page offers; None lets the engine detect it


class SpeechError(Exception):
    """The engine refused or could not be reached; the message says which, and what to check."""


@dataclass
class Spoken:
    """An answer read aloud: the audio file's bytes and extension, its length, and when each word is said."""
    audio: bytes
    ext: str  # "mp3" or "wav"
    duration: float  # seconds
    words: list = field(default_factory=list)  # (word, start s, end s), as the engine said or heard them


_lock = threading.Lock()
_choice_lock = threading.Lock()  # one thread chooses the engine, so its key command runs once
_engine = None
_key: tuple[str, str] | None = None
_key_missed_at = float("-inf")
KEY_RETRY_S = 60.0
key_failure = ""  # why TALK_AZURE_KEY_COMMAND last gave no key: its exit, first stderr line or timeout, never its output
_rates: dict[str, float] = {}  # engine name -> seconds of work per character, learned from each answer


def command_key() -> str:
    """The key TALK_AZURE_KEY_COMMAND prints, or "" when it is unset, fails or prints nothing."""
    global key_failure
    command = os.environ.get("TALK_AZURE_KEY_COMMAND", "").strip()
    if not command:
        return ""
    try:
        out = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=20,
                             stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        key_failure = "it took over 20 s"
        return ""
    except OSError as err:
        key_failure = f"it could not run ({err.strerror or err})"
        return ""
    key = out.stdout.strip() if out.returncode == 0 else ""
    first = next((ln.strip() for ln in out.stderr.splitlines() if ln.strip()), "")
    key_failure = "" if key else (f"it exited {out.returncode}" if out.returncode else "it printed nothing") + (
        f": {first[:160]}" if first else "")
    return key


def azure_key() -> tuple[str, str] | None:
    """(key, region) for Azure speech, or None. AZURE_SPEECH_KEY wins over the key command. A key found
    is kept until forget_key(); a key not found is looked for again after KEY_RETRY_S, since the
    command may only have been slow, or its store locked."""
    global _key, _key_missed_at
    with _lock:
        if _key is None and time.monotonic() - _key_missed_at >= KEY_RETRY_S:
            key = os.environ.get("AZURE_SPEECH_KEY", "").strip() or command_key()
            region = (os.environ.get("AZURE_SPEECH_REGION", "").strip()
                      or os.environ.get("TALK_AZURE_REGION", "").strip())
            if key:
                _key = (key, region or "westeurope")
            else:
                _key_missed_at = time.monotonic()
        return _key


def forget_key() -> None:
    """Azure rejected the key: read it again next time, so a rotated key is picked up."""
    global _key, _key_missed_at
    with _lock:
        _key, _key_missed_at = None, float("-inf")


def engine():
    """The engine module this process uses, chosen once: azure_speech or local_speech."""
    global _engine
    if _engine is None:
        with _choice_lock:  # a second caller waits for the first one's choice, never runs the key command again
            if _engine is None:
                _engine = _choose()
    return _engine


NO_KEY = "no Azure speech key: set AZURE_SPEECH_KEY or TALK_AZURE_KEY_COMMAND"
REMOVED = "TALK_SPEECH=voicestudio: VoiceStudio was removed from talk; speech is Azure (or TALK_SPEECH=local)"


def _choose():
    choice = os.environ.get("TALK_SPEECH", "").strip().lower()
    if choice == "voicestudio":
        raise SpeechError(REMOVED)
    if choice not in ("", "azure", "local"):
        raise SpeechError(f"TALK_SPEECH={choice!r}: use azure or local")
    if choice == "local":
        import local_speech as chosen
    elif choice == "azure" or azure_key():
        import azure_speech as chosen
    else:
        raise SpeechError(NO_KEY + (f" (TALK_AZURE_KEY_COMMAND gave none: {key_failure})" if key_failure else ""))
    return chosen


def name(wait: bool = True) -> str:
    """The engine's name. With wait=False an engine still being chosen (its key command running) is not
    waited for, so a health check never stalls the server."""
    if not wait and _engine is None:
        return "choosing"
    try:
        return engine().NAME
    except SpeechError as err:
        return f"none ({err})"


def default_voice(wait: bool = True) -> str:
    """The voice answers are read in unless one is chosen. With wait=False an engine still being chosen gives ""."""
    if not wait and _engine is None:
        return ""
    try:
        return engine().DEFAULT_VOICE
    except SpeechError:
        if wait:
            raise
        return ""


def ensure_running(say=print) -> dict:
    return engine().ensure_running(say=say)


def voices(wait: bool = True) -> list[dict]:
    """The voices a call can switch to, for the page's picker: none when the engine offers no choice.
    With wait=False an engine still being chosen gives none, so the call page never stalls the server."""
    if not wait and _engine is None:
        return []
    try:
        offered = getattr(engine(), "VOICES", ())
    except SpeechError:
        return []
    return [{"id": v, "name": n, "note": note} for v, n, note in offered]


def fix() -> str:
    """What the user does when the engine is not ready; empty when no engine could be chosen, since that error
    already says what to set."""
    try:
        chosen = engine().NAME
    except SpeechError:
        return ""
    if chosen == "Local":
        return "Check that faster-whisper and piper-tts are installed and the Piper voice can be downloaded"
    return "Check the Azure key (AZURE_SPEECH_KEY or TALK_AZURE_KEY_COMMAND) and its region"


def describe(info: dict) -> str:
    return engine().describe(info)


def resolve_voice(voice: str | None) -> tuple[str, str | None]:
    return engine().resolve_voice(voice)


RETRY_S = 1.5  # the pause before the one automatic retry of a transient failure
TRANSIENT = re.compile(r"\b(?:429|5\d\d)\b|too many requests|cannot reach", re.IGNORECASE)


def transient(err: Exception) -> bool:
    """A failure that is likely gone in a moment: rate limited (429), the engine's own fault (5xx), or not reachable."""
    return bool(TRANSIENT.search(str(err)))


def speak(text: str, voice: str, wav: bool = False, on_audio=None, on_word=None) -> Spoken:
    """The whole text read aloud in one request. `wav` asks for a 16 kHz WAV that transcribe() takes.
    `on_audio(chunk)` and `on_word(words)`: an engine that streams (STREAMS) calls them as the mp3 and the word
    timings are made; any other engine never calls them and the caller gets the audio whole at the end.
    A transient failure is tried once more after RETRY_S, unless audio was already handed over; any other one is final."""
    streams = on_audio is not None and not wav and getattr(engine(), "STREAMS", False)
    handed = [False]

    def audio_piece(chunk):
        handed[0] = True
        on_audio(chunk)

    kw = {"on_audio": audio_piece, "on_word": on_word} if streams else {}
    try:
        return engine().speak(text, voice, wav=wav, **kw)
    except SpeechError as err:
        if not transient(err) or handed[0]:
            raise
        time.sleep(RETRY_S)
        return engine().speak(text, voice, wav=wav, **kw)


def transcribe(audio: bytes, language: str | None = None) -> str:
    """What was said in a 16 kHz mono WAV; empty when nothing was recognised. None detects the language."""
    return engine().transcribe(audio, language)


def transcribe_detailed(audio: bytes, language: str | None = None) -> tuple[str, float | None]:
    """`transcribe`, and the engine's confidence in the words (0..1), or None when the engine gives none (the local one)."""
    detailed = getattr(engine(), "transcribe_detailed", None)
    if detailed is None:
        return transcribe(audio, language), None
    return detailed(audio, language)


def listener(language: str | None = None):
    """A recogniser that takes a recording in pieces while the user speaks (write(pcm), finish() -> text, cancel()),
    or None when the engine only takes a whole recording (then transcribe() runs after Done, as before)."""
    made = getattr(engine(), "Listener", None)
    return made(language) if made else None


def separator(on_speaker, on_failure=None, language: str | None = None):
    """Speaker separation as a side stream (write(pcm), stop(), failed), or None when the engine has none (the local one).
    `on_speaker(start s, end s, "Speaker 1")` is called for every phrase it separates, in seconds from the first byte written."""
    made = getattr(engine(), "Separator", None)
    return made(on_speaker, on_failure, language) if made else None


def estimate(text: str) -> float:
    """How many seconds making `text` should take, from what the last answers took."""
    eng = engine()
    return round(eng.BASE_S + len(text) * _rates.get(eng.NAME, eng.PER_CHAR_S), 2)


def learn(text: str, seconds: float) -> None:
    """Fold how long `text` took into the next estimates."""
    eng = engine()
    if len(text) < 40:
        return
    seen = max(0.0, seconds - eng.BASE_S) / len(text)
    old = _rates.get(eng.NAME, eng.PER_CHAR_S)
    _rates[eng.NAME] = 0.6 * old + 0.4 * seen
