"""The listening log (talk_heard.py): the row and its groups, what a meeting and "Only me" write into it, the route that reads
it, the confidence Azure gives, the microphone-or-computer label and the speaker label. No network and no Azure: the speech
engine and the speaker separation are stand-ins."""
import json
import time
from types import SimpleNamespace

import azure_speech
import talk
import talk_heard as th
import talk_meeting as tm
from helpers import AUTH, add_call, run, running_server, silent_wav
from test_frontdesk import Runner, listen
from test_meeting import StubEars, hear, post, stubbed, until

KEYS = {"n", "rev", "at", "mode", "text", "audio_s", "confidence", "source", "speaker", "verdict", "group", "why"}


def log_in(tmp_path):
    return th.HeardLog(lambda: tmp_path / "note")


# ---- the row, its groups and the file ----

def test_a_row_has_the_contracts_fields_and_each_verdict_its_group(tmp_path):
    log = log_in(tmp_path)
    row = log.add("meeting", "followup", "Within 20 s of her answer.", text="And who signs it off?", at=100.0, audio_s=1.4,
                  confidence=0.87, source="mic")
    assert set(row) == KEYS
    assert (row["n"], row["rev"], row["group"], row["speaker"]) == (1, 1, "reached", None)
    groups = {"reached": ["call", "addition", "followup", "sent"], "kept": ["heard"], "control": ["command", "window", "held"],
              "dropped": ["echo", "dropped", "paused", "skipped", "nowords", "backchannel", "ignored", "lost"], "answer": ["answer"]}
    assert {v: g for g, vs in groups.items() for v in vs} == th.GROUPS


def test_rows_are_appended_with_a_call_wide_rev_and_the_last_version_of_a_row_wins(tmp_path):
    log = log_in(tmp_path)
    a = log.add("meeting", "heard", "Not said to her.", text="one", at=1.0, audio_s=1.0)
    b = log.add("meeting", "heard", "Not said to her.", text="two", at=3.0, audio_s=1.0)
    log.update(a["n"], speaker="Speaker 2")
    assert (a["n"], b["n"], log.rev) == (1, 2, 3)
    lines = (tmp_path / "note" / "heard.jsonl").read_text().splitlines()
    assert len(lines) == 3 and json.loads(lines[2])["n"] == 1 and json.loads(lines[2])["rev"] == 3
    assert [(r["n"], r["rev"], r["speaker"]) for r in log.since(0)["rows"]] == [(1, 3, "Speaker 2"), (2, 2, None)]
    assert [r["n"] for r in log.since(2)["rows"]] == [1] and log.since(3) == {"rows": [], "rev": 3, "names": {}}
    assert th.read(tmp_path / "note", 0) == log.since(0)
    assert log.update(1, speaker="Speaker 2") is None and log.rev == 3   # nothing changed: no new rev


def test_a_log_carries_on_from_its_file_and_a_cut_line_is_skipped(tmp_path):
    first = log_in(tmp_path)
    first.add("live", "sent", th.SENT, text="hello")
    with (tmp_path / "note" / "heard.jsonl").open("a") as f:
        f.write('{"n": 2, "rev"')
    second = log_in(tmp_path)
    row = second.add("live", "sent", th.SENT, text="again")
    assert (row["n"], row["rev"]) == (2, 2)
    assert th.read(tmp_path / "nowhere") == {"rows": [], "rev": 0, "names": {}}


def test_wav_seconds():
    assert th.wav_seconds(silent_wav(1.5)) == 1.5 and th.wav_seconds(b"nonsense") is None


# ---- a meeting ----

def meeting_rows(call):
    return [(r["verdict"], r["group"], r["why"]) for r in call.heard.since(0)["rows"]]


