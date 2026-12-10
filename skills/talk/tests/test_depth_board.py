"""A depth board in a call: [[show depth: <manifest.json> | T]], flown by [[go: ID]] (or [[point: node ID]]).
Only a tag moves the camera; a sentence that names a node does not."""
import pytest
from helpers import make_args, stage_rule_breaks, talk
from skills.stage.tests.test_depth import project as depth_project

SHOW = "[[show depth: docs/tour/depth.json | The tour]] "


@pytest.fixture
def code(tmp_path, monkeypatch):
    return depth_project(tmp_path / "code", monkeypatch)


def _call(tmp_path, code):
    return talk.Call(make_args(code=code), "T", tmp_path / "out")


def _frames(call):
    (item,) = [i for i in call.board.items if i["kind"] == "depth"]
    return item, item["scene"]["frames"]


def test_a_depth_board_is_shown_and_viewed_as_a_depth_source(tmp_path, code):
    call = _call(tmp_path, code)
    shown = call.split_reply(SHOW + "Here is the whole document.")
    (item,) = call.board.items
    assert (item["kind"], call.board.problems) == ("depth", [])
    name, source, title = talk.stage_view(item)
    assert (source["format"], title) == ("depth", "The tour") and source is item["visual"]
    assert "scene" not in item  # no tag, no camera frame
    assert "oven door seals" in talk.board_text(item)
    assert stage_rule_breaks(call, shown) == []


def test_go_flies_the_camera_one_node_several_nodes_or_the_whole_document(tmp_path, code):
    call = _call(tmp_path, code)
    shown = call.split_reply(SHOW + "Start from above. [[go: all]] The kitchen is the part to read. [[go: kitchen]] "
                             "Two things sit side by side. [[go: oven-door, oven-fan]] Back out to the whole. [[go: all]]")
    item, frames = _frames(call)
    assert call.board.problems == []
    assert [f["focus"] for f in frames[1:-1]] == [["node:tour"], ["node:kitchen"], ["node:oven-door", "node:oven-fan"], ["node:tour"]]
    assert stage_rule_breaks(call, shown) == []


def test_a_titled_go_and_a_point_at_a_node_do_the_same(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(SHOW + "One. [[go The tour: oven]] Two. [[point: node sink]] Three. [[point The tour: node garden, shed]] Four.")
    _, frames = _frames(call)
    assert call.board.problems == []
    assert [f["focus"] for f in frames[1:-1]] == [["node:oven"], ["node:sink"], ["node:garden", "node:shed"]]


def test_an_unknown_id_is_refused_with_the_three_nearest_and_no_cue(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(SHOW + "Look here. [[go: oven-fa]] There.")
    (problem,) = call.board.problems
    assert problem.startswith('go not shown: no node "oven-fa" in "The tour"; nearest: oven-fan, ')
    assert len(problem.split("nearest: ")[1].split(", ")) == 3
    assert "scene" not in call.board.items[0]  # no frame was made for the dropped tag
    call = _call(tmp_path, code)
    call.split_reply(SHOW + "Look. [[go: kitchen, nowhere]] There.")
    assert call.board.problems[0].startswith('go not shown: no node "nowhere"') and "scene" not in call.board.items[0]


def test_a_bare_go_still_reaches_the_depth_board_when_a_flowchart_is_shown_after_it(tmp_path, code):
    call = _call(tmp_path, code)
    flow = '{"nodes":[{"id":"a","label":"A"},{"id":"b","label":"B"}],"edges":[{"from":"a","to":"b"}]}'
    call.split_reply(SHOW + f"Start. [[show flowchart | Flow]]\n{flow}\n[[/show]] Then the camera. [[go: oven-fan]] There. [[point: node a]] And a.")
    item = next(i for i in call.board.items if i["kind"] == "depth")
    assert call.board.problems == []
    assert item["scene"]["frames"][1]["focus"] == ["node:oven-fan"]
    flow_item = next(i for i in call.board.items if i["kind"] == "flowchart")
    assert flow_item["scene"]["frames"][-2]["focus"] == ["node:a"]


def test_go_with_no_depth_board_or_the_wrong_board_is_a_problem(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply("Hello. [[go: kitchen]] There.")
    assert call.board.problems == ["go not shown: no depth board has been shown yet"]
    call = _call(tmp_path, code)
    call.split_reply(SHOW + "Hello. [[go Other: kitchen]] There.")
    assert 'no depth board titled "Other"' in call.board.problems[0] or '"Other" is not a depth board' in call.board.problems[0]


def test_a_sentence_that_names_a_node_moves_nothing(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(SHOW + "The oven door seals at 200 degrees. The kitchen works, with the oven fan still open. "
                     "The sink drains.")
    assert "scene" not in call.board.items[0] and call.board.problems == []


def test_an_unclosed_go_is_dropped_as_a_lost_tag(tmp_path, code):
    call = _call(tmp_path, code)
    shown = call.split_reply(SHOW + "Look at this. [[go: kitchen and then more words that follow")
    assert "[[go" not in shown and "scene" not in call.board.items[0]
    assert any("tag" in p for p in call.board.problems), call.board.problems


def test_a_depth_board_that_cannot_be_shown_is_a_problem(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply("[[show depth: docs/none.json | X]] Hi.")
    assert call.board.problems == ["depth not shown, no such depth manifest in the project: docs/none.json"]
    call = _call(tmp_path, None)
    call.split_reply("[[show depth: docs/tour/depth.json | X]] Hi.")
    assert call.board.problems == ["depth not shown, talk was started without --code: docs/tour/depth.json"]
