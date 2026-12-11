#!/usr/bin/env -S uv run -q --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["playwright", "pytest", "aiohttp>=3.10,<4", "webcompanion>=1.6.1", "pillow"]
# ///
"""End to end, with no live call and no daemon: a talk board of kind `depth` moves the camera of a depth page.

Run:  uv run tools/depth_e2e_check.py --manifest PATH/depth.json [--code DIR] [--ids a,b,c] [--stub] [--shots DIR]

Three links, each run with its real code, joined by the messages one records for the next:

  a. talk, in process: a `talk.Call` with `--code` set reads a reply holding [[show depth: ...]] and six sentences
     carrying [[go: ...]] tags (the root, one branch, one deep node, a node of another branch, a container, `all`),
     and compiles the scene. No problem may be raised.
  b. the stage, in node: the real stage.js under the DOM shim (plugins/talk/skills/stage/tests/stage_page.py) shows the board with
     that scene and is sent a `stage:frame` per frame; the `depth:camera` messages it posts to the iframe are recorded.
  c. the page, in Chromium: a throwaway http.server on an ephemeral port serves the built page folder and a harness
     that hosts it in a same-origin iframe; the recorded messages are replayed into it. After each: `depth:arrived`
     answers it, the target node's rect is inside the viewport at tier 2 (the root only fitted), no visible text is
     under 11.5 px, the flight took 450 to 1800 ms, and the next one started where the last ended. A wheel on the
     frame must post `depth:user`.

It starts no webcompanion daemon, opens no call, restarts no server and touches no running call.
`--stub` runs the same chain against plugins/talk/skills/stage/tests/fixtures/depth_stub.html (and the invented house-tour manifest
when no --manifest is given): the page-side measures, which need the real engine's DOM, are then skipped.
Prints the message log; exit 1 on any failure. Playwright's Chromium must be installed (`playwright install chromium`).
"""
import argparse
import http.server
import json
import shutil
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TALK = REPO / "plugins" / "talk"
PAGES = REPO / "plugins" / "pages"
sys.path.insert(0, str(TALK))
sys.path.insert(0, str(TALK / "skills" / "talk"))
sys.path.insert(0, str(TALK / "skills" / "stage" / "tests"))

STUB_PAGE = TALK / "skills" / "stage" / "tests" / "fixtures" / "depth_stub.html"
MINI = PAGES / "skills" / "canvas" / "tests" / "fixtures" / "depth-mini.json"
# The flight is clamped to 450 to 1800 ms in the page; the harness times it from the post to the reply, so allow 100 ms of message latency.
MIN_TEXT_PX, MIN_FLIGHT_MS, MAX_FLIGHT_MS = 11.5, 450, 1900
# How the engine's DOM names a node and its tier; written here once so Verify can adjust them in one place.
NODE_SELECTORS = '[data-node="{id}"], [data-id="{id}"], #node-{id}'
TIER_ATTRS = ("data-tier", "data-t", "data-face")   # format 2 names the face, not a tier
OPEN_FACES = ("2", "scene", "opening")

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL", msg, file=sys.stderr)


def say(msg: str) -> None:
    print(msg)


# -- a. talk ---------------------------------------------------------------------------------------------------------

def pick_ids(rows: list[dict], given: str | None) -> list[str]:
    """Six camera targets: the root, a depth-1 node, the deepest leaf under the first branch, a leaf of the last
    branch, a container, and `all`. `--ids` overrides the middle four."""
    if given:
        return [i.strip() for i in given.split(",") if i.strip()]
    by_parent: dict = {}
    for r in rows:
        by_parent.setdefault(r["parent"], []).append(r)
    root = next(r for r in rows if r["parent"] is None)
    top = by_parent.get(root["id"], [])

    def deepest_leaf(node):
        best = node
        for r in rows:
            if r["leaf"] and r["depth"] > best["depth"]:
                p = r
                while p and p["parent"] != node["id"] and p["parent"] is not None:
                    p = next(x for x in rows if x["id"] == p["parent"])
                if p and p["parent"] == node["id"]:
                    best = r
        return best

    first = top[0] if top else root
    last = top[-1] if top else root
    container = next((r for r in rows if not r["leaf"] and r["parent"] is not None), first)
    ids = [first["id"], deepest_leaf(first)["id"], deepest_leaf(last)["id"], container["id"]]
    return [i for n, i in enumerate(ids) if i not in ids[:n]] or [first["id"]]


