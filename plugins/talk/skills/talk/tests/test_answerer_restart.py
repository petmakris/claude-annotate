"""A run of Claude for a note outlives the server that started it (talk_answerer.py): a restart in the middle of a turn runs
nothing twice. The next server follows the run it finds recorded in the note's `run/` folder; only a run that really died is
run once more, with `--resume`, never from scratch. Also what every run is started with: the memory off, and the machine's
folder command run for a folder Talk chose. A program the test wrote stands in for Claude (see test_answerer.py)."""
import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path

import pytest

import talk
import talk_answerer as ans
from helpers import run, running_server
from test_answerer import PAGE, answers, claude, note, say, speech_is_ready, until, value_after  # noqa: F401

files = talk.talk_files


def forget(call):
    for path in (files.call_file(call.id), files.state_file(call.id)):
        path.unlink(missing_ok=True)


def run_dir(call):
    return call.note_dir / "run"


def pgid_of(call):
    return int(json.loads((run_dir(call) / "run.json").read_text())["pid"])


async def restart(old, call_id):
    """What a restart does to the server: it hands its calls over and a new server on the same port carries them on."""
    port = old.port
    await old.hand_over()
    return port


def test_a_restart_in_the_middle_of_a_turn_follows_the_run_that_is_going_and_the_work_is_done_once(claude, monkeypatch, tmp_path):
    work = tmp_path / "work.txt"
    monkeypatch.setenv("FAKE_CLAUDE_APPEND", str(work))
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "2")
    claude.says("Done, once.")

    async def go():
        async with running_server() as (client, old, fake):
            call, headers = await note(client, old)
            await say(client, headers, "Append a line, slowly.")
            await until(lambda: (run_dir(call) / "run.json").exists() and call.turns.open_ids)
            port = await restart(old, call.id)
        async with running_server() as (client, new, fake):
            new.port = port
            talk.adopt_calls(new)
            kept = new.calls[call.id]
            await until(lambda: answers(kept), timeout=20)
            await until(lambda: not (run_dir(kept)).exists())
            texts = [e["text"] for e in answers(kept)]
            kept.end("test over")
        forget(call)
        return texts

    texts = run(go())
    assert work.read_text() == "one line of work\n"          # the side effect happened once
    assert len(claude.runs()) == 1                            # and Claude was started once
    assert texts == ["Done, once."]


def test_a_run_that_died_with_the_server_is_run_once_more_with_resume_never_from_scratch_and_the_note_says_so(claude, monkeypatch, tmp_path):
    work = tmp_path / "work.txt"
    monkeypatch.setenv("FAKE_CLAUDE_APPEND", str(work))
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")

    async def go():
        async with running_server() as (client, old, fake):
            call, headers = await note(client, old)
            await say(client, headers, "Append a line.")
            await until(lambda: (run_dir(call) / "run.json").exists() and call.turns.open_ids)
            await until(lambda: claude.runs())
            pid = pgid_of(call)
            port = await restart(old, call.id)
            os.killpg(pid, signal.SIGKILL)                    # as a unit that kills its whole group does
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "0")
        claude.says("Finished after the restart.")
        async with running_server() as (client, new, fake):
            new.port = port
            talk.adopt_calls(new)
            kept = new.calls[call.id]
            await until(lambda: answers(kept), timeout=20)
            texts = [e["text"] for e in answers(kept)]
            session = kept.session_id
            kept.end("test over")
        forget(call)
        return texts, session

    texts, session = run(go())
    runs = claude.runs()
    assert len(runs) == 2 and "--session-id" in runs[0]["argv"]
    assert "--session-id" not in runs[1]["argv"] and value_after(runs[1]["argv"], "--resume") == value_after(runs[0]["argv"], "--session-id") == session
    prompt = runs[1]["argv"][runs[1]["argv"].index("--") + 1]
    assert prompt.startswith(ans.CONTINUE_MESSAGE) and prompt.endswith("Append a line.")
    assert work.read_text() == "one line of work\n"          # the run that was cut off never reached its work; the retry did it once
    assert texts == [ans.RESTARTED_NOTE + " Finished after the restart."]


def test_a_run_that_was_cut_off_twice_is_not_run_a_third_time(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            folder = run_dir(call)
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps({"turn": "t1", "said": ["Do it."], "session": "s-1", "first": False,
                                                          "pid": 2 ** 22 + 11, "argv0": "claude", "cwd": "/", "retried": True}))
            await say(client, headers, "Do it.")
            await until(lambda: call.not_picked)
            return call.not_picked, claude.runs(), folder.exists()

    why, runs, kept = run(go())
    assert "cut off twice" in why and runs == [] and not kept


def test_a_record_left_by_a_turn_that_was_answered_is_not_mistaken_for_the_new_turn(claude):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            folder = run_dir(call)
            folder.mkdir(parents=True)
            (folder / "run.json").write_text(json.dumps({"turn": "t0", "said": ["Hello"], "session": "old", "first": True,
                                                          "pid": 2 ** 22 + 11, "argv0": "claude", "cwd": "/", "retried": False}))
            claude.says("A fresh run.")
            await say(client, headers, "Hello")
            await until(lambda: answers(call))
            return [e["text"] for e in answers(call)], claude.runs()

    texts, runs = run(go())
    assert texts == ["A fresh run."] and len(runs) == 1 and "--session-id" in runs[0]["argv"]