def test_a_meeting_logs_every_verdict_even_the_ones_that_return_early(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "we agreed to launch on Friday")
            await hear(call, ears, fake, "Hey Mandy, when do we launch?")
            await hear(call, ears, fake, "Mandy")
            await hear(call, ears, fake, "Mandy, stop")
            call.meeting.voice_start, call.meeting.voice_end = time.time() - 1, time.time() + 5
            await hear(call, ears, fake, "uh huh")                       # her own voice, two words: echo, then returns
            call.meeting.voice_start = call.meeting.voice_end = 0.0
            await hear(call, ears, fake, "Mandy, stop listening")
            await hear(call, ears, fake, "this is dropped")              # paused: returns early
            await hear(call, ears, fake, "Mandy, listen again")
            await hear(call, ears, fake, "")                             # sound, no words
            call.meeting.window_until = 0.0
            call.meeting.answer_ended_at = time.time() - 3
            await hear(call, ears, fake, "John, can you check the numbers?")
            await hear(call, ears, fake, "what about the budget?")
            return call

    call = run(go())
    rows = call.heard.since(0)["rows"]
    assert [r["verdict"] for r in rows] == ["heard", "call", "window", "command", "echo", "command", "paused", "command",
                                            "nowords", "heard", "followup"]
    assert {r["mode"] for r in rows} == {"meeting"} and [r["n"] for r in rows] == list(range(1, 12))
    by = {r["verdict"] + str(i): r for i, r in enumerate(rows)}
    assert by["heard0"]["why"] == "Not said to her: no name, kept for the notes." and by["heard0"]["group"] == "kept"
    assert by["call1"]["why"] == "Her name at the start." and by["call1"]["text"] == "Hey Mandy, when do we launch?"
    assert by["window2"]["group"] == "control" and by["command3"]["why"] == 'Her name, then the command "stop".'
    assert by["echo4"]["why"] == "Her own voice, still in the room." and by["echo4"]["group"] == "dropped"
    assert by["paused6"]["why"] == "Listening is paused." and by["paused6"]["text"] == "this is dropped"
    assert by["nowords8"]["text"] == "" and by["nowords8"]["audio_s"] == 0.5 and by["nowords8"]["group"] == "dropped"
    assert by["heard9"]["why"] == "Starts with another person's name, so not a follow-up."
    assert by["followup10"]["why"] == "Within 20 s of her answer." and by["followup10"]["audio_s"] == 0.5
    assert all(r["why"] and set(r) == KEYS for r in rows)
    note = (call.note_dir or call.out_dir) / "heard.jsonl"
    assert len(note.read_text().splitlines()) == 11


def test_a_repeat_of_her_answer_is_logged_as_an_echo(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "Mandy, when do we launch?")
            you = next(e for e in call.entries if e["who"] == "you")
            await call.answer_turn(call.turn_of[you["id"]], "About the launch: Friday it is.")
            await hear(call, ears, fake, "About the launch: Friday it is.")
            return call

    call = run(go())
    assert [r["verdict"] for r in call.heard.since(0)["rows"]][-1] == "echo"
    assert call.heard.since(0)["rows"][-1]["why"] == "Repeats her own answer from the speakers."


