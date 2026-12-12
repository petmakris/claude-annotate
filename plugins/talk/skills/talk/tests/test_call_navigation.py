"""The phone's Back button and coming back to Talk: Back closes the open layer (the gear, the Keys sheet, the Calls list) instead of
leaving the page, and Talk's plain address opens the note this browser had open last while that note is still open."""
import pytest

import talk
from call_page import needs_node
from helpers import run, running_server
from test_call_input import page_with

PAGE = {"X-Talk-Page": "1"}


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))

# a history with Back: pushState and replaceState write it, back() takes a step away and tells the page (popstate)
HISTORY = ("const steps = [null]; globalThis.history = {get state() { return steps[steps.length - 1]; },"
           " pushState(s) { steps.push(s); }, replaceState(s) { steps[steps.length - 1] = s; },"
           " back() { if (steps.length > 1) { steps.pop(); window.dispatchEvent(new ShimEvent('popstate')); } } };"
           " const pressBack = () => history.back();")
STATE = "[openPop, steps.length]"


@needs_node
def test_back_closes_the_open_settings_instead_of_leaving_the_page(tmp_path):
    page = page_with(tmp_path).js(HISTORY)
    page.js("$('gear').click();").check(STATE)
    page.js("pressBack();").check(STATE)
    page.check("$('pGear').hidden")
    assert page.run() == [["pGear", 2], [None, 1], True]


@needs_node
def test_closing_a_layer_another_way_takes_its_step_back_so_back_then_leaves(tmp_path):
    page = page_with(tmp_path).js(HISTORY)
    page.js("$('gear').click();").check(STATE)
    page.js("document.body.dispatchEvent(new ShimEvent('keydown', {key: 'Escape', bubbles: true}));").check(STATE)
    assert page.run() == [["pGear", 2], [None, 1]]


@needs_node
def test_a_layer_opened_from_another_replaces_its_step_and_one_back_closes_it(tmp_path):
    page = page_with(tmp_path).js(HISTORY)
    page.js("$('gear').click(); $('keysrow').click();").check(STATE)
    page.js("pressBack();").check(STATE)
    assert page.run() == [["pKeys", 2], [None, 1]]


async def _note(client):
    resp = await client.post("/api/start", json={}, headers=PAGE)
    made = await resp.json()
    assert "call" in made, (resp.status, made)
    return made["call"]


def test_talks_address_opens_the_note_this_browser_had_open_while_it_is_open_and_new_starts_one():
    async def go():
        async with running_server() as (client, server, fake):
            call_id = await _note(client)    # started on the home page, as the first press of the mic does: its page never loads
            back = await client.get("/", allow_redirects=False)
            client.session.cookie_jar.clear()
            first = await client.get("/", allow_redirects=False)   # a browser that has no note open
            await client.get(f"/c/{call_id}")                       # the note's own page also tells the browser
            again = await client.get("/", allow_redirects=False)
            new = await client.get("/?new=1", allow_redirects=False)
            picked = await client.get("/p/claude", allow_redirects=False)
            server.calls[call_id].end("ended from the page")
            after_end = await client.get("/", allow_redirects=False)
            return (call_id, first.status, back.status, back.headers.get("Location"), again.headers.get("Location"),
                    new.status, picked.status, after_end.status)

    call_id, first, back, where, where_again, new, picked, after_end = run(go())
    assert first == 200
    assert (back, where, where_again) == (302, f"/c/{call_id}", f"/c/{call_id}")
    assert (new, picked, after_end) == (200, 200, 200)


def test_the_notes_page_new_note_button_starts_a_new_note():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "static" / "notes.html").read_text()
    assert 'href="/"' not in html and html.count('href="/?new=1"') == 2


# ---- Back over the camera window and the hands-free cover, and the phone's other app rules -----------------------------------

@needs_node
def test_back_closes_the_camera_window_instead_of_leaving_the_page(tmp_path):
    from test_call_lip import FAKE_MARKER, live_on, page as lip_page
    p = live_on(lip_page(tmp_path)).js(FAKE_MARKER + HISTORY)
    p.js("$('camopen').click(); await settle();").check("[$('camdlg').hidden, steps.length]")
    p.js("pressBack(); await settle();").check("[$('camdlg').hidden, steps.length]")
    p.js("$('camopen').click(); await settle(); $('camclose').click(); await settle();").check("[$('camdlg').hidden, steps.length]")
    assert p.run() == [[False, 2], [True, 1], [True, 1]]