def test_words_said_while_a_run_was_going_when_the_server_restarted_are_the_next_turn_not_part_of_the_one_that_ran(claude, monkeypatch, tmp_path):
    work = tmp_path / "work.txt"
    monkeypatch.setenv("FAKE_CLAUDE_APPEND", str(work))
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "2")

    async def go():
        async with running_server() as (client, old, fake):
            call, headers = await note(client, old)
            await say(client, headers, "First job.")
            await until(lambda: (run_dir(call) / "run.json").exists() and call.turns.open_ids)
            await say(client, headers, "Second job.")
            port = await restart(old, call.id)
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "0")
        async with running_server() as (client, new, fake):
            new.port = port
            talk.adopt_calls(new)
            kept = new.calls[call.id]
            said = lambda: [e for e in kept.entries if e["who"] == "claude"]  # noqa: E731 - the first answer is kept, unspoken
            await until(lambda: len(said()) == 2, timeout=20)
            texts = [e["text"] for e in said()]
            kept.end("test over")
        forget(call)
        return texts

    texts = run(go())
    prompts = [r["argv"][r["argv"].index("--") + 1] for r in claude.runs()]
    assert prompts == ["First job.", "Second job."]           # the first run was followed, not repeated; the second words ran once
    assert texts == ["echo: First job.", "echo: Second job."]
    assert work.read_text().splitlines() == ["one line of work"] * 2   # one for each of the two jobs, none for a repeat


def test_a_run_the_user_takes_back_leaves_no_run_behind(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            made = await say(client, headers, "A long job")
            await until(lambda: (run_dir(call) / "run.json").exists() and call.turns.open_ids)
            pid = pgid_of(call)
            await client.post("/api/cancel", json={"entry": made["entry"]["id"]}, headers=headers)
            await until(lambda: not run_dir(call).exists(), timeout=15)
            return pid

    pid = run(go())
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)


# ---- memory --------------------------------------------------------------------------------------------------------------


def test_every_run_has_claudes_auto_memory_off_on_the_first_turn_and_on_resume(claude):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            await say(client, headers, "Remember that my favourite fruit is the quince.")
            await until(lambda: answers(call))
            await say(client, headers, "And the plum.")
            await until(lambda: len(answers(call)) == 2)

    run(go())
    assert [r["memory"] for r in claude.runs()] == ["1", "1"]
    assert ans.plan("id", None, "x", Path("/"), environ={}).env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_talks_own_folder_says_memory_is_off_for_a_terminal_that_continues_a_note_and_a_value_already_there_stays(tmp_path):
    home = ans.home_dir(tmp_path / "data")
    settings = home / ".claude" / "settings.local.json"
    assert json.loads(settings.read_text()) == {"autoMemoryEnabled": False}
    settings.write_text(json.dumps({"autoMemoryEnabled": True, "other": 1}))
    ans.home_dir(tmp_path / "data")
    assert json.loads(settings.read_text()) == {"autoMemoryEnabled": True, "other": 1}
    project = tmp_path / "projects" / "garden"
    project.mkdir(parents=True)
    ans.keep_memory_off(home)  # a folder's own file is only ever Talk's home
    assert not (project / ".claude").exists()


# ---- the folder command --------------------------------------------------------------------------------------------------


@pytest.fixture
def folder_command(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    log = tmp_path / "folder.log"
    program = tmp_path / "ready-folder"
    program.write_text(f'#!/bin/sh\necho "$1 ${{CLAUDE_CONFIG_DIR:-none}}" >> {log}\n')
    program.chmod(0o755)
    monkeypatch.setenv("TALK_FOLDER_COMMAND", str(program))
    return lambda: log.read_text().splitlines() if log.exists() else []


def test_the_folder_command_runs_for_talks_home_before_the_first_run_only(claude, folder_command):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            await say(client, headers, "One.")
            await until(lambda: answers(call))
            await say(client, headers, "Two.")
            await until(lambda: len(answers(call)) == 2)

    run(go())
    assert folder_command() == [f"{talk.DATA_DIR / 'home'} none"]


def test_the_folder_command_runs_for_a_project_folder_talk_offers_and_never_for_any_other_path(claude, folder_command, monkeypatch, tmp_path):
    roots = tmp_path / "projects"
    (roots / "garden").mkdir(parents=True)
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("TALK_PROJECT_ROOTS", str(roots))

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            call.work_dir = roots / "garden"
            await say(client, headers, "In the garden.")
            await until(lambda: answers(call))
            call2, headers2 = await note(client, server)
            call2.work_dir = other                      # a path no setting offers
            await say(client, headers2, "In some other place.")
            await until(lambda: answers(call2))

    run(go())
    assert folder_command() == [f"{roots / 'garden'} none"]
    assert len(claude.runs()) == 2                       # the second note still ran: the command is only not run for its folder


def test_the_folder_command_runs_with_the_account_the_note_runs_on_and_a_failing_one_never_holds_the_note_up(claude, folder_command, monkeypatch, tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            call.account = str(tmp_path / "account-two")
            await say(client, headers, "One.")
            await until(lambda: answers(call))
            monkeypatch.setenv("TALK_FOLDER_COMMAND", "/nonexistent/command")
            call2, headers2 = await note(client, server)
            await say(client, headers2, "Two.")
            await until(lambda: answers(call2))

    run(go())
    assert folder_command() == [f"{talk.DATA_DIR / 'home'} {tmp_path / 'account-two'}"]
