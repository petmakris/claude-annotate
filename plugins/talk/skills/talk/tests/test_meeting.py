"""Hands-free in a meeting: the classifier, the state a meeting carries, the notes keeper (talk_meeting.py), and the routes
that start the ears (talk.py) with a stand-in for talk_ears.Ears. No test runs the helper, a daemon or a real Claude."""
import asyncio
import json
import time

import talk
import talk_meeting as tm
from helpers import AUTH, add_call, run, running_server, silent_wav

NOW = 1_000_000.0


def ctx(**kw):
    return tm.Ctx(name=kw.pop("name", "Mandy"), now=kw.pop("now", NOW), **kw)


def kind(text, **kw):
    return tm.classify(text, ctx(**kw))


# ---- the classifier ----

def test_a_call_by_name_with_the_recognisers_spellings():
    for said in ("Mandy, what did we decide?", "mandi what did we decide", "Hey Mindy, what did we decide?",
                 "OK Mandie. What did we decide?", "okay mandy: what did we decide"):
        v = kind(said)
        assert v.kind == "call" and v.text.rstrip("?").lower() == "what did we decide", (said, v)


def test_a_name_later_in_the_sentence_never_calls():
    assert kind("I asked Mandy about the income model").kind == "heard"
    assert kind("Mandy's model is late").kind == "heard"


def test_claude_is_called_only_as_spelled():
    assert kind("Claude, what is the date?", name="Claude").kind == "call"
    for wrong in ("Cloud, what is the date?", "Clod what is the date", "Claud, what is the date?"):
        assert kind(wrong, name="Claude").kind == "heard", wrong


def test_listed_spellings_count_for_any_name():
    v = tm.classify("Mandie Mae, what now?", tm.Ctx(name="Mandy", spellings=("Mandie",), now=NOW))
    assert v.kind == "call"
    v = tm.classify("Zoe, what now?", tm.Ctx(name="Zo", spellings=("Zoe",), now=NOW))
    assert v.kind == "call"


def test_the_name_alone_opens_a_window_for_the_question():
    assert kind("Mandy").kind == "window"
    v = kind("what is the income model?", window_until=NOW + 3)
    assert v.kind == "call" and v.why == "window"
    assert kind("what is the income model?", window_until=NOW - 1).kind == "heard"


def test_commands_need_her_name():
    assert kind("Mandy, stop").command == "stop"
    assert kind("Mandy stop listening").command == "pause"
    assert kind("Mandy, go on").command == "go_on"
    assert kind("stop").kind == "heard"
    assert kind("go on").kind == "heard"


def test_paused_drops_everything_until_listen_again():
    assert kind("we agreed on Friday", paused=True).kind == "dropped"
    assert kind("Mandy, what time is it?", paused=True).kind == "dropped"
    assert kind("Mandy, listen again", paused=True).command == "listen"


def test_her_own_voice_is_an_echo_while_playing_and_a_second_after():
    # a fragment while she speaks is her own voice; a whole line is the room talking over her, kept
    assert kind("the income", voice_playing=True).kind == "echo"
    assert kind("wait that is not what we agreed", voice_playing=True).kind == "heard"
    assert kind("at all", voice_ended_at=NOW - 0.5).kind == "echo"
    assert kind("at all", voice_ended_at=NOW - 1.5).kind == "heard"
    assert kind("her answer repeated", echo=True).kind == "echo"
    assert kind("Mandy, stop", voice_playing=True).command == "stop"   # it still cuts her


def test_an_addition_joins_an_open_question_within_eight_seconds():
    v = kind("and also the cost?", open_at=NOW - 5)
    assert v.kind == "addition" and v.text == "the cost?"
    assert kind("also the cost?", open_at=NOW - 5).kind == "addition"
    assert kind("and also the cost?", open_at=NOW - 9).kind == "heard"
    assert kind("and also the cost?").kind == "heard"


