"""The one `icons` webcompanion session on home: items and the stream (design 8).

All traffic is items: `req-<id>` (the CLI and the worker write it), `ans-<id>` and `selection` (the page
writes them). Nothing calls `api.submit`. A waiting CLI and the worker hold `GET /s/<sid>/stream` and react
to `item-changed`; a dropped stream is opened again with back-off (1, 2, 4 ... 30 s) and the items listed
again, so nothing is assumed missed. There is no poller.

`BACKEND` is swapped for an in-memory one in the tests (the suite starts no daemon).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

from .common import HOME_FAIL, KIND, PROTO, SLUG, IconsError, config, expand, library_root

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from skills._shared import webcompanion_client as wc  # noqa: E402

BACKOFF = (1, 2, 4, 8, 16, 30)


class DaemonBackend:
    """The real daemon on 127.0.0.1, through the shared client."""

    def __init__(self):
        self._sid = None

    def session(self, cwd=None):
        """The live `icons` session, reopened or made, with the library mounted as `lib`."""
        if self._sid:
            return self._sid
        cwd = cwd or library_root()
        try:
            rows = [r for r in wc.all_sessions(KIND) if r.get("slug") == SLUG]
            row = next((r for r in rows if r.get("state", "live") == "live"), rows[0] if rows else None)
            if row is not None and row.get("state", "live") != "live":
                # Until the daemon lists `icons` as a persistent kind an idle session finishes (design 3.4).
                wc.request("POST", "/s/%s/api/unfinish" % row["sid"])
            if row is None:
                row = wc.request("POST", "/api/sessions", {"kind": KIND, "cwd": cwd, "slug": SLUG, "title": "Icons"})
            self._sid = row["sid"]
            return self._sid
        except wc.DaemonError as e:
            raise IconsError(HOME_FAIL, "the webcompanion daemon did not answer: %s" % str(e).splitlines()[0])

    def mount(self, root):
        try:
            return wc.register_mount(self.session(), "lib", root, kind=KIND)
        except wc.DaemonError as e:
            raise IconsError(HOME_FAIL, "cannot mount the library: %s" % str(e).splitlines()[0])

    def assets(self, static_root, entry):
        wc.register_assets(self.session(), static_root, entry, kind=KIND)

    def items(self):
        try:
            got = wc.get_items(self.session(), kind=KIND) or {}
        except wc.DaemonError as e:
            raise IconsError(HOME_FAIL, "the webcompanion daemon did not answer: %s" % str(e).splitlines()[0])
        return {a: v.get("body") for a, v in got.items() if isinstance(v, dict)}

    def get(self, anchor):
        try:
            got = wc.get_item(self.session(), anchor, allow_missing=True)
        except wc.DaemonError as e:
            raise IconsError(HOME_FAIL, "the webcompanion daemon did not answer: %s" % str(e).splitlines()[0])
        return got.get("body") if got else None

    def put(self, anchor, body):
        try:
            wc.put_item(self.session(), anchor, body)
        except wc.DaemonError as e:
            raise IconsError(HOME_FAIL, "the webcompanion daemon did not take %s: %s" % (anchor, str(e).splitlines()[0]))

    def delete(self, anchor):
        try:
            wc.delete_item(self.session(), anchor, kind=KIND)
        except wc.DaemonError:
            pass

    def events(self, timeout):
        """`(name, data)` frames of the session's stream until `timeout` seconds pass; raises OSError on a drop."""
        cfg = wc.load_config()
        url = "http://127.0.0.1:%d/s/%s/stream" % (int(cfg["port"]), self.session())
        headers = {"X-WebCompanion-Contract": str(wc.CONTRACT), "Accept": "text/event-stream"}
        if cfg.get("token"):
            headers["X-WebCompanion-Token"] = cfg["token"]
        deadline = time.time() + timeout
        req = urllib.request.Request(url, headers=headers)
        # The daemon beats every 30 s, so a read never blocks much past that.
        with urllib.request.urlopen(req, timeout=45) as r:
            name, data = None, []
            while time.time() < deadline:
                line = r.readline()
                if not line:
                    raise OSError("stream closed")
                line = line.decode("utf-8", "replace").rstrip("\n")
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line == "" and name:
                    try:
                        payload = json.loads("\n".join(data)) if data else {}
                    except ValueError:
                        payload = {}
                    yield name, payload
                    name, data = None, []

    def link(self):
        cfg = config()
        if cfg.get("link"):
            return cfg["link"].rstrip("/") + "/"
        from skills._shared import devdomains
        base = devdomains.webcompanion_url(expand("~/projects/env/bin/@devdomains"))
        if not base:
            try:
                base = "http://127.0.0.1:%d" % int(wc.load_config()["port"])
            except wc.DaemonError:
                base = "http://127.0.0.1:3080"
        return "%s/s/%s/" % (base.rstrip("/"), SLUG)


BACKEND = DaemonBackend()


def backend():
    return BACKEND


def watch(want, timeout, on_reconnect=None, sleep=time.sleep):
    """Hold the stream until `want()` returns a value, or `timeout` seconds pass (returns None).

    `want` is called first, on every `item-changed`, and after every reconnect (the re-list). A dropped
    stream reconnects with back-off; nothing is assumed missed."""
    b = backend()
    deadline = time.time() + timeout
    got = want()
    if got is not None:
        return got
    attempt = 0
    while time.time() < deadline:
        try:
            for name, _ in b.events(max(0.0, deadline - time.time())):
                attempt = 0
                if name in ("item-changed", "connected"):
                    got = want()
                    if got is not None:
                        return got
                if time.time() >= deadline:
                    return None
            return want()
        except (OSError, wc.DaemonError, IconsError):
            pause = BACKOFF[min(attempt, len(BACKOFF) - 1)]
            attempt += 1
            if time.time() + pause >= deadline:
                return want()
            sleep(pause)
            if on_reconnect:
                on_reconnect()
            got = want()
            if got is not None:
                return got
    return want()


def newer_proto(item):
    """True when a request item comes from a newer program than this one (design 8)."""
    try:
        return int((item or {}).get("proto", PROTO)) > PROTO
    except (TypeError, ValueError):
        return False
