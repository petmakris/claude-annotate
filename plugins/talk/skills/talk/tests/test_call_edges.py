"""The call page at its edges: a language changed mid-call, words typed while a send is on its way, a request that fails half way, a
microphone asked for and no longer wanted, a hidden tab, a second page, a server that goes and comes back, a past note that cannot be
read, and the Notes list redrawn under the keyboard. Run under node on the pages' own scripts (call_page.py)."""
import json
import re
import subprocess

from call_page import SHIM, STATIC, CallPage, needs_node, served
from test_call_dictate import MIC, idle_page, with_cfg
from test_call_handsfree import LOCK, switch_page

pytestmark = needs_node

NOW = 1_800_000_000
TURNS = "$('turns').querySelectorAll('.turn').map(x => x.dataset.id || x.id)"
NOTE = "$('note').hidden ? '' : $('notetext').textContent"


def you(i, text="a question", **kw):
    return {"id": i, "who": "you", "text": text, "at": NOW + i, "typed": True, **kw}


def said(i, text="An answer.", **kw):
    return {"id": i, "who": "claude", "text": text, "at": NOW + i, "speech": "ready", "audio": f"audio/{i}.mp3", "words": [], "cues": [], **kw}


def view(base, v, entries, flight=(), **kw):
    return {**base, "v": v, "now": NOW, "entries": entries, "working": any(s == "picked" for _, s in flight), "stalled": False,
            "turn": {"entries": [{"id": i, "state": s} for i, s in flight], "earlier": 0}, **kw}


def page_of(tmp_path, make, **kw):
    """A page whose polls bring `make(base)`'s views after the empty first one."""
    html, states = served(tmp_path, [])
    return CallPage(html, states[:1] + make(states[0]), **kw)


# fetch answers these paths as the test says: a map from the path's start to a function of (body)
def answers(js):
    return ("{ const f9 = globalThis.fetch, R = " + js + ";"
            " globalThis.fetch = async (p, o = {}) => { const k = Object.keys(R).find(k => String(p).startsWith(k));"
            " if (!k) return f9(p, o); sentTo.push([String(p), typeof o.body === 'string' ? JSON.parse(o.body) : null]);"
            " return R[k](typeof o.body === 'string' ? JSON.parse(o.body) : null, o); }; }")


# ---- the conversation --------------------------------------------------------------------------------------------------
def test_a_change_of_language_draws_the_conversation_again_once(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0), said(1), you(2), said(3)])])
    page.js("await serve(1);").check(TURNS)
    page.js("language = 'el'; paintAll();").check(TURNS).js("language = 'en'; paintAll();").check(TURNS)
    assert page.run() == [["1", "3", "openqs"]] * 3


def test_show_all_opens_the_question_in_place_and_keeps_the_focus(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0, "long words " * 60), said(1)])])
    page.js("await serve(1); $('turns').querySelector('.more').click();")
    page.check(TURNS).check("[$('turns').querySelector('.qt').className, document.activeElement.className, document.activeElement.textContent]")
    assert page.run() == [["1", "openqs"], ["qt", "more", "Show less"]]


# ---- sending -------------------------------------------------------------------------------------------------------------
def test_words_typed_while_a_send_is_on_its_way_stay_in_the_field(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states).js(answers("{'/api/say': async () => { await new Promise(r => setTimeout(r, 500)); return respond({entry: {id: 9}}); }}"))
    page.js("$('text').value = 'first thing'; sendText(); await advance(100); $('text').value = 'first thing and then more'; await advance(1000);")
    page.check("$('text').value")
    page.js("sendText(); await advance(1000);").check("[$('text').value, sentTo.filter(s => s[0] === '/api/say').map(s => s[1].text)]")
    assert page.run() == ["and then more", ["", ["first thing", "and then more"]]]


def test_cancel_takes_back_the_questions_in_flight_at_the_press(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0)], [(0, "sent")]), view(b, "b", [you(0), you(1, "and this")], [(0, "sent"), (1, "sent")])])
    page.js(answers("{'/api/cancel': (b) => respond({cancelled: true, how: 'withdrawn', entries: [b.entry]})}"))
    page.js("await serve(1); await serve(2); $('thinking').querySelector('button').click(); await advance(50);")
    page.check("[sentTo.filter(s => s[0] === '/api/cancel').map(s => s[1].entry), $('text').value]")
    assert page.run() == [[[0, 1], "a question\nand this"]]


