"""The Start page of the call page (call-dictate.js, call-machines.js): before a note exists the conversation says "Start a session" with
who answers (Claude first, a tick on the picked one, five assistants folded into one row) and, with two machines, where it runs (two
tiles; an asleep machine cannot be picked). What is picked goes with the first press. Run under node on the page's own scripts."""
import json
import re

from call_page import CallPage, needs_node, served
from test_call_dictate import SERVER, with_cfg

pytestmark = needs_node

MAIN = {"name": "main", "here": True, "up": True}
LAPTOP = {"name": "laptop", "here": False, "up": True}
GUIDE = {"id": "guide", "name": "Guide", "about": "Knows the walking routes.", "holds": "", "placeholder": "Ask Guide", "available": True, "why": ""}
PERSONAS = [dict(GUIDE, id=f"p{i}", name=f"Persona {i}") for i in range(1, 5)]
ROWS = "[...$('startwho').querySelectorAll('.srow')]"
TILES = "[...$('startwhere').querySelectorAll('.tile')]"
WHO = ROWS + ".map(b => [b.querySelector('.stext').children[0].textContent, b.getAttribute('aria-checked'), b.getAttribute('aria-disabled')])"
WHERE = TILES + ".map(b => [b.dataset.machine, b.getAttribute('aria-checked'), b.getAttribute('aria-disabled'), b.textContent])"


def asking(machines):
    """The server's /api/machines: a list, or a status (404 for a server that has no such route)."""
    if isinstance(machines, int):
        answer = "{ok: false, status: %d, json: async () => ({})}" % machines
    else:
        answer = "respond(%s)" % json.dumps({"machines": machines})
    return ("const fm = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p) === '/api/machines'"
            " ? (sentTo.push([String(p), null]), %s) : fm(p, o);" % answer)


def start_page(tmp_path, machines=None, personas=(), **cfg):
    html, states = served(tmp_path, [])
    html = with_cfg(html, idle=True, kind="dictated", token="", call="", topic="New session", personas=list(personas), **cfg)
    return CallPage(html, states[:1], before=asking(machines if machines is not None else [MAIN])).js(SERVER + "await advance(500);")


def send(page, words="plan the garden"):
    return page.js(f"$('text').value = {json.dumps(words)}; $('text').dispatchEvent(new ShimEvent('input')); $('actsend').click(); await advance(2000);")


def test_the_start_page_offers_claude_first_with_a_tick_and_each_persona_with_its_line(tmp_path):
    page = start_page(tmp_path, personas=[GUIDE])
    page.check("[$('start').hidden, $('app').hasAttribute('data-start'), $('start').querySelector('h2').textContent]")
    page.check(WHO)
    page.check(ROWS + ".map(b => b.querySelector('.stext').children[1].textContent)")
    page.check(ROWS + ".map(b => [!!b.querySelector('.sart'), !!b.querySelector('.stick')])")
    page.check("[$('startwheresec').hidden, $('startwhere').children.length]")
    shown, who, lines, art, where = page.run()
    assert shown == [False, True, "Start a session"]
    assert who == [["Claude", "true", None], ["Guide", "false", None]]
    assert lines == ["Reads code, runs tools, does the work", "Knows the walking routes"]
    assert art == [[True, True], [True, True]]
    assert where == [True, 0]   # one machine: nothing to choose


def test_picking_a_persona_ticks_it_and_the_first_send_names_it_in_start(tmp_path):
    page = start_page(tmp_path, personas=[GUIDE])
    page.js(ROWS + "[1].click(); await advance(100);").check(WHO)
    send(page).check("[starts.map(s => s.body.persona), $('start').hidden, $('pchip').textContent]")
    ticked, sent = page.run()
    assert ticked == [["Claude", "false", None], ["Guide", "true", None]]
    assert sent == [["guide"], True, "Guide"]


