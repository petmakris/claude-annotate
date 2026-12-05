"""The fake drawing backend: free, local, no network, no key; marked everywhere; never kept in the real library."""
import json
import os
import subprocess
import urllib.request

import pytest

pytest.importorskip("numpy")
PIL = pytest.importorskip("PIL.Image")

from skills.icons import budget_report, drawing, fake, keep as keeping, requests as rq, worker  # noqa: E402
from skills.icons.common import IconsError  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.kit import (add_styles, git_init, git_out, run, run_json, set_config, used_today,  # noqa: E402
                                    write_budget)

KW = {"en": ["camera"], "el": ["κάμερα"], "es": ["cámara"], "fr": ["appareil"], "it": ["fotocamera"]}


@pytest.fixture
def offline(env, monkeypatch):
    """No network and no key: any attempt to reach Gemini or read a key fails the test."""
    monkeypatch.delenv("ICONS_DRAW", raising=False)

    def no_net(*a, **k):
        raise AssertionError("the fake backend reached the network")

    def no_key(*a, **k):
        raise AssertionError("the fake backend asked for a Gemini key")

    monkeypatch.setattr(urllib.request, "urlopen", no_net)
    monkeypatch.setattr(drawing, "api_key", no_key)
    add_styles(env["lib"])
    git_init(env["tmp"] / "library")
    return env


def queue(text="camera", style="glossy", n=4, source="page"):
    return rq.create("draw", state="queued", approved="page", text=text, style=style, n=n, **{"from": source})


def test_the_backend_is_fake_until_a_key_is_known_and_follows_the_env_and_the_config(env, monkeypatch):
    monkeypatch.delenv("ICONS_DRAW", raising=False)
    assert fake.backend() == "fake"
    set_config(env, key_command="/bin/false")  # a key command alone is never run to decide
    assert fake.backend() == "fake"
    assert fake.backend(key="injected") == "gemini"
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert fake.backend() == "gemini"
    set_config(env, draw={"backend": "fake"})
    assert fake.backend() == "fake"
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    assert fake.backend() == "gemini"
    monkeypatch.setenv("ICONS_DRAW", "dall-e")
    with pytest.raises(IconsError):
        fake.backend()
    monkeypatch.delenv("ICONS_DRAW")
    set_config(env, draw={"backend": "midjourney"})
    with pytest.raises(IconsError):
        fake.backend()