SENTENCES = [
    "Here is the whole document, from above.",
    "This part is the first thing to read.",
    "Underneath it sits the proof for that claim.",
    "A different branch holds another proof.",
    "Between them sits a container of its own.",
    "And that is the whole document again.",
]


def compile_talk(manifest: Path, code: Path, ids: list[str], title: str):
    import talk
    import argparse
    out = Path(tempfile.mkdtemp(prefix="depth-e2e-talk-"))
    call = talk.Call(argparse.Namespace(
        code=code, voice="test-voice", language="auto", idle_minutes=60, port=0, no_open=True, stage_base=None,
        url_base=None, topic="depth e2e", out=None), "depth e2e", out / "out")
    rel = manifest.resolve().relative_to(code.resolve()).as_posix()
    targets = ["all", *ids[:4]]
    targets += [ids[0]] * max(0, 5 - len(targets))
    targets.append("all")
    reply = f"[[show depth: {rel} | {title}]] This is a document read by zooming. "
    reply += " ".join(f"[[go: {t}]] {s}" for t, s in zip(targets, SENTENCES))
    shown = call.split_reply(reply)
    if call.board.problems:
        fail(f"talk raised problems: {call.board.problems}")
    items = [i for i in call.board.items if i["kind"] == "depth"]
    if len(items) != 1:
        fail(f"expected one depth board, found {len(items)}")
        return None, targets, shown
    item = items[0]
    frames = (item.get("scene") or {}).get("frames") or []
    want = [["node:" + rows_root(item)] if t == "all" else ["node:" + t] for t in targets]
    got = [f["focus"] for f in frames[1:-1]]
    if got != want:
        fail(f"compiled frames {got} differ from the tags {want}")
    cues = [c for c in call.reply_cues if c["kind"] == "frame"]
    say(f"a. talk: {len(frames)} frames ({len(cues)} frame cues), targets {targets}, problems {call.board.problems}")
    return item, targets, shown


def rows_root(item: dict) -> str:
    return next(r["id"] for r in item["visual"]["nodes"] if r["parent"] is None)


# -- b. the stage ----------------------------------------------------------------------------------------------------

def run_stage(item: dict, code: Path):
    from stage_page import StagePage
    import talk
    _, source, title = talk.stage_view(item)
    scene = item["scene"]
    frame = "pane('depth').querySelector('iframe')"
    page = StagePage(code, embedded=True)
    page.cwd = str(code)
    page.show("depth", source, title=title, extra={"scene": scene}).open()
    page.js(f"message({{type: 'depth:ready', nodes: []}}, {frame}.contentWindow);")
    page.send({"type": "stage:state", "front": "depth", "frames": {"depth": 0}, "keys": 0})
    for n in range(1, scene["rest"]):
        page.send({"type": "stage:frame", "view": "depth", "n": n, "animate": True})
    page.js("window.__user = 0;")
    page.check(f"{frame}.getAttribute('sandbox')")
    page.check(f"{frame}.contentWindow.posted.filter((m) => m.type === 'depth:camera')")
    out = page.run()
    sandbox, cams = out[-2], out[-1]
    if sandbox is not None:
        fail("the depth iframe carries a sandbox attribute")
    if len(cams) != scene["rest"] - 1:
        fail(f"the stage posted {len(cams)} camera messages for {scene['rest'] - 1} frames: {cams}")
    for c in cams:
        say(f"b. stage posted depth:camera seq={c['seq']} nodes={c['nodes']} animate={c['animate']}")
    return cams, source


# -- c. the page -----------------------------------------------------------------------------------------------------

HARNESS = """<!doctype html><meta charset="utf-8"><title>depth e2e harness</title>
<style>html,body{margin:0;height:100%}iframe{border:0;width:100vw;height:100vh;display:block}</style>
<iframe id="f" src="/built/index.html"></iframe>
<script>
const f = document.getElementById("f");
window.log = []; window.ready = false;
addEventListener("message", (e) => {
  if (e.source !== f.contentWindow || e.origin !== location.origin || !e.data) return;
  window.log.push({...e.data, at: performance.now()});
  if (e.data.type === "depth:ready") window.ready = true;
});
window.send = (m) => { const t = performance.now(); f.contentWindow.postMessage(m, location.origin); return t; };
</script>"""

