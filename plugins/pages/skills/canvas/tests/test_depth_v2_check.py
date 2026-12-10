"""Depth format 2 (scenes): one valid and one invalid case per rule of the contract's section 3b.2. Invented fixture only."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from webcompanion.canvas import canvas, depth

FIXTURE = Path(__file__).parent / "fixtures" / "scene-mini.json"


def good() -> dict:
    return json.loads(FIXTURE.read_text())


def node(m: dict, nid: str) -> dict:
    stack = [m["depth"]["root"]]
    while stack:
        n = stack.pop()
        if n["id"] == nid:
            return n
        stack += n.get("children") or []
    raise KeyError(nid)


def errors(mutate) -> list[str]:
    m = good()
    mutate(m)
    return canvas.check(m)


def has(errs: list[str], text: str) -> bool:
    return any(text in e for e in errs)


def test_the_fixture_is_valid_and_has_every_kind_of_scene_and_line():
    m = good()
    assert canvas.check(m) == [] and depth.warnings(m) == []
    kinds, lines = set(), set()
    stack = [m["depth"]["root"]]
    while stack:
        n = stack.pop()
        if n.get("scene"):
            kinds.add(n["scene"]["kind"])
            lines |= {l.get("kind", "ribbon") for l in n["scene"]["links"]}
        stack += n.get("children") or []
    assert kinds == {"flow", "hub", "stack", "loop", "lanes", "timeline", "field"}
    assert lines == {"ribbon", "call", "trigger", "rail"}


def test_format_one_is_untouched_and_other_formats_are_refused():
    v1 = json.loads((Path(__file__).parent / "fixtures" / "depth-mini.json").read_text())
    assert canvas.check(v1) == []
    assert has(errors(lambda m: m["depth"].update(format=3)), "depth.format")


def test_v1_only_fields_are_refused_in_format_two():
    for k, v in (("title", "T"), ("summary", "S"), ("tone", "ok"), ("glyph", "dot"), ("refs", []), ("body", [])):
        assert has(errors(lambda m, k=k, v=v: node(m, "farms").update({k: v})), f"{k}: a format 1 field")


def test_layout_keys_are_refused():
    for k in ("x", "y", "w", "h", "levels", "scale", "lay"):
        assert has(errors(lambda m, k=k: node(m, "farms").update({k: 1})), "canvas lays out")


def test_ids_are_valid_and_unique():
    assert has(errors(lambda m: node(m, "farms").update(id="Farms Co")), ".id:")
    assert has(errors(lambda m: node(m, "farms").update(id="import")), "used twice")
    assert has(errors(lambda m: node(m, "farms").update(id="all")), '"all"')


def test_names_are_nouns_within_their_limits():
    assert has(errors(lambda m: node(m, "farms").update(name="x" * 29 + " y")), "at most 28")
    assert not has(errors(lambda m: node(m, "farms").update(name="knowledge-funnel.yml")), "characters; at most")
    assert has(errors(lambda m: node(m, "farms").update(name="Farms are lovely")), "no is, are")
    assert has(errors(lambda m: node(m, "farms").update(name="It works. Fine")), "never a sentence")
    assert has(errors(lambda m: node(m, "farms").update(name="steps 3 to 6")), "hides a chain")
    assert has(errors(lambda m: node(m, "farms").update(name="")), ".name")


def test_line_pill_say_and_badge_have_limits():
    for k, n in (("line", 49), ("pill", 23), ("say", 201), ("badge", 7)):
        assert has(errors(lambda m, k=k, n=n: node(m, "farms").update({k: "a" * n})), f".{k}: a text of at most")
    assert not has(errors(lambda m: node(m, "farms").update(say="a" * 200)), ".say")


def test_icons_exist_and_are_data_uris():
    assert has(errors(lambda m: node(m, "farms").update(icon="nope")), "is not a key of depth.icons")
    assert has(errors(lambda m: m["depth"]["icons"].update(bad="http://x/y.png")), "data:image")
    assert has(errors(lambda m: m["depth"]["icons"].update({"Bad Key": "data:image/png;base64,AA=="})), "depth.icons.Bad Key")
    assert has(errors(lambda m: node(m, "farms").pop("icon")), ".icon: required")


def test_a_step_needs_no_icon():
    m = good()
    node(m, "scoop").pop("icon")
    assert canvas.check(m) == []


def test_states_are_the_five_and_words_are_short():
    assert has(errors(lambda m: node(m, "farms").update(state="fine")), ".state: one of")
    assert has(errors(lambda m: m["depth"]["states"].update(ok={"word": "w" * 23})), "depth.states.ok")
    assert has(errors(lambda m: m["depth"]["states"].update(nope={"word": "x"}, extra={"word": "y"})), "at most 5 of ok")


def test_a_container_has_scene_and_children_and_a_leaf_one_of_plate_or_opens():
    assert has(errors(lambda m: node(m, "roaster").pop("scene")), "both scene and children")
    assert has(errors(lambda m: node(m, "farms").update(opens="import")), "exactly one of plate or opens")
    assert has(errors(lambda m: node(m, "roaster").update(plate={"blocks": []})), "no plate and no opens")
    m = good()
    farms = node(m, "farms")
    farms.pop("plate")
    farms["opens"] = "roaster"
    assert canvas.check(m) == []
    farms["opens"] = "missing"
    assert has(canvas.check(m), "names no node")


def test_children_two_to_twenty_eight_and_layers_at_most_eight():
    assert has(errors(lambda m: node(m, "roaster")["children"].__delitem__(slice(1, None))), "parts; 2 to 28")
    def deep(m):
        n = node(m, "cool")
        for i in range(9):
            child = {"id": f"deep{i}", "name": f"Deep {i}", "icon": "bean", "plate": {"blocks": [{"kind": "ref", "file": "a", "line": 1, "quote": "q"}]}}
            n.pop("plate", None)
            n["scene"] = {"kind": "flow", "links": []}
            n["children"] = [child, copy.deepcopy(child) | {"id": f"deep{i}b", "icon": "box"}]
            n = child
    assert has(errors(deep), "layer")


def test_heavy_and_light_parts_are_counted():
    def heavy(m):
        r = m["depth"]["root"]
        for i in range(13):
            r["children"].append({"id": f"h{i}", "name": f"H {i}", "icon": "bean", "plate": {"blocks": [{"kind": "ref", "file": "a", "line": 1, "quote": "q"}]}, "slot": {"col": "sourcing"}})
    assert has(errors(heavy), "heavy")


def test_scene_kind_and_keys():
    assert has(errors(lambda m: node(m, "roaster")["scene"].update(kind="grid")), "scene.kind")
    assert has(errors(lambda m: node(m, "roaster")["scene"].update(x=1)), "scene.x")
    assert has(errors(lambda m: node(m, "roaster")["scene"].update(caption="c" * 161)), "caption")


def test_links_name_children_and_known_kinds():
    assert has(errors(lambda m: node(m, "roaster")["scene"]["links"].append({"from": "gas", "to": "nowhere"})), "children of this scene")
    assert has(errors(lambda m: node(m, "roaster")["scene"]["links"][0].update(kind="dashed")), "scene.links[0].kind")
    assert has(errors(lambda m: node(m, "roaster")["scene"]["links"][0].update(bead="b" * 17)), ".bead")
    assert has(errors(lambda m: node(m, "roaster")["scene"]["links"][0].update(weight=9)), ".weight")


def test_via_names_a_descendant_of_the_end():
    assert has(errors(lambda m: node(m, "roastery")["scene"]["links"][4].update(via={"to": "farms"})), "is not inside")
    assert not has(errors(lambda m: None), "via")


def test_at_most_eighteen_links():
    def many(m):
        n = node(m, "roaster")
        n["scene"]["links"] += [{"from": "gas", "to": "roast-drum", "kind": "call"}] * 19
    assert has(errors(many), "links; at most 18")


def test_every_part_is_touched_by_a_link_or_sits_in_the_rail():
    assert has(errors(lambda m: node(m, "roaster")["scene"]["links"].pop(1)), "not touched by a link")  # gas loses its call


def test_flow_needs_columns_and_no_ribbon_runs_right_to_left():
    assert has(errors(lambda m: node(m, "roastery")["scene"].update(cols=node(m, "roastery")["scene"]["cols"][:1])), "at least 3 columns")
    def back(m):
        node(m, "roastery")["scene"]["links"].append({"from": "couriers", "to": "farms", "kind": "ribbon"})
    assert has(errors(back), "right to left")


def test_hub_has_one_hero_and_every_link_touches_it():
    assert has(errors(lambda m: node(m, "roast-drum").update(shape="medallion")), "exactly one hero")
    assert has(errors(lambda m: node(m, "roaster")["scene"]["links"].append({"from": "gas", "to": "chaff", "kind": "call"})), "touches its hero")


def test_stack_bands_are_two_to_five_non_empty_and_linked_to_their_neighbour():
    assert has(errors(lambda m: node(m, "ledger")["scene"]["bands"].append({"id": "empty", "title": "empty"})), "holds no part")
    assert has(errors(lambda m: node(m, "ledger")["scene"]["links"].pop(1)), "are not linked")


def test_loop_closes_with_a_link_from_the_last_part_to_the_first():
    assert has(errors(lambda m: node(m, "roast-drum")["scene"]["links"].pop()), "back to the first")
    assert has(errors(lambda m: node(m, "roast-drum")["children"].__delitem__(slice(2, None))), "3 to 8 parts")


def test_lanes_need_a_crossing_link_and_a_part_in_every_lane():
    assert has(errors(lambda m: node(m, "packing")["scene"]["lanes"].append({"id": "x", "title": "x"})), "holds no part")
    def flat(m):
        n = node(m, "packing")
        for c in n["children"]:
            c["slot"]["lane"] = "line"
        n["scene"]["lanes"] = n["scene"]["lanes"][:2]
        n["children"] = [c for c in n["children"] if c["id"] != "clerk"]
        n["scene"]["links"] = n["scene"]["links"][:4]
    assert has(errors(flat), "crosses lanes")


def test_timeline_stations_carry_their_order():
    assert has(errors(lambda m: node(m, "t5")["slot"].pop("order")), "slot.order")
    assert has(errors(lambda m: node(m, "couriers")["children"].__delitem__(slice(2, None))), "at least 3 stations")


def test_a_field_is_the_last_resort():
    assert has(errors(lambda m: node(m, "channels")["scene"].pop("rail")), "needs a rail")
    def tile_no_fact(m):
        t = node(m, "sale-3")
        t.pop("badge"); t.pop("pill", None)
    assert has(errors(tile_no_fact), "a badge, a pill or a number")
    def at_level_one(m):
        ledger = node(m, "ledger")
        ledger["scene"] = {"kind": "field", "groups": [{"id": "a", "title": "a"}, {"id": "b", "title": "b"}], "rail": {"title": "r", "members": ["warehouse"]}, "links": []}
        for c in ledger["children"]:
            c["slot"] = {"group": "a"}
            c.setdefault("badge", "x")
    assert has(errors(at_level_one), "level 2 or deeper")


def test_at_most_four_field_scenes():
    def five(m):
        stall = node(m, "channels")
        base = copy.deepcopy(stall)
        for i in range(5):
            c = copy.deepcopy(base)
            c["id"] = f"field{i}"
            c["name"] = f"Field {i}"
            c["icon"] = "bean"
            for k in c["children"]:
                k["id"] = f"f{i}-{k['id']}"
            c["scene"]["rail"]["members"] = [f"f{i}-{x}" for x in c["scene"]["rail"]["members"]]
            node(m, "ledger")["children"].append(c)
            c["slot"] = {"band": "sell"}
            node(m, "ledger")["scene"]["links"].append({"from": f"field{i}", "to": "warehouse", "kind": "call"})
    assert has(errors(five), "field scenes; at most 4")


def test_slots_are_only_the_keys_the_kind_reads_and_name_real_ids():
    assert has(errors(lambda m: node(m, "farms")["slot"].update(lane="x")), "does not read lane")
    assert has(errors(lambda m: node(m, "farms")["slot"].update(col="nope")), "names none of the scene's cols")
    assert has(errors(lambda m: node(m, "farms").update(slot={"col": "sourcing", "weight": 9})), "weight")


def test_capacity_and_text_fit_are_checked_by_the_layout():
    def tall(m):
        r = node(m, "roastery")
        for i in range(7):
            r["children"].append({"id": f"c{i}", "name": f"C{i}", "icon": "bean", "slot": {"col": "sourcing"}, "plate": {"blocks": [{"kind": "ref", "file": "a", "line": 1, "quote": "q"}]}})
            r["scene"]["links"].append({"from": f"c{i}", "to": "import", "kind": "ribbon"})
    assert has(errors(tall), "holds 8 parts")
    assert has(errors(lambda m: node(m, "farms").update(name="Mmmmmmmmmm Wwwwwwwwww Mmmmmm")), "name too long")


def test_a_plate_needs_a_proof_and_at_most_sixty_words_of_prose():
    def noproof(m):
        node(m, "farms")["plate"] = {"blocks": [{"kind": "text", "text": "A few words."}]}
    assert has(errors(noproof), "needs a proof")
    def wordy(m):
        node(m, "farms")["plate"] = {"blocks": [{"kind": "text", "text": "word " * 61, "src": "s"}]}
    assert has(errors(wordy), "60 words")
    assert has(errors(lambda m: node(m, "farms")["plate"].update(blocks=[])), "1 to 3 blocks")
    assert has(errors(lambda m: node(m, "farms")["plate"]["blocks"].append({"kind": "ref", "file": "a"})), "ref needs")


def test_ref_and_tree_blocks_are_valid():
    ok = {"kind": "tree", "rows": [{"path": "src", "depth": 0, "dir": True}, {"path": "a.py", "depth": 1}]}
    assert not has(errors(lambda m: node(m, "farms").update(plate={"blocks": [ok]})), "plate")
    assert has(errors(lambda m: node(m, "farms").update(plate={"blocks": [{"kind": "tree", "rows": []}]})), "rows")


def test_words_in_view_are_limited():
    def wordy(m):
        r = node(m, "roastery")
        r["scene"]["caption"] = "w " * 79
        for c in r["children"]:
            c["line"] = "one two three four five six seven eight nine ten"
            c["pill"] = "a b c d e f g h i j k"
    assert has(errors(wordy), "words in view")


def test_outline_index_reads_names_and_says_and_leaves_aliases_out():
    m = good()
    farms = node(m, "farms")
    farms["say"] = "Three co-ops sell us one harvest a year."
    rows = depth.outline_index(m["depth"]["root"])
    row = next(r for r in rows if r["id"] == "farms")
    assert row["title"] == "Farms" and row["summary"].startswith("Three co-ops") and row["tone"] == "ok" and row["leaf"]
    assert set(row) == {"id", "title", "summary", "parent", "depth", "leaf", "tone"}
    farms.pop("plate")
    farms["opens"] = "roaster"
    assert "farms" not in [r["id"] for r in depth.outline_index(m["depth"]["root"])]


def test_prepare_bakes_boxes_scenes_ports_peeks_and_rollups():
    d = depth.prepare(good()["depth"])
    root = d["root"]
    assert root["scene"]["lay"]["links"] and root["scene"]["lay"]["heads"] and root["scene"]["lay"]["rail"]
    roaster = next(c for c in root["children"] if c["id"] == "roaster")
    assert roaster["lay"]["shape"] == "hero" and roaster["peek"] and roaster["rollup"]["state"] in ("ok", "warn")
    ports = roaster["scene"]["lay"]["ports"]
    assert ports and ports[0]["side"] == "left" and ports[0]["other"]["id"] == "lab" and ports[0]["part"] == "roast-drum"
    assert good()["depth"]["root"].get("lay") is None  # the manifest itself is not changed
