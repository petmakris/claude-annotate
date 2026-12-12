#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.45"]
# ///
"""Every screen of Talk's web page on one canvas that takes comments: Playwright's phone and desktop, and the real Chrome of an
Android emulator.

    uv run plugins/talk/tools/journey/capture.py [groups ...] [--only ID ...] [--source playwright|android|all] [--phone-only] [--open]

It starts this checkout's own Talk server on a free port (never 8766, never the machine's service) with the silent speech engine
of tools/talk_render, a stand-in Claude (fake_claude.py) and a stand-in persona, all in a scratch folder, so no real note, voice
or Claude run is touched. It walks the page through its screens, takes each board's shots, writes canvas.json and builds the
canvas with webcompanion-canvas into --out (default ~/.local/share/talk-journey/canvas). README.md lists the boards.

Sources: `playwright` is Playwright's Chromium at phone size (390x844, touch) and desktop size (1440x900). `android` is Chrome on
the AVD talk-mac as emulator-5590 (reused when it runs, booted otherwise and stopped again at the end), reached with adb reverse
on http://localhost:<port>, driven over Chrome DevTools with real taps and typing through adb so the real soft keyboard shows,
and shot with adb screencap.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parents[3]
sys.path.insert(0, str(HERE.parent / "talk_render"))
import render  # noqa: E402  (the same checkout's harness: server start, silent engine, cleanup)


def _uv_python(args: list[str], env: dict, **kw) -> subprocess.Popen:
    """render.py's server start, with every package talk.py itself asks for (its stage module needs webcompanion)."""
    return subprocess.Popen(["uv", "run", "-q", "--python", "3.12", "--with", "aiohttp", "--with", "webcompanion>=1.7.1",
                             "python", str(render.HERE / "serve.py"), *args], env=env, stdin=subprocess.DEVNULL, **kw)


render.uv_python = _uv_python

PHONE = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True}
DESKTOP = {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 1}
SDK = Path(os.environ.get("ANDROID_SDK_ROOT") or Path.home() / "Library/Android/sdk")
AVD, SERIAL, EMU_PORT = "talk-mac", "emulator-5590", 5590
LABELS = {"phone": "Phone", "android": "Android", "desktop": "Desktop"}

# id, group, title, caption, where: both (phone, Android and desktop) | phone (phone and Android) | desktop
BOARDS = [
    ("start/01-home", "Start", "Home, no note yet", "The page before the first press: who answers, then the slim row of Tools, the field and the mic.", "both"),
    ("start/02-persona", "Start", "Home with a persona chosen", "Mandy picked to answer; her line under the field.", "both"),
    ("keyboard/01-focus", "Keyboard", "Tapping into the field", "The Message field focused; on a phone the keyboard comes up and the field sits above it.", "both"),
    ("keyboard/02-typing", "Keyboard", "Typing a message", "The drawer opens over the conversation: Tools and Clear, Refine and Send on top, the words under them.", "both"),
    ("keyboard/03-multiline", "Keyboard", "A long message", "The drawer grows with the lines, up to half the screen.", "both"),
    ("keyboard/04-sent", "Keyboard", "Sent with the keyboard", "Enter on the keyboard sent it.", "both"),
    ("keyboard/05-over-answer", "Keyboard", "Typing with an answer shown", "A reply typed under an answer.", "both"),
    ("keyboard/11-full", "Keyboard", "Full screen", "A swipe up on the toolbar: the drawer takes the whole screen.", "phone"),
    ("keyboard/12-draft", "Keyboard", "Back keeps a draft", "Back closed the drawer; the words wait as a draft in the slim row.", "phone"),
    ("keyboard/06-shift-enter", "Keyboard", "Shift+Enter", "A new line in the field instead of sending.", "desktop"),
    ("keyboard/07-escape", "Keyboard", "Escape closes a layer", "Settings were open; Escape closed them.", "desktop"),
    ("keyboard/08-arrows", "Keyboard", "Arrow keys move a sentence", "ArrowRight moved the voice to the next sentence.", "desktop"),
    ("keyboard/09-space", "Keyboard", "Space plays and pauses", "Space started the voice.", "desktop"),
    ("keyboard/10-question", "Keyboard", "? opens the keys sheet", "The shortcut list, opened with ?.", "desktop"),
    ("conversation/01-working", "Conversation", "Claude working", "A turn sent; the status line says what Claude does.", "both"),
    ("conversation/02-answer", "Conversation", "Question and answer", "The answer in; the slim row at rest.", "both"),
    ("conversation/03-playing", "Conversation", "Answer playing", "The voice plays: the slim row is its line with a pause; the word being said is marked.", "both"),
    ("conversation/04-long", "Conversation", "Long answer with code", "A list and a code block in the column.", "both"),
    ("conversation/05-ask", "Conversation", "Question card", "An answer that ends with choices.", "both"),
    ("conversation/06-prompt", "Conversation", "Refined prompt card", "A prompt ready to start, with Copy and Start work.", "both"),
    ("conversation/07-persona", "Conversation", "A persona's answer", "Mandy answers a note; her chip beside the title.", "both"),
    ("listening/01-handsfree", "Listening", "Hands-free on", "Hands-free listens: the conversation stays, and the green line at the bottom has Stop.", "both"),
    ("listening/02-live", "Listening", "Words while speaking", "Live mode: the words heard so far in the bubble.", "both"),
    ("listening/03-recording", "Listening", "Recording by hand", "Recording by hand: Discard, the level and Stop on top; the words fill the drawer.", "both"),
    ("listening/04-camera", "Listening", "Camera window", "The camera that watches the mouth.", "both"),
    ("layers/01-settings", "Settings and layers", "Settings", "The gear open, top.", "both"),
    ("layers/02-settings-end", "Settings and layers", "Settings, scrolled", "The gear open, its last rows.", "both"),
    ("layers/03-voices", "Settings and layers", "Voices list", "The voice row open in place.", "both"),
    ("layers/04-keys", "Settings and layers", "Keyboard shortcuts", "The ? sheet; a keyboard only.", "desktop"),
    ("layers/06-tools", "Settings and layers", "The tools behind +", "Hands-free, the last answer, the camera, a terminal.", "both"),
    ("layers/05-calls", "Settings and layers", "Calls list", "The other open notes of this server.", "both"),
    ("notes/01-list", "Notes", "Notes list", "Every note of this machine.", "both"),
    ("notes/02-past", "Notes", "A past note", "A note opened from the list, read only.", "both"),
    ("errors/01-toast", "Errors", "Error toast", "A failure said in the toast, with Retry where it helps.", "both"),
    ("errors/02-ended", "Errors", "Call ended", "The page after its note was ended.", "both"),
]
GROUP_IDS = {"Start": "start", "Keyboard": "keyboard", "Conversation": "conversation", "Listening": "listening",
             "Settings and layers": "layers", "Notes": "notes", "Errors": "errors"}

