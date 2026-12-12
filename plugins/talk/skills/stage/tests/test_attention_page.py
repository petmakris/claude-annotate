"""The attention layer (attention.js) on the stage page, under node (stage_page.py): what a frame's `att` puts up (the
layer, the balloon's words, the find's banner, the score in the header), a tap that answers a find (wrong, the hint,
right) and what the stage posts for it, the answer of a find never lit by the board itself, a step back that takes the
voice's ticks with it, and a depth board's path of camera stops and growing in place. Nothing is laid out here, so
where a ring stands against its part is checked in a browser, outside the suite."""
from __future__ import annotations

import copy

from skills.stage import model, scene
from skills.stage.tests.stage_page import StagePage, needs_node
from skills.stage.tests.test_depth import MANIFEST, project
from skills.stage.tests.test_scene import TIMELINE
from skills.stage.tests.test_stage_page import TIMELINE_BODY, _scene

pytestmark = needs_node

LAYER = "pane('t').querySelector('.att-layer')"
HUD = "pane('t').querySelector('.att-hud')"
STATE = (f"(() => {{ const L = {LAYER}, h = {HUD}; return L && {{ quest: !L.querySelector('.att-quest').hidden,"
         " q: L.querySelector('.att-qt').textContent, n: L.querySelector('.att-qn').textContent,"
         " balloon: L.querySelector('.att-bt').textContent || null,"
         " ticks: [...L.querySelectorAll('.att-tick')].map((e) => e.dataset.key).sort(),"
         " seen: h.querySelector('.att-seen b').textContent, found: h.querySelector('.att-found').hidden ? null : h.querySelector('.att-found').textContent,"
         " toasts: [...L.querySelectorAll('.att-toast')].map((e) => e.textContent) }; })()")
ROW3_LIT = "pane('t').querySelectorAll('tbody tr')[2].classList.contains('k-focus')"
TAP_ROW = "pane('t').querySelectorAll('tbody tr')[%d].click();"


def _table(tmp_path):
    built = _scene(TIMELINE, [["focus row 1"], ["focus row 3"]], "Timeline")
    built["frames"][1]["att"] = {"spot": ["row#1"], "label": {"t": "Where it starts"}}
    built["frames"][2]["att"] = {"ask": {"key": "row#3", "name": "Third row", "q": "Find the row that ships.", "hint": "It is the third."}}
    page = StagePage(tmp_path, embedded=True).show("t", TIMELINE_BODY, title="Timeline", extra={
        "scene": built, "scenes": {"1": built}, "answer": 1}).open()
    return page


def test_a_spot_puts_up_the_layer_its_balloon_and_the_score_and_ticks_the_part(tmp_path):
    page = _table(tmp_path)
    page.send({"type": "stage:state", "front": "t", "frames": {"t": 1}, "keys": 0, "answer": 1}).check(STATE)
    got = page.run()[0]
    assert got["balloon"] == "Where it starts" and not got["quest"]
    assert got["ticks"] == ["row#1"]
    assert got["seen"].startswith("1 of ") and got["seen"].endswith("parts seen here")
    assert got["found"] == "0 of 1 found"


def test_a_find_asks_and_its_answer_is_not_lit_by_the_board_then_a_wrong_tap_the_hint_and_the_right_tap_answer_it(tmp_path):
    page = _table(tmp_path)
    page.send({"type": "stage:state", "front": "t", "frames": {"t": 2}, "keys": 0, "answer": 1}).check(STATE).check(ROW3_LIT)
    page.js(TAP_ROW % 1).check(STATE)      # row 2: not it
    page.js(TAP_ROW % 1).check(STATE)      # again: the hint shows
    page.js(TAP_ROW % 2).check(STATE)      # row 3: found
    first, lit, wrong, hint, right = page.run()
    assert first["quest"] and first["q"] == "Find the row that ships." and first["n"] == "Tap the part on the board."
    assert lit is False                                     # the board does not give the answer away
    assert "row#3" not in first["ticks"]
    assert wrong["quest"] and wrong["toasts"][-1].endswith("is not it") and wrong["n"] == "Tap the part on the board."
    assert hint["n"] == "It is the third."
    assert not right["quest"] and "Found it +1" in right["toasts"] and "row#3" in right["ticks"] and right["found"] == "1 of 1 found"
    found = [m for m in page.posted if m["type"] == "stage:found"]
    assert found == [{"type": "stage:found", "view": "t", "key": "row#3", "name": "Third row", "tries": 3}]
    assert not [m for m in page.posted if m["type"] == "stage:ask"]   # a tap during a find opens no Ask-about popup


def test_give_up_posts_the_question_and_closes_the_find(tmp_path):
    page = _table(tmp_path)
    page.send({"type": "stage:state", "front": "t", "frames": {"t": 2}, "keys": 0, "answer": 1})
    page.js(f"{LAYER}.querySelector('.att-giveup').click();").check(STATE)
    got = page.run()[0]
    assert not got["quest"] and "row#3" in got["ticks"]
    assert [m for m in page.posted if m["type"] == "stage:gaveup"] == [{"type": "stage:gaveup", "view": "t", "q": "Find the row that ships."}]