def test_a_cancel_cut_short_puts_back_the_words_it_did_take(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0), you(1, "and this")], [(0, "sent"), (1, "sent")])])
    page.js(answers("{'/api/cancel': (b) => { if (b.entry === 1) throw new TypeError('offline'); return respond({cancelled: true, how: 'withdrawn', entries: [0]}); }}"))
    page.js("await serve(1); $('thinking').querySelector('button').click(); await advance(50);").check("[$('text').value, $('toasttext').textContent]")
    assert page.run() == [["a question", "Could not take it back: the call server did not answer."]]


def test_the_line_about_a_cancel_outlives_the_next_poll(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0)], [(0, "sent")]), view(b, "b", [you(0, withdrawn=True)])])
    page.js(answers("{'/api/cancel': () => respond({cancelled: true, how: 'withdrawn', entries: [0]})}"))
    page.js("await serve(1); $('thinking').querySelector('button').click(); await serve(2);").check(NOTE)
    assert page.run() == ["Taken back. Your words are back in the box."]


def test_play_on_a_replaced_answer_plays_it_after_a_reload_too(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0), said(1, superseded=True, speech="skipped", audio=None)]),
                                        view(b, "b", [you(0), said(1, superseded=True)])], start=1)
    page.js("await advance(900); playAnyway(view.entries[1]); await serve(2);").check("[audio.paused, current && current.id]")
    assert page.run() == [[False, 1]]


# ---- the call a first press makes ------------------------------------------------------------------------------------------
NO_START = "const f2 = globalThis.fetch; let made = 0; globalThis.fetch = async (p, o = {}) => String(p) === '/api/start' && !made++ ? (await new Promise(r => setTimeout(r, 300)), {ok: false, status: 503, json: async () => ({error: 'no engine'})}) : f2(p, o);"


def test_the_trouble_of_a_call_that_could_not_be_made_goes_when_it_is_made(tmp_path):
    page = idle_page(tmp_path).js(NO_START)
    page.js("$('text').value = 'hello'; sendText(); await advance(500);").check(NOTE)
    page.js("sendText(); await advance(1000);").check("[CFG.token, " + NOTE + "]")
    assert page.run() == ["The session could not be made: no engine", ["tok-c1", ""]]


def test_a_start_that_fails_after_cancel_leaves_the_page_alone(tmp_path):
    page = idle_page(tmp_path).js(MIC + NO_START)
    page.js("await startRecording(); $('cancel').click(); await advance(1000);").check("[recorder, $('text').value]")
    assert page.run() == [[None, ""]]   # and no error thrown on the way


def test_words_sent_from_a_new_note_are_not_waiting_in_the_next_one(tmp_path):
    page = idle_page(tmp_path)
    page.js("$('text').value = 'plan the garden'; fitText(); sendText(); await advance(2000);")
    page.check("Object.entries(sessionStorage.dump()).filter(([k]) => k.startsWith('talk.draft'))")
    assert page.run() == [[]]


# ---- a past note ---------------------------------------------------------------------------------------------------------
def past_note(tmp_path, reply, **kw):
    html, states = served(tmp_path, [])
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note={"id": "n1"}, topic="x")
    return CallPage(html, states[:1], before="const fr = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? (" + reply + ") : fr(p, o);", **kw)


def test_a_past_note_that_is_not_read_shows_no_field_and_tries_again(tmp_path):
    page = past_note(tmp_path, "(globalThis.tries = (globalThis.tries || 0) + 1) && {ok: false, status: 503, json: async () => ({})}")
    page.js("await advance(60000);").check("[$('pill').hidden, $('text').hidden, $('notefix').hidden, tries]").js("$('notefix').click(); await advance(100);").check("tries")
    assert page.run() == [[True, True, False, 1], 2]


def test_a_past_note_keeps_its_hands_off_the_draft_of_a_new_one(tmp_path):
    page = past_note(tmp_path, "{ok: false, status: 404, json: async () => ({})}", session={"talk.draft.": "half a thought"})
    page.js("await advance(1500);").check("[sessionStorage.dump()['talk.draft.'], $('text').value]")
    assert page.run() == [["half a thought", ""]]


