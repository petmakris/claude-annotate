#!/usr/bin/env python3
"""side: a window beside the terminal where a Claude Code session shows its reply as blocks, and the person answers
with buttons. One small server holds every session's channel; standard library only.

    side.py up   --ch NAME            start the server if it is not running; print the channel's link
    side.py show --ch NAME [FILE]     send one turn (JSON, from FILE or stdin) to the channel's page
    side.py wait --ch NAME            block until the person presses a button; print its text and exit
    side.py serve                     the server itself (`up` starts it in the background)

A turn is {"line": "...", "blocks": [...]}. Block kinds: result, needs, numbers, timeline, compare, jobs, list,
table, code, text, buttons. SKILL.md beside this file gives each one's fields.
"""
from __future__ import annotations

import json
import os
import re
import select
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("SIDE_PORT", "8782"))
BASE = f"http://127.0.0.1:{PORT}"
PUBLIC = os.environ.get("SIDE_URL_BASE", "").rstrip("/") or BASE
STATE = Path(os.environ.get("SIDE_STATE", Path.home() / ".local/state/claude-side"))
KEEP = 30
# The backdrop look, from the plugin's `backdrop` setting through the settings bridge; anything else gives mist.
LOOKS = ("mist", "haze", "frost", "snow", "slate", "storm", "dusk", "graphite", "slate-night", "abyss")
LOOK = os.environ.get("CLAUDE_ANNOTATE_BACKDROP", "").strip()
LOOK = LOOK if LOOK in LOOKS else "mist"
CH = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


# --- Server ----------------------------------------------------------------------------------------------------

def _saved_turns(file: Path) -> list[dict]:
    """The turns a channel's file holds. A file that cannot be read as turns (cut short by a full disk or a power cut)
    is put aside as <name>.bad, so the channel starts empty rather than failing every request from then on."""
    try:
        turns = json.loads(file.read_text())
        if isinstance(turns, list) and all(isinstance(t, dict) and isinstance(t.get("n"), int) for t in turns):
            return turns
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        pass
    try:
        file.replace(file.with_suffix(".bad"))
    except OSError:
        pass
    return []


class Channel:
    def __init__(self, name: str):
        self.name = name
        self.file = STATE / f"{name}.json"
        self.turns: list[dict] = _saved_turns(self.file)
        # answers no session has taken yet: (text, the turn it answers). A turn marked `pending` was answered
        # before the server last stopped and never handed over.
        self.answers: list[tuple] = [(t["answered"], t) for t in self.turns if t.get("pending") and t.get("answered")]
        self.cv = threading.Condition()
        self.version = len(self.turns)

    def _save(self) -> None:
        """Written whole beside the file and then put in its place: a reader never finds half of it."""
        STATE.mkdir(parents=True, exist_ok=True)
        new = self.file.with_suffix(".new")
        new.write_text(json.dumps(self.turns))
        os.replace(new, self.file)

    def add(self, turn: dict) -> None:
        with self.cv:
            turn["at"] = time.strftime("%H:%M")
            turn["n"] = (self.turns[-1]["n"] + 1) if self.turns else 1
            self.turns = (self.turns + [turn])[-KEEP:]
            self._save()
            self.version += 1
            self.cv.notify_all()

    def answer(self, text: str, n: int | None) -> bool:
        """One answer for a turn: a second press (a double click, another tab) is refused, so the session gets one."""
        with self.cv:
            turn = next((t for t in self.turns if t["n"] == n), None)
            if turn is not None:
                if turn.get("answered"):
                    return False
                turn.update(answered=text, pending=True)
            self.answers.append((text, turn))
            self._save()
            self.version += 1
            self.cv.notify_all()
            return True

    def take(self, gone, seconds: float = 600) -> tuple | None:
        """The next answer, waited for; None when none came or the one waiting has hung up (`gone`), which must
        never use an answer up: a doorbell that was killed would otherwise swallow the next press."""
        end = time.monotonic() + seconds
        with self.cv:
            while not gone():
                if self.answers:
                    return self.answers.pop(0)
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self.cv.wait(min(left, 25))
        return None

    def put_back(self, answer: tuple) -> None:
        with self.cv:
            self.answers.insert(0, answer)
            self.cv.notify_all()

    def delivered(self, answer: tuple) -> None:
        if answer[1] is not None:
            with self.cv:
                answer[1].pop("pending", None)
                self._save()


