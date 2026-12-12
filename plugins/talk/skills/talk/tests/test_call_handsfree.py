"""Hands-free and the trouble lines (call-handsfree.js, call-wait.js): the switch is off at load and acts on no one's say-so, turning it on
opens the microphone and takes the screen wake lock and sets Send on pause, autoplay and "any tab" for this call only, and every way out puts
the user's own settings back and releases the lock. A failure (the microphone, a recording, the voice) is said above the field with the one
button that puts it right. Run under node on the page's own scripts (call_page.py)."""
import json

from call_page import CallPage, needs_node, served
from test_call_dictate import MIC, SERVER, idle_page, with_cfg

pytestmark = needs_node

# a screen wake lock the test can read: each request makes a sentinel that says whether it is released
LOCK = ("document.hasFocus ??= () => true; globalThis.locks = []; navigator.wakeLock = {request: async (type) => { if (globalThis.lockRefused) throw Object.assign(new Error('no'), {name: 'NotAllowedError'});"
        " const s = {type, released: false, on: {}, addEventListener(n, f) { this.on[n] = f; },"
        " async release() { if (!this.released) { this.released = true; this.on.release && this.on.release(); } }}; locks.push(s); return s; }};")
READ = "[locks.map(l => [l.type, l.released]), endMode, talkMode, autoplay, focusOnly, !!live, !!hf]"


def switch_page(tmp_path, **kw):
    """The page with no call, a microphone that opens and a wake lock; the switch is the user's to press."""
    return idle_page(tmp_path, **kw).js(MIC + LOCK)


def test_hands_free_is_off_at_load_and_the_page_never_turns_it_on(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True}).js("await advance(15000);")
    page.check("[$('handsfree').getAttribute('aria-checked'), $('handsfree').hidden, $('hfcover').hidden, locks.length, !!live, starts.length]")
    page.check("[$('app').hasAttribute('data-handsfree'), hf]")
    assert page.run() == [["false", False, True, 0, False, 0], [False, None]]


