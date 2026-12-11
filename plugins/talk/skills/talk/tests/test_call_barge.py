"""Speaking over an answer with "By talking" (call-live.js): sound alone never ducks or pauses the voice. The answer stops only when the
words the speech engine heard while the user was still speaking are real speech (the server says so in the reply to a piece:
`speech: true`: not empty, not the answer's own words heard back, not "mm-hm"). Run under node on the page's own scripts (call_page.py)."""
import pytest

from call_page import CallPage, needs_node, served
from test_call_lip import CAMERA_ON, CLOCK, DEVICES, SEE, UTTER, live_on, page

pytestmark = needs_node


@pytest.fixture(autouse=True)
def talker_on(monkeypatch):
    monkeypatch.setenv("TALK_TALKER", "1")   # the camera gate is part of the talker's page


# the server's reply to each piece: what the test sets in `reply`; every piece's address is kept
PIECES = ("const pieces = []; let reply = {ok: true, partial: ''}; const fp = globalThis.fetch;"
          " globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen/piece') ? (pieces.push(String(p)), respond(reply)) : fp(p, o);")
# an answer is playing, and the user starts to talk over it: some quiet, then `n` loud chunks (128 ms each)
OVER = ("document.body.dispatchEvent(new ShimEvent('keydown', {key: ' ', bubbles: true})); await settle();"
        " const talkOver = async (n) => { for (let i = 0; i < 4; i++) chunk(0.002); for (let i = 0; i < n; i++) { chunk(0.3); } await advance(400); };")
STATE = "[audio.paused, audio.volume, !!held, !!live.speech]"


def over(tmp_path, **kw):
    p = live_on(page(tmp_path, ("One two three. Four five six.",), start=1, seconds=9.0, **kw)).js(UTTER + PIECES + OVER)
    return p


def test_sound_alone_never_ducks_or_pauses_the_answer_however_long_it_lasts(tmp_path):
    p = over(tmp_path)
    p.js("await talkOver(3);").check(STATE)
    p.js("await talkOver(20);").check(STATE)   # 2.5 s of sound and no words: the old rule paused after 0.7 s
    assert p.run() == [[False, 1, True, True], [False, 1, True, True]]


def test_real_words_heard_while_the_user_is_still_speaking_stop_the_answer_at_once(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'wait, what is a pending id?', speech: true}; await talkOver(6);").check(STATE)
    p.check("[pieces.length > 0, pieces.every((s) => /interrupted=\\d+&at=\\d+/.test(s) || /at=\\d+&interrupted=\\d+/.test(s))]")
    assert p.run() == [[True, 1, True, True], [True, True]]


def test_words_that_are_not_real_speech_leave_the_answer_playing_and_it_goes_on_after(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'mm-hm', speech: false}; await talkOver(6);").check(STATE)
    assert p.run() == [[False, 1, True, True]]


def test_an_answer_stopped_by_words_that_turn_out_to_be_a_backchannel_picks_up_again(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'yeah', speech: true}; await talkOver(6);").check("audio.paused")
    p.js("globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen?') ? respond({text: '', backchannel: true}) : String(p).startsWith('/api/listen/piece') ? respond(reply) : fp(p, o);")
    p.js("for (let i = 0; i < 30 && live.speech; i++) chunk(0); await advance(400);").check("[audio.paused, audio.volume, !!held, live.speech]")
    assert p.run() == [True, [False, 1, False, False]]


def test_with_cue_words_sound_and_words_alike_leave_the_answer_playing_until_the_server_says_a_cue_was_said(tmp_path):
    p = over(tmp_path, stored={"barge": "keyword"})
    p.js("reply = {ok: true, partial: 'wait why', speech: true}; await talkOver(10);").check(STATE)
    assert p.run() == [[False, 1, True, True]]


def test_the_camera_gate_still_holds_speech_with_a_shut_mouth_and_words_then_stop_the_answer_once_it_moves(tmp_path):
    p = live_on(page(tmp_path, ("One two three. Four five six.",), start=1, seconds=9.0)).js(UTTER + CAMERA_ON + PIECES + OVER)
    p.js("reply = {ok: true, partial: 'wait why', speech: true};")
    p.js("for (let i = 0; i < 4; i++) { see(true, 0.03); chunk(0.002); } for (let i = 0; i < 6; i++) { see(true, 0.03); chunk(0.3); } await advance(400);").check("[audio.paused, !!held]")
    p.js("for (let i = 0; i < 3; i++) { see(true, i % 2 ? 0.6 : 0.05); chunk(0.3); } await advance(400);").check("[audio.paused, !!held]")
    assert p.run() == [[False, False], [True, True]]