# ---- cards and buttons pressed twice -----------------------------------------------------------------------------------------
def test_a_question_card_pressed_twice_sends_one_turn(tmp_path):
    ask = {"question": "Which?", "choices": ["One", "Two"]}
    page = page_of(tmp_path, lambda b: [view(b, "a", [you(0), said(1, ask=ask)])])
    page.js("await serve(1);").js("$('askcard').querySelector('button').click(); await settle();"
            " const again = $('askcard').querySelector('button'); if (again) again.click(); await advance(300);")
    page.check("sentTo.filter(s => s[0] === '/api/say').length")
    assert page.run() == [1]


def test_start_work_pressed_twice_starts_one_note(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states).js(answers("{'/api/start-work': async () => { await new Promise(r => setTimeout(r, 200)); return respond({path: '/c/x', folder: 'f'}); }}"))
    page.js("location.assign = () => {}; startWork(); startWork(); await advance(500); startWork(); await advance(500);")
    page.check("sentTo.filter(s => s[0] === '/api/start-work').length")
    assert page.run() == [1]


def test_an_end_that_fails_says_so(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states).js(answers("{'/api/stop': () => { throw new TypeError('offline'); }}"))
    page.js("$('end').click(); await advance(100);").check("$('toasttext').textContent")
    assert page.run() == ["The call did not end: offline"]


# ---- dictating ---------------------------------------------------------------------------------------------------------------
def test_the_field_waits_for_the_words_of_a_recording_that_is_being_heard(tmp_path):
    page = idle_page(tmp_path).js(MIC)
    page.js("const f3 = globalThis.fetch; globalThis.fetch = async (p, o) => { if (String(p).startsWith('/api/listen?')) await new Promise(r => setTimeout(r, 2000)); return f3(p, o); };")
    page.js("await startRecording(); speak(); await advance(700); sendRecording(); await advance(300);")
    page.check("[$('text').value, $('text').readOnly, $('acts').hidden, $('sendtext').hidden]").js("sendText(); await advance(100);")
    page.check("sentTo.filter(s => s[0] === '/api/say').length").js("await advance(3000);").check("[$('text').value, $('text').readOnly, $('acts').hidden]")
    assert page.run() == [["buy oat", True, True, True], 0, ["buy oat milk", False, False]]


def test_a_recording_ends_before_the_server_would_refuse_it(tmp_path):
    import talk
    html, states = served(tmp_path, [])
    page = CallPage(html, states, stored={"endMode": "manual"}).js(MIC + answers("{'/api/listen': () => respond({text: 'all of it'})}"))
    page.js("await startRecording(); for (let i = 0; i < 4199 && recorder; i++) speak();").check("!!recorder")
    page.js("speak(); await advance(500);").check("[!!recorder, $('text').value]").check("LIVE.hardMs")
    before, after, cap = page.run()
    assert before is True and after == [False, "all of it"]
    assert cap / 1000 * 32000 < talk.MAX_RECORDING_BYTES


def test_hands_free_on_a_new_note_leaves_what_is_typed_in_the_field(tmp_path):
    page = switch_page(tmp_path)
    page.js("$('text').value = 'typed words'; fitText(); $('handsfree').click(); await advance(300); speechStarts(); live.chunks.push(new Float32Array(48000)); await advance(700);")
    page.check("[$('text').value, $('heardnow').firstElementChild.textContent]")
    assert page.run() == [["typed words", "buy oat"]]


def test_another_call_taking_the_voice_keeps_the_words_being_dictated(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states, stored={"endMode": "manual"}).js(MIC + answers("{'/api/listen': () => respond({text: 'half a letter'})}"))
    page.js("await startRecording(); speak(); yieldFloor('other'); await advance(500);").check("[!!recorder, $('text').value]")
    assert page.run() == [[False, "half a letter"]]


def test_hold_space_ends_when_the_window_loses_the_keys(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states, stored={"endMode": "manual", "talkHow": "space"}).js(MIC + answers("{'/api/listen': () => respond({text: 'held words'})}"))
    page.js("key(' '); await advance(100); speak();").check("!!recorder").js("window.dispatchEvent(new ShimEvent('blur')); await advance(500);").check("[!!recorder, $('text').value]")
    assert page.run() == [True, [False, "held words"]]


# ---- the open microphone -----------------------------------------------------------------------------------------------------
def live_page(tmp_path, cover=False):
    html, states = served(tmp_path, [])
    return CallPage(html, states, stored={"endMode": "send", **({"hfCover": True} if cover else {})}).js(MIC + LOCK + answers("{'/api/listen/piece': () => respond({ok: true, partial: 'so far'})}"))


