"""A note whose Claude account is full offers to go on in another (board 3 of the account mock-up). The card shows when a run fails on
the account's usage limit, and before a run when a fresh reading says the account is full; the person's words stay as the turn. Only
the button (POST /api/account) moves the note: it sets the account, keeps the session, and runs the held turn on the new account.
A persona's note has no account and never shows the card. The real Claude is never run: the test's fake stands in for it."""
import asyncio
import json

import pytest

import talk
import talk_accounts
import talk_answerer as ans
from helpers import run, running_server
from test_accounts import PAGE, answers, machine_command, say, speech_is_ready, until  # noqa: F401
from test_answerer import claude  # noqa: F401

ROWS = [
    {"name": "petros", "config_dir": "/h/.claude", "percent": 53.0, "resets_at": 2e9, "full": False, "default": True, "age": 3},
    {"name": "sandy", "config_dir": "/h/.claude-sandy", "percent": 6.0, "resets_at": 2e9 + 5e5, "full": False, "default": False, "age": 3},
    {"name": "bondi", "config_dir": "/h/.claude-bondi", "percent": 100.0, "resets_at": 2e9, "full": True, "default": False, "age": 3},
    {"name": "dora", "config_dir": "/h/.claude-dora", "percent": 20.0, "resets_at": 2e9, "full": False, "default": False, "age": 3},
]


async def sandy_note(client, server):
    made = await (await client.post("/api/start", json={"account": "sandy"}, headers=PAGE)).json()
    return server.calls[made["call"]], {"X-Talk-Token": made["token"]}


def saved(call):
    """What the note keeps: the snapshot a restarted server loads the note from."""
    return json.loads((talk.DATA_DIR / "notes" / call.id / "state.json").read_text())["note"]


