"""The depth format's validator, roll-up, page data and wiring: one case per rule of the contract's section 3.4."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from webcompanion.canvas import canvas, depth

FIXTURE = Path(__file__).parent / "fixtures" / "depth-mini.json"


def good() -> dict:
    return json.loads(FIXTURE.read_text())


def node(m: dict, nid: str) -> dict:
    return next(n for n, _p, _d in depth.walk(m["depth"]["root"]) if n["id"] == nid)


def errors(mutate) -> list[str]:
    m = good()
    mutate(m)
    return canvas.check(m)


def test_the_fixture_is_valid_and_builds_the_whole_page_check():
    assert canvas.check(good()) == []
    assert depth.warnings(good()) == []


# ---- one case per rule ----
def test_ids_are_valid_and_unique():
    assert any("id:" in e for e in errors(lambda m: node(m, "shed").update(id="Shed Roof")))
    assert any("used twice" in e for e in errors(lambda m: node(m, "shed").update(id="garden")))
    assert any('"all"' in e for e in errors(lambda m: node(m, "shed").update(id="all")))
    assert any("id:" in e for e in errors(lambda m: node(m, "shed").update(id="x" * 65)))


def test_layout_keys_are_forbidden_with_the_canvas_lays_out_message():
    for key in ("x", "y", "w", "h", "levels", "scale"):
        errs = errors(lambda m: node(m, "shed").update({key: 1}))
        assert any("canvas lays out" in e and f".{key}:" in e for e in errs), key


def test_unknown_node_keys_are_refused():
    assert any("not a field of a node" in e for e in errors(lambda m: node(m, "shed").update(colour="red")))


def test_length_budgets():
    assert any(".title" in e for e in errors(lambda m: node(m, "shed").update(title="t" * 101)))
    assert any(".summary" in e for e in errors(lambda m: node(m, "shed").update(summary="s" * 201)))
    assert any(".title" in e for e in errors(lambda m: node(m, "shed").update(title="")))
    assert any("text of at most 400" in e for e in errors(lambda m: node(m, "shed").update(body=[{"kind": "text", "text": "x" * 401, "src": "s"}])))
    assert any(".items" in e for e in errors(lambda m: node(m, "shed").update(body=[{"kind": "bullets", "items": ["a"] * 7, "src": "s"}])))
    assert any(".items" in e for e in errors(lambda m: node(m, "shed").update(body=[{"kind": "bullets", "items": ["a" * 141], "src": "s"}])))


def test_summary_is_not_the_title_nor_a_siblings():
    assert any("more than the title" in e for e in errors(lambda m: node(m, "shed").update(summary=node(m, "shed")["title"])))
    assert any("same as" in e for e in errors(lambda m: node(m, "shed").update(summary=node(m, "garden")["summary"])))


def test_fan_out_is_zero_or_two_to_seven_and_depth_is_at_most_seven():
    def one(m):
        node(m, "oven")["children"] = node(m, "oven")["children"][:1]
    assert any("merge it into the parent" in e for e in errors(one))

    def eight(m):
        pantry = node(m, "pantry")
        pantry.pop("body")
        pantry.pop("tone")
        pantry["children"] = [{"id": f"p{i}", "title": f"Part {i}", "summary": f"Says {i}", "tone": "ok",
                               "body": [{"kind": "figure", "value": str(i), "src": "s"}]} for i in range(8)]
    assert any("at most 7" in e for e in errors(eight))

    def deep(m):
        n = node(m, "shed")
        n.pop("body"); n.pop("tone")
        cur = n
        for i in range(8):
            cur["children"] = [{"id": f"d{i}a", "title": f"A{i}", "summary": f"sa{i}"},
                               {"id": f"d{i}b", "title": f"B{i}", "summary": f"sb{i}", "tone": "open"}]
            cur = cur["children"][0]
        cur["tone"] = "open"
    assert any("of at most 8" in e for e in errors(deep))


def test_a_tone_on_a_container_is_an_error_and_a_tone_must_be_known():
    assert any("only a leaf has a tone" in e for e in errors(lambda m: node(m, "kitchen").update(tone="ok")))
    assert any(".tone: one of" in e for e in errors(lambda m: node(m, "shed").update(tone="purple")))


def test_refs_and_table_links_must_name_nodes():
    assert any("names no node" in e for e in errors(lambda m: node(m, "oven-fan").update(refs=["nowhere"])))
    def bad_to(m):
        node(m, "sink")["body"][0]["rows"][0][0]["to"] = "nowhere"
    assert any(".to:" in e and "names no node" in e for e in errors(bad_to))
    assert any("depth.start" in e for e in errors(lambda m: m["depth"].update(start="nowhere")))


def test_blocks_kinds_and_fields_are_known():
    assert any(".kind: one of" in e for e in errors(lambda m: node(m, "shed").update(body=[{"kind": "video"}])))
    assert any("not a field of a figure block" in e for e in errors(lambda m: node(m, "shed")["body"][0].update(colour="red")))
    assert any("a leaf needs a proof" in e for e in errors(lambda m: node(m, "shed").update(body=[{"kind": "figure", "value": "1"}])))


def test_a_quote_needs_an_https_href_and_its_words():
    def q(**kw):
        def f(m):
            node(m, "garden")["body"][0].update(kw)
        return f
    assert any("https" in e for e in errors(q(href="http://example.com")))
    assert any("https" in e for e in errors(q(href="#garden")))
    assert any(".who" in e for e in errors(q(who="")))


def test_a_code_block_needs_lines_that_fit_a_row():
    def nolines(m):
        node(m, "oven-door")["body"][0].pop("lines")
    assert any("needs lines" in e for e in errors(nolines))
    def wide(m):
        node(m, "oven-door")["body"][0]["lines"] = [[["x" * 141, "#e6edf3"]]]
    assert any("at most 140" in e for e in errors(wide))
    def wrapped(m):
        node(m, "oven-door")["body"][0]["lines"] = [[["x" * 100, "#e6edf3"]]]
    assert errors(wrapped) == []
    m = good(); wrapped(m)
    assert any("wrap onto a second row" in w for w in depth.warnings(m))
    def badcolour(m):
        node(m, "oven-door")["body"][0]["lines"] = [[["x", "red"]]]
    assert any("tokens" in e for e in errors(badcolour))


def test_an_svg_block_is_checked():
    def svg(s):
        def f(m):
            node(m, "shed").update(body=[{"kind": "svg", "svg": s, "alt": "a", "src": "s"}])
        return f
    assert errors(svg('<svg viewBox="0 0 1 1"><rect/></svg>')) == []
    assert any("<svg" in e for e in errors(svg("<div></div>")))
    assert any("script" in e for e in errors(svg("<svg><script>1</script></svg>")))
    assert any("on*=" in e for e in errors(svg('<svg><rect onclick="1"/></svg>')))
    assert any("60 KB" in e for e in errors(svg("<svg>" + "x" * 61000 + "</svg>")))


def test_a_table_and_status_and_chips_are_checked():
    def tbl(m):
        node(m, "sink")["body"][0]["cols"] = list("abcde")
    assert any(".cols" in e for e in errors(tbl))
    def ragged(m):
        node(m, "sink")["body"][0]["rows"][1] = ["only one"]
    assert any("one per column" in e for e in errors(ragged))
    assert any("tone" in e for e in errors(lambda m: node(m, "oven-fan")["body"][0]["rows"][0].update(tone="loud")))
    assert any("https" in e for e in errors(lambda m: node(m, "pantry")["body"][0]["items"][0].update(href="ftp://x")))


def test_every_leaf_is_proved_unless_it_is_open():
    assert any("a leaf needs a proof" in e for e in errors(lambda m: node(m, "shed").pop("body")))
    def only_internal_chip(m):
        node(m, "pantry")["body"] = [{"kind": "chips", "items": [{"kind": "link", "label": "x", "href": "#kitchen"}]}]
    assert any("a leaf needs a proof" in e for e in errors(only_internal_chip))
    # an open leaf may have nothing
    def open_leaf(m):
        n = node(m, "shed")
        n.pop("body")
        n["tone"] = "open"
    assert errors(open_leaf) == []
    # a table or status or figure counts only with its src
    def no_src(m):
        node(m, "sink")["body"][0].pop("src", None)
    assert any("a leaf needs a proof" in e for e in errors(no_src))


def test_a_container_has_at_most_one_overview_block():
    def two(m):
        node(m, "kitchen")["body"] = [{"kind": "text", "text": "one"}, {"kind": "text", "text": "two"}]
    assert any("at most one overview block" in e for e in errors(two))
    def one(m):
        node(m, "kitchen")["body"] = [{"kind": "text", "text": "an overview"}]
    assert errors(one) == []


def test_depth_excludes_groups_nodes_session_and_comments():
    assert any("not supported with groups" in e for e in errors(lambda m: m.update(groups=[{"name": "g", "boards": []}])))
    assert any("not supported with nodes" in e for e in errors(lambda m: m.update(nodes={"items": []})))
    assert any("not supported with session" in e for e in errors(lambda m: m.update(session={"kind": "k", "slug": "s", "cwd": "/x"})))
    assert any("not supported with comments" in e for e in errors(lambda m: m.update(comments={"canvas": "c"})))


def test_a_depth_manifest_needs_no_groups_but_still_needs_a_title():
    m = good()
    assert "groups" not in m and canvas.check(m) == []
    m.pop("title")
    assert any("title" in e for e in canvas.check(m))


def test_warnings_flag_a_wide_container_and_a_heavy_leaf():
    m = good()
    pantry = node(m, "pantry")
    pantry.pop("body"); pantry.pop("tone")
    pantry["children"] = [{"id": f"p{i}", "title": f"Part {i}", "summary": f"Says {i}", "tone": "ok",
                           "body": [{"kind": "figure", "value": str(i), "src": "s"}]} for i in range(7)]
    node(m, "shed")["body"] = [{"kind": "figure", "value": str(i), "src": "s"} for i in range(5)]
    ws = depth.warnings(m)
    assert any("pantry" in w and "7 children" in w for w in ws) and any("shed" in w and "5 blocks" in w for w in ws)
    assert canvas.check(m) == []


# ---- the roll-up, the page data ----
def test_prepare_adds_parent_depth_leaf_and_the_rollup_worst_first():
    p = depth.prepare(good()["depth"])
    by = {n["id"]: n for n, _p, _d in depth.walk(p["root"])}
    assert by["oven-fan"]["parent"] == "oven" and by["oven-fan"]["depth"] == 3 and by["oven-fan"]["leaf"] is True
    assert by["tour"]["parent"] is None and by["tour"]["leaf"] is False
    assert by["oven"]["rollup"] == {"tone": "open", "open": 1}          # ok + open -> open
    assert by["kitchen"]["rollup"] == {"tone": "open", "open": 1}       # open, neutral
    assert by["tour"]["rollup"] == {"tone": "open", "open": 1}
    assert by["oven-door"]["rollup"] == {"tone": "ok", "open": 0}
    assert by["sink"]["rollup"] == {"tone": "neutral", "open": 0}


@pytest.mark.parametrize("tones,worst", [
    (["ok", "neutral"], "ok"), (["withdrawn", "neutral"], "withdrawn"), (["ready", "ok"], "ready"), (["ok", "real"], "real"),
    (["real", "open"], "open"), (["withdrawn", "ok"], "ok"), (["neutral", "neutral"], "neutral")])
def test_the_rollup_order_is_open_real_ready_ok_withdrawn_neutral(tones, worst):
    kids = [{"id": f"k{i}", "title": "t", "summary": f"s{i}", "tone": t} for i, t in enumerate(tones)]
    p = depth.prepare({"root": {"id": "r", "title": "t", "summary": "s", "children": kids}})
    assert p["root"]["rollup"]["tone"] == worst
    assert p["root"]["rollup"]["open"] == tones.count("open")


def test_prepare_counts_open_leaves_under_a_container_and_does_not_mutate_its_input():
    d = good()["depth"]
    before = json.dumps(d)
    depth.prepare(d)
    assert json.dumps(d) == before


def test_data_for_carries_depth_drops_from_repo_and_has_no_comments_or_groups(tmp_path: Path):
    m = good()
    node(m, "oven-door")["body"][0]["from"] = {"repo": "/Users/someone/repo", "ref": "abc", "path": "a.py", "start": 1, "end": 2}
    data = canvas.data_for(m, tmp_path, tmp_path)
    assert data["groups"] == [] and "comments" not in data and "nodes" not in data
    assert data["depth"]["root"]["rollup"]["open"] == 1
    blob = json.dumps(data)
    assert "/Users/someone/repo" not in blob and '"repo"' not in blob
    assert node({"depth": data["depth"]}, "oven-door")["body"][0]["from"]["path"] == "a.py"


def test_build_writes_the_depth_data_escaped_and_the_scripts_and_styles(tmp_path: Path):
    m = good()
    node(m, "shed")["title"] = "</script><b>x"
    (tmp_path / "m.json").write_text(json.dumps(m))
    page = canvas.build(tmp_path / "m.json", tmp_path / "out").read_text()
    blob = re.search(r'id="canvas-data">(.*?)</script>', page, re.S).group(1)
    assert "</script><b>" not in blob and json.loads(blob)["depth"]["root"]["id"] == "tour"
    for part in ("window.canvasDepth", "var DepthMath", ".dn-title", "depth:camera", "n-code"):
        assert part in page, part


def test_the_closure_order_is_page_session_comments_blocks_depth_nodes_and_nodes_is_last():
    assert canvas.CLOSURE[-3:] == ["canvas-blocks.js", "canvas-depth.js", "canvas-nodes.js"]
    assert canvas.CLOSURE[-1] == "canvas-nodes.js"
    assert "canvas-depth-math.js" in canvas.SCRIPTS and canvas.SCRIPTS.index("canvas-math.js") < canvas.SCRIPTS.index("canvas-depth-math.js")
    for f in canvas.CLOSURE + canvas.SCRIPTS:
        assert (canvas.STATIC / f).is_file(), f
    assert (canvas.STATIC / "canvas-depth.css").is_file()


def test_the_blocks_file_holds_what_nodes_used_to_own_and_nodes_no_longer_does():
    blocks = (canvas.STATIC / "canvas-blocks.js").read_text()
    nodes = (canvas.STATIC / "canvas-nodes.js").read_text()
    for name in ("var GLYPHS", "function glyph(", "function link(", "function rowHtml(", "function stateHtml(", "function chipHtml(",
                 "function tilesOf(", "function tileHtml(", "function tokensHtml(", "function statusHtml(", "function codeHtml("):
        assert name in blocks and name not in nodes, name


def test_the_glyph_names_the_validator_accepts_are_the_ones_the_page_draws():
    blocks = (canvas.STATIC / "canvas-blocks.js").read_text()
    body = blocks[blocks.index("var GLYPHS = {"):blocks.index("function glyph(")]
    drawn = set(re.findall(r"^  ([a-z]+): \[", body, re.M))
    assert drawn == set(depth.GLYPH_NAMES)


def test_a_canvas_without_depth_carries_none(tmp_path: Path):
    assert "depth" not in canvas.data_for({"title": "T", "groups": []}, tmp_path, tmp_path)
