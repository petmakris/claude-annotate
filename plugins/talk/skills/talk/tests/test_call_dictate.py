"""A note made from the call page (call-dictate.js): the page with no call, the first press that makes it, the heard words in the
field, Copy, Refine and Send, the words kept with the note, and a past note read without a call. Run under node on the page's own
scripts (call_page.py)."""
import json
import re

from call_page import CallPage, needs_node, served

pytestmark = needs_node

MIC = ("navigator.mediaDevices = {enumerateDevices: async () => [], getUserMedia: async () => ({getTracks: () => [], getAudioTracks: () => []})};"
       " globalThis.AudioContext = class { constructor() { this.sampleRate = 48000; this.destination = {}; }"
       " createMediaStreamSource() { return {connect() {}, disconnect() {}}; }"
       " createScriptProcessor() { const n = {connect() {}, disconnect() {}}; globalThis.micNode = n; return n; } close() {} };"
       " globalThis.speak = () => micNode.onaudioprocess({inputBuffer: {getChannelData: () => new Float32Array(4800).fill(0.1)}});")
# the server: /api/start makes call c1, /api/listen/piece says what has been heard so far, /api/listen what the whole recording said
SERVER = ("globalThis.partial = 'buy oat'; const starts = []; const f0 = globalThis.fetch;"
          " globalThis.fetch = async (p, o = {}) => { const s = String(p);"
          "  if (s === '/api/start') { starts.push({headers: o.headers, body: JSON.parse(o.body)});"
          "   return respond({call: 'c1', token: 'tok-c1', path: '/c/c1', topic: 'New session', voice: 'v1', floor_n: 7}); }"
          "  if (s.startsWith('/api/listen/piece')) return respond({ok: true, partial: partial});"
          "  if (s.startsWith('/api/listen')) return respond({text: 'buy oat milk'});"
          "  return f0(p, o); };")
CLIP = "const copied = []; navigator.clipboard = {writeText: async (t) => { copied.push(t); }};"


def with_cfg(html: str, **changes) -> str:
    """The page's HTML with these settings changed: the page with no call, a dictated note, a past note."""
    old = re.search(r"window\.CFG = (.*?);</script>", html).group(1)
    cfg = json.loads(old.replace("<\\/", "</"))
    cfg.update(changes)
    return html.replace(old, json.dumps(cfg).replace("</", "<\\/"), 1)


def idle_page(tmp_path, **kw):
    html, states = served(tmp_path, [])
    html = with_cfg(html, idle=True, kind="dictated", token="", call="", topic="New session")
    return CallPage(html, states[:1], **kw).js(SERVER)


def paths(page):
    return page.check("sentTo.map(s => s[0].split('?')[0])")


def test_the_page_with_no_call_asks_the_server_for_nothing(tmp_path):
    page = idle_page(tmp_path).js("await advance(5000);")
    page.check("[polls.n, sentTo.map(s => s[0]), starts.length, claims.length]")   # only the machines it runs on are asked, once
    page.check("[$('app').hasAttribute('data-idle'), $('app').hasAttribute('data-dictate'), $('acts').hidden, $('topic').textContent, $('talk').hidden, $('converse').hidden]")
    assert page.run() == [[0, ["/api/machines"], 0, 0], [True, True, True, "New session", True, False]]