def test_a_persona_that_cannot_answer_is_off_with_its_reason_as_its_line_and_cannot_be_picked(tmp_path):
    ghost = {"id": "ghost", "name": "Ghost", "about": "", "holds": "", "placeholder": "", "available": False, "why": "its service is not running"}
    page = start_page(tmp_path, personas=[GUIDE, ghost])
    page.js(ROWS + "[2].click(); await advance(100);").check("[pickedPersona, " + WHO + "[2], " + ROWS + "[2].querySelector('.stext').children[1].textContent]")
    assert page.run() == [["", ["Ghost", "false", "true"], "Cannot answer now: its service is not running"]]


def test_with_two_machines_the_tiles_show_and_the_pick_is_sent_as_machine(tmp_path):
    page = start_page(tmp_path, [MAIN, LAPTOP])
    page.check("[$('startwheresec').hidden, $('start').hidden]")
    page.check(WHERE)
    page.js(TILES + "[1].click(); await advance(100);").check(WHERE)
    send(page).check("[starts.map(s => s.body.machine), CFG.machine, $('start').hidden, $('mchip').textContent]")
    shown, first, picked, sent = page.run()
    assert shown == [False, False]   # two machines are a reason for the Start section even with Claude alone
    assert [r[:3] for r in first] == [["main", "true", None], ["laptop", "false", None]]
    assert [r[:3] for r in picked] == [["main", "false", None], ["laptop", "true", None]]
    assert sent == [["laptop"], "laptop", True, "laptop"]


def test_without_a_pick_the_note_runs_on_this_machine(tmp_path):
    page = start_page(tmp_path, [MAIN, LAPTOP])
    send(page).check("starts.map(s => s.body.machine)")
    assert page.run() == [["main"]]


def test_with_one_machine_or_a_server_that_has_no_such_route_there_is_no_machine_section_and_no_machine_in_the_body(tmp_path):
    for machines in ([MAIN], 404, []):
        page = start_page(tmp_path, machines, personas=[GUIDE])
        page.check("[$('startwheresec').hidden, $('startwhere').children.length, twoMachines()]")
        send(page).check("starts.map(s => 'machine' in s.body)")
        assert page.run() == [[True, 0, False], [False]], machines


def test_an_asleep_machines_tile_cannot_be_picked_and_the_default_is_the_machine_that_is_up(tmp_path):
    asleep = dict(LAPTOP, up=False)
    page = start_page(tmp_path, [MAIN, asleep])
    page.js(TILES + "[1].click(); await advance(100);").check("[pickedMachine, machineChoice()]")
    page.check(WHERE)
    send(page).check("starts.map(s => s.body.machine)")
    chosen, where, sent = page.run()
    assert chosen == ["", "main"]
    assert [r[:3] for r in where] == [["main", "true", None], ["laptop", "false", "true"]] and "Asleep" in where[1][3]
    assert sent == ["main"]
    # this machine itself down (a gateway page open while it sleeps): the one that is up is the default
    other = start_page(tmp_path, [dict(MAIN, up=False), LAPTOP]).check("[machineChoice(), machineDefault()]")
    assert other.run() == [["laptop", "laptop"]]


def test_a_503_from_start_marks_that_machine_asleep_and_the_next_press_goes_to_the_machine_that_is_up(tmp_path):
    page = start_page(tmp_path, [MAIN, LAPTOP])
    page.js("const fs = globalThis.fetch; globalThis.fetch = async (p, o = {}) => (String(p) === '/api/start' && JSON.parse(o.body).machine === 'laptop')"
            " ? (starts.push({body: JSON.parse(o.body)}), {ok: false, status: 503, json: async () => ({error: 'laptop is asleep'})}) : fs(p, o);")
    page.js(TILES + "[1].click(); await advance(100);").check("pickedMachine")
    send(page).check("[starts.map(s => s.body.machine), CFG.token, machines.map(m => [m.name, m.up]), pickedMachine, machineChoice()]")
    page.check(WHERE)
    page.check("$('start').hidden")
    send(page, "again").check("[starts.map(s => s.body.machine), !!CFG.token]")
    picked, first, where, hidden, second = page.run()
    assert picked == "laptop"
    assert first == [["laptop"], "", [["main", True], ["laptop", False]], "", "main"]
    assert [r[:3] for r in where] == [["main", "true", None], ["laptop", "false", "true"]] and hidden is False
    assert second == [["laptop", "main"], True]


