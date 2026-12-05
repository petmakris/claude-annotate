"""Phone pushes: once per (period, limit, level), kept only after a 2xx, the 12 texts pinned (design 14)."""
import json
import os

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import budget, budget_ops, common, drawing, requests as rq, worker  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.budget_kit import FakeNtfy, at, pin_now, put_rows, reserve_row  # noqa: E402
from skills.icons.tests.kit import (add_styles, fake_image, fake_text, git_init, run, set_config,  # noqa: E402
                                    write_budget)

BUDGET_CLICK = "https://companion.example/s/icons/#budget"
REQUESTS_CLICK = "https://companion.example/s/icons/#requests"


@pytest.fixture
def ntfy(env, monkeypatch):
    server = FakeNtfy()
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    set_config(env, notify={"url": server.url, "topic": "lungo"}, google={"isolated": True})
    # A ledger that already holds a real draw, so "first real drawing" is not part of every test.
    put_rows(env, [reserve_row("r-0", "2026-11-01T10:00:00Z", 1, day="2026-11-01", month="2026-11")])
    yield server
    server.close()


def yes(**seen):
    return {"confirmed_at": common.stamp(), "confirmed_by": "page", "seen": seen}


def make(env, image=None):
    add_styles(env["lib"])
    if not os.path.isdir(os.path.join(env["lib"], ".git")):
        git_init(env["tmp"] / "library")
    return worker.Worker(Library(env["lib"]), image=image or fake_image(), text=fake_text(), key="k")


def row(ntfy, i=-1):
    return (ntfy.posts[i]["body"], ntfy.posts[i]["priority"], ntfy.posts[i]["click"])


def test_a_warn_line_crossed_pushes_once_and_never_again_at_the_same_level(env, ntfy):
    write_budget(env, limits={"day": {"images": 10}})
    drawing.reserve("r-4001", 5, "page", "clay")
    assert row(ntfy) == ("Icons: day images at 50% (5 of 10). Drawing goes on.", "default", BUDGET_CLICK)
    n = len(ntfy.posts)
    drawing.reserve("r-4002", 1, "page", "clay")
    assert len(ntfy.posts) == n
    assert ntfy.posts[0]["path"] == "/lungo" and ntfy.posts[0]["title"] == "Icons budget"


def test_a_confirm_line_crossed_pushes_high_priority(env, ntfy):
    write_budget(env, limits={"day": {"images": 10}})
    drawing.reserve("r-4001", 5, "page", "clay")
    drawing.reserve("r-4002", 2, "page", "clay", confirm=yes(**{"day.images": 7}))
    assert row(ntfy) == ("Icons: day images at 70% (7 of 10). Draws now need a yes.", "high", BUDGET_CLICK)
    drawing.reserve("r-4003", 1, "page", "clay", confirm=yes(**{"day.images": 8}))
    assert len(ntfy.posts) == 2


def test_the_first_block_of_a_period_pushes_once(env, ntfy):
    write_budget(env, limits={"day": {"images": 10}})
    drawing.reserve("r-4001", 7, "page", "clay", confirm=yes(**{"day.images": 7}))
    for i in range(2):
        with pytest.raises(common.IconsError):
            drawing.reserve("r-400%d" % (2 + i), 4, "page", "clay")
    blocks = [p for p in ntfy.posts if "not drawn" in p["body"]]
    assert [(b["body"], b["priority"], b["click"]) for b in blocks] == [
        ("Icons: not drawn. Day images 7 of 10. Nothing was spent.", "high", BUDGET_CLICK)]


def test_a_burst_pushes_at_the_confirm_line_only(env, ntfy):
    write_budget(env, limits={"burst": {"images": 4}})
    drawing.reserve("r-4001", 4, "page", "clay", confirm=yes(burst=4))
    assert row(ntfy) == ("Icons: 4 images in 15 minutes. Slow down?", "default", BUDGET_CLICK)


