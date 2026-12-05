"""Locks: one winner under contention, one worker, no inherited lock, no lock across a prompt, a fixed order (design 7.5)."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import budget, cli, common, drawing, requests as rq, worker  # noqa: E402
from skills.icons.common import IconsError  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.budget_kit import put_rows, reserve_row  # noqa: E402
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init, write_budget  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

CHILD = r'''
import json, os, sys, time
from skills.icons import budget, common, drawing
from skills.icons.common import IconsError
while not os.path.exists(os.environ["GO"]):
    time.sleep(0.005)
seen = json.loads(os.environ["SEEN"])
try:
    drawing.reserve("r-%s" % os.environ["WHO"], 1, "page", "clay",
                    confirm={"confirmed_at": common.stamp(), "confirmed_by": "page", "seen": seen})
    print("won")
except IconsError as e:
    print("lost", e.data.get("code"))
'''


def race(env, seen, procs=4):
    go = os.path.join(env["tmp"], "go")
    envv = dict(os.environ, ICONS_STATE=env["state"], ICONS_CONFIG=env["cfg"], GO=go, SEEN=json.dumps(seen),
                PYTHONDONTWRITEBYTECODE="1", ICONS_DRAW="gemini")
    kids = [subprocess.Popen([sys.executable, "-c", CHILD], cwd=REPO, env=dict(envv, WHO=str(i)),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(procs)]
    time.sleep(0.5)
    open(go, "w").close()
    outs = []
    for k in kids:
        out, err = k.communicate(timeout=60)
        assert k.returncode == 0, err
        outs.append(out.strip())
    return outs


def whole_json(env):
    for line in open(os.path.join(env["state"], "spend.jsonl")).read().splitlines():
        json.loads(line)


def test_four_processes_ask_at_one_image_of_headroom_and_exactly_one_wins(env):
    import datetime
    earlier = common.now() - datetime.timedelta(minutes=30)            # outside the burst window
    day, month = budget.periods(common.now())
    put_rows(env, [reserve_row("r-0", common.stamp(earlier), 39, est=0.0, day=day, month=month)])
    outs = race(env, {"day.images": 40})
    assert sorted(outs) == ["lost budget_blocked"] * 3 + ["won"]
    whole_json(env)


def test_four_processes_ask_at_one_images_worst_case_of_dollar_headroom_and_exactly_one_wins(env):
    # The hard check keeps room for every try of an image to bill: $0.207. At $0.208 of headroom one draw fits.
    put_rows(env, [reserve_row("r-0", common.stamp(), 1, est=2.792)])
    outs = race(env, {"day.usd": 2_792_000 + 69_000, "month.usd": 2_792_000 + 69_000, "day.images": 2, "month.images": 2})
    assert sorted(outs) == ["lost budget_blocked"] * 3 + ["won"]
    whole_json(env)


def test_a_second_worker_exits_worker_already_runs(env):
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    first = worker.Worker(Library(env["lib"]), key="k")
    second = worker.Worker(Library(env["lib"]), key="k")
    first.lock_for_life()
    try:
        with pytest.raises(IconsError) as e:
            second.lock_for_life()
        assert e.value.message == "worker already runs"
        assert cli.main(["worker", "--once"], stdout=open(os.devnull, "w")) == 5
    finally:
        first.release_lock()
    second.lock_for_life()
    second.release_lock()


def test_the_worker_lock_is_not_inherited_by_a_child_process(env):
    fd = drawing.hold("worker.lock")
    child = subprocess.Popen(["sleep", "30"])
    try:
        os.close(fd)                                   # the worker lets go; its child is still alive
        again = drawing.hold("worker.lock")            # a held-open copy in the child would make this fail
        os.close(again)
    finally:
        child.kill()
        child.wait()


def test_no_lock_is_held_while_the_repair_question_is_asked(env, monkeypatch):
    monkeypatch.setattr(common, "has_tty", lambda: True)
    held = {}

    def ask(text):
        for name in ("lock", "ledger.lock", "budget.lock", "worker.lock"):
            try:
                os.close(drawing.hold(name))
                held[name] = False
            except TimeoutError:
                held[name] = True
        return True

    monkeypatch.setattr(cli, "_ask", ask)
    code = cli.main(["budget", "repair", "--json"], stdout=open(os.devnull, "w"))
    assert code == 0 and held == {"lock": False, "ledger.lock": False, "budget.lock": False, "worker.lock": False}


def test_the_lock_order_lock_ledger_budget_never_inverts(env, monkeypatch):
    rank = {"lock": 0, "ledger.lock": 1, "budget.lock": 2}
    stack = threading.local()
    taken = []
    real = drawing.flock

    class Recording:
        def __init__(self, name, wait=None):
            self.name, self.cm = name, real(name, wait=wait)

        def __enter__(self):
            held = getattr(stack, "held", [])
            for h in held:
                assert rank.get(h, 9) < rank.get(self.name, 9) or h == self.name, "%s taken while holding %s" % (self.name, h)
            stack.held = held + [self.name]
            taken.append(self.name)
            return self.cm.__enter__()

        def __exit__(self, *a):
            stack.held = stack.held[:-1]
            return self.cm.__exit__(*a)

    monkeypatch.setattr(drawing, "flock", Recording)
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    w = worker.Worker(Library(env["lib"]), image=fake_image(), text=fake_text(), key="k")
    rq.create("draw", state="queued", approved="page", text="x", style="clay", n=2, **{"from": "page"})
    w.handle_all()
    from skills.icons import budget_ops
    budget_ops.perform("set", {"key": "month.usd", "value": "20"}, {"source": "cli", "person": False})
    budget_ops.perform("pause", {"reason": "x"}, {"source": "cli", "person": False})
    assert {"lock", "ledger.lock", "budget.lock"} <= set(taken)
