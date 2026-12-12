"""A world board in a call (the stage world, design.md): `[[show world: world.json | title]]` puts up one world the voice
moves through, and the tags that move it (morph, open, click, scroll, note, grow, fly, time, compare, turn) each make a
frame whose `att.cues` holds the verb and its args in the order said. Keys are the world's own: `id`, `id#part` (a
page's data-part, a code entity's lines), `id/node` (a Zoomable's node). A key the world lacks refuses the tag with the
nearest keys. go, spot, trace and find keep working on every board as before.

The fixture is real content cut down: wp-skills' manifest to two levels, and the lines of catalog-v2.html that hold
its data-part attributes. Until webcompanion ships the world engine, its check and build are a stub that copies a page."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import make_args, stage_rule_breaks, talk
from skills.stage import model
from skills.stage.tests.test_depth import project as depth_project

FIXTURE = Path(__file__).resolve().parents[2] / "stage" / "tests" / "fixtures" / "world"
WORLD = "[[show world: tour/world.json | The system]] "


def world_project(root: Path, monkeypatch) -> Path:
    """A project folder holding the world under tour/. With no world engine in webcompanion yet, check and build are
    a stub that accepts the file and copies a stand-in page into tour/world.built/."""
    (root / "tour").mkdir(parents=True, exist_ok=True)
    for f in ("world.json", "wp-skills.json", "catalog.html"):
        shutil.copy(FIXTURE / f, root / "tour" / f)
    try:
        from webcompanion.canvas import world  # noqa: F401
    except ImportError:
        def build(path, out):
            out.mkdir(parents=True, exist_ok=True)
            shutil.copy(FIXTURE / "world_stub.html", out / "index.html")
            return out / "index.html"
        monkeypatch.setattr(model, "_world_engine", lambda: SimpleNamespace(check=lambda doc, base: [], build=build))
    return root


@pytest.fixture
def code(tmp_path, monkeypatch):
    return world_project(tmp_path / "code", monkeypatch)


def _call(tmp_path, code):
    return talk.Call(make_args(code=code), "T", tmp_path / "out")


def _frames(call):
    (item,) = [i for i in call.board.items if i["kind"] == "world"]
    return [(f["focus"], f.get("att")) for f in (item.get("scene") or {"frames": []})["frames"][1:-1]]


def _moves(call):
    return [a["cues"] for _, a in _frames(call) if a and "cues" in a]


# --- the source --------------------------------------------------------------------------------------------------


def test_a_world_source_is_built_and_lists_its_entities_parts_and_patterns(code):
    src = model.parse_source("world:tour/world.json", code)
    assert (src["type"], src["format"], src["spec"], src["file"]) == ("inline", "world", "tour/world.json", "index.html")
    assert src["dir"] == "tour/world.built" and (code / src["dir"] / "index.html").is_file() and src["rev"] > 0
    assert src["title"] == "wp-skills and the use-case catalog" and src["form"] == "flow"
    ids = [e["id"] for e in src["entities"]]
    assert ids[:4] == ["wp", "sources", "funnel", "store"] and "catalog" in ids
    store_gate = next(e for e in src["entities"] if e["id"] == "store-gate")
    assert store_gate["parent"] == "store"
    assert next(e for e in src["entities"] if e["id"] == "catalog") == {
        "id": "catalog", "name": "Use-case catalog", "parent": None, "media": "page", "hidden": True}
    keys = {p["key"] for p in src["parts"]}
    assert {"catalog#uc-list", "catalog#steps", "catalog#tabs", "wp/store-index", "wp/wp-skills"} <= keys
    patterns = {p["key"] for p in src["patterns"]}
    assert {"catalog#step:*", "catalog#uc-row:*", "catalog#tab:*", "catalog-source#A-B"} <= patterns
    assert not any(k.startswith("catalog#*") for k in patterns)  # `${part || 'panel-code'}:${fileId}` names nothing
    assert len(json.dumps(src)) < 12000  # the outline, never the page


def test_a_page_file_gives_its_fixed_parts_and_its_made_parts_as_patterns():
    fixed, patterns = model.page_parts('<a data-part="tabs"></a><b data-part=\'uc-hero\'></b>'
                                       '<i data-part="step:${s.n}"></i><i data-part="${a}:${b}"></i>')
    assert fixed == ["tabs", "uc-hero"] and patterns == ["step:*"]


@pytest.mark.parametrize("change, want", [
    (lambda w: w.update(entities=[]), "entities: a non-empty list is required."),
    (lambda w: w["entities"].append({"id": "store"}), '"store" is used twice'),
    (lambda w: w["entities"].append({"id": "a b"}), "entities[12].id: a word"),
    (lambda w: w["entities"].append({"id": "x", "parent": "nowhere"}), 'parent: no entity "nowhere"'),
    (lambda w: w["entities"].append({"id": "x", "media": {"kind": "video"}}), "media.kind: one of zoomable, page"),
    (lambda w: w.update(form="spiral"), "form: one of table, flow, hub"),
])
def test_a_bad_world_file_is_refused_with_the_reason(code, change, want):
    path = code / "tour" / "world.json"
    w = json.loads(path.read_text())
    change(w)
    path.write_text(json.dumps(w))
    with pytest.raises(model.SourceError, match=__import__("re").escape(want)):
        model.parse_source("world:tour/world.json", code)


def test_a_missing_media_file_a_missing_world_and_no_engine_are_refused(code, monkeypatch):
    with pytest.raises(model.SourceError, match="no such world file in the project: tour/none.json"):
        model.parse_source("world:tour/none.json", code)
    (code / "tour" / "catalog.html").unlink()
    with pytest.raises(model.SourceError, match="entity catalog: no such media file in the project: catalog.html"):
        model.parse_source("world:tour/world.json", code)
    shutil.copy(FIXTURE / "catalog.html", code / "tour" / "catalog.html")
    monkeypatch.undo()  # the real engine lookup, on a webcompanion that has no world engine
    monkeypatch.setitem(__import__("sys").modules, "webcompanion.canvas.world", None)
    with pytest.raises(model.SourceError, match="world engine"):
        model.parse_source("world:tour/world.json", code)


def test_the_engine_check_is_said_in_the_refusal(code, monkeypatch):
    monkeypatch.setattr(model, "_world_engine", lambda: SimpleNamespace(
        check=lambda doc, base: ["relations[0].to: no entity \"x\"."] * 4, build=None))
    with pytest.raises(model.SourceError, match=r'relations\[0\]\.to: no entity "x"\.; .*; .* \(and 1 more\)'):
        model.parse_source("world:tour/world.json", code)


# --- the board in a call ------------------------------------------------------------------------------------------


def test_show_world_puts_up_a_world_board_that_no_sentence_steps(tmp_path, code):
    call = _call(tmp_path, code)
    shown = call.split_reply(WORLD + "Six parts carry wp-skills. The knowledge store holds every page.")
    assert call.board.problems == []
    (item,) = call.board.items
    assert item["kind"] == "world" and item["title"] == "The system"
    name, source, title = talk.stage_view(item)
    assert source["format"] == "world" and title == "The system"
    assert "scene" not in item  # saying "knowledge store" moves nothing: only the tags move a world
    assert "knowledge store" in talk.board_text(item)
    assert stage_rule_breaks(call, shown) == []


def test_a_world_without_code_or_with_a_bad_file_is_a_board_line(tmp_path, code):
    call = talk.Call(make_args(), "T", tmp_path / "out")
    call.split_reply(WORLD + "Here it is.")
    assert call.board.problems == ["world not shown, talk was started without --code: tour/world.json"]
    call = _call(tmp_path, code)
    call.split_reply("[[show world: tour/nothing.json | X]] Here it is.")
    assert call.board.problems == ["world not shown, no such world file in the project: tour/nothing.json"]


def test_the_director_tour_compiles_into_frames_with_every_move_in_order(tmp_path, code):
    """The director prototype's tour (tour.txt), said as one answer."""
    call = _call(tmp_path, code)
    shown = call.split_reply(
        WORLD + "[[morph: table]] Six parts carry wp-skills. "
        "[[morph: flow]] Now the same parts, in the order knowledge moves. "
        "[[trace: sources > funnel > store > system-wp-knowledge-mcp > skills > system-jira]] Knowledge runs from the sources to Jira. "
        "[[go: store]] Everything lands in one store. "
        "[[note: store-gate | Off means an error, never an empty answer]] [[spot: store-gate]] Remember this switch. "
        "[[go: out]] [[morph: hub skills]] Back out. Seen from the skills, every other part sits around them. "
        "[[grow: catalog | Use-case catalog | from skills | documents]] A new part grows in. "
        "[[open: catalog]] [[spot: catalog#uc-list | Use cases | Each row is one operation.]] This is the catalog itself. "
        "[[open: catalog /uc/UC-05]] [[note: catalog#steps | Five steps still have blocking findings]] [[go: catalog#steps]] "
        "Open one use case, and zoom in on its steps. "
        "[[go: catalog#step:6]] [[spot: catalog#step:6 | Call the Integration Layer]] Step six calls the Integration Layer. "
        "[[go: all]] The live page and the system stay on one map.")
    assert call.board.problems == []
    frames = _frames(call)
    assert frames[0] == ([], {"cues": [{"verb": "morph", "args": {"form": "table"}}]})
    assert frames[1] == ([], {"cues": [{"verb": "morph", "args": {"form": "flow"}}]})
    assert frames[2] == ([f"node:{k}" for k in ("sources", "funnel", "store", "system-wp-knowledge-mcp", "skills", "system-jira")],
                         {"trace": ["node:sources", "node:funnel", "node:store", "node:system-wp-knowledge-mcp",
                                    "node:skills", "node:system-jira"]})
    assert frames[3] == (["node:store"], None)  # a go alone is a focus with no att, as on a depth board
    assert frames[4] == (["node:store-gate"], {"spot": ["node:store-gate"], "cues": [
        {"verb": "note", "args": {"key": "store-gate", "text": "Off means an error, never an empty answer"}}]})
    assert frames[5] == ([], {"cues": [{"verb": "go", "args": {"keys": ["out"]}},
                                       {"verb": "morph", "args": {"form": "hub", "center": "skills"}}]})
    assert frames[6] == (["node:catalog"], {"cues": [{"verb": "grow", "args": {
        "id": "catalog", "name": "Use-case catalog", "from": "skills", "label": "documents"}}]})
    assert frames[7] == (["node:catalog#uc-list"], {
        "spot": ["node:catalog#uc-list"], "label": {"t": "Use cases", "s": "Each row is one operation."},
        "cues": [{"verb": "open", "args": {"id": "catalog"}}]})
    assert frames[8] == (["node:catalog#steps"], {"cues": [
        {"verb": "open", "args": {"id": "catalog", "route": "/uc/UC-05"}},
        {"verb": "note", "args": {"key": "catalog#steps", "text": "Five steps still have blocking findings"}},
        {"verb": "go", "args": {"keys": ["catalog#steps"]}}]})
    assert frames[9] == (["node:catalog#step:6"], {"spot": ["node:catalog#step:6"], "label": {"t": "Call the Integration Layer"},
                                                  "go": ["node:catalog#step:6"]})
    assert frames[10] == ([], {"cues": [{"verb": "go", "args": {"keys": ["all"]}}]})
    assert stage_rule_breaks(call, shown) == []
    # the world note is the world's: none of the conversation's notes was made
    assert not [e for e in call.entries if e["who"] == "note"]


