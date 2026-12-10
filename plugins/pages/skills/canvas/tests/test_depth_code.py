"""tools/depth_code.py: fill a depth document's code blocks from git, and verify them again. Generic fixtures only."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("depth_code", REPO / "tools" / "depth_code.py")
dc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dc)

SHIKI = shutil.which("node") is not None and (REPO / "tools" / "shiki" / "node_modules" / "shiki").exists()
needs_shiki = pytest.mark.skipif(not SHIKI, reason="node or tools/shiki/node_modules is absent (cd tools/shiki && npm ci)")

SOURCE = "package demo;\n\nimport java.util.List;\nimport java.util.Map;\n\npublic class Demo {\n    int x = 1;\n}\n"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> tuple[Path, str]:
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "src" / "Demo.java").write_text(SOURCE)
    _git(r, "init", "-q")
    _git(r, "remote", "add", "origin", "git@github.com:acme/demo.git")
    _git(r, "-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    _git(r, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "one")
    return r, _git(r, "rev-parse", "HEAD")


def _manifest(repo_dir: Path, ref: str, **src) -> dict:
    frm = {"repo": str(repo_dir), "ref": ref, "path": "src/Demo.java", "start": 3, "end": 4} | src
    return {"depth": {"root": {"id": "top", "children": [
        {"id": "a", "body": [{"kind": "code", "lang": "java", "from": frm}]},
        {"id": "b", "body": [{"kind": "text", "text": "x"}]}]}}}


def _code(m: dict) -> dict:
    return m["depth"]["root"]["children"][0]["body"][0]


@needs_shiki
def test_fill_bakes_lines_start_highlight_and_href(repo):
    r, ref = repo
    m = _manifest(r, ref, hl=["4"])
    report = dc.fill(m)
    c = _code(m)
    assert dc.baked_text(c["lines"]) == ["import java.util.List;", "import java.util.Map;"]
    assert c["start"] == 3
    assert c["lines"][1]["hl"] is True and isinstance(c["lines"][0], list)
    assert all(isinstance(t[1], str) and t[1].startswith("#") for t in c["lines"][0])
    assert c["href"] == f"https://github.com/acme/demo/blob/{ref}/src/Demo.java#L3-L4"
    assert len(report) == 1 and "2 lines" in report[0]
    assert dc.verify(m) == []


@needs_shiki
def test_fill_keeps_a_set_href_and_skips_a_filled_block(repo):
    r, ref = repo
    m = _manifest(r, ref)
    _code(m)["href"] = "https://example.com/mine"
    dc.fill(m)
    assert _code(m)["href"] == "https://example.com/mine"
    assert dc.fill(m) == []


def test_fill_fails_when_the_range_is_outside_the_file(repo):
    r, ref = repo
    with pytest.raises(dc.CodeError, match=r"a\.body\[0\].*has 8 lines"):
        dc.fill(_manifest(r, ref, end=99))


def test_fill_fails_for_a_missing_ref_and_a_missing_path(repo):
    r, ref = repo
    with pytest.raises(dc.CodeError, match="git -C"):
        dc.fill(_manifest(r, "deadbeef" * 5))
    with pytest.raises(dc.CodeError):
        dc.fill(_manifest(r, ref, path="src/Nope.java"))


def test_hl_accepts_numbers_ranges_and_refuses_junk():
    assert dc.hl_numbers(["12-13", 5]) == {5, 12, 13}
    assert dc.hl_numbers("1, 3-4") == {1, 3, 4}
    assert dc.hl_numbers(None) == set()
    with pytest.raises(dc.CodeError):
        dc.hl_numbers(["x"])


def test_https_url_from_ssh_and_https_remotes():
    assert dc.https_url("git@github.com:acme/demo.git") == "https://github.com/acme/demo"
    assert dc.https_url("https://github.com/acme/demo.git\n") == "https://github.com/acme/demo"
    assert dc.https_url("https://user@github.com/acme/demo") == "https://github.com/acme/demo"


def _baked(m: dict, texts: list[str], start=3) -> dict:
    c = _code(m)
    c["lines"] = [[[t, "#e6edf3"]] for t in texts]
    c["start"] = start
    return m


def test_verify_passes_for_the_files_own_lines_and_flags_an_edited_one(repo):
    r, ref = repo
    good = _baked(_manifest(r, ref), ["import java.util.List;", "import java.util.Map;"])
    assert dc.verify(good) == []
    bad = _baked(_manifest(r, ref), ["import java.util.List;", "import java.util.Set;"])
    problems = dc.verify(bad)
    assert len(problems) == 1 and "line 4 differs" in problems[0] and "Set" in problems[0]


def test_verify_flags_a_wrong_count_a_wrong_start_a_moved_highlight_and_missing_lines(repo):
    r, ref = repo
    assert "baked lines" in dc.verify(_baked(_manifest(r, ref), ["import java.util.List;"]))[0]
    assert any("start is 1" in p for p in dc.verify(_baked(_manifest(r, ref), ["import java.util.List;", "import java.util.Map;"], start=1)))
    hl = _baked(_manifest(r, ref, hl=[3]), ["import java.util.List;", "import java.util.Map;"])
    assert any("highlighted lines" in p for p in dc.verify(hl))
    assert "no baked lines" in dc.verify(_manifest(r, ref))[0]


def test_verify_with_no_from_block_is_not_a_pass():
    m = {"depth": {"root": {"id": "top", "body": [{"kind": "code", "lang": "java", "lines": [[["x", "#fff"]]]}]}}}
    assert "nothing to verify" in dc.verify(m)[0]


@needs_shiki
def test_cli_fill_then_verify_and_a_tampered_file(repo, tmp_path, capsys):
    r, ref = repo
    path = tmp_path / "doc.json"
    path.write_text(json.dumps(_manifest(r, ref)))
    assert dc.main(["fill", str(path)]) == 0
    assert dc.main(["verify", str(path)]) == 0
    doc = json.loads(path.read_text())
    _code(doc)["lines"][0] = [["import java.util.Edited;", "#e6edf3"]]
    path.write_text(json.dumps(doc))
    assert dc.main(["verify", str(path)]) == 1
    assert "differs" in capsys.readouterr().err
