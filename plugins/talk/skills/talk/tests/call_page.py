"""The call page's own JavaScript (call.js and the call-*.js files its HTML loads after it) run under node on a small DOM (webcompanion.testing.DOM_SHIM):
no browser, no microphone, no stage page.

A call is served as the other tests serve it (a fake speech engine, each answer `seconds` long with its words
spread evenly), and what the page polls is that call's /api/state as it stood before any answer and after
each one. The page is the call's own HTML; its stage is an empty frame that says it is ready, and what the
page posts to it is kept. The audio element plays when the test says it does: play_to(t) moves it on as a
browser would, frame by frame, and end() plays it out. Timers run on a virtual clock (advance(ms)).

A test writes statements against the page (js) and reads values back (check); run() runs them all in one
node process and returns the checks' values."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from helpers import AUTH, CALL, run as run_async, running_app

STATIC = Path(__file__).resolve().parents[1] / "static"
from webcompanion.testing import DOM_SHIM as SHIM  # noqa: E402
STAGE = "http://stage.test/s/abc/"
PAGE = f"http://127.0.0.1:8000/c/{CALL}"

def page_scripts(html: str) -> list[str]:
    """The call page's own scripts, as its HTML loads them (`<script src="/static/call-*.js">`), in that order:
    the page is one program in several files, and a test runs them the way the browser does."""
    names = re.findall(r'<script src="/static/(call[\w-]*\.js)"></script>', html)
    assert names and names[0] == "call.js", names
    return [str(STATIC / name) for name in names]


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


async def _settle(call):
    import asyncio
    for _ in range(100):
        if all(e.get("speech") in (None, "ready", "failed") for e in call.entries):
            return
        await asyncio.sleep(0.02)


def served(tmp_path, answers, seconds=4.0, voices=(), code=None):
    """The call page's HTML and its /api/state before any answer and after each of `answers`. `voices`: the
    engine's voices offered to the page's picker, as speech.voices() gives them. `code`: the call's code folder."""
    from unittest.mock import patch

    import talk

    async def go():
        async with running_app(tmp_path, stage_url=STAGE, **({"code": code} if code else {})) as (client, call, fake):
            fake.seconds = seconds
            states = [await (await client.get("/api/state", headers=AUTH)).json()]
            for text in answers:
                await call.answer(text)
                await _settle(call)
                states.append(await (await client.get("/api/state", headers=AUTH)).json())
            return await (await client.get(f"/c/{CALL}")).text(), states
    with patch.object(talk.speech, "voices", lambda wait=True: list(voices)):
        return run_async(go())