CHANNELS: dict[str, Channel] = {}
LOCK = threading.Lock()


def channel(name: str) -> Channel:
    with LOCK:
        if name not in CHANNELS:
            CHANNELS[name] = Channel(name)
        return CHANNELS[name]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj).encode())

    def _hung_up(self) -> bool:
        """Whether the other end of this request has closed it."""
        try:
            return bool(select.select([self.connection], [], [], 0)[0]) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _route(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) >= 2 and parts[0] == "c" and CH.match(parts[1]):
            return channel(parts[1]), parts[2:]
        return None, parts

    def do_GET(self):
        ch, rest = self._route()
        if self.path == "/health":
            return self._json(200, {"ok": True})
        if ch is None:
            names = sorted(p.stem for p in STATE.glob("*.json")) if STATE.exists() else []
            links = "".join(f'<li><a href="/c/{n}">{n}</a></li>' for n in names)
            return self._send(200, PAGE_INDEX.replace("{{links}}", links or "<li>No sessions yet.</li>").encode(), "text/html; charset=utf-8")
        if not rest:
            return self._send(200, page(ch.name).encode(), "text/html; charset=utf-8")
        if rest == ["turns"]:
            return self._json(200, {"turns": ch.turns, "version": ch.version})
        if rest == ["events"]:                      # server-sent events: a new version wakes the page
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            seen = -1
            try:
                while True:
                    with ch.cv:
                        if ch.version == seen:
                            ch.cv.wait(25)
                        v = ch.version
                    msg = f"data: {v}\n\n" if v != seen else ": ping\n\n"
                    seen = v
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
        if rest == ["answer"]:                      # the session's doorbell: wait for one press
            got = ch.take(self._hung_up)
            if got is None:
                return None if self._hung_up() else self._json(204, {})
            try:
                self._json(200, {"text": got[0]})
            except OSError:
                return ch.put_back(got)
            return ch.delivered(got)
        self._json(404, {"error": "not found"})

    def do_POST(self):
        ch, rest = self._route()
        if ch is None:
            return self._json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._json(400, {"error": "not JSON"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "not a JSON object"})
        if rest == ["turn"]:
            if not isinstance(body.get("blocks"), list) or not all(isinstance(b, dict) for b in body["blocks"]):
                return self._json(400, {"error": "a turn needs blocks: [...], each an object"})
            ch.add(body)
            return self._json(200, {"ok": True})
        if rest == ["answer"] and self.headers.get("X-Side") == "1":
            text = str(body.get("text", "")).strip()
            if not text:
                return self._json(400, {"error": "empty"})
            if not ch.answer(text[:2000], body.get("n")):
                return self._json(409, {"error": "answered already"})
            return self._json(200, {"ok": True})
        self._json(404, {"error": "not found"})


def serve() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    httpd.daemon_threads = True
    httpd.serve_forever()


# --- Client ----------------------------------------------------------------------------------------------------

def alive() -> bool:
    try:
        with urllib.request.urlopen(f"{BASE}/health", timeout=1) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def up(name: str) -> None:
    if not alive():
        STATE.mkdir(parents=True, exist_ok=True)
        log = open(STATE / "server.log", "a")
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"], stdout=log, stderr=log,
                         stdin=subprocess.DEVNULL, start_new_session=True)
        for _ in range(50):
            if alive():
                break
            time.sleep(0.1)
        else:
            sys.exit(f"side: the server did not start on port {PORT}; see {STATE / 'server.log'}")
    print(f"Link {PUBLIC}/c/{name}")


