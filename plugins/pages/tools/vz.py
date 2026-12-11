#!/usr/bin/env -S uv run -q --script
# /// script
# dependencies = ["webcompanion>=1.5.3"]
# ///
"""Draw maps and lane sequences from their JSON specs (webcompanion.visuals).

Run:  tools/vz.py svg SPEC.json [--uid ID] [-o OUT.svg]
      tools/vz.py html SPEC.json [SPEC.json ...] [--title T] -o OUT.html
      tools/vz.py fragment SPEC.json [--uid ID] [-o OUT.html]
      tools/vz.py deck SPEC.json [--mode build|route] [--uid ID] [-o OUT.svg]

A spec with "actors" is a sequence, one with "columns" and "boxes" a map. `svg` writes the drawing
alone, `fragment` the player a page embeds next to vz.css and vz-reveal.js, `html` one page that holds
everything, for a file or an artifact. `deck` writes the SVG for a slide of a /slides deck: each click
in present mode adds the next build or route step. Check a drawing with tools/vz_check.py.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from webcompanion.visuals import map_svg, player, sequence_svg  # noqa: E402


def uid_for(path: Path, given: str | None) -> str:
    if given:
        return given
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", path.stem).strip("-") or "vz"
    return (stem if stem[0].isalpha() else "vz-" + stem)[:41]  # the longest id a drawing takes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=["svg", "html", "fragment", "deck"])
    ap.add_argument("--mode", choices=["build", "route"], default="build")
    ap.add_argument("--with-title", action="store_true", help="deck: keep the drawing's own title")
    ap.add_argument("specs", nargs="+")
    ap.add_argument("--uid")
    ap.add_argument("--title", default="Diagrams")
    ap.add_argument("--theme", choices=["light", "dark", "high-contrast", "system"], default="light", help="html: the page's theme; light unless asked, and system follows the reader's dark mode")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    outs = []
    for name in a.specs:
        path = Path(name)
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"{name}: {e}", file=sys.stderr)
            return 1
        uid = uid_for(path, a.uid if len(a.specs) == 1 else None)
        try:
            if a.what == "deck":
                outs.append(player.deck_svg(spec, uid, a.mode, a.with_title))
            elif a.what == "svg":
                outs.append((sequence_svg if "actors" in spec else map_svg).render(spec, uid))
            else:
                outs.append(player.render_any(spec, uid))
        except ValueError as e:
            print(f"{name}: {e}", file=sys.stderr)
            return 1
    text = player.standalone(outs, a.title, "" if a.theme == "system" else a.theme) if a.what == "html" else "\n".join(outs)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
