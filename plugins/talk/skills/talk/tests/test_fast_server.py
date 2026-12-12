"""The server's share of making talk feel fast: an answer's audio served while the engine still makes it (`streaming`),
the answer's first sentence said before the rest is written (reply --first), and a recording heard while the user still
speaks (/api/listen/piece). The acknowledgements are in test_live.py, the spoken status line in test_call.py, the page's
share in test_fast_page.py."""
import asyncio
import threading

from helpers import AUTH, CALL, run, running_app, silent_wav, spoken, talk
from test_talk_client import client_proc, finish, write_state


async def settle(call):
    for _ in range(100):
        if all(e.get("speech") in (None, "ready", "failed") for e in call.entries):
            return
        await asyncio.sleep(0.02)


async def reply(client, call, text, turn="t1"):
    return await (await client.post("/api/reply", json={"id": turn, "text": text}, headers=AUTH)).json()


# ---- audio that plays while it is made -------------------------------------------------------------------------------


def test_a_streamed_answer_is_playable_from_its_first_piece_and_served_while_it_grows(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.streams, fake.pieces, fake.seconds = True, 4, 2.0
            gate = threading.Semaphore(0)
            fake.between = lambda k: gate.acquire(timeout=10)
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            text = "The mapper reads each row. It checks the fields. Bad rows go to the rejects table."
            await reply(client, call, text)
            entry = next(e for e in call.entries if e["who"] == "claude")
            for _ in range(200):
                if entry["speech"] == "streaming" and entry["words"]:  # the status turns before the first piece's words land
                    break
                await asyncio.sleep(0.01)
            early = dict(entry, words=list(entry["words"]))
            state = await (await client.get("/api/state", headers=AUTH)).json()
            fetch = asyncio.create_task(client.get(f"/c/{CALL}/{entry['audio']}"))
            await asyncio.sleep(0.1)
            for _ in range(3):
                gate.release()
            resp = await fetch
            body = await resp.read()
            await settle(call)
            again = await client.get(f"/c/{CALL}/{entry['audio']}")
            return early, state, resp.status, resp.headers.get("Content-Length"), body, dict(entry), \
                await again.read(), (call.audio_dir / "0001.mp3").read_bytes()

    early, state, status, length, body, done, again, on_disk = run(go())
    whole = silent_wav(2.0)
    assert early["speech"] == "streaming" and early["audio"] == "audio/0001.mp3?live=1"
    assert 0 < len(early["words"]) < 15  # the first piece's words only
    shown = [e for e in state["entries"] if e["who"] == "claude"][0]
    assert shown["speech"] == "streaming" and shown["audio"].endswith("?live=1")
    assert status == 200 and length is None and body == whole  # every piece, in order, as one file
    assert done["speech"] == "ready" and done["audio"] == "audio/0001.mp3" and len(done["words"]) == len(done["text"].split())
    assert again == whole and on_disk == whole


def test_the_words_of_a_streamed_answer_grow_and_never_run_ahead_of_the_audio(tmp_path):
    seen = []

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.streams, fake.pieces = True, 3
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)

            def look(k):
                entry = next(e for e in call.entries if e["who"] == "claude")
                seen.append([list(w) for w in entry["words"]])

            fake.between = look
            await reply(client, call, "One two three. Four five six. Seven eight nine.")
            await settle(call)
            return next(e for e in call.entries if e["who"] == "claude")

    entry = run(go())
    assert [len(w) for w in seen] == [3, 6]
    assert all(w == entry["words"][:len(w)] for w in seen)  # a timed word keeps its time once it has one


def test_growing_words_times_only_what_was_said():
    text = "Use EXTERNAL_ONLY here, then stop."
    heard = [("Use", 0.0, 0.2), ("external", 0.2, 0.5), ("only", 0.5, 0.7)]
    words = talk.growing_words(text, heard)
    assert [text[a:b] for a, b, _, _ in words] == ["Use"]  # EXTERNAL_ONLY is said as two words: not yet whole
    heard.append(("here,", 0.7, 0.9))
    words = talk.growing_words(text, heard)
    assert [text[a:b] for a, b, _, _ in words] == ["Use", "EXTERNAL_ONLY", "here,"]
    assert words[-1][3] == 0.9
    assert talk.growing_words(text, []) == []


