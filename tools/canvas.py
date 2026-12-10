#!/usr/bin/env -S uv run -q --script
# /// script
# dependencies = ["webcompanion>=1.2", "pillow"]
# ///
"""Show a set of screenshots as one canvas that pans and zooms like Figma's (skills/canvas).

Run:  uv run --with pillow tools/canvas.py build MANIFEST.json --out DIR
      python3 tools/canvas.py check MANIFEST.json
      python3 tools/canvas.py outline MANIFEST.json [--tree | --index]
      python3 tools/canvas.py template -o viewer.html

`build` writes DIR/index.html, the images it shows and their thumbnails (DIR may be the manifest's
own folder). `check` prints what is wrong with a manifest and exits 1, or prints "ok". `outline` prints a depth
manifest's nodes: `--index` (the default) is one line per node, `id | depth | tone | title | summary`, which the talk
model reads; `--tree` is an indented tree with each container's roll-up. `template`
writes the page with no data in it, for a project that fills it in itself.
The manifest's format is in webcompanion/canvas/canvas.py (the webcompanion package).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# An app's tooling runs this file by path from a checkout, not through bin/claude-annotate, so the plugin root
# is not on PYTHONPATH.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# A build (every Lomem journey runs one) first brings this checkout to the latest main when that is safe, and
# runs again on the new code when it moved (tools/self_update.py). It never stops the build.
if sys.argv[1:2] == ["build"] and not os.environ.get("CLAUDE_ANNOTATE_UPDATED"):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import self_update  # noqa: E402

    if self_update.here(say=lambda m: print(m, file=sys.stderr)):
        os.environ["CLAUDE_ANNOTATE_UPDATED"] = "1"
        os.execv(sys.executable, [sys.executable, *sys.argv])

from webcompanion.canvas import canvas, depth  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    b = sub.add_parser("build", help="write the canvas folder")
    b.add_argument("manifest", type=Path)
    b.add_argument("--out", type=Path, help="the folder to write (default: the manifest's)")
    c = sub.add_parser("check", help="validate a manifest")
    c.add_argument("manifest", type=Path)
    c.add_argument("--layout", action="store_true", help="format 2: also print each scene's kind, parts, links and crossings from the layout")
    o = sub.add_parser("outline", help="print a depth manifest's nodes")
    o.add_argument("manifest", type=Path)
    og = o.add_mutually_exclusive_group()
    og.add_argument("--tree", action="store_true", help="an indented tree with each container's roll-up")
    og.add_argument("--index", action="store_true", help="one line per node: id | depth | tone | title | summary (default)")
    t = sub.add_parser("template", help="write the page with no data in it")
    t.add_argument("-o", "--out", type=Path, required=True)
    a = ap.parse_args()
    if a.what == "template":
        a.out.write_text(canvas.template())
        print(a.out)
        return 0
    try:
        m = json.loads(a.manifest.read_text())
    except (OSError, ValueError) as e:
        print(f"{a.manifest}: {e}", file=sys.stderr)
        return 1
    errs = canvas.check(m, a.manifest.resolve().parent)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 1
    if a.what == "check":
        for w in depth.warnings(m):
            print(f"warning: {w}", file=sys.stderr)
        if a.layout and (m.get("depth") or {}).get("format") == 2:
            from webcompanion.canvas import scene_layout
            stack = [m["depth"]["root"]]
            while stack:
                n = stack.pop()
                if n.get("scene"):
                    res = scene_layout.layout(n)
                    b, af = res["crossings"]
                    print(f"{n['id']}: {n['scene']['kind']}, {len(n['children'])} parts, {len(res['lay']['links'])} links, crossings {b} -> {af}")
                stack += list(reversed(n.get("children") or []))
        print("ok")
        return 0
    if a.what == "outline":
        if not (m.get("depth") or {}).get("root"):
            print(f"{a.manifest}: no depth outline in this manifest.", file=sys.stderr)
            return 1
        prepared = depth.prepare(m["depth"])["root"]
        if a.tree:
            stack = [prepared]
            while stack:
                n = stack.pop()
                roll = n["rollup"]
                if "name" in n and "title" not in n:   # format 2
                    note = "" if n["leaf"] else f"  [{n['scene']['kind']}" + (f", {roll['n']} {roll['state']}" if roll.get("n") else "") + "]"
                    print("  " * n["depth"] + f"{n['id']}: {n['name']}" + (f" ({n['state']})" if n.get("state") else "") + note)
                    stack += list(reversed(n.get("children") or []))
                    continue
                note = "" if n["leaf"] else f"  [{roll['tone']}" + (f", {roll['open']} open" if roll["open"] else "") + "]"
                tone = f" ({n['tone']})" if n["leaf"] and n.get("tone", "neutral") != "neutral" else ""
                print("  " * n["depth"] + f"{n['id']}: {n['title']}{tone}{note}")
                stack += list(reversed(n.get("children") or []))
        else:
            for r in depth.outline_index(m["depth"]["root"]):
                print(" | ".join([r["id"], str(r["depth"]), r["tone"], r["title"], r["summary"]]))
        return 0
    print(canvas.build(a.manifest, a.out or a.manifest.resolve().parent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
