"""The call page's share of making talk feel fast, run under node on the page's own files (call_page.py): an
acknowledgement the moment the user sends a turn, Claude's status line said once, an answer played while its audio is
still being made, the first sentence before the rest, and a recording sent in pieces while the user speaks. The server's
share is test_fast_server.py."""
from __future__ import annotations

from call_page import CallPage, needs_node, served

pytestmark = needs_node

NOW = 1_800_000_000
FREEZE = f"Date.now = () => {NOW * 1000};"
ACKS = {"en": ["ack/v/en-aaaaaaaaaa.mp3", "ack/v/en-bbbbbbbbbb.mp3", "ack/v/en-cccccccccc.mp3"],
        "el": ["ack/v/el-aaaaaaaaaa.mp3", "ack/v/el-bbbbbbbbbb.mp3"]}
SOUNDING = "[...cueKept.values(), cueAudio].filter(a => !a.paused).map(a => a.src.split('/').pop())"
SAY_OK = ("const f0 = globalThis.fetch; globalThis.fetch = async (p, o) => String(p) === '/api/say'"
          " ? {ok: true, status: 200, json: async () => ({entry: {id: 9}})} : f0(p, o);")


def with_acks(state, v="a1", **fields):
    return {**state, "v": v, "acks": ACKS, **fields}


def send(words="how does the import work?"):
    return f"$('text').value = {words!r}; await sendText();"


# ---- "Got it" on Send --------------------------------------------------------------------------------------------------


# ---- Claude's status line, said once --------------------------------------------------------------------------------------


def in_flight(base, v, *extra, state="picked"):
    you = {"id": 0, "who": "you", "text": "check jira", "at": NOW - 5, "typed": True}
    return {**base, "v": v, "now": NOW, "acks": ACKS, "entries": [you, *extra], "working": state == "picked", "stalled": False,
            "activity": [], "turn": {"entries": [{"id": 0, "state": state}], "earlier": 0, "collected_at": None, "alive_at": None}}


STATUS = {"id": 1, "who": "status", "text": "Checking Jira for the ticket", "at": NOW - 2, "speech": "ready", "audio": "audio/0001.mp3"}


def test_a_status_line_is_said_once_and_shown_where_claude_thinks(tmp_path):
    html, states = served(tmp_path, [])
    base = states[0]
    page = CallPage(html, [in_flight(base, "s0"), in_flight(base, "s1", {**STATUS, "speech": "pending", "audio": None}),
                           in_flight(base, "s2", STATUS), in_flight(base, "s3", STATUS, {**STATUS, "id": 2, "text": "x", "speech": "failed"})])
    page.js(FREEZE).js("await serve(0); await serve(1);").check("[cueAudio.paused, $('thinking').querySelector('.what').textContent]")
    page.js("await serve(2);").check("[cueAudio.paused, cueAudio.src.split('/').pop()]")
    page.js("cueAudio.pause(); await serve(3);").check("cueAudio.paused")
    pending, said, again = page.run()
    assert pending == [True, "Checking Jira for the ticket"]
    assert said == [False, "0001.mp3"] and again is True


def test_a_status_line_is_not_said_over_an_answer_after_its_answer_or_when_the_page_opened_with_it(tmp_path):
    html, states = served(tmp_path, ["The ticket is closed."])
    base, answer = states[0], states[1]["entries"][0]
    late = {**answer, "id": 2}
    page = CallPage(html, [in_flight(base, "o0", STATUS)])
    page.js("await serve(0);").check("cueAudio.paused")  # there when the page opened: old news
    assert page.run() == [True]

    playing = CallPage(html, [in_flight(base, "p0"), in_flight(base, "p1", {**STATUS, "id": 3})])
    playing.js("await serve(0); current = view.entries[0]; audio.src = 'x'; await audio.play(); await serve(1);").check("cueAudio.paused")
    assert playing.run() == [True]

    answered = CallPage(html, [in_flight(base, "q0"), in_flight(base, "q1", STATUS, late)])
    answered.js("await serve(0); await serve(1);").check("cueAudio.paused")
    assert answered.run() == [True]


