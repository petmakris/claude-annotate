"""One draw's life: never a second paid call by itself (design 7.3)."""
import os

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import cli, drawing, requests as rq, worker  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init, run, run_json  # noqa: E402


class Crash(BaseException):
    """The worker is killed: nothing in the program catches this."""


def make(env, **kw):
    add_styles(env["lib"])
    if not os.path.isdir(os.path.join(env["lib"], ".git")):
        git_init(env["tmp"] / "library")
    return worker.Worker(Library(env["lib"]), text=fake_text(), key="test-key", **kw)


def queue(source="page", text="pocket watch", state="queued", **extra):
    return rq.create("draw", state=state, approved="page", text=text, style="glossy", n=2, **dict({"from": source}, **extra))


@pytest.fixture(autouse=True)
def paid(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")


def killed_mid_draw(env):
    def boom(key, model, prompt, refs):
        raise Crash()

    w = make(env, image=boom)
    item = queue()
    with pytest.raises(Crash):
        w.handle_all()
    return item


def test_a_worker_killed_mid_draw_never_repeats_the_paid_call_and_fails_as_billed(env):
    item = killed_mid_draw(env)
    assert rq.get(item["id"])["state"] == "working"
    calls = []
    again = make(env, image=fake_image(calls))
    again.start()
    again.release_lock()
    again.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "failed" and got["error"] == "worker restarted during a paid draw; billed, press Redo"
    assert calls == []
    rows = [r for r in drawing.ledger()[0] if r["kind"] == "reserve"]
    assert len(rows) == 1 and rows[0]["request"] == item["id"]
    from skills.icons import budget
    kinds = [e["kind"] for e in budget.read_events()]
    assert "recover-billed" in kinds


def test_a_working_item_with_no_reserve_row_is_asked_again_and_its_yes_is_cleared(env):
    w = make(env, image=fake_image())
    item = queue(confirmed_at="2026-12-05T10:00:00Z", confirmed_by="page", seen={"day.images": 4})
    rq.update(item["id"], state="working")
    changed = dict(w.recover())
    got = rq.get(item["id"])
    assert changed[item["id"]] == "queued"
    assert got["confirmed_at"] is None and got["seen"] is None and got["confirmed_by"] is None


def test_a_fake_draw_cut_off_is_asked_again_it_cost_nothing(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "fake")

    def boom(*a):
        raise Crash()

    w = make(env)
    item = queue()
    monkeypatch.setattr(worker.fake, "cells", boom)
    with pytest.raises(Crash):
        w.handle_all()
    assert dict(make(env).recover())[item["id"]] == "queued"


def test_the_same_key_attaches_to_the_request_already_filed(env, monkeypatch):
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    args = ["draw", "pocket watch", "--style", "glossy", "--from", "mealy-admin", "--key", "abc123", "--wait", "0"]
    code, out, err = run(args)
    assert code == 6 and "a draw may be running (r-" in err
    first = [v for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("kind") == "draw"]
    code, out, err = run(args)
    again = [v for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("kind") == "draw"]
    assert code == 6 and len(first) == len(again) == 1 and first[0]["key"] == "abc123"


def test_the_same_text_style_and_source_is_a_duplicate_in_flight_and_redo_bypasses_it(env):
    older = queue(source="mealy-admin", state="awaiting-approval", created="2026-12-05T10:00:00Z")
    code, data, err = run_json(["draw", "pocket watch", "--style", "glossy", "--from", "mealy-admin"])
    assert code == 8 and data["code"] == "duplicate_in_flight", (code, data, err, os.environ.get("ICONS_DRAW"))
    assert data["error"] == "Not drawn. The same drawing is already running (%s). Nothing more was spent." % older["id"]
    # In the worker too: the newer of two requests for the same drawing is refused, a redo is not.
    w = make(env, image=fake_image())
    newer = queue(source="mealy-admin", created="2026-12-05T10:05:00Z")
    w.handle_all()
    got = rq.get(newer["id"])
    assert got["state"] == "failed" and got["code"] == "duplicate_in_flight"
    redo = queue(source="mealy-admin", redo=True, created="2026-12-05T10:06:00Z")
    w.handle_all()
    assert rq.get(redo["id"])["state"] == "ready"


def test_a_dropped_wait_prints_the_request_id_and_says_a_draw_may_be_running(env, monkeypatch):
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    code, out, err = run(["draw", "pocket watch", "--style", "glossy", "--from", "mealy-admin", "--wait", "0"])
    rid = next(v["id"] for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("kind") == "draw")
    assert code == 6
    assert "a draw may be running (%s). Check: icons status %s." % (rid, rid) in err


def test_a_dropped_ssh_after_the_request_was_filed_names_the_id(env, monkeypatch):
    import io
    from skills.icons import forward
    cfg = dict(forward.__dict__.get("DEFAULTS", {}), home="hub", remote_cli="~/icons.py")

    class Proc:
        def __init__(self, argv, **kw):
            self.stdout = io.BytesIO(b"request  r-3f2a   queued   (approved: mealy-admin)\n")
            self.stderr = io.BytesIO(b"Connection to hub closed by remote host.\n")

        def wait(self):
            return 255

    err = io.StringIO()
    code = forward.run(dict(cfg, home="hub", remote_cli="~/icons.py"), "draw", ["x"], out=io.StringIO(), err=err,
                       popen=Proc)
    assert code == 5
    assert "A draw may be running (r-3f2a). Check: icons status r-3f2a" in err.getvalue()
