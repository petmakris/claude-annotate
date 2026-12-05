"""The backend is read from the config at each draw, and the status says what the draw used (design 7.1)."""
import pytest

pytest.importorskip("numpy")
pytest.importorskip("PIL.Image")

from skills.icons import daemon, requests as rq, worker
from skills.icons.library import Library
from skills.icons.tests.kit import add_styles, fake_image, fake_text, git_init, set_config


def queue(i):
    return rq.create("draw", state="queued", approved="page", text="thing %d" % i, style="glossy", n=1,
                     created="2026-12-05T10:%02d:00Z" % i, **{"from": "page"})


def test_changing_draw_backend_while_the_worker_runs_takes_effect_on_the_next_draw(env):
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    calls = []
    w = worker.Worker(Library(env["lib"]), image=fake_image(calls), text=fake_text(), key="k")
    set_config(env, draw={"backend": "gemini"})
    first = queue(1)
    w.handle_all()
    assert rq.get(first["id"])["backend"] == "gemini" and len(calls) == 1
    assert daemon.backend().get("status")["budget"]["backend"] == "gemini" == daemon.backend().get("status")["backend"]
    set_config(env, draw={"backend": "fake"})                                   # no restart
    second = queue(2)
    w.handle_all()
    got = rq.get(second["id"])
    assert got["backend"] == "fake" and got["model"] == "fake (test drawing)" and len(calls) == 1
    status = daemon.backend().get("status")
    assert status["budget"]["backend"] == "fake" == status["backend"] == status["draw"]
    set_config(env, draw={"backend": "gemini"})
    third = queue(3)
    w.handle_all()
    assert rq.get(third["id"])["backend"] == "gemini" and len(calls) == 2


def test_a_request_filed_as_fake_stays_free_even_when_the_worker_would_pay(env):
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    calls = []
    w = worker.Worker(Library(env["lib"]), image=fake_image(calls), text=fake_text(), key="k")
    set_config(env, draw={"backend": "gemini"})
    item = rq.create("draw", state="queued", approved="page", text="x", style="glossy", n=1, backend="fake", **{"from": "page"})
    w.handle_all()
    assert rq.get(item["id"])["backend"] == "fake" and calls == []