def post(name: str, path: str, obj: dict) -> dict:
    req = urllib.request.Request(f"{BASE}/c/{name}/{path}", data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def show(name: str, src: str | None) -> None:
    raw = Path(src).read_text() if src else sys.stdin.read()
    try:
        turn = json.loads(raw)
    except json.JSONDecodeError as e:
        sys.exit(f"side: the turn is not JSON: {e}")
    if not alive():
        up(name)
    try:
        post(name, "turn", turn)
    except urllib.error.HTTPError as e:
        sys.exit(f"side: {e.code} {e.read().decode()}")
    print("shown")


def wait(name: str) -> None:
    while True:
        try:
            with urllib.request.urlopen(f"{BASE}/c/{name}/answer", timeout=700) as r:
                if r.status == 200:
                    print("SIDE_ANSWER " + json.loads(r.read())["text"])
                    return
        except (urllib.error.URLError, OSError, TimeoutError):
            time.sleep(2)
            if not alive():
                up(name)


def main(argv: list[str]) -> None:
    if not argv:
        sys.exit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "serve":
        return serve()
    name = None
    if "--ch" in args:
        i = args.index("--ch")
        name = args[i + 1]
        args = args[:i] + args[i + 2:]
    if not name or not CH.match(name):
        sys.exit("side: --ch NAME is needed: lowercase letters, digits and hyphens")
    if cmd == "up":
        return up(name)
    if cmd == "show":
        return show(name, args[0] if args else None)
    if cmd == "wait":
        return wait(name)
    sys.exit(__doc__)


# --- Page ------------------------------------------------------------------------------------------------------

PAGE_INDEX = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>side</title>
<style>body{font:15px system-ui,sans-serif;margin:40px}</style></head><body><h1>Sessions</h1><ul>{{links}}</ul></body></html>"""


def page(name: str) -> str:
    css = (HERE / "backdrop.min.css").read_text() if (HERE / "backdrop.min.css").exists() else ""
    return PAGE.replace("{{css}}", css).replace("{{name}}", name).replace("{{look}}", LOOK)


PAGE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{{name}} · side</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>{{css}}</style>
<style>
:root{--ink:#1d2024;--dim:#5b616a;--card:#fff;--line:#e3e5e8;--ok:#1f8a4c;--okbg:#e6f4ec;--run:#2f6fd6;--runbg:#e8f0fc;
--you:#b4570e;--youbg:#fcefe3;--bad:#c23b32;--badbg:#fbe9e7;--info:#5b616a;--infobg:#eef0f2}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);min-height:100vh}
main{max-width:1200px;margin:0 auto;padding:18px 20px 60px}
header{display:flex;justify-content:space-between;align-items:baseline;margin:0 4px 12px;color:var(--dim);font-size:13px}
header b{color:var(--ink);font-size:14px}
.turn{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:26px}
.full{grid-column:1/-1}
.card{background:var(--card);border-radius:14px;padding:16px 20px;box-shadow:0 1px 2px rgba(0,0,0,.05),0 6px 20px rgba(0,0,0,.06);min-width:0}
h2{font-size:14px;margin:0 0 10px;color:var(--dim);font-weight:600}
code{font:12.5px "JetBrains Mono",ui-monospace,monospace;background:#f1f2f4;border-radius:5px;padding:1px 5px}
.result{display:grid;grid-template-columns:52px 1fr auto;gap:16px;align-items:center;border-left:6px solid var(--c)}
.dot{width:46px;height:46px;border-radius:50%;display:grid;place-items:center;font-size:22px;font-weight:700;background:var(--bg);color:var(--c)}
.result h1{font-size:21px;margin:0;line-height:1.25}.result p{margin:3px 0 0;color:var(--dim)}
.s-ok{--c:var(--ok);--bg:var(--okbg)}.s-fail{--c:var(--bad);--bg:var(--badbg)}.s-run{--c:var(--run);--bg:var(--runbg)}
.s-info{--c:var(--info);--bg:var(--infobg)}.s-you{--c:var(--you);--bg:var(--youbg)}.s-wait{--c:var(--info);--bg:var(--infobg)}
.nums{display:flex;gap:24px}.num b{display:block;font-size:24px;line-height:1.1}.num span{font-size:12px;color:var(--dim)}
.needs{border-radius:14px;padding:12px 18px;background:var(--youbg);color:#6b3507}.needs.none{background:rgba(255,255,255,.6);color:var(--dim)}
.needs b{font-weight:600}
.grid{display:grid;row-gap:9px;column-gap:12px;align-items:center;font-size:14px}
.tl{grid-template-columns:70px 22px 1fr}.tl .t{font:12.5px "JetBrains Mono",monospace;color:var(--dim)}
.mark{font-weight:700;color:var(--c)}
.jobs{grid-template-columns:minmax(90px,max-content) 1fr 88px 110px}
.jobs .n{font:12.5px "JetBrains Mono",monospace}
.pill{font-size:12px;font-weight:600;border-radius:999px;padding:2px 10px;text-align:center;background:var(--bg);color:var(--c)}
.bar{height:6px;border-radius:3px;background:#eceef1;overflow:hidden}.bar i{display:block;height:100%;background:var(--c)}
.list{grid-template-columns:22px 1fr}
.cmp{display:grid;grid-template-columns:1fr 1fr;gap:12px}.big{font-size:30px;font-weight:700;line-height:1.1}
.cmp .b .big{color:var(--bad)}.cmp .a .big{color:var(--ok)}.note{font-size:12.5px;color:var(--dim)}
table{border-collapse:collapse;width:100%;font-size:14px}th{text-align:left;color:var(--dim);font-weight:600;font-size:12.5px}
th,td{padding:6px 10px 6px 0;border-bottom:1px solid var(--line)}tr:last-child td{border-bottom:0}
pre{margin:0;background:#0d1117;color:#e6edf3;border-radius:10px;padding:12px 14px;font:13px/1.6 "JetBrains Mono",monospace;overflow:auto}
.text p{margin:0}
.btns{display:flex;gap:10px;flex-wrap:wrap}
button{font:inherit;font-size:14px;border:1px solid var(--line);background:#fff;border-radius:10px;padding:8px 14px;cursor:pointer;color:var(--ink)}
button:first-child{background:var(--ink);color:#fff;border-color:var(--ink)}
button:disabled{opacity:.45;cursor:default}
.sent{margin-top:8px;font-size:13px;color:var(--ok)}
.free{display:flex;gap:10px;margin-top:10px}.free input{flex:1;font:inherit;font-size:14px;border:1px solid var(--line);border-radius:10px;padding:8px 12px}
.old{background:rgba(255,255,255,.7);border-radius:12px;padding:10px 16px;margin-bottom:8px;cursor:pointer;display:flex;gap:12px;align-items:center;font-size:14px}
.old .at{color:var(--dim);font:12.5px "JetBrains Mono",monospace}
.empty{color:var(--dim);text-align:center;margin-top:20vh}
.flow{display:flex;align-items:stretch;gap:0;overflow-x:auto}
.node{flex:1;min-width:140px;border:2px solid var(--c);background:var(--bg);border-radius:12px;padding:10px 12px}
.node b{display:block;font-size:15px}.node span{font-size:13px;color:var(--dim)}
.arrow{flex:0 0 auto;min-width:110px;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:0 6px;text-align:center}
.arrow i{font-style:normal;font-size:22px;line-height:1;color:var(--c)}.arrow span{font-size:12px;color:var(--c);font-weight:600}
.flow-note{margin-top:10px;font-size:13.5px;color:var(--dim)}
</style></head>
<body class="bd bd-{{look}}"><main>
<header><b>{{name}}</b><span id="state" role="status">connecting</span></header>
<div id="root"></div>
</main>
<script>
const CH = "{{name}}";
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const md = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
const MARK = {ok:"✓", fail:"✗", run:"●", info:"·", you:"→", wait:"○"};
const st = (s) => (MARK[s] ? s : "info");
const card = (cls, inner, title) => `<div class="card ${cls}">${title ? `<h2>${md(title)}</h2>` : ""}${inner}</div>`;
const B = {
  result: (b) => `<div class="card result full s-${st(b.state)}"><div class="dot">${MARK[st(b.state)]}</div>
    <div><h1>${md(b.title)}</h1>${b.text ? `<p>${md(b.text)}</p>` : ""}</div>
    <div class="nums">${(b.numbers || []).map((n) => `<div class="num"><b>${esc(n.value)}</b><span>${esc(n.label)}</span></div>`).join("")}</div></div>`,
  needs: (b) => b.text ? `<div class="needs full"><b>Needs you:</b> ${md(b.text)}</div>` : `<div class="needs none full">Nothing needs you.</div>`,
  numbers: (b) => card(b.wide ? "full" : "", `<div class="nums">${(b.items || []).map((n) => `<div class="num"><b>${esc(n.value)}</b><span>${esc(n.label)}</span></div>`).join("")}</div>`, b.title),
  timeline: (b) => card(b.wide ? "full" : "", `<div class="grid tl">${(b.items || []).map((i) => `<span class="t">${esc(i.t)}</span><span class="mark s-${st(i.state)}">${MARK[st(i.state)]}</span><span>${md(i.text)}</span>`).join("")}</div>`, b.title),
  compare: (b) => card(b.wide ? "full" : "", `<div class="cmp"><div class="b"><div class="big">${esc(b.before?.value)}</div><div class="note">${md(b.before?.label)}</div></div>
    <div class="a"><div class="big">${esc(b.after?.value)}</div><div class="note">${md(b.after?.label)}</div></div></div>`, b.title),
  jobs: (b) => card("full", `<div class="grid jobs">${(b.rows || []).map((r) => `<span class="n">${esc(r.name)}</span><span>${md(r.text)}</span>
    <span class="pill s-${st(r.state)}">${esc(r.label || {ok:"done",fail:"failed",run:"running",wait:"waiting",you:"needs you",info:""}[st(r.state)])}</span>
    <div class="bar s-${st(r.state)}">${r.pct != null ? `<i style="width:${Math.max(0, Math.min(100, +r.pct))}%"></i>` : ""}</div>`).join("")}</div>`, b.title),
  list: (b) => card(b.wide ? "full" : "", `<div class="grid list">${(b.items || []).map((i) => `<span class="mark s-${st(i.state)}">${MARK[st(i.state)]}</span><span>${md(i.text)}</span>`).join("")}</div>`, b.title),
  table: (b) => card("full", `<table><thead><tr>${(b.head || []).map((h) => `<th>${md(h)}</th>`).join("")}</tr></thead>
    <tbody>${(b.rows || []).map((r) => `<tr>${r.map((c) => `<td>${md(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`, b.title),
  code: (b) => card(b.wide === false ? "" : "full", `<pre>${esc(b.text)}</pre>`, b.title),
  text: (b) => card(b.wide === false ? "" : "full", `<div class="text"><p>${md(b.text)}</p></div>`, b.title),
  flow: (b) => card("full", `<div class="flow">${(b.nodes || []).map((n, i) => {
      const a = i < (b.links || []).length ? b.links[i] : null;
      return `<div class="node s-${st(n.state)}"><b>${md(n.title)}</b><span>${md(n.text)}</span></div>` +
        (i < b.nodes.length - 1 ? `<div class="arrow s-${st(a?.state)}"><i>${a?.state === "fail" ? "✗" : "→"}</i><span>${md(a?.text)}</span></div>` : "");
    }).join("")}</div>${b.note ? `<div class="flow-note">${md(b.note)}</div>` : ""}`, b.title),
  buttons: (b, t) => card("full", `<div class="btns">${(b.items || []).map((x) => `<button data-n="${t.n}" ${t.answered ? "disabled" : ""}>${esc(x)}</button>`).join("")}</div>
    ${b.free !== false ? `<div class="free"><input data-n="${t.n}" placeholder="Or type an answer" aria-label="Or type an answer" ${t.answered ? "disabled" : ""}><button data-free="${t.n}" ${t.answered ? "disabled" : ""}>Send</button></div>` : ""}
    ${t.answered ? `<div class="sent">✓ Sent: ${esc(t.answered)}</div>` : ""}`, b.title || "Answer"),
};
const open = new Set();
const drafts = new Map();   // turn number -> the words typed in its box and not sent yet: a new turn never loses them
let newest = null;          // the turn last shown at the top
const one = (b, t) => {     // a block the page cannot draw says so; it never takes the page down with it
  try { return (Object.hasOwn(B, b.kind) ? B[b.kind] : B.text)(b, t); }
  catch (e) { return card("full", `<div class="text"><p>This block could not be shown: ${esc(e.message)}</p></div>`); }
};
const state = (text) => { document.getElementById("state").textContent = text; };
function render(turns) {
  const root = document.getElementById("root");
  if (!turns.length) { root.innerHTML = `<p class="empty">The session's next reply shows here.</p>`; return; }
  const at = document.activeElement, caret = at?.selectionStart;
  const had = at?.matches?.("input[data-n]") ? `input[data-n="${at.dataset.n}"]` : at?.matches?.("[data-old]") ? `[data-old="${at.dataset.old}"]` : null;
  const last = turns[turns.length - 1];
  if (newest !== null && newest !== last.n && drafts.get(String(newest))) open.add(newest);   // a turn being answered stays open under the new one
  newest = last.n;
  const block = (t) => `<div class="turn">${(Array.isArray(t.blocks) ? t.blocks : []).map((b) => one(b, t)).join("")}</div>`;
  const row = (t, on) => `<div class="old" data-old="${t.n}" role="button" tabindex="0" aria-expanded="${on}"><span class="at">${esc(t.at)}</span><span>${md(t.line || (on ? "" : (t.blocks?.[0] || {}).title) || "")}</span></div>`;
  const older = turns.slice(0, -1).reverse().map((t) => open.has(t.n) ? row(t, true) + block(t) : row(t, false)).join("");
  root.innerHTML = block(last) + older;
  for (const i of root.querySelectorAll("input[data-n]")) if (!i.disabled && drafts.get(i.dataset.n)) i.value = drafts.get(i.dataset.n);
  const back = had && root.querySelector(had);
  if (back) { back.focus(); if (caret != null && back.setSelectionRange) back.setSelectionRange(caret, caret); }
}
let asked = 0, painted = 0;
async function load() {
  const mine = ++asked;
  let j;
  try { const r = await fetch(`/c/${CH}/turns`); if (!r.ok) throw new Error(r.status); j = await r.json(); }
  catch { state("reconnecting"); return; }   // the event stream comes back with the server, and its first message loads again
  if (mine < painted) return;                // a later load is on the page already
  painted = mine;
  render(j.turns);
}
const sending = new Set();
async function answer(text, n) {
  if (sending.has(n)) return;
  sending.add(n);
  try {
    const r = await fetch(`/c/${CH}/answer`, {method: "POST", headers: {"Content-Type": "application/json", "X-Side": "1"}, body: JSON.stringify({text, n: +n})});
    if (!r.ok && r.status !== 409) throw new Error(r.status);   // 409: answered already, and the turns say with what
    drafts.delete(n);
    for (const i of document.querySelectorAll(`input[data-n="${n}"]`)) i.value = "";
    await load();
  } catch { state("not sent, try again"); }
  finally { sending.delete(n); }
}
const toggle = (old) => { const n = +old.dataset.old; if (!open.delete(n)) open.add(n); load(); };
document.addEventListener("click", (e) => {
  const old = e.target.closest("[data-old]");
  if (old) return toggle(old);
  const b = e.target.closest("button");
  if (!b || b.disabled) return;
  if (b.dataset.free) { const i = b.closest(".free").querySelector("input"); if (i.value.trim()) answer(i.value.trim(), b.dataset.free); return; }
  if (b.dataset.n) answer(b.textContent, b.dataset.n);
});
document.addEventListener("input", (e) => { if (e.target.matches("input[data-n]")) drafts.set(e.target.dataset.n, e.target.value); });
document.addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  if (e.key === "Enter" && e.target.matches("input[data-n]") && e.target.value.trim()) answer(e.target.value.trim(), e.target.dataset.n);
  if ((e.key === "Enter" || e.key === " ") && e.target.matches("[data-old]")) { e.preventDefault(); toggle(e.target); }
});
function listen() {
  const es = new EventSource(`/c/${CH}/events`);
  es.onopen = () => state("live");
  es.onmessage = () => load();
  es.onerror = () => {
    state("reconnecting");
    if (es.readyState === 2) setTimeout(listen, 3000);   // an error answer (a proxy with no server behind it) ends the stream for good
  };
}
load(); listen();
</script></body></html>"""


if __name__ == "__main__":
    main(sys.argv[1:])
