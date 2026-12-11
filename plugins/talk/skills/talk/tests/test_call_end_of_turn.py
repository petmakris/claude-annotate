"""How a turn ends (Settings > Listening > "When I stop talking"): Send on pause with its countdown ring, Stop on pause, Manual with
tap, Hold Space and Hold the mic, and the keys that go with every mode. Run under node on the page's own scripts (call_page.py)."""
import json

from call_page import STATIC, CallPage, needs_node, served

pytestmark = needs_node

# a microphone that gives 100 ms of sound or quiet each time the test says so (48 kHz, 4800 samples), a server that hears "heard words"
MIC = ("navigator.mediaDevices = {enumerateDevices: async () => [], getUserMedia: async () => ({getTracks: () => [], getAudioTracks: () => []})};"
       " globalThis.AudioContext = class { constructor() { this.sampleRate = 48000; this.destination = {}; }"
       " createMediaStreamSource() { return {connect() {}, disconnect() {}}; }"
       " createScriptProcessor() { const n = {connect() {}, disconnect() {}}; globalThis.micNode = n; return n; } close() {} };"
       " const chunk = (v) => micNode.onaudioprocess({inputBuffer: {getChannelData: () => new Float32Array(4800).fill(v)}});"
       " globalThis.speak = (n = 1) => { for (let i = 0; i < n; i++) chunk(0.1); }; globalThis.hush = (n = 1) => { for (let i = 0; i < n; i++) chunk(0); };"
       " const posted = []; const f1 = globalThis.fetch;"
       " globalThis.fetch = async (p, o) => { const s = String(p);"
       "  if (s.startsWith('/api/listen/piece')) { posted.push(s); return {ok: true, status: 200, json: async () => ({ok: true})}; }"
       "  if (s.startsWith('/api/listen')) { posted.push(s); return {ok: true, status: 200, json: async () => ({text: 'heard words'})}; }"
       "  return f1(p, o); };"
       " const press = (key, o = {}, at = document.body) => at.dispatchEvent(new ShimEvent(o.type || 'keydown', {key, metaKey: !!o.meta, shiftKey: !!o.shift, repeat: !!o.repeat, bubbles: true}));"
       " const SAYS = () => sentTo.filter((x) => x[0] === '/api/say').map((x) => x[1].text);")
# the open microphone of Send on pause, driven a 128 ms chunk at a time (2048 samples at 16 kHz), what it would send caught
LIVE = ("focusOnly = false; live = {stream: {getAudioTracks: () => [{enabled: true}]}, ctx: null, rate: 16000, recent: [], pre: [], loud: 0, quiet: 0, voiced: 0, ms: 0, speech: false,"
        " chunks: [], floorTaken: false, parked: null, lastVoice: performance.now(), suspended: false, muted: false, noSignal: false, flatMs: 0, resting: false, kept: false};"
        " paintAll(); const sent = []; sendLive = async (u) => { sent.push(u); };"
        " const loud = (n = 1) => { for (let i = 0; i < n; i++) liveChunk(new Float32Array(2048).fill(0.3)); };"
        " const quiet = (n = 1) => { for (let i = 0; i < n; i++) liveChunk(new Float32Array(2048)); }; quiet(2);")   # two quiet chunks first: the room's floor
RING = "[$('ring').hidden, $('ringn').textContent, $('ring').getAttribute('aria-label'), $('note').hidden ? '' : $('note').textContent]"


def page(tmp_path, start=0, answers=(), **kw):
    html, states = served(tmp_path, list(answers))
    return CallPage(html, states, start=start, **kw).js(MIC)


# ---- Send on pause: the ring, the cancel, the delay ------------------------------------------------------------------------------

def test_the_ring_counts_the_chosen_delay_down_and_the_turn_goes_when_it_is_over_and_not_before(tmp_path):
    p = page(tmp_path).js(LIVE)
    p.js("loud(8); quiet(4);").check("[sent.length, $('ring').hidden]")                 # 512 ms of quiet: a breath, no ring yet
    p.js("quiet(2);").check(RING)                                                         # 768 ms: the ring is up, 5 s delay, 5 s to go (rounded up)
    p.js("quiet(18);").check("[sent.length, $('ringn').textContent, $('ringp').style.strokeDashoffset]")   # 2.56 s: half of it is gone
    p.js("quiet(15);").check("[sent.length, live.quiet, $('ringn').textContent]")        # 4.99 s: still waiting
    p.js("quiet(1);").check("[sent.length, $('ring').hidden, live.speech]")              # 5.12 s: it goes, the ring with it
    assert p.run() == [[0, True], [False, "5", "Keep going: sending in 5 seconds", "Sending in 5 s · speak or tap the ring to keep going · Return sends now"],
                       [0, "2", "61"], [0, 4992, "1"], [1, True, False]]