def test_the_switch_makes_the_call_opens_the_microphone_takes_the_lock_and_sets_this_calls_listening(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.check("[endMode, talkMode, autoplay, focusOnly]")   # as the dictated note starts
    page.js("$('handsfree').click(); await advance(300);")
    page.check(READ)
    page.check("[$('handsfree').getAttribute('aria-checked'), $('hfcover').hidden, $('hfstate').textContent, $('app').hasAttribute('data-handsfree'), starts.length, CFG.token]")
    page.check("[localStorage.getItem('talk.endMode'), localStorage.getItem('talk.autoplay'), localStorage.getItem('talk.focusOnly')]")
    before, on, shown, kept = page.run()
    assert before == ["manual", "manual", True, True]
    assert on == [[["screen", False]], "send", "live", True, False, True, True]   # the lock is held (released false), the tab need not be in front
    assert shown == ["true", False, "Listening", True, 1, "tok-c1"]
    assert kept[1:] == [None, None]   # the user's own settings are never written by it


def test_switching_off_releases_the_lock_closes_the_microphone_and_gives_every_setting_back(tmp_path):
    page = switch_page(tmp_path)
    page.js("$('handsfree').click(); await advance(300); $('handsfree').click(); await advance(100);")
    page.check(READ)
    page.check("[$('handsfree').getAttribute('aria-checked'), $('hfcover').hidden, $('app').hasAttribute('data-handsfree'), $('autoplay').disabled, $('focusonly').disabled]")
    assert page.run() == [[[["screen", True]], "manual", "manual", True, True, False, False], ["false", True, False, False, False]]


def test_a_user_who_keeps_autoplay_and_the_tab_rule_off_or_on_gets_exactly_that_back(tmp_path):
    page = switch_page(tmp_path, autoplay=False, stored={"focusOnly": False})
    page.check("[autoplay, focusOnly]")
    page.js("$('handsfree').click(); await advance(300);").check("[autoplay, focusOnly, $('autoplay').disabled, $('focusonly').disabled]")
    page.js("$('handsfree').click(); await advance(100);").check("[autoplay, focusOnly, localStorage.getItem('talk.autoplay'), localStorage.getItem('talk.focusOnly')]")
    assert page.run() == [[False, False], [True, False, True, True], [False, False, "false", "false"]]


def test_a_microphone_that_was_already_open_stays_open_when_hands_free_ends(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states, stored={"endMode": "send"}).js(MIC + LOCK)
    page.js("await startLive(); $('handsfree').click(); await advance(300); $('handsfree').click(); await advance(100);")
    page.check("[!!live, endMode, talkMode, locks.map(l => l.released)]")
    assert page.run() == [[True, "send", "live", [True]]]


def test_the_end_of_the_call_the_microphone_ending_and_leaving_each_end_hands_free_with_the_lock_released(tmp_path):
    page = switch_page(tmp_path)
    page.js("$('handsfree').click(); await advance(300); stopLive(t('mic.asleep')); await advance(100);")
    page.check("[!!hf, !!live, locks.map(l => l.released), $('hfcover').hidden, $('note').textContent]")
    page.js("$('handsfree').click(); await advance(300); view = {...view, ended: 'ended from the page'}; paintAll(); await advance(100);")
    page.check("[!!hf, !!live, locks.map(l => l.released), $('hfcover').hidden, $('handsfree').hidden]")
    asleep, ended = page.run()
    assert asleep == [False, False, [True], True, "Hands-free is off. Asleep after 10 minutes of quiet. Press the mic to listen."]
    assert ended == [False, False, [True, True], True, True]


def test_moving_the_microphone_to_another_input_keeps_hands_free_on(tmp_path):
    page = switch_page(tmp_path)
    page.js("$('handsfree').click(); await advance(300); pickMic('usb1'); await advance(300);")
    page.check("[!!hf, !!live, locks.map(l => l.released), endMode]")
    assert page.run() == [[True, True, [False], "send"]]


def test_the_lock_comes_back_when_the_tab_does_and_a_page_that_cannot_hold_it_says_so_on_the_cover(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300); locks[0].release(); await advance(50);")   # the browser let go (the tab was hidden)
    page.check("[locks.map(l => l.released), hf.lock]")
    page.js("document.visibilityState = 'visible'; document.dispatchEvent(new ShimEvent('visibilitychange')); await advance(100);")
    page.check("[locks.map(l => l.released), !!hf.lock]")
    page.js("$('handsfree').click(); await advance(100); globalThis.lockRefused = true; $('handsfree').click(); await advance(300);")
    page.check("[!!hf, hf.lockWhy, $('hfawake').textContent, $('hfawake').classList.contains('warn')]")
    page.js("$('handsfree').click(); await advance(100); delete navigator.wakeLock; $('handsfree').click(); await advance(300);")
    page.check("[!!hf, hf.lockWhy, $('hfawake').textContent]")
    gone, back, refused, none = page.run()
    assert gone == [[True], None]
    assert back == [[True, False], True]
    assert refused == [True, "NotAllowedError", "This browser would not keep the screen on, so it may turn off.", True]
    assert none == [True, "unsupported", "This browser would not keep the screen on, so it may turn off."]


def test_the_cover_says_the_state_and_the_last_words_and_the_pause_counting_down(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300);")
    page.check("[hfState(), $('hfwords').textContent, $('hfring').hidden]")
    page.js("live.speech = true; showHeard('buy oat milk'); paintAll();").check("[hfState(), $('hfstate').textContent, $('hfwords').textContent]")
    page.js("live.speech = false; hideHeard(); view = {...view, entries: [{id: 1, who: 'you', text: 'plan the garden', at: 1}], turn: {entries: [{id: 1, state: 'picked'}], earlier: 0}, working: true}; paintAll();")
    page.check("[hfState(), $('hfstate').textContent, $('hfwords').textContent]")
    page.js("live.muted = true; paintAll();").check("[hfState(), $('hfstate').textContent]")
    page.js("live.muted = false; live.speech = true; live.voiced = 1000; live.quiet = 2500; endDelay = 5; paintRing(); paintAll();")
    page.check("[$('hfring').hidden, $('hfringn').textContent]")
    idle, hearing, thinking, muted, ring = page.run()
    assert idle == ["listening", "Say what you need.", True]
    assert hearing == ["hearing", "Hearing you", "buy oat milk"]
    assert thinking == ["thinking", "Thinking", "plan the garden"]
    assert muted == ["paused", "Paused"]
    assert ring == [False, "3"]


def test_the_cover_never_shows_the_answer_before_while_you_are_heard_or_claude_thinks(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300);")
    page.js("view = {...view, entries: [{id: 1, who: 'you', text: 'plan the garden', at: 1}, {id: 2, who: 'claude', text: 'Start with the soil.', at: 2, n: 1}]}; paintAll();")
    page.check("[hfState(), $('hfwords').textContent]")   # the answer is the last words of a call that is waiting for you
    page.js("live.speech = true; paintAll();").check("[hfState(), $('hfstate').textContent, $('hfwords').textContent, $('hfwords').classList.contains('empty')]")
    page.js("showHeard('and the beds'); paintAll();").check("$('hfwords').textContent")
    page.js("live.speech = false; hideHeard(); view = {...view, turn: {entries: [{id: 1, state: 'picked'}], earlier: 0}, working: true}; paintAll();").check("[hfState(), $('hfwords').textContent]")
    page.js("view = {...view, entries: [...view.entries, {id: 3, who: 'you', text: 'and the beds?', at: 3}]}; paintAll();").check("$('hfwords').textContent")
    waiting, hearing, heard, thinking, asked = page.run()
    assert waiting == ["listening", "Start with the soil."]
    assert hearing == ["hearing", "Hearing you", "", True]   # nothing but the state until there are words
    assert heard == "and the beds"
    assert thinking == ["thinking", ""]
    assert asked == "and the beds?"   # the question being worked on, never the answer before it


def test_the_cover_is_left_by_a_press_held_not_a_tap_or_by_escape(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300); $('hfleave').dispatchEvent(new ShimEvent('pointerdown')); await advance(300);")
    page.js("$('hfleave').dispatchEvent(new ShimEvent('pointerup')); await advance(900);").check("[!!hf, $('hfleave').classList.contains('holding')]")
    page.js("$('hfleave').dispatchEvent(new ShimEvent('pointerdown')); await advance(500);").check("[!!hf, $('hfleave').classList.contains('holding')]")
    page.js("await advance(400);").check("[!!hf, locks.map(l => l.released), $('hfcover').hidden]")
    page.js("$('handsfree').click(); await advance(300); key('Escape'); await advance(100);").check("[!!hf, locks.map(l => l.released)]")
    tap, held, left, esc = page.run()
    assert tap == [True, False]
    assert held == [True, True]
    assert left == [False, [True], True]
    assert esc == [False, [True, True]]


def test_hands_free_shows_the_green_line_by_default_and_the_dark_cover_only_when_switched_on(tmp_path):
    page = switch_page(tmp_path)   # nothing stored: the final design's green line, not the cover (12 December 2026)
    page.js("$('handsfree').click(); await advance(300); showPop(null); await advance(100);")
    page.check("[$('hfcover').hidden, $('hfline').hidden, !!hf, locks.length, $('hfcoverrow').getAttribute('aria-pressed')]")
    page.js("hfEnd(); await advance(100); $('hfcoverrow').click(); $('handsfree').click(); await advance(300); showPop(null); await advance(100);")
    page.check("[$('hfcover').hidden, !!hf, localStorage.getItem('talk.hfCover'), $('hfcoverrow').getAttribute('aria-pressed')]")
    assert page.run() == [[True, False, True, 1, "false"], [False, True, "true", "true"]]


def test_a_microphone_that_will_not_open_leaves_hands_free_off_and_says_why_with_a_button_that_tries_again(tmp_path):
    page = switch_page(tmp_path)
    page.js("globalThis.deny = true; const g = navigator.mediaDevices.getUserMedia; navigator.mediaDevices.getUserMedia = async (c) => { if (deny) throw new Error('Permission denied'); return g(c); };")
    page.js("$('handsfree').click(); await advance(300);")
    page.check("[!!hf, endMode, locks.length, $('note').hidden, $('notetext').textContent, $('notefix').hidden, $('notefix').textContent, $('note').classList.contains('warn')]")
    page.js("deny = false; $('notefix').click(); await advance(300);")
    page.check("[!!hf, !!live, $('notefix').hidden, locks.length]")
    off, again = page.run()
    assert off == [False, "manual", 0, False, "Hands-free is off. No microphone: Permission denied", False, "Try again", True]
    assert again == [True, True, True, 1]


def test_a_recording_the_server_would_not_turn_into_words_is_kept_and_a_button_sends_it_again(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("let fail = true; const f1 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen') && fail"
            " ? {ok: false, status: 500, json: async () => ({error: 'the speech service is down'})} : f1(p, o); globalThis.heal = () => { fail = false; };")
    page.js("await startRecording(); speak(); await advance(300); await sendRecording();")
    page.check("[$('notetext').textContent, $('notefix').hidden, $('notefix').textContent, $('toast').hidden, $('text').value]")
    page.js("heal(); $('notefix').click(); await advance(300);")
    page.check("[$('notefix').hidden, $('text').value, $('note').hidden]")
    failed, mended = page.run()
    assert failed == ["Your recording was not turned into words: the speech service is down", False, "Try again", True, ""]
    assert mended[:2] == [True, "buy oat milk"]


def test_a_voice_that_was_not_made_is_said_above_the_field_and_a_button_makes_it_again(tmp_path):
    html, states = served(tmp_path, ["One short answer."])
    page = CallPage(html, states, start=1)
    page.js("view = {...view, entries: view.entries.map(e => e.who === 'claude' ? {...e, speech: 'failed', speech_error: 'Azure said 429'} : e)}; paintAll();")
    page.check("[$('notetext').textContent, $('notefix').hidden, $('notefix').textContent, $('note').classList.contains('warn')]")
    page.js("$('notefix').click(); await advance(100);")
    page.check("sentTo.filter(s => s[0] === '/api/speak').length")
    said, asked = page.run()
    assert said == ["The voice was not made: Azure said 429", False, "Make the voice again", True]
    assert asked == 1


def test_the_cover_says_a_trouble_too_with_its_button_since_it_hides_the_line_above_the_field(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300); let pressed = 0; setTrouble('Your recording was not turned into words: down', 'Try again', () => { pressed++; globalThis.pressed = pressed; }); paintAll();")
    page.check("[$('hfwarn').hidden, $('hfwarnt').textContent, $('hfwarnfix').hidden, $('hfwarnfix').textContent]")
    page.js("$('hfwarnfix').click(); await advance(50);").check("[globalThis.pressed, $('hfwarn').hidden, !!trouble]")
    shown, pressed = page.run()
    assert shown == [False, "Your recording was not turned into words: down", False, "Try again"]
    assert pressed == [1, True, False]


def test_a_note_with_no_stage_marks_the_page_so_a_phone_gives_the_panel_the_whole_screen_until_a_board_comes(tmp_path):
    html, states = served(tmp_path, [])
    html = with_cfg(html, idle=True, kind="dictated", token="", call="", topic="New session", stageUrl=None)   # the server gives the page with no call no stage address
    page = CallPage(html, states[:1]).js(SERVER)
    page.check("$('app').hasAttribute('data-nostage')")
    page.js("adoptStage('http://stage.test/s/abc/');").check("$('app').hasAttribute('data-nostage')")
    assert page.run() == [True, False]
    html, states = served(tmp_path, [])
    assert CallPage(html, states).check("$('app').hasAttribute('data-nostage')").run() == [False]   # a call with a stage keeps the split


def test_the_cover_shows_the_words_heard_as_each_piece_comes_with_no_other_repaint(tmp_path):
    """Petros on Android (11 December 2026): the words showed only at the end. The cover hides #heardnow and read it only
    when something else repainted the page; showHeard now repaints the cover itself."""
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300); live.speech = true; paintAll();")
    page.js("showHeard('hello');").check("$('hfwords').textContent")
    page.js("showHeard('hello there i am');").check("$('hfwords').textContent")
    assert page.run() == ["hello", "hello there i am"]


def test_the_cover_lights_each_word_of_the_sentence_being_said(tmp_path):
    """Speaking: the cover shows the sentence being said, its word being said lit, as the conversation lights it."""
    page = switch_page(tmp_path, stored={"hfCover": True})
    text = "Start with the soil. Then plant the beds."
    words = [[0, 5, 0.0, 0.4], [6, 10, 0.5, 0.9], [11, 14, 1.0, 1.3], [15, 20, 1.4, 1.9],
             [21, 25, 2.0, 2.4], [26, 31, 2.5, 2.9], [32, 35, 3.0, 3.3], [36, 41, 3.4, 3.9]]
    entry = {"id": 2, "who": "claude", "text": text, "at": 2, "n": 1, "speech": "ready", "audio": "audio/0002.mp3",
             "words": words, "starts": [21], "cues": []}
    page.js("$('handsfree').click(); await advance(300);")
    page.js(f"view = {{...view, entries: [{{id: 1, who: 'you', text: 'plan the garden', at: 1}}, {json.dumps(entry)}]}};"
            " load(view.entries[1], true); await playTo(1.1);")
    page.check("[hfState(), $('hfwords').textContent, [...document.querySelectorAll('#hfwords .w.now-word')].map(w => w.textContent),"
               " [...document.querySelectorAll('#hfwords .w.said')].map(w => w.textContent)]")
    page.js("await playTo(2.6);").check("[$('hfwords').textContent, [...document.querySelectorAll('#hfwords .w.now-word')].map(w => w.textContent)]")
    first, second = page.run()
    assert first == ["speaking", "Start with the soil.", ["the"], ["Start", "with"]]
    assert second == ["Then plant the beds.", ["plant"]]
