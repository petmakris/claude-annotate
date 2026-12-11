"""bin/deck-canvas, without a browser: which slides a run captures, where a deck lives, its comments."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from webcompanion import api as wc

SKILL = Path(__file__).resolve().parent.parent


def load(path: Path, name: str):
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, str(path)))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def dc(monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    return load(SKILL / "bin" / "deck-canvas", "deck_canvas")


def shots(out: Path, *frames: str) -> None:
    (out / "shots").mkdir(parents=True, exist_ok=True)
    for f in frames:
        (out / "shots" / f"{f}.png").write_bytes(b"x")


THREE = [{"reveals": 0}] * 3


def test_a_changed_slide_left_out_with_slides_is_captured_by_the_next_run(dc, tmp_path):
    shots(tmp_path, "s01-00", "s02-00", "s03-00")
    before = {"outside": "o", "slides": [{"hash": h} for h in ("a", "b", "c")]}
    todo, hashes = dc.to_capture(tmp_path, THREE, ["a", "B", "C"], "o", before, {3}, False)
    assert (todo, hashes) == ({3}, ["a", "", "C"])
    later = {"outside": "o", "slides": [{"hash": h} for h in hashes]}
    assert dc.to_capture(tmp_path, THREE, ["a", "B", "C"], "o", later, None, False)[0] == {2}


def test_a_changed_style_is_not_forgotten_by_a_run_of_one_slide(dc, tmp_path):
    shots(tmp_path, "s01-00", "s02-00", "s03-00")
    before = {"outside": "o", "slides": [{"hash": h} for h in "abc"]}
    _, hashes = dc.to_capture(tmp_path, THREE, list("abc"), "O2", before, {1}, False)
    later = {"outside": "O2", "slides": [{"hash": h} for h in hashes]}
    assert dc.to_capture(tmp_path, THREE, list("abc"), "O2", later, None, False)[0] == {2, 3}


def test_a_slide_with_no_frames_is_captured_whatever_was_asked(dc, tmp_path):
    """A first run with --slides 2 left boards with no image, and the canvas build refused them."""
    assert dc.to_capture(tmp_path, THREE, list("abc"), "o", {}, {2}, False)[0] == {1, 2, 3}


def test_two_decks_named_in_greek_do_not_share_a_folder(dc):
    one, two = dc.slug("Παρουσίαση"), dc.slug("Σχέδιο")
    assert one != two and one.startswith("deck-") and one == dc.slug("Παρουσίαση")
    assert dc.slug("Q3 Review") == "q3-review"


def test_the_slide_lines_are_the_models_lines(dc):
    """A form feed or a line separator inside the text is not a new line to the HTML parser."""
    html = "<style>a</style>\f \n<section>one</section>\n<section>two</section>"
    model = {"slides": [{"line_start": 2, "line_end": 2}, {"line_start": 3, "line_end": 3}]}
    was, now = dc.fingerprints(html, model)[1], dc.fingerprints(html.replace("two", "2"), model)[1]
    assert was[0] == now[0] and was[1] != now[1]


@pytest.fixture
def commented(dc, tmp_path, monkeypatch):
    """A deck built into its own --out folder, with its canvas."""
    out = tmp_path / "out"
    out.mkdir()
    (out / "index.html").write_text('{"sid":"s1"}')
    monkeypatch.setattr(wc, "get_threads", lambda sid, kind=None: {})
    return out


def run(dc, monkeypatch, capsys, *argv) -> str:
    monkeypatch.setattr(sys, "argv", ["deck-canvas", *map(str, argv)])
    assert dc.main() == 0
    return capsys.readouterr().out


def test_the_comments_of_a_deck_built_with_out_are_read(dc, commented, tmp_path, monkeypatch, capsys):
    got = json.loads(run(dc, monkeypatch, capsys, "comments", "--out", commented, tmp_path / "deck.html"))
    assert got["sid"] == "s1"


def test_a_failed_export_does_not_pass_the_old_pdf_off_as_new(tmp_path, monkeypatch):
    mod = load(SKILL / "templates" / "export-pdf.py", "export_pdf")
    deck = tmp_path / "deck.html"
    deck.write_text("<html></html>")
    (tmp_path / "deck.pdf").write_bytes(b"old")
    monkeypatch.setattr(mod, "CHROME", shutil.which("false"))   # /usr/bin/false on macOS, /bin/false on Linux
    with pytest.raises(SystemExit):
        mod.to_pdf(deck)