MEASURE = """(args) => {
  const [id, sel, tierAttrs] = args, w = document.getElementById('f').contentWindow, d = w.document;
  const el = id ? d.querySelector(sel) : null;
  const vw = w.innerWidth, vh = w.innerHeight;
  const out = {vw, vh, view: w.canvasDepth && w.canvasDepth.view ? w.canvasDepth.view() : null, found: !!el};
  if (el) {
    const r = el.getBoundingClientRect();
    out.rect = {x: r.x, y: r.y, w: r.width, h: r.height};
    out.tier = tierAttrs.map(a => el.getAttribute(a)).find(v => v != null) ?? null;
    out.small = [...el.querySelectorAll('*')].filter(e => {
      const cs = getComputedStyle(e); if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity === 0) return false;
      const r = e.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
      if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) return false;
      return r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw && parseFloat(cs.fontSize) * (r.width / (e.offsetWidth || r.width)) < (el.hasAttribute('data-face') ? 8.9 : %(min)s);
    }).slice(0, 8).map(e => [e.className && String(e.className).slice(0, 30) || e.tagName, parseFloat(getComputedStyle(e).fontSize)]);
  }
  return out;
}""" % {"min": MIN_TEXT_PX}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve(root: Path):
    handler = lambda *a, **k: Quiet(*a, directory=str(root), **k)  # noqa: E731
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    srv.allow_reuse_address = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_page(cams: list, built: Path, stub: bool, shots: Path | None, targets: list, root_id: str):
    from playwright.sync_api import sync_playwright
    site = Path(tempfile.mkdtemp(prefix="depth-e2e-site-"))
    shutil.copytree(built, site / "built")
    (site / "harness.html").write_text(HARNESS)
    srv = serve(site)
    port = srv.server_address[1]
    say(f"c. throwaway server on 127.0.0.1:{port} (stopped at the end)")
    last_end = None
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            pg.goto(f"http://127.0.0.1:{port}/harness.html")
            try:
                pg.wait_for_function("window.ready === true", timeout=15000)
            except Exception:
                fail("the page never posted depth:ready")
                return
            ready = pg.evaluate("window.log.find(m => m.type === 'depth:ready')")
            say(f"c. page posted depth:ready with {len(ready.get('nodes') or [])} nodes")
            if not ready.get("nodes"):
                fail("depth:ready carried no nodes")
            known = {n["id"] for n in ready.get("nodes") or []}
            for i, cam in enumerate(cams):
                missing = [n for n in cam["nodes"] if known and n not in known]
                if missing:
                    fail(f"camera {cam['seq']} names ids the page does not have: {missing}")
                msg = {k: cam[k] for k in ("type", "seq", "nodes", "animate") if k in cam}
                start_view = pg.evaluate("document.getElementById('f').contentWindow.canvasDepth?.view?.() ?? null")
                t0 = pg.evaluate("(m) => send(m)", msg)
                try:
                    pg.wait_for_function("(s) => window.log.some(m => m.type === 'depth:arrived' && m.seq === s)", arg=cam["seq"], timeout=8000)
                except Exception:
                    fail(f"depth:camera seq={cam['seq']} {cam['nodes']} was not answered by depth:arrived")
                    continue
                arrived = pg.evaluate("(s) => window.log.find(m => m.type === 'depth:arrived' && m.seq === s)", cam["seq"])
                ms = arrived["at"] - t0
                say(f"c. camera seq={cam['seq']} nodes={cam['nodes']} animate={cam['animate']} -> arrived in {ms:.0f} ms")
                if not stub and cam["animate"] and not (MIN_FLIGHT_MS <= ms <= MAX_FLIGHT_MS):
                    fail(f"flight to {cam['nodes']} took {ms:.0f} ms, outside {MIN_FLIGHT_MS} to {MAX_FLIGHT_MS}")
                if not stub:
                    if last_end is not None and start_view is not None and last_end != start_view:
                        fail(f"flight {cam['seq']} did not start where the last one ended: {last_end} vs {start_view}")
                    ids = cam["nodes"]
                    is_root = ids == [root_id]
                    sel = NODE_SELECTORS.format(id=ids[0])
                    m = pg.evaluate(MEASURE, [ids[0], sel, list(TIER_ATTRS)])
                    last_end = m["view"]
                    if not m["found"]:
                        fail(f"no element for node {ids[0]} (selectors {sel}); adjust NODE_SELECTORS")
                    else:
                        r = m["rect"]
                        inside = r["x"] >= -1 and r["y"] >= -1 and r["x"] + r["w"] <= m["vw"] + 1 and r["y"] + r["h"] <= m["vh"] + 1
                        if not inside and not (r["w"] > m["vw"] or r["h"] > m["vh"]):
                            fail(f"node {ids[0]} is not inside the viewport: {r} in {m['vw']}x{m['vh']}")
                        elif not inside:
                            say(f"c.   node {ids[0]} is larger than the window (anchored at its top left): {r}")
                        if not is_root and len(ids) == 1 and str(m["tier"]) not in OPEN_FACES:
                            fail(f"node {ids[0]} is at tier {m['tier']}, not 2")
                        if m["small"]:
                            fail(f"visible text under {MIN_TEXT_PX}px in {ids[0]}: {m['small']}")
                    if shots:
                        shots.mkdir(parents=True, exist_ok=True)
                        pg.screenshot(path=str(shots / f"e2e-{cam['seq']:02d}-{ids[0]}.png"))
                else:
                    last_end = None
            # the reader taking the camera: a wheel on the frame must post depth:user
            before = pg.evaluate("window.log.filter(m => m.type === 'depth:user').length")
            if stub:
                pg.frame_locator("#f").locator("#user").click()
            else:
                pg.mouse.move(720, 450)
                pg.mouse.wheel(0, -240)
            try:
                pg.wait_for_function("(n) => window.log.filter(m => m.type === 'depth:user').length > n", arg=before, timeout=4000)
                say("c. a wheel on the frame posted depth:user" if not stub else "c. the stub's button posted depth:user")
            except Exception:
                fail("a wheel on the frame did not post depth:user")
            say("c. message log: " + json.dumps([{k: v for k, v in m.items() if k != "at"} for m in pg.evaluate("window.log")])[:4000])
            b.close()
    finally:
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(site, ignore_errors=True)