def test_a_follow_up_within_twenty_seconds_without_a_name():
    ended = NOW - 10
    assert kind("why is that?", answer_ended_at=ended).kind == "followup"
    assert kind("explain the second point", answer_ended_at=ended).kind == "followup"
    assert kind("why is that?", answer_ended_at=NOW - 25).kind == "heard"
    assert kind("we should ship it on Friday", answer_ended_at=ended).kind == "heard"


def test_a_follow_up_to_another_person_is_not_for_her():
    assert kind("John, can you check the budget?", answer_ended_at=NOW - 5).kind == "heard"
    assert kind("Well, what about the budget?", answer_ended_at=NOW - 5).kind == "followup"
    assert kind("Mandy, what about the budget?", answer_ended_at=NOW - 5).kind == "call"


def test_a_backchannel_is_dropped_and_other_lines_are_heard():
    assert kind("mm hm", backchannel=True).kind == "dropped"
    v = kind("we agreed to meet on Friday")
    assert v.kind == "heard" and v.text == "we agreed to meet on Friday"


# ---- the meeting's state ----

def test_a_meeting_keeps_400_heard_lines_and_the_log(tmp_path):
    m = tm.Meeting("Mandy", folder=tmp_path)
    for i in range(405):
        m.hear(f"line {i}", NOW + i)
    assert len(m.heard) == tm.HEARD_KEEP and m.heard[0]["text"] == "line 5"
    assert len((tmp_path / "meeting.jsonl").read_text().splitlines()) == 405
    assert len(m.view(NOW)["heard"]) == tm.HEARD_SHOWN


def test_context_is_the_last_fifteen_minutes_and_the_rules():
    m = tm.Meeting("Mandy")
    m.hear("old", NOW - 1000)
    m.hear("new", NOW - 100)
    m.notes.append({"at": NOW - 50, "text": "Ana takes the migration"})
    got = m.context(NOW)
    assert [x["text"] for x in got["lines"]] == ["new"] and got["notes"][0]["text"] == "Ana takes the migration"
    assert "at most two spoken sentences" in got["rules"] and "[[quiet]]" in got["rules"]
    assert "Ana takes the migration" in tm.context_text(got)


def test_an_answer_is_held_until_a_gap_then_released_and_the_voice_window_set():
    m = tm.Meeting("Mandy")
    m.answer_ready(3, "q", "a")
    assert not m.quiet_now(NOW, speaking_for=2.0)
    m.last_speech_end = NOW - 0.5
    assert not m.quiet_now(NOW, 0)
    m.last_speech_end = NOW - 2
    assert m.quiet_now(NOW, 0)
    assert m.release(NOW, 6.0) == [3] and 3 in m.released
    assert m.voice_playing(NOW + 1) and not m.voice_playing(NOW + 7)
    assert m.answer_ended_at == NOW + 6.0


def test_talked_over_for_more_than_a_second_yields_once():
    m = tm.Meeting("Mandy")
    m.pending = [1]
    m.release(NOW, 10.0)
    assert not m.talked_over(NOW + 1, 0.8)
    assert m.talked_over(NOW + 2, 1.2) and m.yielded
    assert not m.talked_over(NOW + 3, 2.0)


def test_stop_cuts_the_voice_and_never_speaks_what_waits():
    m = tm.Meeting("Mandy")
    m.pending = [1]
    m.release(NOW, 10.0)
    m.pending = [7]
    m.stop_voice(NOW + 2)
    assert not m.voice_playing(NOW + 3) and m.yielded and m.stops == 1
    assert 7 in m.released and m.pending == []


def test_split_quiet_takes_the_tag_out():
    assert tm.split_quiet("Yes, Friday. [[quiet]]") == ("Yes, Friday.", True)
    assert tm.split_quiet("Friday.") == ("Friday.", False)


# ---- the notes keeper ----