def test_a_fake_draw_makes_n_stamped_candidates_with_no_key_and_no_network(offline):
    w = worker.Worker(Library(offline["lib"]))
    item = queue(n=3)
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "ready" and got["backend"] == "fake" and got["model"] == "fake (test drawing)"
    assert [c["n"] for c in got["candidates"]] == [1, 2, 3]
    assert all(c["fake"] is True for c in got["candidates"])
    raw = PIL.open(os.path.join(offline["lib"], got["candidates"][0]["raw"])).convert("RGB")
    # The TEST stamp: a red band near the bottom middle.
    reds = sum(1 for x in range(raw.width // 3, 2 * raw.width // 3)
               for y in range(raw.height * 3 // 4, raw.height)
               if raw.getpixel((x, y))[0] > 170 and raw.getpixel((x, y))[1] < 80)
    assert reds > 200
    s = got["suggest"]
    assert s["name"] == "camera" and drawing.keywords_complete(s["keywords"])


def test_the_nearest_picture_is_taken_in_the_chosen_style_first(offline):
    lib = Library(offline["lib"])
    styles = {e["style"] for e in lib.catalog()}
    assert "glossy" in styles
    got = fake.nearest(lib, "anything at all", "glossy", 4)
    assert len(got) == 4 and got[0]["style"] == "glossy"
    assert fake.nearest(lib, "camera", "glossy", 1)[0]["ref"] == "shared-glossy/camera"
    assert fake.nearest(lib, "camera", "flat", 1)[0]["ref"] == "noto-flat/camera"
    # No glossy bread: the nearest picture in any style is taken next.
    assert fake.nearest(lib, "bread", "glossy", 2)[0]["ref"] == "fluent/bread"


def test_a_fake_draw_costs_nothing_in_the_ledger_and_is_never_counted(offline):
    write_budget(offline, limits={"day": {"images": 5}})
    w = worker.Worker(Library(offline["lib"]))
    first = queue(n=4)
    w.handle_all()
    rows = [r for r in drawing.ledger()[0] if r["request"] == first["id"]]
    assert {r["kind"] for r in rows} == {"reserve", "settle", "text"}
    assert all(r["backend"] == "fake" and r["est_usd"] == 0 for r in rows)
    # Test drawings are free and never counted: the next four draw past a cap of 5.
    assert used_today() == 0
    second = queue(n=4)
    w.handle_all()
    assert rq.get(second["id"])["state"] == "ready"
    tbl = budget_report.spend_table()
    assert tbl["rows"] == {} and tbl["fakes"] == 8


def test_a_redo_of_a_test_drawing_draws_again_on_the_fake_backend(offline):
    w = worker.Worker(Library(offline["lib"]))
    item = queue(n=2)
    w.handle_all()
    offline["daemon"].put("ans-" + item["id"], {"action": "redo", "n": 1, "note": "bluer"})
    did = w.handle_all()
    new_id = next(d[2] for d in did if d[1] == "redo")
    got = rq.get(new_id)
    assert got["state"] == "ready" and got["backend"] == "fake" and got["parent"] == item["id"]


def test_a_keep_of_a_test_drawing_is_refused_in_the_real_library(offline):
    w = worker.Worker(Library(offline["lib"]))
    item = queue(n=2)
    w.handle_all()
    before = git_out(offline["lib"], "rev-parse", "HEAD")
    code, data, err = run_json(["keep", item["id"], "1", "--name", "camera", "--force"])
    assert code == 2
    assert "is a test drawing (fake backend)" in data["error"]
    assert git_out(offline["lib"], "rev-parse", "HEAD") == before
    assert not os.path.isdir(os.path.join(offline["lib"], "own", "glossy", "camera"))
    assert rq.get(item["id"])["state"] == "ready"


def test_the_page_keep_of_a_test_drawing_is_refused_with_the_reason_on_the_request(offline):
    w = worker.Worker(Library(offline["lib"]))
    item = queue(n=1)
    w.handle_all()
    offline["daemon"].put("ans-" + item["id"], {"action": "keep", "n": 1, "name": "camera"})
    w.handle_all()
    got = rq.get(item["id"])
    assert got["state"] == "ready" and "is a test drawing" in got["error"]


def test_a_test_drawing_is_kept_in_a_test_copy_with_no_remote(offline, monkeypatch, tmp_path):
    w = worker.Worker(Library(offline["lib"]))
    item = queue(n=1)
    w.handle_all()
    copy = tmp_path / "copy"
    code, data, err = run_json(["test-library", str(copy)])
    assert code == 0, err
    assert data["test_copy"] is True and fake.is_test_copy(str(copy))
    assert git_out(copy, "remote") == ""
    assert git_out(copy, "status", "--porcelain") == ""
    # The worker's drafts sit in the library it drew into; Keep reads the copy.
    os.makedirs(copy / "drafts")
    os.rename(os.path.join(offline["lib"], "drafts", item["id"]), copy / "drafts" / item["id"])
    monkeypatch.setenv("ICON_LIBRARY", str(copy))
    res = keeping.keep(Library(str(copy)), rq.get(item["id"]), 1, name="test camera", keywords=KW)
    assert res["ref"] == "glossy/test-camera" and res["pushed"] is False
    meta = json.load(open(copy / "own" / "glossy" / "test-camera" / "icon.json"))
    assert meta["backend"] == "fake" and meta["model"] == "fake (test drawing)"
    assert git_out(offline["lib"], "log", "-1", "--format=%s") == "fixture"


def test_test_library_refuses_a_folder_that_is_not_a_test_copy(offline, tmp_path):
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "x").write_text("mine")
    code, out, err = run(["test-library", str(busy)])
    assert code == 2 and "is not a test copy" in err
    assert (busy / "x").read_text() == "mine"


def test_icons_draw_from_the_terminal_says_test_drawings_and_cost_0(offline, monkeypatch):
    w = worker.Worker(Library(offline["lib"]))
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    created = []
    real_create = rq.create

    def create(*a, **k):
        item = real_create(*a, **k)
        created.append(item["id"])
        w.handle_all()
        return item
    monkeypatch.setattr(rq, "create", create)
    code, out, err = run(["draw", "camera", "--style", "glossy", "-n", "2", "--from", "mealy-admin"])
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == "backend  fake: test drawings from the library, stamped TEST, no cost, no network"
    assert any(l.startswith("drawing  1/2  2/2") and l.endswith("fake (test drawing)") for l in lines)
    assert any(l == "cost     2 images   $0.00 (test drawings, no cost)   today 0 of 40" for l in lines)
    code, out, err = run(["spend"])
    assert "test     2 of these images were test drawings (fake backend), at no cost and not counted" in out.splitlines()