def test_what_was_being_said_leaves_the_screen_when_the_microphone_is_muted_parked_or_closed(tmp_path):
    for end in ("setMuted(true)", "parkLive('screen')", "stopLive()"):
        page = live_page(tmp_path)
        page.js("await startLive(); speechStarts(); live.chunks.push(new Float32Array(48000)); await advance(700);").check("$('heardnow').hidden")
        page.js("globalThis.before = sentTo.length; " + end + "; await advance(2000);").check("$('heardnow').hidden")
        page.check("sentTo.slice(before).filter(s => /cancel=1/.test(s[0])).length")
        assert page.run() == [False, True, 1], end


def test_audio_the_phone_stopped_is_said_and_starts_again_when_the_page_comes_back(tmp_path):
    page = live_page(tmp_path)
    page.js("await startLive(); live.ctx.resume = async () => { live.ctx.state = 'running'; }; live.ctx.state = 'interrupted'; live.ctx.onstatechange && live.ctx.onstatechange(); await settle();")
    page.check("[live.suspended, listening(), $('note').classList.contains('warn')]")
    page.js("document.visibilityState = 'visible'; document.dispatchEvent(new ShimEvent('visibilitychange')); await advance(100);").check("[live.suspended, listening()]")
    assert page.run() == [[True, False, True], [False, True]]


def test_hands_free_switched_off_while_the_microphone_is_asked_for_leaves_it_closed(tmp_path):
    page = live_page(tmp_path)
    page.js("const gum = navigator.mediaDevices.getUserMedia; navigator.mediaDevices.getUserMedia = async () => { await new Promise(r => setTimeout(r, 1000)); return gum(); };")
    page.js("$('handsfree').click(); await advance(200); $('handsfree').click(); await advance(2000);").check("[!!hf, !!live]")
    assert page.run() == [[False, False]]


def test_the_screen_lock_is_held_once_and_a_lock_taken_back_is_said(tmp_path):
    page = live_page(tmp_path, cover=True)
    page.js("$('handsfree').click(); await advance(300);").js("hf.lock.release(); await advance(50);")
    page.check("$('hfawake').classList.contains('warn')")
    page.js("hfLockOn(); hfLockOn(); await advance(100); hfEnd(); await advance(100);").check("locks.map(l => l.released)")
    warned, released = page.run()
    assert warned is True and all(released)


def test_hold_to_leave_is_not_left_filled(tmp_path):
    page = live_page(tmp_path)
    page.js("$('handsfree').click(); await advance(300); $('hfleave').dispatchEvent(new ShimEvent('pointerdown')); await advance(1000);")
    page.check("[!!hf, $('hfleave').classList.contains('holding')]")
    assert page.run() == [[False, False]]


# ---- the voice ------------------------------------------------------------------------------------------------------------------
HIDE, SHOW = [f"document.visibilityState = '{v}'; document.dispatchEvent(new ShimEvent('visibilitychange')); await settle();" for v in ("hidden", "visible")]


def lead_views(b):
    lead, rest = said(1, "The verdict.", lead=True), said(2, "The rest.", follows=1)
    return [view(b, "a", [you(0)]), view(b, "b", [you(0), lead]), view(b, "c", [you(0), lead, rest])]


def test_an_answer_that_came_while_the_tab_was_hidden_starts_with_its_first_sentence(tmp_path):
    for polls in ("await serve(2); await serve(3);", "await serve(3);"):
        page = page_of(tmp_path, lead_views)
        page.js("await serve(1);" + HIDE + polls + SHOW).check("[current.id, audio.paused]").js("await end(); await advance(50);").check("[current.id, audio.paused]")
        assert page.run() == [[1, False], [2, False]], polls


def test_an_answer_that_came_while_the_user_spoke_starts_with_its_first_sentence(tmp_path):
    for polls in ("await serve(2); await serve(3);", "await serve(3);"):
        page = page_of(tmp_path, lead_views).js(MIC)
        page.js("await serve(1); endMode = 'send'; talkMode = 'live'; await startLive(); live.speech = true;" + polls + "live.speech = false; globalThis.settle(); await advance(50);")
        page.check("current.id").js("await end(); await advance(50);").check("current.id")
        # (globalThis.settle: the page's own, the test's module holds the shim's)
        assert page.run() == [1, 2], polls


