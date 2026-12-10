#!/usr/bin/env -S uv run -q --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Ground a finished depth document before it is shown (skills/canvas, depth mode). Offline apart from git.

Run:  uv run tools/depth_doc_check.py DOC.json --quotes SOURCE.txt [--quotes MORE.txt] [--layers 4-6]

It checks what `webcompanion-canvas check` cannot: that the document is true to its sources.
  - every `quote` block's text appears verbatim in a --quotes file (whitespace runs are one space, so a quote may
    wrap lines in the source; an ellipsis `...` in the quote splits it into parts that must each appear, in order);
  - every leaf is proved (code, quote, chips with an https link, or a figure, table or status with a `src`), and
    a leaf with tone `open` says in its summary what is missing;
  - ids are unique and kebab-case, tones sit on leaves only, `refs` and table `to` name nodes, fan-out is 2 to 7;
  - the number of node layers is within --layers (default 4-6);
  - the root's roll-up (worst tone of its leaves, and how many are open) is printed and must name the open count;
  - `depth_code.py verify` passes: every baked code block is the file's own lines at its ref.
Exit 1 on any problem; prints the roll-up and the layer counts on success.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORDER = ("open", "real", "ready", "ok", "withdrawn", "neutral")  # worst first
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _load_depth_code():
    spec = importlib.util.spec_from_file_location("depth_code", HERE / "depth_code.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def nodes(root: dict):
    """(node, parent id, depth) in preorder."""
    stack = [(root, None, 0)]
    while stack:
        n, p, d = stack.pop()
        yield n, p, d
        for c in reversed(n.get("children") or []):
            stack.append((c, n.get("id"), d + 1))


def quote_in(text: str, sources: list[str]) -> bool:
    parts = [squash(p) for p in re.split(r"\.\.\.|…", text) if squash(p)]
    if not parts:  # an empty quote proves nothing
        return False
    for src in sources:
        pos = 0
        for part in parts:
            at = src.find(part, pos)
            if at < 0:
                break
            pos = at + len(part)
        else:
            return True
    return False


def proof(node: dict) -> str | None:
    """The kind of proof a leaf holds, or None."""
    for b in node.get("body") or []:
        k = b.get("kind")
        if k == "code" and b.get("lines"):
            return "code"
        if k == "quote" and str(b.get("href", "")).startswith("https://"):
            return "quote"
        if k == "chips" and any(str(i.get("href", "")).startswith("https://") for i in b.get("items") or []):
            return "link"
        if k in ("figure", "table", "status") and str(b.get("src", "")).strip():
            return k
    return None


def rollup(root: dict) -> tuple[str, int]:
    leaves = [n for n, _, _ in nodes(root) if not n.get("children")]
    tones = [n.get("tone", "neutral") for n in leaves]
    worst = min(tones, key=lambda t: ORDER.index(t) if t in ORDER else len(ORDER)) if tones else "neutral"
    return worst, tones.count("open")


def check(doc: dict, quote_files: list[Path], layers: tuple[int, int], dc=None) -> tuple[list[str], dict]:
    errs: list[str] = []
    root = (doc.get("depth") or {}).get("root")
    if not isinstance(root, dict):
        return ["no depth.root"], {}
    sources = []
    for p in quote_files:
        try:
            sources.append(squash(p.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            errs.append(f"--quotes {p}: cannot be read ({e.strerror if isinstance(e, OSError) else 'not UTF-8 text'})")
    all_nodes = list(nodes(root))
    ids = [n.get("id") for n, _, _ in all_nodes]
    seen: set = set()
    for i in ids:
        if i in seen:
            errs.append(f"{i}: id used twice")
        seen.add(i)
        if not isinstance(i, str) or not ID.match(i) or i == "all":
            errs.append(f"{i!r}: not a valid node id")
    for n, parent, depth in all_nodes:
        at, kids = n.get("id"), n.get("children") or []
        if kids and not 2 <= len(kids) <= 7:
            errs.append(f"{at}: {len(kids)} children; 2 to 7 are allowed")
        if kids and n.get("tone"):
            errs.append(f"{at}: a tone on a container")
        if n.get("tone", "neutral") not in ORDER:
            errs.append(f"{at}: {n['tone']!r} is not a tone ({', '.join(ORDER)})")
        for r in n.get("refs") or []:
            if r not in seen:
                errs.append(f"{at}: refs names no node: {r}")
        for b in n.get("body") or []:
            for row in b.get("rows") or [] if b.get("kind") == "table" else []:
                for cell in row:
                    to = cell.get("to") if isinstance(cell, dict) else None
                    if to and to not in seen:
                        errs.append(f"{at}: table cell points at no node: {to}")
            if b.get("kind") == "quote" and not quote_in(b.get("text", ""), sources):
                errs.append(f"{at}: quote not found verbatim in the sources: {b.get('text', '')[:70]!r}")
        if not kids:
            if not proof(n):
                errs.append(f"{at}: a leaf with no proof")
            if n.get("tone") == "open" and not re.search(r"missing|undecided|unknown|\bnot?\b", n.get("summary", ""), re.I):
                errs.append(f"{at}: an open leaf must say in its summary what is missing")
    depths = max(d for _, _, d in all_nodes) + 1
    if not layers[0] <= depths <= layers[1]:
        errs.append(f"{depths} node layers; {layers[0]} to {layers[1]} are expected")
    tone, opened = rollup(root)
    if opened and tone != "open":
        errs.append(f"root roll-up is {tone} though {opened} leaves are open")
    try:
        errs += [p for p in (dc or _load_depth_code()).verify(doc) if not p.startswith("no code block carries")]
    except Exception as e:  # a git problem is a problem of the document too
        errs.append(f"depth_code verify: {e}")
    return errs, {"layers": depths, "nodes": len(all_nodes), "leaves": sum(1 for n, _, _ in all_nodes if not n.get("children")),
                  "rollup": tone, "open": opened}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("doc")
    ap.add_argument("--quotes", action="append", default=[], help="a source file the quotes must appear in (repeatable)")
    ap.add_argument("--layers", default="4-6", help="allowed node layers, MIN-MAX")
    a = ap.parse_args(argv)
    lo, hi = (int(x) for x in a.layers.split("-"))
    try:
        doc = json.loads(Path(a.doc).read_text())
    except (OSError, ValueError) as e:
        print(f"{a.doc}: {e}", file=sys.stderr)
        return 1
    errs, info = check(doc, [Path(q) for q in a.quotes], (lo, hi))
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 1
    print(f"ok: {info['layers']} node layers, {info['nodes']} nodes, {info['leaves']} leaves, "
          f"root roll-up {info['rollup']} ({info['open']} open)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
