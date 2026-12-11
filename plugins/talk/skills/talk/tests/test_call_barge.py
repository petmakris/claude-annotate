"""The voice stops only when a turn is sent (call-live.js). Speaking over an answer leaves it playing at full volume for the whole
utterance: no sound and no words the speech engine heard meanwhile stop it. When the utterance comes back as a turn the answer stops;
when it comes back as nothing (a backchannel, an echo) it plays on. Run under node on the page's own scripts (call_page.py)."""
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
    p = live_on(page(tmp_path, ("One two three. Four five six.",), start=1, seconds=9.0, **kw)).js("const realSend = sendLive;" + UTTER + PIECES + OVER)
    return p


def test_sound_alone_never_ducks_or_pauses_the_answer_however_long_it_lasts(tmp_path):
    p = over(tmp_path)
    p.js("await talkOver(3);").check(STATE)
    p.js("await talkOver(20);").check(STATE)
    assert p.run() == [[False, 1, True, True], [False, 1, True, True]]


def test_words_heard_while_the_user_is_still_speaking_leave_the_answer_playing_and_pieces_name_no_answer(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'wait, what is a pending id?', speech: true}; await talkOver(10);").check(STATE)
    p.check("[pieces.length > 0, pieces.every((s) => /interrupted=\\d+/.test(s))]")
    assert p.run() == [[False, 1, True, True], [True, True]]


def test_words_the_server_calls_the_voices_own_echo_are_never_shown_as_the_users(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'four five six', echo: true}; await talkOver(10);").check("[audio.paused, $('heardnow').hidden]")
    p.js("reply = {ok: true, partial: 'why is that'}; await talkOver(6);").check("[audio.paused, $('heardnow').hidden]")
    assert p.run() == [[False, True], [False, False]]


END = "sendLive = realSend; chime = () => {}; for (let i = 0; i < 60 && live.speech; i++) chunk(0); await advance(400); await settle();"


def test_the_answer_stops_when_the_utterance_comes_back_as_a_turn(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'why is that'}; await talkOver(6);").check("audio.paused")
    p.js("globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen?') ? respond({text: 'why is that', entry: {id: 9, who: 'you', text: 'why is that'}})"
         " : String(p).startsWith('/api/listen/piece') ? respond(reply) : fp(p, o);")
    p.js(END).check("[audio.paused, !!held, live.speech]")
    assert p.run() == [False, [True, False, False]]


def test_an_utterance_that_comes_back_as_nothing_never_stopped_the_answer(tmp_path):
    p = over(tmp_path)
    p.js("reply = {ok: true, partial: 'yeah'}; await talkOver(6);").check("audio.paused")
    p.js("globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen?') ? respond({text: '', backchannel: true}) : String(p).startsWith('/api/listen/piece') ? respond(reply) : fp(p, o);")
    p.js(END).check("[audio.paused, audio.volume, !!held, live.speech]")
    assert p.run() == [False, [False, 1, False, False]]


def test_the_settings_have_no_interrupt_choice(tmp_path):
    p = over(tmp_path)
    p.check("[!!document.getElementById('bargerow'), !!document.getElementById('barge'), typeof barge]")
    assert p.run() == [[False, False, "undefined"]]
