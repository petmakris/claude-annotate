"""What the call page shows when Claude answers a note no session owns (call-dictate.js, call-shell.js, call-stage.js): the line that
continues the session in a terminal, a question card whose press is a turn, a refined prompt with Copy and Start work, the reason a
turn was not picked up, and a stage that comes up when the server makes one. Run under node on the page's own scripts."""
import copy
import json

from call_page import CallPage, needs_node, served
from test_call_dictate import CLIP, SERVER, with_cfg

pytestmark = needs_node

Q = "Which project is it?"
YOU = {"id": 0, "who": "you", "text": "the total is wrong", "at": 1.0, "typed": True}


def claude(i, text, **extra):
    return {"id": i, "who": "claude", "text": text, "at": 2.0 + i, "speech": "skipped", "audio": None, "words": [], "cues": [], **extra}


def page_with(tmp_path, entries, cfg=None, **view):
    html, states = served(tmp_path, [])
    state = copy.deepcopy(states[0])
    state.update(entries=entries, v="2." + str(len(entries)), **view)
    return CallPage(with_cfg(html, kind="dictated", **(cfg or {})), [state], before=CLIP.replace("const copied", "globalThis.copied"))


def test_the_terminal_button_shows_in_the_header_once_a_session_answers_and_copies_the_line(tmp_path):
    line = "cd /work/home && claude --resume 1234"
    page = page_with(tmp_path, [YOU, claude(1, "Done.")], attach=line, session="1234")
    page.js("await advance(1500);").check("[$('attachbtn').hidden, $('attachbtn').dataset.line, !!document.getElementById('attachbar')]")
    page.js("$('attachbtn').click(); await advance(300);").check("[copied, $('note').textContent]")
    none = page_with(tmp_path, [YOU], attach=None).js("await advance(1500);").check("$('attachbtn').hidden")
    shown, clip, hidden = page.run() + none.run()
    assert shown == [False, line, False] and clip == [[line], "Copied. Paste it in a terminal to continue this session."] and hidden is True


def test_a_question_card_stands_under_the_newest_answer_and_a_press_is_the_next_turn(tmp_path):
    ask = {"question": Q, "choices": ["webshop", "billing-api"]}
    page = page_with(tmp_path, [YOU, claude(1, Q, ask=ask)])
    page.js("await advance(1500);")
    page.check("[$('askcard').hidden, $('askcard').querySelector('.sq').textContent, [...$('askcard').querySelectorAll('.btn')].map(b => b.textContent)]")
    page.js("$('askcard').querySelectorAll('.btn')[1].click(); await advance(800);")
    page.check("sentTo.filter(s => s[0] === '/api/say').map(s => s[1])")
    shown, said = page.run()
    assert shown == [False, Q, ["webshop", "billing-api"]]
    assert said == [{"text": "billing-api", "answering": Q}]  # the press is a turn, said as the user's own words


def test_the_card_goes_when_something_was_said_after_it_and_when_the_call_ended(tmp_path):
    ask = {"question": Q, "choices": ["webshop", "billing-api"]}
    answered = page_with(tmp_path, [YOU, claude(1, Q, ask=ask), {"id": 2, "who": "you", "text": "webshop", "at": 9.0}])
    ended = page_with(tmp_path, [YOU, claude(1, Q, ask=ask)], ended="the call ended")
    assert answered.js("await advance(1500);").check("$('askcard').hidden").run() == [True]
    assert ended.js("await advance(1500);").check("$('askcard').hidden").run() == [True]


def test_a_refined_prompt_is_every_line_of_it_with_copy_and_start_work_and_no_word_spans(tmp_path):
    prompt = "**Goal:** Fix the total.\n\n**Tasks:**\n1. Handle coupons.\n2. Add a test."
    page = page_with(tmp_path, [YOU, claude(1, prompt, prompt=True)])
    page.js("await advance(1500);")
    page.check("[document.querySelector('#turns .promptbody').textContent, document.querySelectorAll('#turns .promptbody .w').length,"
               " [...document.querySelectorAll('#turns .pacts .act')].map(b => b.textContent)]")
    page.js("document.querySelector('#turns .pacts .act').click(); await advance(300);").check("[copied, $('note').textContent]")
    (text, spans, buttons), clip = page.run()
    assert text == prompt and spans == 0 and buttons == ["Copy", "Start work"]
    assert clip == [[prompt], "Copied."]


