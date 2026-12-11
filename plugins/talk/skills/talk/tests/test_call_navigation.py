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
            call_id = await _note(client)
            first = await client.get("/", allow_redirects=False)   # this browser has opened no note page yet
            await client.get(f"/c/{call_id}")                       # the note's page: the browser remembers it
            back = await client.get("/", allow_redirects=False)
            new = await client.get("/?new=1", allow_redirects=False)
            picked = await client.get("/p/claude", allow_redirects=False)
            server.calls[call_id].end("ended from the page")
            after_end = await client.get("/", allow_redirects=False)
            return call_id, first.status, back.status, back.headers.get("Location"), new.status, picked.status, after_end.status

    call_id, first, back, where, new, picked, after_end = run(go())
    assert first == 200
    assert (back, where) == (302, f"/c/{call_id}")
    assert (new, picked, after_end) == (200, 200, 200)


def test_the_notes_page_new_note_button_starts_a_new_note():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "static" / "notes.html").read_text()
    assert 'href="/"' not in html and html.count('href="/?new=1"') == 2
