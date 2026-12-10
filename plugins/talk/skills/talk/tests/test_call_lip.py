"""The camera check and its gauge (call-lip.js, with call-live.js), run under node (call_page.py) on the page's own scripts.

The face rule: with no face in the picture (or a head turned far away) the camera has no say and speech is kept; only a face with a
shut mouth drops speech and keeps it from interrupting an answer. The switch: the gauge starts off and never starts the camera by
itself, runs only while Live listens and is not muted, stops the camera stream when off or paused, and detects about 15 times a
second. MediaPipe is never loaded here: a test puts a fake landmarker in `lipMarker`, or feeds detections to `lipSee` itself."""
import math

import pytest

from call_page import CallPage, needs_node, served

pytestmark = needs_node


@pytest.fixture(autouse=True)
def talker_on(monkeypatch):
    # the gauge is part of the talker's page; the suite's conftest turns the talker off
    monkeypatch.setenv("TALK_TALKER", "1")

# A clock the test moves: the camera check and live mode both read performance.now().
CLOCK = "let T = 100000; Object.defineProperty(performance, 'now', {value: () => T, configurable: true});"

# A microphone and a camera: every stream's tracks are kept so a test can see which were stopped.
DEVICES = (
    "const tracks = []; navigator.mediaDevices = {enumerateDevices: async () => [], asked: [],"
    " getUserMedia: async (c) => { const kind = c.video ? 'video' : 'audio'; navigator.mediaDevices.asked.push(kind);"
    "  const tr = {kind, enabled: true, stopped: false, stop() { this.stopped = true; }}; tracks.push(tr);"
    "  return {getTracks: () => [tr], getAudioTracks: () => (kind === 'audio' ? [tr] : [])}; }};"
    " globalThis.AudioContext = class { constructor() { this.sampleRate = 16000; this.destination = {}; this.state = 'running'; }"
    "  createMediaStreamSource() { return {connect() {}, disconnect() {}}; }"
    "  createScriptProcessor() { return {connect() {}, disconnect() {}}; } close() {} };"
    " const cams = () => tracks.filter((x) => x.kind === 'video');"
)

# A face (jaw score and head turn in degrees) or none, as MediaPipe gives it.
def _matrix(yaw):
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    # a turn about the vertical axis, column by column
    return [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, -40, 1]


SEE = (
    "const result = (face, jaw = 0, yaw = 0) => face ? {faceBlendshapes: [{categories: [{categoryName: 'jawOpen', score: jaw}]}],"
    " facialTransformationMatrixes: [{rows: 4, columns: 4, data: MATRIX[yaw]}]} : {faceBlendshapes: [], facialTransformationMatrixes: []};"
    " const see = (face, jaw, yaw) => lipSee(result(face, jaw, yaw), T);"
).replace("MATRIX", "({" + ", ".join(f"{y}: {_matrix(y)}" for y in (0, 20, 60)) + "})")

# The camera running with a face or not, and an utterance of 12 voiced chunks (128 ms each) then a pause that ends it. `mouth` moves
# the jaw open and shut while it speaks; a face that is still keeps its jaw at one score.
UTTER = (
    "const chunk = (lvl) => { T += 128; liveChunk(new Float32Array(2048).fill(lvl)); };"
    " function utter(face, mouth, yaw = 0, n = 12) {"
    "  for (let i = 0; i < 4; i++) { if (face !== null) see(face, 0.03, yaw); chunk(0.002); }"
    "  for (let i = 0; i < n; i++) { if (face !== null) see(face, mouth ? (i % 2 ? 0.5 : 0.05) : 0.03, yaw); chunk(0.3); }"
    "  for (let i = 0; i < 24 && live.speech; i++) { if (face !== null) see(face, 0.03, yaw); chunk(0.0); } }"
    " const sent = []; sendLive = async (u) => { sent.push(u); };"
)
CAMERA_ON = ("lipWant = true; lip = {stream: {getTracks: () => []}, video: {readyState: 2}, starting: false, jaw: [], face: false,"
             " seenAt: -1e9, yaw: 0, token: -1, timer: 0}; paintLip();")
GAUGE = "[$('camera').dataset.state, $('gcap').textContent, $('gbadge').style.display !== 'none' ? $('gbadget').textContent : '']"


def page(tmp_path, answers=(), **kw):
    html, states = served(tmp_path, list(answers), seconds=kw.pop("seconds", 4.0))
    return CallPage(html, states, **kw).js(CLOCK + DEVICES + SEE + " endDelay = 1;")   # a 1 s pause: the utterances here are short


def live_on(p):
    return p.js("setEndMode('send'); startLive(); await settle();")