PRELUDE = """
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { install, settle, advance, message, setBody, document, ShimEvent } from %(shim)s;
install({ width: 1300, url: %(url)s });
const HTML = %(html)s, STATES = %(states)s;
let served = STATES[%(start)d];
const respond = (body) => ({ ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body) });
const sentTo = [];  // what the page sent the server besides its polls: [path, body]
const claims = [];  // what the page asked of /api/player: {page, take}
const polls = {n: 0};
const polled = [];  // the address of each poll of /api/state, query included
globalThis.fetch = async (path, opts = {}) => {
  if (String(path).startsWith("/api/state")) { polls.n++; polled.push(String(path)); }
  if (String(path) === "/api/player") claims.push(JSON.parse(opts.body));
  else if (!String(path).startsWith("/api/state")) sentTo.push([String(path), opts.body ? JSON.parse(opts.body) : null]);
  if (String(path) === "/api/player" && globalThis.playerReply) return respond(globalThis.playerReply(JSON.parse(opts.body)));
  if (String(path).startsWith("/api/state")) {
    const v = new URL(path, location.href).searchParams.get("v");
    return respond(v === served.v ? { v, same: true } : served);
  }
  return respond({});
};
%(storage)s
{
  const session = new Map(Object.entries(%(session)s));  // this tab's sessionStorage: it survives a reload, a new tab starts empty
  globalThis.sessionStorage = { getItem: (k) => (session.has(k) ? session.get(k) : null), setItem: (k, v) => session.set(k, String(v)),
                                removeItem: (k) => session.delete(k), clear: () => session.clear(), dump: () => Object.fromEntries(session) };
}
globalThis.CustomEvent = ShimEvent;  // the page raises talk:send, talk:refine and talk:copy: the shim's event carries `detail` as init says
globalThis.getSelection ??= () => "";  // no text is selected under node: a tap on a word plays
// the headset's media keys: the page registers its play and pause handlers here, and a test presses them
if (globalThis.navigator && !("mediaSession" in navigator)) navigator.mediaSession = { handlers: {}, setActionHandler(a, f) { this.handlers[a] = f; } };
globalThis.MediaMetadata ??= class { constructor(o) { Object.assign(this, o); } };
document.documentElement.dataset.theme = "light";
setBody(HTML);
window.CFG = JSON.parse(%(cfg)s);
for (const f of %(files)s) vm.runInThisContext(readFileSync(f, "utf8"), { filename: f.split("/").pop() });
const $ = (id) => document.getElementById(id);
const audio = $("audio");
audio.duration = %(seconds)s;
const stageWin = $("stage").contentWindow;
const toStage = () => stageWin.posted;
const fromStage = (m) => message(m, stageWin, "http://stage.test");
// the server moves on to state i: the page sees it on its next poll
async function serve(i) { served = STATES[i]; await advance(900); }
// the voice plays on to t seconds, a frame at a time
async function playTo(t) {
  for (let x = audio.currentTime; x < t; x += 0.05) { audio._t = x; await settle(1); }
  audio._t = t; await settle(1);
}
async function end() { await playTo(audio.duration); audio.end(); await settle(); }
// as playTo, but the voice stays where the page paused it
async function playOn(t) {
  for (let x = audio.currentTime; x < t && !audio.paused; x += 0.05) { audio._t = x; await settle(1); }
  if (!audio.paused) { audio._t = t; await settle(1); }
}
const key = (k, target = document.body) => target.dispatchEvent(new ShimEvent("keydown", { key: k, bubbles: true }));
const out = [];
await advance(100);
fromStage({ type: "stage:ready" });
await settle();
"""


class CallPage:
    def __init__(self, html: str, states: list, *, start: int = 0, seconds: float = 4.0, autoplay: bool = True,
                 stored: dict | None = None, query: str = "", session: dict | None = None, before: str = ""):
        self.html, self.states, self.start, self.seconds, self.autoplay = html, states, start, seconds, autoplay
        self.query = query  # the address' query string, "?screen=tv" and the like
        self.session = session or {}  # what this tab's sessionStorage holds when the page opens, by full key
        self.stored = stored or {}  # what this origin's localStorage holds when the page opens, by key after "talk."
        self.before = before  # JavaScript run before the page's scripts load: a server the page asks at once (a past note)
        self.steps: list = []

    def js(self, code):
        self.steps.append(code + "\nawait settle();")
        return self

    def check(self, expr):
        self.steps.append("out.push(%s);" % expr)
        return self

    def run(self):
        cfg = re.search(r"window\.CFG = (.*?);</script>", self.html).group(1).replace("<\\/", "</")
        prelude = PRELUDE % {
            "shim": json.dumps(SHIM.as_uri()), "url": json.dumps(PAGE + self.query), "html": json.dumps(self.html),
            "states": json.dumps(self.states), "start": self.start, "cfg": json.dumps(cfg),
            "files": json.dumps(page_scripts(self.html)), "seconds": self.seconds, "session": json.dumps(self.session),
            "storage": self.before + ("" if self.autoplay else 'localStorage.setItem("talk.autoplay", "false");')
                       + "".join(f"localStorage.setItem({json.dumps('talk.' + k)}, {json.dumps(json.dumps(v))});" for k, v in self.stored.items()),
        }
        code = prelude + "\n".join(self.steps) + "\nprocess.stdout.write(JSON.stringify(out));\nprocess.exit(0);\n"
        done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr[-4000:]
        return json.loads(done.stdout)
