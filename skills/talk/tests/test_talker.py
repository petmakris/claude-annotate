import talker


def test_split_finds_the_worker_tag_and_takes_it_out():
    assert talker.split("I'll have the worker check R4. [[worker]]") == ("I'll have the worker check R4.", True)
    assert talker.split("A rebase replays your commits.") == ("A rebase replays your commits.", False)
    assert talker.split("Checking. [[ Worker ]]\n") == ("Checking.", True)


def test_transcript_names_the_talker_and_the_worker_apart():
    entries = [
        {"who": "you", "text": "What was in R4?"},
        {"who": "claude", "text": "The worker is checking.", "talker": True},
        {"who": "status", "text": "reading git"},
        {"who": "claude", "text": "Six changes."},
        {"who": "board", "text": "Your code in R4"},
        {"who": "you", "text": "gone", "withdrawn": True},
    ]
    text = talker.transcript(entries, "R4 demo")
    assert "Topic of the call: R4 demo" in text
    assert "User: What was in R4?" in text
    assert "You (talker): The worker is checking." in text
    assert "(Worker is reading git)" in text
    assert "Worker: Six changes." in text
    assert "(On the stage: Your code in R4)" in text
    assert "gone" not in text


def test_off_unless_turned_on(monkeypatch):
    monkeypatch.delenv("TALK_TALKER", raising=False)
    assert not talker.enabled()
    for on in ("1", "true", "yes", "on", "ON"):
        monkeypatch.setenv("TALK_TALKER", on)
        assert talker.enabled()
    monkeypatch.setenv("TALK_TALKER", "0")
    assert not talker.enabled()


def test_azure_speak_tries_again_after_429_before_any_audio(monkeypatch):
    import azure_speech
    from speech import SpeechError, Spoken
    calls = []

    def once(text, voice, wav, on_audio, on_word):
        calls.append(1)
        if len(calls) < 3:
            raise SpeechError("Azure text to speech failed: WebSocket upgrade failed: Too many requests (429)")
        return Spoken(audio=b"x", ext="mp3", duration=1.0, words=[])

    monkeypatch.setattr(azure_speech, "_speak_once", once)
    monkeypatch.setattr(azure_speech.time, "sleep", lambda s: None)
    assert azure_speech.speak("hi").audio == b"x"
    assert len(calls) == 3


def test_azure_speak_gives_up_on_other_errors_at_once(monkeypatch):
    import pytest
    import azure_speech
    from speech import SpeechError

    def once(*a):
        raise SpeechError("Azure rejected the key")

    monkeypatch.setattr(azure_speech, "_speak_once", once)
    with pytest.raises(SpeechError):
        azure_speech.speak("hi")


# ---- live chatter never silences the session: only a line the talker hands on is an addition ----------------------------

import asyncio  # noqa: E402

from helpers import AUTH, run, running_app  # noqa: E402


def fake_talker(monkeypatch, answers, gate=None):
    """The talker on, answering each turn with the next of `answers` ((words, handed on)); `gate`, when given, is an
    asyncio.Event the talker waits on before it answers."""
    monkeypatch.setenv("TALK_TALKER", "1")
    queue = list(answers)

    async def ask(entries, topic):
        if gate is not None:
            await gate.wait()
        return queue.pop(0)

    monkeypatch.setattr(talker, "ask", ask)


async def say(client, text):
    return await (await client.post("/api/say", json={"text": text, "live": True}, headers=AUTH)).json()


async def settle(call):
    for _ in range(200):
        await asyncio.sleep(0.01)
        if all(e.get("speech") in (None, "ready", "failed", "skipped") for e in call.entries):
            return


def test_a_line_the_talker_answered_alone_does_not_set_aside_the_sessions_reply(tmp_path, monkeypatch):
    fake_talker(monkeypatch, [("Let me have that checked.", True), ("Hello Maria.", False)])

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            await say(client, "Plan two weeks in Japan")
            await settle(call)
            turn = await call.turns.next(timeout=1)                 # the session works on t1
            await say(client, "oh hi Maria, come in")             # said to someone in the room, while the session works
            await settle(call)
            reply = await (await client.post("/api/reply", json={"id": turn["id"], "text": "Fourteen days in Japan."},
                                             headers=AUTH)).json()
            await settle(call)
            state = await (await client.get("/api/state", headers=AUTH)).json()
            return turn["id"], reply, [e for e in call.entries if e["who"] == "claude"], fake.spoken, state

    turn, reply, claude, voiced, state = run(go())
    assert turn == "t1"
    assert "superseded" not in reply
    assert [(e["text"], e.get("superseded", False), e.get("talker", False)) for e in claude] == [
        ("Let me have that checked.", False, True), ("Hello Maria.", False, True), ("Fourteen days in Japan.", False, False)]
    assert voiced == ["Let me have that checked.", "Hello Maria.", "Fourteen days in Japan."]
    chatter = [e for e in state["entries"] if e["who"] == "you"][1]
    assert chatter.get("talker_held") is True   # the page lets the reply after it play


def test_a_line_the_talker_is_still_thinking_about_does_not_set_aside_the_sessions_reply(tmp_path, monkeypatch):
    gate = asyncio.Event()
    fake_talker(monkeypatch, [("Checking.", True), ("Sure.", False)], gate=gate)

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            gate.set()
            await say(client, "What is in R4?")
            await settle(call)
            turn = await call.turns.next(timeout=1)
            gate.clear()
            await say(client, "and take your time")               # the talker has not answered it yet
            reply = await (await client.post("/api/reply", json={"id": turn["id"], "text": "Six changes."},
                                             headers=AUTH)).json()
            await settle(call)
            gate.set()
            await asyncio.sleep(0.05)
            await settle(call)
            return reply, [(e["text"], e["speech"]) for e in call.entries if e["who"] == "claude"]

    reply, voiced = run(go())
    assert "superseded" not in reply
    assert voiced == [("Checking.", "ready"), ("Six changes.", "ready"), ("Sure.", "ready")]


