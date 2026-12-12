"""The listening log of the call page (call-heard.js): a panel opened from a row of the tools behind + (a call) or from the bar of a past note, never by itself; it asks /api/heard only while open,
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
    page.check("[$('pHeard').hidden, $('heardrow').hidden, $('heardrow').getAttribute('aria-expanded'), %s]" % asks())
    page.js("$('heardrow').click(); await advance(100);")
    page.check("[$('pHeard').hidden, $('heardrow').getAttribute('aria-expanded'), %s]" % asks())
    closed, opened = page.run()
    assert closed == [True, False, "false", []]
    assert opened == [False, "true", ["/api/heard?since=0"]]


def test_rows_are_drawn_oldest_first_with_the_group_of_their_verdict_and_the_words_of_each_column(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(ROWS))
    page.check("[...$('hllist').children].map(r => [r.className, r.querySelector('.hlchip').textContent, r.querySelector('.hlwords').textContent,"
               " r.querySelector('.hlconf').textContent, [r.querySelector('.hlwn').textContent, r.querySelector('.hlav').className, (r.querySelector('.hltag') || {}).textContent || ''], r.querySelector('.hlwhy').textContent])")
    page.check("[...$('hllist').children].map(r => r.querySelector('.hltime').textContent).every(x => /^\\d\\d:\\d\\d:\\d\\d$/.test(x))")
    rows, times = page.run()
    assert rows == [
        ["hlrow g-reached", "Follow-up", "And who signs it off?", "87%", ["Speaker 2", "hlav plain", "MIC"], "Within 20 s of her answer."],
        ["hlrow g-dropped nowords", "No words", "Sound, no words · 1.4 s", "", ["Not sure", "hlav unk", "PC"], "The sound held no words."],
        ["hlrow g-kept", "Kept", "We keep the notes.", "50%", ["Not sure", "hlav unk", ""], "Kept for the notes."],
        ["hlrow g-control", "Held", "Hold on.", "90%", ["You", "hlav plain", ""], "The front desk judged it not meant for the assistant."],
        ["hlrow g-answer", "Answer", "It is signed off by Ana.", "", ["Claude", "hlav asst", ""], "Said aloud."]]
    assert times is True


def test_the_filters_are_toggle_buttons_and_there_is_no_select(tmp_path):
    html, _, page = page_of(tmp_path)
    assert "<select" not in html.split('id="pHeard"')[1].split("</aside>")[0]
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(ROWS))
    page.js("document.querySelector('#hlfilters [data-f=dropped]').click();")
    page.check("[[...$('hllist').children].map(r => r.dataset.n), [...$('hlfilters').children].map(b => b.getAttribute('aria-pressed'))]")
    page.js("document.querySelector('#hlfilters [data-f=reached]').click();")
    page.check("[...$('hllist').children].map(r => r.dataset.n)")
    page.js("document.querySelector('#hlfilters [data-f=all]').click();")
    page.check("$('hllist').children.length")
    assert page.run() == [[["2"], ["false", "false", "true"]], ["1"], 5]


def test_it_asks_again_only_when_heard_rev_rises_and_only_while_open(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(ROWS[:2]))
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
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(ROWS[:1]))
    page.js("rowsNow.push({...%s, rev: 6, speaker: 'Speaker 3'}); STATES[0] = {...STATES[0], v: 'h1', heard_rev: 6}; await serve(0); await advance(300);" % json.dumps(ROWS[0]))
    page.check("[...$('hllist').children].map(r => r.querySelector('.hlwn').textContent)")
    assert page.run() == [["Speaker 3"]]


def test_the_escape_key_closes_it_and_the_words_follow_the_language(tmp_path):
    _, _, page = page_of(tmp_path)
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(ROWS[:1]))
    page.js("key('Escape');").check("[$('pHeard').hidden, $('heardrow').getAttribute('aria-expanded')]")
    page.check("[I18N.en['hl.name'], I18N.el['hl.name']]")
    assert page.run() == [[True, "false"], ["Listening log", "Ημερολόγιο ακρόασης"]]


def test_a_past_note_reads_its_log_once_on_the_press_of_the_button_in_its_bar_and_never_before(tmp_path):
    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "Hi", "state": "ended", "ended": "ended from the page", "session": "s", "attach": "x", "has_prompt": False}
    body = {"note": note, "entries": [], "field": "", "prompt": "", "text": ""}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="Hi")
    before = (STUB + "const f2 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? respond(" + json.dumps(body) + ") : f2(p, o);")
    page = CallPage(html, states[:1], before=before)
    page.js("rowsNow.push(...%s); await advance(1500);" % json.dumps(ROWS))
    page.check("[$('heardnote').hidden, %s]" % asks())
    page.js("$('heardnote').click(); await advance(100); key('Escape'); await advance(50); $('heardnote').click(); await advance(100);")
    page.check("[%s, $('hllist').children.length, $('hllist').children[0].className]" % asks())
    before_press, after = page.run()
    assert before_press == [False, []]   # the button of the bar is there, the row of the tools is not
    assert after == [["/api/heard?since=0&note=n1"], 5, "hlrow g-reached"]


def test_the_log_row_is_not_there_for_the_page_before_its_first_press(tmp_path):
    _, _, page = page_of(tmp_path, token="", idle=True)
    page.check("[$('heardrow').hidden, $('heardnote').hidden]")
    assert page.run() == [[True, True]]


NAMES_STUB = ("globalThis.namesNow = {}; const fq = globalThis.fetch; globalThis.fetch = async (p, o = {}) => {"
              " if (String(p).startsWith('/api/heard/name')) { const b = JSON.parse(o.body); sentTo.push([String(p), b]); if (globalThis.nameFail) return {ok: false, status: 409, json: async () => ({error: 'call ended'})};"
              " if (b.name) namesNow[b.speaker] = b.name; else delete namesNow[b.speaker]; return respond({}); }"
              " if (String(p).startsWith('/api/heard')) { const r = await fq(p, o); const body = await r.json(); return respond({...body, names: {...namesNow}}); } return fq(p, o); };")


def with_names(tmp_path, names=None, **kw):
    html, states = served(tmp_path, [])
    html = with_cfg(html, **kw) if kw else html
    rows = [dict(ROWS[0], n=1, rev=1, speaker="Speaker 2", source="mic"), dict(ROWS[0], n=2, rev=2, speaker="Speaker 3", source="computer", text="Okay, signed."),
            dict(ROWS[0], n=3, rev=3, speaker=None, source="computer", text="Hmm.")]
    return CallPage(html, states[:1], before=STUB + NAMES_STUB + "namesNow = %s;" % json.dumps(names or {})), rows


def test_the_who_column_shows_a_named_speaker_by_initial_an_unnamed_one_by_number_and_an_unknown_one_as_not_sure(tmp_path):
    page, rows = with_names(tmp_path, {"Speaker 2": "Ana"})
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(rows))
    page.check("[...$('hllist').children].map(r => [r.querySelector('.hlwn').textContent, r.querySelector('.hlav').textContent.replace(/MIC|PC/, ''), r.querySelector('.hlav').className.split(' ')[1], r.querySelector('.hlwho').localName])")
    page.check("[null, document.querySelectorAll('.hlhead span')[1].textContent]")
    out, head = page.run()
    assert out[0][:2] == ["Ana", "A"] and out[0][2].startswith("n") and out[0][3] == "button"
    assert out[1] == ["Speaker 3", "3", "plain", "button"]
    assert out[2] == ["Not sure", "?", "unk", "span"]
    assert head[1] == "Who"


def test_the_colour_of_a_name_is_stable_and_two_labels_with_one_name_look_the_same(tmp_path):
    page, rows = with_names(tmp_path, {"Speaker 2": "Ana", "Speaker 3": "Ana"})
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(rows))
    page.check("[...$('hllist').children].slice(0, 2).map(r => r.querySelector('.hlav').className)")
    page.check("[nameColor('Ana') === nameColor('Ana'), ['Ana', 'Bo', 'Cy', 'Di', 'Ed', 'Flo', 'Gus', 'Hal'].every(n => /^n[0-5]$/.test(nameColor(n)))]")
    same, stable = page.run()
    assert same[0] == same[1] and stable == [True, True]


def test_the_popover_names_a_speaker_with_a_chip_or_a_new_name_and_posts_it(tmp_path):
    page, rows = with_names(tmp_path, {"Speaker 2": "Ana"})
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps(rows))
    page.js("$('hllist').children[1].querySelector('.hlwho').click();")
    page.check("[$('hlwho').querySelector('.hlwh').textContent, $('hlwho').querySelector('.hlwq').textContent, [...$('hlwho').querySelectorAll('.hlchipn')].map(c => c.textContent), $('hlwho').querySelector('.hlwhint').textContent]")
    page.js("[...$('hlwho').querySelectorAll('.hlchipn')][0].click(); $('hlwho').querySelector('.hlwsave').click(); await advance(300);")
    page.check("[sentTo.filter(s => s[0] === '/api/heard/name').map(s => s[1]), $('hlwho'), [...$('hllist').children].map(r => r.querySelector('.hlwn').textContent)]")
    # a new name through the text field
    page.js("rowsNow.push({...%s, n: 4, rev: 9, speaker: 'Speaker 4'}); STATES[0] = {...STATES[0], v: 'n1', heard_rev: 9}; await serve(0); await advance(300);" % json.dumps(rows[0]))
    page.js("$('hllist').children[3].querySelector('.hlwho').click(); [...$('hlwho').querySelectorAll('.hlchipn')].pop().click();")
    page.check("[$('hlwho').querySelector('.hlwin').hidden, $('hlwho').querySelector('.hlwsave').disabled]")
    page.js("const i = $('hlwho').querySelector('.hlwin'); i.value = 'Bo'; i.dispatchEvent(new ShimEvent('input', {bubbles: true})); $('hlwho').querySelector('.hlwsave').click(); await advance(300);")
    page.check("sentTo.filter(s => s[0] === '/api/heard/name').map(s => s[1]).pop()")
    first, second, field, last = page.run()
    assert first == ["Who is Speaker 3?", "Last said: “Okay, signed.”", ["Ana", "+ New name"], "Picking a name already used means the same person."]
    assert second[0] == [{"speaker": "Speaker 3", "name": "Ana"}] and second[1] is None and second[2][:2] == ["Ana", "Ana"]
    assert field == [False, True] and last == {"speaker": "Speaker 4", "name": "Bo"}


def test_not_now_and_escape_close_the_popover_but_escape_leaves_the_panel_open_the_first_time(tmp_path):
    page, rows = with_names(tmp_path)
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100); $('hllist').children[0].querySelector('.hlwho').click();" % json.dumps(rows))
    page.js("$('hlwho').querySelector('.hlwno').click();").check("[$('hlwho'), $('pHeard').hidden]")
    page.js("$('hllist').children[0].querySelector('.hlwho').click(); key('Escape', $('hlwho'));").check("[$('hlwho'), $('pHeard').hidden]")
    page.js("key('Escape');").check("$('pHeard').hidden")
    assert page.run() == [[None, False], [None, False], True]


def test_a_failed_save_says_why_and_keeps_the_popover(tmp_path):
    page, rows = with_names(tmp_path)
    page.js("globalThis.nameFail = true; rowsNow.push(...%s); $('heardrow').click(); await advance(100); $('hllist').children[0].querySelector('.hlwho').click();" % json.dumps(rows))
    page.js("$('hlwho').querySelector('.hlchipn').click(); const i = $('hlwho').querySelector('.hlwin'); i.value = 'Bo'; i.dispatchEvent(new ShimEvent('input', {bubbles: true})); $('hlwho').querySelector('.hlwsave').click(); await advance(300);")
    page.check("[!!$('hlwho'), $('hlwho').querySelector('.hlwerr').textContent, $('hlwho').querySelector('.hlwerr').hidden]")
    assert page.run() == [[True, "The name was not saved: call ended", False]]


def test_a_past_note_shows_the_names_and_has_no_popover(tmp_path):
    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "Hi", "state": "ended", "ended": "ended from the page", "session": "s", "attach": "x", "has_prompt": False}
    body = {"note": note, "entries": [], "field": "", "prompt": "", "text": ""}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="Hi")
    before = (STUB + NAMES_STUB + "namesNow = {'Speaker 2': 'Ana'}; const f2 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? respond(" + json.dumps(body) + ") : f2(p, o);")
    page = CallPage(html, states[:1], before=before)
    page.js("rowsNow.push(...%s); await advance(1500); $('heardnote').click(); await advance(100);" % json.dumps([dict(ROWS[0], speaker="Speaker 2")]))
    page.check("[$('hllist').children[0].querySelector('.hlwn').textContent, $('hllist').children[0].querySelector('.hlwho').localName]")
    assert page.run() == [["Ana", "span"]]


def test_the_assistants_rows_carry_its_name(tmp_path):
    page, rows = with_names(tmp_path)
    page.js("rowsNow.push(...%s); $('heardrow').click(); await advance(100);" % json.dumps([ROWS[4]]))
    page.check("[$('hllist').children[0].querySelector('.hlwn').textContent, $('hllist').children[0].querySelector('.hlwho').localName]")
    assert page.run() == [["Claude", "span"]]


def test_a_note_made_on_the_page_gets_the_log_row_with_its_first_view(tmp_path):
    # the X7, 12 December 2026: a note started from Talk's plain address had no Listening log until a reload
    _, _, page = page_of(tmp_path)
    page.js("CFG.token = ''; CFG.readonly = false; heardOnView();").check("[$('heardrow').hidden, $('heardnote').hidden]")
    page.js("CFG.token = 'tok'; heardOnView();").check("[$('heardrow').hidden, $('heardnote').hidden]")
    assert page.run() == [[True, True], [False, True]]


def test_a_call_has_its_log_in_the_tools_sheet_and_a_past_note_or_an_ended_call_in_its_bar(tmp_path):
    html, _ = served(tmp_path, [])
    assert html.index('id="pTools"') < html.index('id="heardrow"') < html.index('id="pill"')   # the row is behind +
    assert html.index('id="notebar"') < html.index('id="heardnote"')
    _, _, page = page_of(tmp_path)
    page.check("[$('heardrow').hidden, $('heardnote').hidden, $('heardrow').closest('#pTools') !== null, $('heardnote').closest('.notebar') !== null]")
    page.js("view = {...view, ended: 'over'}; heardOnView();").check("[$('heardrow').hidden, $('heardnote').hidden]")
    page.js("$('heardnote').click(); await advance(100);").check("[$('pHeard').hidden, $('heardnote').getAttribute('aria-expanded')]")
    assert page.run() == [[False, True, True, True], [False, False], [False, "true"]]
