"""The Mac's ears for a meeting: reads talk-ears' PCM stream and cuts it into utterances.

`talk-ears` (built from `plugins/talk/native/`, started through its disclaim launcher, see `native/README.md`) writes everything the
Mac plays plus the microphone, mixed, as raw 16 kHz mono signed 16-bit little-endian PCM on stdout, and
`LEVEL sys=<rms> mic=<rms>` / `ERROR <words>` lines on stderr. `Ears` reads that and cuts it with an
energy voice detector whose threshold follows the noise floor:

* speech starts after 3 frames (60 ms) above the start threshold and keeps 0.2 s of lead-in;
* it ends after `pause_s` of quiet; the utterance is at least 0.4 s of voice and at most 30 s;
* `on_silence(seconds)` is called once when the quiet after speech reaches `gap_s`;
* `speaking_for()` is how long the room has been talking without a break, 0 when quiet.

Stdlib only, Python 3.9+. Everything runs on the event loop that called `start()`; callbacks may be plain
functions or coroutine functions. A test passes `source=` (an iterable of PCM byte chunks) and no process runs.
"""
import asyncio
import collections
import inspect
import io
import logging
import os
import re
import signal
import subprocess
import sys
import time
import wave
from array import array
from pathlib import Path

log = logging.getLogger("talk.ears")

RATE = 16000
FRAME_S = 0.02
FRAME_SAMPLES = int(RATE * FRAME_S)          # 320
FRAME_BYTES = FRAME_SAMPLES * 2
PREROLL_FRAMES = 10                          # 0.2 s of lead-in before the first loud frame
TAIL_FRAMES = 10                             # and 0.2 s of tail after the last loud one
ONSET_FRAMES = 3                             # loud frames in a row that start speech
MIN_START = 0.008                            # lowest start threshold (rms, 0..1)
MIN_END = 0.005
NOISE_START = 0.003                          # the noise floor before anything was heard
NOISE_MAX = 0.05
MAX_UTTERANCE_S = 30.0
MIN_UTTERANCE_S = 0.4
LEVEL_EVERY_S = 0.2
START_WAIT_S = 5.0

_LEVEL_RE = re.compile(r"LEVEL\s+sys=([0-9.eE+-]+)\s+mic=([0-9.eE+-]+)")


class EarsError(RuntimeError):
    """The ears could not start or stopped; the message is the reason to show."""


def helper_path() -> Path:
    """`TALK_EARS_BIN`, else the machine's one copy that `plugins/talk/native/build.sh` makes: `$TALK_EARS_HOME/talk-ears`,
    by default `~/.local/share/talk-ears/talk-ears` (the grants are tied to that path, so no checkout holds its own)."""
    env = os.environ.get("TALK_EARS_BIN")
    if env:
        return Path(env)
    home = os.environ.get("TALK_EARS_HOME") or str(Path.home() / ".local" / "share" / "talk-ears")
    return Path(home) / "talk-ears"


def launcher_path(helper: Path = None) -> Path:
    """The disclaim launcher sits beside the helper; macOS asks about the helper only because of it."""
    return (helper or helper_path()).with_name("talk-ears-disclaim")


