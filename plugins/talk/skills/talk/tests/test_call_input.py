"""The call page's input side (call-input.js, call-live.js): how you talk (the mic, the Live switch in the settings),
the keys and their sheet, focus in and out of the layers, the voice speed, TV and the theme, run under node (call_page.py)
on the page's own scripts. Layout (touch sizes, tooltips, the phone's heights) is checked by eye with tools/talk_render."""
import json
import re

from call_page import STATIC, CallPage, needs_node, served
from helpers import CALL

pytestmark = needs_node

# a key as the browser gives it: the character, the physical key, the modifiers
KEY = "const press = (key, o = {}, at = document.body) => at.dispatchEvent(new ShimEvent('keydown', {key, code: o.code || '', altKey: !!o.alt, shiftKey: !!o.shift, bubbles: true}));"
ALT = lambda code, key="": f"press({key!r}, {{alt: true, code: {code!r}}});"
SENTENCES = "One two three. Four five six. Seven eight nine."


def page_with(tmp_path, answers=("A short answer.",), **kw):
    html, states = served(tmp_path, list(answers), seconds=kw.get("seconds", 4.0))
    return CallPage(html, states, **kw).js(KEY)


# ---- the Keys sheet: every shortcut listed once, and each one does what it says -------------------------------------

def test_the_keys_sheet_lists_every_shortcut_in_the_order_of_the_key_table(tmp_path):
    page = page_with(tmp_path)
    page.check("[...document.querySelectorAll('#pKeys .row')].map((r) => r.dataset.key + ' = ' + r.querySelector('.kk').textContent.trim() + ' / ' + r.querySelector('.kw').textContent)")
    page.check("[...document.querySelectorAll('#pKeys .sheetbody h3')].map((h) => h.textContent)")
    page.check("[KEYS.length, document.querySelector('#pKeys .knote').textContent]")
    assert page.run() == [
        ["play = Space / Play or pause the answer", "sentence = ← → / Back or forward one sentence", "speed = Alt S / Next voice speed",
         "message = Alt M / Go to the message field", "player = Alt P / Go to the player", "voice = Alt V / Follow the voice again",
         "keys = ? / Show this list", "close = Esc / Close the open window", "send = Enter / Send what is waiting",
         "newline = Shift Enter / New line in the message", "keep = Esc / Keep going: cancel the countdown, or discard a recording",
         "hold = Space / Hold to talk (Manual, Hold Space)", "talk = Alt T / Talk, or Stop while recording"],
        ["Listening", "Moving around", "Talking", "Send with"],
        [3, "Every key has a button. Letters go to the message field, so the shortcuts use Alt."]]


def test_every_listed_key_is_bound_and_does_what_the_sheet_says(tmp_path):
    page = page_with(tmp_path, ("One two three. Four five six. Seven eight nine.",), start=1, seconds=9.0)
    # Space plays, ← and → move by a sentence (the answer is in the player once it plays)
    page.js("document.body.focus(); press(' ');").check("[audio.paused, !!current]")
    page.js("audio._t = 4; press('ArrowLeft'); ").check("audio.currentTime")      # 1 s into sentence 2 (3 s): its start
    page.js("press('ArrowRight');").check("audio.currentTime")                      # the next sentence starts at 6 s
    page.js("press(' ');").check("audio.paused")
    # Alt+S: the next speed; Alt+M: the message field; Alt+P: the player; Alt+V: following again; ?: this sheet
    page.js(ALT("KeyS", "s")).check("[speed, audio.playbackRate]")
    page.js("document.body.focus();" + ALT("KeyM", "m")).check("document.activeElement.id")
    page.js(ALT("KeyP", "p")).check("document.activeElement.id")
    page.js("fromStage({ type: 'stage:follow', on: false });").check("follow")
    page.js(ALT("KeyV", "v")).check("follow")
    page.js("document.body.focus(); press('?');").check("[openPop, $('pKeys').hidden]")
    page.js("press('Escape');").check("[openPop, $('pKeys').hidden]")
    # Alt+T presses Talk: no microphone here, so the page says so; the pressing is what is checked
    page.js("showError(''); " + ALT("KeyT", "t")).check("document.getElementById('toasttext').textContent")
    assert page.run() == [[False, True], 3, 6, True, [1.25, 1.25], "text", "playpause", False, True, ["pKeys", False],
                          [None, True], "This page cannot reach a microphone. Open it over https or on localhost."]


def test_a_question_mark_is_typed_when_the_message_field_holds_words_and_opens_the_sheet_when_it_does_not(tmp_path):
    page = page_with(tmp_path)
    page.js("const t = $('text'); t.focus(); t.value = 'is it'; press('?', {}, t);").check("[openPop, t.value]")
    page.js("t.value = ''; press('?', {}, t);").check("[openPop, $('pKeys').hidden]")
    assert page.run() == [[None, "is it"], ["pKeys", False]]


# ---- focus goes into a layer and comes back ----------------------------------------------------------------------

