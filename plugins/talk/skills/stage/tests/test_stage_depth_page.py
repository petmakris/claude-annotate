"""A depth board on the stage page (stage.js under the DOM shim): the iframe, the camera messages it posts for each
frame, the wait for depth:ready, and the reader taking the camera back. The page inside the frame is the stub
(fixtures/depth_stub.html) in spirit: here its replies are sent by the test, as the shim runs no frame."""
import json
import shutil
from pathlib import Path

import pytest

from webcompanion.canvas import canvas
from skills.stage import model, scene
from skills.stage.tests.stage_page import StagePage, needs_node
from skills.stage.tests.test_depth import MANIFEST, project

pytestmark = needs_node

FRAME = "pane('tour').querySelector('iframe')"
CAMERAS = f"{FRAME}.contentWindow.posted.filter((m) => m.type === 'depth:camera').map((m) => [m.nodes.join('+'), m.animate])"
READY = f"message({{type: 'depth:ready', nodes: []}}, {FRAME}.contentWindow);"
USER = f"message({{type: 'depth:user'}}, {FRAME}.contentWindow);"


def _board(tmp_path, monkeypatch, targets):
    root = project(tmp_path, monkeypatch)
    src = model.parse_source("depth:" + MANIFEST, root)
    built, _ = scene.compile_scene(model.depth_model(src), [[scene.Verb("focus", keys=["node:" + i for i in ids])] for ids in targets], "Tour")
    # compile_scene numbers frames from 1; the rest frame is last
    page = StagePage(tmp_path / "stage")
    (tmp_path / "stage").mkdir()
    page.cwd = str(root)
    return page.show("tour", src, title="Tour", extra={"scene": built}), built


def test_the_iframe_has_no_sandbox_and_its_address_is_the_mounted_page(tmp_path, monkeypatch):
    page, _ = _board(tmp_path, monkeypatch, [["kitchen"]])
    page.open().check(f"[{FRAME}.getAttribute('sandbox'), {FRAME}.getAttribute('src'), pane('tour').querySelector('.visual').className]")
    page.check("document.querySelector('.meta, .pmeta, header.phead')?.textContent ?? null")
    sandbox, src, cls = page.run()[0]
    assert sandbox is None and cls == "visual depthb"
    assert src.startswith("/s/abc/mounts/") and "/index.html?rev=" in src


def test_frames_post_their_camera_in_order_and_animate_on_a_forward_step_only(tmp_path, monkeypatch):
    page, built = _board(tmp_path, monkeypatch, [["kitchen"], ["oven-door", "oven-fan"], ["tour"]])
    page.open().js(READY).send({"type": "stage:state", "front": "tour", "frames": {"tour": 0}, "keys": 0})
    for n, animate in ((1, True), (2, True), (3, True)):
        page.send({"type": "stage:frame", "view": "tour", "n": n, "animate": animate})
    page.send({"type": "stage:state", "front": "tour", "frames": {"tour": 2}, "keys": 0})   # a scrub back: a cut
    page.check(CAMERAS)
    got = page.run()[0]
    assert got[-4:] == [["kitchen", True], ["oven-door+oven-fan", True], ["tour", True], ["oven-door+oven-fan", False]], got


def test_a_frame_before_the_page_is_ready_waits_and_is_delivered_after_it(tmp_path, monkeypatch):
    page, _ = _board(tmp_path, monkeypatch, [["kitchen"], ["oven"]])
    page.open()
    page.send({"type": "stage:frame", "view": "tour", "n": 1, "animate": True})
    page.send({"type": "stage:frame", "view": "tour", "n": 2, "animate": True}).check(CAMERAS)
    page.js(READY).check(CAMERAS)
    before, after = page.run()
    assert before == [] and after == [["oven", False]]  # only the newest, and a cut: the page has just loaded


def test_the_frames_load_event_after_ready_keeps_the_camera_going(tmp_path, monkeypatch):
    # the real page posts depth:ready while it loads, so the frame's load event comes after it (a live call, 10 December 2026)
    page, _ = _board(tmp_path, monkeypatch, [["kitchen"], ["oven"]])
    page.open().js(READY).js(f"{FRAME}.dispatchEvent(new Event('load'));")
    page.send({"type": "stage:state", "front": "tour", "frames": {"tour": 0}, "keys": 0})
    page.send({"type": "stage:frame", "view": "tour", "n": 1, "animate": True}).check(CAMERAS)
    assert page.run()[0][-1] == ["kitchen", True]


def test_the_rest_frame_posts_nothing_the_camera_holds(tmp_path, monkeypatch):
    page, built = _board(tmp_path, monkeypatch, [["kitchen"]])
    page.open().js(READY).send({"type": "stage:state", "front": "tour", "frames": {"tour": 0}, "keys": 0})
    page.send({"type": "stage:frame", "view": "tour", "n": 1, "animate": True}).check(CAMERAS)
    page.send({"type": "stage:frame", "view": "tour", "n": built["rest"], "animate": True}).check(CAMERAS)
    one, two = page.run()
    assert one == [["kitchen", True]] and two == one


def test_the_reader_taking_the_camera_turns_follow_off_and_following_again_resends_it(tmp_path, monkeypatch):
    page, _ = _board(tmp_path, monkeypatch, [["kitchen"], ["oven"]])
    page.open().js(READY).send({"type": "stage:state", "front": "tour", "frames": {"tour": 0}, "keys": 0})
    page.send({"type": "stage:frame", "view": "tour", "n": 1, "animate": True})
    page.send({"type": "stage:frame", "view": "tour", "n": 2, "animate": True})
    page.js(USER).check("[follows(), !document.querySelector('.follow').hidden]")
    page.send({"type": "stage:follow", "on": True}).check(f"[follows(), {CAMERAS}.slice(-1)[0]]")
    off, on = page.run()
    assert off == [[False], True]
    assert on == [[False, True], ["oven", True]]


def test_a_message_from_another_window_is_ignored(tmp_path, monkeypatch):
    page, _ = _board(tmp_path, monkeypatch, [["kitchen"]])
    page.open().js("message({type: 'depth:user'}, {});")
    page.send({"type": "stage:frame", "view": "tour", "n": 1, "animate": True}).check(CAMERAS)
    page.check("follows()")
    cams, follow = page.run()
    assert cams == [] and follow == []   # never ready, and the stranger's depth:user turned nothing off


def test_the_theme_reaches_the_iframe(tmp_path, monkeypatch):
    page, _ = _board(tmp_path, monkeypatch, [["kitchen"]])
    page.open().send({"type": "stage:theme", "theme": "dark"})
    page.check(f"{FRAME}.contentWindow.posted.filter((m) => m.type === 'stage:theme').map((m) => m.theme)")
    assert page.run()[-1][-1] == "dark"
