"""Meeting on the call page (call-meeting.js, call-handsfree.js): the way hands-free listens is picked under its switch and told to the
server, a meeting has no dark cover but the green line, the notes stand on the stage, the lines heard stand between the turns, a meeting
question says when it was asked, a meeting answer's voice waits for its release and stops at a sentence's end when the room talks, and
only me shows what the server held back. Run under node on the page's own scripts (call_page.py)."""
from call_page import CallPage, needs_node, served
from test_call_handsfree import switch_page

pytestmark = needs_node

NOW = 1_800_000_000   # a meeting's seconds, whatever the clock says
MEETING = ("{on: true, paused: false, name: 'Claude', since: serverNow() - 26 * 60, open: false, ears: {ok: true, why: '', level: 0.1},"
           " notes: [{at: %d, text: 'Drift will be shown in percent.'}, {at: %d, text: 'The buffer is 3%%.'}],"
           " heard: [{id: 1, at: %d, text: 'so for the closed mandates'}, {id: 2, at: %d, text: 'ok then 3'}]}" % (NOW, NOW + 600, NOW + 10, NOW + 400))


def posts(page, path):
    return page.check("sentTo.filter(s => s[0].split('?')[0] === %r).map(s => s[1])" % path)


def test_the_choice_is_under_the_switch_only_while_it_is_on_and_says_only_me_first(tmp_path):
    page = switch_page(tmp_path)
    page.check("[$('hfsub').hidden]")
    page.js("$('handsfree').click(); await advance(300);")
    page.check("[$('hfsub').hidden, $('hfm-only_me').getAttribute('aria-pressed'), $('hfm-meeting').getAttribute('aria-pressed'), $('hfcap').textContent, !!live]")
    posts(page, "/api/handsfree")
    assert page.run() == [[True], [False, "true", "false", "Only your microphone listens. Claude answers what you say and holds back what was not meant for it.", True],
                          [{"on": True, "mode": "only_me"}]]


def test_meeting_closes_the_pages_microphone_tells_the_server_and_has_no_cover_but_the_green_line(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300); $('hfm-meeting').click(); await advance(300);")
    page.check("[hf.mode, !!live, $('hfcover').hidden, $('hfline').hidden, $('hflines').textContent, $('hfm-meeting').getAttribute('aria-pressed'), endMode, talkMode]")
    page.check("$('hfcap').textContent")
    page.js("$('hfm-only_me').click(); await advance(300);").check("[hf.mode, !!live, $('hfcover').hidden, $('hfline').hidden]")
    page.js("$('hfm-meeting').click(); await advance(300); $('hfstop').click(); await advance(300);").check("[!!hf, $('hfline').hidden]")
    posts(page, "/api/handsfree")
    meeting, cap, back, stopped, sent = page.run()
    assert meeting == ["meeting", False, True, False, "Meeting · answers to “Claude” · 0 min", "true", "manual", "manual"]
    assert cap.startswith("The Mac listens to the room and the call. Claude keeps notes")
    assert back == ["only_me", True, False, False]
    assert stopped == [False, True]
    assert sent == [{"on": True, "mode": "only_me"}, {"on": True, "mode": "meeting"}, {"on": True, "mode": "only_me"}, {"on": True, "mode": "meeting"}, {"on": False, "mode": "meeting"}]


def test_a_meeting_the_server_refuses_stays_only_me_and_says_why_with_try_again(tmp_path):
    page = switch_page(tmp_path).js(
        "const f1 = globalThis.fetch; globalThis.fetch = async (p, o = {}) => (String(p) === '/api/handsfree' && o.body && JSON.parse(o.body).mode === 'meeting'"
        " ? {ok: false, status: 503, json: async () => ({error: 'Screen recording is not allowed for Talk.'})} : f1(p, o));")
    page.js("$('handsfree').click(); await advance(300); $('hfm-meeting').click(); await advance(300);")
    page.check("[hf.mode, !!live, $('notetext').textContent, $('notefix').textContent, $('hfm-only_me').getAttribute('aria-pressed')]")
    assert page.run() == [["only_me", True, "Meeting did not start. Screen recording is not allowed for Talk.", "Try again", "true"]]


