"""Local speech for talk: faster-whisper hears, Piper speaks, both in this process on the CPU.

Nothing leaves the machine and nothing is billed. Chosen with TALK_SPEECH=local. Made for a Linux
server with many cores: on a 16-core desktop CPU Whisper "small" hears 11 s of speech in about 5 s,
"base" in about 1.5 s, and Piper makes 11 s of speech in under a second.

talk.py's script header installs faster-whisper and piper-tts on Linux only, so a Mac that speaks
with Azure downloads neither; both are imported only when this engine is used.

- TALK_LOCAL_STT_MODEL: the Whisper model, default "small" ("base" is faster and makes more mistakes).
- TALK_LOCAL_THREADS: CPU threads for Whisper, default 8.
- TALK_LOCAL_PROMPT: words Whisper should expect (project and tool names it would otherwise mishear).
- Piper voices are downloaded once into ~/.cache/talk-local/ (TALK_LOCAL_CACHE overrides it).

The page sends a 16 kHz mono WAV, which is read with the standard library: faster-whisper's own
decoder needs PyAV, and av>=15 breaks it while av 14 does not build on main.
"""

from __future__ import annotations

import io
import os
import threading
import urllib.request
import wave
from pathlib import Path

from speech import SpeechError, Spoken

NAME = "Local"
DEFAULT_VOICE = "en_US-amy-medium"
GREEK_VOICE = "el_GR-rapunzelina-low"  # the only Greek voice Piper has
# The voices the call page offers: (id, what the page calls it, a note). Greek text always goes to GREEK_VOICE.
VOICES = (
    ("en_US-amy-medium", "Amy", "American"),
    ("en_US-lessac-medium", "Lessac", "American"),
    ("en_US-ryan-medium", "Ryan", "American"),
    ("en_GB-alba-medium", "Alba", "British"),
)
VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
BASE_S = 0.3  # a request's own cost, before the text's length counts
PER_CHAR_S = 0.006  # measured on main: 150 characters in 0.9 s
# Words Whisper would otherwise mishear: a prompt makes it expect them. TALK_LOCAL_PROMPT adds the user's own.
PROMPT = "Claude, Claude Code, git, the stage, the board."


def prompt() -> str:
    extra = os.environ.get("TALK_LOCAL_PROMPT", "").strip()
    return f"{extra} {PROMPT}" if extra else PROMPT

_lock = threading.Lock()
_whisper = None
_voices: dict[str, object] = {}


def cache_dir() -> Path:
    return Path(os.environ.get("TALK_LOCAL_CACHE") or Path.home() / ".cache" / "talk-local")


def stt_model() -> str:
    return os.environ.get("TALK_LOCAL_STT_MODEL", "").strip() or "small"


def _threads() -> int:
    try:
        return max(1, int(os.environ.get("TALK_LOCAL_THREADS", "8")))
    except ValueError:
        return 8


def voice_url(voice: str, suffix: str) -> str:
    """Where Piper's voice files live: en_US-amy-medium -> en/en_US/amy/medium/en_US-amy-medium.onnx."""
    locale, speaker, quality = voice.split("-", 2)
    return f"{VOICE_BASE}/{locale.split('_')[0]}/{locale}/{speaker}/{quality}/{voice}{suffix}"


def _voice_files(voice: str) -> Path:
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    model = folder / f"{voice}.onnx"
    for path, suffix in ((model, ".onnx"), (folder / f"{voice}.onnx.json", ".onnx.json")):
        if path.exists():
            continue
        part = path.with_suffix(path.suffix + ".part")
        try:
            urllib.request.urlretrieve(voice_url(voice, suffix), part)
        except OSError as err:
            raise SpeechError(f"cannot download the Piper voice {voice} ({getattr(err, 'reason', err)})") from None
        part.replace(path)
    return model


def _short(err: Exception, limit: int = 110) -> str:
    """A library's own words for what went wrong, on one line and short enough for a line above a field."""
    words = " ".join(str(err).split())
    return words if len(words) <= limit else words[:limit].rstrip() + "…"


def _piper(voice: str):
    with _lock:
        if voice not in _voices:
            try:
                from piper import PiperVoice
            except ImportError:
                raise SpeechError("piper-tts is not installed: talk.py installs it on Linux only") from None
            try:
                _voices[voice] = PiperVoice.load(str(_voice_files(voice)))
            except SpeechError:
                raise
            except Exception as err:  # noqa: BLE001 - a voice file that will not load must reach the page as a speech error
                raise SpeechError(f"the Piper voice {voice} could not be loaded ({_short(err)})") from None
        return _voices[voice]


