"""Canvas of nodes (semantic zoom): the manifest check, the build and what reaches the page."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from webcompanion.canvas import canvas

GOOD = {
    "title": "Pipeline", "id": "pipe",
    "nodes": {
        "levels": [0.6, 1.3], "start_narrow": {"w": 1000, "h": 800},
        "variants": [{"id": "today", "label": "Today"}, {"id": "target", "label": "Target"}],
        "frames": [{"id": "d-frame", "x": 0, "y": 0, "w": 1200, "h": 600, "title": "Today", "variant": "today"},
                   {"id": "d-funnel", "x": 700, "y": 100, "w": 200, "h": 400, "shape": "funnel", "narrow": 100, "variant": "today"}],
        "items": [
            {"id": "s0", "x": 40, "y": 100, "w": 300, "h": 300, "title": "Source", "tone": "source", "variant": "today",
             "glance": ["what it is"], "facts": [{"k": "Repository", "v": "acme/x", "href": "https://github.com/acme/x"}],
             "details": [{"k": "Owner", "v": "a team", "href": "#u0"}]},
            {"id": "u0", "x": 360, "y": 100, "w": 300, "h": 300, "title": "Updater", "tone": "event", "badge": "event", "variant": "today",
             "facts": [{"v": "a row with no label"}]},
        ],
        "edges": [{"from": "s0", "to": "u0", "tone": "event"}, {"from": "u0", "to": "d-funnel"}, {"from": "u0", "to": {"x": 5, "y": 5}}],
    },
}


def bad(**change) -> list[str]:
    m = copy.deepcopy(GOOD)
    for path, value in change.items():
        node = m
        keys = path.split("__")
        for k in keys[:-1]:
            node = node[int(k)] if k.isdigit() else node[k]
        last = keys[-1]
        if value is ...:
            del node[int(last) if last.isdigit() else last]
        else:
            node[int(last) if last.isdigit() else last] = value
    return canvas.check(m)


def test_a_manifest_of_nodes_needs_no_groups():
    assert canvas.check(GOOD) == []


def test_a_manifest_with_neither_nodes_nor_groups_is_refused():
    assert any("groups" in e for e in canvas.check({"title": "T"}))


def test_levels_are_two_rising_zoom_factors_up_to_4():
    for levels in ([1.3, 0.6], [0.6], [0, 1], [0.5, 5], "x"):
        assert any("nodes.levels" in e for e in bad(nodes__levels=levels)), levels


def test_start_narrow_is_a_size():
    assert any("start_narrow" in e for e in bad(nodes__start_narrow={"w": 0, "h": 5}))


def test_an_id_is_used_once_across_frames_and_items():
    errs = bad(nodes__items__1__id="d-frame")
    assert any("d-frame is used twice" in e for e in errs)


def test_a_variant_must_be_declared():
    assert any("variant" in e for e in bad(nodes__items__0__variant="never"))


def test_links_are_https_or_a_node():
    for href in ("http://x.example", "javascript:alert(1)", "//x.example", "#nope"):
        errs = bad(nodes__items__0__facts=[{"k": "r", "v": "v", "href": href}])
        assert errs, href
    assert bad(nodes__items__0__facts=[{"k": "r", "v": "v", "href": "#u0"}]) == []


def test_a_row_has_a_text_value():
    assert any("facts[0]" in e for e in bad(nodes__items__0__facts=[{"k": "r"}]))
    assert any("facts[0]" in e for e in bad(nodes__items__0__facts=[{"k": "r", "v": 3}]))


def test_an_edge_names_nodes_that_exist():
    assert any("nope is no node" in e for e in bad(nodes__edges=[{"from": "s0", "to": "nope"}]))
    assert any("nodes.edges[0]" in e for e in bad(nodes__edges=[{"to": "u0"}]))


def test_a_box_has_a_position_and_a_positive_size():
    assert any(".w" in e for e in bad(nodes__items__0__w=0))
    assert any(".x" in e for e in bad(nodes__items__0__x="left"))


def test_tone_and_shape_are_known():
    assert any("tone" in e for e in bad(nodes__items__0__tone="purple"))
    assert any("shape" in e for e in bad(nodes__frames__1__shape="cone"))


def test_build_writes_the_nodes_into_the_page_and_escapes_them(tmp_path: Path):
    m = copy.deepcopy(GOOD)
    m["nodes"]["items"][0]["title"] = "</script><b>x"
    (tmp_path / "canvas.json").write_text(json.dumps(m))
    page = canvas.build(tmp_path / "canvas.json", tmp_path / "out").read_text()
    blob = re.search(r'id="canvas-data">(.*?)</script>', page, re.S).group(1)
    data = json.loads(blob)
    assert data["groups"] == [] and data["nodes"]["items"][0]["title"] == "</script><b>x"
    assert "</script><b>" not in blob
    assert "canvasNodes" in page and ".n-frame" in page, "the node script and styles are part of every page"


def test_the_page_script_order_ends_with_the_nodes():
    assert canvas.CLOSURE[-1] == "canvas-nodes.js"
    assert (canvas.STATIC / "canvas-nodes.css").is_file()


def test_a_canvas_without_nodes_carries_none(tmp_path: Path):
    data = canvas.data_for({"title": "T", "groups": []}, tmp_path, tmp_path)
    assert "nodes" not in data


# ---- the card's parts: picture, state, chips, tiles, tokens, status rows, code panels, ribbons ----
PIXEL = "data:image/png;base64,iVBORw0KGgo="
RICH = {
    "id": "r0", "x": 0, "y": 700, "w": 2200, "h": 640, "title": "Back-end API", "shape": "card", "icon": PIXEL, "tone": "source", "badge": "shop",
    "state": {"tone": "warn", "label": "Blocked: token", "short": "Blocked"}, "summary": "one line", "callout": "one sentence", "scale": 1.25, "cols": 2,
    "chips": [{"kind": "repo", "label": "acme/shop", "sub": "master", "href": "https://github.com/acme/shop"},
              {"kind": "pr", "label": "shop#6736", "state": "open", "tone": "warn", "href": "#u0"}],
    "trigger": {"glyph": "push", "label": "push to master", "sub": "…"}, "rebuilds": {"label": "sync shop_api"},
    "figure": {"value": "4 min 40", "unit": "s", "label": "measured"}, "owner": {"label": "@acme/x", "href": "https://github.com/acme"},
    "tokens": [{"name": "GH_ORG_TOKEN_READ", "tone": "ok", "note": "exists", "sub": "reads"}], "status": [{"tone": "bad", "label": "token", "note": "n", "href": "#s0"}],
    "code": [{"title": "x.yml", "lang": "yaml", "href": "https://github.com/acme/x", "start": 3, "kind": "patch", "note": "n",
              "lines": [[["name", "#7ee787"], [": x", "#e6edf3"]], {"t": [["run", "#e6edf3"]], "m": "+", "n": 12, "hl": True}, {"gap": "2 lines"}, []]}],
}


def rich(**change) -> list[str]:
    m = copy.deepcopy(GOOD)
    card = copy.deepcopy(RICH)
    for path, value in change.items():
        node, keys = card, path.split("__")
        for k in keys[:-1]:
            node = node[int(k)] if k.isdigit() else node[k]
        node[int(keys[-1]) if keys[-1].isdigit() else keys[-1]] = value
    m["nodes"]["items"].append(card)
    m["nodes"]["items"].append({"id": "p0", "x": 2400, "y": 700, "w": 580, "h": 110, "shape": "pill", "title": "shop", "tone": "warn", "glyph": "push"})
    m["nodes"]["frames"].append({"id": "h0", "x": 0, "y": 600, "w": 900, "h": 80, "shape": "heading", "title": "10 sources", "subtitle": "s",
                                 "legend": [{"tone": "warn", "label": "Blocked", "note": "what it means"}]})
    m["nodes"]["edges"].append({"from": "r0", "to": "p0", "tone": "warn", "tone_to": "store", "w": [64, 44], "from_y": 900, "to_y": 755, "flow": "slow"})
    return canvas.check(m)


def test_a_card_with_every_part_and_a_ribbon_is_accepted():
    assert rich() == []


def test_an_icon_is_a_data_uri_so_the_page_stays_one_file():
    for icon in ("https://x.example/i.png", "icon:fluent/gear", "data:text/html;base64,AAAA"):
        assert any(".icon" in e for e in rich(icon=icon)), icon


def test_state_chip_and_trigger_values_are_known():
    assert any("state.tone" in e for e in rich(state__tone="purple"))
    assert any("state" in e for e in rich(state={"tone": "ok"}))
    assert any("chips[0].kind" in e for e in rich(chips__0__kind="gitlab"))
    assert any("chips[0].href" in e for e in rich(chips__0__href="http://x.example"))
    assert any("trigger.glyph" in e for e in rich(trigger__glyph="carrier-pigeon"))
    assert any("shape" in e for e in rich(shape="blob"))
    assert any("scale" in e for e in rich(scale=9))


def test_a_chip_or_status_link_to_a_node_must_name_one():
    assert any("#nope names no node" in e for e in rich(status__0__href="#nope"))
    assert any("#nope names no node" in e for e in rich(chips__1__href="#nope"))


def test_code_lines_are_tokens_of_text_and_colour():
    assert any("lines[0]" in e for e in rich(code__0__lines=[[["name", "red"]]]))
    assert any("lines[0]" in e for e in rich(code__0__lines=["name: x"]))
    assert any(".m" in e for e in rich(code__0__lines=[{"t": [["a", "#fff"]], "m": "~"}]))
    assert any("start" in e for e in rich(code__0__start=0))
    assert any("javascript" in e or "href" in e for e in rich(code__0__href="javascript:alert(1)"))


def test_a_ribbon_has_two_widths_and_known_tones():
    m = copy.deepcopy(GOOD)
    for edge, word in (({"w": [64]}, ".w"), ({"w": [64, 0]}, ".w"), ({"tone_to": "purple"}, "tone_to"), ({"flow": "fast"}, "flow"), ({"to_y": "mid"}, "to_y")):
        m["nodes"]["edges"] = [dict({"from": "s0", "to": "u0"}, **edge)]
        assert any(word in e for e in canvas.check(m)), edge


def test_a_frame_may_be_a_heading_with_a_legend():
    m = copy.deepcopy(GOOD)
    m["nodes"]["frames"].append({"id": "h", "x": 0, "y": 0, "w": 10, "h": 10, "shape": "heading", "legend": [{"tone": "warn"}]})
    assert any("legend[0]" in e for e in canvas.check(m))


def test_the_page_draws_faces_glyphs_and_code_from_the_data_alone(tmp_path: Path):
    """The page's script builds every card from its JSON; the build writes no markup of its own."""
    m = copy.deepcopy(GOOD)
    m["nodes"]["items"].append(copy.deepcopy(RICH))
    (tmp_path / "canvas.json").write_text(json.dumps(m))
    page = canvas.build(tmp_path / "canvas.json", tmp_path / "out").read_text()
    data = json.loads(re.search(r'id="canvas-data">(.*?)</script>', page, re.S).group(1))
    assert data["nodes"]["items"][-1]["code"][0]["lines"][1]["m"] == "+"
    for part in ("n-f0", "n-f1", "n-f2", "n-chip", "n-token", "n-status", "n-code", "n-ribbon", "n-flow", "prefers-reduced-motion"):
        assert part in page, part