def test_speech_during_the_countdown_cancels_it_and_the_wait_starts_again(tmp_path):
    p = page(tmp_path).js(LIVE)
    p.js("loud(8); quiet(20);").check("[$('ring').hidden, sent.length]")
    p.js("loud(1);").check("[$('ring').hidden, live.quiet, sent.length]")
    p.js("quiet(39);").check("[sent.length, $('ring').hidden]")
    p.js("quiet(1);").check("sent.length")
    assert p.run() == [[False, 0], [True, 0, 0], [0, False], 1]


def test_a_tap_on_the_ring_or_esc_keeps_the_turn_open_until_more_speech_or_return(tmp_path):
    p = page(tmp_path).js(LIVE)
    p.js("loud(8); quiet(10); $('ring').click(); quiet(300);").check("[sent.length, $('ring').hidden, live.kept, live.speech, $('note').textContent]")
    p.js("loud(1); quiet(10);").check("[live.kept, sent.length, $('ring').hidden]")                  # speech takes it up again: the pause counts afresh
    p.js("press('Escape');").check("[live.kept, $('ring').hidden]")                                    # Esc is the same as the tap
    p.js("quiet(300);").check("sent.length")
    p.js("press('Enter');").check("[sent.length, live.speech]")                                        # and Return sends it
    assert p.run() == [[0, True, True, True, "Still listening · nothing was sent"], [False, 0, False], [True, True], 0, [1, False]]


def test_return_sends_the_turn_at_once_from_anywhere_and_a_button_keeps_its_own_return(tmp_path):
    p = page(tmp_path).js(LIVE)
    p.js("loud(8); quiet(8); press('Enter', {}, $('gear'));").check("sent.length")                    # a focused button: Return presses it, not the send
    p.js("document.body.focus(); press('Enter');").check("[sent.length, $('ring').hidden]")
    assert p.run() == [0, [1, True]]


def test_the_whole_wait_is_the_delay_whatever_the_delay_is(tmp_path):
    p = page(tmp_path).js(LIVE)
    for seconds in (1, 2, 5, 10):
        p.js(f"endDelay = {seconds}; sent.length = 0; loud(8); globalThis.heard = 0; while (!sent.length && heard < 200) {{ quiet(1); heard++; }}").check("[endDelay, heard * 128 >= endDelay * 1000, heard * 128 < endDelay * 1000 + 128]")
    assert p.run() == [[s, True, True] for s in (1, 2, 5, 10)]


def test_a_turn_goes_to_the_server_as_settled_so_the_server_adds_no_hold_of_its_own(tmp_path):
    p = page(tmp_path).js(LIVE.replace("sendLive = async (u) => { sent.push(u); };", ""))
    p.js("globalThis.fetch = async (path) => { sentTo.push([String(path), null]); return {ok: true, status: 200, json: async () => ({text: 'x', held: true})}; };")
    p.js("await sendLive({chunks: [new Float32Array(1600)], rate: 16000, gate: false}); ")
    p.check("sentTo.filter((s) => s[0].startsWith('/api/listen')).map((s) => Object.fromEntries(new URLSearchParams(s[0].split('?')[1])))")
    assert p.run() == [[{"lang": "en", "live": "1", "settled": "1"}]]


# ---- Stop on pause: the microphone closes, nothing is sent ------------------------------------------------------------------------

def test_stop_on_pause_closes_the_microphone_after_the_delay_and_leaves_the_words_in_the_field(tmp_path):
    p = page(tmp_path).js("setEndMode('stop'); endDelay = 2;")
    p.js("await startRecording(); speak(6); hush(19); await settle();").check("[!!recorder, $('text').value]")
    p.check("$('note').textContent")
    p.js("hush(1); await settle();").check("[!!recorder, $('text').value, SAYS(), spoken]")
    p.check("$('note').textContent")
    assert p.run() == [[True, ""], "Listening · I stop after 2 s of quiet", [False, "heard words", [], True],
                       "Stopped listening · your words wait. Tap the mic to add more."]


