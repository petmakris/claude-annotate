"""The gateway: this server also shows and serves the notes of one other Talk server, its peer.

Everything is off unless TALK_PEER_URL is set (an address on this machine, e.g. http://127.0.0.1:8767, that a separate
link keeps pointing at the peer while it is awake). TALK_PEER_NAME is the peer's name on the page (default "Peer").

The peer trusts a request that comes straight from its own machine, so only a request this server's own gate admitted is
ever sent on, and what proves who asked (forwarding and identity headers) is dropped on the way."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import aiohttp
from aiohttp import web

UP_TTL_S = 4.0            # how long "the peer answered" is believed, so a page poll never hammers it
PROBE_TIMEOUT_S = 1.5     # the quick request that says whether the peer is awake
LIST_TIMEOUT_S = 4.0      # a list of the peer's notes or calls
READ_TIMEOUT_S = 130.0    # a forwarded request may wait this long for the peer to say something (a doorbell waits up to 60 s)
CONNECT_TIMEOUT_S = 3.0
GATEWAY_HEADER = "X-Talk-Gateway"   # a list request the peer answers to this machine's own gateway (see may_list in talk.py)
HOME_COOKIE = "talk_home"

# Never sent on: the connection's own headers, and what says who asked or through what.
DROP_REQUEST = {"host", "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
                "trailers", "transfer-encoding", "upgrade", "content-length", "forwarded", "x-real-ip", "x-forwarded-for",
                "x-forwarded-host", "x-forwarded-proto", "x-forwarded-port", "x-forwarded-server", "via", GATEWAY_HEADER.lower()}
DROP_RESPONSE = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
                 "transfer-encoding", "upgrade", "date", "server"}

# Routes whose answer main gives itself, whatever the token or id says.
LOCAL_API = ("/api/start", "/api/calls", "/api/machines", "/api/personas", "/api/accounts", "/api/health", "/api/quit", "/api/notes")

ASLEEP_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Talk</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#F5F6F8;color:#1B2230;
font:15px/1.6 Inter,system-ui,-apple-system,sans-serif;padding:0 16px}main{max-width:420px}h1{font-size:18px;margin:0 0 6px}
p{margin:0;color:#667085}a{color:#2563EB}</style></head><body><main><h1>The __NAME__ is asleep</h1>
<p>This session is on the __NAME__, which cannot be reached now. Try again when it is awake. <a href="/sessions">Sessions</a></p></main></body></html>"""


def clean(name: str) -> str:
    return "".join(ch for ch in name if ch not in '<>&"\'')[:24]


def from_env(cache_path: Path, environ=None) -> "Peer | None":
    env = os.environ if environ is None else environ
    url = (env.get("TALK_PEER_URL") or "").strip().rstrip("/")
    if not url:
        return None
    return Peer(url, clean((env.get("TALK_PEER_NAME") or "").strip()) or "Peer", cache_path)


