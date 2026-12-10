"""A call with no stage in front of the user is voice-only (10 December 2026): a phone-width page cannot show a stage, so the page says so
with every poll, the call knows whether a stage is in front of the user while at least one open page can show one, every turn tells the
session (and the Claude Talk runs for a note), a board put on the stage is dropped with a plain line and no failure, and Refine's prompt
stays in the conversation without its text board. The page's own half (what it reports, that it draws no stage) is in test_call_answers.py."""
import asyncio
import json
import sys
import time

import pytest

import talk
import talk_answerer as ans
from helpers import AUTH, CALL, SKILL_DIR, TOKEN, run, running_app, running_server
from test_answerer import claude, note, say, speech_is_ready, until, answers, stage_made, value_after  # noqa: F401  (fixtures)
from test_talk_client import client_proc, finish, write_state

TABLE = "[[show table | Costs]]\n| a | b |\n|---|---|\n| 1 | 2 |\n[[/show]]"
REPLY = "The total went up by two. " + TABLE + " [[point: row 1]] It is the second column."


async def poll(client, page, stage):
    return await (await client.get(f"/api/state?page={page}&stage={stage}", headers=AUTH)).json()


def test_a_call_nobody_has_reported_on_has_a_stage_and_a_page_that_cannot_show_one_makes_it_voice_only(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            states = [(await client.get("/api/state", headers=AUTH)).status and call.stage_now()]
            states.append((await poll(client, "phone", 0))["stage"])
            states.append((await poll(client, "phone", 0))["stage"])
            return states

    assert run(go()) == ["available", "none", "none"]


def test_with_two_pages_a_stage_is_available_while_at_least_one_open_page_can_show_it(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            seen = [(await poll(client, "phone", 0))["stage"]]
            seen.append((await poll(client, "desk", 1))["stage"])       # a wide page of the same call opens
            seen.append((await poll(client, "phone", 0))["stage"])      # the phone keeps polling: one page still has room
            await client.post("/api/player", json={"page": "desk", "release": True}, headers=AUTH)   # the wide page closes
            seen.append((await poll(client, "phone", 0))["stage"])
            await poll(client, "desk", 1)                                # it opens again, then is rotated narrow
            seen.append(call.stage_now())
            seen.append((await poll(client, "desk", 0))["stage"])
            return seen

    assert run(go()) == ["none", "available", "available", "none", "available", "none"]


def test_a_page_that_stops_polling_stops_counting_and_with_every_report_gone_the_last_answer_stands(tmp_path, monkeypatch):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            await poll(client, "phone", 0)
            await poll(client, "desk", 1)
            assert call.stage_now() == "available"
            for page in call.page_stage:                      # the wide page's last poll was long ago
                fits, at = call.page_stage[page]
                call.page_stage[page] = (fits, at - (talk.STAGE_REPORT_TTL_S + 1 if fits else 0))
            after_desk = call.stage_now()
            call.page_stage["phone"] = (False, time.time() - talk.STAGE_REPORT_TTL_S - 1)
            return after_desk, call.stage_now(), call.page_stage

    after_desk, after_all, left = run(go())
    assert after_desk == "none" and after_all == "none" and left == {}   # nothing reports: the call stays as it was last known


def test_a_page_without_the_stage_word_reports_nothing_so_an_older_page_changes_nothing(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            await client.get("/api/state?page=old", headers=AUTH)
            return call.stage_now(), call.page_stage

    assert run(go()) == ("available", {})


def test_every_turn_carries_the_stage_and_with_none_the_instruction_and_a_change_is_flagged_once(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            async def turn(text):
                call.offer(text, typed=True)
                return await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            first = await turn("one")
            await poll(client, "phone", 0)
            second, third = await turn("two"), None
            call.turns.accept_reply("t2", final=True)
            third = await turn("three")
            call.turns.accept_reply("t3", final=True)
            await poll(client, "desk", 1)
            fourth = await turn("four")
            return first, second, third, fourth

    first, second, third, fourth = run(go())
    assert first["stage"] == "available" and "stage_note" not in first and "stage_changed" not in first
    assert second["stage"] == "none" and second["stage_changed"] is True and second["stage_note"] == ans.VOICE_ONLY_NOTE
    assert third["stage"] == "none" and third["stage_note"] == ans.VOICE_ONLY_NOTE and "stage_changed" not in third   # said with every turn, flagged once
    assert fourth["stage"] == "available" and fourth["stage_changed"] is True and fourth["stage_note"] == ans.STAGE_BACK_NOTE


def test_the_note_tells_the_ear_rules_and_that_nothing_goes_on_the_stage():
    note_ = ans.VOICE_ONLY_NOTE
    for word in ("only listening and speaking", "for the ear", "short, spoken sentences", "no code, tables, lists", "as you can see",
                 "[[show]]", "offer to show it when they are at a screen"):
        assert word in note_, word


def test_the_doorbell_prints_the_change_on_a_line_of_its_own_after_the_turn(tmp_path):
    state = tmp_path / "state.json"

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            write_state(state, client.server.port)
            await poll(client, "phone", 0)
            call.offer("hello", typed=True)
            proc = await client_proc(state, "doorbell", "--wait", "5")
            return await finish(proc)

    code, out, _ = run(go())
    lines = out.splitlines()
    assert code == 0 and lines[0].startswith("TALK_TURN ")
    assert json.loads(lines[0].split(" ", 1)[1])["stage"] == "none"
    assert lines[1].startswith("stage: none. No stage is in front of the user") and len(lines) == 2


def test_a_board_put_on_a_voice_only_call_is_not_shown_and_the_reply_still_succeeds_with_a_plain_line(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(talk, "show_reviving", lambda *a, **kw: shown.append(a) or {})

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.stage_cwd, call.stage_sid = str(tmp_path), "sid"      # a call that does have a stage to put things on
            await poll(client, "phone", 0)
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            resp = await client.post("/api/reply", json={"id": "t1", "text": REPLY}, headers=AUTH)
            body = await resp.json()
            return resp.status, body, [e for e in call.entries if e["who"] == "claude"], [e for e in call.entries if e["who"] == "board"]

    status, body, answers_, boards = run(go())
    assert status == 200 and body["ok"] and shown == []
    assert [e["text"] for e in answers_] == ["The total went up by two. It is the second column."]
    assert answers_[0]["cues"] == [] and boards == []     # nothing on the stage fronts, so nothing interrupts the voice
    assert body["board_problems"] == [talk.BOARD_DROPPED_TEXT.format(what="the board was")]   # the table and the point that steered it: one line, plain
    assert "the call is voice-only" in body["board_problems"][0] and "offer to show it" in body["board_problems"][0]


def test_with_a_stage_the_same_reply_puts_its_board_up_as_before(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(talk, "show_reviving", lambda cwd, name, source, **kw: shown.append(name) or {})

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.stage_cwd, call.stage_sid = str(tmp_path), "sid"
            await poll(client, "desk", 1)
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            await client.post("/api/reply", json={"id": "t1", "text": REPLY}, headers=AUTH)
            await call.stage_settled()
            return [e for e in call.entries if e["who"] == "board"]

    boards = run(go())
    assert shown == ["costs"] and len(boards) == 1


def test_a_reply_that_is_only_a_board_is_refused_as_before_and_says_why_and_a_board_repair_is_dropped_without_failing(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            await poll(client, "phone", 0)
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            only = await client.post("/api/reply", json={"id": "t1", "text": TABLE}, headers=AUTH)
            only_body = await only.json()
            await client.post("/api/reply", json={"id": "t1", "text": "Done."}, headers=AUTH)
            repair = await client.post("/api/reply", json={"board_for": 1, "text": TABLE}, headers=AUTH)
            return only.status, only_body, repair.status, await repair.json(), call.turns.state_key()

    status, body, repair_status, repair, _ = run(go())
    assert status == 400 and body["error"].startswith("no stage is in front of the user")   # not "nothing to say": the board is why
    assert any("no stage is in front of the user" in p for p in body["board_problems"])
    assert repair_status == 200 and repair["boards"] == 0 and "no stage is in front of the user" in repair["board_problems"][0]


def test_the_note_a_session_sees_through_the_client_when_it_tries_to_put_a_board_up(tmp_path):
    state = tmp_path / "state.json"

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            write_state(state, client.server.port)
            await poll(client, "phone", 0)
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            proc = await client_proc(state, "reply", "t1")
            return await finish(proc, REPLY)

    code, out, err = run(go())
    assert code == 0 and out.splitlines()[0] == "sent"
    assert out.splitlines()[1].startswith("board: no stage is in front of the user: the call is voice-only")


def test_stage_py_does_not_put_a_board_up_for_a_voice_only_call_and_says_so(tmp_path, monkeypatch):
    sys.path.insert(0, str(SKILL_DIR.parent.parent))
    from skills.stage import stage as stage_cli

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.stage_sid = "sid-talk"
            run_dir = tmp_path / "run"
            (run_dir / "calls").mkdir(parents=True)
            (run_dir / "calls" / f"{CALL}.json").write_text(json.dumps(
                {"port": client.server.port, "token": TOKEN, "call": CALL, "pid": 1, "stage_sid": "sid-talk"}))
            monkeypatch.setenv("TALK_RUN_DIR", str(run_dir))
            monkeypatch.setattr(stage_cli, "ensure_stage", lambda cwd, slug=None, title=None: {"sid": "sid-talk"})
            loop = asyncio.get_running_loop()
            wide = await loop.run_in_executor(None, stage_cli.voice_only_call, str(tmp_path), "talk-x")
            await poll(client, "phone", 0)
            narrow = await loop.run_in_executor(None, stage_cli.voice_only_call, str(tmp_path), "talk-x")
            noslug = await loop.run_in_executor(None, stage_cli.voice_only_call, str(tmp_path), None)
            return wide, narrow, noslug

    assert run(go()) == (None, CALL, None)


# ---- the Claude Talk runs for a note ---------------------------------------------------------------------------------------

def test_the_plan_of_a_voice_only_run_carries_the_note_in_its_system_prompt_and_a_return_of_the_stage_says_so():
    plain = ans.plan("id", None, "x", SKILL_DIR, environ={})
    voice = ans.plan("id", None, "x", SKILL_DIR, environ={}, voice_only=True)
    back = ans.plan("id", "s", "x", SKILL_DIR, environ={}, stage_back=True)
    assert ans.VOICE_ONLY_NOTE not in value_after(plain.argv, "--append-system-prompt")
    assert ans.VOICE_ONLY_NOTE in value_after(voice.argv, "--append-system-prompt")
    assert value_after(back.argv, "--append-system-prompt").endswith(ans.STAGE_BACK_NOTE)
    assert voice.argv[-2:] == ["--", "x"]   # the note is the system prompt's, never the user's words


def test_claude_is_told_each_turn_while_no_stage_is_in_front_of_the_user_and_when_it_comes_back(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            await client.get(f"/api/state?page=phone&stage=0", headers=headers)
            claude.says("Short answer.")
            await say(client, headers, "first")
            await until(lambda: len(answers(call)) == 1)
            await say(client, headers, "second")
            await until(lambda: len(answers(call)) == 2)
            await client.get(f"/api/state?page=desk&stage=1", headers=headers)
            await say(client, headers, "third")
            await until(lambda: len(answers(call)) == 3)

    run(go())
    prompts = [value_after(r["argv"], "--append-system-prompt") for r in claude.runs()]
    assert [ans.VOICE_ONLY_NOTE in p for p in prompts] == [True, True, False]
    assert [p.endswith(ans.STAGE_BACK_NOTE) for p in prompts] == [False, False, True]


def test_a_page_that_makes_the_note_says_its_width_in_the_same_request_so_the_first_turn_is_already_told(claude):
    async def go():
        async with running_server() as (client, server, fake):
            made = await (await client.post("/api/start", json={"page": "phone", "stage": False}, headers={"X-Talk-Page": "1"})).json()
            call = server.calls[made["call"]]
            headers = {"X-Talk-Token": made["token"]}
            claude.says("Hello.")
            await say(client, headers, "hello")
            await until(lambda: answers(call))
            return call.stage_now()

    assert run(go()) == "none"
    assert ans.VOICE_ONLY_NOTE in value_after(claude.runs()[0]["argv"], "--append-system-prompt")


def test_a_refined_prompt_on_a_voice_only_note_stays_in_the_conversation_with_no_text_board_and_no_stage_made(claude, monkeypatch):
    shown = stage_made(monkeypatch)
    made = []
    monkeypatch.setattr(talk, "make_stage", lambda *a: made.append(a) or {"slug": "s", "sid": "x", "url": "http://stage.test/s/x/"})

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            await client.get("/api/state?page=phone&stage=0", headers=headers)
            claude.says("[[prompt]]\nBuy oat milk.\n[[/prompt]]")
            await say(client, headers, "buy oat milk", refine=True)
            await until(lambda: call.prompt)
            state = await (await client.get("/api/state", headers=headers)).json()
            return call, state

    call, state = run(go())
    entry = next(e for e in call.entries if e.get("prompt"))
    assert entry["text"] == "Buy oat milk." and call.prompt == "Buy oat milk."   # Copy and Start work are on this entry as always
    assert shown == [] and made == [] and state["stage_url"] is None and not any(e["who"] == "board" for e in call.entries)
    assert ans.VOICE_ONLY_NOTE in value_after(claude.runs()[0]["argv"], "--append-system-prompt")


def test_without_boards_keeps_the_words_and_the_question_cards_and_counts_what_went(tmp_path):
    call = talk.Call(talk.argparse.Namespace(code=None, voice="v", language="auto", idle_minutes=60), "T", tmp_path / "out")
    text, boards, tags = call.without_boards("One. [[point: row 2]] Two. [[key: keep it]] [[ask: Which? | a | b]] [[note: x]] [[check]]")
    assert (boards, tags) == (0, 2) and "[[ask: Which? | a | b]]" in text and "[[note: x]]" in text and "[[check]]" in text
    assert "point" not in text and "key" not in text
    text, boards, tags = call.without_boards("Hi. " + TABLE + " " + TABLE + " Bye.")
    assert (boards, tags) == (2, 0) and "table" not in text.lower() and "Hi." in text and "Bye." in text