def test_a_step_back_takes_the_voices_later_ticks_with_it_and_the_rest_frame_drops_the_cues(tmp_path):
    built = _scene(TIMELINE, [["focus row 1"], ["focus row 2"]], "Timeline")
    built["frames"][1]["att"] = {"spot": ["row#1"]}
    built["frames"][2]["att"] = {"trace": ["row#1", "row#2", "row#4"]}
    page = StagePage(tmp_path, embedded=True).show("t", TIMELINE_BODY, title="Timeline", extra={
        "scene": built, "scenes": {"1": built}, "answer": 1}).open()
    page.send({"type": "stage:state", "front": "t", "frames": {"t": 2}, "keys": 0, "answer": 1}).check(STATE)
    page.send({"type": "stage:state", "front": "t", "frames": {"t": 1}, "keys": 0, "answer": 1}).check(STATE)
    page.send({"type": "stage:state", "front": "t", "frames": {"t": built["rest"]}, "keys": 0, "answer": 1}).check(STATE)
    page.check(f"{LAYER}.querySelector('.att-dim').getAttribute('opacity')")
    two, one, rest, dim = page.run()
    assert two["ticks"] == ["row#1", "row#2", "row#4"]
    assert one["ticks"] == ["row#1"]                         # the same picture as playing straight to frame 1
    assert rest["ticks"] == ["row#1", "row#2", "row#4"]      # at rest every part the voice lit keeps its tick
    assert dim == "0"


def test_a_board_whose_scene_has_no_attention_gets_no_layer(tmp_path):
    built = _scene(TIMELINE, [["focus row 1"], ["focus row 3"]], "Timeline")
    page = StagePage(tmp_path, embedded=True).show("t", TIMELINE_BODY, title="Timeline", extra={
        "scene": built, "scenes": {"1": built}, "answer": 1}).open()
    page.send({"type": "stage:state", "front": "t", "frames": {"t": 1}, "keys": 0, "answer": 1}).check(f"[!!{LAYER}, !!{HUD}]")
    assert page.run() == [[False, False]]


# -- a depth board ------------------------------------------------------------------------------------------------------
FRAME = "pane('tour').querySelector('iframe')"
FAKE_API = """(() => { const w = %s.contentWindow; w.views = []; w.canvasDepth = {
  nodes: () => [{id: 'tour', parent: null, title: 'The tour', depth: 0, leaf: false}, {id: 'kitchen', parent: 'tour', title: 'Kitchen', depth: 1, leaf: false},
    {id: 'oven', parent: 'kitchen', title: 'Oven', depth: 2, leaf: true}, {id: 'pantry', parent: 'tour', title: 'Pantry', depth: 1, leaf: true}],
  reading: () => 'tour', view: () => ({x: 1, y: 2, z: 3}), setView: (v) => w.views.push(v), go: () => Promise.resolve(true) }; })();""" % FRAME
PATH = "[...pane('tour').querySelectorAll('.att-stop')].map((b) => [b.textContent, b.classList.contains('cur')])"
CAMERAS = f"{FRAME}.contentWindow.posted.filter((m) => m.type === 'depth:camera').map((m) => m.nodes.join('+'))"


def _depth(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    src = model.parse_source("depth:" + MANIFEST, root)
    groups = [[scene.Verb("focus", keys=["node:kitchen"])], [scene.Verb("focus", keys=["node:oven"])], [scene.Verb("focus", keys=["node:tour"])]]
    built, _ = scene.compile_scene(model.depth_model(src), groups, "Tour")
    built["frames"][2]["att"] = {"spot": ["node:oven"]}          # a spot on the oven, not a camera stop
    (tmp_path / "stage").mkdir()
    page = StagePage(tmp_path / "stage")
    page.cwd = str(root)
    return page, src, built


def test_a_depth_board_lists_the_cameras_stops_and_a_click_on_one_flies_back_and_hands_the_camera_to_the_person(tmp_path, monkeypatch):
    page, src, built = _depth(tmp_path, monkeypatch)
    page.show("tour", src, title="Tour", extra={"scene": built}).open()
    page.js(FAKE_API).js(f"message({{type: 'depth:ready', nodes: []}}, {FRAME}.contentWindow);")
    page.send({"type": "stage:state", "front": "tour", "frames": {"tour": 3}, "keys": 0}).check(PATH)
    page.check("pane('tour').querySelector('.att-deep').textContent")
    page.js("pane('tour').querySelectorAll('.att-stop')[0].click();").check(CAMERAS)
    path, deep, cameras = page.run()
    assert path == [["Kitchen", False], ["The tour", True]]      # the spot on the oven is no stop
    assert deep == "Deepest level 3 of 3"                       # the oven, seen by the spot, is level 3
    assert cameras[-1] == "kitchen"
    assert [m for m in page.posted if m["type"] == "stage:follow"][-1]["on"] is False


def test_the_same_depth_board_shown_again_keeps_its_camera_and_grows_the_new_parts(tmp_path, monkeypatch):
    page, src, built = _depth(tmp_path, monkeypatch)
    page.show("tour", src, title="Tour", extra={"scene": built}).open()
    page.js(FAKE_API).js(f"message({{type: 'depth:ready', nodes: []}}, {FRAME}.contentWindow);")
    page.send({"type": "stage:state", "front": "tour", "frames": {"tour": 1}, "keys": 0})
    again = copy.deepcopy(src)
    again["rev"] = str(src.get("rev", 0)) + "b"
    page.show("tour", again, title="Tour", extra={"scene": built})
    page.check(f"{FRAME}.contentWindow === undefined")
    # the new page says it is ready with one node more
    page.js(FAKE_API).js(f"message({{type: 'depth:ready', nodes: [{{id: 'tour'}}, {{id: 'kitchen'}}, {{id: 'oven'}}, {{id: 'pantry'}}, {{id: 'cellar'}}]}}, {FRAME}.contentWindow);")
    page.check(f"{FRAME}.contentWindow.views").check("pane('tour').querySelector('.att-layer') !== null")
    _, views, layer = page.run()
    assert views == [{"x": 1, "y": 2, "z": 3}]
    assert layer
