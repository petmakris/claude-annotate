"""scene_layout.py: the baked geometry of every scene kind. Pure Python, invented fixture, no browser."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from webcompanion.canvas import depth, scene_layout as SL

FIXTURE = Path(__file__).parent / "fixtures" / "scene-mini.json"


def doc() -> dict:
    return json.loads(FIXTURE.read_text())["depth"]


def walk(n):
    yield n
    for c in n.get("children") or []:
        yield from walk(c)


def containers(d):
    return [n for n in walk(d["root"]) if n.get("scene")]


def by_kind(d, kind):
    return next(n for n in containers(d) if n["scene"]["kind"] == kind)


def test_every_scene_of_the_fixture_lays_out_with_no_problem():
    d = doc()
    for n in containers(d):
        res = SL.layout(n)
        assert res["problems"] == [], (n["id"], res["problems"])


@pytest.mark.parametrize("kind", SL.KINDS)
def test_parts_are_inside_the_margin_and_never_overlap(kind):
    n = by_kind(doc(), kind)
    boxes = SL.layout(n)["boxes"]
    assert boxes
    items = list(boxes.items())
    for cid, b in items:
        assert SL.MARGIN <= b["x"] and b["x"] + b["w"] <= SL.SCENE_W - SL.MARGIN, cid
        assert b["y"] >= SL.HEAD_Y and b["y"] + b["h"] <= SL.SCENE_H - 40, cid
    for i, (a, pa) in enumerate(items):
        for b, pb in items[i + 1:]:
            overlap = pa["x"] < pb["x"] + pb["w"] and pb["x"] < pa["x"] + pa["w"] and pa["y"] < pb["y"] + pb["h"] and pb["y"] < pa["y"] + pa["h"]
            assert not overlap, (a, b)


def test_flow_columns_keep_a_gutter_of_at_least_64_and_cards_fit_the_column():
    n = by_kind(doc(), "flow")
    boxes = SL.layout(n)["boxes"]
    cols = sorted({round(b["x"]) for k, b in boxes.items() if b["shape"] == "card"})
    w = max(b["w"] for b in boxes.values() if b["shape"] == "card")
    assert w <= 320 and w % 2 == 0
    for a, b in zip(cols, cols[1:]):
        assert b - (a + w) >= SL.GUTTER


def test_flow_has_headers_with_counts_computed_from_the_parts():
    n = by_kind(doc(), "flow")
    heads = SL.layout(n)["lay"]["heads"]
    assert [h["text"] for h in heads] == ["sources", "importers", "roaster", "packers", "carriers"]
    assert all(h["count"] == 1 and h["y"] == SL.HEAD_Y for h in heads)
    n["scene"]["cols"][0]["count"] = "none"
    assert SL.layout(n)["lay"]["heads"][0]["count"] is None
    n["scene"]["cols"][0]["count"] = "sum"
    n["children"][0]["count"] = 10
    assert SL.layout(n)["lay"]["heads"][0]["count"] == 10


def test_ribbons_that_share_a_target_form_a_trunk_of_at_most_48():
    d = doc()
    n = by_kind(d, "hub")
    n["scene"]["links"] += [{"from": "gas", "to": "roast-drum", "kind": "ribbon", "weight": 6}, {"from": "green-beans", "to": "roast-drum", "kind": "ribbon", "weight": 6}]
    res = SL.layout(n)
    into = [l for l in res["lay"]["links"] if l["to"] == "roast-drum" and l["kind"] == "ribbon"]
    assert len(into) == 3
    total = sum(l["w1"] for l in into)
    assert total <= SL.MAX_TRUNK + 1e-6
    assert all(l["w0"] <= SL.MAX_TRUNK for l in res["lay"]["links"])


def test_a_ribbon_is_a_closed_polygon_a_call_a_line_with_an_arrow():
    res = SL.layout(by_kind(doc(), "flow"))
    rib = next(l for l in res["lay"]["links"] if l["kind"] == "ribbon")
    assert rib["d"].startswith("M") and rib["d"].endswith("Z") and rib["c"].startswith("M") and not rib["c"].endswith("Z")
    call = next(l for l in res["lay"]["links"] if l["kind"] == "call")
    assert "arrow" in call and call["w0"] == 2.0
    trig = next(l for l in res["lay"]["links"] if l["kind"] == "trigger")
    assert trig["bead"]["glyph"] == "bolt"
    rail = next(l for l in res["lay"]["links"] if l["kind"] == "rail")
    assert rail["to"] == "rail"


def nums(path):
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", path)]


def test_the_bead_lies_on_the_curve():
    res = SL.layout(by_kind(doc(), "flow"))
    for l in res["lay"]["links"]:
        if not l["bead"] or l["kind"] == "rail":
            continue
        v = nums(l["c"])
        pts = list(zip(v[0::2], v[1::2]))
        bx, by = l["bead"]["x"], l["bead"]["y"]

        def to_segment(a, b):
            (ax, ay), (cx, cy) = a, b
            q = (cx - ax) ** 2 + (cy - ay) ** 2
            t = max(0.0, min(1.0, ((bx - ax) * (cx - ax) + (by - ay) * (cy - ay)) / q)) if q else 0.0
            return math.hypot(bx - ax - t * (cx - ax), by - ay - t * (cy - ay))

        d = min(to_segment(a, b) for a, b in zip(pts, pts[1:]))   # a straight run is written as its two ends
        assert d < 6, (l["from"], l["to"], d)


def test_dots_run_at_two_speeds_and_stand_still_when_blocked():
    n = by_kind(doc(), "lanes")
    res = SL.layout(n)
    durs = {l["from"]: l["dur"] for l in res["lay"]["links"]}
    assert durs["scoop"] == 2.4 and durs["labeller"] == 0   # ok runs, warn stands
    n2 = by_kind(doc(), "flow")
    imp = next(c for c in n2["children"] if c["id"] == "import")
    imp["state"] = "ready"
    assert next(l for l in SL.layout(n2)["lay"]["links"] if l["from"] == "import")["dur"] == 5.6


def test_barycentre_sweep_lowers_crossings_on_a_crafted_three_column_graph():
    icon = "bean"
    def part(i, col):
        return {"id": i, "name": i, "icon": icon, "slot": {"col": col}, "plate": {"blocks": []}}
    # authored in the worst order: a1-b2-c1, a2-b1-c2 as parallel pairs that cross
    node = {"id": "x", "name": "x", "scene": {"kind": "flow", "cols": [{"id": "a", "title": "a"}, {"id": "b", "title": "b"}, {"id": "c", "title": "c"}],
            "links": [{"from": "a1", "to": "b1"}, {"from": "a2", "to": "b2"}, {"from": "a3", "to": "b3"}, {"from": "b1", "to": "c1"}, {"from": "b2", "to": "c2"}, {"from": "b3", "to": "c3"}]},
            "children": [part("a1", "a"), part("a2", "a"), part("a3", "a"), part("b3", "b"), part("b1", "b"), part("b2", "b"), part("c2", "c"), part("c3", "c"), part("c1", "c")]}
    res = SL.layout(node)
    before, after = res["crossings"]
    assert before > 0 and after < before
    assert after == 0


def test_hub_hero_is_centred_and_sides_follow_the_groups():
    n = by_kind(doc(), "hub")
    boxes = SL.layout(n)["boxes"]
    hero = boxes["roast-drum"]
    assert (hero["x"], hero["w"]) == (640, 320) and abs(hero["y"] + hero["h"] / 2 - (SL.CONTENT_Y + SL.CONTENT_H / 2)) < 1
    assert boxes["gas"]["x"] + boxes["gas"]["w"] < hero["x"] < boxes["chaff"]["x"] - hero["w"] / 2


def test_loop_parts_sit_on_the_ellipse_clockwise_from_ten_oclock():
    n = by_kind(doc(), "loop")
    res = SL.layout(n)
    parts = sorted(n["children"], key=lambda c: c["slot"]["order"])
    first = res["boxes"][parts[0]["id"]]
    cx, cy = first["x"] + first["w"] / 2, first["y"] + first["h"] / 2
    assert cx < 800 and cy < 570                      # 10 o'clock
    angles = [math.atan2((b["y"] + b["h"] / 2 - 570) / 290, (b["x"] + b["w"] / 2 - 800) / 520) for b in (res["boxes"][c["id"]] for c in parts)]
    unwrapped = [(a - angles[0]) % (2 * math.pi) for a in angles]
    assert unwrapped == sorted(unwrapped)             # clockwise on screen (y down)
    assert res["lay"]["track"]["rx"] == 520 and res["lay"]["track"]["ry"] == 290
    closing = next(l for l in res["lay"]["links"] if l["from"] == parts[-1]["id"] and l["to"] == parts[0]["id"])
    assert closing["kind"] == "trigger"


def test_lanes_stack_and_timeline_have_their_furniture():
    d = doc()
    lanes = SL.layout(by_kind(d, "lanes"))["lay"]
    assert len(lanes["lanes"]) == 3 and len(lanes["heads"]) == 4
    stack = SL.layout(by_kind(d, "stack"))["lay"]
    assert [b["id"] for b in stack["bands"]] == ["sell", "stock", "ground"] and all(150 <= b["h"] <= 240 for b in stack["bands"])
    tl = SL.layout(by_kind(d, "timeline"))
    assert tl["lay"]["axis"]["y"] == 560 and [t["text"] for t in tl["lay"]["ticks"]] == ["05:00", "09:00", "12:00", "16:00"]
    ys = [tl["boxes"][c]["y"] for c in ("t5", "t9", "t12", "t16")]
    assert ys[0] < 560 < ys[1] and ys[2] < 560 < ys[3]    # alternate above and below


def test_field_clusters_tiles_and_a_line_from_each_cluster_to_the_rail():
    res = SL.layout(by_kind(doc(), "field"))
    lay = res["lay"]
    assert [c["id"] for c in lay["clusters"]] == ["online", "stall"] and lay["rail"]["title"] == "all stand on"
    assert len([l for l in lay["links"] if l["kind"] == "rail"]) == 2
    w = {k: b["w"] for k, b in res["boxes"].items() if k.startswith("sale")}
    assert w["sale-2"] > w["sale-3"]                     # weight sets the size


def test_the_rail_holds_its_members_as_medallions():
    res = SL.layout(by_kind(doc(), "flow"))
    for cid in ("lab", "ledger"):
        b = res["boxes"][cid]
        assert b["shape"] == "medallion" and b["y"] >= SL.RAIL_Y and b["y"] + b["h"] <= SL.RAIL_Y + SL.RAIL_H


def test_legend_rows_are_the_states_and_line_kinds_in_use():
    lg = SL.layout(by_kind(doc(), "flow"))["lay"]["legend"]
    keys = [(r["type"], r["key"]) for r in lg["rows"]]
    assert ("state", "ok") in keys and ("line", "ribbon") in keys and ("line", "trigger") in keys and ("line", "rail") in keys
    assert len(lg["rows"]) <= 7 and lg["read"]
    assert "legend" not in SL.layout(by_kind(doc(), "hub"))["lay"]


def test_ports_are_derived_down_a_two_level_via_chain():
    d = depth.prepare(doc())
    byid = {n["id"]: n for n in walk(d["root"])}
    ports = byid["roaster"]["scene"]["lay"]["ports"]
    assert [(p["side"], p["part"], p["other"]["id"]) for p in ports] == [("left", "roast-drum", "lab")]
    assert ports[0]["y"] == byid["roast-drum"]["lay"]["y"] + byid["roast-drum"]["lay"]["h"] / 2
    assert byid["roast-drum"]["scene"]["lay"]["ports"] == []          # the via ends at roast-drum itself


def test_ports_beyond_six_per_edge_merge_into_one_more_port():
    ports = [{"link": i, "side": "left", "y": 100.0 + i, "part": "p", "px": 80.0, "other": {"id": "o", "name": "o", "icon": None}} for i in range(9)]
    node = {"id": "n", "scene": {"lay": {"ports": ports}}}
    SL.merge_ports(node)
    out = node["scene"]["lay"]["ports"]
    assert len(out) == 6 and out[-1]["more"] == 4


def test_same_input_gives_byte_identical_output():
    a = json.dumps(depth.prepare(doc()), sort_keys=True)
    b = json.dumps(depth.prepare(doc()), sort_keys=True)
    assert a == b and len(a) > 20000


def test_rollup_is_the_worst_state_below_and_counts_the_leaves_in_it():
    d = depth.prepare(doc())
    r = next(n for n in walk(d["root"]) if n["id"] == "ledger")
    assert r["rollup"] == {"state": "warn", "n": 1} and next(n for n in walk(d["root"]) if n["id"] == "roastery")["rollup"]["state"] == "warn"
    assert next(n for n in walk(d["root"]) if n["id"] == "lab")["rollup"]["n"] == 0


def test_peek_is_one_entry_per_child_up_to_twelve():
    d = depth.prepare(doc())
    r = next(n for n in walk(d["root"]) if n["id"] == "roaster")
    assert [p["icon"] for p in r["peek"]] == [c["icon"] for c in r["children"]]


def test_a_name_wraps_at_dashes_and_slashes_for_an_identifier():
    assert SL.wrap_count("knowledge-funnel.yml", 10) == 2 and SL.wrap_count("a very long name here", 8) == 4 and SL.wrap_count("short", 10) == 1


# ── A card is as tall as its words; a narrow column stands its cards up; links keep clear of what they do not touch ──

def leaf(i, name, col, **kw):
    return {"id": i, "name": name, "icon": "bean", "slot": {"col": col}, "plate": {"blocks": [{"kind": "ref", "file": "a", "line": 1, "quote": "q"}]}, **kw}


def flow(cols, kids, links, **scene):
    return {"id": "s", "name": "S", "scene": {"kind": "flow", "cols": [{"id": c, "title": c.upper()} for c in cols], "links": links, **scene}, "children": kids}


def test_a_card_grows_with_its_words_and_a_compact_card_carries_no_line():
    one = SL.card_height({"name": "Mill"}, "card", 320)
    full = SL.card_height({"name": "The long-haul bean mill", "pill": "Live", "line": "grinds every bag to order, twice a day, for both shops"}, "card", 320)
    assert one == 88 and full > one + 40
    assert SL.card_height({"name": "Mill", "line": "never shown on a compact card"}, "card-compact", 320) == 76


def test_a_card_in_a_narrow_column_stands_up_and_in_a_sparse_scene_it_is_drawn_large():
    cols = ["a", "b", "c", "d", "e"]
    kids = [leaf(f"p{i}{j}", f"Part {i}{j}", c, line="one short line") for i, c in enumerate(cols) for j in range(3)]
    links = [{"from": f"p{i}0", "to": f"p{i + 1}0"} for i in range(4)] + [{"from": f"p{i}{j}", "to": f"p{i + 1}{j}"} for i in range(4) for j in (1, 2)]
    boxes = SL.layout(flow(cols, kids, links))["boxes"]
    assert all(b["w"] < SL.POSTER_BELOW and b["v"] == "poster" for b in boxes.values())
    sparse = SL.layout(flow(["a", "b", "c"], [leaf("x", "Farm", "a"), leaf("y", "Mill", "b"), leaf("z", "Shop", "c")], [{"from": "x", "to": "y"}, {"from": "y", "to": "z"}]))["boxes"]
    assert all(b["v"] == "poster big" and b["h"] > 150 for b in sparse.values())


def test_a_column_too_full_gives_up_its_lines_before_it_reports_a_problem():
    cols = ["a", "b"]
    kids = [leaf(f"a{i}", f"Source {i}", "a", line="a line of words") for i in range(8)] + [leaf("b0", "Store", "b")]
    res = SL.layout(flow(cols, kids, [{"from": f"a{i}", "to": "b0"} for i in range(8)]))
    assert res["problems"] == [] and all(res["boxes"][f"a{i}"]["shape"] == "card-compact" for i in range(8))


def test_a_link_that_skips_a_column_takes_a_gap_and_never_runs_under_a_part():
    cols = ["a", "b", "c"]
    kids = [leaf("a0", "From", "a")] + [leaf(f"b{i}", f"Mid {i}", "b") for i in range(3)] + [leaf("c0", "To", "c")]
    links = [{"from": "a0", "to": "c0"}] + [{"from": "a0", "to": f"b{i}"} for i in range(3)]
    res = SL.layout(flow(cols, kids, links))
    skip = next(l for l in res["lay"]["links"] if l["to"] == "c0")
    pts = [tuple(map(float, p.split())) for p in skip["c"][1:].split(" L")]
    for i in range(3):
        b = res["boxes"][f"b{i}"]
        assert not any(b["x"] < x < b["x"] + b["w"] and b["y"] < y < b["y"] + b["h"] for x, y in pts), f"b{i}"


def test_a_bead_too_wide_for_its_gap_is_a_problem_and_two_beads_never_lie_on_each_other():
    cols = ["a", "b", "c", "d", "e"]
    kids = [leaf(c + "0", c.upper() + " part", c) for c in cols]
    links = [{"from": cols[i] + "0", "to": cols[i + 1] + "0", "bead": "a label far too long"[:16]} for i in range(4)]
    assert any("bead" in p and "characters" in p for p in SL.layout(flow(cols, kids, links))["problems"])
    two = flow(["a", "b"], [leaf("a0", "From", "a"), leaf("b0", "To", "b")], [{"from": "a0", "to": "b0", "bead": "writes"}, {"from": "a0", "to": "b0", "kind": "call", "bead": "reads"}])
    b1, b2 = [l["bead"] for l in SL.layout(two)["lay"]["links"]]
    assert abs(b1["x"] - b2["x"]) > 40 or abs(b1["y"] - b2["y"]) >= 26


def test_a_field_shrinks_all_its_tiles_together_until_its_clusters_fit():
    tiles = [{"id": f"t{i}", "name": f"Decision {i}", "n": i, "slot": {"group": "a" if i % 3 else "b", "weight": 1}, "plate": {"blocks": [{"kind": "ref", "file": "a", "line": 1, "quote": "q"}]}} for i in range(1, 53)]
    rail = {"id": "r", "name": "Index", "icon": "bean", "plate": {"blocks": [{"kind": "ref", "file": "a", "line": 1, "quote": "q"}]}}
    n = {"id": "f", "name": "F", "scene": {"kind": "field", "groups": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}], "rail": {"title": "R", "members": ["r"]}, "links": []}, "children": tiles + [rail]}
    res = SL.layout(n)
    ks = {b.get("k", 1.0) for cid, b in res["boxes"].items() if cid != "r"}
    assert res["problems"] == [] and len(ks) == 1 and ks.pop() < 1.0
    for cl in res["lay"]["clusters"]:
        assert cl["y"] + cl["h"] <= SL.CONTENT_Y + SL.CONTENT_H_RAIL + 0.5


def test_a_link_meets_a_medallion_on_its_disc_not_on_the_edge_of_its_label():
    kids = [leaf("a0", "From", "a", shape="medallion"), leaf("b0", "A longer name under it", "b", shape="medallion")]
    res = SL.layout(flow(["a", "b"], kids, [{"from": "a0", "to": "b0"}]))
    l = res["lay"]["links"][0]
    x0, y0 = map(float, l["c"][1:].split(" L")[0].split())
    a = res["boxes"]["a0"]
    assert abs(x0 - (a["x"] + a["w"] / 2 + 44)) < 1 and a["y"] < y0 < a["y"] + 96


def test_a_link_running_back_takes_a_gap_too():
    cols = ["a", "b", "c"]
    kids = [leaf("a0", "To", "a")] + [leaf(f"b{i}", f"Mid {i}", "b") for i in range(3)] + [leaf("c0", "From", "c")]
    links = [{"from": "c0", "to": "a0", "kind": "call"}] + [{"from": "a0", "to": f"b{i}"} for i in range(3)]
    res = SL.layout(flow(cols, kids, links))
    back = next(l for l in res["lay"]["links"] if l["from"] == "c0")
    pts = [tuple(map(float, p.split())) for p in back["c"][1:].split(" L")]
    assert pts[0][0] > pts[-1][0]                                  # drawn from its own start, on the right
    for i in range(3):
        b = res["boxes"][f"b{i}"]
        assert not any(b["x"] < x < b["x"] + b["w"] and b["y"] < y < b["y"] + b["h"] for x, y in pts), f"b{i}"


def test_a_column_title_wider_than_its_column_is_a_problem():
    cols = [{"id": c, "title": t} for c, t in (("a", "SHORT"), ("b", "A TITLE THAT IS FAR TOO LONG FOR ONE COLUMN"), ("c", "END"))]
    kids = [leaf("a0", "From", "a"), leaf("b0", "Mid", "b"), leaf("c0", "To", "c")]
    node = flow(["a", "b", "c"], kids, [{"from": "a0", "to": "b0"}, {"from": "b0", "to": "c0"}])
    node["scene"]["cols"] = cols
    problems = SL.layout(node)["problems"]
    assert len(problems) == 1 and "column title 'A TITLE THAT IS FAR TOO LONG FOR ONE COLUMN'" in problems[0]


def test_a_port_whose_line_would_cross_another_part_is_left_as_a_stub_at_the_edge():
    inner = flow(["a", "b", "c"], [leaf("a0", "Deep", "a"), leaf("b0", "Mid", "b"), leaf("c0", "Last", "c")], [{"from": "a0", "to": "b0"}, {"from": "b0", "to": "c0"}])
    inner.update(id="box", name="Box", slot={"col": "x"})
    root = flow(["x", "y"], [inner, leaf("far", "Far", "y")], [{"from": "box", "to": "far", "via": {"from": "a0"}}])
    SL.bake(root)
    a0, b0 = inner["children"][0]["lay"], inner["children"][1]["lay"]
    assert b0["y"] - 6 < a0["y"] + a0["h"] / 2 < b0["y"] + b0["h"] + 6          # Mid stands level with Deep, between it and the right edge
    port = inner["scene"]["lay"]["ports"][0]
    assert port["side"] == "right" and port["px"] == SL.SCENE_W - 44