def _model():
    global _whisper
    with _lock:
        if _whisper is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise SpeechError("faster-whisper is not installed: talk.py installs it on Linux only") from None
            try:
                _whisper = WhisperModel(stt_model(), device="cpu", compute_type="int8", cpu_threads=_threads())
            except Exception as err:  # noqa: BLE001 - the model download or load raises whatever its library raises (offline, no disk)
                raise SpeechError(f"the Whisper model {stt_model()} could not be loaded ({_short(err)})") from None
        return _whisper


def health() -> dict:
    return {"status": "ok", "stt": stt_model(), "loaded": _whisper is not None}


def ensure_running(say=print) -> dict:
    """Loads Whisper and the default voice, so the first turn does not pay for it. The first run
    downloads them (a few hundred MB), which takes a minute."""
    if _whisper is None:
        say(f"Loading Whisper {stt_model()} and the Piper voice (the first run downloads them).")
    _model()
    _piper(DEFAULT_VOICE)
    return {"status": "ok", "stt": stt_model(), "threads": _threads(), "loaded": True}


def describe(info: dict) -> str:
    return f"local speech: Whisper {info.get('stt')} on {info.get('threads', _threads())} CPU threads, Piper"


def resolve_voice(name: str | None) -> tuple[str, str | None]:
    """A Piper voice by id or by the page's name for it; anything else (an Azure voice) means the default, without a warning."""
    for vid, label, _note in VOICES:
        if name and name.lower() in (vid.lower(), label.lower()):
            return vid, None
    return DEFAULT_VOICE, None


def language_of(text: str) -> str:
    """'el' when the text is mostly Greek letters, else 'en'."""
    letters = [c for c in text if c.isalpha()]
    greek = sum(1 for c in letters if "Ͱ" <= c <= "Ͽ" or "ἀ" <= c <= "῿")
    return "el" if letters and greek / len(letters) > 0.3 else "en"


def estimate_words(text: str, duration: float) -> list[tuple[str, float, float]]:
    """When each word is said, shared out by length: Piper does not report word times. A word's
    share is its letters plus one for the gap after it."""
    parts = text.split()
    if not parts or duration <= 0:
        return []
    total = sum(len(p) + 1 for p in parts)
    out, t = [], 0.0
    for p in parts:
        share = duration * (len(p) + 1) / total
        out.append((p, round(t, 3), round(t + share * len(p) / (len(p) + 1), 3)))
        t += share
    return out


def speak(text: str, voice: str = DEFAULT_VOICE, wav: bool = True) -> Spoken:
    """The whole text read aloud by Piper as one WAV (22 kHz for medium voices; transcribe() takes any rate)."""
    chosen = GREEK_VOICE if language_of(text) == "el" else resolve_voice(voice)[0]
    piper = _piper(chosen)
    buf = io.BytesIO()
    try:
        with wave.open(buf, "wb") as w:
            piper.synthesize_wav(text, w)
    except Exception as err:  # noqa: BLE001 - Piper raises plain errors; the page must get a SpeechError
        raise SpeechError(f"Piper text to speech failed: {err}") from None
    audio = buf.getvalue()
    with wave.open(io.BytesIO(audio)) as w:
        duration = w.getnframes() / w.getframerate()
    return Spoken(audio=audio, ext="wav", duration=duration, words=estimate_words(text, duration))


def samples(audio: bytes):
    """A WAV as 16 kHz mono float32 samples, the input Whisper takes."""
    import numpy as np
    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as err:
        raise SpeechError(f"the recording is not a WAV ({err})") from None
    if width != 2:
        raise SpeechError(f"the recording has {8 * width}-bit samples; talk sends 16-bit")
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    if rate != 16000 and len(x):
        x = np.interp(np.arange(0, len(x), rate / 16000), np.arange(len(x)), x)
    return x.astype(np.float32)


def transcribe(audio: bytes, language: str | None = None) -> str:
    """What was said in a recording; empty when nothing was recognised. `language` None detects it."""
    x = samples(audio)
    if not len(x):
        return ""
    try:
        segments, _info = _model().transcribe(x, language=language, initial_prompt=prompt(),
                                              vad_filter=True, beam_size=5)
        return " ".join(s.text.strip() for s in segments).strip()
    except SpeechError:
        raise
    except Exception as err:  # noqa: BLE001
        raise SpeechError(f"Whisper speech to text failed: {err}") from None
