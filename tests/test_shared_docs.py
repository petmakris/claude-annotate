"""The guides two plugins both need are copied into each, because a plugin installed alone has no sibling folder to
read; the copies are byte-identical to their one canonical file, so they never drift."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "plugins"

# canonical file -> where a plugin carries a copy
COPIES = {
    ROOT / "docs" / "vz.md": [P / "talk" / "docs" / "vz.md", P / "pages" / "docs" / "vz.md",
                              P / "claude-ide-review" / "docs" / "vz.md"],
    P / "pages" / "skills" / "annotate" / "references" / "block-kinds" / "sequence.md":
        [P / "talk" / "docs" / "block-kinds" / "sequence.md"],
    P / "pages" / "skills" / "annotate" / "references" / "block-kinds" / "flowchart.md":
        [P / "talk" / "docs" / "block-kinds" / "flowchart.md"],
    P / "pages" / "skills" / "canvas" / "references" / "depth-contract.md": [P / "talk" / "docs" / "depth-contract.md"],
}


def test_every_copy_of_a_guide_is_the_canonical_file():
    drifted = []
    for canonical, copies in COPIES.items():
        for copy in copies:
            if not copy.is_file() or copy.read_bytes() != canonical.read_bytes():
                drifted.append(f"cp {canonical.relative_to(ROOT)} {copy.relative_to(ROOT)}")
    assert not drifted, "a copied guide differs from its canonical file; run:\n" + "\n".join(drifted)
