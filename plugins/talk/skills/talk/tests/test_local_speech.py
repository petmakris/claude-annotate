"""The local engine (faster-whisper and Piper) with both libraries faked: no download, no model."""
import io
import wave

import pytest

import local_speech
import speech


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(speech, "_engine", None)
    monkeypatch.setattr(local_speech, "_whisper", None)
    monkeypatch.setattr(local_speech, "_voices", {})


def test_talk_speech_local_picks_it(fresh, monkeypatch):
    monkeypatch.setenv("TALK_SPEECH", "local")
    assert speech.engine() is local_speech and speech.name() == "Local"
    assert "faster-whisper" in speech.fix()


def test_voice_urls_follow_pipers_layout():
    assert local_speech.voice_url("en_US-amy-medium", ".onnx") == (
        local_speech.VOICE_BASE + "/en/en_US/amy/medium/en_US-amy-medium.onnx")
    assert local_speech.voice_url("el_GR-rapunzelina-low", ".onnx.json").endswith(
        "/el/el_GR/rapunzelina/low/el_GR-rapunzelina-low.onnx.json")


def test_any_voice_it_does_not_know_means_the_default():
    assert local_speech.resolve_voice("en-US-AvaMultilingualNeural") == (local_speech.DEFAULT_VOICE, None)
    assert local_speech.resolve_voice("Talk") == (local_speech.DEFAULT_VOICE, None)
    assert local_speech.resolve_voice("ryan") == ("en_US-ryan-medium", None)


def test_words_are_shared_out_by_length_in_order():
    words = local_speech.estimate_words("a bbbb cc", 9.0)
    assert [w for w, _, _ in words] == ["a", "bbbb", "cc"]
    assert all(s < e for _, s, e in words)
    assert words[0][1] == 0 and words[-1][2] <= 9.0
    assert local_speech.estimate_words("", 3.0) == []


class FakeVoice:
    def __init__(self):
        self.said = []

    def synthesize_wav(self, text, w):
        self.said.append(text)
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\0\0" * 22050)


def test_speak_reads_greek_with_the_greek_voice(fresh, monkeypatch):
    voices = {}
    monkeypatch.setattr(local_speech, "_piper", lambda v: voices.setdefault(v, FakeVoice()))
    made = local_speech.speak("Hello there", "Amy")
    assert made.ext == "wav" and made.duration == pytest.approx(1.0) and len(made.words) == 2
    local_speech.speak("Γεια σας", "Amy")
    assert set(voices) == {"en_US-amy-medium", local_speech.GREEK_VOICE}


class FakeSegment:
    def __init__(self, text):
        self.text = text


class FakeWhisper:
    def __init__(self):
        self.seen = None

    def transcribe(self, x, **kw):
        self.seen = (x, kw)
        return [FakeSegment(" go on "), FakeSegment("please")], None


def test_transcribe_feeds_16khz_samples_and_the_prompt(fresh, monkeypatch):
    monkeypatch.setenv("TALK_LOCAL_PROMPT", "Zorblax")
    model = FakeWhisper()
    monkeypatch.setattr(local_speech, "_whisper", model)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(32000)
        w.writeframes(b"\1\0\1\0" * 32000)
    assert local_speech.transcribe(buf.getvalue(), "en") == "go on please"
    x, kw = model.seen
    assert len(x) == 16000 and str(x.dtype) == "float32"
    assert kw["language"] == "en" and kw["initial_prompt"].startswith("Zorblax ")


def test_an_empty_recording_hears_nothing(fresh, monkeypatch):
    monkeypatch.setattr(local_speech, "_whisper", FakeWhisper())
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
    assert local_speech.transcribe(buf.getvalue()) == ""


def test_a_recording_that_is_not_wav_is_a_speech_error():
    with pytest.raises(speech.SpeechError, match="not a WAV"):
        local_speech.transcribe(b"nonsense")


def test_a_model_that_cannot_be_loaded_is_a_speech_error_and_leaves_nothing_half_loaded(fresh, monkeypatch):
    import sys
    import types

    def refuse(*a, **k):
        raise OSError("cannot reach the model host")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=refuse))
    with pytest.raises(speech.SpeechError, match="Whisper model .* could not be loaded .*cannot reach the model host"):
        local_speech._model()
    assert local_speech._whisper is None
    monkeypatch.setitem(sys.modules, "piper", types.SimpleNamespace(PiperVoice=types.SimpleNamespace(load=refuse)))
    monkeypatch.setattr(local_speech, "_voice_files", lambda voice: voice)
    with pytest.raises(speech.SpeechError, match="Piper voice .* could not be loaded"):
        local_speech._piper("v")
    assert local_speech._voices == {}