def test_the_settings_take_the_focus_trap_tab_and_give_it_back_on_escape(tmp_path):
    page = page_with(tmp_path)
    page.js("$('gear').focus(); $('gear').click();")
    page.check("[openPop, $('pGear').contains(document.activeElement), document.activeElement.textContent]")
    # Tab from the last control goes to the first, Shift+Tab from the first to the last
    page.js("const items = [...$('pGear').querySelectorAll('button:not([disabled])')].filter((e) => !e.closest('[hidden]')); items.at(-1).focus(); press('Tab', {}, items.at(-1));")
    page.check("document.activeElement === items[0]")
    page.js("press('Tab', {shift: true}, items[0]);").check("document.activeElement === items.at(-1)")
    page.js("press('Escape');").check("[openPop, document.activeElement.id]")
    assert page.run() == [["pGear", True, "Done"], True, True, [None, "gear"]]


def test_the_keys_row_of_the_settings_hands_the_focus_to_the_keys_and_back_to_the_gear(tmp_path):
    page = page_with(tmp_path)
    page.js("$('gear').click(); $('keysrow').click();")
    page.check("[openPop, $('pKeys').contains(document.activeElement), document.activeElement.textContent]")
    page.js("press('Escape');").check("[openPop, document.activeElement.id]")
    assert page.run() == [["pKeys", True, "Done"], [None, "gear"]]


def test_a_layer_closed_by_a_click_elsewhere_does_not_steal_the_focus_back(tmp_path):
    page = page_with(tmp_path)
    page.js("$('gear').click(); $('text').focus(); showPop(null);").check("document.activeElement.id")
    assert page.run() == ["text"]


def test_the_skip_links_go_past_the_stage_and_the_answers(tmp_path):
    html, states = served(tmp_path, ["One answer."])
    page = CallPage(html, states, start=1).js(KEY)
    page.js("$('skipmsg').click();").check("document.activeElement.id")
    page.js("$('skipplay').click();").check("document.activeElement.id")
    page.check("[...document.querySelectorAll('#skip a')].map((a) => a.textContent)")
    assert page.run() == ["text", "playpause", ["Skip to the message", "Skip to the player", "Read the board as text"]]


# ---- Back is a sentence, the speed is on the player -----------------------------------------------------------------

def test_back_goes_one_sentence_and_never_restarts_a_short_answer_by_a_fixed_ten_seconds(tmp_path):
    page = page_with(tmp_path, (SENTENCES,), start=1, seconds=9.0)
    page.js("$('playpause').click(); await playTo(5.0); audio.pause();").check("audio.currentTime")
    page.js("document.body.focus(); press('ArrowLeft');").check("audio.currentTime")       # 2 s into the second sentence: its start, not 0:00
    page.js("press('ArrowLeft');").check("audio.currentTime")       # at its start: the one before
    page.js("audio._t = 8; $('seek').focus(); press('ArrowLeft', {}, $('seek'));").check("audio.currentTime")
    page.js("press('PageDown', {}, $('seek'));").check("audio.currentTime")
    assert page.run() == [5.0, 3, 0, 6, 0]


def test_the_speed_buttons_of_the_settings_set_the_speed_and_it_is_remembered(tmp_path):
    page = page_with(tmp_path)
    page.check("[...document.querySelectorAll('#speeds button')].map((b) => b.dataset.speed + ':' + b.getAttribute('aria-pressed')).join(' ')")
    for n in (1.25, 0.75):
        page.js(f"document.querySelector('#speeds [data-speed=\"{n}\"]').click();").check("[speed, audio.playbackRate, localStorage.getItem('talk.speed')]")
    assert page.run() == ["0.75:false 0.85:false 1:true 1.25:false 1.5:false", [1.25, 1.25, "1.25"], [0.75, 0.75, "0.75"]]


def test_slower_and_faster_said_aloud_move_the_speed_one_step_and_stop_at_the_ends(tmp_path):
    page = page_with(tmp_path)
    page.js("runCommand('slower', {});").check("[speed, audio.playbackRate]")
    page.js("runCommand('slower', {}); runCommand('slower', {});").check("[speed, liveFlash.text]")
    page.js("runCommand('faster', {}); runCommand('faster', {}); runCommand('faster', {}); runCommand('faster', {}); runCommand('faster', {});").check("[speed, liveFlash.text]")
    assert page.run() == [[0.85, 0.85], [0.75, "Already as slow as it goes."], [1.5, "Already as fast as it goes."]]


def test_the_commands_the_server_hears_for_the_speed():
    import talk
    heard = {"Slower": "slower", "please go slower.": "slower", "Slow down": "slower", "faster!": "faster", "speed up": "faster",
             "Say that again slower": "repeat_slower", "πιο αργά": "slower", "go on": "resume", "slower please, I am lost": None}
    assert {text: talk.command_of(text) for text in heard} == heard


# ---- how you talk: the mic, and the Live switch in the settings ------------------------------------------------------

