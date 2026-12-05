"""Guards that pin one fix each; the others live beside the tests of their layer (see DONE for the list)."""
import os

import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import budget, common, drawing, requests as rq, worker
from skills.icons.common import IconsError
from skills.icons.library import Library
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init


def test_settle_and_naming_rows_wait_for_the_ledger_lock(env, monkeypatch):
    drawing.reserve("r-6001", 1, "page", "clay")
    real = drawing.flock
    monkeypatch.setattr(drawing, "flock", lambda name, wait=None: real(name, wait=0.3 if wait else wait))
    fd = drawing.hold("ledger.lock")                       # a reserve in another process is mid-write
    try:
        with pytest.raises(IconsError) as e:
            drawing.settle("r-6001", "page", "clay", [{"class": "ok", "usage": None}], 0, 0)
        assert "ledger is busy" in e.value.message
        with pytest.raises(IconsError):
            drawing.text_row("r-6001", "page", "clay", "gemini", [], None, "m")
    finally:
        os.close(fd)
    assert [r["kind"] for r in drawing.ledger()[0]] == ["reserve"]


def test_a_request_withdrawn_while_the_worker_waited_for_the_lock_is_not_drawn(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    calls = []
    w = worker.Worker(Library(env["lib"]), image=fake_image(calls), text=fake_text(), key="k")
    item = rq.create("draw", state="queued", approved="page", text="x", style="glossy", n=2, **{"from": "page"})
    real = drawing.flock

    def flock(name, wait=None):
        if name == "lock":                                 # the page discards the request while the worker waits
            rq.update(item["id"], state="withdrawn")
        return real(name, wait=wait)

    monkeypatch.setattr(drawing, "flock", flock)
    assert w.draw(item["id"]) == (item["id"], "skipped", "withdrawn")
    assert calls == [] and drawing.ledger()[0] == []