def test_a_session_waits_for_your_yes_only_for_a_source_the_config_does_not_auto_approve(env, ntfy, monkeypatch):
    code, out, err = run(["draw", "x", "--style", "glossy", "--from", "session"])
    assert code == 6
    assert row(ntfy) == ("Icons: a session waits for your yes (4 images, about $0.28).", "default", REQUESTS_CLICK)
    n = len(ntfy.posts)
    write_budget(env, limits={"day": {"images": 4}})
    w = make(env)
    for source in ("mealy-admin", "session"):
        rq.create("draw", state="queued", approved="tty" if source == "session" else "auto:mealy-admin",
                  text="y" + source, style="glossy", n=4, **{"from": source})
    w.handle_all()
    waits = [p for p in ntfy.posts[n:] if "waits for your yes" in p["body"]]
    assert len(waits) == 1                                               # not for mealy-admin: it auto-approves


def test_paused_and_resumed_name_who_and_why(env, ntfy, monkeypatch):
    pin_now(monkeypatch, "2026-12-17T13:12:03Z")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc123456789")
    monkeypatch.setenv("CLAUDE_LAUNCH_PROFILE", "job")
    budget_ops.perform("pause", {"reason": "too many tests", "until": "16:05"}, {"source": "session", "person": False})
    assert row(ntfy) == ("Icons: drawing paused by session (job abc12345): too many tests, until 16:05.", "default", BUDGET_CLICK)
    budget_ops.perform("resume", {}, {"source": "tty", "person": True})
    assert row(ntfy) == ("Icons: drawing resumed by tty.", "default", BUDGET_CLICK)


def test_a_changed_limit_is_pushed_raised_or_lowered(env, ntfy):
    budget_ops.perform("set", {"key": "month.usd", "value": "30"}, {"source": "page", "person": True})
    assert row(ntfy) == ("Icons: month dollars raised $25.00 to $30.00 by page.", "default", BUDGET_CLICK)
    budget_ops.perform("set", {"key": "month.usd", "value": "25"}, {"source": "cli", "person": False})
    assert row(ntfy) == ("Icons: month dollars lowered $30.00 to $25.00 by cli.", "default", BUDGET_CLICK)


def test_the_first_real_draw_after_the_backend_flips_is_pushed_once(env, monkeypatch):
    server = FakeNtfy()
    set_config(env, notify={"url": server.url, "topic": "lungo"})
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    drawing.reserve("r-4001", 1, "page", "clay")
    drawing.reserve("r-4002", 1, "page", "clay")
    server.close()
    firsts = [p for p in server.posts if "first real" in p["body"]]
    assert [(p["body"], p["priority"]) for p in firsts] == [("Icons: first real drawing. Gemini is now paying.", "default")]


def test_an_unreadable_budget_file_is_pushed_high_priority(env, ntfy):
    open(os.path.join(env["state"], "budget.json"), "w").close()
    with pytest.raises(common.IconsError):
        drawing.reserve("r-4001", 1, "page", "clay")
    assert row(ntfy) == ("Icons: not drawing. The budget file cannot be read.", "high", BUDGET_CLICK)


