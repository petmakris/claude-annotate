"""A paid draw is refused whenever the budget, the ledger, the clock, the switch or a price cannot be trusted (design 7.2, 18)."""
import json
import os

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import budget, common, drawing, worker  # noqa: E402
from skills.icons.common import IconsError  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.budget_kit import at, pin_now, put_rows, reserve_row  # noqa: E402
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init  # noqa: E402


def reserve(**kw):
    return drawing.reserve("r-2000", 1, "page", "clay", **kw)


def refused(**kw):
    with pytest.raises(IconsError) as e:
        reserve(**kw)
    return e.value


def budget_file(env):
    return os.path.join(env["state"], "budget.json")


@pytest.mark.parametrize("content,why", [(None, "budget.json: missing"), ("", "budget.json: zero length"),
                                         ("{not json", "not valid JSON"), ('{"v": 2}', "version 2 is not known"),
                                         ('{"v": 1, "limits": {}}', "limits.burst is missing")])
def test_a_budget_file_that_cannot_be_read_stops_paid_drawing_and_never_fake(env, content, why):
    if content is None:
        os.unlink(budget_file(env))
    else:
        open(budget_file(env), "w").write(content)
    err = refused()
    assert err.code == 8 and err.data["code"] == "budget_unreadable" and why in err.message
    assert reserve(backend="fake")["backend"] == "fake"


def test_a_model_with_no_price_is_refused_before_anything_is_reserved(env):
    err = refused(model="gemini-9-image")
    assert err.data["code"] == "budget_unpriced_model"
    assert err.message == "Not drawn. No price for gemini-9-image at 1K. Add it on the Rules card. Nothing was spent."
    assert drawing.ledger()[0] == []


def test_a_bad_line_in_the_middle_of_the_ledger_is_refused_with_its_line_number(env):
    path = os.path.join(env["state"], "spend.jsonl")
    open(path, "w").write(json.dumps(reserve_row("r-1", "2026-12-01T10:00:00Z", 1)) + "\nnot json\n" +
                          json.dumps(reserve_row("r-2", "2026-12-01T10:01:00Z", 1)) + "\n")
    err = refused()
    assert err.data["code"] == "budget_unreadable" and "spend.jsonl: line 2 is damaged" in err.message


def test_a_torn_last_line_is_tolerated_and_the_next_row_starts_whole(env):
    path = os.path.join(env["state"], "spend.jsonl")
    good = json.dumps(reserve_row("r-1", "2026-12-01T10:00:00Z", 1))
    open(path, "w").write(good + '\n{"ts": "2026-12-01T10:01:00Z", "kind": "res')
    reserve()
    lines = open(path).read().split("\n")
    assert lines[-1] == "" and all(json.loads(l) for l in lines[:-1]) and len(lines) == 3
    assert json.loads(lines[1])["request"] == "r-2000"
    assert open(path + ".bad").read() == '{"ts": "2026-12-01T10:01:00Z", "kind": "res\n'
    assert drawing.ledger()[1] == []


def test_an_append_error_cuts_the_file_back_and_the_draw_never_calls_gemini(env, monkeypatch):
    path = os.path.join(env["state"], "spend.jsonl")
    open(path, "w").write(json.dumps(reserve_row("r-1", "2026-12-01T10:00:00Z", 1)) + "\n")
    size = os.path.getsize(path)

    def full(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(drawing.os, "fsync", full)
    err = refused()
    assert "cannot write the spend ledger" in err.message and "Nothing was spent" in err.message
    assert os.path.getsize(path) == size


def test_a_worker_that_cannot_write_the_ledger_fails_the_request_without_a_call(env, monkeypatch):
    from skills.icons import requests as rq
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    calls = []
    w = worker.Worker(Library(env["lib"]), image=fake_image(calls), text=fake_text(), key="k")
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    monkeypatch.setattr(drawing.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(28, "full")))
    item = rq.create("draw", state="queued", approved="page", text="x", style="clay", n=2, **{"from": "page"})
    w.handle_all()
    assert calls == [] and rq.get(item["id"])["state"] == "failed"


def test_totals_below_the_watermark_are_refused(env):
    reserve()
    open(os.path.join(env["state"], "spend.jsonl"), "w").close()      # the ledger was cut to nothing
    err = refused()
    assert err.data["code"] == "budget_unreadable" and "shorter than its watermark" in err.message


def test_a_ledger_row_11_minutes_ahead_of_the_clock_is_refused_and_9_is_allowed(env, monkeypatch):
    pin_now(monkeypatch, "2026-12-17T13:00:00Z")
    put_rows(env, [reserve_row("r-1", "2026-12-17T13:11:00Z", 1)])
    err = refused()
    assert "clock is behind the ledger by 11 min" in err.message
    os.unlink(os.path.join(env["state"], "spend.jsonl"))
    put_rows(env, [reserve_row("r-1", "2026-12-17T13:09:00Z", 1)])
    assert reserve()["kind"] == "reserve"


def test_a_pause_whose_end_has_passed_is_not_a_pause(env, monkeypatch):
    pin_now(monkeypatch, "2026-12-17T13:00:00Z")
    open(os.path.join(env["tmp"], "PAUSED"), "w").write(json.dumps({"reason": "x", "until": "2026-12-17T12:59:00Z"}))
    assert reserve()["kind"] == "reserve"
    assert budget.read_switch()["paused"] is False


@pytest.mark.parametrize("content", ["", "garbage", "[1, 2]", "null"])
def test_an_empty_or_malformed_pause_file_pauses_with_no_end(env, content):
    open(os.path.join(env["tmp"], "PAUSED"), "w").write(content)
    sw = budget.read_switch()
    assert sw["paused"] is True and sw["until"] is None
    assert refused().data["code"] == "budget_off"
    assert refused(backend="fake").data["code"] == "budget_off"          # off is off, even for the free drawings


def test_the_ledger_lock_is_waited_for_ten_seconds_then_the_draw_is_refused_busy(env, monkeypatch):
    waits = []
    real = drawing.flock

    def short(name, wait=None):
        waits.append((name, wait))
        return real(name, wait=0.3 if wait else wait)

    monkeypatch.setattr(drawing, "flock", short)
    fd = drawing.hold("ledger.lock")
    try:
        err = refused()
    finally:
        os.close(fd)
    assert ("ledger.lock", 10) in waits
    assert err.data["code"] == "budget_unreadable" and "ledger busy" in err.message


def test_the_readers_never_raise_on_a_damaged_ledger_or_budget(env, monkeypatch):
    path = os.path.join(env["state"], "spend.jsonl")
    open(path, "w").write(json.dumps(reserve_row("r-1", "2026-12-01T10:00:00Z", 1)) + "\ngarbage\n" +
                          json.dumps(reserve_row("r-2", "2026-12-01T10:01:00Z", 1)) + "\n{torn")
    open(budget_file(env), "w").write("")
    rows, problems = drawing.ledger()
    assert len(rows) == 2 and [p["kind"] for p in problems] == ["damaged", "torn"]
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    status = worker.Worker(Library(env["lib"]), key="k").write_status()
    assert status["budget"]["state"] == "unreadable" and "damaged" in " ".join(status["budget"]["problems"])
    from skills.icons import budget_report
    assert budget_report.rollup()["problems"]