def test_a_hidden_answer_is_not_played_over_another_page_and_waits_for_a_user_who_talks(tmp_path):
    html, states = served(tmp_path, ["One answer."])
    page = CallPage(html, states).js(HIDE + "await serve(1); claimOk = true; holder = 'tv';" + SHOW).check("[audio.paused, elsewhere]")
    assert page.run() == [[True, True]]
    page = CallPage(html, states).js(MIC + "endMode = 'send'; talkMode = 'live'; await startLive();" + HIDE + "await serve(1); live.speech = true;" + SHOW)
    page.check("[audio.paused, deferred && deferred.id]")
    assert page.run() == [[True, 0]]


def test_the_headset_play_takes_the_voice(tmp_path):
    html, states = served(tmp_path, ["One answer."])
    page = CallPage(html, states, autoplay=False).js("await serve(1); claims.length = 0; navigator.mediaSession.handlers.play(); await advance(300);")
    page.check("[audio.paused, claims.filter(c => c.take).length]")
    assert page.run() == [[False, 1]]


def test_a_claim_that_never_reached_the_server_is_made_again(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", [], player="tv"), view(b, "c", [you(0)], player="tv")])
    page.js(answers("{'/api/player': () => { if (globalThis.down) throw new TypeError('offline'); return respond({player: 'tv'}); }}"))
    page.js("globalThis.down = true; claimPlayer(true); await advance(300); down = false; await serve(1); await serve(2);").check("[claimOk, playingElsewhere()]")
    assert page.run() == [[True, True]]


# ---- the connection ----------------------------------------------------------------------------------------------------------------
def test_a_poll_that_hangs_is_given_up_on_and_asked_again(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states).js("const f4 = globalThis.fetch; let hang = true; globalThis.fetch = (p, o = {}) => hang && String(p).startsWith('/api/state')"
        " ? new Promise((ok, no) => o.signal && o.signal.addEventListener('abort', () => no(new Error('aborted')))) : f4(p, o);")
    page.js("await advance(35000);").check("$('toasttext').textContent").js("hang = false; polls.n = 0; await advance(21000);").check("polls.n > 0")
    said_, back = page.run()
    assert said_ and back is True


def test_a_refused_poll_is_undone_by_the_next_good_one(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states).js("const f4 = globalThis.fetch; let no = true; globalThis.fetch = async (p, o) => no && String(p).startsWith('/api/state')"
        " ? {ok: false, status: 403, json: async () => ({error: 'this login may not use talk here'})} : f4(p, o);")
    page.js("await advance(1000);").check("!!view.ended").js("no = false; await advance(1000);").check("view.ended")
    assert page.run() == [True, None]


def test_the_connection_is_said_in_the_pages_language(tmp_path):
    html, states = served(tmp_path, [])
    page = CallPage(html, states, stored={"language": "el"}).js("globalThis.fetch = async () => { throw new TypeError('x'); }; await advance(6000);")
    page.check("[$('toasttext').textContent, $('retry').textContent]")
    for text in page.run()[0]:
        assert re.search("[α-ω]", text) and not re.search("[A-Za-z]", text)


def test_the_end_of_a_call_the_user_ended_is_announced(tmp_path):
    page = page_of(tmp_path, lambda b: [view(b, "a", []), view(b, "b", [], ended="ended from the page")])
    page.js("await serve(1); view.v = -1; await serve(2); await advance(2000);").check("$('announcer').textContent")
    assert "ended" in page.run()[0]


# ---- the Notes page ----------------------------------------------------------------------------------------------------------------
def test_the_notes_list_keeps_the_keyboard_on_its_row_and_the_menu_open(tmp_path):
    html = (STATIC / "notes.html").read_text()
    script = html.split("<script>")[-1].split("</script>")[0].replace(":not(:disabled)", "")   # a selector the small DOM does not know
    code = """import { install, settle, advance, setBody, document, ShimEvent } from %s;
install({ width: 1300, url: "http://127.0.0.1:8000/notes" });
let day = 0, up = 1, asked = 0; const note = (id) => ({id, kind: "talked", first_words: "words " + id, updated: up, state: "ended", has_prompt: false});
let late = null;
globalThis.fetch = async () => { asked++; if (late) await late; return {ok: true, json: async () => ({notes: ["a", "b"].map(note)})}; };
setBody(%s); document.hidden = false;
globalThis.page = {}; (0, eval)(%s + "; Object.assign(page, {refresh, menu: () => openMenu});");
await advance(100); const out = [];
const rows = () => document.querySelectorAll("#list li"), where = () => { const e = document.activeElement, li = e && e.closest && e.closest("li"); return [li ? li.dataset.id : null, e ? e.className : ""]; };
rows()[1].querySelector(".open").focus(); up++; await page.refresh(); out.push(where());
rows()[1].querySelector(".more").focus(); up++; await page.refresh(); out.push(where());
let go; late = new Promise(r => { go = r; }); up++; const running = page.refresh(); rows()[0].querySelector(".more").click(); go(); await running; out.push(document.querySelectorAll("#list .menu").length === 1);
late = null; asked = 0; document.dispatchEvent(new ShimEvent("visibilitychange")); out.push(asked);
document.dispatchEvent(new ShimEvent("keydown", {key: "Escape"})); document.dispatchEvent(new ShimEvent("visibilitychange")); out.push(asked);
await settle(); const clock0 = rows()[0].querySelector(".when").textContent; const D = Date, shift = 86400000 * 3;
globalThis.Date = class extends D { constructor(...a) { if (a.length) super(...a); else super(D.now() + shift); } }; const was = rows()[0];
await page.refresh(); out.push(rows()[0] !== was);
process.stdout.write(JSON.stringify(out)); process.exit(0);""" % (json.dumps(SHIM.as_uri()), json.dumps(html), json.dumps(script))
    done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-3000:]
    assert json.loads(done.stdout) == [["b", "open"], ["b", "more"], True, 0, 2, True]   # seen again: the machines and the notes are asked once each


