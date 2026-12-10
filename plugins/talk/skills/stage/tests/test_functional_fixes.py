"""Guards of functional defects found in a sweep of the stage's Python side (10 December 2026): names the scene
compiler reads, Mermaid it must not drop, a change board's line numbers, a step's source lines, the file watcher."""
from __future__ import annotations

import json
import os
import subprocess
import time

import pytest

from skills.stage import model, scene, stage
from skills.stage.tests.test_compare import flat


def flow(*labels):
    ids = [f"n{i}" for i in range(len(labels))]
    return scene.flowchart_spec_model({"nodes": [{"id": i, "label": lb} for i, lb in zip(ids, labels)], "edges": []})


@pytest.mark.parametrize("label", ["Step Functions", "Node pool", "Box office", "Bar code reader", "Part list"])
def test_a_label_that_starts_with_the_word_for_a_part_is_that_parts_name(label):
    assert scene.resolve(flow("Queue", label), label, "T") == (["node:n1"], None)
    assert scene.resolve(flow("Queue", label), "node n0", "T") == (["node:n0"], None)


@pytest.mark.parametrize("target", ["cell ² / 1", "cell 1 / ²", "column ²", "row ²"])
def test_a_superscript_is_text_not_a_row_number(target):
    m = scene.tables_model([{"header": ["Unit", "²"], "rows": [["²", "x"], ["m", "y"]]}])
    keys, _ = scene.resolve(m, target, "T")
    assert keys == {"cell ² / 1": ["cell#1.1"], "cell 1 / ²": ["cell#1.2"], "column ²": ["col#2"], "row ²": ["row#1"]}[target]


def test_a_mermaid_part_named_like_a_directive_keeps_its_arrows():
    ends = lambda body: [(e["from"], e["to"]) for e in scene.mermaid_spec(body)["edges"]]  # noqa: E731
    assert ends("stateDiagram-v2\n  [*] --> NotEmpty\n  NotEmpty --> Notes\n  note right of Notes : kept out\n"
                "  Notes --> Done") == [("NotEmpty", "Notes"), ("Notes", "Done")]
    assert ends("graph TD\n  direction LR\n  Click[A click] --> Style[Pick a style]\n  Style --> Subgraphs\n  Subgraphs --> Class\n"
                "  style Style fill:#f9f\n  class Style hot\n  click Style \"https://example.org\"") \
        == [("Click", "Style"), ("Style", "Subgraphs"), ("Subgraphs", "Class")]
    seq = scene.mermaid_sequence_spec("sequenceDiagram\n  title: The flow\n  TitleService->>B: asks")
    assert seq["title"] == "The flow" and [(s["from"], s["to"]) for s in seq["steps"]] == [("TitleService", "B")]


def test_a_mermaid_link_label_written_without_spaces_is_a_label_not_a_part():
    spec = scene.mermaid_spec("graph LR\n  A--yes-->B\n  A-.no.->C\n  B==ναι==>D\n  A --- E --> F\n  A --o G")
    assert [n["id"] for n in spec["nodes"]][:4] == ["A", "B", "C", "D"] and "yes" not in {n["id"] for n in spec["nodes"]}
    assert [(e["from"], e["to"], e.get("label")) for e in spec["edges"]][:5] \
        == [("A", "B", "yes"), ("A", "C", "no"), ("B", "D", "ναι"), ("A", "E", None), ("E", "F", None)]


def test_a_compare_row_brings_the_actor_of_its_before_step_too():
    m = scene.sequence_model(flat())
    built, _ = scene.compile_scene(m, [[scene.Verb("focus", keys=["step:b4"])], [scene.Verb("next")]], "T")
    stepped, _ = scene.compile_scene(m, [[scene.Verb("+", keys=["step:b4"])]], "T")
    # the client the PR removes makes the before side's call in this row: its card shows with it
    assert {"actor:cl", "actor:sm", "actor:rc"} <= set(stepped["frames"][1]["show"])
    assert built["frames"][0]["show"] == [] or "step:b4" in built["frames"][0]["show"]


def test_greek_words_too_common_to_name_a_part_light_none():
    m = scene.sequence_model({"actors": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}], "steps": [
        {"id": f"s{i}", "from": "a", "to": "b", "label": lb} for i, lb in
        enumerate(["Μετά την πληρωμή", "Αίτηση στη βάση", "Απάντηση από τη βάση", "Τέλος"])]})
    sentence = "Η αίτηση έρχεται μετά την εγγραφή."
    assert [p for p, names in scene.part_names(m).items()
            if scene.names_part(scene._words(sentence, short=True), names, scene.distinctive(m).get(p, frozenset()))] == ["step:s1"]


