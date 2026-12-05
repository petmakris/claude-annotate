"""The monthly reconciliation with Google's bill (design 16)."""
import json
import os

import pytest

from skills.icons import budget, budget_ops
from skills.icons.tests.budget_kit import pin_now, put_rows, reserve_row
from skills.icons.tests.kit import run, run_json, set_config


def november(env):
    put_rows(env, [reserve_row("r-0aaa", "2026-11-20T10:00:00Z", 4, est=13.90, day="2026-11-20", month="2026-11")])


def test_trueup_stores_google_s_actual_the_ledger_and_the_drift(env, monkeypatch):
    pin_now(monkeypatch, "2026-12-03T07:00:00Z")
    november(env)
    code, out, err = run(["budget", "trueup", "2026-11", "12.60", "--currency", "CHF", "--rate", "1.148"])
    assert code == 0, err
    assert out.strip() == "Nov: Google CHF 12.60 = $14.46 at 1.148; ledger $13.90; drift 4% (limit 15%). Stored."
    row = json.loads(open(os.path.join(env["state"], "budget-reconcile.jsonl")).read().splitlines()[-1])
    assert (row["actual_usd"], row["ledger_usd"], row["drift_pct"], row["currency"], row["rate"]) == (14.46, 13.9, 4, "CHF", 1.148)


def test_a_currency_other_than_dollars_needs_its_rate(env):
    code, out, err = run(["budget", "trueup", "2026-11", "12.60", "--currency", "CHF"])
    assert code == 2 and "give --rate" in err


def test_doctor_is_amber_when_last_month_is_not_reconciled_on_the_fifth(env, monkeypatch):
    november(env)
    levels = {}
    for day, label in (("2026-12-04T10:00:00Z", "4th"), ("2026-12-05T10:00:00Z", "5th")):
        pin_now(monkeypatch, day)
        code, data, err = run_json(["doctor"])
        levels[label] = {c["check"]: c["level"] for c in data["checks"]}
    assert "trueup" not in levels["4th"] and levels["5th"]["trueup"] == "warn"
    budget_ops.trueup("2026-11", "13.90", "USD")
    code, data, err = run_json(["doctor"])
    assert "trueup" not in {c["check"] for c in data["checks"]}


def test_a_month_with_no_spend_needs_no_reconciliation(env, monkeypatch):
    pin_now(monkeypatch, "2026-12-09T10:00:00Z")
    assert budget_ops.unreconciled_last_month() is None