def test_stop_on_pause_gives_a_slow_starter_more_time_and_a_click_is_not_speech(tmp_path):
    p = page(tmp_path).js("setEndMode('stop'); endDelay = 1;")
    p.js("await startRecording(); hush(79); await settle();").check("!!recorder")                      # 7.9 s of quiet before a word: still open
    p.js("hush(1); await settle();").check("!!recorder")                                                # 8 s: gives up, and says nothing was heard
    p.js("await startRecording(); speak(2); hush(10); await settle();").check("!!recorder")             # 200 ms of noise, then a pause: not a word, the wait starts again
    assert p.run() == [True, False, True]


def test_the_pause_means_nothing_in_manual_and_the_microphone_stays_open_until_it_is_stopped(tmp_path):
    p = page(tmp_path).js("setEndMode('manual');")
    p.js("await startRecording(); speak(6); hush(900); await settle();").check("[!!recorder, $('note').textContent, $('converse').classList.contains('rec'), $('converse').getAttribute('aria-label')]")
    p.js("$('converse').click(); await settle();").check("[!!recorder, $('text').value, SAYS(), $('note').textContent]")
    p.js("$('converse').click(); await settle();").check("[!!recorder, $('converse').classList.contains('rec')]")
    assert p.run() == [[True, "Recording · press Stop and every word stays", True, "Stop"],
                       [False, "heard words", [], "Stopped · check the words, then Send"], [True, True]]


# ---- Manual: hold Space, hold the mic ----------------------------------------------------------------------------------------------

def test_hold_space_talks_while_held_and_never_sends_and_it_takes_the_place_of_play_and_pause_only_in_that_choice(tmp_path):
    p = page(tmp_path, start=1, answers=("A short answer.",)).js("setEndMode('manual'); talkHow = 'tap'; document.body.focus();")
    p.js("press(' '); await settle();").check("[!!recorder, audio.paused]")                           # Hold Space not chosen: Space plays, as ever
    p.js("press(' '); await settle(); talkHow = 'space'; paintAll();").check("[!!recorder, audio.paused]")
    p.js("press(' '); await settle();").check("[!!recorder, recorder && recorder.how, audio.paused]")
    p.js("press(' ', {repeat: true}); speak(5); press(' ', {type: 'keyup'}); await settle();").check("[!!recorder, $('text').value, SAYS()]")
    p.js("$('text').value = ''; fitText(); document.body.focus(); press(' '); await settle();").check("!!recorder")   # a second hold, then it is dropped by Esc below
    p.js("press('Escape'); await settle();").check("[!!recorder, $('text').value]")
    assert p.run() == [[False, False], [False, True], [True, "space", True], [False, "heard words", []], True, [False, ""]]


def test_hold_space_is_left_to_the_message_field_while_it_holds_words(tmp_path):
    p = page(tmp_path).js("setEndMode('manual'); talkHow = 'space'; $('text').focus(); $('text').value = 'some words'; fitText();")
    p.js("press(' ', {}, $('text')); await settle();").check("!!recorder")
    p.js("$('text').value = ''; press(' ', {}, $('text')); await settle();").check("!!recorder")
    assert p.run() == [False, True]


def test_holding_the_mic_talks_while_held_and_stops_on_letting_go(tmp_path):
    down = "$('converse').dispatchEvent(new ShimEvent('pointerdown', {clientY: 500, pointerId: 1, button: 0}));"
    up = "$('converse').dispatchEvent(new ShimEvent('pointerup', {clientY: 500, pointerId: 1}));"
    p = page(tmp_path).js("setEndMode('manual'); talkHow = 'mic';")
    p.js(down + " await settle(); speak(4);").check("[!!recorder, recorder.how, $('lockchip').hidden, $('converse').classList.contains('held'), $('note').textContent]")
    p.js("holdFrom.at -= 1000;" + up + " await settle();").check("[!!recorder, $('text').value, $('lockchip').hidden, SAYS()]")
    assert p.run() == [[True, "hold", False, True, "Listening while you hold · let go to stop"], [False, "heard words", True, []]]