def test_the_notes_the_green_line_and_the_lines_heard_follow_the_state_and_a_question_says_when_it_was_asked(tmp_path):
    html, states = served(tmp_path, ["About the buffer: two numbers came up."])
    q = {"id": 5, "who": "you", "text": "Claude, what buffer?", "at": NOW + 200, "asked_at": NOW + 200}
    page = CallPage(html, states, start=1)
    page.js("$('topic').textContent = 'Grooming';")
    page.js("globalThis.q0 = () => (%s); " % __import__("json").dumps(q) + "const a = view.entries.find(e => e.who === 'claude'); a.at = %d; a.sources = [{title: 'From this meeting · 09:08', kind: 'meeting'}, {title: 'Docs', url: 'https://x.test/d'}];"
            " view = {...view, entries: [q0(), a], meeting: %s}; paintAll(); await advance(50);" % (NOW + 210, MEETING))
    page.check("[$('mnotes').hidden, $('mnotes').querySelector('h2').textContent, $('mnotes').querySelector('.ms').textContent, [...$('mnotes').querySelectorAll('li')].map(l => l.lastChild.textContent), $('mnotes').querySelectorAll('li.new').length]")
    page.check("[...$('turns').children].map(c => c.className)")
    page.check("[...$('turns').querySelectorAll('.heard')].map(h => h.lastChild.textContent)")
    page.check("[$('turns').querySelector('.qwho').textContent.startsWith('Asked at '), $('turns').querySelectorAll('.ticks').length]")
    page.check("[[...$('turns').querySelectorAll('.srcs .chip')].map(c => c.textContent), [...$('turns').querySelectorAll('.srcs a')].map(c => c.textContent), $('empty').hidden]")
    page.check("[$('hfline').hidden, $('hflines').textContent, $('app').hasAttribute('data-handsfree'), $('hfcover').hidden, $('pill').hidden]")
    page.js("view = {...view, meeting: {...view.meeting, paused: true}}; paintAll();").check("$('mnotes').querySelector('.ms').textContent")
    page.js("view = {...view, meeting: {...view.meeting, on: false}}; paintAll();").check("[$('mnotes').hidden, $('hfline').hidden]")
    notes, kids, heard, asked, srcs, line, paused, off = page.run()
    assert notes[0] is False and notes[1] == "Grooming" and notes[2] == "Claude is listening · 26 min"
    assert notes[3] == ["Drift will be shown in percent.", "The buffer is 3%."] and notes[4] == 1
    assert kids[0] == "heardgrp" and kids[1] == "turn" and len(kids) == 4
    assert heard == ["so for the closed mandates", "ok then 3"]
    assert asked == [True, 0]
    assert srcs == [["From this meeting · 09:08"], ["Docs"], True]
    assert line[0] is False and line[1] == "Meeting · answers to “Claude” · 26 min" and line[2:4] == [True, True]
    assert paused == "Paused · 26 min"
    assert off == [True, True]


def test_a_meeting_answer_waits_for_its_release_and_a_yield_stops_the_voice_at_the_end_of_the_sentence(tmp_path):
    html, states = served(tmp_path, ["First sentence here. Second sentence here."], seconds=8.0)
    page = CallPage(html, states, seconds=8.0)
    page.js("const id = STATES[1].entries.find(e => e.who === 'claude').id; globalThis.aid = id; STATES[1] = {...STATES[1], v: 'a', release: {[id]: false}}; await serve(1);")
    page.check("[audio.paused, !current, view.entries.filter(e => e.who === 'claude').length, $('turns').querySelectorAll('.a').length]")
    page.js("STATES[1] = {...STATES[1], v: 'b', release: {[aid]: true}}; await serve(1);")
    page.check("[audio.paused, !!current]")
    page.js("await playTo(1); STATES[1] = {...STATES[1], v: 'c', yield: true}; await serve(1); await playOn(7);")
    page.check("[audio.paused, audio.currentTime > 1 && audio.currentTime < 7, hfSentenceOf(current, 0)]")
    page.js("const stopped = audio.currentTime; globalThis.stoppedAt = stopped; STATES[1] = {...STATES[1], v: 'd', yield: false}; await serve(1);")
    page.check("[audio.paused, audio.currentTime === stoppedAt]")
    held, released, yielded, resumed = page.run()
    assert held == [True, True, 1, 1]
    assert released[0] is False and released[1] is True
    assert yielded[0] is True and yielded[1] is True
    assert resumed[0] is False


def test_only_me_sends_hf_with_each_live_listen_and_the_cover_shows_the_newest_held_words_with_send_it_anyway(tmp_path):
    page = switch_page(tmp_path, stored={"hfCover": True})
    page.js("$('handsfree').click(); await advance(300);")
    page.js("view = {...view, held: [{id: 1, at: 1, text: 'old words'}, {id: 2, at: 5, text: 'Are you using this bench?'}]}; paintAll();")
    page.check("[$('hfheld').hidden, $('hfheldt').textContent, $('hfsend').textContent, $('hfcover').hidden]")
    page.js("$('hfsend').click(); await advance(300);")
    posts(page, "/api/held/send")
    page.js("view = {...view, held: []}; paintAll();").check("$('hfheld').hidden")
    page.js("$('hfm-meeting').click(); await advance(300); view = {...view, held: [{id: 3, at: 9, text: 'x'}]}; paintAll();").check("[$('hfcover').hidden]")
    shown, sent, gone, meeting = page.run()
    assert shown == [False, "“Are you using this bench?”", "Send it anyway", False]
    assert sent == [{"id": 2}]
    assert gone is True and meeting == [True]


def test_the_page_never_starts_a_meeting_by_itself_and_ends_with_the_server_s_meeting(tmp_path):
    page = switch_page(tmp_path).js("await advance(5000);")
    posts(page, "/api/handsfree")
    page.js("$('handsfree').click(); await advance(300); $('hfm-meeting').click(); await advance(300);")
    page.js("view = {...view, meeting: {on: true, notes: [], heard: [], since: serverNow()}}; paintAll();")
    page.js("view = {...view, meeting: {on: false, notes: [], heard: [], ears: {ok: false, why: 'The ears stopped.'}}}; paintAll(); await advance(50);")
    page.check("[!!hf, $('note').textContent]")
    none, ended = page.run()
    assert none == []
    assert ended[0] is False and "The ears stopped." in ended[1]