def test_click_scroll_fly_compare_and_note_clear_make_their_moves(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "[[grow: catalog]] [[open: catalog #/uc/UC-05]] The catalog opens. "
                     "[[scroll: catalog#steps]] Down to the steps. [[click: catalog#tab:objects]] Now the objects tab. "
                     "[[fly: wp/store-index]] Over to the index. [[compare: store before | wp/store after]] Then and now. "
                     "[[note: clear]] The notes go. [[morph: zoom]] And closer.")
    assert call.board.problems == []
    assert _moves(call) == [
        [{"verb": "grow", "args": {"id": "catalog", "name": "Use-case catalog"}},
         {"verb": "open", "args": {"id": "catalog", "route": "/uc/UC-05"}}],
        [{"verb": "scroll", "args": {"key": "catalog#steps"}}],
        [{"verb": "click", "args": {"key": "catalog#tab:objects"}}],
        [{"verb": "fly", "args": {"key": "wp/store-index"}}],
        [{"verb": "compare", "args": {"keys": ["store", "wp/store"]}}],
        [{"verb": "note", "args": {"clear": True}}],
        [{"verb": "morph", "args": {"form": "zoom"}}],
    ]
    focus = [f for f, _ in _frames(call)]
    assert focus[1:5] == [["node:catalog#steps"], ["node:catalog#tab:objects"], ["node:wp/store-index"],
                          ["node:store", "node:wp/store"]]