def test_the_end_of_turn_setting_is_one_row_of_three_toggle_buttons_that_is_remembered_and_shows_what_belongs_to_each_mode(tmp_path):
    page = page_with(tmp_path)
    state = ("[endMode, talkMode, localStorage.getItem('talk.endMode'), [...document.querySelectorAll('#endmode button')].map((b) => b.textContent + ':' + b.getAttribute('aria-pressed')),"
             " [$('delayrow').hidden, $('howrow').hidden], $('delaylabel').textContent, $('app').hasAttribute('data-live')]")
    page.check(state)
    page.js("document.querySelector('#endmode [data-choice=stop]').click();").check(state)
    page.js("document.querySelector('#endmode [data-choice=manual]').click();").check(state)
    page.js("document.querySelector('#endmode [data-choice=send]').click();").check(state)
    assert page.run() == [
        ["send", "live", '"send"', ["Send on pause:true", "Stop on pause:false", "Manual:false"], [False, True], "Pause before sending", False],
        ["stop", "manual", '"stop"', ["Send on pause:false", "Stop on pause:true", "Manual:false"], [False, True], "Stop listening after a pause", False],
        ["manual", "manual", '"manual"', ["Send on pause:false", "Stop on pause:false", "Manual:true"], [True, False], "Pause before sending", False],
        ["send", "live", '"send"', ["Send on pause:true", "Stop on pause:false", "Manual:false"], [False, True], "Pause before sending", False]]
    # the old row and the select it never was are gone: the page has toggle buttons and one range
    html = (STATIC / "call.html").read_text()
    assert "<select" not in html and 'id="livemode"' not in html and 'id="endpause"' not in html


def test_choosing_a_mode_never_opens_the_microphone(tmp_path):
    page = page_with(tmp_path)
    page.js("document.querySelector('#endmode [data-choice=manual]').click(); document.querySelector('#endmode [data-choice=send]').click(); await settle();")
    page.check("[!!live, starting, !!recorder]")
    assert page.run() == [[False, False, False]]


def test_the_old_two_settings_are_read_once_into_the_new_two(tmp_path):
    cases = [  # (kept by an earlier page, mode, delay)
        ({}, "send", 5),                                                  # a new page: Send on pause, 5 s
        ({"talkMode": "live"}, "send", 5),                                # Live kept on, pause never changed
        ({"talkMode": "live", "endPause": 800}, "send", 1),               # 0.8 s -> 1 s
        ({"talkMode": "live", "endPause": 1200}, "send", 1),              # 1.2 s -> 1 s
        ({"talkMode": "live", "endPause": 2000}, "send", 2),              # 2 s -> 2 s
        ({"talkMode": "manual"}, "manual", 5),                            # Live switched off by hand: Manual
        ({"talkMode": "bogus", "endPause": 77}, "send", 5),               # anything else: the defaults
        ({"endMode": "stop", "endDelay": 7, "talkMode": "live", "endPause": 800}, "stop", 7),   # the new choice wins over the old
        ({"endMode": "bogus", "endDelay": 99}, "send", 5),
        ({"endMode": "manual", "endDelay": 10}, "manual", 10)]
    for stored, mode, delay in cases:
        html, states = served(tmp_path, [])
        got = CallPage(html, states, stored=stored).check("[endMode, endDelay, talkMode, localStorage.getItem('talk.endMode'), localStorage.getItem('talk.endDelay')]").run()
        assert got == [[mode, delay, "live" if mode == "send" else "manual", json.dumps(mode), str(delay)]], stored


def test_the_delay_is_a_range_from_1_to_10_s_that_is_remembered(tmp_path):
    page = page_with(tmp_path)
    page.check("[$('delay').type, $('delay').getAttribute('min'), $('delay').getAttribute('max'), $('delay').value, endDelay, $('delayval').textContent]")
    page.js("$('delay').value = '8'; $('delay').dispatchEvent(new ShimEvent('input'));").check("[endDelay, localStorage.getItem('talk.endDelay'), $('delayval').textContent]")
    page.js("$('delay').value = '0'; $('delay').dispatchEvent(new ShimEvent('input'));").check("endDelay")
    page.js("$('delay').value = '40'; $('delay').dispatchEvent(new ShimEvent('input'));").check("endDelay")
    assert page.run() == [["range", "1", "10", "5", 5, "5"], [8, "8", "8"], 1, 10]


def test_the_mode_buttons_are_locked_while_recording(tmp_path):
    page = page_with(tmp_path)
    page.js("recorder = {}; paintAll();").check("[...document.querySelectorAll('#endmode button')].map((b) => b.disabled)")
    page.js("recorder = null; paintAll();").check("[...document.querySelectorAll('#endmode button')].map((b) => b.disabled)")
    assert page.run() == [[True] * 3, [False] * 3]


LIVE = ("live = {stream: {getAudioTracks: () => [{enabled: true}]}, ctx: null, rate: 16000, recent: [], pre: [], loud: 0, quiet: 0, voiced: 0, ms: 0, speech: false,"
        " chunks: [], floorTaken: false, parked: null, lastVoice: performance.now(), suspended: false, muted: false, noSignal: false, flatMs: 0}; talkMode = 'live'; wokeAt = -5000; paintAll();")