class FakeRunner:
    def __init__(self, answer="[]"):
        self.answer, self.calls = answer, []
        self.gate = None

    async def __call__(self, system, prompt, model, timeout):
        self.calls.append({"system": system, "prompt": prompt, "model": model})
        if self.gate is not None:
            await self.gate.wait()
        return self.answer


def lines(m, n, start=0):
    for i in range(n):
        m.hear(f"line {start + i}", NOW + start + i)


def test_the_keeper_waits_for_four_lines_and_writes_notes(tmp_path):
    async def go():
        m = tm.Meeting("Mandy", folder=tmp_path)
        runner = FakeRunner(json.dumps(["Ana takes the migration", "word " * 30]))
        changed = []
        keeper = tm.Keeper(m, runner=runner, on_change=lambda: changed.append(1))
        lines(m, 3)
        assert keeper.on_gap() is None
        lines(m, 1, 3)
        task = keeper.on_gap()
        await task
        return m, runner, changed

    m, runner, changed = run(go())
    assert len(runner.calls) == 1 and runner.calls[0]["model"] == tm.KEEPER_MODEL
    assert "line 3" in runner.calls[0]["prompt"] and "at most 15 words" in runner.calls[0]["system"]
    assert [n["text"] for n in m.notes][0] == "Ana takes the migration"
    assert len(m.notes[1]["text"].split()) == tm.NOTE_WORDS
    assert changed and m.kept_upto == 4 and m.unkept() == []
    kinds = [json.loads(x)["kind"] for x in (tmp_path / "meeting.jsonl").read_text().splitlines()]
    assert kinds.count("note") == 2


def test_a_correction_replaces_the_note_it_corrects():
    async def go():
        m = tm.Meeting("Mandy")
        m.notes.append({"at": NOW, "text": "Launch on Monday"})
        runner = FakeRunner(json.dumps([{"replace": 0, "text": "Launch on Tuesday"}, {"replace": 9, "text": "x"}]))
        keeper = tm.Keeper(m, runner=runner)
        lines(m, 4)
        await keeper.on_gap()
        return m

    m = run(go())
    assert m.notes == [{"at": NOW, "text": "Launch on Tuesday"}]


def test_one_call_in_flight_and_lines_meanwhile_ride_on_the_next():
    async def go():
        m = tm.Meeting("Mandy")
        runner = FakeRunner("[]")
        runner.gate = asyncio.Event()
        keeper = tm.Keeper(m, runner=runner)
        lines(m, 4)
        first = keeper.on_gap()
        assert keeper.on_gap() is None and keeper.busy
        await asyncio.sleep(0)   # the first call starts and takes its four lines
        lines(m, 4, 4)       # arrive while the first call runs
        runner.gate.set()
        await first
        assert keeper.due() and m.kept_upto == 4 and len(m.unkept()) == 4
        await keeper.on_gap()
        return runner

    runner = run(go())
    assert len(runner.calls) == 2 and "line 7" in runner.calls[1]["prompt"] and "line 0" not in runner.calls[1]["prompt"]


def test_a_question_and_its_answer_make_a_keep_and_a_failed_keep_loses_nothing():
    async def go():
        m = tm.Meeting("Mandy")
        m.answer_ready(1, "when is the launch?", "Friday.")
        runner = FakeRunner(None)
        keeper = tm.Keeper(m, runner=runner)
        assert await keeper.on_gap() == []
        assert m.qa and not keeper.busy
        runner.answer = json.dumps(["Launch is on Friday"])
        await keeper.on_gap()
        return m, runner

    m, runner = run(go())
    assert "when is the launch?" in runner.calls[0]["prompt"] and m.qa == []
    assert m.notes[0]["text"] == "Launch is on Friday"


def test_parse_notes_reads_what_it_can():
    assert tm.parse_notes('```json\n["a", {"replace": 1, "text": "b"}, 4]\n```') == ["a", {"replace": 1, "text": "b"}]
    assert tm.parse_notes("nothing worth keeping") == [] and tm.parse_notes(None) == []


