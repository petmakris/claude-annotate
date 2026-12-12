"""Notes: a call keeps a folder that closing it never removes, the Notes list is a scan of those folders, and the page
with no call makes one at the first press (never on load)."""
import json
import time

import pytest

import talk
import talk_notes
from helpers import AUTH, add_call, make_args, run, running_server

PAGE = {"X-Talk-Page": "1"}
FORWARDED = {"X-Forwarded-For": "203.0.113.9"}


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))


def notes_root():
    return talk.DATA_DIR / "notes"


async def start(client, **body):
    resp = await client.post("/api/start", json=body, headers=PAGE)
    return resp.status, await resp.json()


# ---- the folder -----------------------------------------------------------------------------------------------------


def test_the_page_with_no_call_starts_nothing_and_a_call_it_makes_has_no_session_and_no_stage():
    async def go():
        async with running_server() as (client, server, fake):
            page = await client.get("/")
            html = await page.text()
            before = dict(server.calls)
            status, made = await start(client, language="en")
            call = server.calls[made["call"]]
            return page.status, html, before, status, made, call

    page_status, html, before, status, made, call = run(go())
    assert page_status == 200 and '"idle": true' in html and '"token": ""' in html
    assert before == {}  # opening the page made no call
    assert status == 200 and made["path"] == f"/c/{made['call']}" and made["token"]
    assert (call.kind, call.session_id, call.stage_cwd, call.stage_url) == ("dictated", None, None, None)
    note = json.loads((notes_root() / call.id / "note.json").read_text())
    assert (note["id"], note["kind"], note["session"], note["state"]) == (call.id, "dictated", None, "open")
    assert call.out_dir == notes_root() / call.id and (call.out_dir / "audio").is_dir() and call.transcript.is_file()


def test_a_speech_engine_that_cannot_start_is_a_speech_error_never_a_bare_500(monkeypatch):
    def broken(**kw):
        raise OSError("no route to the model host")

    monkeypatch.setattr(talk.speech, "ensure_running", broken)

    async def go():
        async with running_server() as (client, server, fake):
            status, body = await start(client)
            return status, body, dict(server.calls)

    status, body, calls = run(go())
    assert status == 503 and calls == {}
    assert body["error"].startswith("the speech engine could not start (no route to the model host)")
    assert body["error"].endswith("then try again.")  # a page presses a button; it is not told to run a command


def test_a_note_made_by_a_press_holds_the_floor_so_an_older_call_never_takes_the_recording_it_begins():
    async def go():
        async with running_server() as (client, server, fake):
            _, first = await start(client)
            _, second = await start(client)
            state = await (await client.get("/api/state", headers={"X-Talk-Token": second["token"]})).json()
            return first, second, state

    first, second, state = run(go())
    assert second["floor_n"] > first["floor_n"] > 0
    assert (state["floor_call"], state["floor_n"]) == (second["call"], second["floor_n"])


def test_the_note_keeps_no_token_and_the_call_file_keeps_it():
    async def go():
        async with running_server() as (client, server, fake):
            _, made = await start(client)
            return made, (notes_root() / made["call"] / "state.json").read_text()

    made, state = run(go())
    assert made["token"] not in state and '"pid"' not in state
    assert json.loads(state)["call"] == made["call"]


def test_only_this_computers_browser_or_one_that_opened_a_page_may_start_a_call():
    async def go():
        async with running_server() as (client, server, fake):
            no_header = await client.post("/api/start", json={})
            proxied = await client.post("/api/start", json={}, headers={**PAGE, **FORWARDED})
            locked = await client.get("/", headers=FORWARDED)
            locked_notes = await client.get("/api/notes", headers=FORWARDED)
            opened = await client.get("/")  # direct: sets the cookie
            proxied_with_cookie = await client.post("/api/start", json={}, headers={**PAGE, **FORWARDED})
            return (no_header.status, proxied.status, locked.status, locked_notes.status, opened.status,
                    proxied_with_cookie.status, len(server.calls))

    assert run(go()) == (403, 403, 404, 403, 200, 200, 1)