def test_the_call_a_press_makes_starts_with_the_floor_it_was_given_so_its_first_poll_stops_nothing(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("$('text').value = 'x'; await startRecording(); speak(); await advance(1500);")
    page.check("[floorN, !!recorder]")
    assert page.run() == [[7, True]]


def test_the_first_typed_send_makes_the_call_and_then_sends_with_its_token(tmp_path):
    page = idle_page(tmp_path)
    page.js("$('text').value = 'plan the garden'; $('text').dispatchEvent(new ShimEvent('input')); $('actsend').click(); await advance(2000);")
    page.check("starts.map(s => [s.headers['X-Talk-Page'], s.body.language])")
    page.check("[CFG.call, CFG.token, $('app').hasAttribute('data-idle'), polls.n > 0]")
    page.check("sentTo.filter(s => s[0] === '/api/say').map(s => s[1].text)")
    page.check("$('topic').textContent")
    out = page.run()
    assert out == [[["1", "en"]], ["c1", "tok-c1", False, True], ["plan the garden"], "Test topic"]   # the name the call's server gives


def test_the_first_press_of_the_microphone_makes_the_call_and_the_heard_words_land_in_the_field(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("$('text').value = 'Earlier:'; await startRecording(); speak(); speak(); await advance(700);")
    page.check("[starts.length, CFG.token, $('text').value, $('text').readOnly, $('text').hidden, $('wave').hidden, $('acts').hidden]")
    page.js("partial = 'buy oat milk and'; speak(); await advance(400);").check("$('text').value")
    page.js("await sendRecording();")
    page.check("[$('text').value, $('text').readOnly, $('acts').hidden, $('sendtext').hidden, starts.length]")
    live, more, done = page.run()
    assert live == [1, "tok-c1", "Earlier: buy oat", True, False, False, True]
    assert more == "Earlier: buy oat milk and"
    assert done == ["Earlier: buy oat milk", False, False, True, 1]  # the words heard replace the live ones, never add to them


def test_a_recording_given_up_leaves_the_field_as_it_was_and_makes_no_words(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("$('text').value = 'Earlier:'; await startRecording(); speak(); await advance(700);").check("$('text').value")
    page.js("$('cancel').click(); await advance(100);").check("[$('text').value, $('text').readOnly]")
    assert page.run() == ["Earlier: buy oat", ["Earlier:", False]]


def test_a_press_that_cannot_make_the_call_stops_the_recording_and_says_why_with_a_button_that_tries_again(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("const f2 = globalThis.fetch; let made = 0; globalThis.fetch = async (p, o = {}) => String(p) === '/api/start' && !made++"
            " ? {ok: false, status: 503, json: async () => ({error: 'the speech engine could not start (offline), then try again.'})} : f2(p, o);")
    page.js("await startRecording(); await advance(300);")
    line = "[$('note').hidden ? '' : $('notetext').textContent, $('notefix').hidden ? '' : $('notefix').textContent]"
    page.check("[recorder, CFG.token, $('toast').hidden, $('app').hasAttribute('data-idle')]")
    page.check(line)
    page.js("$('notefix').click(); await advance(300);").check("[!!recorder, CFG.token, starts.length]")
    gone, said, again = page.run()
    assert gone == [None, "", True, True]   # no bare toast: the line above the field says it
    assert said == ["The session could not be made: the speech engine could not start (offline), then try again.", "Try again"]
    assert again == [True, "tok-c1", 1]  # the same press, made again by the button (the first start never reached the server's count)


def test_the_stopped_line_is_gone_once_the_words_are_sent_or_refined(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    line = "[$('note').hidden ? '' : $('notetext').textContent, $('thinking').hidden]"
    page.js("await startRecording(); speak(); await advance(400); await sendRecording(); await advance(200);").check(line)
    page.js("$('actsend').click(); await advance(300);").check(line + " .concat([sentTo.filter(s => s[0] === '/api/say').length])")
    page.js("await startRecording(); speak(); await advance(400); await sendRecording(); await advance(200);").check(line)
    page.js("$('actrefine').click(); await advance(300);").check(line)
    stopped, sent, again, refined = page.run()
    assert stopped[0] == "Stopped \u00b7 check the words, then Send"
    assert sent[0] == "" and sent[2] == 1   # the turn went: the line about the words before it is no longer true
    assert again[0] == "Stopped \u00b7 check the words, then Send"
    assert refined[0] == ""


def test_nothing_was_heard_has_a_try_again_button_that_starts_the_recording_again(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("const f3 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/listen?') ? respond({text: ''}) : f3(p, o);")
    page.js("partial = '';   // the engine heard no words while it was said either")
    page.js("await startRecording(); speak(); await advance(300); await sendRecording(); await advance(200);")
    page.check("[$('note').hidden, $('notetext').textContent.slice(0, 17), $('notefix').hidden, $('notefix').textContent, !!recorder]")
    page.js("$('notefix').click(); await advance(300);").check("[!!recorder, $('notefix').hidden, $('notetext').textContent]")
    quiet, again = page.run()
    assert quiet == [False, "Nothing was heard", False, "Try again", False]
    assert again[0] is True and again[1] is True   # the press is made again, never by the page itself


def test_the_actions_show_only_while_the_field_holds_words_and_nothing_records(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(with_cfg(html, kind="dictated"), states[:1]).js(MIC)
    page.check("[$('acts').hidden, [...document.querySelectorAll('#acts .act')].map(b => b.textContent), $('actcopy').hidden]")
    page.js("$('text').value = 'a note'; $('text').dispatchEvent(new ShimEvent('input'));").check("[$('acts').hidden, $('sendtext').hidden, $('actcopy').hidden]")
    page.js("await startRecording(); await advance(100);").check("$('acts').hidden")
    page.js("$('cancel').click(); await advance(100);").check("$('acts').hidden")
    page.js("$('text').value = ''; $('text').dispatchEvent(new ShimEvent('input'));").check("$('acts').hidden")
    assert page.run() == [[True, ["Refine", "Send"], True], [False, True, False], True, False, True]   # Copy is a row of the tools behind +


def test_copy_puts_the_words_on_the_clipboard_says_so_and_keeps_them_with_the_note(tmp_path):
    page = idle_page(tmp_path).js(CLIP + "const heard = []; document.addEventListener('talk:copy', (e) => heard.push(e.detail.text));")
    page.js("$('text').value = 'oat milk'; $('text').dispatchEvent(new ShimEvent('input')); $('actcopy').click(); await advance(2000);")
    page.check("[copied, $('note').textContent, heard, starts.length, CFG.token]")
    page.check("sentTo.filter(s => s[0] === '/api/field').map(s => s[1])")
    page.check("sentTo.filter(s => s[0] === '/api/say').length")
    copied, saved, say = page.run()
    assert copied == [["oat milk"], "Copied.", ["oat milk"], 1, "tok-c1"]
    assert saved == [{"text": "oat milk"}] and say == 0  # Copy sends nothing to Claude


def test_refine_raises_its_event_and_sends_the_words_as_a_refine_turn_when_nothing_else_answers_it(tmp_path):
    page = idle_page(tmp_path)
    page.js("$('text').value = 'vague idea'; $('text').dispatchEvent(new ShimEvent('input'));")
    page.js("const got = []; document.addEventListener('talk:refine', (e) => { got.push(e.detail.text); if (globalThis.takeOver) e.detail.handled = true; });")
    page.js("globalThis.takeOver = true; $('actrefine').click(); await advance(1500);").check("[[...got], sentTo.filter(s => s[0] === '/api/say').length, $('text').value]")
    page.js("globalThis.takeOver = false; $('actrefine').click(); await advance(1500);")
    page.check("[[...got], sentTo.filter(s => s[0] === '/api/say').map(s => s[1]), $('text').value, $('acts').hidden]")
    first, second = page.run()
    assert first == [["vague idea"], 0, "vague idea"]  # a listener that answers it keeps the words in the field and sends nothing
    assert second == [["vague idea", "vague idea"], [{"text": "vague idea", "refine": True}], "", True]


def test_send_raises_its_event_first_and_a_listener_can_take_the_turn_over(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(with_cfg(html, kind="dictated"), states[:1])
    page.js("$('text').value = 'ask this'; $('text').dispatchEvent(new ShimEvent('input'));")
    page.js("document.addEventListener('talk:send', (e) => { globalThis.sawSend = e.detail.text; if (globalThis.takeOver) e.preventDefault(); });")
    page.js("globalThis.takeOver = true; $('actsend').click(); await advance(300);").check("[sawSend, sentTo.filter(s => s[0] === '/api/say').length, $('text').value]")
    page.js("globalThis.takeOver = false; $('actsend').click(); await advance(300);").check("[sentTo.filter(s => s[0] === '/api/say').length, $('text').value]")
    assert page.run() == [["ask this", 0, "ask this"], [1, ""]]


def test_the_words_in_the_field_are_kept_with_the_note_a_moment_after_the_last_change(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(with_cfg(html, kind="dictated"), states[:1])
    page.js("for (const w of ['a', 'ab', 'abc']) { $('text').value = w; $('text').dispatchEvent(new ShimEvent('input')); await advance(100); }")
    page.check("sentTo.filter(s => s[0] === '/api/field').length")
    page.js("await advance(900);").check("sentTo.filter(s => s[0] === '/api/field').map(s => s[1])")
    page.js("$('text').value = ''; $('text').dispatchEvent(new ShimEvent('input')); await advance(900);").check("sentTo.filter(s => s[0] === '/api/field').map(s => s[1].text)")
    assert page.run() == [0, [{"text": "abc"}], ["abc", ""]]


def test_a_reloaded_page_gets_back_the_words_left_in_the_field_once(tmp_path):
    html, states = served(tmp_path, [])
    states[0]["field"] = "words I never sent"
    page = CallPage(with_cfg(html, kind="dictated"), states[:1]).js("await advance(1000);")
    page.check("$('text').value").js("$('text').value = ''; $('text').dispatchEvent(new ShimEvent('input')); await serve(0); await advance(1500);").check("$('text').value")
    assert page.run() == ["words I never sent", ""]  # only the first view restores it: a field the user emptied stays empty


def test_a_dictated_note_is_one_recording_ended_by_done_whatever_the_settings_of_a_talked_call_are(tmp_path):
    html, states = served(tmp_path, [])
    talked = CallPage(html, states[:1], stored={"endMode": "send"}).check("[endMode, talkMode]")
    dictated = CallPage(with_cfg(html, kind="dictated"), states[:1], stored={"endMode": "send"}).check("[endMode, talkMode, store.get('endMode', null)]")
    assert talked.run() == [["send", "live"]]
    assert dictated.run() == [["manual", "manual", "send"]]  # the saved choice of a talked call is not touched


def test_a_past_note_is_read_once_drawn_by_the_conversation_and_has_no_call_to_poll(tmp_path):
    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "Walk me through it", "state": "ended", "ended": "ended from the page",
            "session": "sess-9", "attach": "claude --resume sess-9", "has_prompt": False}
    entries = [{"id": 0, "who": "you", "text": "Walk me through it", "at": 1.0},
               {"id": 1, "who": "claude", "text": "First this. Then that.", "at": 2.0, "speech": "ready", "audio": "audio/0001.wav", "words": []}]
    body = {"note": note, "entries": entries, "field": "", "prompt": "", "text": "You: Walk me through it\n\nClaude: First this. Then that."}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="Walk me through it")
    page = CallPage(html, states[:1], before=CLIP.replace("const copied", "globalThis.copied") + "const fr = globalThis.fetch;"
                    " globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? (sentTo.push([String(p), null]), respond(" + json.dumps(body) + ")) : fr(p, o);")
    page.js("await advance(1500);")
    page.check("[polls.n, sentTo.map(s => s[0])]")
    page.check("[document.querySelectorAll('#turns .q').length, document.querySelector('#turns .a').textContent, $('note').textContent, $('pill').hidden, $('converse').hidden, $('app').hasAttribute('data-readonly')]")
    page.check("['notecopytext', 'notecopyprompt', 'notecopyattach'].map(id => [$(id).disabled, $(id).title])")
    page.js("$('notecopyattach').click(); await advance(100); $('notecopytext').click(); await advance(100);").check("copied")
    polled, shown, buttons, copied = page.run()
    assert polled == [0, ["/api/machines", "/api/notes/n1"]]   # the note is read once; the machines are asked once, for the tag
    assert shown == [1, "First this. Then that.", "A past session. Read only.", True, True, True]
    assert buttons == [[False, ""], [True, "This note has no prompt."], [False, ""]]
    assert copied == ["claude --resume sess-9", "You: Walk me through it\n\nClaude: First this. Then that."]


def test_a_past_note_that_cannot_be_read_says_so(tmp_path):
    html, states = served(tmp_path, [])
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note={"id": "gone"}, topic="x")
    page = CallPage(html, states[:1], before="const fr = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? {ok: false, status: 404, json: async () => ({error: 'no such note'})} : fr(p, o);")
    page.js("await advance(1500);").check("$('notetext').textContent")
    assert page.run() == ["The session could not be read: no such note"]