def test_the_line_above_the_field_names_what_an_open_microphone_is_doing(tmp_path):
    page = page_with(tmp_path)
    line = "[$('note').hidden ? '' : $('note').textContent, $('talk').getAttribute('aria-label')]"
    page.js(LIVE).check(line)
    page.js("live.speech = true; paintAll();").check(line)
    page.js("live.speech = false; live.suspended = true; paintAll();").check(line)
    page.js("live.suspended = false; live.parked = 'screen'; paintAll();").check(line)
    page.js("live.parked = null; live.noSignal = true; paintAll();").check("$('talk').getAttribute('aria-label')")
    page.js("live.noSignal = false; live = null; paintAll();").check(line)
    assert page.run() == [["", "Mute"], ["Hearing you…", "Mute"], ["Click anywhere to start listening.", "Start listening"],
                          ["Listening on another screen. Press the mic to listen here.", "Listen here"], "Mute", ["", "Listen"]]


def test_mute_keeps_the_microphone_open_and_sends_nothing_until_unmuted(tmp_path):
    page = page_with(tmp_path)
    page.js(LIVE + " const track = live.stream.getAudioTracks()[0]; live.stream.getAudioTracks = () => [track];")
    page.js("$('talk').click();")
    page.check("[live.muted, track.enabled, listening(), $('talk').getAttribute('aria-label'), $('app').hasAttribute('data-live')]")
    page.js("liveChunk(new Float32Array(2048).fill(0.5)); liveChunk(new Float32Array(2048).fill(0.5));").check("[live.loud, live.flatMs, live.speech]")
    page.js("$('talk').click();")
    page.check("[live.muted, track.enabled, listening(), $('talk').getAttribute('aria-label')]")
    assert page.run() == [[True, False, False, "Unmute", False], [0, 0, False], [False, True, True, "Mute"]]


def test_in_live_mode_the_headset_button_mutes_and_unmutes_and_otherwise_plays_and_pauses(tmp_path):
    page = page_with(tmp_path)
    press = lambda action: f"navigator.mediaSession.handlers[{action!r}]();"
    page.js(press("pause")).check("audio.paused")
    page.js(LIVE)
    page.js(press("pause")).check("[live.muted, listening()]")
    page.js(press("play")).check("[live.muted, listening()]")
    page.js("live.suspended = true;" + press("pause")).check("[live.muted, audio.paused]")
    assert page.run() == [True, [True, False], [False, True], [False, True]]


def test_a_stream_flat_at_zero_for_ten_seconds_is_no_sound_and_a_sound_clears_it(tmp_path):
    page = page_with(tmp_path)
    page.js(LIVE)
    page.js("for (let i = 0; i < 78; i++) liveChunk(new Float32Array(2048));").check("[live.flatMs, live.noSignal]")
    page.js("liveChunk(new Float32Array(2048));").check("[live.flatMs, live.noSignal]")
    page.js("liveChunk(new Float32Array(2048).fill(0.2));").check("[live.flatMs, live.noSignal]")
    # a quiet room is not a dead one: noise above the floor never counts
    page.js("for (let i = 0; i < 200; i++) liveChunk(new Float32Array(2048).fill(0.002));").check("[live.noSignal, live.flatMs]")
    assert page.run() == [[9984, False], [10112, True], [0, False], [False, 0]]


# ---- a typed turn that is only a command to the player (S-tv-7) -------------------------------------------------------------

SAYS = "sentTo.filter((x) => x[0] === '/api/say').map((x) => x[1].text)"


def test_a_typed_turn_that_is_only_a_speed_command_moves_the_voice_and_is_not_sent(tmp_path):
    page = page_with(tmp_path)
    page.js("const t = $('text'); t.value = 'slower'; fitText(); $('sendtext').click(); await settle();")
    page.check(f"[speed, audio.playbackRate, t.value, {SAYS}, liveFlash.text, $('announcer').textContent]")
    page.js("t.value = 'Faster, please!'; fitText(); t.dispatchEvent(new ShimEvent('keydown', {key: 'Enter', bubbles: true})); await settle();")
    page.check(f"[speed, t.value, {SAYS}]")
    # words after the command make it a question for Claude: it is sent, and the speed stays
    page.js("t.value = 'slower please, and explain tides'; fitText(); $('sendtext').click(); await settle();").check(f"[speed, {SAYS}]")
    assert page.run() == [[0.85, 0.85, "", [], "Slower: 0.85×", ""], [1, "", []], [1, ["slower please, and explain tides"]]]


def test_the_commands_the_page_applies_to_a_typed_turn_are_the_ones_the_server_hears_for_the_player():
    import talk
    wanted = {p: c for p, c in talk.COMMANDS.items() if c in ("slower", "faster", "repeat_slower", "repeat")}
    assert len(wanted) == 22
    other = {p: c for p, c in talk.COMMANDS.items() if c not in wanted.values()}
    page_cmds = json.loads(re.search(r"const LOCAL_COMMANDS = (\{.*?\});", (STATIC / "call-input.js").read_text(), re.S).group(1))
    assert page_cmds == wanted
    assert not set(page_cmds) & set(other)