def test_five_assistants_fold_into_one_row_that_opens_on_click_and_fewer_do_not(tmp_path):
    four = start_page(tmp_path, personas=PERSONAS[:3]).check(ROWS + ".length")
    assert four.run() == [4]
    page = start_page(tmp_path, personas=PERSONAS)
    page.check("[" + ROWS + ".length, $('startwho').classList.contains('folded'), $('startwho').getAttribute('role'), $('startwho').children[0].className, $('startwho').children[0].getAttribute('aria-expanded'), $('startwho').textContent]")
    page.js("$('startwho').children[0].click(); await advance(100);")
    page.check("[" + ROWS + ".length, $('startwho').classList.contains('folded'), $('startwho').getAttribute('role')]")
    page.js(ROWS + "[3].click(); await advance(100);").check("[pickedPersona, " + ROWS + ".length, $('startwho').classList.contains('folded')]")
    folded, opened, picked = page.run()
    assert folded[:5] == [1, True, "group", "srow fold", "false"] and "Claude" in folded[5] and "5 assistants" in folded[5]
    assert opened == [5, False, "radiogroup"]
    assert picked == ["p3", 1, True]   # picking closes the list again, the folded row now names the pick


def test_the_start_section_is_gone_once_the_note_exists_and_a_past_note_never_has_it(tmp_path):
    page = start_page(tmp_path, [MAIN, LAPTOP], personas=[GUIDE])
    send(page).check("[$('start').hidden, $('app').hasAttribute('data-start'), $('startwho').children.length, $('startwhere').children.length]")
    assert page.run() == [[True, False, 0, 0]]
    html, states = served(tmp_path, [])
    note = {"id": "n1", "kind": "talked", "title": "T", "first_words": "Hi", "state": "ended", "ended": "closed", "session": None, "attach": None, "has_prompt": False}
    body = {"note": note, "entries": [], "field": "", "prompt": "", "text": ""}
    html = with_cfg(html, readonly=True, kind="talked", token="", call="", note=note, topic="x", personas=[GUIDE])
    reads = "const fr = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p).startsWith('/api/notes/') ? respond(" + json.dumps(body) + ") : fr(p, o);"
    past = CallPage(html, states[:1], before=asking([MAIN, LAPTOP]) + reads).js("await advance(500);").check("[$('start').hidden, $('startwho').children.length]")
    assert past.run() == [[True, 0]]


MANDY = dict(GUIDE, id="mandy", name="Mandy", about="Answers for the team.")


def test_the_assistants_follow_the_machine_picked_and_a_persona_the_other_machine_lacks_is_dropped(tmp_path):
    """A persona is set up on one machine only: the list is the picked machine's, and moving to a machine without the picked
    persona goes back to Claude (12 December 2026: the Mac's Mandy was never offered on main's start page)."""
    page = start_page(tmp_path, [dict(MAIN, personas=[]), dict(LAPTOP, personas=[MANDY])])
    page.check(WHO)
    page.js(TILES + "[1].click(); await advance(100);").check(WHO)
    page.js(ROWS + "[1].click(); await advance(100);").check(WHO)
    page.js(TILES + "[0].click(); await advance(100);").check("[pickedPersona, " + WHO + "]")
    page.js(TILES + "[1].click(); await advance(100);" + ROWS + "[1].click(); await advance(100);")
    send(page).check("[starts.map(s => [s.body.machine, s.body.persona])]")
    on_main, on_laptop, picked, back, sent = page.run()
    assert on_main == [["Claude", "true", None]]
    assert on_laptop == [["Claude", "true", None], ["Mandy", "false", None]]
    assert picked == [["Claude", "false", None], ["Mandy", "true", None]]
    assert back == ["", [["Claude", "true", None]]]
    assert sent == [[["laptop", "mandy"]]]