# -- main ------------------------------------------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", type=Path, help="a depth manifest (default with --stub: the invented house-tour fixture)")
    ap.add_argument("--code", type=Path, help="the project folder talk is started with (default: the manifest's folder)")
    ap.add_argument("--ids", help="comma list of camera targets in place of the picked ones")
    ap.add_argument("--stub", action="store_true", help="use the stub page instead of the built one; skip page-side measures")
    ap.add_argument("--shots", type=Path, help="a folder for a screenshot after each flight")
    a = ap.parse_args()
    scratch = Path(tempfile.mkdtemp(prefix="depth-e2e-"))
    manifest = a.manifest
    if manifest is None:
        if not a.stub:
            ap.error("--manifest is required (or --stub)")
        manifest = MINI
    if a.stub and a.manifest is None:
        (scratch / "docs").mkdir()
        shutil.copy(MINI, scratch / "docs" / "depth.json")
        manifest, code = scratch / "docs" / "depth.json", scratch
    else:
        manifest = manifest.resolve()
        code = (a.code or manifest.parent).resolve()
    from webcompanion.canvas import canvas
    if a.stub:
        # the stub stands in for the engine: any manifest with a `depth` key passes, and "building" copies the stub page
        def build(path, out):
            out.mkdir(parents=True, exist_ok=True)
            shutil.copy(STUB_PAGE, out / "index.html")
            return out / "index.html"
        canvas.check = lambda m, base=None: [] if isinstance(m.get("depth"), dict) else ["no depth key"]
        canvas.build = build
    m = json.loads(manifest.read_text())
    from webcompanion.canvas import depth
    rows = depth.outline_index(m["depth"]["root"])
    ids = pick_ids(rows, a.ids)
    item, targets, _ = compile_talk(manifest, code, ids, "Depth document")
    if item is None:
        return 1
    cams, source = run_stage(item, code)
    built = code / source["dir"]
    run_page(cams, built, a.stub, a.shots, targets, rows[0]["id"])
    shutil.rmtree(scratch, ignore_errors=True)
    print("ok" if not failures else f"{len(failures)} failure(s)", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