def test_room_settled_asks_only_when_lines_came():
    async def go():
        runner = FakeRunner("SETTLED")
        none = await tm.room_settled("q", "a", [], runner=runner)
        yes = await tm.room_settled("q", "a", [{"at": NOW, "text": "it is Friday"}], runner=runner)
        runner.answer = "SPEAK"
        no = await tm.room_settled("q", "a", [{"at": NOW, "text": "it is Friday"}], runner=runner)
        return none, yes, no, len(runner.calls)

    assert run(go()) == (False, True, False, 2)


# ---- the routes, with the ears stubbed ----

class StubEars:
    made: list = []
    selftest_result = (True, "")
    fail_start = None

    def __init__(self, on_utterance, on_silence, on_level, pause_s=0.7, gap_s=1.5):
        self.on_utterance, self.on_silence, self.on_level = on_utterance, on_silence, on_level
        self.started = self.stopped = False
        self.speaking = 0.0
        StubEars.made.append(self)

    def selftest(self):
        return StubEars.selftest_result

    async def start(self):
        if StubEars.fail_start:
            raise RuntimeError(StubEars.fail_start)
        self.started = True

    async def stop(self):
        self.stopped = True

    def speaking_for(self):
        return self.speaking


def stubbed(server):
    StubEars.made, StubEars.selftest_result, StubEars.fail_start = [], (True, ""), None
    server.ears_factory = StubEars


async def post(client, path, body):
    resp = await client.post(path, json=body, headers=AUTH)
    return resp.status, await resp.json()


