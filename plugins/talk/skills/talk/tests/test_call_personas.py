"""Who answers a note, on the call page (call-dictate.js, call-i18n.js, call-shell.js): the list of rows (Claude first, a tick on the picked one) of the Start page before a note
exists, the persona the first press sends, the chip beside the title, a persona's sources and what it kept under its answer, and the
page's words saying the persona's name where they say Claude. Run under node on the page's own scripts (call_page.py)."""
import copy

from call_page import CallPage, needs_node, served
from test_call_dictate import SERVER, idle_page, with_cfg

pytestmark = needs_node

GUIDE = {"id": "guide", "name": "Guide", "about": "Knows the walking routes.", "holds": "Has read 12 pages.", "placeholder": "Ask Guide",
         "available": True, "why": ""}
GHOST = {"id": "ghost", "name": "Ghost", "about": "", "holds": "", "placeholder": "", "available": False, "why": "its service is not running"}
ROWS_JS = "[...$('startwho').querySelectorAll('.srow')]"
ROWS = ROWS_JS
WHO = ROWS + ".map(b => [b.querySelector('.stext').children[0].textContent, b.getAttribute('aria-checked'), b.getAttribute('aria-disabled')])"
LINES = ROWS + ".map(b => b.querySelector('.stext').children[1].textContent)"
YOU = {"id": 0, "who": "you", "text": "which way", "at": 1.0, "typed": True}
# /api/start answers with the persona the body named, as the server does
STARTS = SERVER.replace("floor_n: 7}", "floor_n: 7, persona: JSON.parse(o.body).persona ? {id: 'guide', name: 'Guide'} : null}")


def idle(tmp_path, **cfg):
    html, states = served(tmp_path, [])
    html = with_cfg(html, idle=True, kind="dictated", token="", call="", topic="New session", **cfg)
    return CallPage(html, states[:1]).js(STARTS)


def persona_page(tmp_path, entries, **view):
    html, states = served(tmp_path, [])
    state = copy.deepcopy(states[0])
    state.update(entries=entries, v="2." + str(len(entries)), persona={"id": "guide", "name": "Guide"}, **view)
    return CallPage(with_cfg(html, kind="talked", selfAnswered=True, personaOf={"id": "guide", "name": "Guide"}), [state])


def answer(i, text, **extra):
    return {"id": i, "who": "claude", "text": text, "at": 2.0 + i, "speech": "skipped", "audio": None, "words": [], "cues": [], **extra}


def test_with_no_persona_set_up_and_one_machine_the_page_has_no_start_section_and_no_chip(tmp_path):
    page = idle_page(tmp_path).js("await advance(500);")
    page.check("[$('start').hidden, $('startwho').children.length, $('startwheresec').hidden, $('pchip').hidden, $('text').placeholder]")
    page.check("$('app').hasAttribute('data-start')")
    assert page.run() == [[True, 0, True, True, "Message"], False]


def test_the_list_offers_claude_first_and_ticked_then_each_persona_and_one_that_cannot_answer_is_off_with_its_reason(tmp_path):
    page = idle(tmp_path, personas=[GUIDE, GHOST]).js("await advance(500);")
    page.check(f"[$('start').hidden, {WHO}, {LINES}, $('pchip').hidden, $('text').placeholder, {ROWS}.map(b => !!b.querySelector('.sart'))]")
    page.check(f"[$('startwho').getAttribute('role'), {ROWS}.map(b => b.getAttribute('role'))]")
    page.js(ROWS_JS + "[2].click(); await advance(200);").check(f"[pickedPersona, {WHO}[2]]")
    shown, roles, off = page.run()
    assert shown == [False, [["Claude", "true", None], ["Guide", "false", None], ["Ghost", "false", "true"]],
                     ["Reads code, runs tools, does the work", "Knows the walking routes", "Cannot answer now: its service is not running"],
                     True, "Message", [True, True, True]]   # each row has Claude's mark or the persona's picture
    assert roles == ["radiogroup", ["radio", "radio", "radio"]]
    assert off == ["", ["Ghost", "false", "true"]]   # a press on a persona that cannot answer chooses nothing


def test_choosing_a_persona_says_who_it_is_names_the_field_and_the_first_send_makes_the_note_with_it(tmp_path):
    page = idle(tmp_path, personas=[GUIDE]).js("await advance(500); " + ROWS_JS + "[1].click(); await advance(200);")
    page.check(f"[{WHO}, {LINES}[1], $('pchip').hidden, $('pchip').textContent, $('text').placeholder, starts.length]")
    page.js("$('text').value = 'which way'; $('text').dispatchEvent(new ShimEvent('input')); await advance(100);").check("[$('acts').hidden, $('actrefine').hidden]")
    page.js("$('actsend').click(); await advance(2000);")
    page.check("[starts.map(s => s.body.persona), $('start').hidden, $('app').hasAttribute('data-start'), $('pchip').hidden, $('pchip').textContent, $('text').placeholder]")
    chosen, acts, sent = page.run()
    assert chosen == [[["Claude", "false", None], ["Guide", "true", None]], "Knows the walking routes",   # one line under the name: what it is
                      False, "Guide", "Ask Guide", 0]   # choosing starts nothing
    assert acts == [False, True]   # Copy and Send; Refine is Claude's
    assert sent == [["guide"], True, False, False, "Guide", "Ask Guide"]   # the Start section is gone once the note exists