def test_the_limit_words_claude_prints_are_told_from_any_other_failure():
    for text in ("You've hit your limit · resets 3pm", "Claude AI usage limit reached|1760000000", "5-hour limit reached ∙ resets 3pm",
                 "Weekly limit reached"):
        assert ans.hit_limit(text), text
    assert not ans.hit_limit("Not logged in") and not ans.hit_limit("") and not ans.hit_limit("boom: rate of change")
    event = {"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "result": "You've hit your limit", "session_id": "s"}
    assert ans.result_of(event).limit and not ans.result_of({**event, "result": "Not logged in"}).limit
    assert not ans.result_of({"subtype": "success", "result": "I hit your limit of patience", "num_turns": 1}).limit   # a good answer is never an error


def test_a_run_that_fails_on_the_usage_limit_shows_the_card_keeps_the_words_and_runs_nothing_more_by_itself(machine_command, claude, monkeypatch):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            await say(client, headers, "Plan the garden.")
            await until(lambda: answers(call))
            monkeypatch.setenv("FAKE_CLAUDE_LIMIT_DIR", "/h/.claude-sandy")
            await say(client, headers, "And the pond.")
            await until(lambda: call.account_card)
            await asyncio.sleep(0.6)   # nothing is retried or moved by itself
            state = await (await client.get("/api/state", headers=headers)).json()
            return call, state

    call, state = run(go())
    card = state["account_card"]
    assert card["account"] == "sandy" and card["why"] == "limit" and card["until"] == 2e9 + 5e5
    assert [(o["name"], o["percent"]) for o in card["others"]] == [("petros", 53.0), ("dora", 20.0)]   # the full one (bondi) is not offered
    assert "config_dir" not in json.dumps(card)
    assert len(claude.runs()) == 2 and call.account_name == "sandy" and call.account == "/h/.claude-sandy"
    assert [e["text"] for e in call.entries if e["who"] == "you"] == ["Plan the garden.", "And the pond."]   # the words are still the turn
    assert len(answers(call)) == 1 and call.turns.pending_id             # the turn waits: no answer, not dropped
    assert saved(call)["account_card"]["account"] == "sandy"


def test_the_button_switches_the_account_saves_it_resumes_the_same_session_and_runs_the_held_turn(machine_command, claude, monkeypatch):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            await say(client, headers, "Plan the garden.")
            await until(lambda: answers(call))
            session = call.session_id
            monkeypatch.setenv("FAKE_CLAUDE_LIMIT_DIR", "/h/.claude-sandy")
            await say(client, headers, "And the pond.")
            await until(lambda: call.account_card)
            resp = await client.post("/api/account", json={"account": "petros"}, headers=headers)
            body = await resp.json()
            await until(lambda: len(answers(call)) == 2)
            state = await (await client.get("/api/state", headers=headers)).json()
            return call, session, resp.status, body, state

    call, session, status, body, state = run(go())
    assert status == 200 and body == {"account": "petros"}
    assert (call.account, call.account_name, call.account_card) == ("/h/.claude", "petros", None)
    assert state["account_card"] is None and state["account_name"] == "petros"
    last = claude.runs()[-1]
    assert last["account"] == "/h/.claude" and last["argv"][last["argv"].index("--resume") + 1] == session   # the same session, in the new account
    assert last["argv"][-1] == "And the pond." and len(claude.runs()) == 3                                   # the held words, said once
    assert call.session_id == session
    assert saved(call)["account"] == "/h/.claude" and saved(call)["account_name"] == "petros" and saved(call)["account_card"] is None


def test_a_reading_that_says_the_account_is_full_refuses_the_run_before_it_starts_and_the_card_waits_for_the_button(machine_command, claude):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            full = [dict(r, full=True, percent=100.0) if r["name"] == "sandy" else r for r in ROWS]
            machine_command.says(full)   # the next reading is a fresh one, not the 60 s copy
            await say(client, headers, "Plan the garden.")
            await until(lambda: call.account_card)
            await asyncio.sleep(0.4)
            held = (call.account_card, len(claude.runs()), list(call.turns.lines))
            resp = await client.post("/api/account", json={"account": "sandy"}, headers=headers)   # a full one is not taken
            refused = resp.status
            await client.post("/api/account", json={"account": "dora"}, headers=headers)
            await until(lambda: answers(call))
            return call, held, refused

    call, held, refused = run(go())
    assert held[0]["why"] == "full" and held[0]["account"] == "sandy" and held[1] == 0   # Claude was never started
    assert refused == 409
    assert claude.runs()[0]["account"] == "/h/.claude-dora" and claude.runs()[0]["argv"][-1] == "Plan the garden."


def test_more_words_while_the_account_is_still_full_stay_held_and_the_reading_decides_each_time(machine_command, claude):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            machine_command.says([dict(r, full=True) if r["name"] == "sandy" else r for r in ROWS])
            await say(client, headers, "One.")
            await until(lambda: call.account_card)
            await say(client, headers, "Two.")
            await asyncio.sleep(0.5)
            return call, len(claude.runs())

    call, runs = run(go())
    assert runs == 0 and call.account_card["account"] == "sandy" and call.account_name == "sandy"


def test_the_switch_refuses_a_full_or_unknown_account_a_folder_and_a_stranger_and_changes_nothing(machine_command, claude, monkeypatch):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            got = []
            for body in ({"account": "bondi"}, {"account": "nobody"}, {"account": "/h/.claude"}, {}, {"account": ["petros"]}):
                resp = await client.post("/api/account", json=body, headers=headers)
                got.append((resp.status, (await resp.json())["error"]))
            stranger = await client.post("/api/account", json={"account": "petros"}, headers={"X-Talk-Token": "wrong"})
            return call, got, stranger.status

    call, got, stranger = run(go())
    assert [g[0] for g in got] == [409, 400, 400, 400, 400] and "full until" in got[0][1] and "bondi" in got[0][1]
    assert stranger == 403 and (call.account, call.account_name) == ("/h/.claude-sandy", "sandy") and claude.runs() == []


def test_a_persona_note_has_no_account_and_the_route_refuses_it(machine_command):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            call.persona = "mandy"
            resp = await client.post("/api/account", json={"account": "petros"}, headers=headers)
            return call, resp.status

    call, status = run(go())
    assert status == 409 and call.account_name == "sandy" and call.account_card is None


def test_a_failure_that_is_not_the_limit_and_a_machine_with_one_account_never_show_the_card(machine_command, claude, monkeypatch):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            monkeypatch.setenv("FAKE_CLAUDE_MODE", "refused")   # "Not logged in": a failure, not a full account
            await say(client, headers, "Plan the garden.")
            await until(lambda: call.not_picked)
            other = (call.account_card, call.not_picked)
            machine_command.says(ROWS[:1])   # one account: nothing to go on in
            monkeypatch.setenv("FAKE_CLAUDE_MODE", "")
            monkeypatch.setenv("FAKE_CLAUDE_LIMIT_DIR", "/h/.claude-sandy")
            call.account_card = None
            call.not_picked = None
            await say(client, headers, "Again.")
            await until(lambda: call.not_picked and "limit" in call.not_picked)
            return other, call.account_card

    other, single = run(go())
    assert other == (None, "Not logged in") and single is None


def test_the_card_is_saved_with_the_note_so_a_server_that_starts_again_still_offers_it(machine_command, claude, monkeypatch):
    machine_command.says(ROWS)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await sandy_note(client, server)
            await say(client, headers, "Plan the garden.")
            await until(lambda: answers(call))
            monkeypatch.setenv("FAKE_CLAUDE_LIMIT_DIR", "/h/.claude-sandy")
            await say(client, headers, "And the pond.")
            await until(lambda: call.account_card)
            return call.id

    call_id = run(go())
    state = json.loads((talk.DATA_DIR / "notes" / call_id / "state.json").read_text())
    again = talk.Call.restore({**state, "token": "t"})   # a server that starts again loads the note as it was
    assert again.account_card["account"] == "sandy" and again.account_name == "sandy" and again.account.endswith("sandy")
