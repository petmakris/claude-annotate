"""draw.js, the parts that need no browser: what it takes the daemon's answer for."""
import shutil
import subprocess
from pathlib import Path

import pytest

DRAW_JS = Path(__file__).resolve().parent.parent / "static" / "draw.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_drawing_that_could_not_be_read_is_asked_for_again_not_taken_for_empty():
    """Opened empty, the pad's first line would replace the saved drawing."""
    src = DRAW_JS.read_text()
    fn = src[src.index("async function stored("):src.index("async function main(")]
    js = """
const replies = [new TypeError("Failed to fetch"), new Error("items/strokes: 502"), { body: { strokes: [1] } }];
const api = { fetchJSON: async () => { const r = replies.shift(); if (r instanceof Error) throw r; return r; } };
globalThis.setTimeout = (f) => Promise.resolve().then(f);
%s
(async () => {
  const kept = await stored("items/strokes");
  replies.push(new Error("items/strokes: 404"));
  console.log(JSON.stringify([kept, await stored("items/strokes")]));
})();
""" % fn
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == '[{"strokes":[1]},{}]', out.stderr
    main = src[src.index("async function main("):]
    assert 'stored("items/strokes")' in main and 'stored("items/photos")' in main


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_picture_added_while_an_update_is_on_its_way_waits_for_the_next():
    src = DRAW_JS.read_text()
    start = src.index("  return (sent) => {")
    clear = src[start:src.index("\n", start)].replace("return ", "const clear = ", 1)
    js = """
let photos = [{ path: "a" }, { path: "b" }];
const render = () => {}, savePhotos = () => {};
%s
const sent = photos.slice();
photos.push({ path: "late" });
clear(sent);
console.log(photos.map((p) => p.path).join());
""" % clear
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "late", out.stderr
    assert "clearPhotos(sent)" in src
