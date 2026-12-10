"""tools/depth_doc_check.py on the invented house-tour fixture and on broken copies of it."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("depth_doc_check", REPO / "tools" / "depth_doc_check.py")
ddc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ddc)

FIXTURE = Path(__file__).parent / "fixtures" / "depth-mini.json"
SOURCE_TEXT = "Report, 3 May.\nThe inspector wrote: \"Not an issue;\n   the lawn is fine.\" Signed.\n"


@pytest.fixture()
def doc() -> dict:
    return json.loads(FIXTURE.read_text())


@pytest.fixture()
def src(tmp_path: Path) -> Path:
    p = tmp_path / "source.txt"
    p.write_text(SOURCE_TEXT)
    return p


def _find(d: dict, id_: str) -> dict:
    return next(n for n, _, _ in ddc.nodes(d["depth"]["root"]) if n["id"] == id_)


def test_the_fixture_passes_and_reports_its_rollup(doc, src):
    errs, info = ddc.check(doc, [src], (4, 6))
    assert errs == []
    assert info["layers"] == 4 and info["rollup"] == "open" and info["open"] == 1


def test_a_quote_may_wrap_lines_in_its_source_and_an_ellipsis_splits_it(doc, tmp_path):
    p = tmp_path / "s.txt"
    p.write_text("Not an issue; the lawn\n   is fine, said the inspector, on the whole.\n")
    _find(doc, "garden")["body"][0]["text"] = "Not an issue; the lawn is fine"
    assert ddc.check(doc, [p], (4, 6))[0] == []
    _find(doc, "garden")["body"][0]["text"] = "Not an issue ... on the whole."
    assert ddc.check(doc, [p], (4, 6))[0] == []
    _find(doc, "garden")["body"][0]["text"] = "on the whole ... Not an issue"
    assert any("quote not found" in e for e in ddc.check(doc, [p], (4, 6))[0])


def test_a_quote_that_is_not_in_the_sources_is_refused(doc, src):
    _find(doc, "garden")["body"][0]["text"] = "The lawn is perfect."
    assert any("garden: quote not found verbatim" in e for e in ddc.check(doc, [src], (4, 6))[0])


def test_a_leaf_with_no_proof_and_an_open_leaf_that_hides_what_is_missing(doc, src):
    _find(doc, "shed")["body"] = [{"kind": "text", "text": "Dry."}]
    _find(doc, "oven-fan")["summary"] = "The fan was looked at."
    errs = ddc.check(doc, [src], (4, 6))[0]
    assert any(e.startswith("shed: a leaf with no proof") for e in errs)
    assert any(e.startswith("oven-fan: an open leaf must say") for e in errs)


def test_a_figure_without_src_is_no_proof(doc, src):
    _find(doc, "shed")["body"][0].pop("src", None)
    assert any(e.startswith("shed: a leaf with no proof") for e in ddc.check(doc, [src], (4, 6))[0])


def test_ids_refs_fanout_tones_and_layers(doc, src):
    twin = copy.deepcopy(doc)
    _find(twin, "shed")["id"] = "garden"
    assert any("garden: id used twice" in e for e in ddc.check(twin, [src], (4, 6))[0])
    bad = copy.deepcopy(doc)
    _find(bad, "pantry")["refs"] = ["nowhere"]
    _find(bad, "kitchen")["tone"] = "ok"
    _find(bad, "kitchen")["children"].pop()
    errs = ddc.check(bad, [src], (4, 6))[0]
    assert any("refs names no node: nowhere" in e for e in errs)
    assert any("kitchen: a tone on a container" in e for e in errs)
    assert any("kitchen: 1 children" in e for e in errs)
    assert any("4 node layers" in e for e in ddc.check(doc, [src], (5, 6))[0])


def test_the_cli_exits_one_on_a_problem_and_zero_on_a_clean_document(doc, src, tmp_path, capsys):
    path = tmp_path / "d.json"
    path.write_text(json.dumps(doc))
    assert ddc.main([str(path), "--quotes", str(src)]) == 0
    assert "ok: 4 node layers" in capsys.readouterr().out
    _find(doc, "garden")["body"][0]["text"] = "invented"
    path.write_text(json.dumps(doc))
    assert ddc.main([str(path), "--quotes", str(src)]) == 1
