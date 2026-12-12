"""Claude answers a note no session owns (talk_answerer.py, and the server that runs it): the command Talk starts for each turn,
what it reads back, the attach line, a question card whose press is a turn, a refined prompt that is not spoken, and Start
work. The real Claude is never run: a small program written by the test stands in for it and logs how it was started."""
import asyncio
import json
import os
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

import talk
import talk_answerer as ans
from helpers import run, running_server

PAGE = {"X-Talk-Page": "1"}

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
open(os.environ["FAKE_CLAUDE_LOG"], "a").write(json.dumps({"argv": args, "cwd": os.getcwd(), "memory": os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY"),
                                                          "account": os.environ.get("CLAUDE_CONFIG_DIR")}) + "\n")
if os.environ.get("FAKE_CLAUDE_MODE") == "fail":
    sys.stderr.write("boom: not logged in\n"); sys.exit(1)
sid = args[args.index("--session-id") + 1] if "--session-id" in args else args[args.index("--resume") + 1]
if os.environ.get("FAKE_CLAUDE_MODE") == "refused":  # as Claude does when it is not logged in: a result that names the session
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "result": "Not logged in", "session_id": sid}))
    sys.exit(0)
if os.environ.get("FAKE_CLAUDE_LIMIT_DIR") and os.environ.get("CLAUDE_CONFIG_DIR") == os.environ["FAKE_CLAUDE_LIMIT_DIR"]:
    # the account is out of usage: claude -p reports it as an error result, with the account's words
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "num_turns": 1,
                      "result": "You've hit your limit \u00b7 resets 3pm (Europe/Athens)", "session_id": sid}))
    sys.exit(0)
prompt = args[args.index("--") + 1] if "--" in args else ""
def out(o): print(json.dumps(o), flush=True)
out({"type": "system", "subtype": "init", "session_id": sid})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}}]}})
time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "0")))
if os.environ.get("FAKE_CLAUDE_APPEND"):  # the work a turn does that must not happen twice
    open(os.environ["FAKE_CLAUDE_APPEND"], "a").write("one line of work\n")
reply = os.environ.get("FAKE_CLAUDE_REPLY") or "echo: " + prompt[-50:]
out({"type": "result", "subtype": "success", "is_error": False, "num_turns": int(os.environ.get("FAKE_CLAUDE_TURNS", "1")),
     "result": reply, "session_id": sid})
