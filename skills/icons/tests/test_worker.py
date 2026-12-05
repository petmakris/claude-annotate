"""The worker with a fake daemon and a fake Gemini (design 8, 9, 16.5): no port, approval, caps, recovery."""
import json
import os
import re
import threading

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import common, daemon, drawing, requests as rq, worker  # noqa: E402
from skills.icons.common import IconsError  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.kit import (add_styles, fake_image, fake_text, git_init, git_out, set_config, used_today,  # noqa: E402
                                    write_budget)


def make(env, calls=None, fail=None, text="ok"):
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    return worker.Worker(Library(env["lib"]), image=fake_image(calls, fail), text=fake_text(text), key="test-key")


def queue(env, state="queued", approved="page", source="page", n=4, created="2026-12-05T10:00:00Z", **extra):
    item = rq.create("draw", state=state, approved=approved, text="pocket watch", style="glossy", n=n,
                     **dict({"from": source}, **extra))
    item["created"] = created
    return rq.put(item)


def test_queued_to_ready_to_kept(env):
    calls = []
    w = make(env, calls)
    item = queue(env)
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "ready"
    assert [c["n"] for c in got["candidates"]] == [1, 2, 3, 4]
    assert got["candidates"][3]["flag"] == "tile" and "flag" not in got["candidates"][0]
    assert got["suggest"]["name"] == "pocket watch"
    assert len(calls) == 4 and calls[0]["key"] == "test-key"
    assert "No brands, logos, trademarks or real people." in calls[0]["prompt"]
    for c in got["candidates"]:
        assert os.path.isfile(os.path.join(env["lib"], c["file"]))
    env["daemon"].put("ans-" + item["id"], {"action": "keep", "n": 2, "name": "pocket watch"})
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "kept" and got["kept"]["ref"] == "glossy/pocket-watch"
    assert not os.path.isdir(os.path.join(env["lib"], "drafts", item["id"]))
    assert git_out(env["lib"], "log", "-1", "--format=%s") == "add glossy/pocket-watch"


def test_an_awaiting_approval_request_never_calls_gemini(env):
    calls = []
    w = make(env, calls)
    item = queue(env, state="awaiting-approval", approved=None, source="session")
    w.handle_all()
    assert calls == [] and rq.get(item["id"])["state"] == "awaiting-approval"
    env["daemon"].put("ans-" + item["id"], {"action": "approve"})
    w.handle_all()
    assert len(calls) == 4 and rq.get(item["id"])["state"] == "ready"
    assert rq.get(item["id"])["approved"] == "page"


def test_a_queued_request_with_no_valid_approval_is_sent_back_to_wait(env):
    calls = []
    w = make(env, calls)
    forged = queue(env, approved="auto:session", source="session")
    w.handle_all()
    assert calls == [] and rq.get(forged["id"])["state"] == "awaiting-approval"


def test_an_admin_source_is_auto_approved_by_the_config(env):
    assert drawing.approval("mealy-admin") == "auto:mealy-admin"
    assert drawing.approval("session") is None
    assert drawing.approval("nightly-e2e") is None
    assert drawing.approval("session", tty_yes=True) == "tty"
    assert drawing.approval("page") == "page"


def test_the_day_cap_the_per_source_cap_and_a_yes_at_the_edge(env):
    write_budget(env, limits={"day": {"images": 8}}, per_source_day={"default": 4})
    w = make(env)
    a = queue(env, approved="tty", source="session", created="2026-12-05T10:00:00Z")
    b = queue(env, approved="tty", source="session", created="2026-12-05T10:01:00Z")
    w.handle_all()
    assert rq.get(a["id"])["state"] == "ready"
    got = rq.get(b["id"])
    assert got["state"] == "failed" and got["code"] == "budget_blocked"
    assert got["error"] == "Not drawn. session used 4 of 4 images today. Raise it on the page (Budget, By source). Nothing was spent."
    # 4 + 4 is exactly 100% of the day: a confirm, so the page's request waits for a yes.
    c = queue(env, created="2026-12-05T10:02:00Z")
    w.handle_all()
    got = rq.get(c["id"])
    assert got["state"] == "awaiting-approval" and got["needs"] == "confirm"
    assert got["budget"]["text"] == "Day images would reach 100% (8 of 8). Say yes to draw."
    env["daemon"].put("ans-" + c["id"], {"action": "approve"})
    w.handle_all()
    assert rq.get(c["id"])["state"] == "ready"
    d = queue(env, created="2026-12-05T10:03:00Z")
    w.handle_all()
    got = rq.get(d["id"])
    assert got["state"] == "failed" and got["error"].startswith("Not drawn. Day images: 8 of 8 used. Nothing fits until")