@needs_node
def test_back_on_the_hands_free_cover_leaves_hands_free_as_escape_does(tmp_path):
    from test_call_handsfree import switch_page
    page = switch_page(tmp_path, stored={"hfCover": True}).js(HISTORY)
    page.js("$('handsfree').click(); await advance(300);").check("[!!hf, $('hfcover').hidden, steps.length]")
    page.js("pressBack(); await advance(100);").check("[!!hf, $('hfcover').hidden, steps.length, locks.map(l => l.released)]")
    page.js("$('handsfree').click(); await advance(300); $('handsfree').click(); await advance(100);").check("[!!hf, steps.length]")
    assert page.run() == [[True, False, 2], [False, True, 1, [True]], [False, 1]]


@needs_node
def test_a_layer_closed_by_hand_while_another_is_open_never_takes_the_other_ones_back(tmp_path):
    from test_call_lip import FAKE_MARKER, live_on, page as lip_page
    p = live_on(lip_page(tmp_path)).js(FAKE_MARKER + HISTORY)
    p.js("$('camopen').click(); await settle(); $('gear').click(); await settle();").check("[$('camdlg').hidden, openPop, steps.length]")
    p.js("$('camdlg').dispatchEvent(new ShimEvent('keydown', {key: 'Escape', bubbles: true})); await settle();").check("[$('camdlg').hidden, openPop, steps.length]")
    p.js("pressBack(); await settle();").check("[openPop, steps.length]")
    assert p.run() == [[False, "pGear", 3], [True, "pGear", 2], [None, 1]]


@needs_node
def test_the_status_bar_takes_the_pages_ground_in_light_and_dark(tmp_path):
    page = page_with(tmp_path)
    bar = "barColor()"
    page.check(bar)
    page.js("document.querySelector('#theme [data-choice=dark]').click();").check(bar)
    assert page.run() == ["rgb(229 232 235)", "#2c2c2a"]


def test_the_phone_rules_of_the_page_head_and_its_links():
    from pathlib import Path
    static = Path(__file__).resolve().parent.parent / "static"
    call, notes = (static / "call.html").read_text(), (static / "notes.html").read_text()
    # the on-screen keyboard shrinks the page, so the field sits above it with the conversation still in view
    assert "interactive-widget=resizes-content" in call
    assert 'name="theme-color"' in call and 'name="theme-color"' in notes
    # Notes is one button that opens a card; its "All notes" link opens in the same window, so Back comes back to the note
    # (a new tab has no way back in an installed app)
    import re
    assert re.search(r'<button [^>]*id="notesbtn"', call) and 'id="pNotes"' in call
    assert "_blank" not in (static / "call-calls.js").read_text()
    css = (static / "call-panel.css").read_text()
    assert ".converse{touch-action:none" in css and "overscroll-behavior-y:contain" in css


@needs_node
def test_a_note_made_while_a_layer_was_open_keeps_its_audio_and_its_address_after_back(tmp_path):
    # the X7, 12 December 2026: the microphone sheet was open when the note was made; closing it went back to Talk's plain
    # address, and every answer's audio was asked for at /audio/0001.mp3 instead of /c/<id>/audio/0001.mp3
    page = page_with(tmp_path).js(HISTORY)
    page.js("Object.defineProperty(globalThis, 'location', {value: new URL('https://talk.example/'), configurable: true, writable: true});"
            "history.replaceState = (s, _t, url) => { steps[steps.length - 1] = s; if (url) location.pathname = url; };"
            "CFG.call = 'abc'; CFG.path = '/c/abc';")
    page.check("audioUrl('audio/0001.mp3')")
    page.js("window.dispatchEvent(new ShimEvent('popstate'));").check("location.pathname")
    page.check("audioUrl('audio/0001.mp3')")
    assert page.run() == ["/c/abc/audio/0001.mp3", "/c/abc", "/c/abc/audio/0001.mp3"]