def test_the_page_reads_a_command_with_courtesy_words_round_it_and_nothing_else(tmp_path):
    page = page_with(tmp_path)
    page.check("['Slower', 'please go slower.', 'Claude, speed up!', 'ξαναπές το πιο αργά', 'Repeat that', ''].map(localCommand)")
    page.check("['slower please, I am lost', 'make it slower', 'go on', 'stop', 'explain tides'].map(localCommand)")
    assert page.run() == [["slower", "slower", "faster", "repeat_slower", "repeat", None], [None] * 5]


# ---- why a recording gave no words (r1-mic-2) -------------------------------------------------------------------------------

def test_an_empty_recording_is_said_above_the_field_with_its_length_and_whether_the_microphone_gave_a_signal(tmp_path):
    page = page_with(tmp_path)
    page.check("[micNoteText({seconds: 2.46, peak: 0.0004}), micNoteText({seconds: 14.2, peak: 0.31}), micNoteText({seconds: 0.2, peak: 0}), micNoteText(undefined)]")
    # a recording that comes back empty: the note, not the toast, and it stays until the next press
    page.js("const f0 = globalThis.fetch; globalThis.fetch = async (p, o) => String(p).startsWith('/api/listen') ? {ok: true, status: 200, json: async () => ({text: ''})} : f0(p, o);")
    page.js("const wav = new Blob([new Uint8Array(100)], {type: 'audio/wav'}); wav.heard = {seconds: 3, peak: 0.002}; await sendWav(wav); await advance(13000);")
    page.check("[$('note').hidden, $('notetext').textContent, $('toast').hidden, $('toasttext').textContent]")
    page.js("showMicNote(''); await sendWav(Object.assign(new Blob([new Uint8Array(100)]), {heard: {seconds: 1, peak: 0.4}}));").check("$('notetext').textContent")
    page.js("await startRecording();").check("$('note').hidden")
    assert page.run() == [
        ["Nothing was heard in 2.5 s of recording: the microphone gave almost no signal. Check that it is switched on and not muted, then try again.",
         "Nothing was heard in 14 s of recording, though the microphone picked up some sound. Try again a little closer to it.",
         "Nothing was heard: the microphone gave almost no signal. Check that it is switched on and not muted, then try again.",
         "Nothing was heard, though the microphone picked up some sound. Try again a little closer to it."],
        [False, "Nothing was heard in 3.0 s of recording: the microphone gave almost no signal. Check that it is switched on and not muted, then try again.",
         True, ""],
        "Nothing was heard in 1.0 s of recording, though the microphone picked up some sound. Try again a little closer to it.",
        True]


# ---- TV, the theme, the engine's words -----------------------------------------------------------------------------------

def test_the_address_names_the_screen_and_the_gear_still_wins(tmp_path):
    html, states = served(tmp_path, [])
    state = "[screenMode, $('app').hasAttribute('data-tv'), localStorage.getItem('talk.screen')]"
    assert CallPage(html, states, query="?screen=tv").check(state).js("document.querySelector('#screen [data-choice=desk]').click();").check(state).run() == [
        ["tv", True, '"tv"'], ["desk", False, '"desk"']]
    assert CallPage(html, states, query="?screen=bogus").check(state).run() == [["desk", False, None]]


def test_the_page_is_light_until_a_theme_is_picked_and_the_choices_are_named_apart(tmp_path):
    html, states = served(tmp_path, [])
    assert re.search(r"""localStorage.getItem\("talk.theme"\) \|\| '"light"'""", html)
    page = CallPage(html, states).check("[theme, [...document.querySelectorAll('#theme button')].map((b) => b.textContent + ':' + b.getAttribute('aria-pressed')),"
                                         " [...document.querySelectorAll('#lang button')].map((b) => b.textContent), document.querySelector('#lang').previousElementSibling.textContent]")
    assert page.run() == [["light", ["Light:true", "Dark:false", "Auto:false"], ["Detect", "English", "Ελληνικά"], "Language"]]
    assert CallPage(html, states, stored={"theme": "dark"}).check("theme").run() == ["dark"]
    assert CallPage(html, states, stored={"theme": "system"}).check("theme").run() == ["system"]  # Auto, once picked, is kept


def test_a_dark_system_still_opens_the_page_light_until_dark_is_picked(tmp_path):
    html, states = served(tmp_path, [])
    dark = "darkMq.matches = true; darkMq.dispatchEvent?.(new ShimEvent('change')); applyTheme();"
    page = CallPage(html, states).js(dark).check("[document.documentElement.dataset.theme, toStage().filter(m => m.type === 'stage:theme').pop().theme]")
    page.js("document.querySelector('#theme [data-choice=dark]').click();").check("[document.documentElement.dataset.theme, store.get('theme')]")
    assert page.run() == [["light", "light"], ["dark", "dark"]]


def test_the_voice_is_described_in_plain_words_with_no_machine_or_profile(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states)
    for engine, voice, voices in (("Local", "en_US-amy-medium", []), ("Azure", "en-US-AvaMultilingualNeural", []), ("Azure", "en-US-AvaMultilingualNeural", [{"id": "a", "name": "Ava", "note": ""}])):
        page.js(f"CFG.engine = {engine!r}; CFG.voice = {voice!r}; CFG.voices = {json.dumps(voices)};").check("engineText()")
    assert page.run() == ["A voice made on this computer: free, a little slower to start",
                          "Ava, a cloud voice: quick to start, billed per character",
                          "A cloud voice: quick to start, billed per character"]   # under the list it is a sentence of its own


