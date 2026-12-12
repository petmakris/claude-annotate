"""The listening log of the call page (call-heard.js): a panel opened by its own button, never by itself; it asks /api/heard only while open,
only when the state's heard_rev rises, groups each row by its verdict, filters with toggle buttons, and reads a past note too."""
import json

from call_page import CallPage, needs_node, served
from test_call_dictate import with_cfg

pytestmark = needs_node

ROWS = [
    {"n": 1, "rev": 1, "at": 1765531339.2, "mode": "meeting", "text": "And who signs it off?", "audio_s": 1.4, "confidence": 0.87, "source": "mic",
     "speaker": "Speaker 2", "verdict": "followup", "group": "reached", "why": "Within 20 s of her answer."},
    {"n": 2, "rev": 2, "at": 1765531342.0, "mode": "meeting", "text": "", "audio_s": 1.4, "confidence": None, "source": "computer", "speaker": None,
     "verdict": "nowords", "group": "dropped", "why": "The sound held no words."},
    {"n": 3, "rev": 3, "at": 1765531345.0, "mode": "meeting", "text": "We keep the notes.", "audio_s": 2.0, "confidence": 0.5, "source": None,
     "speaker": None, "verdict": "heard", "group": "kept", "why": "Kept for the notes."},
    {"n": 4, "rev": 4, "at": 1765531348.0, "mode": "only_me", "text": "Hold on.", "audio_s": 1.0, "confidence": 0.9, "source": None,
     "speaker": None, "verdict": "held", "group": "control", "why": "The front desk judged it not meant for the assistant."},
    {"n": 5, "rev": 5, "at": 1765531350.0, "mode": "meeting", "text": "It is signed off by Ana.", "audio_s": None, "confidence": None, "source": None,
     "speaker": None, "verdict": "answer", "group": "answer", "why": "Said aloud."},
]

# the page's fetch is replaced to answer /api/heard from `rowsNow` (the rows whose rev is above `since`), and logs each ask
STUB = ("const rowsNow = []; globalThis.heardRev = 0; const fr = globalThis.fetch;"
        " globalThis.fetch = async (p, o = {}) => { if (String(p).startsWith('/api/heard')) { sentTo.push([String(p), null]);"
        " const since = Number(new URL(p, location.href).searchParams.get('since'));"
        " return respond({rows: rowsNow.filter(r => r.rev > since), rev: Math.max(0, ...rowsNow.map(r => r.rev))}); } return fr(p, o); };")


def page_of(tmp_path, **kw):
    html, states = served(tmp_path, [])
    return html, states, CallPage(with_cfg(html, **kw) if kw else html, states[:1], before=STUB)


def asks(page_js="sentTo.filter(s => s[0].startsWith('/api/heard')).map(s => s[0])"):
    return page_js


def test_the_panel_is_closed_at_load_and_nothing_is_asked_until_the_button_is_pressed(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); STATES[0].heard_rev = 5; await advance(2000);" % json.dumps(ROWS))
    page.check("[$('pHeard').hidden, $('heardbtn').hidden, $('heardbtn').getAttribute('aria-expanded'), %s]" % asks())
    page.js("$('heardbtn').click(); await advance(100);")
    page.check("[$('pHeard').hidden, $('heardbtn').getAttribute('aria-expanded'), %s]" % asks())
    closed, opened = page.run()
    assert closed == [True, False, "false", []]
    assert opened == [False, "true", ["/api/heard?since=0"]]


