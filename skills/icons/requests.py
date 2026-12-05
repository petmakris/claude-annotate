"""Requests: the `req-<id>` items a CLI or the worker writes and the `ans-<id>` items the page writes (design 8).

States: awaiting-approval, queued, working, ready, picked, kept, failed, withdrawn, expired. An
`awaiting-approval` item says what it waits for in `needs`: `approval` (a person presses Draw) or `confirm` (the
budget wants a yes at the 70% line). A failed item may carry a `code` (`budget_off`, `budget_blocked`, ...) and the
`budget` decision, so the page never parses text. The page and the worker never write the same item, so no update
is lost. `waiting` is true while a CLI holds the
stream for the request.
"""
from __future__ import annotations

import json
import os
import secrets

from . import daemon
from .common import NO_LIBRARY, NOTHING, PROTO, REQUEST_RE, USAGE, IconsError, now, parse_stamp, stamp, state_dir

STATES = ("awaiting-approval", "queued", "working", "ready", "picked", "kept", "failed", "withdrawn", "expired")
TERMINAL = ("picked", "kept", "failed", "expired", "withdrawn")
EXPIRE_DAYS = 7
DELETE_DAYS = 30


def new_id(taken=()):
    while True:
        rid = "r-" + secrets.token_hex(2)
        if rid not in taken:
            return rid


def req_anchor(rid):
    return "req-" + rid


def ans_anchor(rid):
    return "ans-" + rid


def check_id(rid):
    if not REQUEST_RE.match(rid or ""):
        raise IconsError(USAGE, "%r is not a request id (like r-81c0)" % rid)
    return rid


def all_requests():
    """{id: req item} of every request in the session."""
    items = daemon.backend().items()
    return {k[4:]: v for k, v in items.items() if k.startswith("req-") and isinstance(v, dict)}


def get(rid):
    item = daemon.backend().get(req_anchor(check_id(rid)))
    if item is None:
        raise IconsError(NOTHING, "no request %s" % rid)
    if daemon.newer_proto(item):
        raise IconsError(NO_LIBRARY, "request %s comes from a newer program (proto %s). Update the plugin."
                         % (rid, item.get("proto")))
    return item


def answer(rid):
    return daemon.backend().get(ans_anchor(rid))


def put(item):
    item["proto"] = PROTO
    daemon.backend().put(req_anchor(item["id"]), item)
    return item


def create(kind, **fields):
    taken = set(all_requests())
    item = {"id": new_id(taken), "proto": PROTO, "kind": kind, "state": fields.pop("state", "queued"),
            "approved": fields.pop("approved", None), "waiting": False, "created": stamp(), "error": None}
    item.update(fields)
    return put(item)


def update(rid, **fields):
    item = get(rid)
    item.update(fields)
    return put(item)


def link(rid=None, draft=False):
    base = daemon.backend().link()
    if not rid:
        return base
    return "%s#%s=%s" % (base, "d" if draft else "r", rid)


def age_days(item, t=None):
    created = parse_stamp(item.get("created", ""))
    if not created:
        return 0
    return ((t or now()) - created).total_seconds() / 86400


def latest(rid=None):
    """A request's state with its answer, or with no id the last selection made with no request open.

    The selection never carries a request's pick, so one session cannot read what was chosen for another."""
    if rid:
        item = get(rid)
        ans = answer(rid) or {}
        out = {"request": rid, "state": item.get("state"), "kind": item.get("kind")}
        if item.get("kind") == "pick":
            picks = item.get("picks") or (ans.get("picks") if ans.get("action") == "pick" else None)
            if picks:
                out["state"] = "picked"
                out["picks"] = picks
        for key in ("kept", "candidates", "error", "suggest", "asks", "text", "style"):
            if item.get(key) not in (None, [], {}):
                out[key] = item[key]
        return out
    sel = daemon.backend().get("selection")
    if not sel or not sel.get("ref") or sel.get("request"):
        raise IconsError(NOTHING, "no selection")
    return {"selection": sel["ref"], "at": sel.get("at")}


def archive(item):
    """Append a finished request to `requests.jsonl` before it is deleted from the session (design 8)."""
    with open(os.path.join(state_dir(), "requests.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
