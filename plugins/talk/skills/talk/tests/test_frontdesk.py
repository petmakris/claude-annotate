"""The front desk of hands-free "Only me" (talk_frontdesk.py, and /api/listen with hf=only_me in talk.py), and what a meeting
turn tells the answerers: Claude's run, a session's TALK_TURN and a persona's /ask. Claude is faked everywhere."""
import asyncio
import json

import talk
import talk_answerer
import talk_frontdesk as fd
import talk_meeting as tm
import talk_personas as per
from helpers import AUTH, add_call, run, running_server, silent_wav
from test_personas import served_persona, speech_is_ready  # noqa: F401


class Runner:
    def __init__(self, answer="SEND", delay=0.0, fail=False):
        self.answer, self.delay, self.fail, self.calls = answer, delay, fail, []

    async def __call__(self, system, prompt, model, timeout):
        self.calls.append({"prompt": prompt, "model": model, "timeout": timeout})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("no claude")
        return self.answer


# ---- decide ----

def test_short_sentences_that_are_no_question_and_no_command_are_skipped_without_a_model():
    r = Runner()
    for said in ("one two three", "ok", "yeah right"):
        assert run(fd.decide(said, [], "Claude", runner=r)) == "skip"
    assert r.calls == []


def test_a_short_question_or_command_is_not_skipped():
    r = Runner("SEND")
    assert run(fd.decide("what time is it?", [], "Claude", runner=r)) == "send"       # four words, model asked
    assert run(fd.decide("go on", [], "Claude", is_command=lambda t: t == "go on", runner=r)) == "send"
    assert len(r.calls) == 2


def test_the_name_sends_without_a_model_and_so_does_a_sentence_after_an_answer():
    r = Runner("HOLD")
    assert run(fd.decide("Claude, stop", [], "Claude", runner=r)) == "send"
    assert run(fd.decide("Mindy what is next", [], "Mandy", runner=r)) == "send"
    assert run(fd.decide("and what about the other one then", [], "Claude", answered_ago=12, runner=r)) == "send"
    assert r.calls == []
    assert run(fd.decide("and what about the other one then", [], "Claude", answered_ago=30, runner=r)) == "hold"


def test_a_short_reply_to_her_question_is_for_her():
    r = Runner("HOLD")
    assert run(fd.decide("the second", [], "Claude", answered_ago=5, asked_back=True, runner=r)) == "send"
    assert run(fd.decide("the second", [], "Claude", answered_ago=5, asked_back=False, runner=r)) == "skip"


def test_the_model_decides_the_rest_and_any_failure_or_timeout_sends():
    recent = [{"who": "you", "text": "what is a mutex"}, {"who": "claude", "text": "A lock."}]
    r = Runner("HOLD")
    assert run(fd.decide("we should really go and get some lunch soon", recent, "Claude", runner=r)) == "hold"
    assert "Owner: what is a mutex" in r.calls[0]["prompt"]
    assert r.calls[0]["model"] == fd.MODEL
    assert run(fd.decide("explain how it works please now", recent, "Claude", runner=Runner("SEND"))) == "send"
    assert run(fd.decide("explain how it works please now", recent, "Claude", runner=Runner(fail=True))) == "send"
    slow = Runner("HOLD", delay=0.5)

    async def timed():
        async def bounded(system, prompt, model, timeout):
            return await asyncio.wait_for(slow(system, prompt, model, timeout), 0.05)
        return await fd.decide("explain how it works please now", recent, "Claude", runner=bounded)

    assert run(timed()) == "send"


def test_the_setting_turns_it_off(monkeypatch):
    monkeypatch.setenv("TALK_FRONTDESK", "0")
    assert not fd.enabled()
    monkeypatch.delenv("TALK_FRONTDESK")
    assert fd.enabled()


# ---- /api/listen ----

def listen(client, query="live=1&hf=only_me"):
    async def go():
        return await (await client.post(f"/api/listen?{query}", data=silent_wav(), headers=AUTH)).json()
    return go()