def test_an_address_naming_the_other_machines_persona_opens_on_that_machine_with_it_and_says_nothing_is_missing(tmp_path):
    page = start_page(tmp_path, [dict(MAIN, personas=[]), dict(LAPTOP, personas=[MANDY])], personaMissing="mandy")
    page.check("[pickedMachine, pickedPersona, " + WHERE + ".map(r => r[1]), " + WHO + ", $('note').hidden || !/mandy/i.test($('notetext').textContent)]")
    assert page.run() == [["laptop", "mandy", ["false", "true"], [["Claude", "false", None], ["Mandy", "true", None]], True]]


def test_with_one_machine_an_address_naming_a_persona_this_server_lacks_still_says_so(tmp_path):
    page = start_page(tmp_path, personaMissing="mandy")
    page.check("[pickedPersona, $('note').hidden, $('notetext').textContent.includes('mandy')]")
    assert page.run() == [["", False, True]]


# ---- the Account choice (12 December 2026): which Claude subscription a new note runs on ----------------------------------------------

def acct(name, percent, full=False, default=False, resets=2e9):
    return {"name": name, "percent": percent, "resets_at": resets, "full": full, "default": default}


THREE = [acct("petros", 53.0), acct("sandy", 6.0, resets=2e9 + 5e5), acct("bondi", 100.0, full=True, default=True)]
ACCT_ROWS = "[...$('startacct').querySelectorAll('.srow')]"
ACCTS = (ACCT_ROWS + ".map(b => [b.dataset.account, b.getAttribute('aria-checked'), b.getAttribute('aria-disabled'),"
         " b.querySelector('.stext').children[1].textContent, b.querySelector('.ameter').dataset.pct, b.querySelector('.amark').textContent])")
ONE_PICK = "starts.map(s => [s.body.machine, s.body.account, s.body.persona])"


def with_accounts(machine, accounts):
    return dict(machine, accounts=accounts)


def test_the_account_section_lists_each_account_with_its_share_of_the_week_and_a_full_one_cannot_be_picked(tmp_path):
    page = start_page(tmp_path, [with_accounts(MAIN, THREE), with_accounts(LAPTOP, [])])
    page.check("[$('startacctsec').hidden, $('startacctsec').querySelector('h3').textContent]")
    page.check(ACCTS)
    page.check("document.body.textContent.includes('$')")
    page.js(ACCT_ROWS + "[2].click(); await advance(100);").check("[pickedAccount, acctChoice()]")
    shown, rows, dollars, after = page.run()
    assert shown == [False, "Account"]
    assert [r[0] for r in rows] == ["petros", "sandy", "bondi"] and [r[4] for r in rows] == ["53", "6", "100"] and [r[5] for r in rows] == ["P", "S", "B"]
    assert re.fullmatch(r"53% used · resets \w{3} \d\d:\d\d", rows[0][3]) and re.fullmatch(r"Full until \w{3} \d\d:\d\d", rows[2][3])
    assert rows[2][2] == "true" and rows[0][2] is None
    assert dollars is False
    assert after == ["", ""]   # a press on the full one does nothing


def test_the_machines_default_account_is_preselected_when_it_has_room_and_the_pick_goes_with_the_note_only(tmp_path):
    rows = [acct("petros", 53.0, default=True), acct("sandy", 6.0), acct("bondi", 100.0, full=True)]
    page = start_page(tmp_path, [with_accounts(MAIN, rows)])
    page.check(ACCTS)
    send(page).check(ONE_PICK)
    page.check("[CFG.token, $('start').hidden, pickedAccount]")
    pre, sent, started = page.run()
    assert [r[1] for r in pre] == ["true", "false", "false"] and sent == [[None, "petros", None]]
    assert started == ["tok-c1", True, ""]
    other = start_page(tmp_path, [with_accounts(MAIN, rows)])
    other.js(ACCT_ROWS + "[1].click(); await advance(100);").check(ACCTS)
    send(other).check(ONE_PICK)
    ticked, sent = other.run()
    assert [r[1] for r in ticked] == ["false", "true", "false"] and sent == [[None, "sandy", None]]
    fresh = start_page(tmp_path, [with_accounts(MAIN, rows)]).check("[pickedAccount, acctChoice()]")
    assert fresh.run() == [["", "petros"]]   # a new page starts from the default again: the pick is never stored


