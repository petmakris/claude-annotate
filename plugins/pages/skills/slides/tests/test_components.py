"""framework/deck.css COMPONENTS section: theme-neutral, documented, and shown in the gallery template."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
CSS = (SKILL / "framework" / "deck.css").read_text()
JS = (SKILL / "framework" / "deck.js").read_text()
DOC = (SKILL / "references" / "components.md").read_text()
GALLERY = SKILL / "templates" / "component-gallery.html"
INLINE = SKILL / "framework" / "inline.py"

MARK = "COMPONENTS (framework 3.9.0)"
# built from pieces so this file passes the same scan it runs
FORBIDDEN = re.compile("|".join(["evo" + "oq", "atl" + "as", "wp" + "-", "confi" + "dential", "6A4D" + "FC", "seg" + "oe"]), re.I)


def components_css():
    assert MARK in CSS, "deck.css has no marked COMPONENTS section"
    return CSS[CSS.index(MARK):]


def classes(text):
    return set(re.findall(r"\.([a-z][a-z0-9-]*)", re.sub(r"/\*.*?\*/", "", text, flags=re.S)))


def documented():
    section = DOC[DOC.index("## Visual components"):]
    heads = re.findall(r"^### (.+)$", section, re.M)
    return [c for h in heads for c in re.findall(r"`\.([a-z][a-z0-9-]*)`", h)]


def test_components_section_is_marked_and_the_version_is_bumped():
    components_css()
    major, minor, _ = (int(x) for x in (SKILL / "framework" / "VERSION").read_text().strip().split("."))
    assert (major, minor) >= (3, 9)


def test_every_documented_component_is_defined_in_the_css():
    defined = classes(components_css())
    names = documented()
    assert len(names) >= 20
    assert [n for n in names if n not in defined] == []


def test_public_files_name_no_company_product_or_brand_colour():
    for label, text in [("deck.css", CSS), ("deck.js", JS), ("components.md", DOC), ("gallery", GALLERY.read_text())]:
        assert not FORBIDDEN.search(text), f"{label}: {FORBIDDEN.search(text).group(0)}"


def test_components_use_tokens_not_colour_literals():
    css = re.sub(r"/\*.*?\*/", "", components_css(), flags=re.S)
    literals = {h.lower() for h in re.findall(r"#[0-9a-fA-F]{3,8}\b", css)}
    assert literals <= {"#fff"}, literals


def heads(text):
    """The first compound class of every selector: what a rule is about, ignoring descendants."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    out = set()
    for sel in re.findall(r"([^{}]+)\{", text):
        for part in sel.split(","):
            m = re.match(r"\s*(?:body\.present\s+|body:not\(\.present\)\s+)?\.([a-z][a-z0-9-]*)", part)
            if m:
                out.add(m.group(1))
    return out


def test_components_do_not_take_over_a_class_the_older_framework_owns():
    older = heads(CSS[:CSS.index(MARK)])
    assert heads(components_css()) & older == set()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_deck_js_still_parses():
    subprocess.run(["node", "--check", str(SKILL / "framework" / "deck.js")], check=True)


def test_gallery_shows_every_component_and_builds_with_the_default_theme(tmp_path):
    html = GALLERY.read_text()
    used = set()
    for m in re.findall(r'class="([^"]+)"', html):
        used.update(m.split())
    top = [n for n in documented()]
    assert [n for n in top if n not in used] == [], "components the gallery never shows"
    assert html.count("<section") >= 12
    assert "frag" in used and "data-frag" in html
    deck = tmp_path / "2026.01.01-gallery" / "2026.01.01-gallery.html"
    deck.parent.mkdir()
    shutil.copyfile(GALLERY, deck)
    done = subprocess.run([sys.executable, str(INLINE), str(deck), "--theme", "default"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    built = deck.read_text()
    assert MARK in built and "snapshot v3.9" in built
