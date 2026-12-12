"""The gateway (talk_peer.py): main also lists and serves the notes of one other Talk server, its peer, and can start a note there.
The peer here is a small aiohttp app that records what reaches it."""
import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

import talk
import talk_peer
from helpers import run, running_server

PAGE = {"X-Talk-Page": "1"}


@pytest.fixture(autouse=True)
def speech_is_ready(monkeypatch):
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda name=None: (name or "test-voice", None))
    monkeypatch.setenv("TALK_MACHINE_NAME", "main")


class FakePeer:
    def __init__(self):
        self.seen = []   # (method, path_qs, headers, body)
        self.notes = [{"id": "pn1", "title": "From the Mac", "updated": 50.0, "state": "ended"}]
        self.calls = [{"id": "peercall1", "topic": "Mac call", "started": 1.0}]
        self.release = asyncio.Event()

    def app(self):
        async def record(request):
            self.seen.append((request.method, request.path_qs, dict(request.headers), await request.read()))

        async def health(request):
            return web.json_response({"error": "forbidden"}, status=403)   # as the real one, without a token

        async def notes(request):
            await record(request)
            return web.json_response({"notes": self.notes, "other": None})

        async def calls(request):
            await record(request)
            if request.headers.get("X-Talk-Gateway") != "1":
                return web.json_response({"error": "forbidden"}, status=403)
            return web.json_response({"calls": self.calls})

        async def start(request):
            await record(request)
            resp = web.json_response({"call": "peercall1", "token": "peertok", "path": "/c/peercall1"})
            resp.set_cookie("talk_last", "peercall1")
            resp.set_cookie("talk_home", "the-peers-own-key")
            return resp

        async def page(request):
            await record(request)
            return web.Response(text="<html>the Mac's page</html>", content_type="text/html")

        async def personas(request):
            await record(request)
            return web.json_response({"personas": [{"id": "mandy", "name": "Mandy", "about": "", "holds": "", "placeholder": "",
                                                    "available": True, "why": ""}]})

        async def accounts(request):
            await record(request)
            return web.json_response({"accounts": [{"name": "petros", "percent": 12.0, "resets_at": 2e9, "full": False, "default": True},
                                                   {"name": "sandy", "percent": 3.0, "resets_at": 2e9, "full": False, "default": False}]})

        async def anything(request):
            await record(request)
            return web.json_response({"v": "1", "token": request.headers.get("X-Talk-Token")})

        async def audio(request):
            await record(request)
            resp = web.StreamResponse(headers={"Content-Type": "audio/mpeg"})
            await resp.prepare(request)
            await resp.write(b"first-")
            await asyncio.wait_for(self.release.wait(), 10)
            await resp.write(b"second")
            await resp.write_eof()
            return resp

        app = web.Application()
        app.add_routes([web.get("/api/health", health), web.get("/api/notes", notes), web.get("/api/calls", calls),
                        web.get("/api/personas", personas), web.get("/api/accounts", accounts), web.post("/api/start", start), web.get("/c/peercall1", page), web.get("/n/pn1", page),
                        web.get("/api/notes/pn1", anything), web.get("/c/peercall1/audio/0001.mp3", audio),
                        web.get("/api/state", anything), web.post("/api/listen", anything), web.post("/api/account", anything)])
        return app


@asynccontextmanager
async def gateway(monkeypatch, up=True):
    """Main with a peer set; yields (client, server, peer, peer_server). With up=False the peer's address answers nothing."""
    peer = FakePeer()
    peer_server = TestServer(peer.app())
    await peer_server.start_server()
    url = str(peer_server.make_url("")).rstrip("/")
    if not up:
        await peer_server.close()
    monkeypatch.setenv("TALK_PEER_URL", url)
    monkeypatch.setenv("TALK_PEER_NAME", "Mac")
    try:
        async with running_server() as (client, server, fake):
            yield client, server, peer, peer_server
    finally:
        if up:
            await peer_server.close()


def test_machines_lists_this_one_and_the_peer_with_whether_it_answered(monkeypatch):
    async def go(up):
        async with gateway(monkeypatch, up) as (client, *_):
            return await (await client.get("/api/machines")).json()

    up = run(go(True))["machines"]
    assert [{k: m[k] for k in ("name", "here", "up")} for m in up] == [{"name": "main", "here": True, "up": True},
                                                                      {"name": "Mac", "here": False, "up": True}]
    assert up[0]["personas"] == [] and [p["id"] for p in up[1]["personas"]] == ["mandy"]   # each machine's own personas
    assert up[0]["accounts"] == [] and [a["name"] for a in up[1]["accounts"]] == ["petros", "sandy"]   # and its own Claude accounts
    assert run(go(False))["machines"][1] == {"name": "Mac", "here": False, "up": False, "personas": [], "accounts": []}