def test_closing_a_call_keeps_its_note_folder():
    async def go():
        async with running_server() as (client, server, fake):
            _, made = await start(client)
            call = server.calls[made["call"]]
            await client.post("/api/field", json={"text": "buy oat milk"}, headers={"X-Talk-Token": made["token"]})
            call.end("ended from the page")
            call.turns.end_collected.set()
            await server.close(call)
            return call.id, dict(server.calls), talk.talk_files.read(talk.talk_files.state_file(call.id))

    call_id, held, run_state = run(go())
    folder = notes_root() / call_id
    assert held == {} and run_state is None  # the server let go of it, as before
    assert sorted(p.name for p in folder.iterdir()) == ["audio", "events.jsonl", "note.json", "state.json", "transcript.md"]
    note = json.loads((folder / "note.json").read_text())
    assert (note["state"], note["ended"]) == ("ended", "ended from the page")
    assert "buy oat milk" in (folder / "transcript.md").read_text()  # words never sent are in the transcript
    assert json.loads((folder / "state.json").read_text())["note"]["field"] == "buy oat milk"


def test_a_launch_with_no_out_folder_keeps_its_files_in_the_note_folder_and_an_explicit_one_still_wins(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            default = await talk.register_call(server, {"topic": "T", "staged": False})
            named = await talk.register_call(server, {"topic": "U", "staged": False, "out": str(tmp_path / "mine")})
            return [json.loads(r.text)["call"] for r in (default, named)], server

    (a, b), server = run(go())
    assert server.calls[a].out_dir == notes_root() / a
    assert server.calls[b].out_dir == tmp_path / "mine" and (notes_root() / b / "note.json").is_file()


# ---- the list ------------------------------------------------------------------------------------------------------


def write_note(note_id, **fields):
    note = {"id": note_id, "kind": "talked", "title": "T", "first_words": "hello", "started": 1.0, "updated": 1.0,
            "state": "ended", "ended": "done", "session": None, "folder": None, "has_prompt": False, **fields}
    talk_notes.write(notes_root(), note_id, note, {"call": note_id, "entries": [
        {"id": 0, "who": "you", "text": "first thing"}, {"id": 1, "who": "claude", "text": "an answer"}], "field": ""})


def test_the_list_is_a_scan_of_the_folders_newest_first_and_a_folder_that_is_no_note_is_left_out():
    write_note("old", updated=10.0)
    write_note("new", updated=20.0, kind="refined", has_prompt=True)
    (notes_root() / "stray").mkdir(parents=True)
    (notes_root() / "stray" / "note.json").write_text("{not json")

    async def go():
        async with running_server() as (client, server, fake):
            return await (await client.get("/api/notes")).json()

    listed = run(go())
    assert [n["id"] for n in listed["notes"]] == ["new", "old"]
    assert listed["notes"][0]["kind"] == "refined" and listed["other"] is None


def test_a_note_cut_off_while_open_is_listed_as_ended_and_an_open_call_says_what_it_needs():
    write_note("cut", state="open", ended=None)

    async def go():
        async with running_server() as (client, server, fake):
            _, made = await start(client)
            call = server.calls[made["call"]]
            call.add("claude", "an answer")
            rows = {n["id"]: n for n in (await (await client.get("/api/notes")).json())["notes"]}
            return call.id, rows

    call_id, rows = run(go())
    assert (rows["cut"]["state"], rows["cut"]["ended"]) == ("ended", "the server stopped") and "call" not in rows["cut"]
    assert rows[call_id]["state"] == "open" and rows[call_id]["call"]["unheard"] == 1


def test_one_note_is_read_whole_with_its_text_its_prompt_and_the_line_that_attaches_to_its_session(monkeypatch):
    monkeypatch.setenv("TALK_ATTACH_COMMAND", "resume-here {id}")
    write_note("n1", session="sess-1", has_prompt=True, first_words="first thing")
    (notes_root() / "n1" / "prompt.txt").write_text("Do the thing.\n")

    async def go():
        async with running_server() as (client, server, fake):
            got = await client.get("/api/notes/n1")
            missing = await client.get("/api/notes/none")
            return got.status, await got.json(), missing.status

    status, body, missing = run(go())
    assert (status, missing) == (200, 404)
    assert body["text"] == "You: first thing\n\nClaude: an answer"
    assert body["prompt"] == "Do the thing.\n" and body["note"]["attach"] == "resume-here sess-1"
    assert [e["who"] for e in body["entries"]] == ["you", "claude"]


def test_a_past_note_opens_read_only_and_an_open_one_is_its_call_page():
    write_note("past")

    async def go():
        async with running_server() as (client, server, fake):
            past = await client.get("/n/past")
            gone = await client.get("/n/none")
            _, made = await start(client)
            live = await client.get(f"/n/{made['call']}", allow_redirects=False)
            return past.status, await past.text(), gone.status, live.status, live.headers["Location"], made["call"]

    past, html, gone, live, where, call_id = run(go())
    assert (past, gone, live) == (200, 404, 302) and where == f"/c/{call_id}"
    assert '"readonly": true' in html and '"first_words": "hello"' in html


def test_the_notes_page_is_served_and_gated_like_the_list():
    async def go():
        async with running_server() as (client, server, fake):
            locked = await client.get("/notes", headers=FORWARDED)  # before any cookie
            ok = await client.get("/notes")
            return ok.status, await ok.text(), locked.status

    status, html, locked = run(go())
    assert (status, locked) == (200, 404) and "<h1>Sessions</h1>" in html and "New session" in html and "New note" not in html


def test_sessions_is_the_same_list_under_the_word_the_page_uses_and_is_gated_alike():
    async def go():
        async with running_server() as (client, server, fake):
            locked = await client.get("/sessions", headers=FORWARDED)
            alias = await client.get("/sessions")
            old = await client.get("/notes")
            return alias.status, await alias.text(), locked.status, await old.text()

    status, html, locked, old = run(go())
    assert (status, locked) == (200, 404) and html == old and "<h1>Sessions</h1>" in html


# ---- what the call keeps ----------------------------------------------------------------------------------------------


def test_the_words_in_the_field_are_kept_with_the_call_and_make_its_first_words(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = add_call(server, tmp_path)
            bad = await client.post("/api/field", json={"text": 5}, headers=AUTH)
            ok = await client.post("/api/field", json={"text": "  remember the milk please  "}, headers=AUTH)
            same = await client.post("/api/field", json={"text": "  remember the milk please  "}, headers=AUTH)
            stranger = await client.post("/api/field", json={"text": "x"}, headers={"X-Talk-Token": "nobody"})
            return call, bad.status, await ok.json(), await same.json(), stranger.status

    call, bad, ok, same, stranger = run(go())
    assert (bad, ok, same, stranger) == (400, {"saved": True}, {"saved": False}, 403)
    assert call.note_json()["first_words"] == "remember the milk please"


def test_a_prompt_is_kept_beside_the_note_and_makes_it_a_refined_one(tmp_path):
    call = talk.Call(make_args(), "T", tmp_path / "n")
    call.id, call.note_dir, call.kind = "c1", tmp_path / "n", "dictated"
    call.set_prompt("  Write the thing.  ")
    assert (tmp_path / "n" / "prompt.txt").read_text() == "Write the thing.\n"
    assert (call.kind, call.note_json()["has_prompt"]) == ("refined", True)
    call.set_prompt("")
    assert not (tmp_path / "n" / "prompt.txt").exists() and call.note_json()["has_prompt"] is False


def test_the_note_survives_a_restart_of_the_server(tmp_path):
    call = talk.Call(make_args(), "T", tmp_path / "n")
    call.id, call.token, call.note_dir, call.kind = "c1", "tok", tmp_path / "n", "dictated"
    call.field, call.session_id = "unsent words", "sess"
    call.set_prompt("a prompt")
    back = talk.Call.restore(call.snapshot())
    assert (back.kind, back.field, back.prompt, back.session_id, back.note_dir) == ("refined", "unsent words", "a prompt", "sess", tmp_path / "n")


def test_a_note_that_cannot_be_saved_does_not_stop_the_call(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(talk_notes, "write", refuse)

    async def go():
        async with running_server() as (client, server, fake):
            _, made = await start(client)
            return (await client.get("/api/state", headers={"X-Talk-Token": made["token"]})).status

    assert run(go()) == 200


# ---- talk_notes ------------------------------------------------------------------------------------------------------


def test_first_words_are_cut_at_a_word_and_come_from_the_first_turn_else_the_field():
    long = "word " * 40
    assert talk_notes.first_words("  a \n b  ") == "a b"
    cut = talk_notes.first_words(long)
    assert cut.endswith("…") and len(cut) <= 81 and not cut[:-1].endswith(" ")
    assert talk_notes.first_words_of([{"who": "claude", "text": "x"}, {"who": "you", "text": "my turn"}], "field") == "my turn"
    assert talk_notes.first_words_of([], "just the field") == "just the field"


def test_the_text_to_copy_leaves_out_a_replaced_answer_and_adds_the_words_not_sent():
    entries = [{"who": "you", "text": "q"}, {"who": "claude", "text": "old", "superseded": True},
               {"who": "claude", "text": "new"}, {"who": "status", "text": "working"}]
    assert talk_notes.plain_text("T", entries, "more") == "You: q\n\nClaude: new\n\nYou (not sent): more"


def test_a_note_id_is_only_a_folder_name(tmp_path):
    assert talk_notes.note_dir(tmp_path, "../../etc") == tmp_path / "etc"
    assert talk_notes.note_dir(tmp_path, "..") == tmp_path / "_" and talk_notes.note_dir(tmp_path, "") == tmp_path / "_"
    assert talk_notes.read(tmp_path, "../../x") is None
    assert talk_notes.scan(tmp_path / "missing") == []


def test_the_data_folder_can_be_moved_for_a_server_run_beside_the_real_one(monkeypatch, tmp_path):
    monkeypatch.delenv("TALK_RUN_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("TALK_DATA_DIR", raising=False)
    assert talk.talk_files.data_dir() == tmp_path / "xdg" / "talk"
    monkeypatch.setenv("TALK_DATA_DIR", str(tmp_path / "mine"))
    assert talk.talk_files.data_dir() == tmp_path / "mine"
    assert talk.talk_files.run_dir() == tmp_path / "mine" / "run"  # its servers and calls are found there too


def test_a_call_carried_over_from_code_before_notes_becomes_a_note(tmp_path):
    async def go():
        async with running_server() as (client, server, fake):
            call = talk.Call(make_args(), "Old", tmp_path / "old-out")
            call.id, call.token = "old-call", "old-token"
            server.adopt(call, {})
            return call.note_dir, (talk.DATA_DIR / "notes" / "old-call" / "note.json").is_file()

    note_dir, written = run(go())
    assert note_dir == notes_root() / "old-call" and written


def test_the_page_that_starts_an_item_calls_it_a_new_session_and_the_header_button_says_sessions():
    """12 December 2026: a conversation an assistant answers is a session on screen; the header said "New note" and "Notes"."""
    async def go():
        async with running_server() as (client, server, fake):
            page = await client.get("/?new=1")
            return await page.text()

    html = run(go())
    assert talk.DEFAULT_TOPIC == "New session"
    assert '"topic": "New session"' in html and "New note" not in html
    assert 'id="notesbtn" type="button" aria-label="Sessions"' in html and 'data-t="head.notes">Sessions<' in html