def test_a_sub_two_nodes_of_a_graph_share_names_neither():
    spec = {"nodes": [{"id": "a", "label": "Cart", "sub": "service"}, {"id": "b", "label": "Pricer", "sub": "service"},
                      {"id": "c", "label": "Ledger", "sub": "archive"}],
            "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}]}
    names = scene.graph_model(spec).names
    assert "service" not in names and names["archive"] == "node:c" and names["cart"] == "node:a"


@pytest.mark.parametrize("captions", ["asks", ["asks"], {"route": {"1": "asks"}}, {"route": "asks"}, {"route": ["asks"]}])
def test_a_maps_captions_of_another_shape_are_left_out_never_a_crash(captions):
    spec = {"columns": ["A", "B"], "boxes": [{"id": "a", "name": "Cart", "col": 0, "row": 0}, {"id": "b", "name": "Till", "col": 1, "row": 0}],
            "arrows": [{"from": "a", "to": "b", "layer": "route", "r": 1}], "captions": captions}
    assert scene.map_model(model.visual_source("map", json.dumps(spec))["spec"]).order == ["box:a", "box:b", "route:1"]


# -- a change board and a step's source lines ---------------------------------------------------------

def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.org", *args], check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    return tmp_path


def changed(repo, before: bytes, after: bytes):
    (repo / "f.txt").write_bytes(before)
    git(repo, "add", "f.txt")
    git(repo, "commit", "-qm", "start")
    (repo / "f.txt").write_bytes(after)
    src = model.change_source(repo, "f.txt")
    return [(r["op"], r["old"], r["new"], r["text"]) for h in src["hunks"] for r in h["lines"]]


def test_a_change_keeps_its_numbers_when_git_leaves_the_blank_off_empty_lines(repo):
    git(repo, "config", "diff.suppressBlankEmpty", "true")
    rows = changed(repo, b"a\n\nold\n", b"a\n\nnew\n")
    assert rows == [(" ", 1, 1, "a"), (" ", 2, 2, ""), ("-", 3, None, "old"), ("+", None, 3, "new")]


def test_a_lone_carriage_return_inside_a_line_makes_no_line_of_its_own(repo):
    rows = changed(repo, b"a\r-b\nc\nold\n", b"a\r-b\nc\nnew\n")
    assert rows == [(" ", 1, 1, "a\r-b"), (" ", 2, 2, "c"), ("-", 3, None, "old"), ("+", None, 3, "new")]


def test_a_ref_to_a_minified_file_drops_its_popup_not_the_board(tmp_path):
    (tmp_path / "app.min.js").write_text("x" * 3_000_000 + "\n")
    spec = {"actors": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
            "steps": [{"id": "s1", "from": "a", "to": "b", "arrow": "request", "label": "asks", "ref": "app.min.js:1"}]}
    src = model.visual_source("sequence", json.dumps(spec), root=tmp_path)
    assert "refs" not in src and "step s1: ref app.min.js:1 is not shown" in src["note"]


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads every file")
def test_a_ref_to_a_file_that_cannot_be_read_is_a_problem_not_a_crash(tmp_path):
    (tmp_path / "a.py").write_text("x\n")
    (tmp_path / "a.py").chmod(0)
    refs, problems = model.step_refs({"steps": [{"id": "s1", "ref": "a.py:1"}]}, tmp_path)
    assert refs == {} and problems == ["step s1: ref a.py:1 cannot be read (PermissionError)"]


# -- the file watcher -----------------------------------------------------------------------------------

@pytest.fixture
def pid_file(tmp_path, monkeypatch):
    monkeypatch.setattr(stage.tempfile, "gettempdir", lambda: str(tmp_path))
    return stage._pid_file("s1")


def test_a_pid_file_left_by_a_dead_watcher_is_not_a_running_one_when_its_pid_is_used_again(pid_file):
    pid_file.write_text(str(os.getpid()))  # some other program's pid by now
    assert stage.watch_running("s1")
    old = time.time() - 3600
    os.utime(pid_file, (old, old))
    assert not stage.watch_running("s1")


def test_a_watcher_keeps_its_file_fresh_and_gives_way_to_one_that_took_over(pid_file, monkeypatch):
    monkeypatch.setattr(stage, "_live_rows", lambda cwd: [{"sid": "s1"}])
    monkeypatch.setattr(stage, "tick", lambda cwd, sid: [])
    beats, clock = [], iter(range(0, 1000, 10))

    def sleep(_):
        beats.append(stage.watch_running("s1"))
        if len(beats) == 3:
            pid_file.write_text("999999")
        else:
            os.utime(pid_file, (0, 0))

    assert stage.watch("/x", "s1", interval=0, alive_every=5, sleep=sleep, clock=lambda: next(clock)) == 0
    assert beats == [True, True, True] and pid_file.read_text() == "999999"
