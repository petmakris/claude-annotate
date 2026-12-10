"""The scene renderer's source, read as text: what a browser run proves lives in tools/depth_check.py (outside the suite)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from webcompanion.canvas import canvas, depth

JS = (canvas.STATIC / "canvas-depth-scene.js").read_text()
CSS = (canvas.STATIC / "canvas-depth-scene.css").read_text()
DEPTH_JS = (canvas.STATIC / "canvas-depth.js").read_text()
FIX = json.loads((Path(__file__).parent / "fixtures" / "scene-mini.json").read_text())


def test_the_scene_script_runs_before_the_depth_script_and_nodes_stay_last():
    c = canvas.CLOSURE
    assert c.index("canvas-depth-scene.js") < c.index("canvas-depth.js") and c[-1] == "canvas-nodes.js"
    assert "canvas-depth-scene.css" in re.search(r"for f in \(([^)]*)\)", Path(canvas.__file__).read_text()[Path(canvas.__file__).read_text().index("def template"):]).group(1)


def test_a_built_page_carries_the_scene_script_style_and_baked_geometry(tmp_path):
    (tmp_path / "m.json").write_text(json.dumps(FIX))
    page = canvas.build(tmp_path / "m.json", tmp_path / "out").read_text()
    for part in ("var SCENE = (function", ".v2-card", ".sc-ribbon", '"format":2', '"lay":{"x"'):
        assert part in page, part
    blob = json.loads(re.search(r'id="canvas-data">(.*?)</script>', page, re.S).group(1))
    assert blob["depth"]["root"]["scene"]["lay"]["links"]


def test_no_localhost_no_select_and_nothing_starts_by_itself():
    for src in (JS, CSS):
        assert "localhost" not in src and "<select" not in src
    assert "setInterval" not in JS and "fetch(" not in JS and "autofocus" not in JS


def test_colours_are_the_page_tokens_never_new_hex_values():
    hexes = re.findall(r"#[0-9a-fA-F]{3,8}\b", CSS)
    assert set(hexes) <= {"#0f1d30", "#fff"}, set(hexes)       # only the shadow's own ink
    for var in ("--st", "--st-bg", "--panel", "--edge", "--text", "--n-muted", "--accent", "--ok", "--warn", "--bad", "--idle", "--group"):
        assert f"var({var}" in CSS, var


def test_dots_stop_while_the_view_moves_and_under_reduced_motion():
    assert ".depth.moving .sc-dots" in CSS and "animation-play-state: paused" in CSS
    assert "prefers-reduced-motion" in CSS and "dn.v2.anim .sc-dots" in CSS
    assert "stroke-dasharray" in CSS and "--dur" in JS


def test_text_is_sans_and_code_is_mono_and_no_serif():
    assert "serif" not in re.sub(r"sans-serif", "", CSS)
    assert "var(--n-mono)" in CSS


def test_a_part_is_drawn_by_its_face_and_a_container_shows_a_peek():
    for face in ("dot", "token", "label", "opening", "scene"):
        assert f'data-face="{face}"' in CSS, face
    assert "peekgrid" in JS and "peek" in JS and "alias" in JS
    assert "data-face" in JS and "--open" in JS


def test_the_depth_script_branches_for_format_two_and_keeps_the_protocol():
    assert "if (lay.v2)" in DEPTH_JS and "SCENE.make(n)" in DEPTH_JS and "SCENE.apply(e, it)" in DEPTH_JS
    assert "n.node.opens" in DEPTH_JS            # an alias takes you to its owner
    for t in ("depth:ready", "depth:arrived", "depth:missing", "depth:user", "depth:camera"):
        assert f"'{t}'" in DEPTH_JS


def test_the_breadcrumb_shows_icon_and_name():
    assert "crumb-ico" in DEPTH_JS and ".crumb-ico" in CSS


def test_stage_and_talk_read_a_format_two_manifest(tmp_path):
    root = FIX["depth"]["root"]
    rows = depth.outline_index(root)
    assert rows[0]["id"] == "roastery" and rows[0]["parent"] is None and rows[0]["title"] == "The roastery"
    assert len({r["id"] for r in rows}) == len(rows) and all(r["summary"] for r in rows)