def test_the_page_with_no_call_shows_the_voices_to_choose_from():
    """The voice chosen before the first press goes with it (ensureCall), so the page with no call offers the voices too."""
    idle = [ln for ln in CSS["call-panel.css"].splitlines() if ln.startswith(".app[data-idle] ")]
    assert idle and all("#voices" not in ln for ln in idle)


def test_who_answers_is_on_the_start_page_and_hands_free_the_microphone_and_the_camera_have_their_places():
    """Since 12 December 2026 (the page redesign): who answers (and where it runs) is the "Start a note" section in the middle of the
    conversation, no longer a strip above the field; the microphone sits in the field, and hands-free and the camera are rows of the
    tools behind +."""
    assert 'id="strip"' not in HTML and 'id="whoseg"' not in HTML and 'id="whoabout"' not in HTML
    convo = HTML[HTML.index('id="convo"'):HTML.index('id="pill"')]
    start = convo[convo.index('id="start"'):convo.index('class="st-hint"')]
    assert 'id="startwho"' in start and 'id="startwhere"' in start and 'id="startwheresec"' in start
    assert 'id="handsfree"' not in start
    tools = HTML[HTML.index('id="pTools"'):HTML.index('id="pill"')]
    for row in ("handsfree", "toolplay", "camopen", "attachbtn", "actcopy", "heardrow"):
        assert f'id="{row}"' in tools, row
    pill = HTML[HTML.index('id="pill"'):HTML.index('id="notebar"')]
    for el in ("tools", "clear", "acts", "text", "converse", "player"):
        assert f'id="{el}"' in pill, el
    css = CSS["call-panel.css"]
    row = css[css.index(".srow{position"):css.index("}", css.index(".srow{position"))]
    assert "min-height:56px" in row   # a row of the list is a comfortable thumb target
    assert "min-height:44px" in css[css.index("@media (max-width:760px){.srow"):][:80]


# ---- layout the page keeps, pinned by the stylesheets (no box measures under node; tools/talk_render shows them) ---------------

CSS = {name: (STATIC / name).read_text() for name in ("call.css", "call-panel.css")}
HTML = (STATIC / "call.html").read_text()


def block(css, header):
    """The text inside the braces of the first `header { ... }` (an @media or @container), braces matched."""
    start = css.index(header + "{") + len(header) + 1 if (header + "{") in css else css.index(header + " {") + len(header) + 2
    depth, i = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(css[i], 0); i += 1
    return css[start:i - 1]


def decls(css, selector):
    """The declarations of the rule whose selector is exactly `selector`, as a dict (the first such rule)."""
    m = re.search(r"(?:^|[}\n])\s*" + re.escape(selector) + r"\{([^}]*)\}", css)
    assert m, f"no rule for {selector}"
    return {k.strip(): v.strip() for k, v in (d.split(":", 1) for d in m.group(1).split(";") if ":" in d)}


def test_end_call_is_the_last_row_of_the_settings_sheet_which_scrolls_in_its_body():
    pop = HTML[HTML.index('id="pGear"'):HTML.index('id="pKeys"')]
    assert pop.index('class="sheethead"') < pop.index('class="sheetbody"') < pop.index('id="follow"') < pop.index('id="keysrow"') < pop.index('id="end"')
    assert 'id="demo"' not in HTML   # the Stage demo is gone (11 December 2026)
    assert ".app[data-voice] #follow{display:none}" in CSS["call-panel.css"]   # no stage on a phone: no switch for it
    assert pop.count("</div>") == pop.count("<div")
    panel = CSS["call-panel.css"]
    assert decls(panel, ".sheet")["inset"] == "0" and decls(panel, ".sheet")["flex-direction"] == "column"
    body = decls(panel, ".sheetbody")
    assert body["overflow"] == "auto" and body["flex"] == "1" and body["min-height"] == "0"      # the head stays, the body scrolls
    assert "color" in decls(panel, ".endrow")


def test_on_a_phone_the_targets_are_44_px_and_the_header_is_44_px_high():
    phone = block(CSS["call-panel.css"], "@media (max-width:760px)")
    assert decls(phone, ".ib,.compose .ib") == {"width": "44px", "height": "44px"}
    assert decls(phone, ".phead")["min-height"] == "44px"
    assert decls(CSS["call-panel.css"], ".phead")["min-height"] == "calc(54px * var(--tv))"
    assert decls(CSS["call-panel.css"], ".topic")["text-overflow"] == "ellipsis"


# ---- the markup ------------------------------------------------------------------------------------------------------------

def test_the_page_has_the_settings_the_keys_row_and_no_mode_switch_or_rail():
    html = (STATIC / "call.html").read_text()
    for gone in ("modechip", 'id="tmode"', 'id="liveopts"', 'id="modesw"', 'id="yourturn"', 'id="keyhint"', 'id="keysbtn"', 'id="speedchip"',
                 'id="collapse"', 'id="expand"', 'id="fullscreen"', 'id="tvoffer"', 'id="statestrip"', 'id="nowcard"', 'id="queuerow"', 'id="welcome"'):
        assert gone not in html, gone
    for there in ("keysrow", "skipmsg", "skipplay", 'id="pKeys"', 'id="endmode"', 'id="delay"', 'id="talkhow"', 'id="geardone"'):
        assert there in html, there
    assert "paintModeChip" not in (STATIC / "call.js").read_text() + (STATIC / "call-input.js").read_text()