VISIBLE_JS = ("(sel) => { const e = document.querySelector(sel); if (!e || e.closest('[hidden]')) return false;"
              " const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; }")
# The element a selector (and optionally its text) names, scrolled into view: its centre in CSS pixels of the viewport.
CENTRE_JS = ("([sel, text]) => { const all = [...document.querySelectorAll(sel)];"
             " const e = text ? all.find(x => (x.textContent || '').trim().includes(text)) : all[0];"
             " if (!e) return null; e.scrollIntoView({block: 'nearest'}); const r = e.getBoundingClientRect();"
             " return {x: r.left + r.width / 2, y: r.top + r.height / 2}; }")


def log(msg: str) -> None:
    print(f"journey: {msg}", flush=True)


# ---- a stand-in persona: GET /persona is its card, POST /ask answers in lines of JSON ---------------------------------------

class Persona(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, obj, lines=False):
        body = ("\n".join(json.dumps(o) for o in obj) + "\n" if lines else json.dumps(obj)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson" if lines else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/persona":
            self._json({"id": "mandy", "name": "Mandy", "about": "Knows the house: bills, school, the calendar.",
                        "holds": "the family's notes", "placeholder": "Ask Mandy"})
        else:
            self.send_error(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self._json([{"type": "status", "words": "Looking in the notes"},
                    {"type": "answer", "ok": True, "text": "The school trip is on Thursday, and the form is signed. Nothing else is due this week.",
                     "sources": [{"title": "School calendar", "url": "https://example.com/calendar"}], "stored": []}], lines=True)


def start_persona() -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Persona)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---- drivers: how a step is done in Playwright, and in Chrome on the emulator ------------------------------------------------

class Driver:
    """Playwright's own page: clicks and keys from Playwright, shots from page.screenshot."""
    kind = "phone"

    def __init__(self, page, kind: str):
        self.page, self.kind = page, kind

    def js(self, code: str, arg=None):
        return self.page.evaluate(code, arg)

    def goto(self, url: str) -> None:
        self.page.goto(url)
        self.page.wait_for_selector("#text", state="attached", timeout=20000) if "/notes" not in url and "/n/" not in url else \
            self.page.wait_for_load_state("networkidle")

    def visible(self, sel: str) -> bool:
        return bool(self.js(VISIBLE_JS, sel))

    def tap(self, sel: str, text: str | None = None) -> None:
        loc = self.page.locator(sel)
        if text:
            loc = loc.filter(has_text=text)
        loc.first.click()

    def focus_field(self) -> None:
        """Into the field as a person gets there: the field, or the draft in the slim row, or the line of an answer being said."""
        for sel in ("#text", "#draftb", "#ppl"):
            if self.visible(sel):
                self.tap(sel)
                return
        self.tap("#text")

    def type(self, text: str) -> None:
        self.page.keyboard.type(text, delay=5)

    def key(self, key: str) -> None:
        self.page.keyboard.press(key)

    def hide_keyboard(self) -> None:
        self.js("() => document.activeElement && document.activeElement.blur()")

    def swipe(self, sel: str, dy: int) -> None:
        """A finger's drag on an element, up (dy < 0) or down, as pointer events."""
        box = self.page.locator(sel).first.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.mouse.move(x, y); self.page.mouse.down()
        for k in range(1, 7):
            self.page.mouse.move(x, y + dy * k / 6)
        self.page.mouse.up()
        time.sleep(0.4)

    def back(self) -> None:
        self.page.go_back()
        time.sleep(0.4)

    def shot(self, path: Path) -> tuple[int, int]:
        self.page.screenshot(path=str(path))
        vp = self.page.viewport_size
        return vp["width"], vp["height"]


def adb(*args: str, check: bool = True, timeout: float = 60, serial: str = SERIAL) -> str:
    out = subprocess.run(["adb", "-s", serial, *args], capture_output=True, text=True, timeout=timeout)
    if check and out.returncode:
        raise RuntimeError(f"adb {' '.join(args)}: {out.stderr.strip() or out.stdout.strip()}")
    return out.stdout


def adb_text(text: str) -> str:
    """`adb shell input text` takes no spaces and the shell reads some marks: spaces are %s, the rest is escaped."""
    return "".join("%s" if c == " " else ("\\" + c if c in "'\"()&;<>|*$?`!\\#~" else c) for c in text)


class AndroidDriver(Driver):
    """Chrome on the emulator: the page from Chrome DevTools, taps and typing through adb (the real soft keyboard), shots from
    adb screencap. A CSS point becomes a screen point by the page's devicePixelRatio and where the page starts on the screen,
    measured once a page is loaded by tapping its empty top-left corner and reading where the page saw the touch."""
    kind = "android"

    def __init__(self, page):
        super().__init__(page, "android")
        self.off: tuple[float, float] | None = None
        self.dpr = 2.625

    def goto(self, url: str) -> None:
        super().goto(url)
        self.off = None

    def calibrate(self) -> None:
        self.dpr = float(self.js("() => devicePixelRatio"))
        # the left edge of the empty conversation, never a button or the field; the keyboard (and its floating toolbar on the
        # left) is put away first, and a few heights are tried in case something lies over one of them
        if "mInputShown=true" in adb("shell", "dumpsys", "input_method", check=False):
            adb("shell", "input", "keyevent", "KEYCODE_BACK")
            time.sleep(0.6)
        for sx, sy in ((6, 760), (6, 620), (6, 1000), (1074, 1000)):
            self.js("() => { window.__cal = null; addEventListener('pointerdown', e => { window.__cal = [e.clientX, e.clientY]; },"
                    " {capture: true, once: true}); }")
            adb("shell", "input", "tap", str(sx), str(sy))
            end = time.time() + 3
            cal = None
            while time.time() < end and not cal:
                cal = self.js("() => window.__cal")
                time.sleep(0.15)
            if cal:
                self.off = (sx - cal[0] * self.dpr, sy - cal[1] * self.dpr)
                return
        raise RuntimeError("the page never saw a calibration tap")

    def point(self, sel: str, text: str | None = None) -> tuple[int, int]:
        if self.off is None:
            self.calibrate()
        c = self.js(CENTRE_JS, [sel, text])
        if not c:
            raise RuntimeError(f"nothing to tap: {sel} {text or ''}")
        return round(c["x"] * self.dpr + self.off[0]), round(c["y"] * self.dpr + self.off[1])

    def tap(self, sel: str, text: str | None = None) -> None:
        x, y = self.point(sel, text)
        adb("shell", "input", "tap", str(x), str(y))
        time.sleep(0.4)

    def type(self, text: str) -> None:
        for chunk in re.findall(r".{1,40}(?:\s|$)|.{1,40}", text):   # adb input text is slow and drops long runs
            adb("shell", "input", "text", adb_text(chunk))
        time.sleep(0.3)

    def key(self, key: str) -> None:
        code = {"Enter": "KEYCODE_ENTER", "Escape": "KEYCODE_ESCAPE", "Backspace": "KEYCODE_DEL"}.get(key, key)
        adb("shell", "input", "keyevent", code)
        time.sleep(0.3)

    def swipe(self, sel: str, dy: int) -> None:
        x, y = self.point(sel)
        adb("shell", "input", "swipe", str(x), str(y), str(x), str(y + round(dy * self.dpr)), "250")
        time.sleep(0.6)
        self.off = None

    def back(self) -> None:
        adb("shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(0.6)
        self.off = None

    def hide_keyboard(self) -> None:
        if "mInputShown=true" in adb("shell", "dumpsys", "input_method", check=False):
            adb("shell", "input", "keyevent", "KEYCODE_BACK")
            time.sleep(0.6)
        self.off = None

    def shot(self, path: Path) -> tuple[int, int]:
        data = subprocess.run(["adb", "-s", SERIAL, "exec-out", "screencap", "-p"], capture_output=True, timeout=30).stdout
        path.write_bytes(data)
        w, h = struct.unpack(">II", data[16:24])
        return round(w / self.dpr), round(h / self.dpr)

    def allow_prompts(self) -> None:
        """Chrome's own permission sheet (microphone, camera): its Allow button, pressed as a person would."""
        for _ in range(3):
            xml = adb("exec-out", "uiautomator", "dump", "/dev/tty", check=False, timeout=20)
            m = re.search(r'text="(Allow while visiting the site|While visiting the site|Allow this time|Allow)"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
            if not m:
                return
            x, y = (int(m[2]) + int(m[4])) // 2, (int(m[3]) + int(m[5])) // 2
            adb("shell", "input", "tap", str(x), str(y))
            time.sleep(1.0)


class Emulator:
    """emulator-5590 running AVD talk-mac: reused when it runs, else booted, and then stopped at the end."""

    def __init__(self):
        self.booted = False
        self.proc = None

    def up(self) -> bool:
        if adb("get-state", check=False, timeout=10).strip() == "device":
            return True
        emu = SDK / "emulator" / "emulator"
        if not emu.exists():
            log(f"android: no emulator at {emu}")
            return False
        log(f"android: booting {AVD} as {SERIAL}")
        self.proc = subprocess.Popen([str(emu), "-avd", AVD, "-port", str(EMU_PORT), "-no-boot-anim"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.booted = True
        end = time.time() + 240
        while time.time() < end:
            if adb("shell", "getprop", "sys.boot_completed", check=False, timeout=10).strip() == "1":
                return True
            time.sleep(3)
        log("android: the emulator did not finish booting in 4 minutes")
        return False

    def down(self) -> None:
        if self.booted:
            adb("emu", "kill", check=False)


# ---- the walk -------------------------------------------------------------------------------------------------------------

class Walk:
    def __init__(self, d: Driver, base: str, shots: Path, want: set[str]):
        self.d, self.base, self.shots, self.want = d, base, shots, want
        self.kind = d.kind
        self.taken: dict[str, dict] = {}
        self.skipped: dict[str, str] = {}

    def wanted(self, board: str) -> bool:
        where = next(b for b in BOARDS if b[0] == board)[4]
        mine = {"phone": ("both", "phone"), "android": ("both", "phone"), "desktop": ("both", "desktop")}[self.kind]
        return where in mine and board in self.want

    def shot(self, board: str, settle: float = 0.6) -> None:
        if not self.wanted(board):
            return
        time.sleep(settle)
        name = board.replace("/", "-") + f".{self.kind}.png"
        w, h = self.d.shot(self.shots / name)
        self.taken[board] = {"file": name, "width": w, "height": h}
        log(f"{self.kind}: {board}")

    def skip(self, board: str, why: str) -> None:
        if self.wanted(board):
            self.skipped[board] = why
            log(f"{self.kind}: {board} skipped: {why}")

    def js(self, code: str, arg=None):
        return self.d.js(code, arg)

    def count(self, who: str) -> int:
        try:
            return self.js(f"() => (typeof view !== 'undefined' && view.entries || []).filter(e => e.who === '{who}').length")
        except Exception:  # noqa: BLE001 - the page is moving to the note's address
            return -1

    def wait_count(self, who: str, n: int, timeout: float = 30) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if self.count(who) >= n:
                return
            time.sleep(0.3)
        raise RuntimeError(f"no {who} entry {n} in {timeout}s")

    def send(self, text: str) -> None:
        """A message as a person sends it: into the field (set, not typed, outside the keyboard boards), then Send."""
        n = self.count("you")
        self.d.focus_field()
        self.js("(t) => { const f = $('text'); f.value = t; f.dispatchEvent(new Event('input', {bubbles: true})); }", text)
        time.sleep(0.3)
        for sel in ("#sendtext", "#actsend"):
            if self.d.visible(sel):
                self.d.tap(sel)
                break
        else:
            self.d.focus_field()
            self.d.key("Enter")
        self.wait_count("you", n + 1, 10)
        self.d.hide_keyboard()

    def quiet(self) -> None:
        self.js("() => { try { audio.pause(); } catch {} }")

    def close_layers(self) -> None:
        self.js("() => { try { if (openPop) showPop(null); } catch {} }")

    def wait_text(self, pattern: str, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if self.js("(p) => new RegExp(p, 'i').test(document.body.innerText)", pattern):
                return True
            time.sleep(0.3)
        return False


def walk(w: Walk) -> None:
    d = w.d
    d.goto(w.base + "/?new=1")
    w.shot("start/01-home")
    if w.wanted("start/02-persona"):
        if d.visible("#startwho"):
            d.tap("#startwho .srow", "Mandy")
            w.shot("start/02-persona")
            d.tap("#startwho .srow", "Claude")
        else:
            w.skip("start/02-persona", "no Mandy button on the home page")
    # the keyboard: into the field, typing, a long message, Enter
    d.focus_field()
    w.shot("keyboard/01-focus", 1.2)
    d.type("Is the keyboard in the way")
    w.shot("keyboard/02-typing", 0.6)
    d.type(" when I write a bigger message that goes on over several lines, the way a real question about the work often does")
    w.shot("keyboard/03-multiline", 0.6)
    if w.kind != "desktop":
        # the swipe up on the toolbar, then down, then Back (a step of the page's own history) leaves the words as a draft
        d.swipe("#tools", -160)
        time.sleep(0.8)
        w.shot("keyboard/11-full", 0.2)
        d.swipe("#tools", 160)
        time.sleep(0.8)
        d.hide_keyboard()
        time.sleep(0.6)
        if w.js("() => drawerH !== 'rest' && !!(history.state && history.state.talkLayer)"):
            d.back()
            time.sleep(0.8)
        if w.js("() => drawerH") != "rest":
            w.js("() => setDrawer('rest')")
        w.shot("keyboard/12-draft", 0.4)
        d.focus_field()
    n = w.count("you")
    d.key("Enter")
    try:
        w.wait_count("you", n + 1, 12)
        w.wait_count("claude", 1, 30)
        w.shot("keyboard/04-sent", 1.5)
    except RuntimeError as err:
        w.skip("keyboard/04-sent", f"Enter did not send: {err}")
        w.send("Is the keyboard in the way?")
        w.wait_count("claude", 1, 30)
    w.quiet()
    d.hide_keyboard()
    # the conversation: Claude at work, then the answer
    w.send("A slow question, to see Claude at work.")
    if w.wait_text("Reading|Searching|Running|working", 10):
        w.shot("conversation/01-working", 1.0)
    else:
        w.skip("conversation/01-working", "no status line showed")
    w.wait_count("claude", 2)
    time.sleep(1.5)
    w.quiet()
    w.shot("conversation/02-answer")
    # typing with an answer shown
    d.focus_field()
    d.type("And what about the next step")
    w.shot("keyboard/05-over-answer", 1.0)
    w.js("() => { const f = $('text'); f.value = ''; f.dispatchEvent(new Event('input', {bubbles: true})); }")
    d.hide_keyboard()
    # playing: from the start of the answer, shot while the voice is on
    w.js("() => { const e = view.entries.filter(x => x.who === 'claude').pop(); playFrom(e, 0.6); }")
    w.shot("conversation/03-playing", 0.9)
    w.quiet()
    if w.kind == "desktop":
        # desktop keys: Shift+Enter, Escape, the arrows, Space, ?
        d.focus_field()
        d.type("First line")
        d.page.keyboard.press("Shift+Enter")
        d.type("Second line, not sent")
        w.shot("keyboard/06-shift-enter")
        w.js("() => { const f = $('text'); f.value = ''; f.dispatchEvent(new Event('input', {bubbles: true})); f.blur(); }")
        d.tap("#gear")
        time.sleep(0.4)
        d.key("Escape")
        w.shot("keyboard/07-escape")
        w.js("() => { const e = view.entries.filter(x => x.who === 'claude').pop(); playFrom(e, 0.2); }")
        time.sleep(0.4)
        d.key("ArrowRight")
        time.sleep(0.5)
        w.quiet()
        w.shot("keyboard/08-arrows")
        w.js("() => document.activeElement && document.activeElement.blur()")
        d.key(" ")
        w.shot("keyboard/09-space", 0.8)
        d.key(" ")
        w.quiet()
        d.key("?")
        w.shot("keyboard/10-question")
        w.close_layers()
    w.send("A long answer please, with code.")
    w.wait_count("claude", 3)
    time.sleep(1.2)
    w.quiet()
    w.shot("conversation/04-long")
    w.send("Please ask me which way to go.")
    w.wait_count("claude", 4)
    time.sleep(1.5)
    w.quiet()
    w.shot("conversation/05-ask")
    if d.visible(".askcard button") or d.visible(".stopcard button"):
        d.tap(".askcard button, .stopcard button")
        time.sleep(2)
    w.quiet()
    w.send("Refine this into a prompt for the player change.")
    if w.wait_text("Start work", 20):
        w.quiet()
        w.shot("conversation/06-prompt", 1.0)
    else:
        w.skip("conversation/06-prompt", "no prompt card showed")
    w.quiet()
    # layers
    d.tap("#gear")
    w.shot("layers/01-settings")
    if w.wanted("layers/02-settings-end"):
        scroll = ("(to) => { const g = $('pGear'); const sc = [g, ...g.querySelectorAll('*')].find(e => e.scrollHeight > e.clientHeight + 20"
                  " && /auto|scroll/.test(getComputedStyle(e).overflowY)) || document.scrollingElement;"
                  " sc.scrollTop = to < 0 ? sc.scrollHeight : to; }")
        w.js(scroll, -1)
        w.shot("layers/02-settings-end")
        w.js(scroll, 0)
    if d.visible("#voicerow"):
        w.js("() => { openVoices(true); $('voicerow').scrollIntoView({block: 'start'}); }")
        w.shot("layers/03-voices")
        w.js("() => openVoices(false)")
    else:
        w.skip("layers/03-voices", "the voice row is not shown with the silent engine, which has no voices")
    if w.kind == "desktop":
        if d.visible("#keysrow"):
            d.tap("#keysrow")
            w.shot("layers/04-keys")
        else:
            w.skip("layers/04-keys", "no Keyboard shortcuts row")
    w.close_layers()
    d.tap("#notesbtn")   # the one Notes button: the notes waiting for you, this note, and all notes
    w.shot("layers/05-calls")
    w.close_layers()
    # listening
    d.tap("#tools")
    w.shot("layers/06-tools", 0.6)
    if d.visible("#camopen"):
        d.tap("#camopen")
        w.shot("listening/04-camera", 1.5)
        w.js("() => { try { camClose(); } catch {} }")
    else:
        w.close_layers()
        w.skip("listening/04-camera", "no camera button")
    if w.wanted("listening/02-live"):
        try:
            # not awaited: on Android the microphone waits for Chrome's permission sheet, which allow_prompts answers
            w.js("() => { setEndMode('send'); window.__live = startLive(); }")
            if isinstance(d, AndroidDriver):
                time.sleep(1.5)
                d.allow_prompts()
            w.js("async () => { await window.__live; }")
            w.js("() => showHeard('Can you explain how the pending id is used when')")
            w.shot("listening/02-live", 1.0)
        except Exception as err:  # noqa: BLE001
            w.skip("listening/02-live", f"live mode did not start: {err}")
        w.js("() => { try { hideHeard(); stopLive(); setEndMode('manual'); } catch {} }")
    if w.wanted("listening/03-recording"):
        try:
            w.js("() => { startRecording('tap'); }")
            if isinstance(d, AndroidDriver):
                d.allow_prompts()
            w.shot("listening/03-recording", 1.5)
        except Exception as err:  # noqa: BLE001
            w.skip("listening/03-recording", f"the recording did not start: {err}")
        w.js("() => { try { $('cancel').click(); } catch {} }")
    if w.wanted("listening/01-handsfree"):
        try:
            d.tap("#tools")
            d.tap("#handsfree")
            if isinstance(d, AndroidDriver):
                d.allow_prompts()
            time.sleep(0.5)
            w.js("() => showPop(null)")   # the switch keeps the tools sheet open to pick the mode
            end = time.time() + 8
            while time.time() < end and not d.visible("#hfline"):
                time.sleep(0.3)
            if not d.visible("#hfline"):
                raise RuntimeError("the green line never showed")
            w.shot("listening/01-handsfree", 1.0)
        except Exception as err:  # noqa: BLE001
            w.skip("listening/01-handsfree", f"the green line did not show: {err}")
        w.js("() => { try { hfEnd(); } catch {} }")
    # errors
    w.js("() => showError('The talk server is restarting; try again in a moment.')")
    w.shot("errors/01-toast")
    w.js("() => showError('')")
    # a persona's note
    if w.wanted("conversation/07-persona"):
        d.goto(w.base + "/?new=1")
        if d.visible("#startwho"):
            d.tap("#startwho .srow", "Mandy")
            w.send("Is anything due for school this week?")
            try:
                w.wait_count("claude", 1, 20)
                time.sleep(1.2)
                w.quiet()
                w.shot("conversation/07-persona")
            except RuntimeError as err:
                w.skip("conversation/07-persona", f"Mandy did not answer: {err}")
        else:
            w.skip("conversation/07-persona", "no Mandy button")
    # the ended note
    w.js("async () => { await api('/api/close', {method: 'POST'}); }")
    time.sleep(2.5)
    w.shot("errors/02-ended")
    # notes
    d.goto(w.base + "/notes")
    w.shot("notes/01-list", 1.0)
    if d.visible("a[href^='/n/']"):
        d.tap("a[href^='/n/']")
        time.sleep(1.5)
        w.shot("notes/02-past", 1.0)
    else:
        w.skip("notes/02-past", "the list has no note link")


def other_note(base: str) -> None:
    import urllib.request
    req = urllib.request.Request(base + "/api/start", method="POST", data=b'{"topic": "Another note"}',
                                 headers={"Content-Type": "application/json", "X-Talk-Page": "1"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except OSError as err:
        log(f"the second note was not made: {err}")


# ---- the sources ----------------------------------------------------------------------------------------------------------

def run_walk(w: Walk, failed: Path) -> None:
    try:
        walk(w)
    except Exception as err:  # noqa: BLE001
        log(f"{w.kind} stopped: {err}")
        try:
            w.d.shot(failed)
        except Exception:  # noqa: BLE001
            pass
        for b in BOARDS:
            if w.wanted(b[0]) and b[0] not in w.taken and b[0] not in w.skipped:
                w.skipped[b[0]] = f"not reached: {str(err)[:160]}"


def playwright_passes(pw, base: str, shots: Path, work: Path, want: set[str], phone_only: bool) -> list[Walk]:
    browser = pw.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                       "--autoplay-policy=no-user-gesture-required"])
    walks = []
    for kind, opts in [("phone", PHONE)] + ([] if phone_only else [("desktop", DESKTOP)]):
        ctx = browser.new_context(**opts, permissions=["microphone", "camera"], color_scheme="light")
        w = Walk(Driver(ctx.new_page(), kind), base, shots, want)
        run_walk(w, work / f"failed-{kind}.png")
        walks.append(w)
        ctx.close()
    browser.close()
    return walks


def android_pass(pw, port: int, shots: Path, work: Path, want: set[str]) -> Walk | None:
    if shutil.which("adb") is None:
        log("android: skipped, adb is not on PATH")
        return None
    emu = Emulator()
    if not emu.up():
        log(f"android: skipped, no emulator {SERIAL} could be reached or booted")
        return None
    devtools = render.free_port()
    page = None
    try:
        adb("reverse", f"tcp:{port}", f"tcp:{port}")
        # The phone's own keyboard, docked under the page as on a real phone: no stylus handwriting toolbar (the emulator's
        # pointer counts as a stylus) and no floating keyboard kept from a hardware one.
        adb("shell", "settings", "put", "secure", "stylus_handwriting_enabled", "0", check=False)
        adb("shell", "settings", "put", "secure", "show_ime_with_hard_keyboard", "0", check=False)
        adb("shell", "am", "force-stop", "com.google.android.inputmethod.latin", check=False)
        if "chrome_devtools_remote" not in adb("shell", "cat", "/proc/net/unix", check=False):
            adb("shell", "am", "start", "-n", "com.android.chrome/com.google.android.apps.chrome.Main", check=False)
            time.sleep(4)
        adb("forward", f"tcp:{devtools}", "localabstract:chrome_devtools_remote")
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{devtools}")
        ctx = browser.contexts[0]
        page = ctx.new_page()   # a tab of its own, closed at the end
        page.bring_to_front()
        w = Walk(AndroidDriver(page), f"http://localhost:{port}", shots, want)
        run_walk(w, work / "failed-android.png")
        return w
    except Exception as err:  # noqa: BLE001
        log(f"android: skipped, Chrome on the emulator could not be driven: {err}")
        return None
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass
        adb("forward", "--remove", f"tcp:{devtools}", check=False)
        adb("reverse", "--remove", f"tcp:{port}", check=False)
        emu.down()


# ---- the canvas -----------------------------------------------------------------------------------------------------------

def manifest(taken: dict[str, dict[str, dict]], skipped: dict[str, str], kinds=("phone", "android", "desktop"),
             slug: str = "talk-ui", name: str = "Talk screens") -> dict:
    groups: dict[str, list] = {}
    for bid, group, title, caption, _where in BOARDS:
        shots = []
        for key in kinds:
            s = taken.get(key, {}).get(bid)
            if s:
                shots.append({"label": LABELS[key], "file": s["file"], "width": s["width"], "height": s["height"],
                              "viewport": {"width": s["width"], "height": s["height"]}})
        if not shots:
            continue
        n = len(groups.setdefault(group, [])) + 1
        groups[group].append({"number": n, "id": bid, "title": title, "caption": caption, "shots": shots})
    stamp = time.strftime("%Y-%m-%d %H:%M")
    head = subprocess.run(["git", "-C", str(CHECKOUT), "log", "-1", "--format=%h"], capture_output=True, text=True).stdout.strip()
    order = list(GROUP_IDS)
    return {"title": name, "subtitle": f"glasshouse {head}, {stamp}", "id": slug,
            "groups": [{"name": g, "id": GROUP_IDS[g], "boards": groups[g]} for g in order if g in groups],
            "session": {"kind": "canvas", "slug": slug, "cwd": str(CHECKOUT)},
            "comments": {"canvas": slug, "name": name},
            "meta": [f"Captured {stamp} by plugins/talk/tools/journey/capture.py: Phone and Desktop in Playwright, Android in Chrome on the emulator"]
                    + [f"Not captured: {k}: {v}" for k, v in skipped.items()]}


def build(shots: Path, out: Path, doc: dict, file: str = "canvas.json") -> None:
    (shots / file).write_text(json.dumps(doc, indent=1))
    wc = ["uv", "run", "-q", "--with", "webcompanion>=1.7.1", "webcompanion-canvas"]
    check = subprocess.run([*wc, "check", str(shots / file)], capture_output=True, text=True)
    if check.returncode:
        raise SystemExit(f"canvas check failed:\n{check.stdout}{check.stderr}")
    built = subprocess.run([*wc, "build", str(shots / file), "--out", str(out)], capture_output=True, text=True)
    print(built.stdout.strip(), built.stderr.strip(), sep="\n")
    if built.returncode:
        raise SystemExit("canvas build failed")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("features", nargs="*", help="groups to capture again: " + " ".join(GROUP_IDS.values()))
    ap.add_argument("--only", nargs="*", help="board ids (start/01-home ...) or their first part (start, layers ...)")
    ap.add_argument("--journey", choices=("android", "web", "both"), default=None,
                    help="android: Chrome on the Mac's emulator, canvas talk-android; web: Playwright phone and desktop, canvas talk-ui")
    ap.add_argument("--source", choices=("playwright", "android", "all"), default="all", help="the older name of --journey")
    ap.add_argument("--phone-only", action="store_true", help="Playwright's phone only, no desktop")
    ap.add_argument("--open", action="store_true", help="open the canvas when built")
    ap.add_argument("--out", type=Path, default=Path.home() / ".local/share/talk-journey/canvas")
    a = ap.parse_args()
    if a.journey:
        a.source = {"android": "android", "web": "playwright", "both": "all"}[a.journey]
    want = {b[0] for b in BOARDS}
    if a.features:
        known = set(GROUP_IDS.values())
        bad = [f for f in a.features if f not in known]
        if bad:
            raise SystemExit(f"no group {', '.join(bad)}; there are: {', '.join(GROUP_IDS.values())}")
        want = {b[0] for b in BOARDS if GROUP_IDS[b[1]] in a.features}
    if a.only:
        want = {b for b in want if any(b == o or b.startswith(o.rstrip("/") + "/") for o in a.only)}
    work = a.out.parent / "work"
    shots = work / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    for old in shots.glob("*.dark.png"):   # light only since 11 December 2026
        old.unlink()
    run_dir = work / "_run"
    shutil.rmtree(run_dir, ignore_errors=True)
    # Boards and sources not asked for this time keep their last shots: the canvas always holds every board.
    kept_file = work / "taken.json"
    kept = {k: v for k, v in (json.loads(kept_file.read_text()) if kept_file.exists() else {}).items() if k in LABELS}
    sources = {"playwright": ["phone"] + ([] if a.phone_only else ["desktop"]), "android": ["android"],
               "all": ["phone", "android"] + ([] if a.phone_only else ["desktop"])}[a.source]
    for key in sources:
        kept[key] = {b: v for b, v in kept.get(key, {}).items() if b not in want}
    persona = start_persona()
    stub = work / "claude"
    stub.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_claude.py'} \"$@\"\n")
    stub.chmod(0o755)
    env = render.clean_env(run_dir, 0.35)
    env.update(TALK_CLAUDE_COMMAND=str(stub), TALK_PERSONAS=f"mandy=http://127.0.0.1:{persona.server_address[1]}",
               TALK_MACHINE_NAME="journey", TALK_TALKER="0")
    port = render.free_port()
    walks: list[Walk] = []
    try:
        render.start_server(render.talk_folder(CHECKOUT), run_dir, port, env)
        base = f"http://127.0.0.1:{port}"
        log(f"talk server on {base}")
        other_note(base)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            if a.source in ("playwright", "all"):
                walks += playwright_passes(pw, base, shots, work, want, a.phone_only)
            if a.source in ("android", "all"):
                aw = android_pass(pw, port, shots, work, want)
                if aw is not None:
                    walks.append(aw)
    finally:
        render.cleanup()
        persona.shutdown()
    taken = dict(kept)
    skipped: dict[str, str] = {}
    for w in walks:
        taken[w.kind] = {**kept.get(w.kind, {}), **w.taken}
        for k, v in w.skipped.items():
            skipped[f"{k} ({LABELS[w.kind]})"] = v
    kept_file.write_text(json.dumps(taken, indent=1))
    # The web journey's canvas: the page in Playwright, phone and desktop. The Android journey has its own canvas below.
    doc = manifest({k: v for k, v in taken.items() if k != "android"}, {k: v for k, v in skipped.items() if "(Android)" not in k},
                   kinds=("phone", "desktop"), name="Talk on the web (phone and desktop)")
    build(shots, a.out, doc)
    # The real Android browser on a canvas of its own: on the shared canvas its shot sits behind a click, after Phone and Desktop.
    if taken.get("android"):
        android = manifest(taken, {k: v for k, v in skipped.items() if "(Android)" in k}, kinds=("android",),
                           slug="talk-android", name="Talk on Android (Chrome on the emulator)")
        build(shots, a.out.parent / "android", android, file="canvas-android.json")
        log(f"Android canvas: {a.out.parent / 'android'}")
    (a.out / "skipped.json").write_text(json.dumps(skipped, indent=1))
    n = sum(len(g["boards"]) for g in doc["groups"])
    log(f"{n} boards on the canvas in {a.out}; " + ", ".join(f"{LABELS[k]} {len(v)} shots" for k, v in taken.items()))
    for k, v in skipped.items():
        log(f"  not captured: {k}: {v}")
    if a.open:
        subprocess.run(["open", str(a.out / "index.html")], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