def test_a_line_the_talker_hands_on_is_an_addition_and_the_earlier_reply_is_kept_unspoken(tmp_path, monkeypatch):
    fake_talker(monkeypatch, [("Let me have that checked.", True), ("I will pass that on.", True)])

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            await say(client, "Plan two weeks in Japan")
            await settle(call)
            turn = await call.turns.next(timeout=1)
            await say(client, "no wait, only ten days")            # a real correction: the talker hands it on
            await settle(call)
            reply = await (await client.post("/api/reply", json={"id": turn["id"], "text": "Fourteen days in Japan."},
                                             headers=AUTH)).json()
            await settle(call)
            state = await (await client.get("/api/state", headers=AUTH)).json()
            return reply, [e for e in call.entries if e["who"] == "claude"], fake.spoken, state

    reply, claude, voiced, state = run(go())
    assert reply["superseded"] is True
    assert (claude[-1]["superseded_kind"], claude[-1]["speech"]) == ("addition", "skipped")
    assert voiced == ["Let me have that checked.", "I will pass that on."]
    assert not any(e.get("talker_held") for e in state["entries"] if e["who"] == "you")


def test_the_page_plays_the_sessions_answer_when_a_line_the_talker_held_came_after_it_but_not_one_handed_on(tmp_path):
    from call_page import CallPage, needs_node, served
    import pytest
    if needs_node.args[0]:
        pytest.skip(needs_node.kwargs.get("reason", "no node"))
    html, states = served(tmp_path, ["Hello Maria.", "Fourteen days in Japan."])
    first, both = states[1], states[2]

    def with_line(held):
        line = {"id": 1, "who": "you", "text": "oh hi Maria", "at": 0, **({"talker_held": True} if held else {})}
        entries = both["entries"]
        return {**both, "v": f"held-{held}", "entries": [entries[0], entries[1], {**line, "id": 2}]}

    plays = "[audio.src.split('/').pop(), audio.paused]"
    for held, expected in ((True, ["0001.wav", False]), (False, ["0000.wav", True])):
        page = CallPage(html, [states[0], first, with_line(held)])
        page.js("await serve(1); await end(); await serve(2);").check(plays)
        assert page.run() == [expected], held
        # the talker's line still plays when the session's answer comes: it is queued, and starts when that line ends
        page = CallPage(html, [states[0], first, with_line(held)])
        page.js("await serve(1); await playTo(1); await serve(2); await end();").check(plays)
        assert page.run() == [expected if held else ["0000.wav", True]], held


def test_the_start_talking_button_and_the_camera_gauge_show_with_the_talker_on_or_off(tmp_path, monkeypatch):
    from call_page import CallPage, needs_node, served
    import pytest
    if needs_node.args[0]:
        pytest.skip("node not installed")
    shown = "[$('converse').hidden, $('gaugecol').hidden, $('talk').hidden, $('cvlabel').textContent]"
    for value in ("1", "0"):
        monkeypatch.setenv("TALK_TALKER", value)
        html, states = served(tmp_path / value, [])
        assert CallPage(html, states).check(shown).run() == [[False, False, True, "Start talking"]]


def test_a_sent_message_shows_one_tick_and_two_once_claude_has_it(tmp_path):
    from call_page import CallPage, needs_node, served
    import pytest
    if needs_node.args[0]:
        pytest.skip("node not installed")
    you = {"id": 0, "who": "you", "text": "how does it work?", "at": 1_800_000_000}
    html, states = served(tmp_path, [])
    ticks = "[...document.querySelectorAll('.q .ticks')].map(t => t.className)"
    base = states[0]
    sent = {**base, "v": "s1", "entries": [you], "turn": {"entries": [{"id": 0, "state": "sent"}], "earlier": 0}}
    read = {**base, "v": "s2", "entries": [you], "turn": {"entries": [{"id": 0, "state": "picked"}], "earlier": 0}, "working": True}
    assert CallPage(html, [sent]).check(ticks).run() == [["ticks sent"]]
    assert CallPage(html, [read]).check(ticks).run() == [["ticks read"]]


def test_the_talker_finds_claude_where_its_installer_puts_it_when_path_lacks_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert talker.claude_bin() == "claude"
    local = tmp_path / ".local" / "bin" / "claude"
    local.parent.mkdir(parents=True)
    local.write_text("#!/bin/sh\n")
    assert talker.claude_bin() == str(local)


def test_the_words_heard_while_the_user_speaks_show_in_a_pale_bubble_that_goes_when_the_turn_is_sent(tmp_path):
    from call_page import CallPage, needs_node, served
    import pytest
    if needs_node.args[0]:
        pytest.skip("node not installed")
    html, states = served(tmp_path, [])
    seen = "[$('heardnow').hidden, $('heardnow').firstElementChild.textContent]"
    page = CallPage(html, states).check(seen)
    page.js("showHeard('so what about');").check(seen)
    page.js("showHeard('so what about the stage');").check(seen)
    page.js("hideHeard();").check(seen)
    assert page.run() == [[True, ""], [False, "so what about"], [False, "so what about the stage"], [True, ""]]