START = ("const fs = globalThis.fetch; globalThis.startReplies = []; globalThis.went = null;"
         " globalThis.fetch = async (p, o = {}) => { if (String(p) === '/api/start-work') { sentTo.push([String(p), JSON.parse(o.body)]);"
         " return respond(startReplies.shift()); } return fs(p, o); };"
         " location.assign = (u) => { globalThis.went = u; };")


def test_start_work_asks_which_project_when_the_server_offers_a_choice_and_opens_the_new_note_with_the_answer(tmp_path):
    page = page_with(tmp_path, [YOU, claude(1, "Fix it.", prompt=True)])
    page.before += START
    page.js("startReplies.push({ask: {question: 'Which project?', choices: ['webshop', 'billing-api']}}, {call: 'n2', path: '/c/n2', folder: 'billing-api'});")
    page.js("await advance(1500); document.querySelector('#turns .pacts .act.go').click(); await advance(500);")
    page.check("[$('askcard').hidden, $('askcard').querySelector('.sq').textContent, [...$('askcard').querySelectorAll('.btn')].map(b => b.textContent), went]")
    page.js("$('askcard').querySelectorAll('.btn')[1].click(); await advance(800);")
    page.check("[sentTo.filter(s => s[0] === '/api/start-work').map(s => s[1]), went, sentTo.filter(s => s[0] === '/api/say').length]")
    card, finished = page.run()
    assert card == [False, "Which project?", ["webshop", "billing-api"], None]
    assert finished == [[{}, {"folder": "billing-api"}], "/c/n2", 0]  # the choice is not a turn of this note: it opens another


def test_a_past_note_keeps_copy_on_its_prompt_and_has_no_start_work_since_it_has_no_call_to_start_it_from(tmp_path):
    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "Fix it", "state": "ended", "ended": "closed", "session": None,
            "attach": None, "has_prompt": True}
    body = {"note": note, "entries": [YOU, claude(1, "Fix the total.", prompt=True)], "field": "", "prompt": "Fix the total.", "text": ""}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="Fix it")
    page = CallPage(html, states[:1], before="const fr = globalThis.fetch; globalThis.fetch = async (p, o = {}) =>"
                    " String(p).startsWith('/api/notes/') ? respond(" + json.dumps(body) + ") : fr(p, o);")
    page.js("await advance(1500);").check("[...document.querySelectorAll('#turns .pacts .act')].map(b => b.textContent)")
    live = page_with(tmp_path, [YOU, claude(1, "Fix the total.", prompt=True)]).js("await advance(1500);")
    live.check("[...document.querySelectorAll('#turns .pacts .act')].map(b => b.textContent)")
    assert page.run() == [["Copy"]] and live.run() == [["Copy", "Start work"]]


def test_a_note_talk_answers_says_nothing_on_the_stage_yet_like_every_note_with_no_stage(tmp_path):
    html, states = served(tmp_path, [])
    states[0]["stage_url"] = None
    say = "[$('nostage').hidden, $('nostage').textContent]"
    started = CallPage(with_cfg(html, kind="talked", stageUrl=None, selfAnswered=True), states[:1]).js("await advance(500);").check(say)
    plain = CallPage(with_cfg(html, kind="talked", stageUrl=None), states[:1]).js("await advance(500);").check(say)
    assert started.run() == [[False, "Nothing on the stage yet."]]   # a note Start work opened: its kind is talked, Talk answers it
    assert plain.run() == [[False, "The stage is not available for this call."]]   # a call with no stage service behind it


PHONE = ("const mm0 = globalThis.matchMedia; globalThis.matchMedia = (q) => q === '(max-width:760px)' ? {...mm0(q), matches: true} : mm0(q);")
PACTS = "[...document.querySelectorAll('#turns .pacts .act')].map(b => b.textContent)"