def frame_rms(frame: bytes) -> float:
    samples = array("h")
    samples.frombytes(frame[: len(frame) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return 0.0
    return (sum(x * x for x in samples) / len(samples)) ** 0.5 / 32768.0


def to_wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return out.getvalue()


class Ears:
    def __init__(self, on_utterance, on_silence=None, on_level=None, pause_s=0.7, gap_s=1.5,
                 source=None, mic=None, exclude_bundles=(), clock=time.time, on_pcm=None):
        self.on_utterance = on_utterance
        self.on_pcm = on_pcm                 # gets every PCM chunk as it comes, before it is cut: a side stream may listen too
        self.on_silence = on_silence
        self.on_level = on_level
        self.pause_s = pause_s
        self.gap_s = gap_s
        self.source = source
        self.mic = mic
        self.exclude_bundles = tuple(exclude_bundles)
        self.clock = clock
        # What the page shows: ok, why not, the last levels.
        self.ok = False
        self.why = ""
        self.level = (0.0, 0.0)
        self._proc = None
        self._tasks = []
        self._stopping = False
        self._reset()

    # -- state for the server's /api/state -------------------------------------------------------------

    def state(self) -> dict:
        return {"ok": self.ok, "why": self.why, "level": {"sys": self.level[0], "mic": self.level[1]}}

    @property
    def stream_start(self) -> float | None:
        """Epoch seconds of the stream's first byte; None before any came."""
        return self._t0

    def speaking_for(self) -> float:
        """Seconds the room has been talking without a break; 0 when quiet (a pause over 0.3 s is a break)."""
        if not self._speaking or self._quiet_run * FRAME_S > 0.3:
            return 0.0
        return max(0.0, (self._last_voiced + 1 - self._first_hot) * FRAME_S)

    # -- the voice detector (synchronous, fed by whatever reads the stream) -----------------------------

    def _reset(self):
        self._pending = b""
        self._index = 0                      # frames seen
        self._t0 = None                      # epoch seconds of frame 0
        self._noise = NOISE_START
        self._preroll = collections.deque(maxlen=PREROLL_FRAMES)
        self._hot_run = 0
        self._speaking = False
        self._frames = []                    # frames of the utterance in progress
        self._first_idx = 0                  # stream index of _frames[0]
        self._first_hot = 0
        self._last_voiced = 0
        self._quiet_run = 0
        self._gap_pending = False
        self._last_level_idx = -10 ** 9

    def feed(self, data: bytes):
        """Take PCM bytes (any size); returns the awaitables the callbacks gave back, for the caller to run."""
        if self._t0 is None:
            self._t0 = self.clock()
        if self.on_pcm is not None:
            try:
                self.on_pcm(data)
            except Exception:
                log.exception("ears pcm callback failed")
        self._pending += data
        out = []
        while len(self._pending) >= FRAME_BYTES:
            frame, self._pending = self._pending[:FRAME_BYTES], self._pending[FRAME_BYTES:]
            self._frame(frame, out)
            self._index += 1
        return out

    def _at(self, idx: int) -> float:
        return self._t0 + idx * FRAME_S

    def _frame(self, frame: bytes, out: list):
        rms = frame_rms(frame)
        idx = self._index
        if self.source is not None and idx - self._last_level_idx >= LEVEL_EVERY_S / FRAME_S:
            # A fake source has no helper to measure with: the mix's level stands for both.
            self._last_level_idx = idx
            self.level = (rms, rms)
            self._call(self.on_level, out, rms, rms)
        if idx == 0:
            # Whatever the room sounds like first is the floor to begin with (a fan, a hum); it then follows.
            self._noise = min(NOISE_MAX, max(0.0005, rms))
        start_thr = max(MIN_START, self._noise * 3.0)
        end_thr = max(MIN_END, self._noise * 2.0)
        if not self._speaking:
            self._preroll.append((idx, frame))
            if rms > start_thr:
                self._hot_run += 1
            else:
                self._hot_run = 0
                # The noise floor drops fast and rises slowly, and only moves while nobody speaks.
                k = 0.2 if rms < self._noise else 0.005
                self._noise = min(NOISE_MAX, max(0.0005, self._noise + k * (rms - self._noise)))
            if self._hot_run >= ONSET_FRAMES:
                self._speaking = True
                self._frames = [f for _, f in self._preroll]
                self._first_idx = self._preroll[0][0]
                self._first_hot = idx - ONSET_FRAMES + 1
                self._last_voiced = idx
                self._quiet_run = 0
                self._gap_pending = True
                self._preroll.clear()
            else:
                self._maybe_silence(out)
            return
        self._frames.append(frame)
        if rms > end_thr:
            self._last_voiced = idx
            self._quiet_run = 0
        else:
            self._quiet_run += 1
        if self._quiet_run * FRAME_S >= self.pause_s:
            self._finish(out)
        elif len(self._frames) * FRAME_S >= MAX_UTTERANCE_S:
            self._finish(out, keep_going=True)
        self._maybe_silence(out)

    def _maybe_silence(self, out: list):
        # Quiet since the last loud frame (in speech's hangover or after the cut).
        quiet = (self._index - self._last_voiced) * FRAME_S
        if self._gap_pending and quiet >= self.gap_s:
            self._gap_pending = False
            self._call(self.on_silence, out, quiet)

    def _finish(self, out: list, keep_going: bool = False):
        keep = self._last_voiced + 1 + TAIL_FRAMES - self._first_idx
        frames = self._frames[:keep]
        voiced_s = (self._last_voiced + 1 - self._first_hot) * FRAME_S
        started, ended = self._at(self._first_idx), self._at(self._first_idx + len(frames))
        if keep_going:
            self._frames = []
            self._first_idx = self._index + 1
            self._first_hot = self._first_idx
            self._last_voiced = self._index
            self._quiet_run = 0
        else:
            self._speaking = False
            self._frames = []
            self._hot_run = 0
        if voiced_s >= MIN_UTTERANCE_S:
            self._call(self.on_utterance, out, to_wav(b"".join(frames)), started, ended)

    def _flush(self, out: list):
        """The stream ended in the middle of speech: what was heard still counts."""
        if self._speaking:
            self._finish(out)

    def _call(self, fn, out: list, *args):
        if fn is None:
            return
        try:
            result = fn(*args)
        except Exception:
            log.exception("ears callback failed")
            return
        if inspect.isawaitable(result):
            out.append(result)

    async def _run(self, awaitables):
        for a in awaitables:
            try:
                await a
            except Exception:
                log.exception("ears callback failed")

    # -- the helper process ---------------------------------------------------------------------------

    async def start(self):
        """Start listening. Raises EarsError with the reason when the helper cannot run."""
        if self._tasks:
            return
        self._stopping = False
        self._reset()
        self.why = ""
        if self.source is not None:
            self.ok = True
            self._tasks = [asyncio.ensure_future(self._read_source())]
            return
        helper = helper_path()
        launcher = launcher_path(helper)
        for p in (helper, launcher):
            if not os.access(p, os.X_OK):
                raise EarsError("the ears are not built: run plugins/talk/native/build.sh once (missing %s)" % p)
        cmd = [str(launcher), str(helper), "--stream"]
        if self.mic:
            cmd += ["--mic", self.mic]
        for b in self.exclude_bundles:
            cmd += ["--exclude-bundle", b]
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
        except OSError as e:
            raise EarsError("the ears would not start: %s" % e)
        self._first = asyncio.Event()
        self._got_data = self._eof = False
        self._errors = []
        self._tasks = [asyncio.ensure_future(self._read_stdout()), asyncio.ensure_future(self._read_stderr())]
        try:
            await asyncio.wait_for(self._first.wait(), START_WAIT_S)
        except asyncio.TimeoutError:
            pass   # alive but silent so far: the page shows the levels and the reason when it is one
        if not self._got_data and self._eof:
            try:
                await asyncio.wait_for(self._proc.wait(), 1)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(0.05)     # its last stderr line
            why = self._errors[-1] if self._errors else "the ears stopped at once (exit %s)" % self._proc.returncode
            await self.stop()
            raise EarsError(why)
        self.ok = True

    async def _read_source(self):
        for chunk in self.source:
            await self._run(self.feed(chunk))
            await asyncio.sleep(0)
        out = []
        self._flush(out)
        await self._run(out)
        self.ok = False
        self.why = "the source ended"

    async def _read_stdout(self):
        reader = self._proc.stdout
        try:
            while True:
                data = await reader.read(6400)
                if not data:
                    break
                self._got_data = True
                self._first.set()
                await self._run(self.feed(data))
        finally:
            self._eof = True
            self._first.set()
        out = []
        self._flush(out)
        await self._run(out)
        proc = self._proc
        if proc is not None:   # stop() may have cleared it while the last sound was flushed
            await proc.wait()
        if not self._stopping:
            self.ok = False
            self.why = self._errors[-1] if self._errors else "the ears stopped (exit %s)" % (proc.returncode if proc else "unknown")

    async def _read_stderr(self):
        last = 0.0
        async for raw in self._proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            m = _LEVEL_RE.match(line)
            if m:
                self.level = (float(m.group(1)), float(m.group(2)))
                now = time.monotonic()
                if self.on_level and now - last >= LEVEL_EVERY_S * 0.9:
                    last = now
                    out = []
                    self._call(self.on_level, out, *self.level)
                    await self._run(out)
            elif line.startswith("ERROR"):
                self._errors.append(line[5:].strip() or "error")
                self.why = self._errors[-1]
            elif line == "RESUMED":
                self.why = ""
            elif line:
                log.info("talk-ears: %s", line)

    async def stop(self):
        self._stopping = True
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.send_signal(signal.SIGTERM)    # the launcher hands it on to the helper
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        tasks, self._tasks = self._tasks, []
        for t in tasks:
            if not t.done():
                try:
                    await asyncio.wait_for(t, 1)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    t.cancel()
                except Exception:
                    pass
        self.ok = False

    async def wait(self):
        """Wait for a fake source to run out (a test's way to know every cut was made)."""
        for t in list(self._tasks):
            await t

    def selftest(self):
        """(ok, why): the helper's own check, run through the launcher; why is its stderr when not ok."""
        helper = helper_path()
        launcher = launcher_path(helper)
        for p in (helper, launcher):
            if not os.access(p, os.X_OK):
                return False, "the ears are not built: run plugins/talk/native/build.sh once (missing %s)" % p
        try:
            r = subprocess.run([str(launcher), str(helper), "--selftest"], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, "the ears self-test did not finish: %s" % e
        if r.returncode == 0:
            return True, ""
        return False, (r.stderr.strip() or "the ears self-test failed (exit %d)" % r.returncode)
