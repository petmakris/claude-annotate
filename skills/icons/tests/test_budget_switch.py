"""The switch: a pause from the page acts at once, the draw in flight finishes, the rest fail (design 5)."""
import json
import os

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import budget, budget_ops, common, drawing, requests as rq, worker  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.budget_kit import at, pin_now  # noqa: E402
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init, run, run_json  # noqa: E402

PAUSE = {"action": "budget", "op": "pause", "args": {"reason": "too many tests", "until": "tomorrow"},
         "at": "2026-12-17T13:12:03Z", "nonce": "9f1c2a", "from": "page"}


@pytest.fixture(autouse=True)
def paid(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")


def make(env, image=None, key="test-key"):
    add_styles(env["lib"])
    if not os.path.isdir(os.path.join(env["lib"], ".git")):
        git_init(env["tmp"] / "library")
    return worker.Worker(Library(env["lib"]), image=image or fake_image(), text=fake_text(), key=key)


def queue(i, source="page"):
    return rq.create("draw", state="queued", approved="page", text="thing %d" % i, style="glossy", n=1,
                     created="2026-12-05T10:%02d:00Z" % i, **{"from": source})


def paused(env):
    return os.path.exists(os.path.join(env["tmp"], "PAUSED"))


def test_pause_while_the_worker_runs_lets_only_the_draw_in_flight_finish(env):
    holder = {}
    inner = fake_image()

    def image(key, model, prompt, refs):
        if not holder.get("done"):
            holder["done"] = True
            env["daemon"].put("ans-r-aaaa", PAUSE)        # the page presses Pause while this draw is running
            holder["w"].control_pass()                      # the control thread answers at once, in its own thread
            assert paused(env)
        return inner(key, model, prompt, refs)

    w = holder["w"] = make(env, image)
    items = [queue(i) for i in range(5)]
    w.handle_all()
    states = [rq.get(i["id"]) for i in items]
    assert [s["state"] for s in states] == ["ready"] + ["failed"] * 4
    assert {s["code"] for s in states[1:]} == {"budget_off"}
    assert "Drawing is paused: too many tests" in states[1]["error"]
    result = rq.get("r-aaaa")
    assert result["kind"] == "budget" and result["state"] == "ready" and result["code"] is None


def test_a_queue_wait_that_meets_the_pause_exits_8(env, monkeypatch):
    w = make(env)
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    real = rq.create

    def create(*a, **k):
        item = real(*a, **k)
        open(os.path.join(env["tmp"], "PAUSED"), "w").write(json.dumps({"reason": "mid-way"}))
        w.handle_all()
        return item

    monkeypatch.setattr(rq, "create", create)
    code, data, err = run_json(["draw", "air fryer", "--style", "glossy", "--from", "mealy-admin", "--queue-wait", "5"])
    assert code == 8 and data["code"] == "budget_off" and "Drawing is paused: mid-way" in err


def test_the_worker_does_not_read_the_key_while_paused(env):
    reads = []

    class Key(worker.Worker):
        def key(self):
            reads.append(1)
            return "k"

    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    w = Key(Library(env["lib"]), image=fake_image(), text=fake_text(), key=None)
    w._key = None
    open(os.path.join(env["tmp"], "PAUSED"), "w").write(json.dumps({"reason": "x"}))
    w.backend = lambda: "gemini"
    item = queue(1)
    w.handle_all()
    assert reads == [] and rq.get(item["id"])["code"] == "budget_off"


def test_a_second_identical_pause_with_a_new_id_and_nonce_is_applied(env):
    w = make(env)
    env["daemon"].put("ans-r-aaaa", PAUSE)
    w.control_pass()
    assert paused(env)
    os.unlink(os.path.join(env["tmp"], "PAUSED"))
    env["daemon"].put("ans-r-bbbb", dict(PAUSE, nonce="0d2e41"))
    w.control_pass()
    assert paused(env) and rq.get("r-bbbb")["state"] == "ready"


def test_a_restart_between_applying_and_marking_handled_keeps_the_action(env):
    w = make(env)
    env["daemon"].put("ans-r-aaaa", dict(PAUSE, args={"reason": "again", "until": "none"}))
    env["daemon"].put("ans-r-cccc", {"action": "budget", "op": "set", "args": {"key": "month.usd", "value": "20"},
                                     "at": "2026-12-17T13:12:03Z", "nonce": "x", "from": "page"})
    for rid in ("r-aaaa", "r-cccc"):
        w._budget_item(rid, env["daemon"].get("ans-" + rid))         # applied; the crash comes before "handled"
    before = (open(os.path.join(env["tmp"], "PAUSED")).read(), open(os.path.join(env["state"], "budget.json")).read())
    restarted = make(env)
    assert restarted.control_pass()                                   # not handled yet: applied again
    after = (open(os.path.join(env["tmp"], "PAUSED")).read(), open(os.path.join(env["state"], "budget.json")).read())
    assert after == before
    assert not restarted.control_pass()                               # and now it is handled


def test_resume_from_the_page_removes_the_switch(env):
    w = make(env)
    env["daemon"].put("ans-r-aaaa", PAUSE)
    w.control_pass()
    env["daemon"].put("ans-r-dddd", {"action": "budget", "op": "resume", "args": {}, "at": "2026-12-17T13:20:00Z",
                                     "nonce": "n", "from": "page"})
    w.control_pass()
    assert not paused(env) and rq.get("r-dddd")["state"] == "ready"
    item = queue(1)
    w.handle_all()
    assert rq.get(item["id"])["state"] == "ready"


def test_until_is_stored_as_an_absolute_utc_instant(env, monkeypatch):
    pin_now(monkeypatch, "2026-12-17T13:12:03Z")
    budget_ops.perform("pause", {"reason": "x", "until": "+2h"}, {"source": "page", "person": True})
    data = json.load(open(os.path.join(env["tmp"], "PAUSED")))
    assert data["until"] == "2026-12-17T15:12:03Z"
    budget_ops.perform("pause", {"reason": "x", "until": "tomorrow"}, {"source": "page", "person": True})
    assert json.load(open(os.path.join(env["tmp"], "PAUSED")))["until"] == "2026-12-17T23:00:00Z"   # Zurich midnight


def test_a_pause_by_a_session_defaults_to_two_hours_and_a_person_s_has_no_end(env, monkeypatch):
    pin_now(monkeypatch, "2026-12-17T13:12:03Z")
    budget_ops.perform("pause", {"reason": "x"}, {"source": "session", "person": False})
    assert json.load(open(os.path.join(env["tmp"], "PAUSED")))["until"] == "2026-12-17T15:12:03Z"
    budget_ops.perform("pause", {"reason": "x"}, {"source": "tty", "person": True})
    assert json.load(open(os.path.join(env["tmp"], "PAUSED")))["until"] is None
