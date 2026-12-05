"""The first start seeds budget.json from the old caps, once (design 17)."""
import json
import os

import pytest

from skills.icons import budget, budget_ops, common, drawing
from skills.icons.tests.kit import run, run_json, set_config


@pytest.fixture
def fresh(env):
    """A machine that never ran the budget: no budget.json, no audit log."""
    os.unlink(os.path.join(env["state"], "budget.json"))
    return env


def raw_config(env):
    return json.load(open(env["cfg"]))


def test_old_caps_seed_the_first_budget_file_and_the_config_is_backed_up(fresh):
    set_config(fresh, daily_cap=17, from_cap=5)
    original = open(fresh["cfg"]).read()
    assert budget_ops.seed() is True
    b = json.load(open(os.path.join(fresh["state"], "budget.json")))
    assert b["limits"]["day"]["images"] == 17 and b["per_source_day"]["default"] == 5
    assert b["limits"]["month"] == {"images": 400, "usd": 25.0} and b["warn_pct"] == 50 and b["confirm_pct"] == 70
    assert open(fresh["cfg"] + ".pre-budget").read() == original
    assert [e["kind"] for e in budget.read_events()] == ["seeded"]


def test_the_old_glob_becomes_the_three_exact_names_and_nothing_else_is_touched(fresh):
    set_config(fresh, auto_approve_from=["*-admin", "page"], link="https://x.example")
    budget_ops.seed()
    cfg = raw_config(fresh)
    assert cfg["auto_approve_from"] == ["page", "mealy-admin", "billpod-admin"] and cfg["link"] == "https://x.example"
    assert "*-admin" in open(fresh["cfg"] + ".pre-budget").read()


def test_a_config_with_its_own_list_keeps_it(fresh):
    set_config(fresh, auto_approve_from=["page", "nightly"])
    budget_ops.seed()
    assert raw_config(fresh)["auto_approve_from"] == ["page", "nightly"]


def test_a_second_start_is_a_no_op(fresh):
    assert budget_ops.seed() is True
    first = open(os.path.join(fresh["state"], "budget.json")).read()
    assert budget_ops.seed() is False
    assert open(os.path.join(fresh["state"], "budget.json")).read() == first
    assert [e["kind"] for e in budget.read_events()] == ["seeded"]


def test_a_budget_file_that_goes_missing_later_is_not_seeded_again_and_paid_drawing_stops(fresh, monkeypatch):
    budget_ops.seed()
    os.unlink(os.path.join(fresh["state"], "budget.json"))
    assert budget_ops.seed() is False
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    with pytest.raises(common.IconsError) as e:
        drawing.reserve("r-5000", 1, "page", "clay")
    assert e.value.data["code"] == "budget_unreadable"


def test_repair_brings_back_the_last_good_file_or_the_defaults(fresh):
    budget_ops.seed()
    budget_ops.perform("set", {"key": "month.usd", "value": "20"}, {"source": "cli", "person": False})
    path = os.path.join(fresh["state"], "budget.json")
    assert os.path.exists(path + ".bak")
    open(path, "w").write("garbage")
    did = budget_ops.repair()
    assert "budget.json restored from budget.json.bak" in did
    assert budget.read_budget()["limits"]["month"]["usd"] == 25.0               # the .bak is the file before the last change
    open(path, "w").write("garbage")
    os.unlink(path + ".bak")
    assert "budget.json reset to the defaults" in budget_ops.repair()
    assert budget.read_budget()["limits"]["day"]["images"] == 40


def test_repair_moves_a_damaged_ledger_line_aside_and_keeps_the_rest(fresh):
    budget_ops.seed()
    path = os.path.join(fresh["state"], "spend.jsonl")
    good = json.dumps({"ts": "2026-12-01T10:00:00Z", "kind": "reserve", "request": "r-1", "images": 1, "est_usd": 0.069,
                       "backend": "gemini", "from": "page"})
    open(path, "w").write(good + "\nnot json\n" + good.replace("r-1", "r-2") + "\n")
    did = budget_ops.repair()
    assert "1 damaged ledger line moved to spend.jsonl.bad" in did
    assert [r["request"] for r in drawing.ledger()[0]] == ["r-1", "r-2"] and drawing.ledger()[1] == []
    assert open(path + ".bad").read() == "not json\n"
    drawing.ledger_strict()                                                     # and the watermark follows the repaired ledger


def test_doctor_notes_the_old_cap_keys_as_moved(env):
    set_config(env, daily_cap=17)
    code, data, err = run_json(["doctor"])
    note = [c for c in data["checks"] if c["check"] == "budget-keys"]
    assert note and "daily_cap moved into budget.json" in note[0]["text"] and note[0]["level"] == "warn"