def test_with_no_peer_machines_has_only_its_own_entry_and_rows_carry_no_machine(monkeypatch):
    monkeypatch.delenv("TALK_PEER_URL", raising=False)

    async def go():
        async with running_server() as (client, *_):
            return (await (await client.get("/api/machines")).json(), await (await client.get("/api/notes")).json())

    machines, notes = run(go())
    assert machines == {"machines": [{"name": "main", "here": True, "up": True, "personas": [], "accounts": []}]}
    assert all("machine" not in n for n in notes["notes"])


def test_start_with_the_peers_machine_goes_to_the_peer_and_its_answer_comes_back_as_it_is(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            resp = await client.post("/api/start", json={"language": "en", "machine": "Mac"},
                                     headers={**PAGE, "X-Forwarded-Proto": "https"})
            return resp, await resp.json(), peer, dict(server.calls)

    resp, body, peer, calls = run(go())
    assert body["call"] == "peercall1" and calls == {}   # made on the peer, none here
    method, path, headers, sent = next(s for s in peer.seen if s[1] == "/api/start")
    assert json.loads(sent) == {"language": "en", "machine": "Mac"} and headers["X-Talk-Page"] == "1"
    assert "X-Forwarded-Proto" not in headers
    assert resp.cookies["talk_last"].value == "peercall1"
    assert "talk_home" not in resp.cookies   # the peer's list key never replaces this server's own


def test_start_for_the_peers_machine_carries_the_account_picked_and_the_peers_accounts_are_asked_not_read_here(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            resp = await client.post("/api/start", json={"machine": "Mac", "account": "sandy"}, headers=PAGE)
            await resp.json()
            own = await (await client.get("/api/accounts")).json()
            return peer, own

    peer, own = run(go())
    sent = json.loads(next(s for s in peer.seen if s[1] == "/api/start")[3])
    assert sent == {"machine": "Mac", "account": "sandy"}   # the peer decides: it holds the folders
    assert own == {"accounts": []}                          # /api/accounts answers for this machine only, never forwarded
    assert not any(s[1] == "/api/accounts" for s in peer.seen)


def test_start_for_a_machine_nobody_has_is_refused_and_this_machines_name_starts_here(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            bad = await client.post("/api/start", json={"machine": "Toaster"}, headers=PAGE)
            own = await client.post("/api/start", json={"machine": "main"}, headers=PAGE)
            return bad.status, own.status, (await own.json())["call"] in server.calls

    assert run(go()) == (400, 200, True)


def test_start_on_a_sleeping_peer_is_a_503_naming_it(monkeypatch):
    async def go():
        async with gateway(monkeypatch, up=False) as (client, *_):
            resp = await client.post("/api/start", json={"machine": "Mac"}, headers=PAGE)
            return resp.status, await resp.json()

    assert run(go()) == (503, {"error": "Mac is asleep"})


def test_notes_and_calls_are_merged_and_every_row_says_its_machine(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            made = await (await client.post("/api/start", json={}, headers=PAGE)).json()
            notes = await (await client.get("/api/notes")).json()
            calls = await (await client.get("/api/calls", headers={"X-Talk-Token": made["token"]})).json()
            return made, notes, calls, peer

    made, notes, calls, peer = run(go())
    by_id = {n["id"]: n for n in notes["notes"]}
    assert by_id["pn1"]["machine"] == "Mac" and by_id["pn1"]["reachable"] is True
    assert by_id[made["call"]]["machine"] == "main"
    assert [n["updated"] for n in notes["notes"]] == sorted((n["updated"] for n in notes["notes"]), reverse=True)
    assert {c["id"]: c["machine"] for c in calls["calls"]} == {made["call"]: "main", "peercall1": "Mac"}


def test_notes_of_a_peer_that_sleeps_still_list_from_the_kept_copy_and_its_calls_are_absent(monkeypatch):
    # a second app on the same data folder starts with only the file: the copy survives a restart too
    async def after(down_url):
        monkeypatch.setenv("TALK_PEER_URL", down_url)
        async with running_server() as (client, server, fake):
            made = await (await client.post("/api/start", json={}, headers=PAGE)).json()
            notes = await (await client.get("/api/notes")).json()
            calls = await (await client.get("/api/calls", headers={"X-Talk-Token": made["token"]})).json()
            return notes, calls

    async def whole():
        peer = FakePeer()
        peer_server = TestServer(peer.app())
        await peer_server.start_server()
        url = str(peer_server.make_url("")).rstrip("/")
        monkeypatch.setenv("TALK_PEER_URL", url)
        monkeypatch.setenv("TALK_PEER_NAME", "Mac")
        async with running_server() as (client, server, fake):
            await (await client.get("/api/notes")).json()   # caches the peer's notes
        await peer_server.close()
        return await after(url)

    notes, calls = run(whole())
    pn = next(n for n in notes["notes"] if n["id"] == "pn1")
    assert pn["reachable"] is False and pn["machine"] == "Mac" and pn["title"] == "From the Mac"
    assert "peercall1" not in {c["id"] for c in calls["calls"]}


def test_a_page_of_a_peer_call_is_forwarded_and_a_sleeping_peer_gives_the_small_page(monkeypatch):
    async def go(up):
        async with gateway(monkeypatch, up) as (client, server, peer, _):
            resp = await client.get("/c/peercall1", headers={"X-Forwarded-For": "203.0.113.9", "X-Tailnet-Login": "me@x"})
            return resp.status, await resp.text(), peer.seen

    status, text, seen = run(go(True))
    assert status == 200 and "the Mac's page" in text
    headers = next(s[2] for s in seen if s[1] == "/c/peercall1")
    assert not any(k.lower() in ("x-forwarded-for", "forwarded") or k.lower().startswith("x-tailnet-") for k in headers)
    status, text, _ = run(go(False))
    assert status == 503 and "The Mac is asleep" in text


def test_a_note_of_the_peer_reads_and_opens_through_main(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, *_):
            api = await client.get("/api/notes/pn1")
            page = await client.get("/n/pn1")
            return api.status, page.status

    assert run(go()) == (200, 200)


def test_the_peers_audio_is_streamed_through_chunk_by_chunk(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            resp = await client.get("/c/peercall1/audio/0001.mp3")
            first = await asyncio.wait_for(resp.content.readany(), 3)   # arrives while the peer still holds the rest
            peer.release.set()
            rest = await asyncio.wait_for(resp.content.read(), 3)
            return first, rest

    assert run(go()) == (b"first-", b"second")


def test_a_token_this_server_never_issued_goes_to_the_peer_and_its_own_stays_local(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            made = await (await client.post("/api/start", json={}, headers=PAGE)).json()
            theirs = await client.get("/api/state", headers={"X-Talk-Token": "peertok"})
            body = await theirs.json()
            upload = await client.post("/api/listen", data=b"wav-bytes", headers={"X-Talk-Token": "peertok"})
            own = await client.get("/api/state", headers={"X-Talk-Token": made["token"]})
            return body, upload.status, own.status, peer.seen

    body, upload, own, seen = run(go())
    assert body["token"] == "peertok" and upload == 200 and own == 200
    assert next(s[3] for s in seen if s[0] == "POST" and s[1].startswith("/api/listen")) == b"wav-bytes"
    assert sum(1 for s in seen if s[1].startswith("/api/state")) == 1   # only the unknown token left


def test_the_press_of_the_account_card_on_a_note_of_the_peer_reaches_the_peer_with_its_body_and_main_keeps_its_own(monkeypatch):
    async def go():
        async with gateway(monkeypatch) as (client, server, peer, _):
            made = await (await client.post("/api/start", json={}, headers=PAGE)).json()
            theirs = await client.post("/api/account", json={"account": "petros"}, headers={"X-Talk-Token": "peertok"})
            own = await client.post("/api/account", json={"account": "petros"}, headers={"X-Talk-Token": made["token"]})
            return theirs.status, own.status, await own.json(), peer.seen

    theirs, own, own_body, seen = run(go())
    sent = [x for x in seen if x[0] == "POST" and x[1] == "/api/account"]
    assert theirs == 200 and len(sent) == 1                               # only the peer's note went to the peer
    assert json.loads(sent[0][3]) == {"account": "petros"} and sent[0][2]["X-Talk-Token"] == "peertok"
    assert own in (400, 409) and "error" in own_body                      # main answered its own note itself (no such account here)
