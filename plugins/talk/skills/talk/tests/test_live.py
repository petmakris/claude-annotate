"""Live mode: the microphone stays open, and speech over an answer interrupts it. The server tells
Claude how far the user had heard, drops the answer's own words heard back, and gates on a keyword."""
import asyncio

from helpers import AUTH, make_args, run, running_app, silent_wav, talk

ANSWER = "The queue merges two turns. The first sets the pending id. The second only adds its lines."


async def _answer(call):
    await call.answer(ANSWER)
    return next(e for e in call.entries if e["who"] == "claude")


def test_speech_over_an_answer_tells_claude_how_far_the_user_heard(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            entry = await _answer(call)
            fake.heard = "wait, what is a pending id?"
            at = ANSWER.index("The second")
            said = await (await client.post(f"/api/listen?interrupted={entry['id']}&at={at}", data=silent_wav(), headers=AUTH)).json()
            turn = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            return said, turn

    said, turn = run(go())
    assert said["text"] == "wait, what is a pending id?"
    you = turn["said"][-1]
    assert you["text"] == "wait, what is a pending id?"
    assert you["interrupted"] == {"answer": 1, "heard": "The queue merges two turns. The first sets the pending id.",
                                  "rest_unheard": True}


def test_the_answer_heard_back_through_a_speaker_is_an_echo_not_a_turn(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            entry = await _answer(call)
            fake.heard = "the first sets the pending ID"
            at = ANSWER.index("The first") + 10
            said = await (await client.post(f"/api/listen?interrupted={entry['id']}&at={at}", data=silent_wav(), headers=AUTH)).json()
            return said, (await client.get("/api/turn?wait=0.1", headers=AUTH)).status

    assert run(go()) == ({"text": "", "echo": True}, 204)


def test_with_the_keyword_only_words_that_start_with_it_interrupt(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            entry = await _answer(call)
            path = f"/api/listen?keyword=1&interrupted={entry['id']}&at=10"
            out = []
            for heard in ("so anyway the dog", "Listen.", "Listen, why merge them?"):
                fake.heard = heard
                out.append(await (await client.post(path, data=silent_wav(), headers=AUTH)).json())
            turn = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            return out, turn

    (other, alone, asked), turn = run(go())
    assert other == {"text": "so anyway the dog", "ignored": True}
    assert alone == {"text": "", "keyword": True}
    assert asked["text"] == "why merge them?"
    assert [s["text"] for s in turn["said"]] == ["why merge them?"]


def test_cue_words_are_matched_as_words_at_the_start():
    assert talk.after_keyword("Listen, why?") == "why?"
    assert talk.after_keyword("Hold on. Why merge?") == "Why merge?"
    assert talk.after_keyword("wait") == ""
    assert talk.after_keyword("Περίμενε, γιατί;") == "γιατί;"
    assert talk.after_keyword("Listening is hard") is None
    assert talk.after_keyword("I said wait") is None


def test_mm_hm_over_an_answer_means_go_on_and_is_no_turn(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            entry = await _answer(call)
            out = []
            for heard in ("Mm-hm.", "yeah", "Okay, go on"):
                fake.heard = heard
                out.append(await (await client.post(f"/api/listen?interrupted={entry['id']}&at=10", data=silent_wav(), headers=AUTH)).json())
            return out, (await client.get("/api/turn?wait=0.1", headers=AUTH)).status

    out, status = run(go())
    assert out[0] == out[1] == {"text": "", "backchannel": True}
    assert out[2]["text"] == "Okay, go on" and status == 200  # more than a backchannel: a turn


def test_a_question_that_borrows_the_answers_words_is_not_taken_for_echo(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            entry = await _answer(call)
            fake.heard = "the pending id?"
            at = ANSWER.index("The first") + 10
            return await (await client.post(f"/api/listen?interrupted={entry['id']}&at={at}", data=silent_wav(), headers=AUTH)).json()

    said = run(go())
    assert said["text"] == "the pending id?" and "echo" not in said


def _listen(client, path="/api/listen?live=1"):
    async def go():
        return await (await client.post(path, data=silent_wav(), headers=AUTH)).json()
    return go()


def test_spoken_commands_are_no_turn_in_live_mode_and_plain_words_otherwise(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            out = []
            for heard in ("Go on.", "please repeat that", "Pause", "go back", "stop listening", "Συνέχισε"):
                fake.heard = heard
                out.append((await _listen(client)).get("command"))
            fake.heard = "go on"
            manual = await _listen(client, "/api/listen")  # Press to talk: everything said is a turn
            return out, manual

    out, manual = run(go())
    assert out == ["resume", "repeat", "pause", "back", "rest", "resume"]
    assert manual["text"] == "go on" and "entry" in manual


def test_never_mind_takes_back_what_claude_does_not_have_yet(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "what about the mapper?"
            said = await _listen(client)
            fake.heard = "Never mind."
            back = await _listen(client)
            empty = (await client.get("/api/turn?wait=0.1", headers=AUTH)).status
            entry = next(e for e in call.entries if e["id"] == said["entry"]["id"])
            return back, empty, entry

    back, empty, entry = run(go())
    assert back == {"text": "", "command": "withdraw", "withdrawn": True}
    assert empty == 204 and entry["withdrawn"] is True


def test_never_mind_after_claude_has_the_turn_reaches_claude_as_said(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "what about the mapper?"
            await _listen(client)
            await client.get("/api/turn?wait=1", headers=AUTH)  # Claude collected it
            fake.heard = "never mind"
            back = await _listen(client)
            turn = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            return back, turn

    back, turn = run(go())
    assert back["text"] == "never mind" and "entry" in back
    assert turn["said"] == [{"who": "you", "text": "never mind", "while_working": True}]


def test_undo_takes_back_a_turn_only_while_it_waits(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "first"
            first = (await _listen(client))["entry"]["id"]
            undone = await (await client.post("/api/withdraw", json={"entry": first}, headers=AUTH)).json()
            fake.heard = "second"
            second = (await _listen(client))["entry"]["id"]
            await client.get("/api/turn?wait=1", headers=AUTH)
            late = await (await client.post("/api/withdraw", json={"entry": second}, headers=AUTH)).json()
            return undone, late

    assert run(go()) == ({"withdrawn": True}, {"withdrawn": False})


def test_a_thought_left_hanging_waits_for_its_end(tmp_path, monkeypatch):
    monkeypatch.setattr(talk, "LIVE_JOIN_S", 0.3)

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "so what about the"
            held = await _listen(client)
            fake.heard = "mapper?"
            joined = await _listen(client)
            fake.heard = "and then, um"
            alone = await _listen(client)
            turn1 = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            turn2 = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()  # flushed after LIVE_JOIN_S
            return held, joined, alone, turn1, turn2

    held, joined, alone, turn1, turn2 = run(go())
    assert held == {"text": "so what about the", "held": True}
    assert joined["text"] == "so what about the mapper?"
    assert alone == {"text": "and then, um", "held": True}
    assert [s["text"] for s in turn1["said"]] == ["so what about the mapper?"]
    assert [s["text"] for s in turn2["said"]] == ["and then, um"]


def test_a_page_that_waited_its_whole_pause_gets_no_second_hold_for_a_hanging_thought(tmp_path, monkeypatch):
    """Send on pause counts the chosen delay down on the page, so the server's hold (LIVE_JOIN_S) would stack on it: with settled=1 the turn goes now."""
    monkeypatch.setattr(talk, "LIVE_JOIN_S", 30.0)   # a hold that were applied would outlast the test

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "so what about the"
            settled = await (await client.post("/api/listen?live=1&settled=1", data=silent_wav(), headers=AUTH)).json()
            turn = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            unsettled = await _listen(client)   # an older page: held, as before
            return settled, turn, unsettled, call.live_held is not None

    settled, turn, unsettled, holding = run(go())
    assert settled["text"] == "so what about the" and "entry" in settled and "held" not in settled
    assert [s["text"] for s in turn["said"]] == ["so what about the"]
    assert unsettled == {"text": "so what about the", "held": True} and holding


def test_a_settled_turn_still_joins_a_thought_an_older_page_left_hanging(tmp_path, monkeypatch):
    monkeypatch.setattr(talk, "LIVE_JOIN_S", 30.0)

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "so what about the"
            await _listen(client)
            fake.heard = "mapper and the"
            return await (await client.post("/api/listen?live=1&settled=1", data=silent_wav(), headers=AUTH)).json()

    out = run(go())
    assert out["text"] == "so what about the mapper and the" and "entry" in out


async def _acks_ready(call, client, want=None):
    want = want or sum(len(p) for p in talk.ACK_PHRASES.values())
    for _ in range(100):
        state = await (await client.get("/api/state", headers=AUTH)).json()
        if sum(len(v) for v in state["acks"].values()) >= want and not call.acks_making:
            return state["acks"]
        await asyncio.sleep(0.02)
    raise AssertionError(f"the acknowledgements were not made: {state['acks']}")


def test_the_acknowledgements_an_older_page_asks_for_are_made_once_in_the_calls_voice_and_served(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.want_acks()
            acks = await _acks_ready(call, client)
            got = [await client.get(f"/c/{call.id}/{url}") for url in acks["en"] + acks["el"]]
            fake.heard = "a question"
            await _listen(client)
            call.want_acks()
            await asyncio.sleep(0.1)
            stranger = await client.get(f"/c/wrong/{acks['en'][0]}")
            climbing = await client.get(f"/c/{call.id}/ack/..%2F..%2Fsecret/en-0123456789.mp3")
            return acks, [g.status for g in got], list(fake.acks), stranger.status, climbing.status

    acks, statuses, made, stranger, climbing = run(go())
    assert [p for p, _ in made] == list(talk.ACK_PHRASES["en"]) + list(talk.ACK_PHRASES["el"])  # once each, never again
    assert {v for _, v in made} == {"test-voice"}
    assert len(acks["en"]) == len(talk.ACK_PHRASES["en"]) and len(acks["el"]) == len(talk.ACK_PHRASES["el"])
    assert all(u.startswith("ack/test-voice/en-") for u in acks["en"]) and all(u.startswith("ack/test-voice/el-") for u in acks["el"])
    assert set(statuses) == {200} and stranger == 404 and climbing == 404


def test_a_phrase_that_fails_to_be_made_leaves_the_others_listed_and_is_tried_again_later(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.fail = "HTTP 500"
            call.want_acks()
            for _ in range(50):
                if not call.acks_making:
                    break
                await asyncio.sleep(0.02)
            none = (await (await client.get("/api/state", headers=AUTH)).json())["acks"]
            fake.fail = None
            call.want_acks()
            return none, await _acks_ready(call, client)

    none, later = run(go())
    assert none == {"en": [], "el": []} and len(later["en"]) == len(talk.ACK_PHRASES["en"])


def test_a_live_say_back_keeps_the_question_it_answers(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.heard = "it names the old sticker"
            out = await _listen(client, "/api/listen?live=1&answering=What+does+hard-coded+mean+here%3F")
            plain = await _listen(client)
            turn = await (await client.get("/api/turn?wait=1", headers=AUTH)).json()
            return out, plain, turn["said"], call.entries[-2]

    out, plain, said, entry = run(go())
    assert out["entry"] is not None and plain["entry"] is not None
    assert entry["answering"] == "What does hard-coded mean here?"
    assert said[0]["answering"] == "What does hard-coded mean here?" and "answering" not in said[1]


def test_resting_hears_everything_but_offers_claude_nothing_until_the_wake_words(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            out = []
            for heard in ("Take a break.", "what a hill this is", "Pause", "Claude, start listening.", "I'm back", "Άκου"):
                fake.heard = heard
                out.append(await _listen(client, "/api/listen?live=1&resting=1"))
            empty = (await client.get("/api/turn?wait=0.1", headers=AUTH)).status
            mine = [e for e in call.entries if e["who"] != "claude"]
            return out, empty, mine

    out, empty, mine = run(go())
    assert out[:3] == [{"text": "", "resting": True}] * 3
    assert out[3:] == [{"text": "", "command": "wake"}] * 3
    assert empty == 204 and mine == []


def test_the_words_that_start_and_stop_resting():
    import talk
    assert [talk.command_of(s) for s in ("stop listening", "please take a break", "pause listening", "σταμάτα να ακούς")] == ["rest"] * 4
    assert all(talk.wake_of(s) for s in ("Start listening!", "ok Claude, listen", "I'm back.", "ξεκίνα να ακούς"))
    assert not any(talk.wake_of(s) for s in ("listen to this song", "start", "I'm back at the hotel"))


def test_a_piece_over_an_answer_says_whether_the_words_so_far_are_real_speech(tmp_path):
    """The page stops the voice on this and on nothing else: not empty, not the answer's own words heard back, not "mm-hm"."""
    from helpers import FakeListener

    said = {"words": ""}

    class Guessing(FakeListener):
        def heard_so_far(self):
            return said["words"]

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens = True
            fake.listener_class = Guessing
            entry = await _answer(call)
            at = ANSWER.index("The first") + 10
            out = []
            for k, words in enumerate(("", "Mm-hm", "the first sets the pending ID", "wait, what is a pending id?", "go on")):
                said["words"] = words
                r = await client.post(f"/api/listen/piece?rid=rec-{k}&seq=0&lang=en&interrupted={entry['id']}&at={at}",
                                      data=b"\x01\x00" * 800, headers=AUTH)
                out.append((await r.json()).get("speech"))
            said["words"] = "wait"
            plain = await (await client.post("/api/listen/piece?rid=rec-9&seq=0&lang=en", data=b"\x01\x00" * 800, headers=AUTH)).json()
            return out, plain

    out, plain = run(go())
    assert out == [False, False, False, True, False]   # empty, a backchannel, an echo, real words, a spoken command (the page acts at the end)
    assert "speech" not in plain   # not over an answer: the reply is as it was
