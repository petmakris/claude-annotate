"""Azure speech for talk: an answer to an mp3 with the time of every word, and a recording to text.

Runs on Microsoft's Speech SDK (azure-cognitiveservices-speech), imported only when Azure is used.
The key comes from speech.azure_key() and is handed to the SDK in-process, never on a command line.
Text to speech reports each word as it is made, so no second pass is needed to time the words.
Named azure_speech, not azure, so it never shadows the SDK's own `azure` package.
"""

from __future__ import annotations

import io
import re
import threading
import time
import wave
from xml.sax.saxutils import escape

from speech import SpeechError, Spoken, azure_key, forget_key

NAME = "Azure"
DEFAULT_VOICE = "en-US-AvaMultilingualNeural"  # speaks Greek text in Greek too
# The voices the call page offers: (name, what the page calls it, a note). A multilingual voice reads Greek
# text in Greek too; a Greek voice reads only Greek well.
VOICES = (
    ("en-US-AvaMultilingualNeural", "Ava", "American, reads Greek too"),
    ("en-US-AndrewMultilingualNeural", "Andrew", "American, reads Greek too"),
    ("en-US-EmmaMultilingualNeural", "Emma", "American, reads Greek too"),
    ("en-US-BrianMultilingualNeural", "Brian", "American, reads Greek too"),
    ("en-GB-AdaMultilingualNeural", "Ada", "British, reads Greek too"),
    ("en-GB-OllieMultilingualNeural", "Ollie", "British, reads Greek too"),
    ("el-GR-AthinaNeural", "Athina", "Greek only"),
    ("el-GR-NestorasNeural", "Nestoras", "Greek only"),
)
LOCALES = {"en": "en-US", "el": "el-GR"}
BASE_S = 0.8  # a request's own cost, before the text's length counts
PER_CHAR_S = 0.006  # measured: 260 characters in about 2.2 s, from Switzerland West
LISTEN_TIMEOUT_S = 120
STREAMS = True  # speak() hands the mp3 over in pieces as it is made (on_audio), and the words as they come (on_word)


def _sdk():
    try:
        import azure.cognitiveservices.speech as sdk
    except ImportError:
        raise SpeechError("Azure speech needs the azure-cognitiveservices-speech package: "
                          "run talk.py with uv run --script, which installs it") from None
    return sdk


def _config():
    found = azure_key()
    if not found:
        raise SpeechError("no Azure speech key: set AZURE_SPEECH_KEY or TALK_AZURE_KEY_COMMAND")
    key, region = found
    return _sdk().SpeechConfig(subscription=key, region=region)


def _failure(sdk, result, what: str) -> SpeechError:
    detail = getattr(result, "cancellation_details", None)
    reason = getattr(detail, "error_details", "") or getattr(detail, "reason", "") or result.reason
    if "401" in str(reason) or "Authentication" in str(reason):
        forget_key()
        return SpeechError(f"Azure rejected the key for {what}: check the key and its region")
    return SpeechError(f"Azure {what} failed: {reason}")


def ensure_running(say=print) -> dict:
    """Azure needs nothing started: only a key. What doctor and a launch print about it."""
    found = azure_key()
    if not found:
        raise SpeechError("no Azure speech key: set AZURE_SPEECH_KEY or TALK_AZURE_KEY_COMMAND")
    _sdk()
    return {"status": "ok", "region": found[1]}


def describe(info: dict) -> str:
    return f"Azure speech, region {info.get('region')}"


def resolve_voice(voice: str | None) -> tuple[str, str | None]:
    """An Azure neural voice by name; anything else (a Piper voice) means the default."""
    if voice and voice.endswith("Neural"):
        return voice, None
    return DEFAULT_VOICE, None


# What XML 1.0 cannot hold: one escape character pasted from a terminal makes Azure refuse the whole answer.
NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def ssml(text: str, voice: str) -> str:
    text = NOT_XML.sub(" ", text)
    return f"<speak version='1.0' xml:lang='en-US'><voice name='{escape(voice)}'>{escape(text)}</voice></speak>"