def test_with_no_room_in_the_default_nothing_is_preselected_and_the_first_press_is_refused_with_a_line_until_one_is_picked(tmp_path):
    page = start_page(tmp_path, [with_accounts(MAIN, THREE)])
    page.check(ACCT_ROWS + ".map(b => b.getAttribute('aria-checked'))")
    send(page).check("[starts.length, CFG.token, $('note').hidden, $('notetext').textContent, $('notefix').hidden, $('toast') ? 1 : 0]")
    page.check("[$('start').hidden, !$('text').value]")
    page.js(ACCT_ROWS + "[1].click(); await advance(100);").check("[$('note').hidden, acctChoice()]")
    send(page, "plan the garden").check(ONE_PICK)
    checked, refused, kept, picked, sent = page.run()
    assert checked == ["false", "false", "false"]
    assert refused[:2] == [0, ""] and refused[2] is False and refused[3] == "Pick an account above to start this session." and refused[4] is True
    assert kept == [False, False]   # still the Start page, the words are still in the field
    assert picked == [True, "sandy"] and sent == [[None, "sandy", None]]


def test_the_section_is_there_only_with_more_than_one_account_and_only_while_claude_answers(tmp_path):
    guide = dict(GUIDE)
    one = start_page(tmp_path, [with_accounts(MAIN, [acct("petros", 10.0, default=True)]), LAPTOP], personas=[guide])
    one.check("[$('startacctsec').hidden, $('startacct').children.length]")
    page = start_page(tmp_path, [with_accounts(MAIN, THREE[:2] + [acct("bondi", 1.0, default=True)])], personas=[guide])
    page.check("$('startacctsec').hidden")
    page.js(ROWS + "[1].click(); await advance(100);").check("[$('startacctsec').hidden, $('startacct').children.length]")
    send(page).check(ONE_PICK)
    assert one.run() == [[True, 0]]
    shown, hidden, sent = page.run()
    assert shown is False and hidden == [True, 0] and sent == [[None, None, "guide"]]   # a persona answers: no account is sent


def test_the_accounts_follow_the_machine_picked_and_a_pick_the_other_machine_lacks_is_dropped(tmp_path):
    page = start_page(tmp_path, [with_accounts(MAIN, THREE[:2]), with_accounts(LAPTOP, [acct("petros", 20.0, default=True), acct("mac2", 9.0)])])
    page.js(ACCT_ROWS + "[1].click(); await advance(100);").check("pickedAccount")
    page.js(TILES + "[1].click(); await advance(100);").check("[pickedAccount, " + ACCTS + "]")
    send(page).check(ONE_PICK)
    before, (dropped, rows), sent = page.run()
    assert before == "sandy" and dropped == "" and [r[:2] for r in rows] == [["petros", "true"], ["mac2", "false"]]
    assert sent == [["laptop", "petros", None]]


def test_one_machine_with_several_accounts_still_shows_the_choice(tmp_path):
    page = start_page(tmp_path, [with_accounts(MAIN, THREE[:2])])
    page.check("[$('start').hidden, twoMachines(), $('startwheresec').hidden, $('startacctsec').hidden]")
    assert page.run() == [[False, False, True, False]]


def test_once_the_note_runs_the_header_says_the_account_next_to_the_machine(tmp_path):
    page = start_page(tmp_path, [with_accounts(MAIN, THREE[:2])])
    page.js("const fa = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p) === '/api/start'"
            " ? (starts.push({body: JSON.parse(o.body)}), respond({call: 'c1', token: 'tok-c1', path: '/c/c1', topic: 'New session', voice: 'v1', floor_n: 1, account: 'petros'})) : fa(p, o);")
    page.check("$('mchip').textContent")
    page.js(ACCT_ROWS + "[0].click(); await advance(100);")
    send(page).check("[$('mchip').textContent, $('mchip').hidden, $('start').hidden]")
    before, after = page.run()
    assert after == [before + " · petros", False, True]