def test_time_and_turn_and_a_stack_and_a_timeline(tmp_path, code):
    path = code / "tour" / "world.json"
    w = json.loads(path.read_text())
    w["times"] = [{"label": "plugin 1.8", "states": {"store-gate": "warn"}}, {"label": "plugin 1.9", "show": ["catalog"]}]
    path.write_text(json.dumps(w))
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "[[time: Plugin 1.8]] Back then the switch was new. [[time: plugin 1.9]] Now the catalog is there. "
                     "[[morph: stack]] As layers. [[morph: timeline]] Along time. [[turn: catalog /objects/Order]] The other face.")
    assert call.board.problems == []
    assert _moves(call) == [[{"verb": "time", "args": {"label": "plugin 1.8"}}], [{"verb": "time", "args": {"label": "plugin 1.9"}}],
                            [{"verb": "morph", "args": {"form": "stack"}}], [{"verb": "morph", "args": {"form": "timeline"}}],
                            [{"verb": "turn", "args": {"id": "catalog", "route": "/objects/Order"}}]]


def test_a_code_entity_takes_its_lines_and_an_entity_its_name(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "[[spot: catalog-source#3-9]] These lines. [[go: knowledge store]] And the store by its name. "
                     "[[spot: wp/FTS5 index]] The index by its title.")
    assert call.board.problems == []
    assert [f for f, _ in _frames(call)] == [["node:catalog-source#3-9"], ["node:store"], ["node:wp/store-index"]]