'''


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """A program that stands in for Claude. `.runs()` is what it was started with, each run a {argv, cwd}."""
    program = tmp_path / "fake-claude"
    program.write_text(FAKE)
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "claude.log"
    monkeypatch.setenv("TALK_CLAUDE_COMMAND", f"{sys.executable} {program}")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))

    class Fake:
        def runs(self):
            return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

        def says(self, text):
            monkeypatch.setenv("FAKE_CLAUDE_REPLY", text)

    return Fake()


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))


async def until(check, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        got = check()
        if got:
            return got
        await asyncio.sleep(0.05)
    raise AssertionError("it did not happen in time")


def answers(call):
    return [e for e in call.entries if e["who"] == "claude" and not e.get("superseded")]


async def note(client, server):
    resp = await client.post("/api/start", json={}, headers=PAGE)
    made = await resp.json()
    return server.calls[made["call"]], {"X-Talk-Token": made["token"]}


async def say(client, headers, text, **extra):
    resp = await client.post("/api/say", json={"text": text, **extra}, headers=headers)
    assert resp.status == 200, await resp.text()
    return await resp.json()


def value_after(argv, flag):
    return argv[argv.index(flag) + 1]


# ---- the command ----------------------------------------------------------------------------------------------------


def test_the_command_is_the_one_the_machine_names_split_like_a_shell_line_else_claude():
    assert ans.claude_command({}) == ["claude"]
    assert ans.claude_command({"TALK_CLAUDE_COMMAND": "  "}) == ["claude"]
    assert ans.claude_command({"TALK_CLAUDE_COMMAND": "/opt/env/launch --flag 'a b'"}) == ["/opt/env/launch", "--flag", "a b"]


def test_the_first_turn_starts_a_named_session_and_later_turns_resume_it_with_the_prompt_after_two_dashes(tmp_path):
    first = ans.plan("AbCdEfGhIjKl", None, "Plan the garden beds", tmp_path)
    assert first.first and first.argv[1:4] == ["-p", "--output-format", "stream-json"]
    assert value_after(first.argv, "--session-id") == first.session and "--resume" not in first.argv
    assert value_after(first.argv, "--name") == "talk-AbCdEfGh-plan-the-garden-beds"
    assert first.argv[-2:] == ["--", "Plan the garden beds"]
    later = ans.plan("AbCdEfGhIjKl", first.session, "- and the pond", tmp_path)
    assert not later.first and value_after(later.argv, "--resume") == first.session
    assert "--session-id" not in later.argv and "--name" not in later.argv
    assert later.argv[-2:] == ["--", "- and the pond"]  # a note that begins with a dash is still the prompt


def test_a_refine_run_may_only_read_and_may_look_in_the_project_folders(tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    env = {"TALK_PROJECT_ROOTS": str(root)}
    refine = ans.plan("id", None, "x", tmp_path, refine=True, environ=env)
    assert "--tools=Read,Grep,Glob" in refine.argv and f"--add-dir={root}" in refine.argv
    assert "--tools" not in refine.argv  # one word each: a separate value would swallow the prompt that follows
    plain = ans.plan("id", None, "x", tmp_path, environ=env)
    assert not [a for a in plain.argv if a.startswith(("--tools", "--add-dir"))]


def test_the_account_a_note_runs_on_is_handed_to_its_run(tmp_path):
    assert ans.plan("id", None, "x", tmp_path, account="/accounts/two", environ={}).env["CLAUDE_CONFIG_DIR"] == "/accounts/two"


def test_a_run_that_reports_success_with_no_words_or_no_turns_is_an_error_because_the_text_is_what_counts():
    ok = ans.result_of({"type": "result", "subtype": "success", "result": " Hello. ", "num_turns": 1, "session_id": "s1"})
    assert (ok.text, ok.error, ok.session) == ("Hello.", None, "s1")
    assert ans.result_of({"subtype": "success", "result": "Hi", "num_turns": 0}).error == ans.NO_ANSWER
    assert ans.result_of({"subtype": "success", "result": "", "num_turns": 2}).error == ans.NO_ANSWER
    refused = ans.result_of({"is_error": True, "result": "Not logged in", "num_turns": 1})
    assert (refused.text, refused.error) == ("", "Not logged in")
    assert ans.result_of({"subtype": "error_max_turns", "num_turns": 3}).error == "error_max_turns"


def test_the_refined_prompt_is_the_text_between_its_tags_and_the_words_around_it_are_kept():
    prompt, around = ans.split_prompt("I assumed the shop.\n[[prompt]]\nFix the cart total.\n\nDone means: tests pass.\n[[/prompt]]")
    assert prompt == "Fix the cart total.\n\nDone means: tests pass." and around == "I assumed the shop."
    assert ans.split_prompt("Just words.") == (None, "Just words.")
    assert ans.split_prompt("[[prompt]]  [[/prompt]]")[0] is None


def test_project_folders_are_found_under_the_roots_and_a_note_names_them_by_name_or_by_a_word_of_it(tmp_path):
    root = tmp_path / "projects"
    for name in ("webshop", "billing-api", "notes-app", ".hidden"):
        (root / name).mkdir(parents=True)
    env = {"TALK_PROJECT_ROOTS": f"{root}{ans.os.pathsep}{tmp_path / 'missing'}"}
    folders = ans.project_folders(env)
    assert sorted(f.name for f in folders) == ["billing-api", "notes-app", "webshop"]
    names = lambda text: [f.name for f in ans.folder_matches(folders, text)]  # noqa: E731
    assert names("fix the webshop cart") == ["webshop"]
    assert names("the billing thing is slow") == ["billing-api"]
    assert names("add search to the app") == ["notes-app"]  # a shared word counts, but never as a whole name...
    assert [f.name for f in ans.folder_matches(folders, "add search to the app", whole=True)] == []  # ...so it is asked, not taken
    assert names("the webshop and the billing thing") == ["webshop", "billing-api"]  # a whole name beats a shared word


def test_what_claude_is_doing_is_said_in_a_few_words_from_its_tool_calls_only():
    tool = {"type": "assistant", "message": {"content": [{"type": "text", "text": "thinking"}, {"type": "tool_use", "name": "Grep"}]}}
    assert ans.status_of(tool) == "Searching the folder"
    assert ans.status_of({"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}}) is None
    assert ans.status_of({"type": "user"}) is None


# ---- the run --------------------------------------------------------------------------------------------------------


def test_a_run_reads_the_result_and_hears_each_new_status_once(tmp_path, claude, monkeypatch):
    claude.says("All done.")
    seen = []
    got = run(ans.run(ans.plan("id", None, "hello", tmp_path), on_status=seen.append))
    assert (got.text, got.error) == ("All done.", None) and got.session
    assert seen == ["Reading a file"]
    assert claude.runs()[0]["cwd"] == str(tmp_path.resolve()) or claude.runs()[0]["cwd"].endswith(tmp_path.name)


def test_a_run_that_prints_no_result_fails_with_the_last_line_it_wrote_to_stderr(tmp_path, claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    got = run(ans.run(ans.plan("id", None, "hello", tmp_path)))
    assert got.text == "" and got.error == "boom: not logged in"


def test_a_command_that_does_not_exist_is_an_error_in_the_result_never_a_crash(tmp_path):
    got = run(ans.run(ans.plan("id", None, "hello", tmp_path, environ={"TALK_CLAUDE_COMMAND": "/no/such/claude"})))
    assert got.text == "" and "did not start" in got.error


def test_a_run_the_user_took_back_is_stopped(tmp_path, claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    begun = time.time()
    got = run(ans.run(ans.plan("id", None, "hello", tmp_path), cancelled=lambda: True))
    assert time.time() - begun < 10 and got.text == ""


# ---- the question card ----------------------------------------------------------------------------------------------


def test_an_ask_tag_is_a_question_card_with_two_to_five_choices():
    ok = talk.parse_stop("ask: Which project? | webshop | billing-api")
    assert (ok["type"], ok["question"], ok["choices"], ok["problem"]) == ("ask", "Which project?", ["webshop", "billing-api"], None)
    assert talk.parse_stop("ask: Which one | only")["problem"].startswith("an ask needs a question and two choices")
    assert talk.parse_stop("ask: | a | b")["problem"]
    many = talk.parse_stop("ask: Pick | a | b | c | d | e | f")
    assert many["choices"] == ["a", "b", "c", "d", "e"] and "at most 5" in many["problem"]


def test_an_answer_that_ends_with_an_ask_keeps_the_card_on_its_entry_and_says_only_the_question(tmp_path):
    from helpers import make_args
    call = talk.Call(make_args(), "T", tmp_path / "out")
    shown = call.split_reply("Which project is it? [[ask: Which project? | webshop | billing-api]]")
    assert "[[" not in shown and shown.count("Which project?") == 1 and call.pending_ask == {
        "question": "Which project?", "choices": ["webshop", "billing-api"]}
    assert not [c for c in call.reply_cues if c["kind"] == "stop"]  # a card is no pause in the voice: it waits under the answer
    call.split_reply("Plain words.")
    assert call.pending_ask is None


# ---- Send starts Claude ---------------------------------------------------------------------------------------------


def test_send_on_a_note_no_session_owns_runs_claude_for_the_turn_and_the_next_turn_resumes_the_same_session(claude):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            claude.says("Hello, quince noted.")
            await say(client, headers, "My favourite fruit is the quince.")
            await until(lambda: answers(call))
            first_state = await (await client.get("/api/state", headers=headers)).json()
            claude.says("Quince.")
            await say(client, headers, "Which fruit did I say?")
            await until(lambda: len(answers(call)) == 2)
            rows = await (await client.get("/api/notes", headers=headers)).json()
            return call, first_state, rows

    call, first_state, rows = run(go())
    runs = claude.runs()
    assert [r["argv"][r["argv"].index("--") + 1] for r in runs] == ["My favourite fruit is the quince.", "Which fruit did I say?"]
    assert "--session-id" in runs[0]["argv"] and "--resume" not in runs[0]["argv"]
    assert value_after(runs[1]["argv"], "--resume") == value_after(runs[0]["argv"], "--session-id") == call.session_id
    assert [e["text"] for e in answers(call)] == ["Hello, quince noted.", "Quince."]
    assert call.kind == "talked" and call.turns.state_of("t1") == "answered"
    home = str(talk.DATA_DIR / "home")
    assert runs[0]["cwd"].endswith("/home") and str(call.work_dir) == home
    # the note stores the session, the folder and the account folder, and the page is told the exact line that resumes it
    saved = json.loads((talk.DATA_DIR / "notes" / call.id / "note.json").read_text())
    assert (saved["session"], saved["folder"]) == (call.session_id, home)
    assert first_state["session"] == call.session_id and first_state["attach"] == f"cd {home} && claude --resume {call.session_id}"
    assert rows["notes"][0]["attach"] == first_state["attach"]


def test_the_attach_line_is_the_machines_own_command_with_the_folder_and_the_session_in_it(monkeypatch):
    assert talk.attach_line(None, "/w") is None
    assert talk.attach_line("s-1") == "claude --resume s-1"
    assert talk.attach_line("s-1", "/my work") == "cd '/my work' && claude --resume s-1"
    monkeypatch.setenv("TALK_ATTACH_COMMAND", "cd {folder} && resume-tool -r {id}")
    assert talk.attach_line("s-1", "/w") == "cd /w && resume-tool -r s-1"


def test_a_folder_under_the_home_folder_is_written_with_a_tilde_and_the_line_still_runs(monkeypatch, tmp_path):
    import subprocess

    home = tmp_path / "home"
    (home / "work" / "my shop").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("TALK_ATTACH_COMMAND", raising=False)
    assert talk.attach_line("s-1", str(home / "work" / "shop")) == "cd ~/work/shop && claude --resume s-1"
    assert talk.attach_line("s-1", str(home)) == "cd ~ && claude --resume s-1"
    assert talk.attach_line("s-1", str(home) + "x/shop") == f"cd {str(home) + 'x/shop'} && claude --resume s-1"   # not under the home folder
    spaced = talk.attach_line("s-1", str(home / "work" / "my shop"))
    assert spaced == "cd ~/'work/my shop' && claude --resume s-1"
    # the line is a shell word list: where it is pasted, the shell expands the tilde and finds the folder
    ran = subprocess.run(["sh", "-c", spaced.split(" && ")[0] + " && pwd -P"], env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                         capture_output=True, text=True)
    assert ran.stdout.strip() == str((home / "work" / "my shop").resolve())
    # a command that quotes the folder itself gets the whole path: a tilde inside quotes would not expand
    monkeypatch.setenv("TALK_ATTACH_COMMAND", 'cd "{folder}" && go {id}')
    assert talk.attach_line("s-1", str(home / "work" / "my shop")) == f'cd "{home}/work/my shop" && go s-1'


def test_a_refined_prompt_writes_the_home_folder_as_a_tilde(monkeypatch):
    monkeypatch.setenv("HOME", "/home/user")
    text = "Read /home/user/work/shop/cart.py and /home/username/x and (/home/user)."
    prompt, around = ans.split_prompt(f"Here.\n[[prompt]]\n{text}\n[[/prompt]]")
    assert prompt == "Read ~/work/shop/cart.py and /home/username/x and (~)." and around == "Here."


def test_a_run_that_fails_is_not_picked_up_at_once_with_its_reason_and_no_session_is_kept(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
            await say(client, headers, "Hello there")
            await until(lambda: call.not_picked)
            failed = await (await client.get("/api/state", headers=headers)).json()
            monkeypatch.delenv("FAKE_CLAUDE_MODE")
            claude.says("Back again.")
            await say(client, headers, "Hello again")  # Send again: both words are the one turn waiting
            await until(lambda: answers(call))
            return call, failed, await (await client.get("/api/state", headers=headers)).json()

    call, failed, healed = run(go())
    assert failed["not_picked"] == "boom: not logged in" and failed["stalled"] is True and failed["working"] is False
    assert failed["session"] is None and failed["attach"] is None
    assert healed["not_picked"] is None and healed["session"] and [e["text"] for e in answers(call)] == ["Back again."]
    assert "Hello there" in claude.runs()[-1]["argv"][-1] and "Hello again" in claude.runs()[-1]["argv"][-1]


def test_a_refusal_that_names_a_session_does_not_make_that_session_the_notes(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            monkeypatch.setenv("FAKE_CLAUDE_MODE", "refused")
            await say(client, headers, "Hello there")
            await until(lambda: call.not_picked)
            return call

    call = run(go())
    assert call.not_picked == "Not logged in" and call.session_id is None  # the next try starts a session of its own


def test_a_command_that_is_not_installed_says_what_to_set(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            monkeypatch.setenv("TALK_CLAUDE_COMMAND", "/nonexistent/claude-here")
            await say(client, headers, "Hello")
            await until(lambda: call.not_picked)
            return call.not_picked

    assert "TALK_CLAUDE_COMMAND" in run(go())


def test_a_turn_the_user_takes_back_while_claude_works_gets_no_answer(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
            made = await say(client, headers, "A long job")
            await until(lambda: claude.runs() and call.turns.open_ids)
            resp = await client.post("/api/cancel", json={"entry": made["entry"]["id"]}, headers=headers)
            await until(lambda: not server.answerers[call.id] or server.answerers[call.id].done(), timeout=10)
            return call, resp.status

    call, status = run(go())
    assert status == 200 and answers(call) == [] and call.not_picked is None and not call.turns.open_ids


def test_words_said_while_claude_works_are_an_addition_the_first_answer_is_kept_unspoken_and_the_next_run_covers_it(claude, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "1.2")
            claude.says("About the pond.")
            await say(client, headers, "Plan the pond")
            await until(lambda: call.turns.open_ids)
            await say(client, headers, "and make it deep")
            monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "0")
            claude.says("A deep pond, planned.")
            await until(lambda: len([e for e in call.entries if e["who"] == "claude"]) == 2)
            return call

    call = run(go())
    first, second = [e for e in call.entries if e["who"] == "claude"]
    assert (first.get("superseded"), first.get("superseded_kind"), first["speech"]) == (True, "addition", "skipped")
    assert second["text"] == "A deep pond, planned." and not second.get("superseded")
    runs = claude.runs()
    assert [r["argv"][-1] for r in runs] == ["Plan the pond", "and make it deep"] and "--resume" in runs[1]["argv"]


def test_a_turn_collected_by_a_server_that_stopped_is_offered_again_under_its_own_id():
    from helpers import make_args
    call = talk.Call(make_args(), "T", talk.DATA_DIR / "out")
    call.add("you", "Plan it")
    call.said_lines[0] = {"who": "you", "text": "Plan it"}
    call.turn_of[0] = "t1"
    call.turns.offer("t1", [call.said_lines[0]])
    asyncio.run(call.turns.next(0))  # the answerer collected it, then the server went
    assert call.turns.open_ids == {"t1"} and call.turns.pending_id is None
    call.reoffer_open()
    assert call.turns.pending_id == "t1" and call.turns.open_ids == set() and call.turns.lines == [call.said_lines[0]]


# ---- Refine ---------------------------------------------------------------------------------------------------------


def stage_made(monkeypatch):
    """The stage daemon is not there: a stage is made and shown on by a recorder."""
    shown = []
    monkeypatch.setattr(talk, "make_stage", lambda call_id, topic, folder: {"slug": "s-" + call_id[:4], "sid": "sid-" + call_id[:4],
                                                                          "url": "http://stage.test/s/x/"})
    monkeypatch.setattr(talk, "show_reviving", lambda cwd, name, source, **kw: shown.append((name, source, kw)) or {})
    return shown


def test_refine_runs_the_recipe_with_reading_tools_asks_a_card_whose_press_is_a_turn_and_ends_in_an_unspoken_prompt(claude, monkeypatch, tmp_path):
    root = tmp_path / "projects"
    (root / "webshop").mkdir(parents=True)
    (root / "billing-api").mkdir()
    monkeypatch.setenv("TALK_PROJECT_ROOTS", str(root))
    shown = stage_made(monkeypatch)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            claude.says("[[ask: Which project is it? | webshop | billing-api]]")
            await say(client, headers, "uh the total gives the wrong number with a coupon", refine=True)
            await until(lambda: answers(call))
            asked = [dict(e) for e in answers(call)]
            claude.says("I took webshop.\n[[prompt]]\nMake total() in webshop handle coupon codes.\n\nDone means: pytest passes.\n[[/prompt]]")
            await say(client, headers, "webshop", answering="Which project is it?")
            await until(lambda: call.prompt)
            state = await (await client.get("/api/state", headers=headers)).json()
            return call, asked, state

    call, asked, state = run(go())
    first, second = claude.runs()
    sent = first["argv"][-1]
    assert "Refine a note into a prompt" in sent and "- webshop:" in sent and "- billing-api:" in sent
    assert sent.endswith("uh the total gives the wrong number with a coupon")
    assert "--tools=Read,Grep,Glob" in first["argv"] and f"--add-dir={root}" in first["argv"]
    assert second["argv"][-1] == "webshop" and value_after(second["argv"], "--resume") == call.session_id
    assert "--tools=Read,Grep,Glob" in second["argv"]  # still a refine: the card's answer does not widen what Claude may do
    # the card is on the answer's entry, and its press went in as the user's next turn
    assert asked[0]["ask"] == {"question": "Which project is it?", "choices": ["webshop", "billing-api"]}
    assert [e["text"] for e in call.entries if e["who"] == "you"] == ["uh the total gives the wrong number with a coupon", "webshop"]
    prompt_entry = next(e for e in call.entries if e.get("prompt"))
    assert prompt_entry["text"] == "Make total() in webshop handle coupon codes.\n\nDone means: pytest passes."
    assert prompt_entry["speech"] == "skipped" and "ask" not in prompt_entry  # never spoken, so no audio is made for it
    assert [e["text"] for e in call.entries if e["who"] == "claude" and not e.get("prompt")][-1] == "I took webshop."
    assert (call.kind, call.refining) == ("refined", False)
    assert (talk.DATA_DIR / "notes" / call.id / "prompt.txt").read_text().strip() == prompt_entry["text"]
    # and it is a text board on the stage, which the note had none of until now
    assert state["stage_url"] == "http://stage.test/s/x/" and call.stage_cwd
    assert [(n, s["format"], s["body"]) for n, s, kw in shown] == [("refined-prompt", "text", prompt_entry["text"])]
    assert any(e["who"] == "board" and e["kind"] == "text" for e in call.entries)


def test_a_refine_that_needs_no_question_goes_straight_to_the_prompt(claude, monkeypatch):
    stage_made(monkeypatch)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            claude.says("[[prompt]]\nBuy oat milk.\n[[/prompt]]")
            await say(client, headers, "buy oat milk", refine=True)
            await until(lambda: call.prompt)
            return call

    call = run(go())
    assert call.prompt == "Buy oat milk." and [e["text"] for e in call.entries if e["who"] == "claude"] == ["Buy oat milk."]
    assert (talk.DATA_DIR / "notes" / call.id / "note.json").is_file() and call.session_id


def test_a_plain_send_after_a_refine_is_no_longer_held_to_reading_tools(claude, monkeypatch):
    stage_made(monkeypatch)

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            claude.says("[[prompt]]\nDo it.\n[[/prompt]]")
            await say(client, headers, "do it", refine=True)
            await until(lambda: call.prompt)
            claude.says("Sure.")
            await say(client, headers, "thanks, and one more thing")
            await until(lambda: len(answers(call)) == 2)

    run(go())
    assert "--tools=Read,Grep,Glob" in claude.runs()[0]["argv"] and "--tools=Read,Grep,Glob" not in claude.runs()[1]["argv"]


# ---- Start work -----------------------------------------------------------------------------------------------------


def refined_note(client, server, text="Fix the cart."):
    async def make():
        call, headers = await note(client, server)
        call.set_prompt(text)
        return call, headers
    return make()


def test_start_work_needs_a_prompt_and_only_ever_runs_in_a_folder_it_offered(claude, monkeypatch, tmp_path):
    root = tmp_path / "projects"
    for name in ("webshop", "billing-api", "notes-app"):
        (root / name).mkdir(parents=True)
    monkeypatch.setenv("TALK_PROJECT_ROOTS", str(root))

    async def post(client, headers, **body):
        resp = await client.post("/api/start-work", json=body, headers=headers)
        return resp.status, await resp.json()

    async def go():
        async with running_server() as (client, server, fake):
            bare, bare_headers = await note(client, server)
            empty = await post(client, bare_headers)
            call, headers = await refined_note(client, server, "Add search to the app.")
            ambiguous = await post(client, headers)
            outside = await post(client, headers, folder="/etc")
            unknown = await post(client, headers, folder="nope")
            return empty, ambiguous, outside, unknown, len(server.calls), claude.runs()

    empty, ambiguous, outside, unknown, calls, runs = run(go())
    assert empty[0] == 409 and "no refined prompt" in empty[1]["error"]
    assert ambiguous[1]["ask"]["question"] == "Which project?"
    assert sorted(ambiguous[1]["ask"]["choices"]) == ["billing-api", "notes-app", "webshop"]  # one weak match is no reason to pick it
    assert outside[0] == 400 and unknown[0] == 400
    assert calls == 2 and runs == []  # nothing started: a card was offered, and two names that are no folder of the list were refused


def test_start_work_opens_a_new_note_in_the_chosen_folder_with_the_prompt_as_its_first_turn(claude, monkeypatch, tmp_path):
    root = tmp_path / "projects"
    for name in ("webshop", "billing-api"):
        (root / name).mkdir(parents=True)
    monkeypatch.setenv("TALK_PROJECT_ROOTS", str(root))

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await refined_note(client, server, "Fix the total in the webshop cart.")
            claude.says("Started.")
            resp = await client.post("/api/start-work", json={}, headers=headers)  # the prompt names one folder: no card
            made = await resp.json()
            new = server.calls[made["call"]]
            await until(lambda: answers(new))
            return call, made, new

    call, made, new = run(go())
    assert made["folder"] == "webshop" and made["path"] == f"/c/{new.id}" and new.id != call.id
    run_ = claude.runs()[0]
    assert Path(run_["cwd"]).parts[-2:] == ("projects", "webshop") and run_["argv"][-1] == "Fix the total in the webshop cart."
    assert "--session-id" in run_["argv"] and new.kind == "talked" and new.self_answered
    saved = json.loads((talk.DATA_DIR / "notes" / new.id / "note.json").read_text())
    assert saved["folder"] == str(root / "webshop") and saved["session"] == new.session_id and saved["has_prompt"] is True
    assert [e["text"] for e in new.entries if e["who"] == "you"] == ["Fix the total in the webshop cart."]


def test_start_work_with_several_matches_asks_and_the_choice_starts_it(claude, monkeypatch, tmp_path):
    root = tmp_path / "projects"
    for name in ("webshop", "web-admin"):
        (root / name).mkdir(parents=True)
    monkeypatch.setenv("TALK_PROJECT_ROOTS", str(root))

    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await refined_note(client, server, "Make the web pages faster.")
            asked = await (await client.post("/api/start-work", json={}, headers=headers)).json()
            claude.says("On it.")
            chosen = await (await client.post("/api/start-work", json={"folder": "web-admin"}, headers=headers)).json()
            await until(lambda: answers(server.calls[chosen["call"]]))
            return asked, chosen

    asked, chosen = run(go())
    assert sorted(asked["ask"]["choices"]) == ["web-admin", "webshop"] and chosen["folder"] == "web-admin"
    assert Path(claude.runs()[0]["cwd"]).parts[-2:] == ("projects", "web-admin")


def test_a_notes_events_say_when_claude_started_and_finished_and_when_the_page_got_the_answer(claude, monkeypatch):
    """events.jsonl in the note's folder is how a note that looked stuck on a phone is explained afterwards."""
    async def go():
        async with running_server() as (client, server, fake):
            call, headers = await note(client, server)
            await client.get("/api/state?page=p1", headers=headers)
            claude.says("Noted.")
            await say(client, headers, "Remember the quince.")
            await until(lambda: answers(call))
            await client.get("/api/state?page=p1", headers=headers)
            await client.get("/api/state?page=p1", headers=headers)  # nothing new: no second page.got
            call.last_seen -= talk.PAGE_QUIET_S + 5
            await until(lambda: call.page_gone_told)
            await client.get("/api/state?page=p1", headers=headers)
            return call

    call = run(go())
    events = [json.loads(line) for line in (talk.DATA_DIR / "notes" / call.id / "events.jsonl").read_text().splitlines()]
    names = [e["event"] for e in events]
    assert names[0] == "page.back"
    for name in ("claude.start", "claude.done", "page.got", "page.gone"):
        assert name in names, names
    assert names.index("claude.start") < names.index("claude.done") < names.index("page.got") < names.index("page.gone")
    assert names.count("page.got") == 1 and names[-1] == "page.back"
    said = [e for e in events if e["event"] == "entry" and e["who"] == "claude"]
    assert said and said[0]["entry"] == next(e for e in events if e["event"] == "page.got")["entry"]
    done = next(e for e in events if e["event"] == "claude.done")
    assert done["session"] == call.session_id and "error" not in done
