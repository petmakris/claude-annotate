"""A depth board: a canvas manifest with a `depth` key, built into a page the stage shows in an iframe and steers
with camera messages. The engine (skills/canvas) is another batch's; until it accepts the key these tests stand in a
fake check and build that copy the stub page, and with the real engine they run on the real one."""
import json
import shutil
from pathlib import Path

import pytest

from webcompanion.canvas import canvas
from skills.stage import model, scene
from skills.stage.tests.test_stage import fake  # noqa: F401  (the daemon, faked, for the show tests)
from skills.stage import stage

FIXTURES = Path(__file__).parent / "fixtures"
MINI = Path(__file__).parents[2] / "canvas" / "tests" / "fixtures" / "depth-mini.json"
STUB = FIXTURES / "depth_stub.html"
MANIFEST = "docs/tour/depth.json"


def project(tmp_path, monkeypatch):
    """A project folder holding the house-tour manifest under docs/tour/. When the canvas engine does not know the
    `depth` key yet, check and build are replaced by ones that copy the stub page, so the stage's side is tested alone."""
    folder = tmp_path / "docs" / "tour"
    folder.mkdir(parents=True)
    shutil.copy(MINI, folder / "depth.json")
    if canvas.check(json.loads(MINI.read_text()), MINI.parent):
        def build(manifest, out):
            out.mkdir(parents=True, exist_ok=True)
            shutil.copy(STUB, out / "index.html")
            return out / "index.html"
        monkeypatch.setattr(canvas, "check", lambda m, base=None: [] if isinstance(m.get("depth"), dict) else ["groups: a non-empty list is required."])
        monkeypatch.setattr(canvas, "build", build)
    return tmp_path


def test_a_depth_source_builds_the_page_and_lists_its_nodes(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    src = model.parse_source("depth:" + MANIFEST, root)
    assert (src["type"], src["format"], src["spec"], src["file"]) == ("inline", "depth", MANIFEST, "index.html")
    assert src["dir"] == "docs/tour/depth.built" and (root / src["dir"] / "index.html").is_file()
    assert src["title"] == "A house tour: what is sound and what is not"
    assert [n["id"] for n in src["nodes"]][:3] == ["tour", "kitchen", "oven"] and len(src["nodes"]) == 9
    assert src["nodes"][0]["parent"] is None and src["rev"] > 0
    assert len(json.dumps(src)) < 6000  # the outline, never the page


@pytest.mark.parametrize("where, want", [
    ("depth:docs/none.json", "no such depth manifest in the project: docs/none.json"),
    ("depth:../outside.json", "outside"),
    ("depth:", "expected depth:<path to a depth manifest"),
])
def test_a_depth_source_is_refused_with_the_reason(tmp_path, monkeypatch, where, want):
    root = project(tmp_path, monkeypatch)
    with pytest.raises(model.SourceError, match=__import__("re").escape(want)):
        model.parse_source(where, root)


def test_a_manifest_that_is_not_json_or_has_no_depth_or_fails_the_check_is_refused(tmp_path, monkeypatch):
    root = project(tmp_path, monkeypatch)
    path = root / MANIFEST
    path.write_text("{nope")
    with pytest.raises(model.SourceError, match="depth:docs/tour/depth.json: not JSON"):
        model.parse_source("depth:" + MANIFEST, root)
    path.write_text(json.dumps({"title": "T", "groups": []}))
    with pytest.raises(model.SourceError, match="has no depth key"):
        model.parse_source("depth:" + MANIFEST, root)
    path.write_text(json.dumps({"title": "T", "depth": {"root": {"id": "a"}}}))
    monkeypatch.setattr(canvas, "check", lambda m, base=None: ["depth.root.title: a string is required."] * 5)
    with pytest.raises(model.SourceError, match=r"depth.root.title: a string is required\.; .*; .* \(and 2 more\)"):
        model.parse_source("depth:" + MANIFEST, root)


def test_a_depth_model_keys_every_node_with_its_parents_and_never_hides(tmp_path, monkeypatch):
    src = model.parse_source("depth:" + MANIFEST, project(tmp_path, monkeypatch))
    m = model.depth_model(src)
    assert m.kind == "depth" and m.can_hide is False
    assert m.keys == [f"node:{n['id']}" for n in src["nodes"]] and m.order == m.keys
    assert m.up["node:oven"] == ["node:kitchen"] and "node:tour" not in m.up
    assert m.down["node:kitchen"] == ["node:oven", "node:sink"]
    assert m.names["oven-fan"] == "node:oven-fan"
    assert m.names[scene.fold(src["nodes"][2]["title"])] == "node:oven"


def test_showing_a_depth_board_mounts_its_built_folder_and_the_cli_gives_it_no_steps(fake, tmp_path, monkeypatch):  # noqa: F811
    root = project(tmp_path, monkeypatch)
    assert stage.main(["show", "tour", "depth:" + MANIFEST, "--cwd", str(root)]) == 0
    view = fake.items["view:tour"]
    assert view["source"]["format"] == "depth" and view["title"] == "A house tour: what is sound and what is not"
    assert fake.mounts[view["source"]["mount"]] == str((root / "docs" / "tour" / "depth.built").resolve())
    assert "scene" not in view  # a document read by zooming has no Back and Next of its own


def test_the_cli_refuses_a_bad_depth_manifest_with_exit_2(fake, tmp_path, capsys, monkeypatch):  # noqa: F811
    root = project(tmp_path, monkeypatch)
    assert stage.main(["show", "tour", "depth:docs/nothing.json", "--cwd", str(root)]) == 2
    assert "no such depth manifest" in capsys.readouterr().err