def test_on_a_phone_a_refined_prompt_has_copy_and_start_work_and_no_board_control_and_the_stage_is_never_loaded(tmp_path):
    prompt = claude(1, "Fix the total.", prompt=True)
    phone = page_with(tmp_path, [YOU, prompt])
    phone.before += PHONE
    phone.js("await advance(1500);").check("[$('app').hasAttribute('data-voice'), $('stage').getAttribute('src'), $('stagewrap').style.display, $('nostage').hidden, $('skipboardtext').hidden]").check(PACTS)
    wide = page_with(tmp_path, [YOU, prompt]).js("await advance(1500);").check("[$('app').hasAttribute('data-voice'), $('stage').getAttribute('src'), $('stagewrap').style.display, $('skipboardtext').hidden]").check(PACTS)
    shown, buttons, wide_shown, wide_buttons = phone.run() + wide.run()
    assert shown == [True, None, "none", True, True] and buttons == ["Copy", "Start work"]   # no stage area, no empty-stage text, no control for a board
    assert wide_shown == [False, "http://stage.test/s/abc/", "", False] and wide_buttons == ["Copy", "Start work"]   # a wide page is as it was


def test_on_a_phone_a_stage_that_comes_later_is_never_started_and_on_a_wide_page_it_comes_up_where_the_area_stood_empty(tmp_path):
    html, states = served(tmp_path, [])
    first = copy.deepcopy(states[0]); first.update(entries=[YOU, claude(1, "Fix it.", prompt=True)], stage_url=None, v="5.1")
    later = copy.deepcopy(first); later.update(stage_url="http://stage.test/s/abc/", v="5.2")
    state = "[$('app').hasAttribute('data-voice'), $('stage').getAttribute('src'), $('nostage').hidden, $('nostage').textContent]"
    phone = CallPage(with_cfg(html, kind="dictated", stageUrl=None), [first, later], before=CLIP + PHONE)
    phone.js("await advance(1500);").check(state).check(PACTS)
    phone.js("await serve(1); await advance(1500);").check(state).check(PACTS)
    wide = CallPage(with_cfg(html, kind="dictated", stageUrl=None), [first, later], before=CLIP)
    wide.js("await advance(1500);").check(state)
    wide.js("await serve(1); await advance(1500);").check(state)
    before, before_buttons, after, after_buttons, wide_before, wide_after = phone.run() + wide.run()
    assert before[:3] == [True, None, True] and after == before   # the empty-stage words are hidden and before_buttons == after_buttons == ["Copy", "Start work"]
    assert wide_before == [False, None, False, "Nothing on the stage yet."] and wide_after == [False, "http://stage.test/s/abc/", True, "Nothing on the stage yet."]


def test_a_page_says_with_every_poll_whether_a_stage_fits_on_it_and_says_so_at_once_when_the_width_crosses_the_breakpoint(tmp_path):
    html, states = served(tmp_path, [])
    # a media query the test can flip, with the listeners the page adds
    flip = ("const mm1 = globalThis.matchMedia; const listeners = []; let narrow = true; globalThis.flip = async (to) => { narrow = to; for (const f of listeners) f({matches: to}); };"
            "globalThis.matchMedia = (q) => q === '(max-width:760px)' ? {get matches() { return narrow; }, addEventListener: (_, f) => listeners.push(f)} : mm1(q);")
    page = CallPage(html, states[:1], before=CLIP + flip)
    page.js("await advance(1500);").check("polled[polled.length - 1].split('?')[1].split('&').filter(x => x.startsWith('stage=') || x.startsWith('page=')).map(x => x.split('=')[0] + '=' + (x.startsWith('page=') ? 'id' : x.split('=')[1]))")
    page.check("[$('app').hasAttribute('data-voice'), $('stage').getAttribute('src')]")
    page.js("const n = polled.length; await flip(false); await advance(50); globalThis.n = n;")
    page.check("[polled.length > n, polled[polled.length - 1].includes('&stage=1'), $('app').hasAttribute('data-voice'), $('stage').getAttribute('src'), $('stagewrap').style.display]")
    page.js("await flip(true); await advance(50);").check("[polled[polled.length - 1].includes('&stage=0'), $('app').hasAttribute('data-voice'), $('stagewrap').style.display, CFG.stageUrl]")
    narrow, narrow_state, crossed, back = page.run()
    assert narrow == ["page=id", "stage=0"] and narrow_state == [True, None]   # a phone says no stage fits and loads none
    assert crossed == [True, True, False, "http://stage.test/s/abc/", ""]   # turned wide: told at once, the stage starts where it stands
    assert back == [True, True, "none", ""]   # turned narrow again: told at once, the area goes (what was loaded stays loaded, unseen)