def test_sliding_up_locks_the_mic_open_and_a_tap_stops_it_and_a_quick_tap_leaves_it_open(tmp_path):
    down = "$('converse').dispatchEvent(new ShimEvent('pointerdown', {clientY: 500, pointerId: 1, button: 0}));"
    move = lambda y: f"$('converse').dispatchEvent(new ShimEvent('pointermove', {{clientY: {y}, pointerId: 1}}));"
    up = "$('converse').dispatchEvent(new ShimEvent('pointerup', {clientY: 400, pointerId: 1}));"
    p = page(tmp_path).js("setEndMode('manual'); talkHow = 'mic';")
    p.js(down + " await settle(); speak(4);" + move(480)).check("recorder.locked")                       # not far enough
    p.js(move(440)).check("[recorder.locked, $('lockchip').hidden, $('converse').classList.contains('held')]")
    p.js("holdFrom.at -= 1000;" + up + " $('converse').click(); await settle();").check("[!!recorder, recorder.locked, $('note').textContent]")   # the click after letting go is no press
    p.js("$('converse').click(); await settle();").check("[!!recorder, $('text').value]")                  # a tap on the locked mic stops it
    p.js(down + " await settle(); speak(4); $('converse').dispatchEvent(new ShimEvent('pointerup', {clientY: 500, pointerId: 1})); $('converse').click(); await settle();")
    p.check("[!!recorder, recorder.locked, recorder.how]")                                                    # a tap too short for a hold: it stays open
    assert p.run() == [False, [True, True, False], [True, True, "Locked · tap the mic to stop"], [False, "heard words"], [True, True, "hold"]]


# ---- keys for every mode -------------------------------------------------------------------------------------------------------------

def test_return_sends_the_words_in_the_field_from_anywhere_on_the_page(tmp_path):
    p = page(tmp_path).js("$('text').value = 'a question'; fitText(); document.body.focus();")
    p.js("press('Enter', {shift: true});").check("SAYS()")
    p.js("press('Enter'); await settle();").check("[SAYS(), $('text').value]")
    assert p.run() == [[], [["a question"], ""]]


def test_with_command_return_chosen_return_is_a_new_line_and_only_command_return_sends(tmp_path):
    p = page(tmp_path).js("document.querySelector('#sendkey [data-choice=cmd]').click(); $('text').value = 'a question'; fitText();")
    p.check("[sendKey, localStorage.getItem('talk.sendKey'), [...document.querySelectorAll('#sendkey button')].map((b) => b.textContent + ':' + b.getAttribute('aria-pressed'))]")
    p.js("const plain = new ShimEvent('keydown', {key: 'Enter', bubbles: true}); $('text').dispatchEvent(plain); document.body.focus(); press('Enter');").check("[plain.defaultPrevented, SAYS()]")
    p.js("press('Enter', {meta: true}, $('text')); await settle();").check("[SAYS(), $('text').value]")
    p.js("$('text').value = 'again'; fitText(); press('Enter', {meta: true}); await settle();").check("SAYS()")
    p.js("document.querySelector('#sendkey [data-choice=enter]').click();").check("[sendKey, localStorage.getItem('talk.sendKey')]")
    assert p.run() == [["cmd", '"cmd"', ["Return:false", "⌘ Return:true"]], [False, []], [["a question"], ""], ["a question", "again"], ["enter", '"enter"']]


def test_esc_discards_a_recording_and_the_server_stops_hearing_it(tmp_path):
    p = page(tmp_path).js("setEndMode('manual');")
    p.js("await startRecording(); speak(3); await advance(320); press('Escape'); await advance(50);").check("[!!recorder, $('text').value, posted.filter((s) => s.includes('cancel=1')).length]")
    assert p.run() == [[False, "", 1]]


def test_return_while_recording_is_done_and_its_words_wait_for_the_next_return(tmp_path):
    p = page(tmp_path).js("setEndMode('manual');")
    p.js("await startRecording(); speak(4); press('Enter'); await settle();").check("[!!recorder, $('text').value, SAYS()]")
    p.js("press('Enter'); await settle();").check("SAYS()")
    assert p.run() == [[False, "heard words", []], ["heard words"]]


def test_the_keys_sheet_names_the_send_choice_and_esc_and_hold_space_rows():
    from test_call_input import HTML
    assert 'id="ring"' in HTML and 'id="lockchip"' in HTML and "<select" not in HTML
    text = (STATIC / "call-input.js").read_text()
    for there in ('id: "keep"', 'id: "hold"', "keys.sendwith"):
        assert there in text, there


# ---- the setting and its migration are read once ------------------------------------------------------------------------------------

def test_the_choice_is_stored_under_new_names_and_the_old_ones_are_left_alone(tmp_path):
    html, states = served(tmp_path, [])
    got = CallPage(html, states, stored={"talkMode": "live", "endPause": 2000}).check("[localStorage.getItem('talk.endMode'), localStorage.getItem('talk.endDelay'), localStorage.getItem('talk.endPause')]").run()
    assert got == [['"send"', "2", "2000"]]
    assert json.loads(got[0][0]) == "send"
