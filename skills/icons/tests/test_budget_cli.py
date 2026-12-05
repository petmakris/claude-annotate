"""The CLI's side of the budget: exit codes, the texts of design section 11, the JSON block, forwarding, doctor."""
import io
import json
import os

import pytest

from skills.icons import budget, cli, common, drawing, forward, requests as rq, worker
from skills.icons.tests.budget_kit import at, pin_now, put_rows, reserve_row
from skills.icons.tests.kit import add_styles, run, run_json, set_config, write_budget

GOLDEN = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "contract",
                                     "budget-golden.json"), encoding="utf-8"))
CASES = {c["id"]: c for c in GOLDEN["cases"]}


@pytest.fixture(autouse=True)
def paid(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")


def drafts(env):
    return [v for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("kind") == "draw"]


def test_every_exit_code_comes_from_a_real_invocation(env, monkeypatch, tmp_path):
    assert run(["budget"])[0] == 0
    assert run(["draw", "x", "--from", "mealy-admin"])[0] == 5                           # worker down
    assert run(["draw", "x", "--from", "session"])[0] == 6                               # filed, waits for approval
    page = tmp_path / "p.html"
    page.write_text('<img src="icon:fluent/camera?size=128">')
    assert run(["embed", str(page), "--budget", "1B"])[0] == 7
    write_budget(env, limits={"day": {"images": 3}})
    assert run(["draw", "y", "--from", "mealy-admin"])[0] == 8                           # blocked
    write_budget(env, limits={"day": {"images": 4}})
    assert run(["draw", "z", "--from", "mealy-admin"])[0] == 9                           # needs a yes
    assert run(["budget", "resume", "--from", "session"])[0] == 0                        # nothing paused: nothing to refuse
    run(["budget", "pause", "x", "--until", "none"])
    assert run(["budget", "resume", "--from", "session"])[0] == 10                       # needs a person


def test_a_draw_that_needs_a_yes_files_nothing(env):
    write_budget(env, limits={"day": {"images": 4}})
    code, data, err = run_json(["draw", "z", "--from", "mealy-admin"])
    assert code == 9 and data["code"] == "budget_confirm_required" and drafts(env) == []
    assert err.strip() == ("icons: Not drawn. Day images would reach 100% (4 of 4). This needs a yes: add --yes (a terminal "
                           "or an app that may say yes), or press Draw anyway on the page. Nothing was filed. Nothing was spent.")


def test_yes_with_request_says_yes_to_the_parked_request_and_files_no_second_one(env, monkeypatch):
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    write_budget(env, limits={"day": {"images": 4}})
    parked = rq.create("draw", state="awaiting-approval", approved=None, needs="confirm", text="z", style="glossy", n=4,
                       **{"from": "mealy-admin"})
    code, out, err = run(["draw", "--request", parked["id"], "--yes", "--from", "mealy-admin", "--wait", "0"])
    assert code == 6 and len(drafts(env)) == 1
    got = rq.get(parked["id"])
    assert got["state"] == "queued" and got["confirmed_by"] == "yes:mealy-admin" and got["seen"] == {"day.images": 4}


def test_warn_blocked_off_unreadable_texts_are_the_texts_of_section_11(env):
    write_budget(env, limits={"day": {"images": 6}})
    code, out, err = run(["draw", "x", "--estimate"])
    assert code == 0 and err.strip() == "icons: warning: Day images at 66% after this draw (4 of 6). Drawing goes on."
    write_budget(env, limits={"day": {"images": 3}})
    code, out, err = run(["draw", "x", "--estimate"])
    assert code == 8 and err.strip() == ("icons: Not drawn. Day images: 0 of 3 used. Draw at most 3 instead, or raise the day cap "
                                         "on the page. Nothing was spent.")
    write_budget(env, limits={"day": {"images": 40}})
    run(["budget", "pause", "too many tests", "--until", "none"])
    code, out, err = run(["draw", "x", "--estimate"])
    assert code == 8 and err.strip() == ("icons: Not drawn. Drawing is paused: too many tests. Resume on the page or at a "
                                         "terminal. Nothing was spent.")
    os.unlink(os.path.join(env["tmp"], "PAUSED"))
    open(os.path.join(env["state"], "budget.json"), "w").close()
    code, out, err = run(["draw", "x", "--estimate"])
    assert code == 8 and err.strip() == ("icons: Not drawn. The budget file cannot be read (budget.json: zero length). Run icons "
                                         "budget repair at a terminal. Nothing was spent.")
    code, out, err = run(["budget", "show"])
    assert "STOPPED" in out.splitlines()[0]


def test_an_unpriced_model_names_the_model_and_the_size(env):
    add_styles(env["lib"])
    path = os.path.join(env["lib"], "styles", "clay", "style.json")
    style = json.load(open(path))
    style["model"] = "gemini-9-image"
    json.dump(style, open(path, "w"))
    code, out, err = run(["draw", "x", "--estimate"])
    assert code == 8 and err.strip() == "icons: Not drawn. No price for gemini-9-image at 1K. Add it on the Rules card. Nothing was spent."


@pytest.mark.parametrize("case", ["edge-day-images-19", "edge-day-images-27", "edge-day-images-39", "edge-day-images-40",
                                  "hard-24.50-n4", "day-images-38-n4", "month-images-full"])
def test_the_json_budget_block_is_the_golden_decision(env, monkeypatch, case):
    pin_now(monkeypatch, "2026-12-17T10:00:00Z")
    c = CASES[case]
    t = c["in"].get("totals", {})
    day = "2026-12-17" if "day_images" in t else "2026-12-01"                 # a month-only total happened earlier
    row = reserve_row("r-0", day + "T08:00:00Z", t.get("day_images", t.get("month_images", 0)),
                      est=t.get("month_usd_u", 0) / 1e6, day=day, month="2026-12")
    if row["images"] or row["est_usd"]:
        put_rows(env, [row])
    n = c["in"].get("request", {}).get("n", 4)
    code, data, err = run_json(["draw", "x", "--estimate", "-n", str(n)])
    got = data["budget"]
    for key in ("state", "code", "text", "fits", "needs", "reasons", "ui"):
        assert got[key] == c["out"][key], key
    assert code == c["out"]["exit"]


def test_the_block_carries_every_key_of_section_8(env):
    code, data, err = run_json(["draw", "x", "--estimate"])
    keys = {"state", "code", "text", "reasons", "request", "left", "fits", "needs", "backend", "switch",
            "confirm_every_draw", "resets", "valid_until", "can_confirm", "price", "google", "problems"}
    assert keys <= set(data["budget"]) and data["images"] == 4 and data["estimate"] == "about $0.28 (estimate)"
    assert set(data["budget"]["request"]) == {"n", "model", "size", "est_usd", "worst_usd"}
    assert set(data["budget"]["left"]) == {"burst_images", "day_images", "day_usd", "month_images", "month_usd"}
    assert set(data["budget"]["switch"]) == {"on", "reason", "by", "until", "requested"}
    code, show, err = run_json(["budget", "show"])
    assert show["budget"]["state"] == "ok" and "stats" in show


def test_budget_is_a_home_verb_and_a_machine_that_is_not_home_forwards_it(env, monkeypatch):
    assert "budget" in cli.HOME_VERBS
    set_config(env, home="hub", remote_cli="~/icons.py")
    seen = {}

    class Proc:
        def __init__(self, argv, **kw):
            seen["argv"] = argv
            self.stdout = io.BytesIO(b"{}\n")
            self.stderr = io.BytesIO(b"")

        def wait(self):
            return 0

    monkeypatch.setattr(forward.subprocess, "Popen", Proc)
    code, out, err = run(["budget", "pause", "x"])
    assert code == 0 and seen["argv"][-1] == "python3 ~/icons.py budget pause x" and "-t" not in seen["argv"]


def test_icons_draw_fake_in_the_environment_travels_as_backend_fake_with_a_key(env, monkeypatch):
    set_config(env, home="hub", remote_cli="~/icons.py")
    monkeypatch.setenv("ICONS_DRAW", "fake")
    seen = {}

    class Proc:
        def __init__(self, argv, **kw):
            seen["argv"] = argv
            self.stdout = io.BytesIO(b"{}\n")
            self.stderr = io.BytesIO(b"")

        def wait(self):
            return 0

    monkeypatch.setattr(forward.subprocess, "Popen", Proc)
    run(["draw", "x"])
    remote = seen["argv"][-1]
    assert "--backend fake" in remote and "--key " in remote


def test_a_draw_with_the_environment_set_to_fake_files_a_fake_request_that_costs_nothing(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "fake")
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    code, out, err = run(["draw", "x", "--style", "glossy", "--from", "mealy-admin", "--wait", "0"])
    assert drafts(env)[0]["backend"] == "fake"
    code, data, err = run_json(["draw", "x", "--estimate"])
    assert data["backend"] == "fake" and data["estimate"] == "$0.00 (test drawings, no cost)"


def test_doctor_is_red_on_a_pause_and_amber_without_a_google_backstop(env):
    code, data, err = run_json(["doctor"])
    checks = {c["check"]: c for c in data["checks"]}
    assert checks["budget"]["ok"] is True and checks["google"]["level"] == "warn" and checks["google"]["ok"] is True
    run(["budget", "pause", "too many tests", "--until", "none"])
    code, data, err = run_json(["doctor"])
    checks = {c["check"]: c for c in data["checks"]}
    assert code == 5 and checks["budget"]["ok"] is False and checks["budget"]["text"] == "paused: too many tests"
    code, out, err = run(["doctor"])
    assert any(l.startswith("FAIL budget") and "paused: too many tests" in l for l in out.splitlines())
    assert any(l.startswith("WARN google") for l in out.splitlines())
    set_config(env, google={"isolated": True})
    code, data, err = run_json(["doctor"])
    assert "google" not in {c["check"] for c in data["checks"]}


def test_budget_log_and_spend_by_source(env, monkeypatch):
    from skills.icons.tests.budget_kit import sample_ledger
    sample_ledger(env, monkeypatch)
    code, out, err = run(["spend", "--by", "source", "--month"])
    lines = out.splitlines()
    assert lines[0].split() == ["Source", "Images", "Dollars", "Kept", "Per", "kept", "Refused"]
    assert lines[1].split() == ["billpod-admin", "40", "$2.76", "5", "$0.55", "0"]
    assert lines[2].split() == ["mealy-admin", "64", "$4.42", "8", "$0.55", "3"]
    assert lines[3].split() == ["page", "96", "$6.62", "18", "$0.37", "1"]
    assert lines[4].split() == ["session", "8", "$0.55", "0", "-", "2"]
    assert lines[5].split() == ["retries,", "naming", "$0.29"]
    assert lines[6].split() == ["Total", "208", "$14.64", "31", "$0.47"]
    code, data, err = run_json(["budget", "log"])
    assert code == 0