# ---- typed input: a first send, a draft over a reload, a keyboard start (bd1125b-vote-6, -7, -8) --------------------------

def test_a_typed_command_with_nothing_to_act_on_still_says_it_was_taken_and_not_sent(tmp_path):
    page = page_with(tmp_path)
    page.js("const t = $('text'); t.value = 'repeat that'; fitText(); $('sendtext').click(); await settle();")
    page.check(f"[t.value, {SAYS}, liveFlash.text]")
    page.js("t.value = 'slower'; fitText(); $('sendtext').click(); await settle();").check("liveFlash.text")
    assert page.run() == [["", [], "Nothing to repeat yet. Not sent to Claude."], "Slower: 0.85×"]


def test_pressing_send_twice_before_the_server_answers_sends_the_words_once(tmp_path):
    page = page_with(tmp_path)
    page.js("const t = $('text'); t.value = 'explain tides'; fitText(); sendText(); sendText(); t.dispatchEvent(new ShimEvent('keydown', {key: 'Enter', bubbles: true})); await settle();")
    page.check(f"[{SAYS}, $('text').value]")
    # a composing Enter (an input method confirming its word) is not a send
    page.js("t.value = 'ni'; fitText(); t.dispatchEvent(new ShimEvent('keydown', {key: 'Enter', isComposing: true, bubbles: true})); await settle();")
    page.check(f"[{SAYS}.length, t.value]")
    assert page.run() == [[["explain tides"], ""], [1, "ni"]]


def test_the_draft_is_kept_per_call_over_a_reload_and_cleared_by_a_send_and_by_the_end(tmp_path):
    page = page_with(tmp_path)
    page.js("const t = $('text'); t.value = 'half a thought'; t.dispatchEvent(new ShimEvent('input')); await settle();")
    page.check("Object.fromEntries(Object.entries(sessionStorage.dump()).filter(([k]) => k.startsWith('talk.draft.')))")
    page.js("$('sendtext').click(); await settle();").check("[Object.fromEntries(Object.entries(sessionStorage.dump()).filter(([k]) => k.startsWith('talk.draft.'))), t.value]")
    assert page.run() == [{f"talk.draft.{CALL}": "half a thought"}, [{}, ""]]
    # a reload: the tab's session storage still holds it, and the page puts it back with Send showing
    again = page_with(tmp_path, session={f"talk.draft.{CALL}": "half a thought"})
    again.check("[$('text').value, $('sendtext').disabled, document.activeElement === $('text')]")
    # another call's draft is not this call's
    other = page_with(tmp_path, session={"talk.draft.someone-else": "not mine"})
    other.check("[$('text').value, $('sendtext').hidden]")
    assert again.run() == [["half a thought", False, True]]
    assert other.run() == [["", True]]


def test_a_kept_draft_is_not_put_over_a_say_back_question_and_goes_when_the_call_ends(tmp_path):
    page = page_with(tmp_path, session={f"talk.draft.{CALL}": "old words"})
    page.js("$('text').value = ''; answering = 'q1'; restoreDraft();").check("[$('text').value, Object.fromEntries(Object.entries(sessionStorage.dump()).filter(([k]) => k.startsWith('talk.draft.')))]")
    page.js("answering = null; view.ended = true; paintAll();").check("Object.fromEntries(Object.entries(sessionStorage.dump()).filter(([k]) => k.startsWith('talk.draft.')))")
    assert page.run() == [["", {f"talk.draft.{CALL}": "old words"}], {}]


def test_the_message_field_takes_the_focus_on_load_on_a_wide_screen_and_not_on_a_phone(tmp_path):
    wide = page_with(tmp_path).check("document.activeElement === $('text')")
    assert wide.run() == [True]
    phone = page_with(tmp_path)
    phone.js("""globalThis.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
      document.body.focus(); vm.runInThisContext(readFileSync(%r, 'utf8'));""" % str(STATIC / "call-boot.js"))
    phone.check("document.activeElement === $('text')")
    assert phone.run() == [False]


# ---- the voice level: set on the two glows, never on #app (a change on #app restyles the whole conversation each frame) --

def test_the_voice_level_is_set_on_the_mic_and_the_frame_and_never_on_the_app(tmp_path):
    page = page_with(tmp_path)
    page.js("levels[BARS - 1] = 0.5; paintMeter();")
    page.check("[document.getElementById('app').style.getPropertyValue('--lvl'), $('talk').style.getPropertyValue('--lvl'),"
               " document.querySelector('.frame').style.getPropertyValue('--lvl')]")
    page.js("setLvl(null);")
    page.check("[$('talk').style.getPropertyValue('--lvl'), document.querySelector('.frame').style.getPropertyValue('--lvl')]")
    assert page.run() == [["", "0.50", "0.50"], ["", ""]]


