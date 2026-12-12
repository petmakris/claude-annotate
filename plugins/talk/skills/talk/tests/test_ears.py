"""talk_ears: the voice detector cuts synthetic PCM through the fake source; no test runs the helper."""
import asyncio
import io
import math
import random
import wave

import pytest

import talk_ears
from talk_ears import RATE, Ears

T0 = 1_000_000.0


def silence(s):
    return b"\x00\x00" * int(RATE * s)


def noise(s, rms, seed=1):
    rnd = random.Random(seed)
    amp = rms * math.sqrt(3)            # uniform noise: rms = amp / sqrt(3)
    return b"".join(int(rnd.uniform(-amp, amp) * 32767).to_bytes(2, "little", signed=True)
                    for _ in range(int(RATE * s)))


def tone(s, amp=0.3, hz=220):
    n = int(RATE * s)
    return b"".join(int(amp * 32767 * math.sin(2 * math.pi * hz * i / RATE)).to_bytes(2, "little", signed=True)
                    for i in range(n))


def chunked(pcm, size=3200):
    return [pcm[i:i + size] for i in range(0, len(pcm), size)]


class Heard:
    def __init__(self, **kw):
        self.utterances, self.silences, self.levels = [], [], []
        self.ears = None
        self.kw = kw

    def run(self, pcm, size=3200):
        async def go():
            self.ears = Ears(lambda w, a, b: self.utterances.append((w, a, b)),
                             lambda q: self.silences.append(q),
                             lambda s, m: self.levels.append((s, m)),
                             source=chunked(pcm, size), clock=lambda: T0, **self.kw)
            await self.ears.start()
            await self.ears.wait()
        asyncio.run(go())
        return self


def wav_info(data):
    with wave.open(io.BytesIO(data)) as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes() / w.getframerate()


def test_one_burst_is_one_utterance_with_timestamps_and_a_16k_mono_wav():
    h = Heard().run(silence(1.0) + tone(1.0) + silence(1.5))
    assert len(h.utterances) == 1
    data, a, b = h.utterances[0]
    ch, width, rate, secs = wav_info(data)
    assert (ch, width, rate) == (1, 2, 16000)
    assert abs(secs - (b - a)) < 0.05
    assert 1.0 <= secs <= 1.6
    assert T0 + 0.7 <= a <= T0 + 1.0       # the 0.2 s lead-in comes before the burst
    assert T0 + 2.0 <= b <= T0 + 2.5


def test_a_short_blip_is_not_an_utterance():
    h = Heard().run(silence(1.0) + tone(0.2) + silence(2.0))
    assert h.utterances == []


def test_a_short_pause_stays_one_utterance_and_a_long_one_splits():
    joined = Heard().run(silence(0.5) + tone(1.0) + silence(0.4) + tone(1.0) + silence(1.5))
    assert len(joined.utterances) == 1
    split = Heard().run(silence(0.5) + tone(1.0) + silence(1.0) + tone(1.0) + silence(1.5))
    assert len(split.utterances) == 2
    assert split.utterances[0][2] <= split.utterances[1][1]


def test_pause_s_is_the_cut():
    h = Heard(pause_s=1.2).run(silence(0.5) + tone(1.0) + silence(1.0) + tone(1.0) + silence(2.0))
    assert len(h.utterances) == 1


def test_on_silence_comes_once_when_quiet_reaches_the_gap_after_speech():
    h = Heard().run(silence(1.0) + tone(1.0) + silence(4.0))
    assert len(h.silences) == 1
    assert 1.5 <= h.silences[0] < 1.7
    # Silence with no speech before it never reports a gap.
    assert Heard().run(silence(5.0)).silences == []
    # A second speech brings a second gap.
    two = Heard().run(tone(1.0) + silence(3.0) + tone(1.0) + silence(3.0))
    assert len(two.silences) == 2


def test_the_gap_comes_after_the_utterance_is_cut():
    order = []

    async def go():
        ears = Ears(lambda *a: order.append("utterance"), lambda q: order.append("silence"), None,
                    source=chunked(tone(1.0) + silence(3.0)), clock=lambda: T0)
        await ears.start()
        await ears.wait()
    asyncio.run(go())
    assert order == ["utterance", "silence"]


def test_a_steady_noise_floor_is_not_speech_and_speech_over_it_is():
    hum = noise(3.0, 0.02)
    assert Heard().run(hum + hum).utterances == []
    h = Heard().run(hum + tone(1.2, amp=0.4) + noise(2.0, 0.02, seed=2))
    assert len(h.utterances) == 1


def test_quiet_speech_over_a_quiet_room_is_heard():
    h = Heard().run(noise(1.0, 0.001) + tone(1.0, amp=0.05) + noise(1.5, 0.001, seed=3))
    assert len(h.utterances) == 1


def test_an_utterance_is_cut_at_30_seconds_and_goes_on():
    h = Heard().run(silence(0.5) + tone(65.0) + silence(1.5))
    assert len(h.utterances) == 3
    for data, a, b in h.utterances[:2]:
        assert wav_info(data)[3] <= 30.2


def test_speech_in_progress_when_the_stream_ends_still_counts():
    h = Heard().run(silence(0.5) + tone(1.5))
    assert len(h.utterances) == 1