def test_an_engine_that_does_not_stream_still_makes_the_whole_answer_first(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            await reply(client, call, "Short answer.")
            await settle(call)
            return dict(next(e for e in call.entries if e["who"] == "claude"))

    entry = run(go())
    assert entry["speech"] == "ready" and entry["audio"] == "audio/0001.wav" and "speech_first" not in entry


def test_a_stream_whose_last_pieces_come_only_with_the_finished_file_still_plays_to_its_end(tmp_path):
    """Under load Azure hands its last pieces only to the finished result: the page streaming the answer must still get
    every byte, or the voice stops before the end while a replay of the file says it all (12 December 2026)."""
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.streams, fake.pieces, fake.unsent = True, 4, 1
            gate = threading.Semaphore(0)
            fake.between = lambda k: gate.acquire(timeout=10)
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            await reply(client, call, "The mapper reads each row. It checks the fields. Bad rows go to the rejects table.")
            entry = next(e for e in call.entries if e["who"] == "claude")
            for _ in range(200):
                if entry["speech"] == "streaming":
                    break
                await asyncio.sleep(0.01)
            fetch = asyncio.create_task(client.get(f"/c/{CALL}/{entry['audio']}"))
            await asyncio.sleep(0.1)
            for _ in range(3):
                gate.release()
            body = await (await fetch).read()
            await settle(call)
            return body, (call.audio_dir / "0001.mp3").read_bytes()

    body, on_disk = run(go())
    assert len(on_disk) > 0 and body == on_disk


def test_a_piece_that_comes_after_the_whole_file_is_not_played_twice():
    loop = asyncio.new_event_loop()
    try:
        grow = talk.GrowingAudio(loop)
        grow.append(b"abc")
        grow.finish(b"abcdef")
        grow.append(b"def")
        assert bytes(grow.data) == b"abcdef" and grow.topped == 3 and grow.done
        other = talk.GrowingAudio(loop)
        other.append(b"xyz")
        other.finish(b"abcdef")  # not the pieces' file: left as the pieces made it
        assert bytes(other.data) == b"xyz" and other.topped == 0
    finally:
        loop.close()


def test_a_stream_that_fails_half_way_ends_its_response_and_marks_the_answer_failed(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.streams, fake.pieces = True, 3
            gate = threading.Semaphore(0)

            def between(k):
                gate.acquire(timeout=10)
                raise talk.speech.SpeechError("Azure text to speech failed: connection lost")

            fake.between = between
            call.offer("explain", typed=True)
            await call.turns.next(timeout=1)
            await reply(client, call, "One sentence here. And another one there.")
            entry = next(e for e in call.entries if e["who"] == "claude")
            for _ in range(200):
                if entry["speech"] == "streaming":
                    break
                await asyncio.sleep(0.01)
            fetch = asyncio.create_task(client.get(f"/c/{CALL}/{entry['audio']}"))
            await asyncio.sleep(0.05)
            gate.release()
            resp = await asyncio.wait_for(fetch, 5)
            body = await resp.read()
            await settle(call)
            return dict(entry), body, call.growing

    entry, body, growing = run(go())
    assert entry["speech"] == "failed" and "connection lost" in entry["speech_error"]
    assert 0 < len(body) < len(silent_wav()) and growing == {}


def test_speech_hands_over_pieces_only_from_an_engine_that_streams_and_never_retries_after_one(monkeypatch):
    import speech

    class Streaming:
        NAME, STREAMS = "Azure", True

        def __init__(self):
            self.calls = 0

        def speak(self, text, voice, wav=False, on_audio=None, on_word=None):
            self.calls += 1
            on_audio(b"abc")
            raise speech.SpeechError("HTTP 503")

    eng = Streaming()
    monkeypatch.setattr(speech, "_engine", eng)
    monkeypatch.setattr(speech, "RETRY_S", 0)
    got = []
    try:
        speech.speak("hi", "v", on_audio=got.append)
    except speech.SpeechError:
        pass
    assert got == [b"abc"] and eng.calls == 1  # audio was handed over: a second try would play the start twice

    class Whole:
        NAME = "Local"

        def speak(self, text, voice, wav=False):
            return speech.Spoken(audio=b"x", ext="wav", duration=0.1)

    monkeypatch.setattr(speech, "_engine", Whole())
    assert speech.speak("hi", "v", on_audio=got.append).audio == b"x" and got == [b"abc"]


# ---- the first sentence first ------------------------------------------------------------------------------------------


def test_the_first_sentence_is_said_at_once_and_the_rest_goes_on_without_saying_it_again(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("does the import lose rows?", typed=True)
            await call.turns.next(timeout=1)
            first = await (await client.post("/api/reply", json={"id": "t1", "first": "No, it loses none."},
                                             headers=AUTH)).json()
            await settle(call)
            mid = await (await client.get("/api/state", headers=AUTH)).json()
            rest = await reply(client, call, "No, it loses none. Bad rows go to the rejects table with the reason.")
            await settle(call)
            return first, mid, rest, [dict(e) for e in call.entries if e["who"] == "claude"], fake.spoken, call.turns.working

    first, mid, rest, answers, said, working = run(go())
    assert first == {"ok": True, "first": True}
    assert mid["working"] is True  # the turn stays open for the rest
    assert [e["text"] for e in answers] == ["No, it loses none.", "Bad rows go to the rejects table with the reason."]
    assert answers[0]["lead"] is True and answers[1]["follows"] == answers[0]["id"]
    assert said == ["No, it loses none.", "Bad rows go to the rejects table with the reason."]
    assert rest == {"ok": True, "board_problems": []} and working is False


def test_a_rest_that_does_not_repeat_the_first_sentence_is_said_whole(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("q", typed=True)
            await call.turns.next(timeout=1)
            await client.post("/api/reply", json={"id": "t1", "first": "Yes."}, headers=AUTH)
            await reply(client, call, "Yesterday's run shows it.")
            await settle(call)
            return spoken(call)

    assert run(go()) == ["Yes.", "Yesterday's run shows it."]  # "Yesterday" is not "Yes"


def test_a_rest_that_only_repeats_the_first_sentence_closes_the_turn_and_says_nothing_more(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("q", typed=True)
            await call.turns.next(timeout=1)
            await client.post("/api/reply", json={"id": "t1", "first": "Yes, it does."}, headers=AUTH)
            out = await reply(client, call, "Yes, it does.")
            await settle(call)
            return out, spoken(call), call.turns.working

    out, said, working = run(go())
    assert out["ok"] is True and "whole answer" in out["note"] and said == ["Yes, it does."] and working is False


def test_the_first_sentence_is_refused_with_a_board_too_many_words_or_other_fields(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("q", typed=True)
            await call.turns.next(timeout=1)
            out = []
            for body in ({"first": "Look. [[show table | T]]|a|\n|-|\n|1|[[/show]]"},
                         {"first": " ".join(["word"] * (talk.LEAD_MAX_WORDS + 1)) + "."},
                         {"first": "Yes.", "text": "the rest"}, {"first": "Yes.", "end": True}, {"first": "  "}):
                r = await client.post("/api/reply", json={"id": "t1", **body}, headers=AUTH)
                out.append((r.status, (await r.json())["error"]))
            nobody = await client.post("/api/reply", json={"id": "t9", "first": "Yes."}, headers=AUTH)
            return out, nobody.status, spoken(call), call.turns.working

    out, nobody, said, working = run(go())
    assert [s for s, _ in out] == [400] * 5 and nobody == 404
    assert "no [[...]] tag" in out[0][1] and f"over {talk.LEAD_MAX_WORDS} words" in out[1][1]
    assert said == [] and working is True


def test_a_second_first_sentence_and_one_for_a_turn_the_user_added_to_say_nothing(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("q", typed=True)
            await call.turns.next(timeout=1)
            await client.post("/api/reply", json={"id": "t1", "first": "Yes."}, headers=AUTH)
            twice = await (await client.post("/api/reply", json={"id": "t1", "first": "No."}, headers=AUTH)).json()
            await reply(client, call, "Because of the schema.")
            call.offer("next", typed=True)
            await call.turns.next(timeout=1)
            call.offer("and also this", typed=True)  # added while Claude works on t2
            amended = await (await client.post("/api/reply", json={"id": "t2", "first": "Maybe."}, headers=AUTH)).json()
            await settle(call)
            return twice, amended, spoken(call)

    twice, amended, said = run(go())
    assert "said already" in twice["ignored"] and "added to this question" in amended["ignored"]
    assert said == ["Yes.", "Because of the schema."]


def test_a_first_sentence_for_a_cancelled_turn_is_not_said_and_tells_the_session(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            entry = call.offer("q", typed=True)
            await call.turns.next(timeout=1)
            call.cancel(entry["id"])
            out = await (await client.post("/api/reply", json={"id": "t1", "first": "Yes."}, headers=AUTH)).json()
            return out, spoken(call)

    out, said = run(go())
    assert out["cancelled"] is True and said == []


def test_the_first_sentence_of_a_turn_survives_a_handover(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("q", typed=True)
            await call.turns.next(timeout=1)
            await client.post("/api/reply", json={"id": "t1", "first": "Yes."}, headers=AUTH)
            await settle(call)
            return call.snapshot()

    snap = run(go())
    again = talk.Call.restore(snap)
    assert again.leads == {"t1": 1}
    assert again.without_lead("t1", "Yes. And more.") == "And more."


def test_reply_first_on_the_command_line_says_the_sentence_and_keeps_the_turn_open(tmp_path):
    state = tmp_path / "state.json"

    async def go():
        async with running_app(tmp_path) as (client, ctl, log):
            write_state(state, client.server.port)
            ctl.turns.offer("d1", [{"who": "you", "text": "hi"}])
            await ctl.turns.next(timeout=1)
            first = await finish(await client_proc(state, "reply", "d1", "--first", "Yes, it works."))
            rest = await finish(await client_proc(state, "reply", "d1"), "Yes, it works. The test proves it.")
            mixed = await finish(await client_proc(state, "reply", "d1", "--first", "x", "--end"))
            return first, rest, mixed, spoken(ctl)

    (c1, out1, _), (c2, out2, _), (c3, _, err3), said = run(go())
    assert c1 == 0 and out1.startswith("first: said") and c2 == 0 and out2.strip() == "sent"
    assert said == ["Yes, it works.", "The test proves it."]
    assert c3 == 2 and "--first" in err3


# ---- words while the user speaks ---------------------------------------------------------------------------------------


async def pieces(client, rid, n, start=0, lang="en"):
    out = []
    for seq in range(start, start + n):
        r = await client.post(f"/api/listen/piece?rid={rid}&seq={seq}&lang={lang}", data=b"\x01\x00" * 800, headers=AUTH)
        out.append(await r.json())
    return out


async def done(client, rid, count):
    r = await client.post(f"/api/listen?draft=1&lang=en&rid={rid}&pieces={count}", data=silent_wav(0.5), headers=AUTH)
    return await r.json()


def test_a_recording_sent_in_pieces_is_heard_while_the_user_speaks_and_done_gets_its_words(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens = True
            sent = await pieces(client, "rec-1", 3)
            words = await done(client, "rec-1", 3)
            return sent, words, fake.listeners, fake.languages, call.listeners

    sent, words, made, transcribed, left = run(go())
    assert sent == [{"ok": True}] * 3
    assert words == {"text": "hello there (heard while speaking)"}
    assert len(made) == 1 and len(made[0].pieces) == 3 and made[0].finished and made[0].language == "en"
    assert transcribed == [] and left == {}  # the whole recording was never heard again


def test_each_piece_answers_with_the_words_heard_so_far_when_the_engine_has_them(tmp_path):
    from helpers import FakeListener

    class Guessing(FakeListener):
        def heard_so_far(self):
            return " ".join(["hello", "there", "friend"][:len(self.pieces)])

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens = True
            fake.listener_class = Guessing
            return await pieces(client, "rec-9", 3)

    assert run(go()) == [{"ok": True, "partial": "hello"}, {"ok": True, "partial": "hello there"},
                         {"ok": True, "partial": "hello there friend"}]


def test_a_recording_missing_a_piece_is_heard_whole_after_done(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens = True
            await pieces(client, "rec-2", 2)
            gap = await pieces(client, "rec-2", 1, start=3)  # piece 2 never came
            words = await done(client, "rec-2", 4)
            short = await pieces(client, "rec-3", 2)
            fewer = await done(client, "rec-3", 3)  # the page says it sent three
            return gap, words, fewer, fake.listeners

    gap, words, fewer, made = run(go())
    assert gap == [{"stream": False}]
    assert words == {"text": "hello there"} and fewer == {"text": "hello there"}
    assert all(m.cancelled and not m.finished for m in made)


def test_an_engine_that_takes_only_a_whole_recording_says_so_and_done_still_works(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            sent = await pieces(client, "rec-4", 2)
            words = await done(client, "rec-4", 2)
            return sent, words

    sent, words = run(go())
    assert sent == [{"stream": False}] * 2 and words == {"text": "hello there"}


def test_a_lost_stream_falls_back_to_the_whole_recording(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens = True
            await pieces(client, "rec-5", 2)
            real = fake.listeners[0].finish
            fake.listeners[0].finish = lambda timeout=0: (_ for _ in ()).throw(talk.speech.SpeechError("Azure lost it"))
            words = await done(client, "rec-5", 2)
            return words, real

    words, _ = run(go())
    assert words == {"text": "hello there"}


def test_a_cancelled_or_forgotten_recording_closes_its_recogniser(tmp_path, monkeypatch):
    monkeypatch.setattr(talk, "LISTENER_IDLE_S", 0)

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens = True
            await pieces(client, "rec-6", 1)
            cancel = await (await client.post("/api/listen/piece?rid=rec-6&cancel=1", headers=AUTH)).json()
            await pieces(client, "rec-7", 1)
            await asyncio.sleep(0.01)
            await pieces(client, "rec-8", 1)  # rec-7 went quiet longer than LISTENER_IDLE_S
            await asyncio.sleep(0.05)
            bad = await client.post("/api/listen/piece?rid=x&seq=0", data=b"", headers=AUTH)
            stranger = await client.post("/api/listen/piece?rid=rec-9&seq=0", data=b"")
            return cancel, [m.cancelled for m in fake.listeners], bad.status, stranger.status, list(call.listeners)

    cancel, cancelled, bad, stranger, left = run(go())
    assert cancel == {"ok": True} and cancelled[:2] == [True, True]
    assert bad == 400 and stranger == 403 and left == ["rec-8"]
