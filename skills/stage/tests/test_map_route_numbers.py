"""A map's route arrows that carry a badge `n` and no step `r` (the answer "Music today" from call BSDpEpugtVLZYx0L4ljSdg):
`route N` lights the arrow badged N, each route is drawn on a line of its own from its `from` box to its `to` box, and a
box the request has reached keeps its colour in route mode though the spec gave it no `r`."""
from __future__ import annotations

from skills._shared.visuals import map_svg
from skills.stage import scene
from skills.stage.tests.stage_page import StagePage, needs_node, visual

MUSIC = {"title": "Today a song goes from your Mac to main and back",
         "columns": ["Your Mac", "Internet", "Home server main"],
         "boxes": [{"id": "holder", "col": 0, "row": 0, "name": "Mac holder", "lines": ["keeps the 209 songs", "in a folder"]},
                   {"id": "browser", "col": 0, "row": 1, "name": "Browser", "lines": ["its own song storage", "starts empty"]},
                   {"id": "server", "col": 1, "row": 0, "name": "Music server", "lines": ["on Railway", "titles and playlists only"]},
                   {"id": "relay", "col": 2, "row": 1, "name": "Relay", "lines": ["passes files along", "between devices"]}],
         "zones": [{"label": "one MacBook, two devices", "boxes": ["holder", "browser"]}],
         "arrows": [{"layer": "route", "from": "browser", "to": "server", "n": 1, "label": "play this song"},
                    {"layer": "route", "from": "server", "to": "holder", "n": 2, "label": "send it"},
                    {"layer": "route", "from": "holder", "to": "relay", "n": 3, "label": "the file goes to main"},
                    {"layer": "route", "from": "relay", "to": "browser", "n": 4, "label": "and back to the Mac"}]}


def test_a_route_arrow_with_a_badge_and_no_step_is_the_step_of_its_number():
    assert map_svg.arrow_keys(MUSIC) == ["route:1", "route:2", "route:3", "route:4"]
    # an explicit `r` still wins, and an arrow with neither is step 1
    assert map_svg.arrow_keys({"arrows": [{"layer": "route", "r": 2, "n": 7}, {"layer": "route"}]}) == ["route:2", "route:1"]
    model = scene.map_model(MUSIC)
    assert scene.resolve(model, "route 3", "Music today") == (["route:3"], None)
    assert scene.resolve(model, "route 4", "Music today") == (["route:4"], None)


def _rect_ends(pt, r, slack=8):
    x, y, w, h = r
    return x - slack <= pt[0] <= x + w + slack and y - slack <= pt[1] <= y + h + slack


def test_each_route_has_its_own_path_from_its_from_box_to_its_to_box():
    rep: dict = {}
    map_svg.render(MUSIC, "m", report=rep)
    arrows = rep["arrows"]
    for a, pts in arrows:
        assert _rect_ends(pts[0], rep["boxes"][a["from"]]), (a["n"], pts)
        assert _rect_ends(pts[-1], rep["boxes"][a["to"]]), (a["n"], pts)
    for i, (_, p) in enumerate(arrows):
        for j, (_, q) in enumerate(arrows):
            if i < j:
                assert not map_svg._shares(p, list(zip(q, q[1:]))), (i + 1, j + 1, p, q)
    # route 3 leaves the Mac holder and does not run down the zone's edge
    holder, relay = rep["boxes"]["holder"], rep["boxes"]["relay"]
    three = arrows[2][1]
    assert three[0][1] >= holder[1] + holder[3] - 1 and three[-1][0] > relay[0]
    # no label sits on another arrow's badge or label
    assert rep["labels"] and len({n for n, _ in rep["labels"]}) == 4


def test_the_route_arrows_and_zones_name_the_boxes_they_join_for_the_stage():
    svg = map_svg.render(MUSIC, "m", keyed=True)
    assert 'data-key="route:3" data-ends="holder relay"' in svg
    assert 'data-key="zone:0" data-ends="holder browser"' in svg


@needs_node
def test_a_box_the_request_has_reached_is_in_the_light_in_route_mode_with_no_step_of_its_own(tmp_path):
    built, _ = scene.compile_scene(scene.map_model(MUSIC), [[scene.parse_verb("focus route 3")], [scene.parse_verb("focus route 4")]], "Music today")
    page = StagePage(tmp_path).show("m", visual("map", MUSIC), title="Music today", extra={"scene": built}).open()
    page.send({"type": "stage:frame", "view": "m", "n": 2, "animate": False})
    page.check("(() => { const b = pane('m').querySelector('.visual.vzmap'), svg = b.querySelector('svg.vz');"
               " const on = [...new Set([...svg.querySelectorAll('.r-on')].map((e) => e.dataset.key).filter((k) => /^(box|zone):/.test(k))) ].sort();"
               " return [svg.classList.contains('mode-route'), on]; })()")
    mode, on = page.run()[0]
    assert mode is True
    # the request has come to route 4: every box a route up to it joins, and the zone holding two of them, is lit
    assert on == ["box:browser", "box:holder", "box:relay", "box:server", "zone:0"]