# ---- what must fit ------------------------------------------------------------------------------------------------------------------
def test_an_answer_under_way_is_one_slim_line_with_no_bar_and_a_long_card_scrolls():
    """Measured in Chromium at 320 and 667 px wide and in a 300 px panel (10 December 2026): the time lay over the Hands-free switch,
    and a long question card pushed the field below the screen. Since 12 December 2026 an answer under way is the slim row itself:
    its pause and one line of words, with no bar and no time. Nothing measures here, so the rules themselves are held."""
    css = (STATIC / "call-panel.css").read_text()
    rule = lambda sel: next(r.split("}")[0] for r in re.split(r"(?m)^", css) if r.startswith(sel + "{"))
    assert "display:none" in rule("#player #seek,#player .time")
    assert "display:flex" in rule('.compose[data-speaking][data-h="rest"]>#player')
    assert "max-height" in rule(".stopcard") and "overflow:auto" in rule(".stopcard")


def test_a_play_asked_for_in_words_takes_the_voice(tmp_path):
    html, states = served(tmp_path, ["One answer."])
    for words in ("repeat", "say that again slower"):
        page = CallPage(html, states, autoplay=False).js(f"await serve(1); load(view.entries[0], false); claims.length = 0; typedCommand('{words}'); await advance(300);")
        page.check("[audio.paused, claims.filter(c => c.take).length]")
        assert page.run() == [[False, 1]], words


GONE = ("const fs0 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => globalThis.serverSays && String(p).startsWith('/api/state')"
        " ? (polls.n++, {ok: false, status: globalThis.serverSays, json: async () => ({error: 'the call has ended'})}) : fs0(p, o);")


def test_a_call_that_closed_for_good_is_not_asked_again_but_a_refused_one_still_is(tmp_path):
    """410 means the call closed and will never change: the page used to ask every 0.8 s, forever (12 December 2026). A 403 can pass
    once the sign-in is renewed, so that one is asked again."""
    def asked_after(status):
        html, states = served(tmp_path, [])
        page = CallPage(html, states[:1], before=GONE)
        page.js(f"await advance(2000); globalThis.serverSays = {status}; await advance(1000); globalThis.n0 = polls.n; await advance(20000);")
        page.check("[polls.n - globalThis.n0, !!view.ended, $('toast').hidden || !$('toast').textContent.trim()]")
        return page.run()[0]

    gone, ended, quiet = asked_after(410)
    assert gone == 0 and ended and quiet
    refused, ended, _ = asked_after(403)
    assert refused >= 10 and ended