def test_rows_are_drawn_oldest_first_with_the_group_of_their_verdict_and_the_words_of_each_column(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardbtn').click(); await advance(100);" % json.dumps(ROWS))
    page.check("[...$('hllist').children].map(r => [r.className, r.querySelector('.hlchip').textContent, r.querySelector('.hlwords').textContent,"
               " r.querySelector('.hlconf').textContent, [...r.querySelector('.hlfrom').children].map(i => i.textContent), r.querySelector('.hlwhy').textContent])")
    page.check("[...$('hllist').children].map(r => r.querySelector('.hltime').textContent).every(x => /^\\d\\d:\\d\\d:\\d\\d$/.test(x))")
    rows, times = page.run()
    assert rows == [
        ["hlrow g-reached", "Follow-up", "And who signs it off?", "87%", ["Mic", "Speaker 2"], "Within 20 s of her answer."],
        ["hlrow g-dropped nowords", "No words", "Sound, no words · 1.4 s", "", ["Computer"], "The sound held no words."],
        ["hlrow g-kept", "Kept", "We keep the notes.", "50%", [], "Kept for the notes."],
        ["hlrow g-control", "Held", "Hold on.", "90%", [], "The front desk judged it not meant for the assistant."],
        ["hlrow g-answer", "Answer", "It is signed off by Ana.", "", ["Assistant"], "Said aloud."]]
    assert times is True


def test_the_filters_are_toggle_buttons_and_there_is_no_select(tmp_path):
    html, _, page = page_of(tmp_path)
    assert "<select" not in html.split('id="pHeard"')[1].split("</aside>")[0]
    page.js("rowsNow.push(...%s); $('heardbtn').click(); await advance(100);" % json.dumps(ROWS))
    page.js("document.querySelector('#hlfilters [data-f=dropped]').click();")
    page.check("[[...$('hllist').children].map(r => r.dataset.n), [...$('hlfilters').children].map(b => b.getAttribute('aria-pressed'))]")
    page.js("document.querySelector('#hlfilters [data-f=reached]').click();")
    page.check("[...$('hllist').children].map(r => r.dataset.n)")
    page.js("document.querySelector('#hlfilters [data-f=all]').click();")
    page.check("$('hllist').children.length")
    assert page.run() == [[["2"], ["false", "false", "true"]], ["1"], 5]


def test_it_asks_again_only_when_heard_rev_rises_and_only_while_open(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardbtn').click(); await advance(100);" % json.dumps(ROWS[:2]))
    # a newer state with a higher heard_rev: one more ask, for the difference only, and the row lands at the bottom
    page.js("rowsNow.push(...%s); STATES[0] = {...STATES[0], v: 'h1', heard_rev: 5}; await serve(0); await advance(300);" % json.dumps(ROWS[2:]))
    page.check("[%s, [...$('hllist').children].map(r => r.dataset.n)]" % asks())
    # the same rev again: nothing more is asked; closed: nothing is asked even when the rev rises
    page.js("STATES[0] = {...STATES[0], v: 'h2'}; await serve(0); await advance(300);").check(asks())
    page.js("key('Escape'); await advance(50); STATES[0] = {...STATES[0], v: 'h3', heard_rev: 9}; await serve(0); await advance(300);")
    page.check("[$('pHeard').hidden, %s]" % asks())
    first, same, closed = page.run()
    assert first == [["/api/heard?since=0", "/api/heard?since=2"], ["1", "2", "3", "4", "5"]]
    assert same == ["/api/heard?since=0", "/api/heard?since=2"]
    assert closed == [True, ["/api/heard?since=0", "/api/heard?since=2"]]


def test_a_row_sent_again_with_a_higher_rev_replaces_the_one_with_its_number(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardbtn').click(); await advance(100);" % json.dumps(ROWS[:1]))
    page.js("rowsNow.push({...%s, rev: 6, speaker: 'Speaker 3'}); STATES[0] = {...STATES[0], v: 'h1', heard_rev: 6}; await serve(0); await advance(300);" % json.dumps(ROWS[0]))
    page.check("[...$('hllist').children].map(r => r.querySelector('.hlfrom').textContent)")
    assert page.run() == [["MicSpeaker 3"]]


def test_the_escape_key_closes_it_and_the_words_follow_the_language(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardbtn').click(); await advance(100);" % json.dumps(ROWS[:1]))
    page.js("key('Escape');").check("[$('pHeard').hidden, $('heardbtn').getAttribute('aria-expanded')]")
    page.check("[I18N.en['hl.name'], I18N.el['hl.name']]")
    assert page.run() == [[True, "false"], ["Listening log", "Ημερολόγιο ακρόασης"]]


def test_a_past_note_reads_its_log_once_on_the_press_and_never_before(tmp_path):
    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "Hi", "state": "ended", "ended": "ended from the page", "session": "s", "attach": "x", "has_prompt": False}
    body = {"note": note, "entries": [], "field": "", "prompt": "", "text": ""}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="Hi")
    before = (STUB + "const f2 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? respond(" + json.dumps(body) + ") : f2(p, o);")
    page = CallPage(html, states[:1], before=before)
    page.js("rowsNow.push(...%s); await advance(1500);" % json.dumps(ROWS))
    page.check("[$('heardbtn').hidden, %s]" % asks())
    page.js("$('heardbtn').click(); await advance(100); key('Escape'); await advance(50); $('heardbtn').click(); await advance(100);")
    page.check("[%s, $('hllist').children.length, $('hllist').children[0].className]" % asks())
    before_press, after = page.run()
    assert before_press == [False, []]
    assert after == [["/api/heard?since=0&note=n1"], 5, "hlrow g-reached"]


def test_the_button_is_not_there_for_the_page_before_its_first_press(tmp_path):
    _, _, page = page_of(tmp_path, token="", idle=True)
    page.check("$('heardbtn').hidden")
    assert page.run() == [True]
