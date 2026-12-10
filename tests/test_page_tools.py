"""plugins/pages/tools: depth_code.py, depth_doc_check.py and vz.py on the files a person really has."""
from __future__ import annotations

import importlib.util
import json
import re
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "plugins" / "pages" / "tools"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def dc(monkeypatch):
    mod = load("depth_code")
    # The painter needs node and Shiki: here each line is one token.
    monkeypatch.setattr(mod, "paint", lambda items: [[[[ln, "#e6edf3"]] for ln in i["text"].split("\n")] for i in items])
    return mod


def commit(folder, name, content, remote="git@example.org:acme/demo.git"):
    folder.mkdir()
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)
    for args in (["init", "-q"], ["remote", "add", "origin", remote], ["add", "."],
                 ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "one"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True, env=ENV)
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True, env=ENV, capture_output=True,
                          text=True).stdout.strip()


def plate_doc(repo, ref, path):
    block = {"kind": "code", "lang": "java", "from": {"repo": str(repo), "ref": ref, "path": path, "start": 1, "end": 2}}
    return {"depth": {"format": 2, "root": {"id": "top", "children": [{"id": "leaf", "plate": {"blocks": [block]}}]}}}, block


def test_the_code_on_a_format_2_leafs_plate_is_filled_and_verified(dc, tmp_path):
    ref = commit(tmp_path / "r", "A.java", b"one\ntwo\n")
    doc, block = plate_doc(tmp_path / "r", ref, "A.java")
    assert dc.verify(doc) == ["leaf.plate.blocks[0]: no baked lines (run fill)"]
    assert len(dc.fill(doc)) == 1
    assert dc.baked_text(block["lines"]) == ["one", "two"] and dc.verify(doc) == []
    block["lines"][1] = [["twice", "#fff"]]
    assert any(p.startswith("leaf.plate.blocks[0]: line 2 differs") for p in dc.verify(doc))


def test_a_source_file_that_is_not_utf8_is_still_baked(dc, tmp_path):
    ref = commit(tmp_path / "r", "A.java", b"caf\xe9\ntwo\n")
    doc, block = plate_doc(tmp_path / "r", ref, "A.java")
    dc.fill(doc)
    assert dc.baked_text(block["lines"])[1] == "two" and dc.verify(doc) == []


def test_the_link_to_a_file_with_a_space_or_a_hash_in_its_name_is_whole(dc, tmp_path):
    ref = commit(tmp_path / "r", "my docs/A#1.java", b"one\ntwo\n", remote="ssh://git@example.org:2222/acme/demo.git")
    doc, block = plate_doc(tmp_path / "r", ref, "my docs/A#1.java")
    dc.fill(doc)
    assert block["href"] == f"https://example.org/acme/demo/blob/{ref}/my%20docs/A%231.java#L1-L2"


def small_doc(**leaf):
    quote = {"kind": "quote", "text": "It is so.", "href": "https://example.org"}
    return {"depth": {"root": {"id": "top", "children": [{"id": "a", "body": [quote], **leaf}, {"id": "b", "body": [quote]}]}}}


def test_a_misspelt_tone_is_a_line_not_a_crash(tmp_path):
    src = tmp_path / "s.txt"
    src.write_text("It is so.")
    ddc = load("depth_doc_check")
    assert ddc.check(small_doc(), [src], (2, 2))[0] == []
    errs, _ = ddc.check(small_doc(tone="opne"), [src], (2, 2))
    assert len(errs) == 1 and errs[0].startswith("a: 'opne' is not a tone")


@pytest.mark.parametrize("empty", ["", " ... "])
def test_an_empty_quote_is_not_found_in_any_source(tmp_path, empty):
    src = tmp_path / "s.txt"
    src.write_text("It is so.")
    doc = small_doc(body=[{"kind": "quote", "text": empty, "href": "https://example.org"}])
    assert any("a: quote not found" in e for e in load("depth_doc_check").check(doc, [src], (2, 2))[0])


def test_a_quotes_file_that_is_missing_is_a_line_not_a_crash(tmp_path):
    errs, _ = load("depth_doc_check").check(small_doc(), [tmp_path / "gone.txt"], (2, 2))
    assert any("gone.txt: cannot be read" in e for e in errs)


MAP = {"title": "One map", "columns": ["Who", "What"],
       "boxes": [{"id": "a", "col": 0, "row": 0, "name": "A"}, {"id": "b", "col": 1, "row": 0, "name": "B"}],
       "arrows": [{"from": "a", "to": "b"}]}


def vz(*args):
    return subprocess.run([sys.executable, str(TOOLS / "vz.py"), *map(str, args)], capture_output=True, text=True)


def test_a_spec_with_a_long_file_name_is_drawn(tmp_path):
    spec = tmp_path / ("the-whole-request-path-from-the-browser-to-the-database" + ".json")
    spec.write_text(json.dumps(MAP))
    r = vz("svg", spec)
    assert r.returncode == 0 and r.stdout.startswith("<svg"), r.stderr


def test_a_spec_that_is_missing_or_not_json_is_one_line(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    for f in (bad, tmp_path / "gone.json"):
        r = vz("svg", f)
        assert r.returncode == 1 and len(r.stderr.splitlines()) == 1 and f.name in r.stderr


def test_no_guide_starts_vz_with_a_plain_python():
    """vz.py imports the webcompanion package, which only uv gives it."""
    repo = TOOLS.parents[2]
    guides = [f for top in ("docs", "plugins") for f in (repo / top).rglob("*.md")
              if not {"node_modules", "superpowers"} & set(f.relative_to(repo).parts)]
    wrong = [f"{f.relative_to(repo)}: {ln.strip()}" for f in guides for ln in f.read_text(encoding="utf-8").splitlines()
             if re.search(r"python3?\s+\S*vz\.py", ln)]
    assert guides and wrong == []
