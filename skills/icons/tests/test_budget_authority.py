"""Who may change what, and a yes that is bound to what the person saw (design 6, 7.4)."""
import datetime
import json
import os
import pty
import select
import subprocess
import sys

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import budget, cli, common, drawing, requests as rq, worker  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.budget_kit import put_rows, reserve_row  # noqa: E402
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init, run, run_json, set_config, write_budget  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


@pytest.fixture(autouse=True)
def paid(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    set_config(env, google={"isolated": True})


def make(env, image=None):
    add_styles(env["lib"])
    if not os.path.isdir(os.path.join(env["lib"], ".git")):
        git_init(env["tmp"] / "library")
    return worker.Worker(Library(env["lib"]), image=image or fake_image(), text=fake_text(), key="k")


def month_usd(env):
    return json.load(open(os.path.join(env["state"], "budget.json")))["limits"]["month"]["usd"]


def at_a_terminal(monkeypatch, says="y"):
    monkeypatch.setattr(common, "has_tty", lambda: True)
    asked = []
    monkeypatch.setattr(cli, "_ask", lambda text: asked.append(text) or says in ("y", "yes"))
    return asked


def test_lowering_needs_no_terminal(env):
    code, out, err = run(["budget", "set", "month.usd", "20", "--from", "session"])
    assert code == 0 and out.strip() == "month.usd  $25.00 -> $20.00  (lowered by session)"
    assert month_usd(env) == 20.0


@pytest.mark.parametrize("args,what", [(["set", "month.usd", "30"], "raising a limit"), (["resume"], "resuming"),
                                       (["extend", "--today", "+20"], "extending a limit"),
                                       (["ask-every-time", "off"], "turning ask-every-time off")])
def test_a_raise_a_resume_an_extension_or_ask_every_time_off_needs_a_person(env, args, what):
    run(["budget", "pause", "x", "--until", "none"])
    run(["budget", "ask-every-time", "on"])
    before = open(os.path.join(env["state"], "budget.json")).read()
    code, out, err = run(["budget"] + args + ["--from", "session"])
    assert code == 10 and "%s needs a person. Use a terminal or the Budget page. Nothing changed." % what in err
    assert open(os.path.join(env["state"], "budget.json")).read() == before
    assert os.path.exists(os.path.join(env["tmp"], "PAUSED")) or args[0] != "resume"


def test_a_raise_at_a_terminal_asks_with_the_ceiling_and_then_works(env, monkeypatch):
    asked = at_a_terminal(monkeypatch)
    code, out, err = run(["budget", "set", "month.usd", "30"])
    assert code == 0 and out.strip() == "month.usd  $25.00 -> $30.00  (raised by tty)"
    assert asked == ["Raise month dollars from $25.00 to $30.00? The ceiling is $40.00. [y/N] "]
    asked[:] = []
    at_a_terminal(monkeypatch, says="n")
    code, out, err = run(["budget", "set", "month.usd", "35"])
    assert "nothing changed" in out and month_usd(env) == 30.0


def test_above_the_ceiling_is_refused_even_at_a_terminal(env, monkeypatch):
    at_a_terminal(monkeypatch)
    code, out, err = run(["budget", "set", "month.usd", "45"])
    assert code == 8
    assert "$45.00 is above the ceiling of $40.00. The ceiling changes only in config.json on main. Nothing changed." in err
    assert month_usd(env) == 25.0


def test_the_ceiling_is_held_at_the_defaults_while_the_key_has_no_project_of_its_own(env, monkeypatch):
    set_config(env, google={})
    at_a_terminal(monkeypatch)
    code, out, err = run(["budget", "set", "month.usd", "30"])
    assert code == 8 and "above the ceiling of $25.00" in err and "google.isolated" in err


def test_a_yes_from_a_session_is_refused_and_from_an_admin_app_it_works(env):
    write_budget(env, limits={"day": {"images": 4}})                 # 4 images are 100% of the day: a confirm
    code, data, err = run_json(["draw", "x", "--style", "glossy", "--from", "session", "--yes"])
    assert code == 10 and data["code"] == "budget_needs_person" and "Nothing was filed" in err
    assert [v for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("kind") == "draw"] == []
    from skills.icons import worker as w
    import skills.icons.worker as wk
    wk_alive = wk.alive
    wk.alive = lambda: 4242
    try:
        code, data, err = run(["draw", "x", "--style", "glossy", "--from", "mealy-admin", "--yes", "--wait", "0"])
    finally:
        wk.alive = wk_alive
    item = [v for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("kind") == "draw"][0]
    assert code == 6 and item["state"] == "queued" and item["confirmed_by"] == "yes:mealy-admin"
    assert item["seen"] == {"day.images": 4}


def test_tty_approved_is_not_a_flag_any_more_and_page_and_tty_are_not_names_a_caller_may_claim(env):
    code, out, err = run(["draw", "x", "--tty-approved"])
    assert code == 2 and "unrecognized arguments: --tty-approved" in err
    for name in ("page", "tty"):
        code, out, err = run(["draw", "x", "--from", name])
        assert code == 2 and "--from %s is reserved" % name in err


def test_a_confirmation_cannot_pass_a_block(env):
    write_budget(env, limits={"day": {"images": 3}})
    w = make(env)
    item = rq.create("draw", state="queued", approved="page", text="x", style="glossy", n=4, **{"from": "page"},
                     confirmed_at=common.stamp(), confirmed_by="page", seen={"day.images": 4})
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "failed" and got["code"] == "budget_blocked"


def test_a_yes_given_before_the_totals_rose_to_blocked_does_not_draw(env):
    write_budget(env, limits={"day": {"images": 8}})
    w = make(env)
    item = rq.create("draw", state="queued", approved="page", text="x", style="glossy", n=4, **{"from": "page"},
                     confirmed_at=common.stamp(), confirmed_by="page", seen={"day.images": 8})
    put_rows(env, [reserve_row("r-0", "2026-12-05T10:00:00Z", 5, day=budget.periods(common.now())[0],
                               month=budget.periods(common.now())[1])])      # five more were drawn since
    w.handle_all()
    assert rq.get(item["id"])["state"] == "failed"


def test_a_yes_16_minutes_old_or_past_what_was_seen_goes_back_to_waiting_with_new_numbers(env):
    write_budget(env, limits={"day": {"images": 4}})                  # 4 images are 100% of the day: a confirm
    w = make(env)
    old = (common.now() - datetime.timedelta(minutes=16))
    one = rq.create("draw", state="queued", approved="page", text="old", style="glossy", n=4, **{"from": "page"},
                    confirmed_at=common.stamp(old), confirmed_by="page", seen={"day.images": 4})
    w.handle_all()
    got = rq.get(one["id"])
    assert got["state"] == "awaiting-approval" and got["needs"] == "confirm"
    assert got["budget"]["state"] == "confirm" and got["confirmed_at"] is None
    # The person saw 2 after this draw; four more were drawn since, so it would now reach 8 of 11: past seen + n.
    write_budget(env, limits={"day": {"images": 11}})
    two = rq.create("draw", state="queued", approved="page", text="moved", style="glossy", n=4, **{"from": "page"},
                    confirmed_at=common.stamp(), confirmed_by="page", seen={"day.images": 2})
    put_rows(env, [reserve_row("r-0", "2026-12-05T10:00:00Z", 4, day=budget.periods(common.now())[0],
                               month=budget.periods(common.now())[1])])
    w.handle_all()
    got = rq.get(two["id"])
    assert got["state"] == "awaiting-approval" and got["needs"] == "confirm"
    # A yes that still matches draws.
    three = rq.create("draw", state="queued", approved="page", text="same", style="glossy", n=4, **{"from": "page"},
                      confirmed_at=common.stamp(), confirmed_by="page", seen={"day.images": 8})
    w.handle_all()
    assert rq.get(three["id"])["state"] == "ready"


def test_pressing_approve_on_the_page_at_the_confirm_level_draws_with_one_tap(env):
    write_budget(env, limits={"day": {"images": 8}})
    w = make(env)
    item = rq.create("draw", state="awaiting-approval", approved=None, text="x", style="glossy", n=4, **{"from": "session"})
    env["daemon"].put("ans-" + item["id"], {"action": "approve"})
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "ready" and got["approved"] == "page"


def test_a_session_waiting_at_confirm_waits_for_the_page_and_a_confirm_item_answers_it(env):
    write_budget(env, limits={"day": {"images": 4}})
    w = make(env)
    item = rq.create("draw", state="queued", approved="tty", text="x", style="glossy", n=4, **{"from": "session"})
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "awaiting-approval" and got["needs"] == "confirm"
    env["daemon"].put("ans-r-c0c0", {"action": "budget", "op": "confirm", "args": {"request": item["id"]}, "at": "x", "nonce": "n", "from": "page"})
    w.handle_all()
    assert rq.get(item["id"])["state"] == "ready" and rq.get("r-c0c0")["state"] == "ready"
    other = rq.create("draw", state="awaiting-approval", approved=None, text="y", style="glossy", n=4, **{"from": "session"})
    env["daemon"].put("ans-r-c0c1", {"action": "budget", "op": "cancel", "args": {"request": other["id"]}, "at": "x", "nonce": "n", "from": "page"})
    w.handle_all()
    assert rq.get(other["id"])["state"] == "withdrawn"


def test_the_page_cannot_edit_the_confirm_list_or_the_ceiling(env):
    w = make(env)
    for i, key in enumerate(("confirm_from", "ceiling", "budget_ceiling", "google")):
        env["daemon"].put("ans-r-e0e%d" % i, {"action": "budget", "op": "set", "args": {"key": key, "value": "x"},
                                              "at": "t", "nonce": "n", "from": "page"})
    w.control_pass()
    for i in range(4):
        res = rq.get("r-e0e%d" % i)
        assert res["state"] == "failed" and res["code"] == "budget_invalid"
    env["daemon"].put("ans-r-e0f0", {"action": "budget", "op": "set", "args": {"key": "month.usd", "value": "45"},
                                     "at": "t", "nonce": "n", "from": "page"})
    w.control_pass()
    assert rq.get("r-e0f0")["code"] == "budget_above_ceiling"


FAKE_SSH = r'''#!/usr/bin/env python3
import os, sys
open(os.environ["SSH_LOG"], "w").write(repr(sys.argv[1:]))
sys.stdout.write("Draw 4 on gemini for about $0.28? [y/N] ")
sys.stdout.flush()
answer = sys.stdin.readline().strip()
sys.stdout.write("answer:%s\n" % answer)
'''


def test_a_draw_from_a_machine_with_a_terminal_is_forwarded_with_ssh_t_and_main_asks(env, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text(FAKE_SSH)
    (bin_dir / "ssh").chmod(0o755)
    log = tmp_path / "ssh.log"
    cfg = json.loads(open(env["cfg"]).read())
    cfg.update(home="hub", remote_cli="~/icons.py")
    json.dump(cfg, open(env["cfg"], "w"))
    child_env = dict(os.environ, PATH="%s:%s" % (bin_dir, os.environ["PATH"]), SSH_LOG=str(log), ICONS_CONFIG=env["cfg"],
                     ICONS_STATE=env["state"], PYTHONDONTWRITEBYTECODE="1", ICONS_DRAW="gemini")
    master, slave = pty.openpty()
    proc = subprocess.Popen([sys.executable, "-m", "skills.icons.icons", "draw", "red apple", "--style", "clay"], cwd=REPO,
                            env=child_env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
    os.close(slave)
    seen, sent = b"", False
    while True:
        ready, _, _ = select.select([master], [], [], 20)
        assert ready, "timed out; saw %r" % seen
        try:
            chunk = os.read(master, 4096)
        except OSError:
            break
        if not chunk:
            break
        seen += chunk
        if b"[y/N]" in seen and not sent:
            os.write(master, b"y\n")
            sent = True
    proc.wait(timeout=20)
    os.close(master)
    text = seen.decode()
    assert "Draw 4 on gemini for about $0.28? [y/N]" in text and "answer:y" in text, text
    argv = eval(log.read_text())
    assert argv[0] == "-t" and "hub" in argv