# ---- the face rule --------------------------------------------------------------------------------------------------------

def test_with_no_face_in_the_picture_speech_is_kept_as_without_the_camera(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER + CAMERA_ON)
    p.js("utter(false, false); await settle();").check("[sent.length, lipDropped]").check(GAUGE)
    assert p.run() == [[1, 0], ["noface", "Not used", ""]]


def test_a_face_with_a_shut_mouth_drops_the_speech_and_the_gauge_counts_it(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER + CAMERA_ON)
    p.js("utter(true, false); await settle();").check("[sent.length, lipDropped]").check(GAUGE)
    p.js("T += 3000; see(true, 0.03); paintLip();").check(GAUGE)
    assert p.run() == [[0, 1], ["dropped", "Dropped", "1"], ["still", "Quiet", "1"]]


def test_a_face_with_a_moving_mouth_is_kept_and_the_bars_move(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER + CAMERA_ON)
    p.js("utter(true, true, 0, 12); await settle();").check("[sent.length, lipDropped]")
    p.js("see(true, 0.05); T += 66; see(true, 0.6); paintLip();")
    p.check("[$('camera').dataset.state, [...document.querySelectorAll('.gbar')].some((r) => +r.getAttribute('height') > 5)]")
    p.js("T += 600; see(true, 0.6); T += 66; see(true, 0.6); paintLip();")
    p.check("[$('camera').dataset.state, [...document.querySelectorAll('.gbar')].map((r) => r.getAttribute('height'))]")
    assert p.run() == [[1, 0], ["talking", True], ["still", ["5", "5", "5", "5", "5"]]]


def test_a_face_turned_far_away_counts_as_no_face(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER + CAMERA_ON)
    p.js("see(true, 0.03, 60);").check("[Math.round(lip.yaw), lipFace(T)]")
    p.js("see(true, 0.03, 20);").check("[Math.round(lip.yaw), lipFace(T)]")
    p.js("utter(true, false, 60); await settle();").check("[sent.length, lipDropped]")
    assert p.run() == [[60, False], [20, True], [1, 0]]


def test_with_the_camera_check_off_speech_is_kept(tmp_path):
    p = live_on(page(tmp_path)).js(UTTER)
    p.js("utter(null, false); await settle();").check("[sent.length, lipDropped, $('camera').dataset.state]")
    assert p.run() == [[1, 0, "off"]]


def test_a_shut_mouth_does_not_interrupt_an_answer_but_speech_with_no_face_does(tmp_path):
    held = "[!!held, audio.volume]"
    talk = "for (let i = 0; i < 4; i++) { see(FACE, 0.03); chunk(0.002); } for (let i = 0; i < 3; i++) { see(FACE, 0.03); chunk(0.3); }"
    for face, expected in (("true", [[False, 1], [True, 0.2]]), ("false", [[True, 0.2], [True, 0.2]])):
        p = live_on(page(tmp_path / face, ("One two three. Four five six.",), start=1, seconds=9.0)).js(UTTER + CAMERA_ON)
        p.js("document.body.dispatchEvent(new ShimEvent('keydown', {key: ' ', bubbles: true})); await settle();")
        p.js(talk.replace("FACE", face)).check(held)
        # the mouth starts to move while the speech goes on: now it is the user, and the answer is held
        p.js(f"see({face}, 0.05); chunk(0.3); see({face}, 0.6); chunk(0.3);").check(held)
        assert p.run() == expected, face


# ---- the switch -----------------------------------------------------------------------------------------------------------

FAKE_MARKER = ("let detections = 0; lipMarker = {detectForVideo: () => { detections++; return result(false); }, close() {}};"
               " $('lipvideo').readyState = 4; $('lipvideo').play = async () => {};")


def test_the_gauge_starts_off_and_never_starts_the_camera_by_itself_even_if_it_was_on_last_time(tmp_path):
    p = live_on(page(tmp_path, stored={"lipLast": True})).js(FAKE_MARKER)
    p.js("await advance(2000);").check("[$('camera').dataset.state, $('camera').getAttribute('aria-pressed'), [...navigator.mediaDevices.asked]]")
    p.check("$('camera').title")
    assert p.run() == [["off", "false", ["audio"]], "You used the camera check last time. Press to turn it on."]