def test_a_settle_that_went_over_a_cap_is_pushed_high_priority(env, ntfy):
    write_budget(env, limits={"day": {"usd": 0.25}})
    w = make(env)
    drawing.reserve("r-4001", 1, "page", "clay")
    tries = [{"class": "5xx", "usage": None}, {"class": "5xx", "usage": None},
             {"class": "ok", "usage": {"promptTokenCount": 10, "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 2000}]}}]
    drawing.settle("r-4001", "page", "clay", tries, 0, 2, entry=budget.DEFAULT_PRICES["models"]["gemini-3.1-flash-image"]["1K"])
    w._after_settle()
    over = [p for p in ntfy.posts if "after retries" in p["body"]]
    assert [(p["body"], p["priority"], p["click"]) for p in over] == [("Icons: day dollars $0.26 of $0.25 after retries.", "high", BUDGET_CLICK)]
    w._after_settle()
    assert len([p for p in ntfy.posts if "after retries" in p["body"]]) == 1


def test_a_billed_draw_cut_off_by_a_restart_is_pushed_with_a_link_to_the_requests(env, ntfy):
    w = make(env)
    drawing.reserve("r-4001", 2, "page", "clay")
    item = rq.create("draw", state="working", approved="page", text="x", style="clay", n=2, **{"from": "page"})
    drawing.reserve(item["id"], 1, "page", "clay")
    w.recover()
    cut = [p for p in ntfy.posts if "cut off" in p["body"]]
    assert [(p["body"], p["priority"], p["click"]) for p in cut] == [
        ("Icons: a draw was cut off by a restart and billed. Not repeated. Redo on the page.", "high", REQUESTS_CLICK)]


def test_a_drift_against_google_is_pushed_at_19_percent_and_not_at_4(env, ntfy, monkeypatch):
    pin_now(monkeypatch, "2026-12-03T07:00:00Z")
    os.unlink(os.path.join(env["state"], "spend.jsonl"))
    put_rows(env, [reserve_row("r-0aaa", "2026-11-20T10:00:00Z", 4, est=13.90, day="2026-11-20", month="2026-11")])
    low = budget_ops.trueup("2026-11", "12.60", "CHF", "1.148")
    assert low["drift_pct"] == 4 and low["over"] is False and not [p for p in ntfy.posts if "drift" in p["body"]]
    high = budget_ops.trueup("2026-11", "14.40", "CHF", "1.148")
    assert high["drift_pct"] == 19
    drift = [p for p in ntfy.posts if "drift" in p["body"]]
    assert [(p["body"], p["priority"]) for p in drift] == [("Icons: November ledger $13.90, Google CHF 14.40: drift 19%.", "high")]


def test_a_failed_post_is_retried_at_the_next_event_and_its_key_is_written_only_after_a_2xx(env, ntfy):
    write_budget(env, limits={"day": {"images": 12}})
    ntfy.fail = True
    drawing.reserve("r-4001", 6, "page", "clay")
    state = json.load(open(os.path.join(env["state"], "budget-notify.json")))
    assert ntfy.posts == [] and state["sent"] == {} and len(state["pending"]) == 1
    ntfy.fail = False
    drawing.reserve("r-4002", 1, "page", "clay")                                  # the next event
    assert ntfy.texts() == ["Icons: day images at 50% (6 of 12). Drawing goes on."]
    state = json.load(open(os.path.join(env["state"], "budget-notify.json")))
    assert state["pending"] == [] and any(k.endswith(":day.images:warn") for k in state["sent"])
    drawing.reserve("r-4003", 1, "page", "clay")
    assert len(ntfy.posts) == 1


def test_the_key_starts_again_when_the_period_rolls(env, ntfy, monkeypatch):
    move = pin_now(monkeypatch, "2026-12-17T10:00:00Z")
    write_budget(env, limits={"day": {"images": 10}})
    drawing.reserve("r-4001", 5, "page", "clay")
    move("2026-12-18T10:00:00Z")
    drawing.reserve("r-4002", 5, "page", "clay")
    assert ntfy.texts().count("Icons: day images at 50% (5 of 10). Drawing goes on.") == 2


def test_a_dead_server_never_stops_a_draw(env, monkeypatch):
    server = FakeNtfy()
    url = server.url
    server.close()
    set_config(env, notify={"url": url, "topic": "lungo"})
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    write_budget(env, limits={"day": {"images": 10}})
    row_ = drawing.reserve("r-4001", 5, "page", "clay")
    assert row_["kind"] == "reserve"
    assert [e for e in budget.read_events() if e["kind"] == "push" and e["sent"] is False]


def test_with_no_address_there_is_no_push_and_the_log_says_so(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    write_budget(env, limits={"day": {"images": 10}})
    drawing.reserve("r-4001", 5, "page", "clay")
    assert [e for e in budget.read_events() if e["kind"] == "push" and e["sent"] is False]
