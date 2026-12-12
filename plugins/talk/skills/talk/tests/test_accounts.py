"""The Claude account a new note runs on (talk_accounts.py): the machine's own `@claude account status --json`, found on PATH, tells
each account's use of the week; /api/machines carries them, /api/start takes one by name, and a full one is refused. A missing or failing
command means one account and the page as it always was. Nothing is picked for the person."""
import json
import stat
import sys
import time

import pytest

import talk
import talk_accounts
from helpers import run, running_server
from test_answerer import PAGE, answers, claude, say, until  # noqa: F401  (the fake Claude and the helpers around it)

ACCOUNTS = [
    {"name": "petros", "config_dir": "/h/.claude", "percent": 53.0, "resets_at": 2e9, "full": False, "default": False, "age": 3},
    {"name": "sandy", "config_dir": "/h/.claude-sandy", "percent": 6.0, "resets_at": 2e9 + 5e5, "full": False, "default": False, "age": 3},
    {"name": "bondi", "config_dir": "/h/.claude-bondi", "percent": 100.0, "resets_at": 2e9, "full": True, "default": True, "age": 3},
]


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))


@pytest.fixture
def machine_command(tmp_path, monkeypatch):
    """`@fake-claude` on PATH, printing what the test says (or failing), and counting how often it ran."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    count = tmp_path / "count"
    exe = bin_dir / "@fake-claude"
    exe.write_text(f"#!{sys.executable}\nimport os, sys\nopen({str(count)!r}, 'a').write('x')\n"
                   "if os.environ.get('FAKE_ACCOUNTS_FAIL'): sys.exit(3)\n"
                   "print(os.environ.get('FAKE_ACCOUNTS', '[]'))\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:{__import__('os').environ['PATH']}")
    monkeypatch.setattr(talk_accounts, "COMMAND", ("@fake-claude", "account", "status", "--json"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    talk_accounts.forget()

    class Cmd:
        def says(self, rows):
            monkeypatch.setenv("FAKE_ACCOUNTS", json.dumps(rows))
            talk_accounts.forget()

        def runs(self):
            return len(count.read_text()) if count.exists() else 0

    cmd = Cmd()
    cmd.says(ACCOUNTS)
    return cmd


async def machines(client):
    return (await (await client.get("/api/machines")).json())["machines"]


def test_machines_carry_the_accounts_with_use_reset_full_and_default_and_never_a_folder(machine_command):
    async def go():
        async with running_server() as (client, server, fake):
            return await machines(client)

    rows = run(go())
    assert [(a["name"], a["percent"], a["full"], a["default"]) for a in rows[0]["accounts"]] == [
        ("petros", 53.0, False, False), ("sandy", 6.0, False, False), ("bondi", 100.0, True, True)]
    assert all("config_dir" not in a for a in rows[0]["accounts"]) and rows[0]["accounts"][1]["resets_at"] == 2e9 + 5e5


def test_the_default_is_the_account_this_server_runs_on_when_it_names_one(machine_command, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/h/.claude-sandy")
    rows = run(talk_accounts.read())
    assert [a["name"] for a in rows if a["default"]] == ["sandy"]


def test_a_missing_failing_or_one_account_command_means_no_choice(machine_command, monkeypatch):
    monkeypatch.setenv("FAKE_ACCOUNTS_FAIL", "1")
    talk_accounts.forget()
    assert run(talk_accounts.read()) == []                       # failing
    monkeypatch.delenv("FAKE_ACCOUNTS_FAIL")
    monkeypatch.setenv("FAKE_ACCOUNTS", "not json")
    talk_accounts.forget()
    assert run(talk_accounts.read()) == []                       # unreadable
    machine_command.says(ACCOUNTS[:1])
    assert run(talk_accounts.read()) == []                       # one account: nothing to choose
    monkeypatch.setattr(talk_accounts, "COMMAND", ("@no-such-command-here", "x"))
    talk_accounts.forget()
    assert run(talk_accounts.read()) == []                       # not on PATH


def test_the_reading_is_kept_for_a_minute_so_opening_the_page_does_not_ask_each_time(machine_command, monkeypatch):
    async def go():
        async with running_server() as (client, server, fake):
            await machines(client)
            await machines(client)
            await client.get("/api/accounts")
            return machine_command.runs()

    assert run(go()) == 1
    monkeypatch.setattr(time, "monotonic", lambda: time.time() + 3600 * 24 * 365 * 100)   # a minute later: asked again
    run(talk_accounts.read())
    assert machine_command.runs() == 2


def test_start_with_an_account_runs_the_note_on_that_accounts_folder_and_the_first_turn_uses_it(machine_command, claude):
    async def go():
        async with running_server() as (client, server, fake):
            resp = await client.post("/api/start", json={"account": "sandy"}, headers=PAGE)
            made = await resp.json()
            call, headers = server.calls[made["call"]], {"X-Talk-Token": made["token"]}
            await say(client, headers, "Plan the garden.")
            await until(lambda: answers(call))
            return resp.status, made, call

    status, made, call = run(go())
    assert status == 200 and made["account"] == "sandy"
    assert (call.account, call.account_name) == ("/h/.claude-sandy", "sandy")
    assert claude.runs()[0]["account"] == "/h/.claude-sandy"      # CLAUDE_CONFIG_DIR of the first turn
    saved = json.loads((talk.DATA_DIR / "notes" / call.id / "note.json").read_text())
    assert saved["account"] == "/h/.claude-sandy" and saved["account_name"] == "sandy"   # the note keeps it


def test_start_without_an_account_picks_none_for_the_person(machine_command):
    async def go():
        async with running_server() as (client, server, fake):
            made = await (await client.post("/api/start", json={}, headers=PAGE)).json()
            return made, server.calls[made["call"]]

    made, call = run(go())
    assert made["account"] is None and call.account is None


def test_a_full_account_an_unknown_one_and_a_folder_are_refused_and_no_note_is_made(machine_command):
    async def go():
        async with running_server() as (client, server, fake):
            out = []
            for name in ("bondi", "nobody", "/h/.claude-sandy"):
                resp = await client.post("/api/start", json={"account": name}, headers=PAGE)
                out.append((resp.status, (await resp.json())["error"]))
            return out, dict(server.calls)

    out, calls = run(go())
    assert [s for s, _ in out] == [409, 400, 400] and calls == {}
    assert "full until" in out[0][1] and "bondi" in out[0][1] and "Pick another account" in out[0][1]
    assert "$" not in "".join(e for _, e in out)



def test_on_a_gateway_a_start_for_this_machine_still_carries_its_account(machine_command, monkeypatch):
    """Main has a peer, so its middleware reads the start body once to see the machine named: the handler must still get it
    (12 December 2026: the pick of sandy was dropped on main and the note ran on the default)."""
    from test_peer import gateway

    monkeypatch.setenv("TALK_MACHINE_NAME", "main")

    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            made = await (await client.post("/api/start", json={"account": "sandy", "machine": "main", "language": "el"}, headers=PAGE)).json()
            return made, server.calls[made["call"]]

    made, call = run(go())
    assert made["account"] == "sandy" and call.account == "/h/.claude-sandy"
    assert call.args.language == "el"   # the rest of the body was dropped the same way
