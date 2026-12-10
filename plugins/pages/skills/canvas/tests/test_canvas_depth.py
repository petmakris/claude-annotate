"""The depth format's shared helpers, on the invented fixture every batch uses."""
from __future__ import annotations

import json
from pathlib import Path

from webcompanion.canvas import depth

FIXTURE = Path(__file__).parent / "fixtures" / "depth-mini.json"


def _root() -> dict:
    return json.loads(FIXTURE.read_text())["depth"]["root"]


def test_outline_index_lists_every_node_in_preorder_with_parent_depth_and_leaf():
    rows = depth.outline_index(_root())
    assert [r["id"] for r in rows] == ["tour", "kitchen", "oven", "oven-door", "oven-fan", "sink", "pantry", "garden", "shed"]
    by = {r["id"]: r for r in rows}
    assert by["tour"]["parent"] is None and by["tour"]["depth"] == 0 and not by["tour"]["leaf"]
    assert by["oven-fan"]["parent"] == "oven" and by["oven-fan"]["depth"] == 3 and by["oven-fan"]["leaf"]
    assert by["oven-fan"]["tone"] == "open" and by["sink"]["tone"] == "neutral"
    assert set(rows[0]) == {"id", "title", "summary", "parent", "depth", "leaf", "tone"}


def test_the_fixture_ids_are_valid_and_tones_known():
    rows = depth.outline_index(_root())
    assert all(depth.NODE_ID.match(r["id"]) for r in rows)
    assert all(r["tone"] in depth.DEPTH_TONES for r in rows)
    assert depth.check_depth(json.loads(FIXTURE.read_text())) == []