def test_two_concurrent_reservations_cannot_overshoot_the_cap(env):
    write_budget(env, limits={"day": {"images": 6}})
    results = []

    def reserve(i):
        try:
            drawing.reserve("r-000%d" % i, 4, "page", "clay")
            results.append("ok")
        except IconsError as e:
            results.append(e.data["code"])

    threads = [threading.Thread(target=reserve, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["budget_blocked", "ok"]
    assert used_today() == 4


def test_a_blocked_cell_is_a_failed_cell_that_still_counts(env):
    from skills.icons.drawing import CellFailed
    w = make(env, fail={2: CellFailed("blocked by Gemini: SAFETY", billed=True)})
    item = queue(env)
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "ready"
    assert got["candidates"][1] == {"n": 2, "error": "blocked by Gemini: SAFETY", "billed": True}
    settle = [r for r in drawing.ledger()[0] if r["kind"] == "settle"][0]
    assert settle["blocked"] == 1 and used_today() == 4


def test_no_key_fails_the_request_and_spends_nothing(env):
    set_config(env, draw={"backend": "gemini"})
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    w = worker.Worker(Library(env["lib"]), image=fake_image(), text=fake_text())
    item = queue(env)
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "failed" and "no Gemini key" in got["error"]
    assert used_today() == 0


def test_a_failed_text_call_leaves_keep_off_until_every_language_is_filled(env):
    w = make(env, text=None)
    item = queue(env)
    w.handle_all()
    s = rq.get(item["id"])["suggest"]
    assert s["failed"] is True and s["keywords"]["el"] == []


def test_recovery_on_start(env):
    w = make(env)
    a = queue(env, state="working", candidates=[{"n": 1}, {"n": 2}])
    b = queue(env, state="working", candidates=[{"n": 1, "file": "drafts/x/1.webp", "clear": 0.6}, {"n": 2}])
    c = queue(env, state="awaiting-approval", approved=None, source="session", created="2026-12-04T10:00:00Z")
    d = queue(env, state="ready", created="2026-11-20T10:00:00Z")
    e = queue(env, state="kept", created="2026-10-01T10:00:00Z")
    changed = dict(w.recover(t=common.now().replace(year=2026, month=12, day=5)))
    assert changed[a["id"]] == "queued" and rq.get(a["id"])["error"] == "worker restarted: asked again"
    assert changed[b["id"]] == "failed" and rq.get(b["id"])["error"] == "worker restarted: kept the 1 pictures drawn"
    assert c["id"] not in changed and rq.get(c["id"])["state"] == "awaiting-approval"
    assert changed[d["id"]] == "expired"
    assert changed[e["id"]] == "deleted" and env["daemon"].get("req-" + e["id"]) is None
    archived = [json.loads(l) for l in open(os.path.join(env["state"], "requests.jsonl"))]
    assert [x["id"] for x in archived] == [e["id"]]


def test_start_takes_missed_queued_requests(env):
    calls = []
    w = make(env, calls)
    item = queue(env)
    w.run(once=True)
    assert rq.get(item["id"])["state"] == "ready" and len(calls) == 4
    status = env["daemon"].get("status")
    assert status["today"] == 4 and status["cap"] == 40 and status["key"] is True and status["worker"] is True
    assert status["dirty"] is False and status["unpushed"] == {"count": 0, "hours": 0} and status["month_images"] == 4


def test_a_dropped_stream_reconnects_and_lists_again(env):
    fake = env["daemon"]
    seen = []
    fake.frames = ["drop", ("connected", {}), ("item-changed", {"anchor": "ans-r-1234"})]
    # Asked once at the start, once after the reconnect, once on `connected`; the change answers.
    got = daemon.watch(lambda: (seen.append(1) or None) if len(seen) < 3 else "done", 60)
    assert got == "done" and fake.drops == 1 and len(seen) == 3


def test_a_pick_answer_marks_the_request_picked(env):
    w = make(env)
    item = rq.create("pick", state="open", asks=["bank"], **{"from": "session"})
    env["daemon"].put("ans-" + item["id"], {"action": "pick", "picks": {"bank": "fluent/bank"}})
    w.handle_all()
    assert rq.get(item["id"])["state"] == "picked" and rq.get(item["id"])["picks"] == {"bank": "fluent/bank"}


def test_an_answer_is_handled_once(env):
    calls = []
    w = make(env, calls)
    item = queue(env, state="awaiting-approval", approved=None, source="session")
    env["daemon"].put("ans-" + item["id"], {"action": "approve"})
    w.handle_all()
    w.handle_all()
    assert len(calls) == 4


def test_push_is_retried_with_pull_rebase(env, tmp_path):
    import subprocess
    w = make(env)
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "-C", env["lib"], "remote", "add", "origin", str(bare)], check=True)
    subprocess.run(["git", "-C", env["lib"], "push", "-q", "-u", "origin", "main"], check=True)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(bare), str(other)], check=True)
    for k, v in (("user.email", "o@example.com"), ("user.name", "O"), ("commit.gpgsign", "false")):
        subprocess.run(["git", "-C", str(other), "config", k, v], check=True)
    (other / "README").write_text("x")
    subprocess.run(["git", "-C", str(other), "add", "README"], check=True)
    subprocess.run(["git", "-C", str(other), "commit", "-q", "-m", "other"], check=True)
    subprocess.run(["git", "-C", str(other), "push", "-q"], check=True)
    item = queue(env)
    w.handle_all()
    env["daemon"].put("ans-" + item["id"], {"action": "keep", "n": 1})
    w.handle_all()
    assert rq.get(item["id"])["kept"]["pushed"] is True
    assert git_out(str(bare), "log", "-1", "--format=%s") == "add glossy/pocket-watch"


