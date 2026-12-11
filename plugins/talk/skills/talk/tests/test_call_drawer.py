"""The message drawer (call-drawer.js): an empty field is one slim row, the first word opens the drawer with its toolbar on top, a
swipe on the toolbar moves it between half and the whole panel, Back takes one height away and never drops a word, a recording by
hand opens it and Back is Stop then, Clear has Undo, the tools behind + hold hands-free, the last answer, the camera and the copy,
an answer being said is the slim row's one line, and hands-free with its cover off is one green line. Run under node on the page's
own scripts (call_page.py)."""
from call_page import CallPage, needs_node, served
from test_call_answers import YOU, claude
from test_call_dictate import MIC, idle_page
from test_call_navigation import HISTORY

pytestmark = needs_node

# a finger: the page reads (pointer: coarse) as it loads, so Back steps through the heights and the swipe applies
TOUCH = ("const mm0 = globalThis.matchMedia; globalThis.matchMedia = (q) => q === '(pointer: coarse)'"
         " ? {matches: true, addEventListener() {}, removeEventListener() {}} : mm0(q);")
TYPE = "(w) => { const f = $('text'); f.focus(); f.value = w; f.dispatchEvent(new ShimEvent('input', {bubbles: true})); }"
STATE = "[$('pill').dataset.h, $('app').dataset.drawer, $('pill').hasAttribute('data-draft'), $('text').value, document.activeElement === $('text')]"
SWIPE = ("const swipe = (dy) => { $('tools').dispatchEvent(Object.assign(new ShimEvent('pointerdown', {bubbles: true}), {clientY: 500, pointerId: 1, button: 0}));"
         " window.dispatchEvent(Object.assign(new ShimEvent('pointerup', {bubbles: true}), {clientY: 500 + dy, pointerId: 1})); };")


def touch_page(tmp_path, **kw):
    return idle_page(tmp_path, before=TOUCH, **kw).js(HISTORY + SWIPE + f"const type = {TYPE};")


def test_an_empty_field_is_the_slim_row_and_the_first_word_opens_the_drawer_and_the_last_one_closes_it(tmp_path):
    page = touch_page(tmp_path)
    page.js("$('text').focus();").check(STATE)
    page.js("type('buy');").check(STATE + ".concat([$('acts').hidden, $('clear').hidden, steps.length])")
    page.js("type('');").check(STATE + ".concat([steps.length])")
    page.js("$('text').blur(); $('text').dispatchEvent(new ShimEvent('blur')); await advance(400);").check("[$('pill').dataset.h, steps.length]")
    assert page.run() == [["rest", "rest", False, "", True],
                          ["half", "half", False, "buy", True, False, False, 2],
                          ["rest", "rest", False, "", True, 2],   # the keyboard stays up: the field keeps its focus, and its step
                          ["rest", 1]]                             # the field let go: the step goes, so Back leaves the page


def test_a_swipe_on_the_toolbar_moves_it_and_back_takes_one_height_away_and_leaves_a_draft(tmp_path):
    page = touch_page(tmp_path).js("type('a long thought about the player');")
    page.js("swipe(-120);").check(STATE + ".concat([steps.length])")
    page.js("pressBack();").check(STATE + ".concat([steps.length])")
    page.js("swipe(-120); swipe(120);").check(STATE + ".concat([steps.length])")
    page.js("pressBack();").check(STATE + ".concat([steps.length, $('draftb').textContent])")
    page.js("$('draftb').click();").check(STATE)
    out = page.run()
    assert out[0] == ["full", "full", False, "a long thought about the player", True, 3]
    assert out[1] == ["half", "half", False, "a long thought about the player", True, 2]
    assert out[2] == ["half", "half", False, "a long thought about the player", True, 2]   # down from full is half
    assert out[3] == ["rest", "rest", True, "a long thought about the player", False, 1, "Draft"]   # Back drops no word
    assert out[4] == ["half", "half", False, "a long thought about the player", True]


def test_a_short_move_is_a_press_and_never_a_swipe(tmp_path):
    page = touch_page(tmp_path).js("type('hello');")
    page.js("swipe(-12);").check("$('pill').dataset.h")
    assert page.run() == ["half"]


def test_the_swipe_tip_shows_the_first_three_times_only(tmp_path):
    page = touch_page(tmp_path)
    for _ in range(4):
        page.js("type('x');").check("$('dtip').hidden").js("type('');")
    page.check("localStorage.getItem('talk.drawerTips')")
    assert page.run() == [False, False, False, True, "3"]


