#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.45"]
# ///
"""Every screen of Talk's web page, at phone and desktop size, on one journey canvas that takes comments.

    uv run plugins/talk/tools/journey/capture.py [--only ID ...] [--phone-only] [--open] [--out DIR]

It starts this checkout's own Talk server on a free port (never 8766, never the machine's service) with the silent speech engine
of tools/talk_render, a stand-in Claude (fake_claude.py) and a stand-in persona, all in a scratch folder, so no real note, voice
or Claude run is touched. It walks the page through its screens in Playwright's Chromium, takes each board's shots, writes
canvas.json and builds the canvas with webcompanion-canvas into --out (default ~/.local/share/talk-journey/canvas).
README.md lists the boards.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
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
    return subprocess.Popen(["uv", "run", "-q", "--python", "3.12", "--with", "aiohttp", "--with", "webcompanion>=1.5.3",
                             "python", str(render.HERE / "serve.py"), *args], env=env, stdin=subprocess.DEVNULL, **kw)


render.uv_python = _uv_python

PHONE = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True}
DESKTOP = {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 1}

# id, group, title, caption, where (both | phone | desktop), dark too
BOARDS = [
    ("start/01-home", "Start", "Home, no note yet", "The page before the first press: who answers, Hands-free, the mic.", "both", True),
    ("start/02-persona", "Start", "Home with a persona chosen", "Mandy picked to answer; her line under the field.", "both", False),
    ("conversation/01-working", "Conversation", "Claude working", "A turn sent; the status line says what Claude does.", "both", False),
    ("conversation/02-answer", "Conversation", "Question and answer", "The answer in, the player button idle.", "both", True),
    ("conversation/03-playing", "Conversation", "Answer playing", "The voice plays; the word being said is marked.", "both", False),
    ("conversation/04-long", "Conversation", "Long answer with code", "A list and a code block in the column.", "both", False),
    ("conversation/05-ask", "Conversation", "Question card", "An answer that ends with choices.", "both", False),
    ("conversation/06-prompt", "Conversation", "Refined prompt card", "A prompt ready to start, with Copy and Start work.", "both", False),
    ("conversation/07-persona", "Conversation", "A persona's answer", "Mandy answers a note; her chip beside the title.", "both", False),
    ("listening/01-handsfree", "Listening", "Hands-free on", "The dark cover while hands-free listens.", "both", False),
    ("listening/02-live", "Listening", "Words while speaking", "Live mode: the words heard so far in the bubble.", "both", False),
    ("listening/03-recording", "Listening", "Recording by hand", "The mic pressed: the wave and Done.", "both", False),
    ("listening/04-camera", "Listening", "Camera window", "The camera that watches the mouth.", "both", False),
    ("layers/01-settings", "Settings and layers", "Settings", "The gear open, top.", "both", True),
    ("layers/02-settings-end", "Settings and layers", "Settings, scrolled", "The gear open, its last rows.", "both", False),
    ("layers/03-voices", "Settings and layers", "Voices list", "The voice row open in place.", "both", False),
    ("layers/04-keys", "Settings and layers", "Keyboard shortcuts", "The ? sheet; a keyboard only.", "desktop", False),
    ("layers/05-calls", "Settings and layers", "Calls list", "The other open notes of this server.", "both", False),
    ("notes/01-list", "Notes", "Notes list", "Every note of this machine.", "both", True),
    ("notes/02-past", "Notes", "A past note", "A note opened from the list, read only.", "both", False),
    ("errors/01-toast", "Errors", "Error toast", "A failure said in the toast, with Retry where it helps.", "both", False),
    ("errors/02-ended", "Errors", "Call ended", "The page after its note was ended.", "both", False),
]
GROUP_IDS = {"Start": "start", "Conversation": "conversation", "Listening": "listening", "Settings and layers": "layers",
             "Notes": "notes", "Errors": "errors"}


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


# ---- the walk -------------------------------------------------------------------------------------------------------------

class Walk:
    def __init__(self, page, base: str, shots: Path, kind: str, want: set[str], dark: bool = False):
        self.page, self.base, self.shots, self.kind, self.want, self.dark = page, base, shots, kind, want, dark
        self.taken: dict[str, dict] = {}
        self.skipped: dict[str, str] = {}

    def wanted(self, board: str) -> bool:
        spec = next(b for b in BOARDS if b[0] == board)
        where = spec[4]
        if where != "both" and where != self.kind:
            return False
        if self.dark and not spec[5]:
            return False
        return board in self.want

    def shot(self, board: str, settle: float = 0.6) -> None:
        if not self.wanted(board):
            return
        time.sleep(settle)
        name = board.replace("/", "-") + f".{self.kind}{'.dark' if self.dark else ''}.png"
        self.page.screenshot(path=str(self.shots / name))
        vp = self.page.viewport_size
        self.taken[board] = {"file": name, "width": vp["width"], "height": vp["height"]}
        log(f"{self.kind}{' dark' if self.dark else ''}: {board}")

    def skip(self, board: str, why: str) -> None:
        if self.wanted(board):
            self.skipped[board] = why
            log(f"{self.kind}: {board} skipped: {why}")

    def js(self, code: str, arg=None):
        return self.page.evaluate(code, arg)

    def send(self, text: str) -> None:
        p = self.page
        p.fill("#text", text)
        p.dispatch_event("#text", "input")
        n = self.js("() => (typeof view !== 'undefined' && view.entries || []).filter(e => e.who === 'you').length")
        for sel in ("#sendtext", "#actsend"):
            if p.is_visible(sel):
                p.click(sel)
                break
        else:
            p.press("#text", "Enter")
        end = time.time() + 10
        while time.time() < end:   # sent once the page lists it (the home page first makes the note and moves to its address)
            try:
                if self.js("() => (typeof view !== 'undefined' && view.entries || []).filter(e => e.who === 'you').length") > n:
                    return
            except Exception:  # noqa: BLE001 - the page is moving to the note's address
                pass
            time.sleep(0.3)
        raise RuntimeError(f"the message was not sent: {text!r}")

    def answers(self) -> int:
        return self.js("() => (typeof view !== 'undefined' && view.entries || []).filter(e => e.who === 'claude').length")

    def wait_answers(self, n: int, timeout: float = 30) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if self.answers() >= n:
                return
            time.sleep(0.3)
        raise RuntimeError(f"no answer {n} in {timeout}s")

    def quiet(self) -> None:
        self.js("() => { try { audio.pause(); } catch {} }")

    def close_layers(self) -> None:
        self.js("() => { try { if (openPop) showPop(null); } catch {} }")


def walk(w: Walk) -> None:
    p = w.page
    p.goto(w.base + "/?new=1")
    p.wait_for_selector("#text")
    if w.dark:
        w.js("() => { localStorage.setItem('talk.theme', JSON.stringify('dark')); }")
        p.reload()
        p.wait_for_selector("#text")
    w.shot("start/01-home")
    # a persona chosen on the home page, then back to Claude
    if w.wanted("start/02-persona"):
        btn = p.query_selector("#whoseg button:has-text('Mandy')")
        if btn:
            btn.click()
            w.shot("start/02-persona")
            p.click("#whoseg button:has-text('Claude')")
        else:
            w.skip("start/02-persona", "no Mandy button on the home page")
    # the conversation: Claude at work, then the answer
    w.send("A slow question, to see Claude at work.")
    try:
        p.wait_for_function("() => /working|Reading|Running|Searching/i.test(document.body.innerText)", timeout=10000)
        w.shot("conversation/01-working", 1.0)
    except Exception as err:  # noqa: BLE001
        w.skip("conversation/01-working", f"no status line showed: {err}")
    w.wait_answers(1)
    time.sleep(1.5)
    w.quiet()
    w.shot("conversation/02-answer")
    if w.dark:
        w.js("() => { try { showPop('pGear'); } catch {} }")
        w.shot("layers/01-settings")
        w.close_layers()
        p.goto(w.base + "/notes")
        w.shot("notes/01-list", 1.0)
        return
    # playing: from the start of the answer, shot while the voice is on
    w.js("() => { const e = view.entries.filter(x => x.who === 'claude').pop(); playFrom(e, 0.6); }")
    w.shot("conversation/03-playing", 0.9)
    w.quiet()
    w.send("A long answer please, with code.")
    w.wait_answers(2)
    time.sleep(1.2)
    w.quiet()
    w.shot("conversation/04-long")
    w.send("Please ask me which way to go.")
    w.wait_answers(3)
    time.sleep(1.5)
    w.quiet()
    w.shot("conversation/05-ask")
    # settle the card with its first choice so the next turn is plain
    first = p.query_selector(".askcard button, .stopcard button")
    if first:
        first.click()
        time.sleep(2)
    w.quiet()
    w.send("Refine this into a prompt for the player change.")
    try:
        p.wait_for_function("() => /Start work/.test(document.body.innerText)", timeout=20000)
        w.quiet()
        w.shot("conversation/06-prompt", 1.0)
    except Exception as err:  # noqa: BLE001
        w.skip("conversation/06-prompt", f"no prompt card showed: {err}")
    w.quiet()
    # layers
    p.click("#gear")
    w.shot("layers/01-settings")
    if w.wanted("layers/02-settings-end"):
        scroll = ("(to) => { const g = $('pGear'); const sc = [g, ...g.querySelectorAll('*')].find(e => e.scrollHeight > e.clientHeight + 20"
                  " && /auto|scroll/.test(getComputedStyle(e).overflowY)) || document.scrollingElement;"
                  " sc.scrollTop = to < 0 ? sc.scrollHeight : to; }")
        w.js(scroll, -1)
        w.shot("layers/02-settings-end")
        w.js(scroll, 0)
    if p.is_visible("#voicerow"):
        w.js("() => { openVoices(true); $('voicerow').scrollIntoView({block: 'start'}); }")
        w.shot("layers/03-voices")
        w.js("() => openVoices(false)")
    else:
        w.skip("layers/03-voices", "the voice row is not shown with this speech engine")
    if w.kind == "desktop":
        if p.is_visible("#keysrow"):
            p.click("#keysrow")
            w.shot("layers/04-keys")
        else:
            w.skip("layers/04-keys", "no Keyboard shortcuts row")
    w.close_layers()
    if p.is_visible("#callsbtn"):
        p.click("#callsbtn")
        w.shot("layers/05-calls")
        w.close_layers()
    else:
        w.skip("layers/05-calls", "the Calls button shows only while another note needs you, and none did in this pass")
    # listening
    if p.is_visible("#camopen"):
        p.click("#camopen")
        w.shot("listening/04-camera", 1.5)
        w.js("() => { try { camClose(); } catch {} }")
    else:
        w.skip("listening/04-camera", "no camera button")
    if w.wanted("listening/02-live"):
        try:
            w.js("async () => { setEndMode('send'); await startLive(); showHeard('Can you explain how the pending id is used when'); }")
            w.shot("listening/02-live", 1.0)
        except Exception as err:  # noqa: BLE001
            w.skip("listening/02-live", f"live mode did not start: {err}")
        w.js("() => { try { hideHeard(); stopLive(); setEndMode('manual'); } catch {} }")
    if w.wanted("listening/03-recording"):
        try:
            w.js("async () => { await startRecording('tap'); }")
            w.shot("listening/03-recording", 1.2)
        except Exception as err:  # noqa: BLE001
            w.skip("listening/03-recording", f"the recording did not start: {err}")
        w.js("() => { try { cancelRecording(); } catch { try { stopRecording(); } catch {} } }")
    if w.wanted("listening/01-handsfree"):
        try:
            p.click("#handsfree")
            p.wait_for_selector("#hfcover:not([hidden])", timeout=8000)
            w.shot("listening/01-handsfree", 1.0)
        except Exception as err:  # noqa: BLE001
            w.skip("listening/01-handsfree", f"the cover did not show: {err}")
        w.js("() => { try { hfEnd(); } catch {} }")
    # errors
    w.js("() => showError('The talk server is restarting; try again in a moment.')")
    w.shot("errors/01-toast")
    w.js("() => showError('')")
    # a persona's note: a new note with Mandy
    if w.wanted("conversation/07-persona"):
        p.goto(w.base + "/?new=1")
        p.wait_for_selector("#text")
        btn = p.query_selector("#whoseg button:has-text('Mandy')")
        if btn:
            btn.click()
            w.send("Is anything due for school this week?")
            try:
                w.wait_answers(1, 20)
                time.sleep(1.2)
                w.quiet()
                w.shot("conversation/07-persona")
            except Exception as err:  # noqa: BLE001
                w.skip("conversation/07-persona", f"Mandy did not answer: {err}")
        else:
            w.skip("conversation/07-persona", "no Mandy button")
    # the ended note
    w.js("async () => { await api('/api/close', {method: 'POST'}); }")
    time.sleep(2.5)
    w.shot("errors/02-ended")
    # notes
    p.goto(w.base + "/notes")
    p.wait_for_load_state("networkidle")
    w.shot("notes/01-list", 1.0)
    link = p.query_selector("a[href^='/n/']")
    if link:
        link.click()
        p.wait_for_load_state("networkidle")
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


# ---- the canvas -----------------------------------------------------------------------------------------------------------

def manifest(taken: dict[str, dict[str, dict]], skipped: dict[str, str]) -> dict:
    groups: dict[str, list] = {}
    for bid, group, title, caption, _where, _dark in BOARDS:
        shots = []
        for key, label in (("phone", "Phone"), ("desktop", "Desktop"), ("phone.dark", "Phone, dark"), ("desktop.dark", "Desktop, dark")):
            s = taken.get(key, {}).get(bid)
            if s:
                shots.append({"label": label, "file": s["file"], "width": s["width"], "height": s["height"],
                              "viewport": {"width": s["width"], "height": s["height"]}})
        if not shots:
            continue
        n = len(groups.setdefault(group, [])) + 1
        groups[group].append({"number": n, "id": bid, "title": title, "caption": caption, "shots": shots})
    stamp = time.strftime("%Y-%m-%d %H:%M")
    head = subprocess.run(["git", "-C", str(CHECKOUT), "log", "-1", "--format=%h"], capture_output=True, text=True).stdout.strip()
    return {"title": "Talk screens", "subtitle": f"glasshouse {head}, {stamp}", "id": "talk-ui",
            "groups": [{"name": g, "id": GROUP_IDS[g], "boards": b} for g, b in groups.items()],
            "session": {"kind": "canvas", "slug": "talk-ui", "cwd": str(CHECKOUT)},
            "comments": {"canvas": "talk-ui", "name": "Talk screens"},
            "meta": [f"Captured {stamp} by plugins/talk/tools/journey/capture.py"]
                    + [f"Not captured: {k}: {v}" for k, v in skipped.items()]}


def build(shots: Path, out: Path, doc: dict) -> None:
    (shots / "canvas.json").write_text(json.dumps(doc, indent=1))
    wc = ["uv", "run", "-q", "--with", "webcompanion>=1.5.3", "webcompanion-canvas"]
    check = subprocess.run([*wc, "check", str(shots / "canvas.json")], capture_output=True, text=True)
    if check.returncode:
        raise SystemExit(f"canvas check failed:\n{check.stdout}{check.stderr}")
    built = subprocess.run([*wc, "build", str(shots / "canvas.json"), "--out", str(out)], capture_output=True, text=True)
    print(built.stdout.strip(), built.stderr.strip(), sep="\n")
    if built.returncode:
        raise SystemExit("canvas build failed")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("features", nargs="*", help="groups to capture again: start conversation listening layers notes errors")
    ap.add_argument("--only", nargs="*", help="board ids (start/01-home ...) or their first part (start, layers ...)")
    ap.add_argument("--phone-only", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the canvas when built")
    ap.add_argument("--out", type=Path, default=Path.home() / ".local/share/talk-journey/canvas")
    a = ap.parse_args()
    want = {b[0] for b in BOARDS}
    if a.features:
        known = set(GROUP_IDS.values())
        bad = [f for f in a.features if f not in known]
        if bad:
            raise SystemExit(f"no feature {', '.join(bad)}; there are: {', '.join(sorted(known))}")
        want = {b[0] for b in BOARDS if GROUP_IDS[b[1]] in a.features}
    if a.only:
        want = {b for b in want if any(b == o or b.startswith(o.rstrip("/") + "/") for o in a.only)}
    work = a.out.parent / "work"
    shots = work / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    run_dir = work / "_run"
    shutil.rmtree(run_dir, ignore_errors=True)
    # Boards not asked for this time keep their last shots: the canvas always holds every board.
    kept_file = work / "taken.json"
    kept = json.loads(kept_file.read_text()) if kept_file.exists() else {}
    for key in kept:
        kept[key] = {b: v for b, v in kept[key].items() if b not in want}
    persona = start_persona()
    stub = work / "claude"
    stub.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_claude.py'} \"$@\"\n")
    stub.chmod(0o755)
    env = render.clean_env(run_dir, 0.35)
    env.update(TALK_CLAUDE_COMMAND=str(stub), TALK_PERSONAS=f"mandy=http://127.0.0.1:{persona.server_address[1]}",
               TALK_MACHINE_NAME="journey", TALK_TALKER="0")
    port = render.free_port()
    taken: dict[str, dict] = {}
    skipped: dict[str, str] = {}
    try:
        render.start_server(render.talk_folder(CHECKOUT), run_dir, port, env)
        base = f"http://127.0.0.1:{port}"
        log(f"talk server on {base}")
        other_note(base)   # a second open note, so the Calls button shows
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                               "--autoplay-policy=no-user-gesture-required"])
            passes = [("phone", PHONE, False), ("phone", PHONE, True)]
            if not a.phone_only:
                passes += [("desktop", DESKTOP, False), ("desktop", DESKTOP, True)]
            for kind, opts, dark in passes:
                ctx = browser.new_context(**opts, permissions=["microphone", "camera"], color_scheme="dark" if dark else "light")
                page = ctx.new_page()
                w = Walk(page, base, shots, kind, want, dark)
                try:
                    walk(w)
                except Exception as err:  # noqa: BLE001
                    log(f"{kind}{' dark' if dark else ''} stopped: {err}")
                    page.screenshot(path=str(work / f"failed-{kind}{'-dark' if dark else ''}.png"))
                    for b in BOARDS:
                        if w.wanted(b[0]) and b[0] not in w.taken and b[0] not in w.skipped:
                            w.skipped[b[0]] = f"not reached: {str(err)[:120]}"
                taken[kind + (".dark" if dark else "")] = {**kept.get(kind + (".dark" if dark else ""), {}), **w.taken}
                for k, v in w.skipped.items():
                    skipped.setdefault(k, f"{kind}: {v}")
                ctx.close()
            browser.close()
    finally:
        render.cleanup()
        persona.shutdown()
    for key, boards in kept.items():
        taken.setdefault(key, boards)
    kept_file.write_text(json.dumps(taken, indent=1))
    doc = manifest(taken, skipped)
    build(shots, a.out, doc)
    (a.out / "skipped.json").write_text(json.dumps(skipped, indent=1))
    n = sum(len(g["boards"]) for g in doc["groups"])
    log(f"{n} boards on the canvas in {a.out}; {len(skipped)} not captured")
    for k, v in skipped.items():
        log(f"  not captured: {k}: {v}")
    if a.open:
        subprocess.run(["open", str(a.out / "index.html")], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
