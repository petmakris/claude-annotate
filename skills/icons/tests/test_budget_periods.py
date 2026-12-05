"""Day and month are local to the budget's zone, by the period each row carries (design 9)."""
import json
import os

import pytest

from skills.icons import budget, budget_ops, common, drawing, keep as keeping
from skills.icons.tests.budget_kit import at, pin_now, put_rows, reserve_row
from skills.icons.tests.kit import set_config, write_budget


def test_a_day_changes_at_midnight_in_zurich_not_in_utc():
    assert budget.periods("2026-12-17T22:59:59Z") == ("2026-12-17", "2026-12")
    assert budget.periods("2026-12-17T23:00:00Z") == ("2026-12-18", "2026-12")
    assert budget.periods("2026-06-30T21:59:59Z") == ("2026-06-30", "2026-06")      # summer: midnight is 22:00 UTC
    assert budget.periods("2026-06-30T22:00:00Z") == ("2026-07-01", "2026-07")
    assert budget.periods("2026-12-31T23:30:00Z") == ("2027-01-01", "2027-01")


def test_the_days_the_clocks_change_are_23_and_25_hours_long():
    hours = lambda day: (budget.local_midnight(budget.next_day(day)) - budget.local_midnight(day)).total_seconds() / 3600
    assert hours("2026-03-29") == 23
    assert hours("2026-10-25") == 25
    assert hours("2026-12-17") == 24
    assert budget.periods("2026-03-28T23:00:00Z")[0] == "2026-03-29"
    assert budget.periods("2026-03-29T21:59:59Z")[0] == "2026-03-29" and budget.periods("2026-03-29T22:00:00Z")[0] == "2026-03-30"
    assert budget.periods("2026-10-24T22:00:00Z")[0] == "2026-10-25" and budget.periods("2026-10-25T22:59:59Z")[0] == "2026-10-25"


def test_a_draw_reserved_just_before_new_year_and_settled_just_after_stays_in_december(env, monkeypatch):
    move = pin_now(monkeypatch, "2026-12-31T22:59:50Z")                         # 23:59:50 in Zurich
    drawing.reserve("r-3000", 4, "page", "clay")
    move("2026-12-31T23:00:40Z")                                                # 00:00:40 on 1 January
    drawing.settle("r-3000", "page", "clay", [{"class": "5xx", "usage": None}] * 3, 0, 2,
                   entry=budget.DEFAULT_PRICES["models"]["gemini-3.1-flash-image"]["1K"])
    rows, _ = drawing.ledger()
    assert [(r["kind"], r["day"], r["month"]) for r in rows] == [("reserve", "2026-12-31", "2026-12"),
                                                                 ("settle", "2026-12-31", "2026-12")]
    t = budget.totals_of(rows, at("2026-12-31T23:00:50Z"), "Europe/Zurich")
    assert t["month_images"] == 0 and t["day_images"] == 0 and t["month_usd_u"] == 0
    t = budget.totals_of(rows, at("2026-12-31T22:59:55Z"), "Europe/Zurich")
    assert t["month_images"] == 4 and t["month_usd_u"] == 3 * 69_000              # three tries billed, to December


def _draft_with_reserve(env, monkeypatch, reserved_at):
    from skills.icons.tests.test_keep import drafted
    move = pin_now(monkeypatch, reserved_at)
    item = drafted(env)
    drawing.reserve(item["id"], 1, "page", "glossy")
    return item, move


def test_a_keep_in_january_counts_toward_the_december_cohort_and_splits_the_month_file(env, monkeypatch):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL.Image")
    item, move = _draft_with_reserve(env, monkeypatch, "2026-12-20T10:00:00Z")
    move("2027-01-05T10:00:00Z")
    drawing.reserve("r-3001", 2, "page", "clay")                                  # a January draw
    keeping.keep(__import__("skills.icons.library", fromlist=["Library"]).Library(env["lib"]), item, 1)
    evs = [e for e in budget.read_events() if e["kind"] == "keep"]
    assert len(evs) == 1 and evs[0]["cohort"] == "2026-12" and evs[0]["request"] == item["id"]
    month_file = [json.loads(l) for l in open(os.path.join(env["lib"], "spend", "2027-01.jsonl"))]
    assert {r["request"] for r in month_file} == {"r-3001"}                       # the December row is not in it
    from skills.icons import budget_report
    roll = budget_report.rollup(at("2027-01-06T10:00:00Z"))
    assert roll["cohorts"]["2026-12"]["kept"] == 1 and roll["month"]["kept"] == 0


def test_an_extension_ends_by_the_date_with_no_timer(env, monkeypatch):
    set_config(env, google={"isolated": True})
    write_budget(env, extension={"day": "2026-12-17", "images": 20, "usd": 0})
    for now_, cap in (("2026-12-17T22:59:59Z", 60), ("2026-12-17T23:00:00Z", 40)):
        s = budget.situate({"n": 1, "source": "page", "backend": "gemini"}, now_=at(now_))
        assert budget.block_of(s)["caps"]["day_images"] == cap


def test_repair_from_backup_reads_this_month_and_the_last(env, monkeypatch):
    move = pin_now(monkeypatch, "2027-01-02T10:00:00Z")
    os.makedirs(os.path.join(env["lib"], "spend"))
    for month, rid in (("2026-12", "r-d"), ("2027-01", "r-j"), ("2026-11", "r-old")):
        with open(os.path.join(env["lib"], "spend", "%s.jsonl" % month), "w") as f:
            f.write(json.dumps(reserve_row(rid, month + "-20T10:00:00Z", 1, day=month + "-20", month=month)) + "\n")
    did = budget_ops.repair(from_backup=True)
    assert "2 rows restored from the library's spend files" in " ".join(did)
    assert {r["request"] for r in drawing.ledger()[0]} == {"r-d", "r-j"}
