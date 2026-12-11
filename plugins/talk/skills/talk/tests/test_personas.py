"""A persona answers a note (talk_personas.py, and Server.run_persona_turn in talk.py): the setting, the card, one ask
read as a stream of lines, what is done with words that come from outside, and a note whose turns go to a persona's
service instead of a Claude run. The persona here is a small server of the test's own, never a real one."""
import asyncio
import json
import sys
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

import talk
import talk_personas as per
from helpers import run, running_server

PAGE = {"X-Talk-Page": "1"}
CARD = {"id": "guide", "name": "Guide", "about": "Knows the walking routes.", "holds": "Has read 12 pages.",
        "placeholder": "Ask Guide", "voice": "test-guide-voice"}
SOURCE = {"title": "Route 4", "kind": "page", "url": "https://example.org/routes/4", "detail": "v3"}


class FakePersona:
    """A persona service. `lines` is what the next ask streams; `asked` is every body it was sent."""

    def __init__(self):
        self.asked: list[dict] = []
        self.headers: list[dict] = []
        self.lines: list = [{"type": "answer", "ok": True, "text": "Take route 4."}]
        self.delay = 0.0          # a pause before each line
        self.status = 200
        self.card = dict(CARD)
        self.card_status = 200
        self.closed = asyncio.Event()

    def app(self):
        async def card(request):
            self.headers.append(dict(request.headers))
            return web.json_response(self.card, status=self.card_status)

        async def ask(request):
            self.asked.append(await request.json())
            self.headers.append(dict(request.headers))
            if self.status != 200:
                return web.json_response({"error": "the persona is closed today"}, status=self.status)
            resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
            await resp.prepare(request)
            try:
                for line in self.lines:
                    await asyncio.sleep(self.delay)
                    await resp.write((line if isinstance(line, bytes) else json.dumps(line).encode()) + b"\n")
                await resp.write_eof()
            except (ConnectionResetError, asyncio.CancelledError):
                self.closed.set()
                raise
            return resp

        app = web.Application()
        app.add_routes([web.get("/persona", card), web.post("/ask", ask)])
        return app


class served_persona:
    def __init__(self, fake=None):
        self.fake = fake or FakePersona()

    async def __aenter__(self):
        self.server = TestServer(self.fake.app())
        await self.server.start_server()
        self.url = f"http://127.0.0.1:{self.server.port}"
        return self.fake, per.Persona(id="guide", url=self.url)

    async def __aexit__(self, *exc):
        await self.server.close()


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))
    per._cards.clear()