def test_a_plain_page_sends_no_persona_and_the_choice_can_go_back_to_claude(tmp_path):
    page = idle(tmp_path, personas=[GUIDE]).js("await advance(500); const b = () => " + ROWS_JS + "; b()[1].click(); await advance(100); b()[0].click(); await advance(100);")
    page.check("[pickedPersona, $('pchip').hidden, " + WHO + "[0][1], $('text').placeholder]")
    page.js("$('text').value = 'buy milk'; $('text').dispatchEvent(new ShimEvent('input')); $('actsend').click(); await advance(2000);")
    page.check("[starts.map(s => 'persona' in s.body), $('pchip').hidden, $('actrefine').hidden]")
    assert page.run() == [["", True, "true", "Message"], [[False], True, False]]


def test_an_address_that_names_a_persona_opens_the_page_on_it_and_one_that_names_none_says_so_and_stays_on_claude(tmp_path):
    chosen = idle(tmp_path, personas=[GUIDE], persona="guide").js("await advance(500);").check(f"[pickedPersona, {WHO}[1], $('text').placeholder]")
    down = idle(tmp_path, personas=[GHOST], persona="ghost").js("await advance(500);").check(f"[pickedPersona, {LINES}[1], {WHO}[1]]")
    missing = idle(tmp_path, personaMissing="nobody").js("await advance(500);").check("[pickedPersona, $('note').textContent, $('start').hidden]")
    assert chosen.run() == [["guide", ["Guide", "true", None], "Ask Guide"]]
    assert down.run() == [["", "Cannot answer now: its service is not running", ["Ghost", "false", "true"]]]
    assert missing.run() == [["", "No persona “nobody” is set up here, so Claude answers this session.", True]]   # nothing to choose: no Start section


def test_a_personas_answer_shows_its_sources_as_links_and_what_it_kept_and_never_a_link_that_is_not_http(tmp_path):
    sources = [{"title": "Route 4", "kind": "page", "detail": "v3", "url": "https://example.org/routes/4"},
               {"title": "Bad", "kind": "page", "url": "javascript:alert(1)"}]
    page = persona_page(tmp_path, [YOU, answer(1, "Take route 4.", sources=sources, stored=[{"id": "21", "kind": "note", "title": "t"}])])
    page.js("await advance(1500);")
    page.check("[...document.querySelectorAll('#turns .srcs a')].map(a => [a.textContent, a.href, a.target, a.rel])")
    page.check("[...document.querySelectorAll('#turns .kept')].map(p => p.textContent)")
    page.check("[$('pchip').hidden, $('pchip').textContent, $('start').hidden, $('text').placeholder, $('attachbtn').hidden]")
    links, kept, head = page.run()
    assert links == [["Route 4page, v3", "https://example.org/routes/4", "_blank", "noopener noreferrer"]]
    assert kept == ["Kept in Guide's memory as note 21."]
    assert head == [False, "Guide", True, "Ask Guide", True]


def test_the_pages_words_say_the_personas_name_where_they_say_claude_in_english_and_in_greek(tmp_path):
    page = persona_page(tmp_path, [YOU]).js("await advance(1500);")
    keys = ["w.title.working", "w.title.silent", "w.replaced", "ask.name", "q.read", "w.late", "who.claude", "note.noattach"]
    page.check("%s.map(k => t(k))" % keys)
    page.js("uiLang = 'el';").check("%s.map(k => t(k))" % keys[:5])
    page.check("t('hf.sendfail', {why: 'Claude'})")   # the person's own words are never changed
    en, el, own = page.run()
    assert en == ["Guide is working", "Guide has gone quiet", "Replaced. Guide will answer this one.", "Guide asks", "Read by Guide",
                  "Too late: Guide already answered it.", "Claude", "No Claude session answers this note."]
    assert el == ["Guide εργάζεται", "Guide έχει σιωπήσει", "Αντικαταστάθηκε. Guide θα απαντήσει σε αυτή.", "Guide ρωτά", "Το διάβασε Guide"]
    assert own.endswith("Claude")
    plain = idle_page(tmp_path).js("await advance(300);").check("[t('w.title.working'), t('ph.talk')]")
    assert plain.run() == [["Claude is working", "Message"]]


def test_a_past_note_a_persona_answered_shows_its_chip_and_no_row(tmp_path):
    import json

    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "which way", "state": "ended", "ended": "closed", "session": None,
            "attach": None, "has_prompt": False, "persona": {"id": "guide", "name": "Guide"}}
    body = {"note": note, "entries": [YOU, answer(1, "Take route 4.")], "field": "", "prompt": "", "text": ""}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="which way", personas=[GUIDE])
    page = CallPage(html, states[:1], before="const fr = globalThis.fetch; globalThis.fetch = async (p, o = {}) =>"
                    " String(p).startsWith('/api/notes/') ? respond(" + json.dumps(body) + ") : fr(p, o);")
    page.js("await advance(1500);").check("[$('pchip').hidden, $('pchip').textContent, $('start').hidden]")
    assert page.run() == [[False, "Guide", True]]