def test_odd_chunk_sizes_cut_the_same():
    pcm = silence(1.0) + tone(1.0) + silence(1.5)
    assert len(Heard().run(pcm, size=777).utterances) == 1


def test_feeding_bytes_one_at_a_time_cuts_the_same():
    ears = Ears(lambda *a: None, source=[], clock=lambda: T0)
    got = []
    ears.on_utterance = lambda w, a, b: got.append((a, b))
    pcm = silence(0.3) + tone(0.8) + silence(1.0)
    for i in range(0, len(pcm), 1):
        ears.feed(pcm[i:i + 1])
    assert len(got) == 1


def test_speaking_for_counts_continuous_speech_and_is_zero_when_quiet():
    ears = Ears(lambda *a: None, source=[], clock=lambda: T0)
    assert ears.speaking_for() == 0
    ears.feed(silence(0.5))
    assert ears.speaking_for() == 0
    ears.feed(tone(1.5))
    assert 1.3 <= ears.speaking_for() <= 1.6
    ears.feed(tone(0.5))
    assert ears.speaking_for() >= 1.8
    ears.feed(silence(0.5))
    assert ears.speaking_for() == 0


def test_levels_are_reported_but_throttled():
    h = Heard().run(silence(0.5) + tone(1.0, amp=0.3))
    assert 4 <= len(h.levels) <= 8 + 2
    assert max(m for _, m in h.levels) > 0.1


def test_a_failing_callback_does_not_stop_the_ears():
    got = []

    def boom(*a):
        raise ValueError("no")

    async def go():
        ears = Ears(boom, lambda q: got.append(q), None, source=chunked(tone(1.0) + silence(3.0)), clock=lambda: T0)
        await ears.start()
        await ears.wait()
    asyncio.run(go())
    assert len(got) == 1


def test_coroutine_callbacks_are_awaited():
    got = []

    async def on_utt(w, a, b):
        await asyncio.sleep(0)
        got.append(a)

    async def go():
        ears = Ears(on_utt, source=chunked(tone(1.0) + silence(1.5)), clock=lambda: T0)
        await ears.start()
        await ears.wait()
    asyncio.run(go())
    assert len(got) == 1


def test_start_without_the_helper_says_why(monkeypatch, tmp_path):
    monkeypatch.setenv("TALK_EARS_BIN", str(tmp_path / "talk-ears"))

    async def go():
        await Ears(lambda *a: None).start()
    with pytest.raises(talk_ears.EarsError, match="build.sh"):
        asyncio.run(go())
    ok, why = Ears(lambda *a: None).selftest()
    assert not ok and "build.sh" in why


def test_the_helper_and_launcher_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("TALK_EARS_BIN", str(tmp_path / "x" / "talk-ears"))
    assert talk_ears.helper_path() == tmp_path / "x" / "talk-ears"
    assert talk_ears.launcher_path() == tmp_path / "x" / "talk-ears-disclaim"
    monkeypatch.delenv("TALK_EARS_BIN")
    monkeypatch.setenv("TALK_EARS_HOME", str(tmp_path / "home"))
    assert talk_ears.helper_path() == tmp_path / "home" / "talk-ears"
    monkeypatch.delenv("TALK_EARS_HOME")
    assert talk_ears.helper_path().parts[-4:] == (".local", "share", "talk-ears", "talk-ears")


def test_a_stand_in_helper_streams_through_the_process_path(monkeypatch, tmp_path):
    """The process path with a script in place of the helper: PCM on stdout, LEVEL and ERROR on stderr."""
    pcm = tmp_path / "pcm.raw"
    pcm.write_bytes(silence(0.5) + tone(1.0) + silence(1.0))
    fake = tmp_path / "talk-ears"
    fake.write_text("#!/bin/sh\nshift\necho 'LEVEL sys=0.1000 mic=0.2000' >&2\necho 'ERROR stream stopped: x' >&2\n"
                    "cat '%s'\n" % pcm)
    fake.chmod(0o755)
    launcher = tmp_path / "talk-ears-disclaim"
    launcher.write_text("#!/bin/sh\nexec \"$@\"\n")
    launcher.chmod(0o755)
    monkeypatch.setenv("TALK_EARS_BIN", str(fake))
    heard, levels = [], []

    async def go():
        ears = Ears(lambda w, a, b: heard.append(w), None, lambda s, m: levels.append((s, m)))
        await ears.start()
        await asyncio.sleep(1.0)
        assert ears.level == (0.1, 0.2)
        await ears.stop()
        return ears
    ears = asyncio.run(go())
    assert len(heard) == 1
    assert levels and levels[0] == (0.1, 0.2)
    assert ears.state()["level"] == {"sys": 0.1, "mic": 0.2}


def test_a_helper_that_fails_at_once_is_a_start_error_with_its_reason(monkeypatch, tmp_path):
    fake = tmp_path / "talk-ears"
    fake.write_text("#!/bin/sh\necho 'ERROR capture failed: not permitted' >&2\nexit 4\n")
    fake.chmod(0o755)
    launcher = tmp_path / "talk-ears-disclaim"
    launcher.write_text("#!/bin/sh\nexec \"$@\"\n")
    launcher.chmod(0o755)
    monkeypatch.setenv("TALK_EARS_BIN", str(fake))

    async def go():
        await Ears(lambda *a: None).start()
    with pytest.raises(talk_ears.EarsError, match="not permitted"):
        asyncio.run(go())
