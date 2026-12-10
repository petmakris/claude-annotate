#!/usr/bin/env -S uv run -q --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Fill and verify the code blocks of a depth document from git (skills/canvas, depth mode).

Run:  uv run tools/depth_code.py fill   MANIFEST.json [--force]
      uv run tools/depth_code.py verify MANIFEST.json

A `code` block in a depth manifest (in a node's `body`, or in the `plate.blocks` of a format 2 leaf) may carry `from`, a reference to the real file:
    {"repo": "<path to a checkout>", "ref": "<commit>", "path": "<file in the repo>",
     "start": 1, "end": 10, "hl": [5] or ["12-13"]}      (line numbers are the file's own)
`fill` turns each `from` block that has no `lines` into the baked token lines the page draws: it reads
`git show ref:path`, cuts start..end, paints it with Shiki (tools/depth_highlight.mjs, GitHub Dark Default),
marks the `hl` lines, sets `start` and, when `href` is unset, derives the remote's https blob URL with the
line range. It fails when the file or the range is not at that ref. `--force` refills a block that has lines.
`verify` re-reads every `from` and checks that the baked text equals the file's lines: the grounding gate,
so a hand-edited or stale block is found. Both exit 1 on any problem, and print what was done.
The page never sees `from` (canvas.py drops it), so a build needs no checkout.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
HIGHLIGHT = HERE / "depth_highlight.mjs"
WIDE = 70  # the contract's one-row width of a code line; wider lines are reported, not refused


class CodeError(Exception):
    pass


def _git(repo: str, *args: str) -> str:
    repo_path = str(Path(repo).expanduser())
    # A file that is not UTF-8 is read with a mark for each byte it cannot show; text=True alone would stop on it.
    p = subprocess.run(["git", "-C", repo_path, *args], capture_output=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise CodeError(f"git -C {repo} {' '.join(args)}: {p.stderr.strip() or 'failed'}")
    return p.stdout


def blocks(manifest: dict) -> Iterator[tuple[str, dict]]:
    """Every code block of the outline, with where it is (the node id and the block's index)."""
    root = (manifest.get("depth") or {}).get("root")
    stack = [root] if isinstance(root, dict) else []
    while stack:
        node = stack.pop()
        plate = node.get("plate")
        for where, found in (("body", node.get("body")),
                             ("plate.blocks", plate.get("blocks") if isinstance(plate, dict) else None)):
            for i, b in enumerate(found or []):
                if isinstance(b, dict) and b.get("kind") == "code":
                    yield f"{node.get('id')}.{where}[{i}]", b
        stack.extend(reversed(node.get("children") or []))


def file_lines(src: dict) -> list[str]:
    """The lines start..end of the file at the ref, without their newline."""
    for key in ("repo", "ref", "path", "start", "end"):
        if key not in src:
            raise CodeError(f"from.{key} is missing")
    start, end = src["start"], src["end"]
    if not (isinstance(start, int) and isinstance(end, int) and 1 <= start <= end):
        raise CodeError(f"from.start..end {start}..{end}: need 1 <= start <= end")
    text = _git(src["repo"], "show", f"{src['ref']}:{src['path']}")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if end > len(lines):
        raise CodeError(f"{src['path']} at {src['ref']} has {len(lines)} lines; from.end is {end}")
    return lines[start - 1:end]


def hl_numbers(hl) -> set[int]:
    """`hl` as a set of line numbers: [5], ["12-13"], "5,12-13" or 12."""
    if hl is None:
        return set()
    if isinstance(hl, (int, str)):
        hl = str(hl).split(",") if isinstance(hl, str) else [hl]
    out: set[int] = set()
    for part in hl:
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", str(part))
        if not m:
            raise CodeError(f"from.hl {part!r}: a line number or a range like 12-13")
        a = int(m[1])
        b = int(m[2] or a)
        out.update(range(a, b + 1))
    return out


def https_url(remote: str) -> str:
    """https://github.com/org/repo from an ssh or https remote."""
    r = remote.strip()
    m = re.fullmatch(r"git@([^:]+):(.+?)(?:\.git)?", r) or re.fullmatch(r"ssh://git@([^/:]+)(?::\d+)?/(.+?)(?:\.git)?", r)
    if m:
        return f"https://{m[1]}/{m[2]}"
    m = re.fullmatch(r"https://(?:[^@/]+@)?(.+?)(?:\.git)?/?", r)
    if m:
        return f"https://{m[1]}"
    raise CodeError(f"cannot make an https URL from the remote {remote!r}")


def blob_url(src: dict) -> str:
    remote = _git(src["repo"], "remote", "get-url", "origin")
    rng = f"L{src['start']}" if src["start"] == src["end"] else f"L{src['start']}-L{src['end']}"
    return f"{https_url(remote)}/blob/{quote(src['ref'])}/{quote(src['path'])}#{rng}"


def paint(items: list[dict]) -> list[list[list[list[str]]]]:
    """Shiki tokens for [{lang, text}]: per item, per line, [[text, colour], ...]."""
    if shutil.which("node") is None:
        raise CodeError("node is not installed: the Shiki step needs it")
    p = subprocess.run(["node", str(HIGHLIGHT)], input=json.dumps(items), capture_output=True, text=True)
    if p.returncode == 3:
        raise CodeError(p.stderr.strip() or "shiki is not installed: run npm ci in tools/shiki")
    if p.returncode != 0:
        raise CodeError(f"depth_highlight.mjs failed: {p.stderr.strip()}")
    return json.loads(p.stdout)


def baked_text(lines: list) -> list[str]:
    """The plain text of baked token lines, one string per line."""
    out = []
    for ln in lines:
        toks = ln.get("t") if isinstance(ln, dict) else ln
        out.append("".join(t[0] for t in toks) if isinstance(toks, list) else "")
    return out


def fill(manifest: dict, force: bool = False) -> list[str]:
    """Fill the blocks in place; returns one report line per block touched."""
    todo = [(at, b) for at, b in blocks(manifest) if isinstance(b.get("from"), dict) and (force or not b.get("lines"))]
    if not todo:
        return []
    texts, wants = [], []
    for at, b in todo:
        try:
            lines = file_lines(b["from"])
            wants.append(hl_numbers(b["from"].get("hl")))
        except CodeError as e:
            raise CodeError(f"{at}: {e}") from None
        texts.append({"lang": b.get("lang") or "text", "text": "\n".join(lines)})
    painted = paint(texts)
    report = []
    for (at, b), toks, want, item in zip(todo, painted, wants, texts):
        src = b["from"]
        n = len(item["text"].split("\n"))
        if len(toks) != n:
            raise CodeError(f"{at}: the highlighter returned {len(toks)} lines for {n}")
        out = []
        for k, tl in enumerate(toks):
            tl = tl or [["", ""]]
            out.append({"t": tl, "hl": True} if src["start"] + k in want else tl)
        b["lines"] = out
        b["start"] = src["start"]
        if not b.get("href"):
            b["href"] = blob_url(src)
        wide = sum(1 for s in item["text"].split("\n") if len(s) > WIDE)
        report.append(f"{at}: {n} lines from {src['path']}@{src['ref']}:{src['start']}-{src['end']}"
                      + (f", {len(want)} highlighted" if want else "") + (f", {wide} over {WIDE} chars" if wide else ""))
    return report


def verify(manifest: dict) -> list[str]:
    """Problems found; an empty list means every `from` block is exactly the file's lines."""
    problems, seen = [], 0
    for at, b in blocks(manifest):
        src = b.get("from")
        if not isinstance(src, dict):
            continue
        seen += 1
        try:
            want = file_lines(src)
        except CodeError as e:
            problems.append(f"{at}: {e}")
            continue
        got = baked_text(b.get("lines") or [])
        if not got:
            problems.append(f"{at}: no baked lines (run fill)")
        elif len(got) != len(want):
            problems.append(f"{at}: {len(got)} baked lines but the file has {len(want)} in {src['start']}-{src['end']}")
        else:
            for k, (g, w) in enumerate(zip(got, want)):
                if g != w:
                    problems.append(f"{at}: line {src['start'] + k} differs: baked {g!r}, file {w!r}")
        if b.get("start") != src["start"] and got:
            problems.append(f"{at}: start is {b.get('start')} but from.start is {src['start']}")
        try:
            marked = {src["start"] + k for k, ln in enumerate(b.get("lines") or []) if isinstance(ln, dict) and ln.get("hl")}
            if marked != hl_numbers(src.get("hl")) and got:
                problems.append(f"{at}: highlighted lines {sorted(marked)} differ from from.hl {sorted(hl_numbers(src.get('hl')))}")
        except CodeError as e:
            problems.append(f"{at}: {e}")
    if seen == 0:
        problems.append("no code block carries `from`: nothing to verify")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fill", help="bake lines into every code block that has `from` and no `lines`")
    f.add_argument("manifest")
    f.add_argument("--force", action="store_true", help="refill blocks that already have lines")
    v = sub.add_parser("verify", help="check every baked block against git")
    v.add_argument("manifest")
    a = ap.parse_args(argv)
    path = Path(a.manifest)
    try:
        m = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        print(f"{path}: {e}", file=sys.stderr)
        return 1
    try:
        if a.cmd == "fill":
            report = fill(m, a.force)
            if report:
                path.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n")
            print("\n".join(report) if report else "nothing to fill")
            return 0
        problems = verify(m)
    except CodeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
