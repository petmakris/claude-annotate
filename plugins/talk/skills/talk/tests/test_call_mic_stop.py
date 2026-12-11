"""Pressing the microphone to stop never loses what was said. In Send on pause the mic button mutes: the sentence being said goes
(it is not dropped), as it does when the mode changes, the microphone is lost, or the tab goes out of focus; what is queued to go is
never thrown away. In a recording by hand, words heard while the user spoke stay in the field when the whole recording comes back empty.
Run under node on the page's own scripts (call_page.py)."""
import pytest

from call_page import CallPage, needs_node, served
from test_call_dictate import MIC, idle_page
from test_call_lip import UTTER, live_on, page

pytestmark = needs_node


@pytest.fixture(autouse=True)
def talker_on(monkeypatch):
    monkeypatch.setenv("TALK_TALKER", "1")


# the user is in the middle of a sentence: some quiet (the room's floor), then 12 loud chunks (1.5 s), and no pause yet
MIDWAY = "for (let i = 0; i < 4; i++) chunk(0.002); for (let i = 0; i < 12; i++) chunk(0.3);"
SAID = "[sent.length, sent.length ? sent[0].chunks.length : 0, live ? [live.muted, live.speech] : null]"


def talking(tmp_path):
    return live_on(page(tmp_path)).js(UTTER + MIDWAY).check("[live.speech, sent.length]")


def test_pressing_the_mic_to_mute_in_the_middle_of_a_sentence_sends_what_was_said(tmp_path):
    p = talking(tmp_path)
    p.js("$('converse').click(); await settle();").check(SAID)
    midway, after = p.run()
    assert midway == [True, 0]
    assert after[0] == 1 and after[1] > 0 and after[2] == [True, False]   # sent whole, and the microphone is muted


def test_the_headset_button_and_the_tab_going_away_mute_without_losing_the_sentence_either(tmp_path):
    p = talking(tmp_path)
    p.js("setMuted(true); await settle();").check("sent.length")
    assert p.run()[1] == 1


def test_leaving_send_on_pause_in_the_middle_of_a_sentence_sends_it_before_the_microphone_closes(tmp_path):
    p = talking(tmp_path)
    p.js("setEndMode('stop'); await settle();").check("[sent.length, !!live]")
    assert p.run()[1] == [1, False]


def test_a_microphone_that_is_lost_sends_the_sentence_and_keeps_what_waits_to_be_sent(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER)
    p.js("sendLive = () => new Promise(() => {}); liveQueue.push({chunks: [], rate: 16000}, {chunks: [], rate: 16000}); drainLive(); await settle();")
    p.js(MIDWAY + " stopLive('lost'); await settle();").check("[liveQueue.length, !!live]")
    # the first is on its way (never answers here); the one waiting and the sentence just said are both still queued
    assert p.run() == [[2, False]]


def test_a_cough_in_the_middle_is_still_dropped_and_a_muted_microphone_sends_nothing_new(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER)
    p.js("for (let i = 0; i < 4; i++) chunk(0.002); chunk(0.3); chunk(0.3); setMuted(true); await settle();").check("sent.length")
    p.js("for (let i = 0; i < 12; i++) chunk(0.3); await settle();").check("sent.length")
    assert p.run() == [0, 0]


def test_words_heard_while_the_user_spoke_stay_in_the_field_when_the_whole_recording_comes_back_empty(tmp_path):
    p = idle_page(tmp_path).js(MIC)
    p.js("const f3 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen?') ? respond({text: ''}) : f3(p, o);")
    p.js("$('text').value = 'Earlier:'; await startRecording(); speak(); await advance(700);").check("$('text').value")
    p.js("await sendRecording(); await advance(200);").check("[$('text').value, $('text').readOnly]")
    live_words, done = p.run()
    assert live_words == "Earlier: buy oat"
    assert done == ["Earlier: buy oat", False]


def test_the_words_azure_was_still_guessing_at_when_the_recording_closed_are_returned_not_dropped():
    import threading
    from types import SimpleNamespace

    import azure_speech

    stopped = SimpleNamespace(get=lambda: None)
    done = threading.Event()
    done.set()
    heard = azure_speech.Listener.__new__(azure_speech.Listener)
    heard.stream, heard.done, heard.problem = SimpleNamespace(close=lambda: None), done, []
    heard.recognizer = SimpleNamespace(stop_continuous_recognition_async=lambda: stopped)
    heard.said, heard.partial = ["buy oat milk"], "and some"
    assert heard.finish() == "buy oat milk and some"
    heard.said, heard.partial = ["buy oat milk"], ""
    assert heard.finish() == "buy oat milk"
