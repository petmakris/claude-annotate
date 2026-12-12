"""A find on the stage (attention.js) answered by the person: the stage posts stage:found or stage:gaveup and the call
page sends it as the person's turn, as a typed turn goes, leaving words already in the field where they were."""
from call_page import CallPage, needs_node, served

pytestmark = needs_node

SAYS = "sentTo.filter(s => s[0] === '/api/say').map(s => s[1].text)"


def test_a_part_found_on_the_stage_is_sent_as_the_persons_turn_with_its_try(tmp_path):
    html, states = served(tmp_path, ["Here it is."], seconds=4.0)
    page = CallPage(html, states, seconds=4.0).js("await serve(1);")
    page.js("fromStage({ type: 'stage:found', view: 'tour', key: 'node:mcp', name: 'wp-knowledge MCP', tries: 2 }); await advance(200);").check(SAYS)
    page.js("fromStage({ type: 'stage:found', view: 'tour', key: 'node:hooks', name: '8 hooks', tries: 1 }); await advance(200);").check(SAYS)
    page.js("fromStage({ type: 'stage:gaveup', view: 'tour', q: 'Find the door.' }); await advance(200);").check(SAYS)
    assert page.run()[-1] == ["Found it: wp-knowledge MCP (try 2)", "Found it: 8 hooks (first try)", "Gave up on: Find the door."]


def test_words_the_person_was_typing_stay_in_the_field_after_a_find_is_sent(tmp_path):
    html, states = served(tmp_path, ["Here it is."], seconds=4.0)
    page = CallPage(html, states, seconds=4.0).js("await serve(1); $('text').value = 'half a question';")
    page.js("fromStage({ type: 'stage:found', view: 't', key: 'row#3', name: 'Third row', tries: 1 }); await advance(200);")
    page.check(f"[{SAYS}, $('text').value]")
    assert page.run() == [[["Found it: Third row (first try)"], "half a question"]]