# ---- resting: the microphone stays open, nothing reaches Claude until "start listening" ---------------------------------

def test_resting_shows_a_large_screen_keeps_the_mic_open_and_the_wake_word_or_a_click_ends_it(tmp_path):
    page = page_with(tmp_path, (SENTENCES,), start=1, seconds=9.0)
    state = ("[live.resting, listening(), $('rest').hidden, $('note').hidden ? '' : $('note').textContent,"
             " $('talk').getAttribute('aria-label'), audio.paused]")
    page.js(LIVE + " document.body.focus(); press(' ');").check("audio.paused")
    page.js("runCommand('rest', {}); paintAll();").check(state)
    page.js("runCommand('wake', {}); paintAll();").check(state)
    page.js("runCommand('rest', {}); $('rest').click();").check("[live.resting, $('rest').hidden]")
    page.js("runCommand('rest', {}); $('talk').click();").check("[live.resting, live.muted]")
    assert page.run() == [
        False,
        [True, False, False, "Resting: only “start listening” is heard.", "Start listening", True],
        [False, True, True, "Listening again.", "Mute", True],
        [False, True], [False, False]]


def test_speech_while_resting_is_posted_as_resting_holds_no_answer_and_never_counts_as_a_turn(tmp_path):
    page = page_with(tmp_path, (SENTENCES,), start=1, seconds=9.0)
    page.js(LIVE + " live.resting = true; document.body.focus(); press(' ');")
    page.js("for (let i = 0; i < 4; i++) liveChunk(new Float32Array(2048).fill(0.002)); for (let i = 0; i < 4; i++) liveChunk(new Float32Array(2048).fill(0.3));").check("[live.speech, !!held, audio.volume, audio.paused]")
    page.js("live.speech = false; liveQueue.length = 0;")
    page.js("const listens = [], pass = globalThis.fetch; globalThis.fetch = async (path, o) => String(path).startsWith('/api/listen')"
            " ? (listens.push(String(path)), {ok: true, status: 200, json: async () => ({text: '', resting: true})}) : pass(path, o);")
    page.js("sendLive({chunks: [new Float32Array(2048)], rate: 16000, over: null, gate: false, resting: true}); await advance(200);")
    page.check("listens")
    page.check("[busy, trouble]")
    assert page.run() == [[True, False, 1, False], ["/api/listen?lang=en&live=1&settled=1&resting=1"], [False, None]]


# ---- the microphone picker ------------------------------------------------------------------------------------------------

MICS = ("navigator.mediaDevices = {enumerateDevices: async () => globalThis.devices, opened: [],"
        " getUserMedia: async (c) => { navigator.mediaDevices.opened.push(c.audio.deviceId ? c.audio.deviceId.exact : 'system');"
        " if (c.audio.deviceId && !globalThis.devices.some((d) => d.deviceId === c.audio.deviceId.exact)) throw new Error('gone'); return {}; }};"
        " globalThis.devices = [{kind: 'audioinput', deviceId: 'default', label: 'Default'}, {kind: 'audioinput', deviceId: 'in1', label: 'Built-in Audio Analog Stereo'},"
        " {kind: 'audioinput', deviceId: 'usb1', label: 'USB Wireless Mic Receiver'}, {kind: 'audiooutput', deviceId: 'out1', label: 'Speakers'}];")
PICKED = "[...document.querySelectorAll('#mics .mic')].map((b) => (b.getAttribute('aria-pressed') === 'true' ? '* ' : '') + b.textContent)"


def test_the_picker_lists_the_inputs_prefers_a_usb_one_and_remembers_a_choice(tmp_path):
    page = page_with(tmp_path)
    page.js(MICS + " await listMics();").check(f"[$('microw').hidden, {PICKED}]")
    page.js("await openMic();").check("navigator.mediaDevices.opened.at(-1)")
    page.js("document.querySelector('#mics [data-choice=in1]').click();").check(f"[localStorage.getItem('talk.mic'), {PICKED}]")
    page.js("await openMic();").check("navigator.mediaDevices.opened.at(-1)")
    page.js("document.querySelector('#mics [data-choice=\"\"]').click(); globalThis.devices = globalThis.devices.slice(0, 2); await openMic();")
    page.check("[navigator.mediaDevices.opened.at(-1), localStorage.getItem('talk.mic')]")
    assert page.run() == [
        [False, ["System default", "Built-in Audio Analog Stereo", "* USB Wireless Mic Receiver"]],
        "usb1",
        ['"in1"', ["System default", "* Built-in Audio Analog Stereo", "USB Wireless Mic Receiver"]],
        "in1",
        ["system", '""']]


def test_a_kept_microphone_that_is_unplugged_falls_back_to_the_system_choice(tmp_path):
    page = page_with(tmp_path, stored={"mic": "usb1"})
    page.js(MICS + " globalThis.devices = globalThis.devices.slice(0, 2); await openMic();").check(f"[navigator.mediaDevices.opened, {PICKED}]")
    assert page.run() == [[["system"], ["* System default", "Built-in Audio Analog Stereo"]]]
