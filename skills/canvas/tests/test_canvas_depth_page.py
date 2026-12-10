"""The depth page's script, read as text: what a browser run proves lives in tools/depth_check.py, outside the suite."""
from __future__ import annotations

import re

from webcompanion.canvas import canvas

DEPTH_JS = (canvas.STATIC / "canvas-depth.js").read_text()
PAGE_JS = (canvas.STATIC / "canvas-page.js").read_text()
CHROME_JS = (canvas.STATIC / "canvas-chrome.js").read_text()
CSS = (canvas.STATIC / "canvas-depth.css").read_text()


def test_the_message_listener_is_embedded_only_and_checks_source_and_origin():
    assert "var embedded = window.parent !== window;" in DEPTH_JS
    listener = DEPTH_JS[DEPTH_JS.index("if (embedded) {"):]
    assert "e.source !== window.parent || e.origin !== location.origin" in listener
    assert "window.addEventListener('message'" in listener
    # nothing outside the embedded guard listens for messages
    assert DEPTH_JS.count("addEventListener('message'") == 1


def test_it_posts_to_the_same_origin_only_and_never_to_a_star():
    assert "window.parent.postMessage(msg, location.origin)" in DEPTH_JS
    assert "'*'" not in DEPTH_JS and '"*"' not in DEPTH_JS


def test_the_protocol_messages_are_the_contracts():
    for t in ("depth:ready", "depth:arrived", "depth:missing", "depth:user", "depth:camera"):
        assert f"'{t}'" in DEPTH_JS, t
    assert "seq: my" in DEPTH_JS and "nodes: index()" in DEPTH_JS


def test_the_page_exposes_the_camera_api():
    api = DEPTH_JS[DEPTH_JS.index("window.canvasDepth = {"):]
    for name in ("view:", "nodes:", "reading:", "focus:", "go:", "out:", "on:"):
        assert name in api, name
    assert "arrived: []" in DEPTH_JS and "user: []" in DEPTH_JS and "ready: []" in DEPTH_JS


def test_depth_installs_the_hooks_the_page_offers_and_the_page_declares_them():
    for hook in ("lod", "range", "path", "extent", "bounds", "first", "showsNodes", "go", "user"):
        assert f"hooks.{hook} = " in DEPTH_JS, hook
    decl = re.search(r"var hooks = \{([^}]*)\}", PAGE_JS).group(1)
    for hook in ("range", "path", "user", "lod", "extent"):
        assert hook + ":" in decl, hook


def test_the_page_zoom_limits_come_from_the_range_hook_not_the_constant():
    assert "function maxZoom()" in PAGE_JS and "hooks.range ? hooks.range().max : M.MAX_ZOOM" in PAGE_JS
    # the three places the page clamped by the fixed maximum now use it
    assert PAGE_JS.count("maxZoom()") >= 4
    assert "hooks.range ? hooks.range().min" in PAGE_JS


def test_a_flight_replaces_the_linear_move_and_a_hand_cancels_it():
    anim = PAGE_JS[PAGE_JS.index("function animateTo"):PAGE_JS.index("function zoomCentre")]
    assert "hooks.path(s, t)" in anim and "path.at(k)" in anim and "path.duration" in anim
    assert "function stopAnim(user)" in PAGE_JS and "hooks.user()" in PAGE_JS
    wheel = PAGE_JS[PAGE_JS.index("canvas.addEventListener('wheel'"):]
    assert wheel.index("stopAnim(true)") < wheel.index("wheelAction")
    assert "stopAnim(true);" in PAGE_JS[PAGE_JS.index("canvas.addEventListener('pointerdown'"):]


def test_the_embedded_page_neither_saves_nor_restores_its_view():
    assert "persist = !embedded;" in DEPTH_JS
    assert "if (persist) save(VIEW_KEY" in PAGE_JS
    assert "if (!embedded && !hooks.go(location.hash, true))" in DEPTH_JS


def test_the_view_is_kept_per_layout_class_and_history_is_not_written_when_embedded():
    assert "VIEW_KEY = VKEY + ':' + laidAs" in DEPTH_JS and "laidAs = layoutKey()" in DEPTH_JS
    assert "if (!embedded && ids.length === 1) { try { history.replaceState" in DEPTH_JS


def test_the_chrome_gets_a_breadcrumb_a_zoom_out_one_layer_button_and_a_layer_label():
    assert 'id="crumbs"' in CHROME_JS and "data-depth=\"out\"" in CHROME_JS and "D.depth" in CHROME_JS
    assert "'Layer'" in CHROME_JS
    assert "'Layer ' + (r.depth + 1) + ' of ' + (lay.maxDepth + 1)" in DEPTH_JS


def test_the_styles_follow_the_house_rules_sans_for_words_mono_for_code_and_the_page_variables():
    assert "serif" not in re.sub(r"sans-serif", "", CSS)
    assert "<select" not in DEPTH_JS
    for var in ("--st", "--st-bg", "--panel", "--group", "--text", "--n-muted"):
        assert f"var({var}" in CSS, var
    assert re.search(r"\[data-tier=\"sil\"\]", CSS) and "prefers-reduced-motion" in CSS
    # no hard-coded surface colours outside the code panel's own dark look (inherited from the nodes' panel)
    assert not re.search(r"background:\s*#[0-9a-fA-F]{3,6}\b", CSS)