def test_the_page_with_no_call_tells_its_width_when_the_first_press_makes_the_call(tmp_path):
    html, states = served(tmp_path, [])
    html = with_cfg(html, idle=True, kind="dictated", token="", call="", topic="New session", stageUrl=None)
    page = CallPage(html, states[:1], before=PHONE + CLIP).js(SERVER)
    page.js("ensureCall(); await advance(300);").check("starts.map(s => [s.body.stage, typeof s.body.page])")
    [started] = page.run()
    assert started == [[False, "string"]]


def test_a_turn_that_was_not_picked_up_says_why(tmp_path):
    page = page_with(tmp_path, [YOU], working=False, stalled=True, not_picked="boom: not logged in",
                     turn={"entries": [{"id": 0, "state": "sent"}], "earlier": 0, "collected_at": None, "alive_at": None})
    page.js("await advance(1500);").check("[$('thinking').hidden, $('thinking').querySelector('.what').textContent]")
    assert page.run() == [[False, "Not picked up: boom: not logged in"]]


def test_a_note_with_no_stage_gets_one_when_the_server_makes_it(tmp_path):
    html, states = served(tmp_path, [])
    states[0]["stage_url"] = None  # the call was made with no stage
    later = copy.deepcopy(states[0])
    later.update(stage_url="http://stage.test/s/abc/", v="3.0")
    page = CallPage(with_cfg(html, kind="dictated", stageUrl=None), [states[0], later], before=CLIP)
    page.js("await advance(1500);").check("[$('stagewrap').style.display, $('nostage').hidden, $('stage').getAttribute('src')]")
    page.js("await serve(1); await advance(1500);").check("[$('stagewrap').style.display, $('nostage').hidden, $('stage').getAttribute('src'), CFG.stageUrl]")
    before, after = page.run()
    assert before == ["none", False, None]
    assert after == ["", True, "http://stage.test/s/abc/", "http://stage.test/s/abc/"]


def arriving(tmp_path, answer):
    """A page open on a note with one question, then the view with Claude's answer to it; what the list was told to scroll to."""
    html, states = served(tmp_path, [])
    asked, answered = copy.deepcopy(states[0]), copy.deepcopy(states[0])
    asked.update(entries=[YOU], v="4.1")
    answered.update(entries=[YOU, answer], v="4.2")
    page = CallPage(with_cfg(html, kind="dictated"), [asked, answered], before=CLIP)
    page.js("globalThis.scrolls = []; $('convo').scrollTo = (o) => { scrolls.push(o.top); }; await advance(1500); scrolls.length = 0;")
    return page.js("await serve(1); await advance(1500);").check("scrolls")


def test_a_refined_prompt_that_arrives_is_shown_from_its_first_line_never_from_its_end(tmp_path):
    # nothing is laid out under node (every box measures 0): the prompt's top less its margin is where the list was told to go,
    # and the end of the list (its scrollHeight, 0 here, 5 when set) is not
    page = arriving(tmp_path, claude(1, "line\n" * 80, prompt=True))
    page.steps.insert(1, "$('convo').scrollTop = 5; Object.defineProperty($('convo'), 'scrollHeight', {value: 900});")
    assert page.run() == [[-3]]


def test_an_ordinary_answer_still_scrolls_the_list_to_its_end(tmp_path):
    page = arriving(tmp_path, claude(1, "Plain words."))
    page.steps.insert(1, "$('convo').scrollTop = 5; Object.defineProperty($('convo'), 'scrollHeight', {value: 900});")
    assert page.run() == [[900]]