# ---- an answer played while its audio is made ---------------------------------------------------------------------------


def streaming(entry, words):
    return {**entry, "speech": "streaming", "audio": entry["audio"].replace(".wav", ".mp3") + "?live=1", "words": entry["words"][:words]}


def test_a_streaming_answer_plays_at_once_and_its_words_grow(tmp_path):
    html, states = served(tmp_path, ["The import reads each row. Bad rows go to the rejects table."])
    whole = states[1]["entries"][0]
    s1 = {**states[1], "v": "st1", "entries": [streaming(whole, 3)]}
    s2 = {**states[1], "v": "st2", "entries": [streaming(whole, 8)]}
    s3 = {**states[1], "v": "st3", "entries": [{**whole, "audio": whole["audio"].replace(".wav", ".mp3")}]}
    page = CallPage(html, [states[0], s1, s2, s3])
    page.js("audio.duration = NaN; await serve(1);").check("[audio.paused, audio.src.split('/').pop(), $('player').hidden, $('time').textContent]")
    page.js("await serve(2);").check("[audio.src.split('/').pop(), document.querySelectorAll('#turns .w').length]")
    page.js("await serve(3);").check("audio.src.split('/').pop()")  # still playing: the stream plays on
    page.js("audio.pause(); audio.duration = 4; jump(1);").check("[audio.src.split('/').pop(), audio.paused]")
    started, grown, on, after = page.run()
    assert started == [False, "0000.mp3?live=1", False, ""]
    assert grown == ["0000.mp3?live=1", 8]
    assert on == "0000.mp3?live=1"
    assert after == ["0000.mp3", True]  # a jump once it is whole goes to the finished file


def test_a_tap_on_a_word_of_a_streaming_answer_waits_for_the_whole_file_unless_it_is_the_first(tmp_path):
    html, states = served(tmp_path, ["The import reads each row. Bad rows go to the rejects table."], )
    whole = states[1]["entries"][0]
    s1 = {**states[1], "v": "t1", "entries": [streaming(whole, 6)]}
    page = CallPage(html, [states[0], s1], autoplay=False)
    page.js("await serve(1); playFrom(view.entries[0], 1.5);").check("audio.paused")
    page.js("playFrom(view.entries[0], 0);").check("[audio.paused, audio.src.split('/').pop()]")
    assert page.run() == [True, [False, "0000.mp3?live=1"]]


# ---- the first sentence first ---------------------------------------------------------------------------------------------


def test_a_first_sentence_and_its_rest_in_one_poll_play_in_order(tmp_path):
    html, states = served(tmp_path, ["No, it loses none.", "Bad rows go to the rejects table."])
    lead = {**states[2]["entries"][0], "lead": True}
    rest = {**states[2]["entries"][1], "follows": lead["id"]}
    both = {**states[2], "v": "lr", "entries": [lead, rest]}
    page = CallPage(html, [states[0], both])
    page.js("await serve(1);").check("[current.id, audio.paused, queued && queued.id]")
    page.js("await end(); await advance(10);").check("[current.id, audio.paused]")
    first, then = page.run()
    assert first == [lead["id"], False, rest["id"]]
    assert then == [rest["id"], False]


def test_the_rest_that_comes_while_its_first_sentence_plays_waits_for_it(tmp_path):
    html, states = served(tmp_path, ["No, it loses none.", "Bad rows go to the rejects table."])
    lead = {**states[2]["entries"][0], "lead": True}
    rest = {**states[2]["entries"][1], "follows": lead["id"]}
    page = CallPage(html, [states[0], {**states[2], "v": "l1", "entries": [lead]}, {**states[2], "v": "l2", "entries": [lead, rest]}])
    page.js("await serve(1); await playTo(0.5); await serve(2);").check("[current.id, queued && queued.id]")
    page.js("await end(); await advance(10);").check("current.id")
    assert page.run() == [[lead["id"], rest["id"]], rest["id"]]


