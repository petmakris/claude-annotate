"""What was drawn, what it cost and what was kept, worked out from a ledger of made-up money (design 15)."""
import pytest

from skills.icons import budget, budget_report
from skills.icons.tests.budget_kit import sample_ledger
from skills.icons.tests.kit import run, set_config


@pytest.fixture
def roll(env, monkeypatch):
    sample_ledger(env, monkeypatch)
    return budget_report.rollup()


def test_today_and_yesterday(roll):
    assert roll["today"] == {"images": 14, "usd": 0.966, "by_source": {"page": 8, "mealy-admin": 4, "billpod-admin": 2}}
    assert roll["yesterday"] == {"images": 12, "usd": 0.828}


def test_the_month_its_kept_and_the_price_of_a_kept_icon(roll):
    m = roll["month"]
    assert (m["month"], m["images"], m["usd"], m["kept"]) == ("2026-12", 208, 14.64, 31)
    assert round(m["per_kept"], 2) == 0.47
    assert m["retries_naming_usd"] == 0.288
    assert round(m["kept_usd"] + m["not_kept_usd"], 6) == 14.64
    assert round(m["kept_usd"], 2) == 2.18 and round(m["not_kept_usd"], 2) == 12.46


def test_cost_per_kept_icon_by_the_month_the_draw_was_made_in(roll):
    c = roll["cohorts"]
    assert (c["2026-12"]["images"], c["2026-12"]["usd"], c["2026-12"]["kept"]) == (208, 14.64, 31)
    assert (c["2026-11"]["images"], c["2026-11"]["usd"], c["2026-11"]["kept"], c["2026-11"]["per_kept"]) == (4, 13.9, 0, None)


def test_by_source_dollars_are_the_reserved_images_and_retries_and_naming_stand_apart(roll):
    s = roll["by_source"]
    assert {k: (v["images"], v["usd"], v["kept"], v["per_kept"], v["refused"]) for k, v in s.items()} == {
        "page": (96, 6.624, 18, 0.368, 1), "mealy-admin": (64, 4.416, 8, 0.552, 3),
        "billpod-admin": (40, 2.76, 5, 0.552, 0), "session": (8, 0.552, 0, None, 2)}
    assert roll["by_model"] == {"gemini-3.1-flash-image": {"images": 208, "usd": 14.352}}
    assert roll["by_style"]["clay"]["images"] == 208 and roll["by_app"]["-"]["images"] == 208


def test_the_thirty_day_series(roll):
    series = roll["series"]
    assert len(series) == 30 and series[-1]["day"] == "2026-12-17" and series[0]["day"] == "2026-11-18"
    assert [d["images"] for d in series[-17:]] == [9, 12, 0, 18, 22, 6, 14, 11, 0, 13, 19, 10, 8, 15, 25, 12, 14]
    assert sum(d["images"] for d in series[-17:]) == 208
    assert [d["images"] for d in series if d["day"] == "2026-11-20"] == [4]


def test_the_price_the_pace_and_the_last_draw(roll):
    assert roll["price"] == {"usd": 0.067, "images": 201}
    assert round(roll["pace"]["usd"], 2) == 26.70 and roll["pace"]["guess"] is True
    assert roll["last_draw"] == "2026-12-17T12:58:00Z"


SAMPLE = """\
Icons budget        DRAWING ON        gemini (real)        Thu 17 Dec 14:05

  Limit            Used     Cap      Left     After 4 images       Level
  Burst 15 min     2        16       14       6 of 16      37%     ok
  Day images       14       40       26       18 of 40     45%     ok
  Day dollars      $0.97    $3.00    $2.03    $1.24        41%     ok
  Month images     208      400      192      212 of 400   53%     warn
  Month dollars    $14.64   $25.00   $10.36   $14.92       59%     warn

  Today by source  page 8   mealy-admin 4   billpod-admin 2   (a stop only for session)
  Yesterday        12 images   $0.83
  This month       208 images   $14.64   31 kept   about $0.47 per kept icon
  Pace             about $26.70 by month end; the cap is $25.00
  Price            $0.069 set, $0.067 measured over 201 images (list price)
  Google           own project icons-gen, quota verified 6 Dec; Nov: ledger $13.90, Google CHF 12.60, drift 4%
"""


def test_icons_budget_prints_the_sample_of_the_design_on_the_fixture_ledger_in_24_lines(env, monkeypatch):
    sample_ledger(env, monkeypatch)
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    set_config(env, google={"isolated": True, "project": "icons-gen", "quota_verified_at": "2026-12-06"})
    code, out, err = run(["budget"])
    assert code == 0, err
    assert out == SAMPLE
    assert len(out.splitlines()) <= 24
