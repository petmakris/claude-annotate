"""The stage's attention layer in a call: [[spot: K | title | text]], [[trace: A > B > C]] and [[find: question | KEY]]
on any board [[point]] reaches. Each makes one frame whose focus is the keys and whose `att` tells the stage how to
draw them; a key the board lacks is refused with the nearest keys, and a find ends the answer."""
import pytest
from helpers import make_args, stage_rule_breaks, talk
from skills.stage.tests.test_depth import project as depth_project
from skills.stage.tests.test_screen import project as screen_project

DEPTH = "[[show depth: docs/tour/depth.json | The tour]] "
SCREEN = "[[show screen: docs/spotlight.json | Filing]] "
MAP = ('[[show map | Where a request goes]] {"title": "The page never reaches storage", '
       '"columns": ["Browser", "Server", "Storage"], '
       '"boxes": [{"id": "page", "col": 0, "row": 0, "name": "Call page"}, '
       '{"id": "talk", "col": 1, "row": 0, "name": "Talk server"}, '
       '{"id": "store", "col": 2, "row": 0, "name": "Stage storage"}], '
       '"arrows": [{"from": "page", "to": "talk"}, {"from": "talk", "to": "store"}]} [[/show]] ')
FLOW = ('[[show flowchart | Floor rule]] {"nodes": [{"id": "a", "label": "Ask"}, {"id": "b", "label": "Check"}, '
        '{"id": "c", "label": "Answer"}], "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}]} [[/show]] ')


@pytest.fixture
def depth_code(tmp_path, monkeypatch):
    return depth_project(tmp_path / "code", monkeypatch)


def _call(tmp_path, code=None):
    return talk.Call(make_args(code=code), "T", tmp_path / "out") if code else talk.Call(make_args(), "T", tmp_path / "out")


def _atts(call, kind):
    (item,) = [i for i in call.board.items if i["kind"] == kind]
    return [(f["focus"], f.get("att")) for f in item["scene"]["frames"][1:-1]]


def test_spot_trace_and_find_on_a_depth_board(tmp_path, depth_code):
    call = _call(tmp_path, depth_code)
    shown = call.split_reply(DEPTH + "The whole house. [[spot: kitchen | The kitchen | Where the cooking is.]] "
                             "Start in the kitchen. [[trace: kitchen > oven > oven-door]] The heat goes to the door. "
                             "[[spot The tour: sink, garden]] Two more. [[find: Which part keeps the heat in? | oven-door | It is on the oven.]]")
    assert call.board.problems == []
    assert _atts(call, "depth") == [
        (["node:kitchen"], {"spot": ["node:kitchen"], "label": {"t": "The kitchen", "s": "Where the cooking is."}}),
        (["node:kitchen", "node:oven", "node:oven-door"], {"trace": ["node:kitchen", "node:oven", "node:oven-door"]}),
        (["node:sink", "node:garden"], {"spot": ["node:sink", "node:garden"]}),
        (["node:oven-door"], {"ask": {"key": "node:oven-door", "name": _title(call, "oven-door"),
                                      "q": "Which part keeps the heat in?", "hint": "It is on the oven."}}),
    ]
    assert shown.rstrip().endswith("Which part keeps the heat in?")  # the find's question is said, last
    assert stage_rule_breaks(call, shown) == []


def _title(call, node):
    item = next(i for i in call.board.items if i["kind"] == "depth")
    return next(r["title"] for r in item["visual"]["nodes"] if r["id"] == node)


def test_spot_and_find_on_a_screen_by_part_number(tmp_path):
    call = _call(tmp_path, screen_project(tmp_path / "code"))
    shown = call.split_reply(SCREEN + "Every request starts from one form. [[spot: 2 | Send]] This button sends it. "
                             "[[find: Where do your own requests show? | 3]]")
    assert call.board.problems == []
    (spot, find) = _atts(call, "screen")[-2:]
    assert spot == (["part:p2"], {"spot": ["part:p2"], "label": {"t": "Send"}})
    assert find[0] == ["part:p3"] and find[1]["ask"]["key"] == "part:p3" and find[1]["ask"]["name"]
    assert "hint" not in find[1]["ask"]
    assert stage_rule_breaks(call, shown) == []


def test_spot_and_trace_on_a_map_take_box_ids(tmp_path):
    call = _call(tmp_path)
    shown = call.split_reply(MAP + "Here is where a request goes. [[trace: page > talk > store]] It goes through the server. "
                             "[[spot: talk]] Everything passes here.")
    assert call.board.problems == []
    atts = [a for _, a in _atts(call, "map") if a]
    assert atts == [{"trace": ["box:page", "box:talk", "box:store"]}, {"spot": ["box:talk"]}]
    assert stage_rule_breaks(call, shown) == []


def test_spot_trace_and_find_on_a_flowchart_take_node_ids(tmp_path):
    call = _call(tmp_path)
    shown = call.split_reply(FLOW + "A question comes in. [[trace: a > b > c]] It is checked, then answered. "
                             "[[spot: b]] The check is the floor rule. [[find: Where is the floor rule? | b]]")
    assert call.board.problems == []
    atts = [a for _, a in _atts(call, "flowchart") if a]
    assert atts[0] == {"trace": ["node:a", "node:b", "node:c"]}
    assert atts[1] == {"spot": ["node:b"]}
    assert atts[2]["ask"]["key"] == "node:b" and atts[2]["ask"]["name"] == "Check"
    assert stage_rule_breaks(call, shown) == []


def test_an_unknown_key_is_refused_with_the_nearest_and_no_frame(tmp_path, depth_code):
    call = _call(tmp_path, depth_code)
    call.split_reply(DEPTH + "Look here. [[spot: oven-fa]] There.")
    (problem,) = call.board.problems
    assert problem.startswith('spot not shown: no node "oven-fa" in "The tour"; nearest: oven-fan')
    assert "scene" not in call.board.items[0]
    call = _call(tmp_path)
    call.split_reply(MAP + "Look. [[trace: page > nowhere]] There.")
    assert call.board.problems and call.board.problems[0].startswith("trace not shown: no box nowhere")
    assert "scene" not in call.board.items[0] or not any(f.get("att") for f in call.board.items[0]["scene"]["frames"])


def test_a_find_ends_the_answer(tmp_path):
    call = _call(tmp_path)
    shown = call.split_reply(FLOW + "A question comes in. [[find: Where is the check? | b]] And then it is answered.")
    assert call.board.problems == ["find ends the answer: the reader is now looking for the part, so what came "
                                   "after the find tag was left out; say it in the next answer"]
    assert "answered" not in shown and shown.rstrip().endswith("Where is the check?")


def test_malformed_attention_tags_are_problems(tmp_path):
    call = _call(tmp_path)
    call.split_reply(FLOW + "One. [[trace: a]] Two. [[find: b]] Three. [[spot:]] Four.")
    assert [p.split(":")[0] for p in call.board.problems] == ["trace not shown", "find not shown", "spot not shown"]
    call = _call(tmp_path)
    call.split_reply("Hello. [[spot: x]] There.")
    assert call.board.problems == ["spot not shown: no board has been shown yet"]