# --- refusals ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tag, want", [
    ("[[go: stor]]", 'go not shown: no "stor" in "The system"; nearest: store'),
    ("[[spot: catalog#stpes]]", 'spot not shown: no "catalog#stpes" in "The system"; nearest: catalog#steps'),
    ("[[click: catalog#stpe:6]]", 'click not shown: no "catalog#stpe:6" in "The system"; nearest: catalog#step:*'),
    ("[[trace: sources > funel]]", 'trace not shown: no "funel" in "The system"; nearest: funnel'),
    ("[[find: Where is the switch? | store-gat]]", 'find not shown: no "store-gat" in "The system"; nearest: store-gate'),
    ("[[fly: wp/store-indx]]", 'fly not shown: no "wp/store-indx" in "The system"; nearest: wp/store-index'),
    ("[[spot: catalog-source#30-60]]", 'spot not shown: no "catalog-source#30-60" in "The system"'),
    ("[[morph: spiral]]", 'morph not shown: no form "spiral"; the forms are table, flow, hub ID, stack, timeline and zoom'),
    ("[[morph: hub]]", "morph not shown: a hub needs the entity at its centre: [[morph: hub ID]]"),
    ("[[morph: hub catalog#steps]]", 'morph not shown: "catalog#steps" is a part, and morph takes an entity'),
    ("[[open: store]]", 'open not shown: "store" is not a live page'),
    ("[[open: catalog uc/UC-05]]", 'open not shown: a route starts with a slash, as /uc/UC-05; "uc/UC-05" does not'),
    ("[[click: catalog]]", 'click not shown: "catalog" is a whole page; name a part of it'),
    ("[[click: wp/store-index]]", 'click not shown: "wp/store-index" is not a part of a live page'),
    ("[[turn: catalog]]", "turn not shown: it needs the route of the face to show"),
    ("[[grow: store | Store]]", 'grow not shown: "store" is already in "The system"; use [[go: store]] or [[spot: store]]'),
    ("[[grow: new-part]]", "grow not shown: it needs the new entity's name"),
    ("[[grow: x | X | from nowhere]]", 'grow not shown: no "nowhere" in "The system"'),
    ("[[time: 2025]]", 'time not shown: "The system" has no time axis; give its world file "times"'),
    ("[[compare: store]]", "compare not shown: it takes two keys, the before and the after"),
    ("[[note: store | ]]", "note not shown: it needs its words"),
    ("[[morph]]", "morph not shown: write it as [[morph: table | flow | hub ID | stack | timeline | zoom]]"),
    ("[[fly Nowhere: store]]", 'fly not shown: "Nowhere" is not a world board; the world boards are "The system"'),
])
def test_a_key_or_form_the_world_lacks_refuses_the_tag_and_makes_no_frame(tmp_path, code, tag, want):
    call = _call(tmp_path, code)
    call.split_reply(WORLD + f"{tag} The words still play.")
    assert len(call.board.problems) == 1 and call.board.problems[0].startswith(want), call.board.problems
    assert _moves(call) == [] and "scene" not in call.board.items[0]