def test_the_worker_binds_no_port():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pattern = re.compile(r"http\.server|socketserver|\.bind\(|\.listen\(|web\.run_app|TCPSite|uvicorn")
    for name in os.listdir(here):
        if name.endswith(".py"):
            assert not pattern.search(open(os.path.join(here, name)).read()), name


def test_a_draw_the_page_files_itself_is_drawn(env):
    """The page writes its own `req-<id>` with a browser's time (design 3.3); `english` names a Greek subject."""
    calls = []
    w = make(env, calls)
    env["daemon"].put("req-r-0a1b", {"id": "r-0a1b", "proto": 2, "kind": "draw", "state": "queued", "approved": "page",
                                     "from": "page", "text": "ρολόι τσέπης", "style": "clay", "n": 2, "refs": ["fluent/watch"],
                                     "english": "pocket watch", "created": "2026-12-05T10:14:03.123Z"})
    w.handle_all()
    got = rq.get("r-0a1b")
    assert got["state"] == "ready" and len(calls) == 2
    assert calls[0]["refs"] == 2                       # the clay reference picture, then fluent/watch
    assert got["suggest"]["name"] == "pocket watch"


def test_a_picture_the_page_uploaded_becomes_a_draft_without_gemini(env):
    from skills.icons.tests.kit import mint_picture
    calls = []
    w = make(env, calls)
    up = env["tmp"] / "upload.png"
    up.write_bytes(mint_picture(128))
    env["daemon"].put("req-r-0c0d", {"id": "r-0c0d", "proto": 2, "kind": "add", "state": "queued", "approved": "page",
                                     "from": "page", "text": "drone", "upload": str(up), "created": "2026-12-05T10:14:03.123Z"})
    w.handle_all()
    got = rq.get("r-0c0d")
    assert calls == [] and got["state"] == "ready" and got["candidates"][0]["file"] == "drafts/r-0c0d/1.webp"
    assert got["suggest"]["name"] == "drone"
    assert used_today() == 0


def test_a_browser_time_expires_like_ours(env):
    w = make(env)
    env["daemon"].put("req-r-0e0f", {"id": "r-0e0f", "proto": 2, "kind": "draw", "state": "awaiting-approval",
                                     "from": "session", "text": "x", "created": "2026-11-20T10:14:03.123Z"})
    changed = dict(w.recover(t=common.now().replace(year=2026, month=12, day=5)))
    assert changed["r-0e0f"] == "expired"
