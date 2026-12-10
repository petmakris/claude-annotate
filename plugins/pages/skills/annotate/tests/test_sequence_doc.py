"""The sequence block kind's reference says a before/after board takes an outcome."""
from pathlib import Path

SEQUENCE_MD = Path(__file__).resolve().parents[1] / "references" / "block-kinds" / "sequence.md"


def test_the_reference_lets_a_before_and_after_sequence_take_an_outcome():
    text = SEQUENCE_MD.read_text()
    assert "outcome" in text.split("## Before and after")[1]
    assert "`phases`, `groups`, `outcome` and `captions` are refused" not in text