def test_a_recording_opens_the_drawer_and_back_is_stop_that_keeps_the_words(tmp_path):
    page = touch_page(tmp_path).js(MIC)
    page.js("await startRecording(); await advance(100); speak(); await advance(700);")
    page.check("[$('pill').dataset.h, $('pill').hasAttribute('data-rec'), $('text').value, steps.length]")
    page.js("pressBack(); await advance(2000);")
    page.check("[!!recorder, $('pill').dataset.h, $('text').value, steps.length]")
    rec, after = page.run()
    assert rec == ["half", True, "buy oat", 2]
    assert after == [False, "half", "buy oat milk", 2]   # stopped, every word kept, and the drawer is still there to send them


def test_a_recording_given_up_on_closes_the_drawer_it_opened(tmp_path):
    page = touch_page(tmp_path).js(MIC)
    page.js("await startRecording(); await advance(100);").check("$('pill').dataset.h")
    page.js("$('cancel').click(); await advance(100);").check("[$('pill').dataset.h, $('text').value]")
    assert page.run() == ["half", ["rest", ""]]


def test_clear_empties_the_field_and_undo_puts_the_words_back(tmp_path):
    page = touch_page(tmp_path).js("type('three things to do');")
    page.js("$('clear').click();").check("[$('text').value, $('pill').dataset.h, $('notetext').textContent, $('notefix').hidden, $('notefix').textContent]")
    page.js("$('notefix').click();").check("[$('text').value, $('pill').dataset.h, $('note').hidden]")
    assert page.run() == [["", "rest", "The message was cleared.", False, "Undo"], ["three things to do", "half", True]]


def test_the_tools_behind_plus_hold_hands_free_the_camera_and_the_copy_of_the_words(tmp_path):
    page = touch_page(tmp_path)
    page.js("$('tools').click();").check("[openPop, $('tools').getAttribute('aria-expanded'), steps.length]")
    rows = "['handsfree', 'toolplay', 'camopen', 'attachbtn', 'actcopy'].map(id => $(id).hidden)"
    page.check(rows)
    page.js("pressBack();").check("[openPop, steps.length]")
    page.js("type('copy me');").check(rows)
    out = page.run()
    assert out[0] == ["pTools", "true", 2]
    assert out[1] == [False, True, False, True, True]   # no answer to play, no Claude session to continue, no words to copy
    assert out[2] == [None, 1]
    assert out[3] == [False, True, False, True, False]


def test_an_answer_being_said_is_the_slim_rows_line_and_paused_it_gives_the_field_back(tmp_path):
    html, states = served(tmp_path, ["One sentence to say."])
    page = CallPage(html, states).js("await serve(1); await advance(600);")
    page.check("[audio.paused, $('pill').hasAttribute('data-speaking'), $('ppt').textContent, $('toolplay').hidden]")
    page.js("audio.pause(); await settle();").check("[$('pill').hasAttribute('data-speaking'), $('toolplay').hidden]")
    page.js("$('toolplay').click(); await settle();").check("[audio.paused, $('pill').hasAttribute('data-speaking')]")
    assert page.run() == [[False, True, "Claude is speaking", True], [False, False], [False, True]]


def test_hands_free_with_the_cover_off_is_one_green_line_whose_stop_ends_it(tmp_path):
    from test_call_handsfree import LOCK
    page = idle_page(tmp_path, stored={"hfCover": False}).js(MIC + LOCK)
    page.js("$('handsfree').click(); await advance(300);")
    page.check("[$('hfline').hidden, $('hflines').textContent, $('app').hasAttribute('data-handsfree'), $('hfcover').hidden]")
    page.js("$('hfstop').click(); await advance(100);").check("[$('hfline').hidden, !!hf]")
    assert page.run() == [[False, "Listening", True, True], [True, False]]


def test_a_code_block_has_its_language_and_a_copy_and_the_answers_words_hold_only_the_code(tmp_path):
    import talk
    from test_call_answers import page_with
    from test_md_marks import _words
    written = "Run this:\n\n```js\nx = 1\n```\nDone."
    shown = talk.plain_shown(written)
    entry = claude(1, shown, words=_words(shown), marks=talk.md_marks(written, shown))
    page = page_with(tmp_path, [YOU, entry]).js("await advance(1500);")
    page.check("[...document.querySelectorAll('.a .mdcode')].map(b => [b.querySelector('.mdch').dataset.lang, b.querySelector('pre code').textContent,"
               " b.querySelector('.mdcopy').getAttribute('aria-label')])")
    page.check("document.querySelector('.a .at').textContent.includes('Copy')")
    page.js("navigator.clipboard = {writeText: async (t) => { globalThis.copied = t; }}; document.querySelector('.mdcopy').click(); await settle();")
    page.check("globalThis.copied")
    assert page.run() == [[["js", "x = 1", "Copy"]], False, "x = 1"]
