"""The account card of a note (call-dictate.js, board 3 of the account mock-up): when the server says the note's account is full
(`view.account_card`) a card over the field says until when and offers each other account with room as its own button. A press posts
the account's name to /api/account and the header names the new account; nothing is posted by the page itself. Run under node on the
page's own scripts."""
import json

from call_page import CallPage, needs_node, served
from test_call_dictate import with_cfg

pytestmark = needs_node

CARD = {"account": "sandy", "until": 2e9, "why": "limit", "others": [{"name": "petros", "percent": 53.0, "resets_at": 2e9}]}
THREE = dict(CARD, others=[{"name": "petros", "percent": 53.0}, {"name": "dora", "percent": 20.4}])
POSTS = "sentTo.filter(s => s[0] === '/api/account')"
SHOWN = ("[!$('acctcard').hidden, [...$('acctcard').querySelectorAll('.ah, .ab')].map(p => p.textContent), "
         "[...$('acctcard').querySelectorAll('button')].map(b => b.textContent)]")


def page_with(tmp_path, card, reply=None, name="sandy", **stored):
    html, states = served(tmp_path, [])
    page = CallPage(with_cfg(html, machine="main"), states[:1], **({"stored": stored} if stored else {}))
    if reply:
        page.js("const fa = globalThis.fetch; globalThis.fetch = async (p, o = {}) => String(p) === '/api/account'"
                " ? (sentTo.push([String(p), JSON.parse(o.body)]), %s) : fa(p, o);" % reply)
    return page.js("served = {...STATES[0], v: 'card', account_name: %s, account_card: %s, entries: [{id: 0, who: 'you', text: 'Plan the pond', at: Date.now() / 1000}]};"
                   " await advance(2500);" % (json.dumps(name), json.dumps(card)))


def test_a_full_account_shows_the_card_with_one_button_for_the_one_other_account_with_room(tmp_path):
    page = page_with(tmp_path, CARD)
    page.check(SHOWN)
    page.check("[$('acctcard').getAttribute('role'), $('acctcard').parentElement.id, $('thinking').hidden, $('mchip').textContent]")
    shown, (role, parent, thinking_hidden, chip) = page.run()
    assert shown[0] is True and shown[1][0].startswith("sandy is full until ") and shown[1][0].endswith(".")
    assert shown[1][1] == "This session can go on in petros (53% used). Its conversation moves with it."
    assert shown[2] == ["Go on in petros"]
    assert (role, parent, thinking_hidden) == ("group", "foot", True)   # the card replaces "Not picked up"; the words stay in the conversation
    assert chip == "main · sandy"


def test_a_press_posts_the_name_moves_the_header_and_takes_the_card_away(tmp_path):
    page = page_with(tmp_path, CARD, reply="respond({account: 'petros'})")
    page.js("$('acctcard').querySelector('button').click(); await advance(200);")
    page.check(POSTS)
    page.check("[$('acctcard').hidden, $('mchip').textContent, CFG.accountName]")
    posts, state = page.run()
    assert posts == [["/api/account", {"account": "petros"}]] and state == [True, "main · petros", "petros"]


def test_with_several_accounts_with_room_each_is_its_own_button_and_the_one_pressed_is_the_one_posted(tmp_path):
    page = page_with(tmp_path, THREE, reply="respond({account: 'dora'})")
    page.check(SHOWN)
    page.check("[[...$('acctcard').querySelectorAll('.ameter')].map(m => m.dataset.pct)]")
    page.js("[...$('acctcard').querySelectorAll('button')][1].click(); await advance(200);")
    page.check(POSTS)
    shown, bars, posts = page.run()
    assert shown[1][1] == "This session can go on in another account. Its conversation moves with it."
    assert shown[2] == ["PGo on in petros53% used", "DGo on in dora20% used"]   # each row: its letter mark, its line, its bar
    assert bars == [["53", "20"]]
    assert posts == [["/api/account", {"account": "dora"}]]


def test_nothing_is_posted_until_a_button_is_pressed_however_long_the_card_stays(tmp_path):
    page = page_with(tmp_path, CARD, reply="respond({account: 'petros'})")
    page.js("await advance(120000);")
    page.check(POSTS)
    page.check("[!$('acctcard').hidden, CFG.accountName, $('mchip').textContent]")
    posts, state = page.run()
    assert posts == [] and state[0] is True and state[2] == "main · sandy"


def test_a_refused_move_says_why_in_the_card_keeps_the_buttons_and_does_not_change_the_header(tmp_path):
    page = page_with(tmp_path, CARD, reply="{ok: false, status: 409, json: async () => ({error: 'petros is full until Sat 11:00. Pick another account.'})}")
    page.js("$('acctcard').querySelector('button').click(); await advance(200);")
    page.check("[!$('acctcard').hidden, $('acctcard').querySelector('.ae').textContent, $('acctcard').querySelector('button').disabled, $('mchip').textContent]")
    assert page.run() == [[True, "Could not move the session: petros is full until Sat 11:00. Pick another account.", False, "main · sandy"]]


def test_with_no_other_account_with_room_the_card_says_so_and_has_no_button(tmp_path):
    page = page_with(tmp_path, dict(CARD, others=[]))
    page.check(SHOWN)
    shown, = page.run()
    assert shown[1][1] == "No other account has room now. This session waits here." and shown[2] == []


def test_a_note_with_no_card_and_a_finished_note_show_none(tmp_path):
    page = page_with(tmp_path, None)
    page.check("[$('acctcard').hidden, $('acctcard').children.length]")
    ended = page_with(tmp_path, CARD)
    ended.js("served = {...served, v: 'end', ended: 'finished'}; await advance(2500);").check("$('acctcard').hidden")
    assert page.run() == [[True, 0]] and ended.run() == [True]


def test_the_card_speaks_greek_when_the_page_does(tmp_path):
    page = page_with(tmp_path, CARD, language="el")
    page.check(SHOWN)
    shown, = page.run()
    assert shown[1][0].startswith("Ο λογαριασμός sandy είναι γεμάτος μέχρι") and shown[2] == ["Συνέχεια στον petros"]