def split_boundary(text: str, start: float, length: float) -> list[tuple[str, float, float]]:
    """One word boundary as words: Azure reports "5 October" as one, the page shows two."""
    parts = text.split()
    if len(parts) <= 1:
        return [(text, start, start + length)]
    total = sum(len(p) for p in parts)
    out, t = [], start
    for p in parts:
        share = length * len(p) / total
        out.append((p, round(t, 3), round(t + share, 3)))
        t += share
    return out


BUSY_WAITS_S = (1.0, 2.0, 4.0)  # Azure said "Too many requests" (429) before any audio: try again after these waits


def speak(text: str, voice: str = DEFAULT_VOICE, wav: bool = False, on_audio=None, on_word=None) -> Spoken:
    """`_speak_once`, tried again when Azure refuses with 429 (the key's other work is using its quota) and no audio
    has reached the page yet, so nothing is said twice."""
    heard = []

    def audio(chunk):
        heard.append(True)
        on_audio(chunk)

    for wait in BUSY_WAITS_S + (None,):
        try:
            return _speak_once(text, voice, wav, audio if on_audio is not None else None, on_word)
        except SpeechError as err:
            if wait is None or heard or "429" not in str(err):
                raise
            time.sleep(wait)
    raise AssertionError("unreachable")


def _speak_once(text: str, voice: str = DEFAULT_VOICE, wav: bool = False, on_audio=None, on_word=None) -> Spoken:
    """The text read aloud in one request. `on_audio(chunk)`, when given, gets each piece of the mp3 as Azure makes
    it (the SDK's `synthesizing` event): the pieces joined are the whole file, so the page can play it while it is
    made. `on_word(words)` gets each word boundary as it arrives, as (word, start s, end s) tuples. Both are called
    on the SDK's own threads. A WAV is never handed over in pieces."""
    sdk = _sdk()
    config = _config()
    fmt = sdk.SpeechSynthesisOutputFormat
    config.set_speech_synthesis_output_format(fmt.Riff16Khz16BitMonoPcm if wav else fmt.Audio24Khz96KBitRateMonoMp3)
    synth = sdk.SpeechSynthesizer(speech_config=config, audio_config=None)
    words: list[tuple[str, float, float]] = []

    def boundary(event):
        if event.boundary_type == sdk.SpeechSynthesisBoundaryType.Word:
            new = split_boundary(event.text, event.audio_offset / 1e7, event.duration.total_seconds())
            words.extend(new)
            if on_word is not None and not wav:
                on_word(new)

    def synthesizing(event):
        chunk = bytes(event.result.audio_data)
        if chunk:
            on_audio(chunk)

    synth.synthesis_word_boundary.connect(boundary)
    if on_audio is not None and not wav:
        synth.synthesizing.connect(synthesizing)
    result = synth.speak_ssml_async(ssml(text, voice)).get()
    if result.reason != sdk.ResultReason.SynthesizingAudioCompleted:
        raise _failure(sdk, result, "text to speech")
    return Spoken(audio=bytes(result.audio_data), ext="wav" if wav else "mp3",
                  duration=result.audio_duration.total_seconds(), words=words)


def transcribe(audio: bytes, language: str | None = None) -> str:
    """What was said in a WAV recording, of any length; empty when nothing was recognised.
    `language` None tells English from Greek by the start of the recording."""
    sdk = _sdk()
    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as err:
        raise SpeechError(f"not a WAV recording: {err}") from None
    if width != 2:
        raise SpeechError(f"expected 16-bit audio, got {8 * width} bit")
    stream = sdk.audio.PushAudioInputStream(sdk.audio.AudioStreamFormat(
        samples_per_second=rate, bits_per_sample=16, channels=channels))
    stream.write(frames)
    stream.close()
    kwargs = {"speech_config": _config(), "audio_config": sdk.audio.AudioConfig(stream=stream)}
    if language in LOCALES:
        kwargs["language"] = LOCALES[language]
    else:
        kwargs["auto_detect_source_language_config"] = sdk.languageconfig.AutoDetectSourceLanguageConfig(
            languages=list(LOCALES.values()))
    recognizer = sdk.SpeechRecognizer(**kwargs)
    said: list[str] = []
    problem: list = []
    done = threading.Event()

    def recognized(event):
        if event.result.reason == sdk.ResultReason.RecognizedSpeech and event.result.text:
            said.append(event.result.text.strip())

    def canceled(event):
        if event.cancellation_details.reason == sdk.CancellationReason.Error:
            problem.append(event.result)
        done.set()

    recognizer.recognized.connect(recognized)
    recognizer.canceled.connect(canceled)
    recognizer.session_stopped.connect(lambda event: done.set())
    recognizer.start_continuous_recognition_async().get()
    finished = done.wait(LISTEN_TIMEOUT_S)
    recognizer.stop_continuous_recognition_async().get()
    if problem:
        raise _failure(sdk, problem[0], "speech to text")
    if not finished:
        raise SpeechError(f"Azure speech to text did not finish within {LISTEN_TIMEOUT_S} s")
    return " ".join(said)