class Peer:
    def __init__(self, url: str, name: str, cache_path: Path):
        self.url, self.name, self.cache_path = url, name, cache_path
        self.session: aiohttp.ClientSession | None = None
        self.up_at = 0.0
        self.up_was = False
        self.notes: list[dict] = self.load_notes()

    # -- the one session of the app's life ---------------------------------------------------------------------------
    def client(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            # Bytes pass through as the peer sent them (its Content-Encoding and Content-Length stay true).
            self.session = aiohttp.ClientSession(auto_decompress=False, timeout=aiohttp.ClientTimeout(
                total=None, connect=CONNECT_TIMEOUT_S, sock_read=READ_TIMEOUT_S))
        return self.session

    async def close(self) -> None:
        if self.session is not None and not self.session.closed:
            await self.session.close()

    # -- is the peer awake -------------------------------------------------------------------------------------------
    async def up(self) -> bool:
        now = time.monotonic()
        if now - self.up_at < UP_TTL_S:
            return self.up_was
        try:
            async with self.client().get(self.url + "/api/health", timeout=aiohttp.ClientTimeout(total=PROBE_TIMEOUT_S)) as r:
                self.up_was = True   # any answer says it is awake: /api/health itself asks for a token
                await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            self.up_was = False
        self.up_at = time.monotonic()
        return self.up_was

    def seen_down(self) -> None:
        self.up_was, self.up_at = False, time.monotonic()

    # -- the peer's lists --------------------------------------------------------------------------------------------
    async def get_json(self, path: str):
        """The peer's JSON answer to a list request made by this gateway, or None when it did not answer."""
        if not await self.up():
            return None
        try:
            async with self.client().get(self.url + path, headers={GATEWAY_HEADER: "1"},
                                         timeout=aiohttp.ClientTimeout(total=LIST_TIMEOUT_S)) as r:
                if r.status != 200:
                    return None
                return json.loads((await r.read()).decode("utf-8"))
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            self.seen_down()
            return None

    def load_notes(self) -> list[dict]:
        try:
            data = json.loads(self.cache_path.read_text())
            return [n for n in data.get("notes", []) if isinstance(n, dict)]
        except (OSError, ValueError, AttributeError):
            return []

    def keep_notes(self, notes: list[dict]) -> None:
        self.notes = notes
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"notes": notes}))
            tmp.replace(self.cache_path)
        except OSError:
            pass

    async def note_rows(self) -> list[dict]:
        """The peer's notes, each tagged with its machine; the last good copy, with `reachable: false`, while it is down."""
        data = await self.get_json("/api/notes")
        if isinstance(data, dict) and isinstance(data.get("notes"), list):
            self.keep_notes([n for n in data["notes"] if isinstance(n, dict)])
            reachable = True
        else:
            reachable = False
        return [{**n, "machine": self.name, "reachable": reachable} for n in self.notes]

    async def personas(self) -> list[dict]:
        """The personas the peer offers, as its own page would list them; none while it is down or on older code."""
        data = await self.get_json("/api/personas")
        rows = data.get("personas") if isinstance(data, dict) else None
        return [p for p in rows or [] if isinstance(p, dict) and p.get("id")]

    async def accounts(self) -> list[dict]:
        """The Claude accounts the peer offers a new note, as its own page would list them (never a folder); none while it is
        down or on older code."""
        data = await self.get_json("/api/accounts")
        rows = data.get("accounts") if isinstance(data, dict) else None
        return [a for a in rows or [] if isinstance(a, dict) and a.get("name")]

    async def call_rows(self) -> list[dict]:
        data = await self.get_json("/api/calls")
        rows = data.get("calls") if isinstance(data, dict) else None
        return [{**c, "machine": self.name} for c in rows or [] if isinstance(c, dict)]

    # -- forwarding --------------------------------------------------------------------------------------------------
    def asleep(self, request: web.Request) -> web.Response:
        parts = request.path.strip("/").split("/")
        if parts[0] in ("c", "n") and len(parts) == 2:
            return web.Response(text=ASLEEP_PAGE.replace("__NAME__", self.name), status=503, content_type="text/html",
                                headers={"Cache-Control": "no-store"})
        return web.json_response({"error": f"{self.name} is asleep"}, status=503)

    async def forward(self, request: web.Request, body: bytes | None = None) -> web.StreamResponse:
        """Send `request` to the peer as if made on the peer's own machine, and stream its answer back as it comes."""
        if not await self.up():
            return self.asleep(request)
        headers = {k: v for k, v in request.headers.items() if k.lower() not in DROP_REQUEST
                   and not k.lower().startswith("x-tailnet-")}
        if body is None and request.can_read_body:
            body = await request.read()
        try:
            upstream = await self.client().request(request.method, self.url + request.raw_path, headers=headers, data=body,
                                                   allow_redirects=False)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            self.seen_down()
            return self.asleep(request)
        try:
            out = web.StreamResponse(status=upstream.status, reason=upstream.reason)
            for key, value in upstream.headers.items():
                if key.lower() in DROP_RESPONSE:
                    continue
                if key.lower() == "set-cookie" and value.split("=", 1)[0].strip() == HOME_COOKIE:
                    continue   # the peer's list key means nothing here and would replace this server's own
                out.headers.add(key, value)
            await out.prepare(request)
            async for chunk in upstream.content.iter_any():
                await out.write(chunk)
            await out.write_eof()
            return out
        finally:
            upstream.release()