def test_pressing_the_gauge_starts_the_camera_tracks_15_times_a_second_and_pressing_again_stops_the_stream(tmp_path):
    p = live_on(page(tmp_path)).js(FAKE_MARKER)
    p.js("$('camera').click(); await settle();")
    p.check("[$('camera').dataset.state, $('camera').getAttribute('aria-pressed'), [...navigator.mediaDevices.asked], localStorage.getItem('talk.lipLast')]")
    p.js("detections = 0; await advance(1000);").check("detections >= 14 && detections <= 16")
    p.js("$('camera').click(); await settle();").check("[$('camera').dataset.state, cams().map((x) => x.stopped), lip, localStorage.getItem('talk.lipLast')]")
    p.js("detections = 0; await advance(1000);").check("detections")
    assert p.run() == [["noface", "true", ["audio", "video"], "true"], True, ["off", [True], None, "false"], 0]


def test_muting_or_leaving_live_pauses_the_check_and_stops_the_camera_and_unmuting_starts_it_again(tmp_path):
    p = live_on(page(tmp_path)).js(FAKE_MARKER)
    p.js("$('camera').click(); await settle();")
    p.js("setMuted(true); await settle();").check("[$('camera').dataset.state, $('gcap').textContent, cams().map((x) => x.stopped)]")
    p.js("detections = 0; await advance(1000);").check("detections")
    p.js("setMuted(false); await settle();").check("[$('camera').dataset.state, cams().map((x) => x.stopped)]")
    p.js("setEndMode('manual'); await settle();").check("[$('camera').dataset.state, cams().map((x) => x.stopped)]")
    assert p.run() == [["paused", "Paused", [True]], 0, ["noface", [True, False]], ["paused", [True, True]]]


def test_pressing_the_gauge_before_live_listens_waits_paused_and_starts_with_the_microphone(tmp_path):
    p = page(tmp_path).js(FAKE_MARKER)
    p.js("$('camera').click(); await settle();").check("[$('camera').dataset.state, [...navigator.mediaDevices.asked]]")
    p.js("setEndMode('send'); startLive(); await settle(); await settle();").check("[$('camera').dataset.state, [...navigator.mediaDevices.asked]]")
    assert p.run() == [["paused", []], ["noface", ["audio", "video"]]]


def test_the_camera_window_opens_from_the_strip_shows_the_picture_while_on_and_closes_on_escape(tmp_path):
    p = live_on(page(tmp_path)).js(FAKE_MARKER)
    shown = "[$('camdlg').hidden, $('camopen').getAttribute('aria-expanded'), $('lipvideo').classList.contains('shown'), $('camoff').hidden]"
    p.check(shown)
    p.js("$('camopen').click(); await settle();").check(shown)
    p.js("$('camera').click(); await settle();").check(shown + ".concat($('camopen').dataset.state)")
    p.js("$('camdlg').dispatchEvent(new ShimEvent('keydown', {key: 'Escape', bubbles: true})); await settle();").check(shown)
    p.js("$('camopen').click(); $('camera').click(); await settle();").check(shown)
    p.js("$('camclose').click(); await settle();").check(shown)
    assert p.run() == [[True, "false", False, False], [False, "true", False, False], [False, "true", True, True, "noface"],
                       [True, "false", True, True], [False, "true", False, False], [True, "false", False, False]]


def test_the_gauge_speaks_greek_when_the_page_does(tmp_path):
    p = page(tmp_path, stored={"language": "el"})
    p.js("paintAll();").check("[$('gcap').textContent, $('camera').getAttribute('aria-label')]")
    assert p.run() == [["Κάμερα κλειστή", "Έλεγχος κάμερας: Κάμερα κλειστή"]]


# ---- listening only while the tab is in front --------------------------------------------------------------------------------

def test_the_microphone_mutes_while_the_tab_is_away_and_comes_back_unless_the_user_muted_it(tmp_path):
    p = live_on(page(tmp_path)).js("let front = true; document.hasFocus = () => front;")
    state = "[!!live, live && live.muted]"
    p.check(state)
    p.js("front = false; window.dispatchEvent(new ShimEvent('blur')); await settle();").check(state)
    p.js("front = true; window.dispatchEvent(new ShimEvent('focus')); await settle();").check(state)
    p.js("setMuted(true); front = false; window.dispatchEvent(new ShimEvent('blur')); await settle();"
         " front = true; window.dispatchEvent(new ShimEvent('focus')); await settle();").check(state)
    p.js("setMuted(false); $('focusonly').click(); front = false; window.dispatchEvent(new ShimEvent('blur')); await settle();")
    p.check(state + ".concat($('focusonly').getAttribute('aria-pressed'))")
    assert p.run() == [[True, False], [True, True], [True, False], [True, True], [True, False, "false"]]


def test_a_page_with_live_kept_on_does_not_open_the_microphone_when_it_loads(tmp_path):
    p = page(tmp_path, stored={"talkMode": "live"})
    p.check("[talkMode, !!live, [...navigator.mediaDevices.asked]]")
    assert p.run() == [["live", False, []]]