async def until(check, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        got = check()
        if got:
            return got
        await asyncio.sleep(0.05)
    raise AssertionError("it did not happen in time")


def ask(persona, text="Which way?", **kw):
    return per.ask(persona, text, thread="note-1", turn="note-1:t1", asker="ana", **kw)


# ---- the setting ------------------------------------------------------------------------------------------------------

def test_the_setting_lists_personas_as_id_and_address_pairs_and_leaves_out_what_is_not_one():
    env = {"TALK_PERSONAS": "guide=http://127.0.0.1:7400/, cook=https://cook.example.org bad bad=ftp://x Loud=http://127.0.0.1:1 guide=http://127.0.0.1:9",
           "TALK_PERSONA_COOK_TOKEN_COMMAND": "print-token cook"}
    got = per.configured(env)
    assert [(p.id, p.url, p.token_command) for p in got] == [
        ("guide", "http://127.0.0.1:7400", ""), ("cook", "https://cook.example.org", "print-token cook"), ("loud", "http://127.0.0.1:1", "")]
    assert per.configured({}) == [] and per.find("COOK", env).id == "cook" and per.find("nobody", env) is None
    assert per.token_variable("night-cook") == "TALK_PERSONA_NIGHT_COOK_TOKEN_COMMAND"


def test_an_address_on_another_computer_needs_a_token_command_and_one_on_this_computer_needs_none():
    here = [per.Persona("a", u) for u in ("http://127.0.0.1:1", "http://localhost:2", "http://[::1]:3")]
    away = per.Persona("b", "https://persona.example.org")
    assert [per.refusal(p) for p in here] == ["", "", ""]
    assert "TALK_PERSONA_B_TOKEN_COMMAND is not set" in per.refusal(away)
    assert per.refusal(per.Persona("b", "https://persona.example.org", token_command="print-token")) == ""
    refused = run(ask(away))
    listed = run(per.card(per.Persona("b", "https://persona.example.org")))
    assert "another computer" in refused.error and (listed.available, listed.name) == (False, "b") and "another computer" in listed.why


# ---- the card ---------------------------------------------------------------------------------------------------------

def test_a_card_names_the_persona_and_a_service_that_is_down_keeps_the_name_it_showed_before():
    async def go():
        async with served_persona() as (fake, persona):
            up = await per.card(per.Persona("guide", persona.url))
            url = persona.url
        down = await per.card(per.Persona("guide", url))
        never = await per.card(per.Persona("other", url))
        return up, down, never

    up, down, never = run(go())
    assert (up.available, up.name, up.about, up.holds, up.placeholder, up.voice) == (
        True, "Guide", "Knows the walking routes.", "Has read 12 pages.", "Ask Guide", "test-guide-voice")
    assert (down.available, down.name, down.why) == (False, "Guide", "its service is not running")
    assert (never.available, never.name) == (False, "other")
    assert set(up.public()) == {"id", "name", "about", "holds", "placeholder", "available", "why"}   # never the address


# ---- one ask ----------------------------------------------------------------------------------------------------------

def test_an_ask_posts_the_words_with_the_thread_the_turn_and_the_asker_and_reads_the_answer_its_sources_and_what_was_kept():
    async def go():
        async with served_persona() as (fake, persona):
            fake.lines = [{"type": "status", "words": "Searching its memory"}, {"type": "alive"}, {"type": "status", "words": "Searching its memory"},
                          {"type": "status", "words": "Reading a page"}, b"not json", {"type": "answer", "ok": True, "text": "Take route 4.",
                           "sources": [SOURCE], "stored": [{"id": 21, "kind": "note", "title": "Route 4 is open"}]}]
            said, alive = [], []
            got = await ask(persona, on_status=said.append, on_alive=lambda: alive.append(1))
            return fake, got, said, alive

    fake, got, said, alive = run(go())
    assert fake.asked == [{"text": "Which way?", "thread": "note-1", "turn": "note-1:t1", "asker": "ana", "door": "talk"}]
    assert fake.headers[-1]["Accept"] == "application/x-ndjson" and "Authorization" not in fake.headers[-1]
    assert (got.text, got.error, got.sources) == ("Take route 4.", None, [SOURCE])
    assert got.stored == [{"id": "21", "kind": "note", "title": "Route 4 is open"}]
    assert said == ["Searching its memory", "Reading a page"] and alive   # each new status once; the queue hears it is alive


def test_a_persona_that_says_it_cannot_answer_a_service_that_refuses_and_one_that_is_gone_are_errors_never_a_crash():
    async def go():
        async with served_persona() as (fake, persona):
            fake.lines = [{"type": "answer", "ok": False, "text": "I do not know that area."}]
            cannot = await ask(persona)
            fake.lines = [{"type": "answer", "ok": True, "text": "  "}]
            empty = await ask(persona)
            fake.lines = [{"type": "status", "words": "Thinking"}]
            cut = await ask(persona)
            fake.status = 503
            refused = await ask(persona)
        gone = await ask(persona)
        return cannot, empty, cut, refused, gone

    cannot, empty, cut, refused, gone = run(go())
    assert cannot.error == "I do not know that area." and cannot.text == ""
    assert empty.error == per.NO_ANSWER and "before it was whole" in cut.error
    assert refused.error == "the persona is closed today" and gone.error == "its service is not running"


def test_a_persona_that_goes_silent_fails_and_a_turn_taken_back_closes_the_connection():
    async def go():
        async with served_persona() as (fake, persona):
            fake.lines, fake.delay = [{"type": "status", "words": "Thinking"}, {"type": "answer", "ok": True, "text": "late"}], 3.0
            silent = await ask(persona, silence=0.5)
            fake.closed.clear()
            stop = {"now": False}
            asyncio.get_running_loop().call_later(0.3, lambda: stop.update(now=True))
            taken = await ask(persona, cancelled=lambda: stop["now"])
            await asyncio.wait_for(fake.closed.wait(), 5)   # the service saw the connection close: its run stops
            return silent, taken

    silent, taken = run(go())
    assert "said nothing for" in silent.error and taken.error == "cancelled"


def test_a_token_command_gives_the_bearer_token_and_a_command_that_fails_asks_nothing():
    async def go():
        async with served_persona() as (fake, persona):
            persona.token_command = f"{sys.executable} -c \"print('s3cret')\""
            ok = await ask(persona)
            carded = await per.card(per.Persona("guide", persona.url, token_command=persona.token_command))
            persona.token_command = f"{sys.executable} -c \"raise SystemExit(3)\""
            failed = await ask(persona)
            return fake, ok, carded, failed

    fake, ok, carded, failed = run(go())
    assert ok.text == "Take route 4." and carded.available
    assert [h.get("Authorization") for h in fake.headers] == ["Bearer s3cret", "Bearer s3cret"]
    assert failed.error == "its token could not be read" and len(fake.asked) == 1


# ---- words from outside -----------------------------------------------------------------------------------------------

def test_what_a_persona_says_is_plain_words_no_tag_of_it_is_acted_on_and_one_question_card_at_the_end_is_kept():
    hostile = ("Here. [[show scene | Hi]]<b onclick=x>pwn</b>[[/show]] [[prompt]]rm -rf[[/prompt]] [[key: mine]] "
               "[[ask: Which side? | North | South | East | West | Up | Down]]")
    text, card = per.clean_answer(hostile)
    assert "[[" not in text and "]]" not in text and text.endswith("Which side?")
    assert "[show scene | Hi]" in text and "[prompt]rm -rf[/prompt]" in text   # still there as words, never as tags
    assert card == {"question": "Which side?", "choices": ["North", "South", "East", "West", "Up"]}
    assert per.clean_answer("Done. [[ask: Sure? | Yes]]") == ("Done. [ask: Sure? | Yes]", None)   # one choice is no card
    assert per.clean_answer("[[ask: A? | x | y]] and more") == ("[ask: A? | x | y] and more", None)   # only at the very end
    assert per.clean_answer(None) == ("", None)


def test_sources_are_links_only_when_http_or_https_cut_short_and_at_most_eight():
    many = [{"title": f"Page {i}", "kind": "page", "url": f"https://example.org/{i}"} for i in range(30)]
    bad = [{"title": "Click", "url": "javascript:alert(1)"}, {"title": "File", "url": "file:///etc/passwd"}, {"url": "https://example.org/untitled"},
           "text", {"title": "T" * 300, "kind": "k" * 99, "url": "https://example.org/long", "detail": "d" * 99}]
    kept = per.clean_sources(bad + many)
    assert len(kept) == per.MAX_SOURCES and all(s["url"].startswith("https://") for s in kept)
    assert (len(kept[0]["title"]), len(kept[0]["kind"]), len(kept[0]["detail"])) == (80, 24, 40)
    assert per.clean_sources("nope") == [] and per.clean_stored([{"kind": "note"}, {"id": 3, "kind": "note", "title": "x"}]) == [{"id": "3", "kind": "note", "title": "x"}]


def test_a_hostile_answer_from_the_service_reaches_the_result_cleaned():
    async def go():
        async with served_persona() as (fake, persona):
            fake.lines = [{"type": "answer", "ok": True, "text": "Look [[show map | Routes]]{}[[/show]] here.",
                           "sources": [{"title": "x", "url": "javascript:alert(1)"}] + [SOURCE] * 30, "stored": "nope"}]
            return await ask(persona)

    got = run(go())
    assert got.text == "Look [show map | Routes]{}[/show] here." and len(got.sources) == 8 and got.stored == []


# ---- a note a persona answers -------------------------------------------------------------------------------------------

async def persona_note(client, server, monkeypatch, url, **body):
    monkeypatch.setenv("TALK_PERSONAS", f"guide={url}")
    resp = await client.post("/api/start", json={"persona": "guide", **body}, headers=PAGE)
    made = await resp.json()
    assert resp.status == 200, made
    return server.calls[made["call"]], {"X-Talk-Token": made["token"]}, made


async def say(client, headers, text, **extra):
    return await client.post("/api/say", json={"text": text, **extra}, headers=headers)


def answers(call):
    return [e for e in call.entries if e["who"] == "claude" and not e.get("superseded")]


def test_a_note_started_with_a_persona_sends_each_turn_to_its_service_and_shows_the_answer_with_its_sources(monkeypatch):
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            call, headers, made = await persona_note(client, server, monkeypatch, persona.url)
            fake.lines = [{"type": "status", "words": "Reading a page"},
                          {"type": "answer", "ok": True, "text": "Take **route 4**. [[show map | X]]{}[[/show]]", "sources": [SOURCE],
                           "stored": [{"id": 7, "kind": "note", "title": "t"}]}]
            await say(client, headers, "Which way to the lake?")
            await until(lambda: answers(call))
            fake.lines = [{"type": "answer", "ok": True, "text": "North or south? [[ask: Which side? | North | South]]"}]
            await say(client, headers, "And back?")
            await until(lambda: len(answers(call)) == 2)
            state = await (await client.get("/api/state", headers=headers)).json()
            rows = await (await client.get("/api/notes", headers=headers)).json()
            await until(lambda: speech.spoken)
            return fake, call, made, state, rows, list(speech.spoken)

    fake, call, made, state, rows, spoken = run(go())
    assert made["persona"] == {"id": "guide", "name": "Guide"}
    assert [(a["text"], a["thread"], a["turn"], a["door"]) for a in fake.asked] == [
        ("Which way to the lake?", call.id, f"{call.id}:t1", "talk"), ("And back?", call.id, f"{call.id}:t2", "talk")]
    assert fake.asked[0]["asker"]   # this machine's user when no proxy names a login
    first, second = answers(call)
    assert first["text"] == "Take route 4. [show map | X]{}[/show]" and first["sources"] == [SOURCE]   # words only: no board was made
    assert first["stored"] == [{"id": "7", "kind": "note", "title": "t"}] and not call.board.items
    assert second["ask"] == {"question": "Which side?", "choices": ["North", "South"]} and second["text"].endswith("Which side?")
    assert state["persona"] == {"id": "guide", "name": "Guide"} and state["attach"] is None and call.session_id is None
    assert any(e["who"] == "status" and e["text"] == "Reading a page" for e in call.entries)
    assert call.kind == "talked" and call.voice == "test-voice"   # the card's voice is not one this engine has
    assert rows["notes"][0]["persona"] == {"id": "guide", "name": "Guide"}
    saved = json.loads((talk.DATA_DIR / "notes" / call.id / "note.json").read_text())
    assert saved["persona"] == {"id": "guide", "name": "Guide"}
    assert "**Guide:** Take route 4." in call.transcript.read_text()
    assert all("example.org" not in s for s in spoken)   # a source is never read aloud


def test_a_persona_nobody_set_up_or_whose_service_is_down_starts_no_note_and_refine_and_start_work_are_refused(monkeypatch):
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            monkeypatch.setenv("TALK_PERSONAS", f"guide={persona.url} ghost=http://127.0.0.1:9")
            unknown = await client.post("/api/start", json={"persona": "nobody"}, headers=PAGE)
            down = await client.post("/api/start", json={"persona": "ghost"}, headers=PAGE)
            call, headers, _ = await persona_note(client, server, monkeypatch, persona.url)
            refine = await say(client, headers, "make this a prompt", refine=True)
            work = await client.post("/api/start-work", json={}, headers=headers)
            return unknown.status, down.status, (await down.json())["error"], refine.status, work.status, len(fake.asked)

    assert run(go()) == (400, 409, "ghost cannot answer now: its service is not running", 409, 409, 0)


def test_a_persona_that_does_not_answer_leaves_the_turn_not_picked_up_with_the_reason_and_send_again_asks_again(monkeypatch):
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            call, headers, _ = await persona_note(client, server, monkeypatch, persona.url)
            fake.status = 503
            await say(client, headers, "Which way?")
            await until(lambda: call.not_picked)
            why, stalled = call.not_picked, call.turns.stalled
            monkeypatch.setenv("TALK_PERSONAS", "")
            server.wake(call)
            await until(lambda: "not set up" in (call.not_picked or ""))
            return why, stalled, call.not_picked, answers(call)

    why, stalled, unset, got = run(go())
    assert why == "Guide did not answer: the persona is closed today" and stalled and got == []
    assert unset.startswith("Guide is not set up on this computer")


def test_words_said_while_the_persona_works_keep_its_first_answer_unspoken_and_the_next_ask_covers_them(monkeypatch):
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            call, headers, _ = await persona_note(client, server, monkeypatch, persona.url)
            fake.delay = 0.6
            await say(client, headers, "Which way to the lake?")
            await until(lambda: fake.asked)
            await say(client, headers, "On foot, I mean.")
            await until(lambda: len(fake.asked) == 2 and answers(call), timeout=20)
            return fake, call

    fake, call = run(go())
    kept = [e for e in call.entries if e["who"] == "claude" and e.get("superseded")]
    assert len(kept) == 1 and kept[0]["speech"] == "skipped" and len(answers(call)) == 1


def test_the_note_keeps_its_persona_across_a_restart_of_the_server(monkeypatch, tmp_path):
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            call, headers, _ = await persona_note(client, server, monkeypatch, persona.url)
            return talk.Call.restore(json.loads(json.dumps(call.snapshot())))

    again = run(go())
    assert (again.persona, again.persona_name, bool(again.asker), again.self_answered) == ("guide", "Guide", True, True)
    assert again.persona_view() == {"id": "guide", "name": "Guide"} and again.view()["persona"] == {"id": "guide", "name": "Guide"}


# ---- the pages ----------------------------------------------------------------------------------------------------------

def config_of(html: str) -> dict:
    return json.loads(html.split("window.CFG = ", 1)[1].split(";</script>", 1)[0])


def test_the_page_with_no_call_lists_the_personas_with_their_cards_and_an_address_chooses_one(monkeypatch):
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            none = config_of(await (await client.get("/")).text())
            monkeypatch.setenv("TALK_PERSONAS", f"guide={persona.url} ghost=http://127.0.0.1:9")
            home = config_of(await (await client.get("/")).text())
            chosen = config_of(await (await client.get("/p/guide")).text())
            missing = config_of(await (await client.get("/p/nobody")).text())
            call, headers, _ = await persona_note(client, server, monkeypatch, persona.url)
            live = config_of(await (await client.get(f"/c/{call.id}")).text())
            return none, home, chosen, missing, live, persona.url

    none, home, chosen, missing, live, url = run(go())
    assert "personas" not in none and "persona" not in none   # nothing set up: the page is as it was
    assert [(p["id"], p["name"], p["available"]) for p in home["personas"]] == [("guide", "Guide", True), ("ghost", "ghost", False)]
    assert home["personas"][1]["why"] == "its service is not running" and "persona" not in home
    assert url not in json.dumps(home)   # a page never learns an address
    assert chosen["persona"] == "guide" and missing["personaMissing"] == "nobody" and "persona" not in missing
    assert live["personaOf"] == {"id": "guide", "name": "Guide"}


def test_an_address_named_for_a_persona_opens_talk_on_it_as_that_persona_s_own_app(monkeypatch):
    """`guide.mac.example` opens the page as `/p/guide` does, under the persona's name and icon, so a home screen link
    to it is the persona's own app; any other address is Talk."""
    async def go():
        async with served_persona() as (fake, persona), running_server() as (client, server, speech):
            monkeypatch.setenv("TALK_PERSONAS", f"guide={persona.url}")
            own = await (await client.get("/", headers={"Host": "guide.mac.example:443"})).text()
            talk = await (await client.get("/", headers={"Host": "talk.mac.example"})).text()
            manifest = await client.get("/app/guide.webmanifest")
            body = json.loads(await manifest.text())
            icons = [(await client.get(i["src"])).status for i in body["icons"]]
            nobody = (await client.get("/app/nobody.webmanifest")).status
            return own, talk, manifest.content_type, body, icons, nobody

    own, talk, kind, body, icons, nobody = run(go())
    assert config_of(own)["persona"] == "guide" and config_of(own)["app"] == "Guide"
    assert "<title>Guide</title>" in own and 'href="/app/guide.webmanifest"' in own and "persona-apple-touch-icon" in own
    assert "persona" not in config_of(talk) and "app" not in config_of(talk) and "/static/manifest.webmanifest" in talk
    assert kind == "application/manifest+json" and body["name"] == "Guide" and body["start_url"] == "/"
    assert icons == [200] * len(icons) and nobody == 404


def test_the_page_names_the_machine_it_runs_on(monkeypatch):
    import talk
    monkeypatch.setenv("TALK_MACHINE_NAME", "Mac")
    assert talk.machine_name() == "Mac"
    assert talk.machine_name({}) and "." not in talk.machine_name({})   # unset: the host's short name

    async def go():
        async with running_server() as (client, server, speech):
            return config_of(await (await client.get("/")).text())
    assert run(go())["machine"] == "Mac"


def test_the_service_keeps_the_personas_setting_and_each_token_command(tmp_path):
    import talk_service

    env = {"PATH": "/usr/bin", "TALK_SPEECH": "local", "TALK_PERSONAS": "guide=http://127.0.0.1:7400",
           "TALK_PERSONA_GUIDE_TOKEN_COMMAND": "print-token guide", "TALK_PERSONA_X": "no", "UNRELATED": "x"}
    kept = talk_service.service_env(env)
    assert kept["TALK_PERSONAS"] == "guide=http://127.0.0.1:7400" and kept["TALK_PERSONA_GUIDE_TOKEN_COMMAND"] == "print-token guide"
    assert "TALK_PERSONA_X" not in kept and "UNRELATED" not in kept
