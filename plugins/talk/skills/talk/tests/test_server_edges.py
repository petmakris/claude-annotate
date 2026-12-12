"""What a restart, a broken connection, odd bytes or two requests at once must not break on the server side: each test
here stands for a defect that was found and fixed (10 December 2026)."""
import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

import azure_speech
import talk
import talk_answerer as ans
import talk_gate
import talk_personas as per
import talk_service
from helpers import AUTH, CALL, SKILL_DIR, TOKEN, add_call, make_args, run, running_app, running_server
from live_turns import TurnQueue
from test_answerer import answers, claude, note, say, speech_is_ready, until  # noqa: F401
from test_answerer_restart import forget, pgid_of, restart, run_dir

files = talk.talk_files


# ---- a run of Claude and a restart ------------------------------------------------------------------------------------


def said_by_claude(call):
    return [e["text"] for e in call.entries if e["who"] == "claude"]


def test_a_run_cut_off_by_a_restart_is_resumed_with_its_own_words_and_what_was_said_meanwhile_runs_once(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")

    async def go():
        async with running_server() as (client, old, fake):
            call, headers = await note(client, old)
            await say(client, headers, "First job.")
            await until(lambda: claude.runs() and call.turns.open_ids)
            await say(client, headers, "Second job.")
            pid = pgid_of(call)
            port = await restart(old, call.id)
            os.killpg(pid, signal.SIGKILL)
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "0")
        async with running_server() as (client, new, fake):
            new.port = port
            talk.adopt_calls(new)
            kept = new.calls[call.id]
            await until(lambda: len(said_by_claude(kept)) == 2)
            await asyncio.sleep(0.5)
            kept.end("test over")
        forget(call)

    run(go())
    prompts = [r["argv"][r["argv"].index("--") + 1] for r in claude.runs()]
    assert prompts == ["First job.", ans.CONTINUE_MESSAGE + "First job.", "Second job."]


def test_a_run_whose_question_was_replaced_is_ended_after_a_restart_and_never_works_beside_the_new_one(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")

    async def go():
        async with running_server() as (client, old, fake):
            call, headers = await note(client, old)
            made = await say(client, headers, "Paint it red.")
            await until(lambda: claude.runs() and call.turns.open_ids)
            await say(client, headers, "Paint it blue.", replaces=made["entry"]["id"])
            pid = pgid_of(call)
            port = await restart(old, call.id)
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "0")
        try:
            async with running_server() as (client, new, fake):
                new.port = port
                talk.adopt_calls(new)
                kept = new.calls[call.id]
                await until(lambda: answers(kept))
                ended = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
                earlier = kept.turn_view()["earlier"]
                kept.end("test over")
        finally:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        forget(call)
        return ended, earlier

    ended, earlier = run(go())
    assert ended == "" or ended.startswith("Z")   # gone (or a dead child of this test, never waited for)
    assert earlier == 0                           # the page does not say Claude may still be finishing the earlier question


def test_words_waiting_when_a_server_stops_stay_after_the_words_being_worked_on(tmp_path):
    async def go():
        call = talk.Call(make_args(), "Order", tmp_path / "out")
        call.offer("First.", typed=True)
        await call.turns.next(0)
        call.offer("Second.", typed=True)
        call.reoffer_open()
        event = await call.turns.next(0)
        return event["id"], [line["text"] for line in event["said"]]

    assert run(go()) == ("t1", ["First.", "Second."])


def test_a_run_that_fails_after_its_question_was_replaced_leaves_the_correction_to_be_answered(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "1.5")
    monkeypatch.setenv("FAKE_CLAUDE_TURNS", "0")   # a run that ends with no answer

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            made = await say(client, headers, "Paint it red.")
            await until(lambda: claude.runs() and call.turns.open_ids)
            await asyncio.sleep(0.3)   # the fake has read its settings
            monkeypatch.setenv("FAKE_CLAUDE_TURNS", "1")
            monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "0")
            await say(client, headers, "Paint it blue.", replaces=made["entry"]["id"])
            await until(lambda: said_by_claude(call) or call.not_picked)
            return [e["text"] for e in answers(call)], call.not_picked

    assert run(go()) == (["echo: Paint it blue."], None)