async def until(check, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        await asyncio.sleep(0.02)
    return False


async def hear(call, ears, fake, text, at=None):
    fake.heard = text
    n = len(call.meeting.heard) + len(call.entries)
    at = at or time.time()
    ears.on_utterance(silent_wav(0.5), at - 0.5, at)
    await asyncio.sleep(0.15)


def test_the_handsfree_route_starts_and_stops_the_ears(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            bad = await post(client, "/api/handsfree", {"on": "yes"})
            on = await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            state = await (await client.get("/api/state", headers=AUTH)).json()
            again = await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            off = await post(client, "/api/handsfree", {"on": False, "mode": "meeting"})
            after = await (await client.get("/api/state", headers=AUTH)).json()
            return bad, on, state, again, off, after, StubEars.made

    bad, on, state, again, off, after, made = run(go())
    assert bad[0] == 400 and on[0] == 200
    assert state["handsfree"]["on"] and state["handsfree"]["mode"] == "meeting" and state["handsfree"]["since"]
    assert state["meeting"]["on"] and state["meeting"]["name"] == "Mandy" and state["meeting"]["notes"] == []
    assert set(state["meeting"]["ears"]) >= {"ok", "why", "level"}
    assert state["release"] == {} and state["yield"] is False and state["held"] == []
    assert again[0] == 200 and len(made) == 1                 # the same meeting is not started twice
    assert off[0] == 200 and made[0].stopped
    assert after["handsfree"]["on"] is False and after["meeting"]["on"] is False


def test_a_failed_start_is_503_with_the_reason_and_a_second_call_is_409(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            other = add_call(server, tmp_path, call_id="other", token="other-token")
            stubbed(server)
            StubEars.selftest_result = (False, "Screen Recording is not allowed")
            no_grant = await post(client, "/api/handsfree", {"on": True, "mode": "meeting"})
            StubEars.selftest_result = (True, "")
            StubEars.fail_start = "no helper binary"
            no_binary = await post(client, "/api/handsfree", {"on": True, "mode": "meeting"})
            StubEars.fail_start = None
            ok = await post(client, "/api/handsfree", {"on": True, "mode": "meeting"})
            second = await (await client.post("/api/handsfree", json={"on": True, "mode": "meeting"},
                                              headers={"X-Talk-Token": "other-token"})).json()
            held_by = call.handsfree["on"], other.ears is None
            return no_grant, no_binary, ok, second, held_by, call.handsfree

    no_grant, no_binary, ok, second, held_by, hf = run(go())
    assert no_grant[0] == 503 and "Screen Recording" in no_grant[1]["error"]
    assert no_binary[0] == 503 and "no helper binary" in no_binary[1]["error"]
    assert ok[0] == 200 and "in use" in second["error"] and held_by == (True, True)


def test_the_server_runs_without_talk_ears(tmp_path, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "talk_ears", None)   # an import of it fails

    async def go():
        async with running_server() as (client, server, fake):
            add_call(server, tmp_path)
            return await post(client, "/api/handsfree", {"on": True, "mode": "meeting"})

    status, body = run(go())
    assert status == 503 and "not installed" in body["error"]


def test_end_call_stops_the_ears(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting"})
            call.end("test over")
            await until(lambda: StubEars.made[0].stopped)
            return StubEars.made[0].stopped, call.handsfree

    stopped, hf = run(go())
    assert stopped and hf["on"] is False


def test_a_meeting_hears_calls_heard_lines_commands_and_echoes(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "we agreed to launch on Friday")
            heard = [x["text"] for x in call.meeting.heard]
            await hear(call, ears, fake, "Hey Mandy, when do we launch?")
            asked = [e for e in call.entries if e["who"] == "you"]
            await hear(call, ears, fake, "Mandy, stop listening")
            await hear(call, ears, fake, "this is dropped")
            paused = call.meeting.paused, [x["text"] for x in call.meeting.heard]
            await hear(call, ears, fake, "Mandy, listen again")
            await hear(call, ears, fake, "the budget is fixed")
            return heard, asked, paused, [x["text"] for x in call.meeting.heard], call.meeting.paused, call

    heard, asked, paused, kept, still_paused, call = run(go())
    assert heard == ["we agreed to launch on Friday"]
    assert len(asked) == 1 and asked[0]["text"] == "when do we launch?" and asked[0]["meeting"] is True and asked[0]["asked_at"]
    assert paused == (True, ["we agreed to launch on Friday"])
    assert kept == ["we agreed to launch on Friday", "the budget is fixed"] and still_paused is False
    lines_ = [json.loads(x) for x in (call.note_dir or call.out_dir).joinpath("meeting.jsonl").read_text().splitlines()]
    assert [x["kind"] for x in lines_ if x["kind"] in ("heard", "question")] == ["heard", "question", "heard"]


def test_a_meeting_answer_is_held_for_a_gap_then_released_and_quiet_is_never_played(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            runner = FakeRunner("SPEAK")
            call.meeting_runner = runner
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "Mandy, when do we launch?")
            you = next(e for e in call.entries if e["who"] == "you")
            turn = call.turn_of[you["id"]]
            ears.speaking = 1.0                                   # someone is talking
            first = await call.answer_turn(turn, "About the launch: Friday.")
            held = (await (await client.get("/api/state", headers=AUTH)).json())["release"]
            ears.speaking = 0.0
            ears.on_silence(1.5)
            await until(lambda: first["id"] in call.meeting.released)
            released = (await (await client.get("/api/state", headers=AUTH)).json())["release"]
            quiet = await call.answer_turn(turn, "Friday, as they said. [[quiet]]")
            return first, held, released, quiet, call

    first, held, released, quiet, call = run(go())
    assert first["meeting"] is True and first["asked_at"]
    assert held == {str(first["id"]): False} and released == {str(first["id"]): True}
    assert quiet["superseded"] is True and quiet["superseded_kind"] == "settled by the room" and "[[quiet]]" not in quiet["text"]
    assert quiet["speech"] == "skipped"


def test_the_room_settling_it_while_she_worked_keeps_her_quiet(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            call.meeting_runner = FakeRunner("SETTLED")
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "Mandy, when do we launch?")
            await hear(call, ears, fake, "it is Friday, we said")
            you = next(e for e in call.entries if e["who"] == "you")
            return await call.answer_turn(call.turn_of[you["id"]], "Friday."), call.meeting_runner.calls

    entry, calls = run(go())
    assert entry["superseded_kind"] == "settled by the room" and "it is Friday" in calls[0]["prompt"]


def test_her_voice_heard_back_is_dropped_and_speech_over_her_yields_until_go_on(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            call.meeting_runner = FakeRunner("SPEAK")
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "Mandy, when do we launch?")
            you = next(e for e in call.entries if e["who"] == "you")
            answer = await call.answer_turn(call.turn_of[you["id"]], "About the launch: it goes out on Friday morning.")
            call.meeting_gap()
            await hear(call, ears, fake, "about the launch it goes out on Friday morning")
            n_after_echo = len(call.meeting.heard)
            ears.speaking = 1.5
            ears.on_level(0.1, 0.1)   # loud sound alone (her own voice is loud too) never makes her yield
            level_yield = call.meeting.yielded
            await hear(call, ears, fake, "wait that is not what we agreed")
            await until(lambda: call.meeting.yielded)
            kept = any("not what we agreed" in h["text"] for h in call.meeting.heard)
            state = await (await client.get("/api/state", headers=AUTH)).json()
            ears.speaking = 0.0
            await hear(call, ears, fake, "Mandy, go on")
            cleared = (await (await client.get("/api/state", headers=AUTH)).json())["yield"]
            await hear(call, ears, fake, "Mandy, stop")
            stops = (await (await client.get("/api/state", headers=AUTH)).json())["meeting"]["stop"]
            return (n_after_echo, level_yield, kept, state["yield"], cleared, stops,
                    len([e for e in call.entries if e["who"] == "you"]))

    n_after_echo, level_yield, kept, yielded, cleared, stops, questions = run(go())
    assert n_after_echo == 0 and level_yield is False and kept is True
    assert yielded is True and cleared is False and stops == 1 and questions == 1


def test_a_second_open_question_joins_the_first_turn_and_the_follow_up_window_works(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            call.meeting_runner = FakeRunner("SPEAK")
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "Mandy, when do we launch?")
            await hear(call, ears, fake, "and also who owns it?")
            qs = [e for e in call.entries if e["who"] == "you"]
            turns = {call.turns.resolve(call.turn_of[e["id"]]) for e in qs}
            first = await call.answer_turn(next(iter(turns)), "About the launch: Friday, owned by Ana.")
            call.meeting_gap()
            m = call.meeting
            m.voice_start, m.voice_end = 0.0, time.time() - 3   # she finished playing three seconds ago
            m.answer_ended_at = m.voice_end
            await hear(call, ears, fake, "why is that?")                  # within 20 s of her answer
            after = [e for e in call.entries if e["who"] == "you"]
            return qs, turns, after

    qs, turns, after = run(go())
    assert [q["text"] for q in qs] == ["when do we launch?", "who owns it?"] and len(turns) == 1
    assert len(after) == 3 and after[-1]["text"] == "why is that?"


def test_the_ears_stop_by_themselves_when_the_page_is_gone_or_the_room_is_silent(tmp_path):
    async def go():
        out = []
        for gone in (True, False):
            async with running_server() as (client, server, fake):
                call = add_call(server, tmp_path / str(gone))
                stubbed(server)
                await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
                ears = StubEars.made[-1]
                call.last_seen = time.time()
                ears.on_level(0.01, 0.01)
                still_on = call.meeting.on
                if gone:
                    call.last_seen = time.time() - 200
                else:
                    call.meeting.since = call.meeting.last_speech_end = time.time() - 16 * 60
                ears.on_level(0.01, 0.01)
                await until(lambda: not call.meeting.on)
                out.append((still_on, call.meeting.ears["why"]))
        return out

    (on1, why1), (on2, why2) = run(go())
    assert on1 and on2 and "no page" in why1 and "fifteen minutes" in why2