# ---- a recording sent in pieces while the user speaks -------------------------------------------------------------------------

MIC = ("navigator.mediaDevices = {enumerateDevices: async () => [], getUserMedia: async () => ({getTracks: () => [], getAudioTracks: () => []})};"
       " globalThis.AudioContext = class { constructor() { this.sampleRate = 48000; this.destination = {}; }"
       " createMediaStreamSource() { return {connect() {}, disconnect() {}}; }"
       " createScriptProcessor() { const n = {connect() {}, disconnect() {}}; globalThis.micNode = n; return n; } close() {} };"
       " globalThis.speak = () => micNode.onaudioprocess({inputBuffer: {getChannelData: () => new Float32Array(4800).fill(0.1)}});"
       " const posted = []; globalThis.pieceReply = {ok: true}; const f1 = globalThis.fetch;"
       " globalThis.fetch = async (p, o) => { const s = String(p);"
       "  if (s.startsWith('/api/listen/piece')) { posted.push([s, o.body ? o.body.byteLength : 0]); return {ok: true, status: 200, json: async () => pieceReply}; }"
       "  if (s.startsWith('/api/listen')) { posted.push([s, 0]); return {ok: true, status: 200, json: async () => ({text: 'heard words'})}; }"
       "  return f1(p, o); };")
PATHS = "posted.map(([p, n]) => [p.split('?')[0], Object.fromEntries([...new URLSearchParams(p.split('?')[1])].filter(([k]) => k !== 'rid')), n])"


def test_a_recording_goes_in_pieces_while_the_user_speaks_and_done_asks_for_the_words_heard(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states[:1]).js(MIC)
    page.js("await startRecording(); speak(); speak(); await advance(320); speak(); await advance(320);")
    page.js("await sendRecording();").check(PATHS).check("$('text').value")
    page.check("new Set(posted.map(([p]) => new URLSearchParams(p.split('?')[1]).get('rid'))).size")
    paths, text, rids = page.run()
    assert paths == [["/api/listen/piece", {"seq": "0", "lang": "en"}, 3200 * 2],
                     ["/api/listen/piece", {"seq": "1", "lang": "en"}, 1600 * 2],
                     ["/api/listen", {"draft": "1", "lang": "en", "pieces": "2"}, 0]]
    assert text == "heard words" and rids == 1  # every piece and Done name the same recording


def test_an_engine_that_takes_only_a_whole_recording_stops_the_pieces_and_done_sends_it_whole(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states[:1]).js(MIC).js("pieceReply = {stream: false};")
    page.js("await startRecording(); speak(); await advance(320); speak(); await advance(320); await sendRecording();").check(PATHS)
    assert page.run() == [[["/api/listen/piece", {"seq": "0", "lang": "en"}, 1600 * 2],
                           ["/api/listen", {"draft": "1", "lang": "en"}, 0]]]


def test_cancel_gives_the_recording_up_on_the_server(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states[:1]).js(MIC)
    page.js("await startRecording(); speak(); await advance(320); $('cancel').click(); await advance(50);").check(PATHS)
    assert page.run() == [[["/api/listen/piece", {"seq": "0", "lang": "en"}, 1600 * 2],
                           ["/api/listen/piece", {"cancel": "1"}, 0]]]


# ---- asking the server often while an answer is coming -----------------------------------------------------------------------


def test_the_page_polls_four_times_as_often_while_a_question_is_in_flight(tmp_path):
    html, states = served(tmp_path, [])
    base = states[0]
    page = CallPage(html, [base, in_flight(base, "h1")])
    page.js("await advance(1000); polls.n = 0; await advance(2000);").check("polls.n")
    page.js("served = STATES[1]; await advance(1000); polls.n = 0; await advance(2000);").check("polls.n")
    idle, hurried = page.run()
    assert idle <= 3 and hurried >= 9