class Listener:
    """Speech to text while the user is still speaking: the page sends the recording in pieces as it is made, each is
    written to Azure's push stream at once, and Azure recognises it as it comes. When the user presses Done, finish()
    closes the stream and returns the words, which are then nearly all recognised already. Pieces are 16 kHz mono
    16-bit PCM with no header."""

    def __init__(self, language: str | None = None):
        sdk = self.sdk = _sdk()
        self.stream = sdk.audio.PushAudioInputStream(sdk.audio.AudioStreamFormat(
            samples_per_second=16000, bits_per_sample=16, channels=1))
        kwargs = {"speech_config": _config(), "audio_config": sdk.audio.AudioConfig(stream=self.stream)}
        if language in LOCALES:
            kwargs["language"] = LOCALES[language]
        else:
            kwargs["auto_detect_source_language_config"] = sdk.languageconfig.AutoDetectSourceLanguageConfig(
                languages=list(LOCALES.values()))
        self.recognizer = sdk.SpeechRecognizer(**kwargs)
        self.said: list[str] = []
        self.partial = ""  # Azure's running guess at the phrase being said now (its `recognizing` events)
        self.problem: list = []
        self.done = threading.Event()

        def recognizing(event):
            self.partial = (event.result.text or "").strip()

        def recognized(event):
            if event.result.reason == sdk.ResultReason.RecognizedSpeech and event.result.text:
                self.said.append(event.result.text.strip())
            self.partial = ""

        def canceled(event):
            if event.cancellation_details.reason == sdk.CancellationReason.Error:
                self.problem.append(event.result)
            self.done.set()

        self.recognizer.recognizing.connect(recognizing)
        self.recognizer.recognized.connect(recognized)
        self.recognizer.canceled.connect(canceled)
        self.recognizer.session_stopped.connect(lambda event: self.done.set())
        self.recognizer.start_continuous_recognition_async()  # not waited for: pieces written meanwhile are kept

    def write(self, pcm: bytes) -> None:
        if pcm:
            self.stream.write(pcm)

    def heard_so_far(self) -> str:
        """The words heard until now: the phrases already recognised and the running guess at the one being said."""
        return " ".join([*self.said, self.partial]).strip()

    def finish(self, timeout: float = LISTEN_TIMEOUT_S) -> str:
        """The words of the whole recording, once Azure has heard its end."""
        self.stream.close()
        finished = self.done.wait(timeout)
        self.recognizer.stop_continuous_recognition_async().get()
        if self.problem:
            raise _failure(self.sdk, self.problem[0], "speech to text")
        if not finished:
            raise SpeechError(f"Azure speech to text did not finish within {timeout:g} s")
        # A last phrase Azure was still guessing at when the stream closed was shown to the user as it came (heard_so_far): it is
        # words, not nothing, so it is returned too and never dropped between the screen and the field.
        return " ".join([*self.said, self.partial]).strip()

    def cancel(self) -> None:
        try:
            self.stream.close()
            self.recognizer.stop_continuous_recognition_async()
        except Exception:  # noqa: BLE001 - a recording given up on: nothing waits for its words
            pass