def test_a_grown_entity_is_a_key_from_then_on_and_grows_once(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "[[grow: drafts | Slack drafts | from skills]] A new part. [[spot: drafts]] Here it is. "
                     "[[grow: catalog]] The catalog. [[grow: catalog]] Again.")
    assert call.board.problems == ['grow not shown: "catalog" is already in "The system"; use [[go: catalog]] or [[spot: catalog]]']
    assert _frames(call)[1] == (["node:drafts"], {"spot": ["node:drafts"]})


def test_a_world_tag_with_no_world_is_refused_and_a_note_stays_the_conversations(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply("[[morph: flow]] A sentence. [[note: store | a pinned note]] Another.")
    assert call.board.problems == ["morph not shown: no world board has been shown yet; "
                                   "show one first with [[show world: world.json | title]]"]
    assert [e["text"] for e in call.entries if e["who"] == "note"] == ["store | a pinned note"]


def test_a_plain_note_after_a_world_is_still_the_conversations(tmp_path, code):
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "The system. [[note: Ask me about the store later]] Fine.")
    assert call.board.problems == []
    assert [e["text"] for e in call.entries if e["who"] == "note"] == ["Ask me about the store later"]


# --- today's tags are unchanged --------------------------------------------------------------------------------------


def test_a_depth_board_beside_a_world_keeps_its_go_spot_and_trace(tmp_path, monkeypatch):
    code = depth_project(tmp_path / "code", monkeypatch)
    world_project(code, monkeypatch)
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "The system. [[show depth: docs/tour/depth.json | The tour]] The house. [[go: kitchen]] "
                     "The kitchen. [[spot: oven]] The oven. [[trace: kitchen > oven]] Heat. [[go: store]] Back to the store.")
    assert call.board.problems == []
    (depth,) = [i for i in call.board.items if i["kind"] == "depth"]
    assert [(f["focus"], f.get("att")) for f in depth["scene"]["frames"][1:-1]] == [
        (["node:kitchen"], None), (["node:oven"], {"spot": ["node:oven"]}),
        (["node:kitchen", "node:oven"], {"trace": ["node:kitchen", "node:oven"]})]
    assert _frames(call) == [(["node:store"], None)]  # the store is the world's: the go flies the world


def test_a_go_on_a_depth_board_that_lacks_the_id_is_refused_as_before_when_no_world_holds_it(tmp_path, monkeypatch):
    code = depth_project(tmp_path / "code", monkeypatch)
    world_project(code, monkeypatch)
    call = _call(tmp_path, code)
    call.split_reply(WORLD + "The system. [[show depth: docs/tour/depth.json | The tour]] The house. [[go: kitchn]] The kitchen.")
    assert len(call.board.problems) == 1 and call.board.problems[0].startswith('go not shown: no node "kitchn" in "The tour"')


def test_the_guides_catalog_tour_runs_on_the_world_with_no_board_line(tmp_path, code):
    """The worked tour in references/boards.md ("World"), both answers, on the fixture world (the same entity ids)."""
    text = (talk.SKILL_DIR / "references" / "boards.md").read_text()
    section = text[text.index("## World"):text.index("## Page")]
    tour = section[section.index("    [[show world:"):]
    answers = [" ".join(ln.strip() for ln in block.splitlines()) for block in tour.strip().split("\n\n")]
    assert len(answers) == 2
    call = _call(tmp_path, code)
    for answer in answers:
        call.board.begin_reply()
        shown = call.split_reply(answer.replace("docs/tour/world.json", "tour/world.json"))
        assert call.board.problems == [], call.board.problems
        assert stage_rule_breaks(call, shown) == []
    guide = (talk.SKILL_DIR / "SKILL.md").read_text()
    assert "One world for the whole call" in guide and "`[[show world: docs/tour/world.json \\| The system]]`" in guide


def test_the_engines_page_reader_adds_the_landmarks_of_a_page_with_no_data_part(code, monkeypatch):
    import sys
    reader = SimpleNamespace(parts=lambda path: [{"key": "main", "name": "Main"}, {"key": "tabs", "name": "Tabs"}])
    monkeypatch.setitem(sys.modules, "webcompanion.canvas.world_pages", reader)
    import webcompanion.canvas as canvas_pkg
    monkeypatch.setattr(canvas_pkg, "world_pages", reader, raising=False)
    keys = [p["key"] for p in model.parse_source("world:tour/world.json", code)["parts"]]
    assert "catalog#main" in keys and keys.count("catalog#tabs") == 1