def test_an_error_while_a_turn_is_answered_is_said_and_the_turn_is_not_worked_on_for_ever(claude, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("the folder list broke")

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            monkeypatch.setattr(ans, "project_folders", broken)
            await say(client, headers, "Hello")
            await until(lambda: call.not_picked or not call.turns.pending_id)
            await asyncio.sleep(0.2)
            return call.not_picked, call.turns.working, call.turns.stalled

    why, working, stalled = run(go())
    assert "the folder list broke" in (why or "") and not working and stalled


def test_an_answer_that_comes_after_the_call_was_ended_is_kept_in_the_note(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "1.5")
    monkeypatch.setattr(talk, "END_COLLECT_S", 0.05)
    monkeypatch.setattr(talk, "END_GRACE_S", 0.05)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            await say(client, headers, "Slowly.")
            await until(lambda: claude.runs())
            await client.post("/api/close", headers=headers)
            await until(lambda: call.id not in server.calls)
            return json.loads((call.note_dir / "state.json").read_text())

    state = run(go())
    assert "echo: Slowly." in [e["text"] for e in state["entries"]]


def test_a_prompt_is_taken_as_the_answer_before_its_stage_is_made_so_a_restart_meanwhile_never_gives_it_twice(claude):
    claude.says("[[prompt]]Do the thing.[[/prompt]]")

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            making = asyncio.Event()

            async def slow_stage():
                making.set()
                await asyncio.sleep(30)

            call.ensure_stage = slow_stage
            await say(client, headers, "Refine this.", refine=True)
            await asyncio.wait_for(making.wait(), 15)
            state = call.turns.state_of("t1")
            await server.hand_over()
            return state, run_dir(call).exists()

    assert run(go()) == ("answered", False)


def test_a_refine_taken_back_does_not_leave_the_note_able_only_to_read(tmp_path):
    async def go():
        seen = []
        for collected in (False, True):
            call = talk.Call(make_args(), "Refine", tmp_path / f"out-{collected}")
            made = call.offer("Refine me.", typed=True, refine=True)
            if collected:
                await call.turns.next(0)
            assert call.refining
            call.cancel(made["id"])
            seen.append(call.refining)
        call = talk.Call(make_args(), "Refine", tmp_path / "out-3")
        first = call.offer("Refine me.", typed=True, refine=True)
        call.offer("No, just do it.", typed=True, replaces=first["id"])
        return seen + [call.refining]

    assert run(go()) == [False, False, False]


def test_a_run_that_is_going_is_known_whatever_width_ps_would_cut_its_line_at(tmp_path, monkeypatch):
    folder = tmp_path / ("a-long-folder-name-" * 8) / "run"
    monkeypatch.setenv("COLUMNS", "79")
    held = ans.begin(ans.Plan(argv=["sleep", "20"], cwd=tmp_path, env=dict(os.environ)), folder)
    try:
        time.sleep(0.2)
        assert ans.process_alive(held.record, folder)
    finally:
        ans.stop(held)


def test_a_project_folder_removed_while_the_list_is_made_does_not_break_the_list(tmp_path, monkeypatch):
    (tmp_path / "here").mkdir()
    (tmp_path / "gone").mkdir()
    real, asked = Path.stat, []

    def stat(self, **kw):
        if self.name == "gone":
            asked.append(1)
            if len(asked) > 1:   # it was there when the folders were listed
                raise FileNotFoundError(self)
        return real(self, **kw)

    monkeypatch.setattr(Path, "is_dir", lambda self: True)
    monkeypatch.setattr(Path, "stat", stat)
    asked.append(1)
    assert {f.name for f in ans.project_folders({"TALK_PROJECT_ROOTS": str(tmp_path)})} == {"here", "gone"}


# ---- a call carried over ----------------------------------------------------------------------------------------------


def test_a_call_is_carried_over_while_the_speech_engine_has_no_key(tmp_path, monkeypatch):
    call = run(_made(tmp_path))
    call.voice = "kept-voice"
    state = call.snapshot()

    def none():
        raise talk.speech.SpeechError(talk.speech.NO_KEY)

    monkeypatch.setattr(talk.speech, "default_voice", none)
    state["args"]["voice"] = None
    assert run(_restored(state)).voice == "kept-voice"


async def _made(tmp_path):
    return talk.Call(make_args(), "Kept", tmp_path / "out")


async def _restored(state):
    return talk.Call.restore(state)


def test_a_turn_the_session_is_on_is_not_called_silent_the_moment_a_new_server_carries_it_over():
    clock = [1000.0]
    q = TurnQueue(clock=lambda: clock[0])

    async def collect():
        q.offer("t1", [{"text": "hi"}])
        await q.next(0)

    run(collect())
    new = TurnQueue(clock=lambda: clock[0])
    new.restore(q.snapshot())
    assert new.working and not new.stalled
    clock[0] += 181
    assert new.stalled


def test_a_server_waits_once_for_the_one_before_it_however_many_calls_that_one_held(tmp_path, monkeypatch):
    waited = []
    monkeypatch.setattr(talk, "wait_for_exit", waited.append)

    async def go():
        async with running_server() as (client, server, fake):
            for name in ("call-a", "call-b", "call-c"):
                files.write_private(files.call_file(name), {"port": server.port, "token": "t", "call": name, "pid": os.getppid(),
                                                            "format": files.CALL_FORMAT})
                files.write_private(files.state_file(name), {"format": files.CALL_FORMAT, "call": name, "token": "t"})
            talk.adopt_calls(server)

    run(go())
    assert waited == [os.getppid()]


# ---- the turn queue ---------------------------------------------------------------------------------------------------


def test_a_cancel_whose_doorbell_went_away_is_told_to_the_next_one():
    async def go():
        seen = []
        for with_turn in (False, True):
            q = TurnQueue()
            q.offer("t1", [{"text": "one"}])
            await q.next(0)
            q.cancel("t1")
            if with_turn:
                q.offer("t2", [{"text": "two"}])
            event = await q.next(0)
            q.put_back(event)
            seen.append(await q.next(0))
        return seen

    alone, with_turn = run(go())
    assert alone == {"type": "cancelled", "turns": ["t1"]}
    assert with_turn["id"] == "t2" and with_turn["cancelled"] == ["t1"]


def test_a_turn_offered_the_moment_a_wait_ends_is_never_missed():
    async def go():
        missed = []
        for steps in range(1, 8):
            q = TurnQueue()
            task = asyncio.get_running_loop().create_task(q.next(0))
            for _ in range(steps):
                await asyncio.sleep(0)
            if task.done():
                break
            q.offer("t1", [{"text": "hi"}])   # whoever offers it now sees a wait still going, and starts none
            if await task is None:
                missed.append(steps)
        return missed

    assert run(go()) == []


def test_the_same_reply_sent_twice_at_once_is_shown_once(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            call.offer("hello", typed=True)
            await client.get("/api/turn?wait=0", headers=AUTH)
            split = call.split_reply_safely

            def slow(text):
                time.sleep(0.5)   # a board that reads git
                return split(text)

            call.split_reply_safely = slow
            body = {"id": "t1", "text": "The one answer."}
            got = await asyncio.gather(*(client.post("/api/reply", json=body, headers=AUTH) for _ in range(2)))
            return [e["text"] for e in call.entries if e["who"] == "claude"], sorted(["ignored" in await r.json() for r in got])

    assert run(go()) == (["The one answer."], [False, True])


# ---- what the user said is not lost ------------------------------------------------------------------------------------


def test_a_long_message_reaches_claude_whole_and_one_too_long_is_refused_never_cut(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            long = "word " * 2000 + "the end"
            kept = await client.post("/api/say", json={"text": long}, headers=AUTH)
            event = await call.turns.next(0)
            refused = await client.post("/api/say", json={"text": "x" * (talk.MAX_TEXT_CHARS + 1)}, headers=AUTH)
            return long, kept.status, event["said"][0]["text"], refused.status, (await refused.json())["error"], len(call.entries)

    long, ok, said, refused, error, entries = run(go())
    assert (ok, said, refused, entries) == (200, long, 400, 1) and "too long" in error


def test_a_call_whose_folder_was_removed_goes_on_and_can_be_ended(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            shutil.rmtree(call.out_dir)
            resp = await client.post("/api/say", json={"text": "Still here?"}, headers=AUTH)
            await call.answer("Yes.")
            await until(lambda: call.entries[-1].get("speech") in ("ready", "failed"))
            speech = call.entries[-1]["speech"]
            shutil.rmtree(call.out_dir)
            call.end("test over")
            return resp.status, speech, call.ended

    assert run(go()) == (200, "ready", "test over")


def test_a_recording_heard_in_pieces_is_not_too_large_to_be_sent_whole():
    assert talk.MAX_RECORDING_BYTES > talk.LISTENER_MAX_BYTES


def test_an_engine_error_of_any_kind_never_costs_a_recording(tmp_path, monkeypatch):
    class Broken:
        def __init__(self, fake, language):
            pass

        def write(self, pcm):
            pass

        def finish(self):
            raise RuntimeError("the recogniser broke")

    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            fake.listens, fake.listener_class = True, Broken
            await client.post("/api/listen/piece?rid=rec-1&seq=0", data=b"\0\0" * 100, headers=AUTH)
            whole = await client.post("/api/listen?rid=rec-1&pieces=1&draft=1", data=b"RIFF", headers=AUTH)

            def fails(audio, language=None):
                raise ValueError("odd bytes")

            monkeypatch.setattr(talk.speech, "transcribe", fails)
            failed = await client.post("/api/listen?draft=1", data=b"RIFF", headers=AUTH)
            return whole.status, (await whole.json())["text"], failed.status, (await failed.json())["error"]

    assert run(go()) == (200, "hello there", 502, "odd bytes")


def test_a_letter_xml_cannot_hold_does_not_make_the_voice_refuse_the_answer():
    root = ElementTree.fromstring(azure_speech.ssml("before\x1b[31m \x00after ￾ & <b> Ναι 🙂", "x-Neural"))
    said = "".join(root.itertext())
    assert "before" in said and "after" in said and "& <b> Ναι 🙂" in said


# ---- odd bytes from outside --------------------------------------------------------------------------------------------


def test_a_spoofed_identity_with_odd_bytes_is_refused_and_never_an_error():
    ok = {talk_gate.IDENTITY: "ok", talk_gate.LOGIN: "owner@example.com", talk_gate.PROOF: "v1=é"}
    assert talk_gate.proven_login(ok, b"key") == ""
    assert talk_gate.proven_login({**ok, talk_gate.LOGIN: "own\udce9r", talk_gate.PROOF: "v1=\udce9"}, b"key") == ""


def test_a_token_or_cookie_with_odd_bytes_is_refused_and_never_an_error():
    async def go():
        async with running_server() as (client, server, fake):
            return (server.by_token("é"), server.is_server("\udce9"),
                    (await client.get("/api/calls", headers={"X-Talk-Token": "é"})).status,
                    (await client.get("/api/calls", headers={"Cookie": f"{talk.HOME_COOKIE}=é"})).status)

    assert run(go()) == (None, False, 403, 403)


def test_a_note_whose_first_words_look_like_a_page_never_breaks_the_page(tmp_path):
    async def go():
        async with running_app(tmp_path, topic="x") as (client, call, fake):
            call.topic = "<!--<script> </script>"
            return await (await client.get(f"/c/{CALL}")).text()

    html = run(go())
    config = re.search(r"<script>window\.CFG = (.*?);</script>", html).group(1)
    assert "<" not in config and json.loads(config)["topic"] == "<!--<script> </script>"


# ---- a persona ---------------------------------------------------------------------------------------------------------


async def asked(handler, **kw):
    app = web.Application()
    app.add_routes([web.post("/ask", handler)])
    server = TestServer(app)
    await server.start_server()
    try:
        persona = per.Persona(id="guide", url=f"http://127.0.0.1:{server.port}")
        return await asyncio.wait_for(per.ask(persona, "Which way?", thread="n", turn="n:t1", asker="ana", **kw), 8)
    finally:
        await server.close()


def streamed(*pieces):
    async def handler(request):
        resp = web.StreamResponse()
        await resp.prepare(request)
        for wait, piece in pieces:
            await asyncio.sleep(wait)
            await resp.write(piece)
        await resp.write_eof()
        return resp
    return handler


def test_a_personas_answer_that_comes_in_two_pieces_over_a_slow_link_is_read_whole():
    line = json.dumps({"type": "answer", "ok": True, "text": "Take route 4."}).encode() + b"\n"
    got = run(asked(streamed((0, line[:20]), (1.6, line[20:]))))
    assert (got.text, got.error) == ("Take route 4.", None)


def test_a_persona_that_takes_the_question_and_never_answers_is_given_up_on_and_can_be_cancelled():
    async def never(request):
        await asyncio.sleep(6)
        return web.Response()

    began = time.time()
    silent = run(asked(never, silence=0.5))
    taken_back = run(asked(never, cancelled=lambda: True))
    assert "said nothing" in silent.error and taken_back.error == "cancelled" and time.time() - began < 11


def test_one_address_that_cannot_be_read_costs_neither_the_answer_nor_the_other_personas():
    bad, good = {"title": "Bad", "url": "http://[oops"}, {"title": "Good", "url": "https://example.org/a"}
    got = per.result_of({"type": "answer", "ok": True, "text": "Yes.", "sources": [bad, good]})
    assert got.text == "Yes." and [s["title"] for s in got.sources] == ["Good"]
    assert [p.id for p in per.configured({"TALK_PERSONAS": "a=http://[oops b=http://127.0.0.1:1"})] == ["b"]


def test_no_run_of_brackets_in_a_personas_words_leaves_a_tag():
    assert per.clean_answer("[[[[show page: x]]]] hello")[0] == "[show page: x] hello"


# ---- the service -------------------------------------------------------------------------------------------------------


def test_the_service_carries_every_talk_setting_the_server_reads():
    # What only a client reads, or what the plist gives another way (--port).
    elsewhere = {"TALK_PORT", "TALK_RECONNECT_S", "TALK_REVIVE"}
    read = set()
    for path in SKILL_DIR.glob("*.py"):
        read |= set(re.findall(r"""environ(?:\.get\(|\[)["'](TALK_[A-Z_]+)["']""", path.read_text()))
        read |= set(re.findall(r"""\(environ\.get\(["'](TALK_[A-Z_]+)["']""", path.read_text()))
    assert "TALK_PROJECT_ROOTS" in read
    assert read - elsewhere - set(talk_service.PASSED) == set()


def test_a_damaged_plist_does_not_stop_the_service_from_being_installed_again():
    path = talk_service.plist_path()
    path.parent.mkdir(parents=True)
    path.write_text("<?xml version='1.0'?><plist><dict><key>half")
    assert talk_service.installed_env() == {}


# ---- the session's side ------------------------------------------------------------------------------------------------


def test_a_doorbell_whose_server_dies_waits_for_the_next_one_and_does_not_call_it_a_malformed_answer(tmp_path):
    import socket
    import threading

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    port, hits = srv.getsockname()[1], []

    def serve():
        for k in range(2):
            conn, _ = srv.accept()
            conn.recv(65536)
            hits.append(k)
            if k:   # the next server on the port
                body = b'{"type": "turn", "id": "t1", "said": []}'
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
            conn.close()

    threading.Thread(target=serve, daemon=True).start()
    calls = tmp_path / "run" / "calls"
    calls.mkdir(parents=True)
    (calls / f"{CALL}.json").write_text(json.dumps({"port": port, "token": TOKEN, "call": CALL, "pid": 1, "format": files.CALL_FORMAT}))
    done = subprocess.run([sys.executable, str(SKILL_DIR / "talk_client.py"), "doorbell", f"--call={CALL}", "--wait", "1"],
                          env={**os.environ, "TALK_RUN_DIR": str(tmp_path / "run")}, capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL)
    srv.close()
    assert done.stdout.startswith("TALK_TURN ") and hits == [0, 1]


def test_opening_a_call_page_makes_no_clip_that_nothing_plays(tmp_path):
    async def go():
        async with running_app(tmp_path) as (client, call, fake):
            await client.get(f"/c/{CALL}")
            await asyncio.sleep(0.5)
            return fake.acks

    assert run(go()) == []   # the spoken acknowledgements left the page: each one made would be billed for nothing


def test_a_task_left_to_run_is_held_until_it_ends_then_let_go():
    # asyncio holds a running task only weakly: background() keeps each one until it is done
    import asyncio
    import gc
    import talk

    async def main():
        done = asyncio.Event()

        async def work():
            await asyncio.sleep(0.01)
            done.set()

        task = talk.background(work())
        held = task in talk.BACKGROUND
        del task
        gc.collect()
        await asyncio.wait_for(done.wait(), 1)
        await asyncio.sleep(0)
        return held, len(talk.BACKGROUND)

    assert asyncio.run(main()) == (True, 0)