def test_her_released_answer_is_an_answer_row_when_it_is_released(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            await hear(call, ears, fake, "Mandy, when do we launch?")
            you = next(e for e in call.entries if e["who"] == "you")
            ears.speaking = 1.0
            first = await call.answer_turn(call.turn_of[you["id"]], "About the launch: Friday.")
            before = [r["verdict"] for r in call.heard.since(0)["rows"]]
            ears.speaking = 0.0
            ears.on_silence(1.5)
            await until(lambda: first["id"] in call.meeting.released)
            return before, call.heard.since(0)["rows"]

    before, rows = run(go())
    assert before == ["call"]
    answer = rows[-1]
    assert answer["verdict"] == "answer" and answer["group"] == "answer" and answer["text"] == "About the launch: Friday."
    assert answer["audio_s"] and answer["why"]


def test_confidence_and_the_state_revision_reach_the_log_and_the_page(tmp_path, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            monkeypatch.setattr(talk.speech, "transcribe_detailed", lambda wav, language: (fake.heard, 0.87))
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            before = (await (await client.get("/api/state", headers=AUTH)).json())["heard_rev"]
            await hear(call, StubEars.made[0], fake, "we agreed to launch on Friday")
            after = (await (await client.get("/api/state", headers=AUTH)).json())["heard_rev"]
            return before, after, call

    before, after, call = run(go())
    assert (before, after) == (0, 1) and call.heard.since(0)["rows"][0]["confidence"] == 0.87


# ---- the microphone or the computer ----

def test_the_source_is_the_input_with_more_energy_over_the_sounds_time():
    levels = [(10.0, 0.01, 0.20), (10.2, 0.02, 0.30), (11.0, 0.40, 0.01), (11.2, 0.50, 0.02), (20.0, 0.9, 0.0)]
    assert th.source_of(levels, 9.9, 10.3) == "mic"
    assert th.source_of(levels, 10.9, 11.2) == "computer"
    assert th.source_of(levels, 50.0, 51.0) is None and th.source_of([], 0, 1) is None
    assert th.source_of([(1.0, 0.1, 0.1)], 0.5, 1.5) is None


def test_a_meeting_row_says_which_input_carried_the_sound(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            stubbed(server)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            for _ in range(3):
                ears.on_level(0.01, 0.20)                                # the microphone is loud
            await hear(call, ears, fake, "we agreed to launch on Friday")
            await asyncio_sleep(0.6)
            for _ in range(3):
                ears.on_level(0.30, 0.01)                                # the computer is loud
            await hear(call, ears, fake, "the budget is fixed")
            return [r["source"] for r in call.heard.since(0)["rows"]]

    assert run(go()) == ["mic", "computer"]


async def asyncio_sleep(seconds):
    import asyncio
    await asyncio.sleep(seconds)


# ---- "Only me" and live ----

def test_only_me_logs_the_front_desks_decisions_and_what_it_sent(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            call.frontdesk_runner = Runner("HOLD")
            fake.heard = "one two"
            await listen(client)
            fake.heard = "we should really go and get some lunch soon"
            await listen(client)
            fake.heard = "Claude, what is a mutex?"
            await listen(client)
            fake.heard = ""
            await listen(client)
            return call.heard.since(0)["rows"]

    rows = run(go())
    assert [(r["verdict"], r["group"], r["mode"]) for r in rows] == [
        ("skipped", "dropped", "only_me"), ("held", "control", "only_me"), ("sent", "reached", "only_me"),
        ("nowords", "dropped", "only_me")]
    assert rows[0]["why"] == "The front desk judged it not meant for the assistant." and rows[0]["text"] == "one two"
    assert rows[1]["why"] == th.FRONT_DESK_HELD and rows[2]["why"] == "Sent to the assistant."
    assert rows[3]["text"] == "" and rows[3]["audio_s"] == 1.0 and rows[0]["audio_s"] == 1.0


def test_live_logs_commands_keyword_ignored_dangling_and_dictation_is_not_logged(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            fake.heard = "stop"
            await listen(client, "live=1")
            fake.heard = "random words that are for nobody"
            await listen(client, "live=1&keyword=1")
            fake.heard = "tell me about the planning and"
            await listen(client, "live=1")
            fake.heard = "dictate this into the field"
            await listen(client, "draft=1")
            fake.heard = ""
            await listen(client, "draft=1")
            fake.heard = "tell me about the mutex"
            await listen(client, "live=1&resting=1")
            return call.heard.since(0)["rows"]

    rows = run(go())
    assert [(r["verdict"], r["mode"]) for r in rows] == [("command", "live"), ("ignored", "live"), ("held", "live"),
                                                         ("paused", "live")]
    assert rows[1]["why"] == th.IGNORED and rows[2]["why"] == th.DANGLING and rows[2]["group"] == "control"


def test_the_live_recording_carries_the_confidence_of_the_recogniser(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            fake.listens = True

            class Listener:
                confidence = 0.9

                def write(self, pcm):
                    pass

                def finish(self, timeout=0):
                    return "Claude, what is a mutex?"

                def cancel(self):
                    pass

            fake.listener_class = lambda fk, language: Listener()
            await client.post("/api/listen/piece?rid=abcd&seq=0", data=b"\0\0", headers=AUTH)
            await (await client.post("/api/listen?live=1&rid=abcd&pieces=1", data=silent_wav(), headers=AUTH)).json()
            return call.heard.since(0)["rows"]

    rows = run(go())
    assert rows[0]["verdict"] == "sent" and rows[0]["confidence"] == 0.9


# ---- the route ----

def test_the_route_gives_rows_since_a_rev_for_a_call_an_ended_call_and_a_past_note(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            call.heard.add("live", "sent", th.SENT, text="one", at=1.0)
            call.heard.add("live", "sent", th.SENT, text="two", at=2.0)
            call.heard.update(1, text="one!")
            everything = await (await client.get("/api/heard", headers=AUTH)).json()
            later = await (await client.get("/api/heard?since=2", headers=AUTH)).json()
            nothing_new = await (await client.get("/api/heard?since=3", headers=AUTH)).json()
            bad = await client.get("/api/heard?since=x", headers=AUTH)
            nobody = await client.get("/api/heard")
            call.end("done")
            ended = await (await client.get("/api/heard?since=1", headers=AUTH)).json()
            folder = server.calls and (call.note_dir or call.out_dir)
            past = tmp_path / "data-notes"
            return everything, later, nothing_new, bad.status, nobody.status, ended, folder

    everything, later, nothing_new, bad, nobody, ended, folder = run(go())
    assert everything["rev"] == 3 and [(r["n"], r["text"], r["rev"]) for r in everything["rows"]] == [(1, "one!", 3), (2, "two", 2)]
    assert [r["n"] for r in later["rows"]] == [1] and nothing_new == {"rows": [], "rev": 3, "names": {}}
    assert bad == 400 and nobody in (401, 403)
    assert [r["n"] for r in ended["rows"]] == [1, 2] and folder.joinpath("heard.jsonl").exists()


def test_a_past_note_is_read_from_its_folder(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    (notes / "old-note").mkdir(parents=True)
    log = th.HeardLog(lambda: notes / "old-note")
    log.add("meeting", "heard", "Not said to her.", text="back then", at=5.0, audio_s=1.0)
    log.update(1, speaker="Speaker 1")
    monkeypatch.setattr(talk, "DATA_DIR", tmp_path)

    async def go():
        async with running_server() as (client, server, fake):
            found = await client.get("/api/heard?note=old-note&since=0")
            missing = await client.get("/api/heard?note=never-was")
            return found.status, await found.json(), missing.status

    status, body, missing = run(go())
    assert status == 200 and missing == 404
    assert body["rev"] == 2 and body["rows"][0]["text"] == "back then" and body["rows"][0]["speaker"] == "Speaker 1"


# ---- the confidence ----

def test_confidence_is_averaged_by_the_length_of_each_phrase():
    assert azure_speech.average_confidence([(10, 0.9), (30, 0.5)]) == 0.6
    assert azure_speech.average_confidence([(10, 0.9), (30, None)]) == 0.9
    assert azure_speech.average_confidence([(10, None)]) is None and azure_speech.average_confidence([]) is None


def test_the_confidence_is_read_from_the_detailed_result():
    sdk = SimpleNamespace(PropertyId=SimpleNamespace(SpeechServiceResponse_JsonResult="json"))

    def result(raw):
        return SimpleNamespace(properties=SimpleNamespace(get=lambda key: raw))

    best = json.dumps({"RecognitionStatus": "Success", "NBest": [{"Confidence": 0.87, "Display": "Hi."}, {"Confidence": 0.2}]})
    assert azure_speech._confidence_of(sdk, result(best)) == 0.87
    for raw in ("", "{}", '{"NBest": []}', "not json", None):
        assert azure_speech._confidence_of(sdk, result(raw)) is None


def test_the_local_engine_gives_no_confidence(monkeypatch):
    monkeypatch.setattr(talk.speech, "transcribe", lambda audio, language=None: "hello")
    assert talk.speech.transcribe_detailed(b"", None) == ("hello", None)


# ---- the speaker ----

def test_a_speaker_is_set_on_the_row_it_overlaps_most_and_the_rev_moves(tmp_path):
    log = log_in(tmp_path)
    a = log.add("meeting", "heard", "x", text="one", at=100.0, audio_s=4.0)
    b = log.add("meeting", "heard", "x", text="two", at=105.0, audio_s=2.0)
    log.speaker_heard(100.5, 103.5, "Speaker 1")
    log.speaker_heard(103.5, 104.0, "Speaker 2")
    log.speaker_heard(105.0, 106.5, "Speaker 2")
    rows = {r["n"]: r for r in log.since(0)["rows"]}
    assert rows[a["n"]]["speaker"] == "Speaker 1" and rows[b["n"]]["speaker"] == "Speaker 2"
    assert log.rev > b["rev"]
    mark = log.rev
    log.speaker_heard(300.0, 301.0, "Speaker 3")          # overlaps nothing
    assert log.rev == mark


def test_a_speaker_that_arrives_before_its_row_is_still_applied(tmp_path):
    log = log_in(tmp_path)
    log.speaker_heard(100.0, 102.0, "Speaker 2")
    row = log.add("meeting", "heard", "x", text="one", at=100.2, audio_s=1.5)
    assert row["speaker"] == "Speaker 2" and row["rev"] == 1
    only_me = log.add("only_me", "sent", th.SENT, text="two", at=100.2, audio_s=1.5)
    assert only_me["speaker"] is None


def test_the_separator_maps_azure_results_to_speaker_labels(monkeypatch):
    got = []
    sep = azure_speech.Separator.__new__(azure_speech.Separator)
    sep.on_speaker, sep.on_failure, sep.failed, sep.stream, sep.transcriber = lambda *a: got.append(a), None, False, None, None
    sep._transcribed(SimpleNamespace(result=SimpleNamespace(speaker_id="Guest-2", offset=25_000_000, duration=15_000_000)))
    sep._transcribed(SimpleNamespace(result=SimpleNamespace(speaker_id="Unknown", offset=0, duration=1)))
    assert got == [(2.5, 4.0, "Speaker 2")]
    assert [azure_speech.Separator.label_of(x) for x in ("Guest-1", "guest-12", "Unknown", "")] == ["Speaker 1", "Speaker 12", None, None]


def test_a_separator_that_cannot_start_says_why_once_and_never_raises(monkeypatch):
    told = []

    def no_sdk():
        raise azure_speech.SpeechError("no SDK here")

    monkeypatch.setattr(azure_speech, "_sdk", no_sdk)
    sep = azure_speech.Separator(lambda *a: None, told.append, "en")
    sep.write(b"\0\0")
    sep.stop()
    assert sep.failed and len(told) == 1 and "no SDK here" in told[0]


class SeparatingEars(StubEars):
    """The stand-in ears, with the sound hook and the start time the real ones have."""
    stream_start = 1000.0
    on_pcm = None


class FakeSeparator:
    made: list = []

    def __init__(self, on_speaker, on_failure, language):
        self.on_speaker, self.on_failure, self.language = on_speaker, on_failure, language
        self.written, self.stopped, self.failed = [], False, False
        FakeSeparator.made.append(self)

    def write(self, pcm):
        self.written.append(pcm)

    def stop(self):
        self.stopped = True


def test_the_meetings_sound_feeds_the_separator_which_labels_rows_and_stops_with_the_meeting(tmp_path, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path, language="en")
            stubbed(server)
            server.ears_factory = SeparatingEars
            FakeSeparator.made = []
            monkeypatch.setattr(talk.speech, "separator", FakeSeparator, raising=False)
            await post(client, "/api/handsfree", {"on": True, "mode": "meeting", "name": "Mandy"})
            ears = StubEars.made[0]
            sep = FakeSeparator.made[0]
            ears.on_pcm(b"\x01\x02")
            await hear(call, ears, fake, "we agreed to launch on Friday", at=1010.5)    # starts at 1010.0
            sep.on_speaker(9.9, 10.4, "Speaker 2")                                      # 1009.9 .. 1010.4 from the stream's start
            await until(lambda: call.heard.since(0)["rows"][0]["speaker"])
            rev = call.heard.rev
            await post(client, "/api/handsfree", {"on": False, "mode": "meeting"})
            return sep, call.heard.since(rev - 1)["rows"], rev, call

    sep, rows, rev, call = run(go())
    assert sep.written == [b"\x01\x02"] and sep.language == "en" and sep.stopped
    assert rows[0]["speaker"] == "Speaker 2" and rows[0]["verdict"] == "heard" and rev == 2


def test_a_separator_that_fails_or_is_off_never_touches_the_meeting(tmp_path, monkeypatch):
    async def go(setting):
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path, call_id=f"c{setting}", token=f"t{setting}")
            stubbed(server)
            server.ears_factory = SeparatingEars
            FakeSeparator.made = []
            monkeypatch.setenv("TALK_DIARIZE", setting)
            monkeypatch.setattr(talk.speech, "separator", FakeSeparator, raising=False)
            started = await client.post("/api/handsfree", json={"on": True, "mode": "meeting", "name": "Mandy"},
                                        headers={"X-Talk-Token": f"t{setting}"})
            ears = StubEars.made[0]
            if FakeSeparator.made:
                FakeSeparator.made[0].failed = True
            ears.on_pcm(b"\x01\x02")                       # a failed separator is dropped on the next sound
            await hear(call, ears, fake, "we agreed to launch on Friday")
            return started.status, len(FakeSeparator.made), call.separator, [r["verdict"] for r in call.heard.since(0)["rows"]]

    assert run(go("0")) == (200, 0, None, ["heard"])
    assert run(go("1")) == (200, 1, None, ["heard"])


def test_talk_diarize_is_a_passed_setting():
    import talk_service
    assert "TALK_DIARIZE" in talk_service.PASSED


# ---- speaker names ----

def test_a_speaker_label_is_named_renamed_and_removed_and_every_read_carries_the_whole_map(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            call.heard.add("meeting", "heard", "x", text="one", at=1.0, audio_s=1.0)
            rev0 = call.heard.rev
            v0 = (await (await client.get("/api/state", headers=AUTH)).json())["v"]
            first = await client.post("/api/heard/name", json={"speaker": "Speaker 3", "name": "  Ana "}, headers=AUTH)
            await client.post("/api/heard/name", json={"speaker": "Speaker 1", "name": "Bo"}, headers=AUTH)
            state = await (await client.get("/api/state", headers=AUTH)).json()
            read = await (await client.get(f"/api/heard?since={rev0 + 2}", headers=AUTH)).json()
            same = await client.post("/api/heard/name", json={"speaker": "Speaker 1", "name": "Bo"}, headers=AUTH)
            bad = await client.post("/api/heard/name", json={"name": "x"}, headers=AUTH)
            removed = await client.post("/api/heard/name", json={"speaker": "Speaker 3", "name": ""}, headers=AUTH)
            call.end("done")
            ended = await client.post("/api/heard/name", json={"speaker": "Speaker 1", "name": "Z"}, headers=AUTH)
            note = await client.post("/api/heard/name?note=old", json={"speaker": "Speaker 1", "name": "Z"})
            return (rev0, v0, first.status, await first.json(), state, read, same.status, bad.status, await removed.json(),
                    ended.status, note.status, call)

    rev0, v0, first, body, state, read, same, bad, removed, ended, note, call = run(go())
    assert first == 200 and body["names"] == {"Speaker 3": "Ana"} and body["rev"] == rev0 + 1
    assert state["heard_rev"] == rev0 + 2 and state["v"] != v0
    assert read["rows"] == [] and read["names"] == {"Speaker 3": "Ana", "Speaker 1": "Bo"}
    assert same == 200 and bad == 400 and removed["names"] == {"Speaker 1": "Bo"}
    assert ended == 409 and note == 409
    assert json.loads((call.note_dir or call.out_dir).joinpath("speakers.json").read_text()) == {"Speaker 1": "Bo"}


def test_a_past_note_reads_its_speaker_names(tmp_path, monkeypatch):
    folder = tmp_path / "notes" / "old-note"
    folder.mkdir(parents=True)
    log = th.HeardLog(lambda: folder)
    log.add("meeting", "heard", "x", text="hi", at=1.0, audio_s=1.0)
    log.name_speaker("Speaker 2", "Ana")
    monkeypatch.setattr(talk, "DATA_DIR", tmp_path)

    async def go():
        async with running_server() as (client, server, fake):
            return await (await client.get("/api/heard?note=old-note")).json()

    body = run(go())
    assert body["names"] == {"Speaker 2": "Ana"} and len(body["rows"]) == 1
    assert th.HeardLog(lambda: folder).since(0)["names"] == {"Speaker 2": "Ana"}


def test_a_key_that_allows_one_transcription_turns_speaker_separation_off_and_hears_the_line_again():
    import talk_heard
    err = Exception("Azure speech to text failed: Error code: 4429. Error details: The number of parallel requests exceeded "
                    "the number of allowed concurrent transcriptions.")
    assert talk_heard.too_many_transcriptions(err)
    assert talk_heard.GROUPS["lost"] == "dropped"
    assert "fewer transcriptions" in talk_heard.lost_why(err)
    assert talk_heard.lost_why(Exception("Timeout. More")) == "Azure could not turn it into words: Timeout."