def test_hf_only_me_skips_holds_and_sends(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            call.frontdesk_runner = Runner("HOLD")
            fake.heard = "one two"
            skipped = await listen(client)
            fake.heard = "we should really go and get some lunch soon"
            held = await listen(client)
            state = await (await client.get("/api/state", headers=AUTH)).json()
            fake.heard = "Claude, what is a mutex?"
            sent = await listen(client)
            call.frontdesk_runner = Runner(fail=True)
            fake.heard = "tell me how a mutex works exactly"
            fell_back = await listen(client)
            no_hf = None
            call.frontdesk_runner = Runner("HOLD")
            fake.heard = "we should really go and get some lunch soon again"
            no_hf = await listen(client, "live=1")
            return skipped, held, state, sent, fell_back, no_hf, call

    skipped, held, state, sent, fell_back, no_hf, call = run(go())
    assert skipped == {"text": "", "frontdesk": "skip"}
    assert held["frontdesk"] == "hold" and held["text"] == "" and held["held"]["text"].startswith("we should")
    assert state["held"] == [held["held"]] and set(held["held"]) == {"id", "at", "text"}
    assert "entry" in sent and "entry" in fell_back and "entry" in no_hf
    assert [e["text"] for e in call.entries if e["who"] == "you"][0] == "Claude, what is a mutex?"


def test_the_off_setting_lets_everything_through_and_a_held_sentence_can_be_sent_anyway(tmp_path, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            call.frontdesk_runner = Runner("HOLD")
            fake.heard = "we should really go and get some lunch soon"
            held = (await listen(client))["held"]
            missing = await client.post("/api/held/send", json={"id": 99}, headers=AUTH)
            sent = await (await client.post("/api/held/send", json={"id": held["id"]}, headers=AUTH)).json()
            again = await client.post("/api/held/send", json={"id": held["id"]}, headers=AUTH)
            state = await (await client.get("/api/state", headers=AUTH)).json()
            monkeypatch.setenv("TALK_FRONTDESK", "0")
            fake.heard = "one two"
            off = await listen(client)
            return held, missing.status, sent, again.status, state["held"], off

    held, missing, sent, again, left, off = run(go())
    assert missing == 404 and again == 404 and left == []
    assert sent["text"] == "we should really go and get some lunch soon" and sent["entry"]["who"] == "you"
    assert "entry" in off


def test_only_the_last_five_held_sentences_are_kept(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            for i in range(7):
                call.hold(f"sentence {i}")
            return call.held

    held = run(go())
    assert [h["text"] for h in held] == [f"sentence {i}" for i in range(2, 7)]


# ---- what a meeting turn tells the answerers ----

CTX = {"name": "Mandy", "notes": [{"at": 1_000_000.0, "text": "Ana takes the migration"}],
       "lines": [{"at": 1_000_010.0, "text": "launch is Friday"}], "rules": tm.RULES}


def test_a_claude_run_for_a_meeting_turn_is_given_the_meeting_and_the_rules(tmp_path):
    message = talk_answerer.meeting_message("when do we launch?", CTX)
    assert "Ana takes the migration" in message and "launch is Friday" in message and message.endswith("when do we launch?")
    plan = talk_answerer.plan("c1", None, "when do we launch?", tmp_path, message=message, meeting=True, environ={})
    rules = plan.argv[plan.argv.index("--append-system-prompt") + 1]
    assert "at most two spoken sentences" in rules and "[[quiet]]" in rules
    plain = talk_answerer.plan("c1", None, "hi", tmp_path, environ={})
    assert "[[quiet]]" not in plain.argv[plain.argv.index("--append-system-prompt") + 1]


def test_a_session_is_told_the_meeting_with_the_turn_and_a_persona_through_ask(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            m = tm.Meeting("Mandy")
            m.hear("launch is Friday", 1_000_010.0)
            m.since = 0
            call.meeting = m
            m.hear("recent", __import__("time").time())
            call.offer("when do we launch?", typed=False, live=True, meeting={"asked_at": 5.0})
            call.offer("plain typed question", typed=True)
            turn = await (await client.get("/api/turn?wait=0.1", headers=AUTH)).json()
            return turn, call

    turn, call = run(go())
    assert turn["meeting"]["name"] == "Mandy" and [x["text"] for x in turn["meeting"]["lines"]] == ["recent"]
    assert "[[quiet]]" in turn["meeting"]["rules"]
    assert turn["said"][0]["meeting"] is True


def test_a_persona_gets_the_meeting_field_and_a_plain_turn_gets_none(tmp_path):
    async def go():
        async with served_persona() as (persona_fake, persona):
            body = lambda: persona_fake.asked[-1]  # noqa: E731
            await per.ask(persona, "q", thread="t", turn="t:1", asker="me", meeting=CTX)
            with_meeting = dict(body())
            await per.ask(persona, "q", thread="t", turn="t:2", asker="me")
            return with_meeting, dict(body())

    with_meeting, without = run(go())
    assert with_meeting["meeting"]["name"] == "Mandy" and with_meeting["meeting"]["lines"][0]["text"] == "launch is Friday"
    assert "meeting" not in without


def test_a_cards_listed_spellings_are_kept():
    p = per.Persona(id="mandy", url="http://x")
    per._with_card(p, {"name": "Mandy", "spellings": ["Mandi", " Mindy ", "", 4]})
    assert p.spellings == ("Mandi", "Mindy", "4")
