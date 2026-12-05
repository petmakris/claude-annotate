"""What the budget tests share: a pinned clock, a fake ntfy server, a ledger of made-up money and a worker that
draws on a fake Gemini."""
from __future__ import annotations

import datetime
import http.server
import json
import os
import threading

from skills.icons import budget, common, drawing, requests as rq

UTC = datetime.timezone.utc


def at(text):
    """A UTC datetime from `2026-12-17T13:05:00Z`."""
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def pin_now(monkeypatch, text):
    """Make `common.now()` (so every stamp and every decision) the given UTC instant; returns a mover."""
    clock = {"t": at(text)}
    monkeypatch.setattr(common, "now", lambda: clock["t"])

    def move(to):
        clock["t"] = at(to) if isinstance(to, str) else to
    return move


def put_rows(env, rows):
    """Write ledger rows as they are (no checks, no watermark): data a past run could have left."""
    with open(os.path.join(env["state"], "spend.jsonl"), "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def reserve_row(rid, ts, images, source="page", est=None, **extra):
    row = {"ts": ts, "kind": "reserve", "request": rid, "from": source, "style": "clay", "n": images, "images": images,
           "retries": 0, "text_calls": 0, "usage": None, "est_usd": round(images * 0.069, 6) if est is None else est,
           "blocked": 0, "backend": "gemini", "model": "gemini-3.1-flash-image", "size": "1K"}
    row.update(extra)
    return row


class FakeNtfy:
    """An ntfy server on a free local port: keeps every POST; `fail` makes it answer 500."""

    def __init__(self):
        self.posts = []
        self.fail = False
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
                if outer.fail:
                    self.send_response(500)
                    self.end_headers()
                    return
                outer.posts.append({"path": self.path, "body": body, "title": self.headers.get("Title"),
                                    "priority": self.headers.get("Priority"), "click": self.headers.get("Click")})
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def texts(self):
        return [p["body"] for p in self.posts]


def sample_ledger(env, monkeypatch):
    """The ledger behind design section 10's sample screen, Thursday 17 December 2026, 14:05 in Zurich.

    Made to give the sample's numbers exactly: 208 images in December (page 96, mealy-admin 64, billpod-admin 40,
    session 8) by the daily series 9, 12, 0, 18, ... 14; today 14 (page 8, mealy-admin 4, billpod-admin 2, the last
    two minutes ago), yesterday 12; month dollars $14.64 (images at $0.069 plus $0.288 of retries and naming); 31
    kept; 201 images measured at $0.067; and a November reconciliation. The measured rows carry an earlier day so
    the day's dollars stay at the reserved price, as the sample shows."""
    move = pin_now(monkeypatch, "2026-12-17T13:05:00Z")
    series = [9, 12, 0, 18, 22, 6, 14, 11, 0, 13, 19, 10, 8, 15, 25, 12, 14]
    tokens = ["page"] * 82 + ["mealy-admin"] * 54 + ["billpod-admin"] * 38 + ["session"] * 8
    plan = {}
    pos = 0
    for day in range(1, 16):
        plan[day] = tokens[pos:pos + series[day - 1]]
        pos += series[day - 1]
    assert pos == 182
    plan[16] = ["page"] * 6 + ["mealy-admin"] * 6
    plan[17] = ["page"] * 8 + ["mealy-admin"] * 4 + ["billpod-admin"] * 2
    rows, rid = [], 0
    for day, toks in sorted(plan.items()):
        for source in dict.fromkeys(toks):
            k = 0
            count = toks.count(source)
            while count:
                n = min(4, count)
                count -= n
                rid += 1
                if day == 17:
                    hh, mm = {"page": (8, 0), "mealy-admin": (9, 0), "billpod-admin": (12, 58)}[source]
                    ts = "2026-12-17T%02d:%02d:%02dZ" % (hh, mm + k, 0)
                else:
                    ts = "2026-12-%02dT10:%02d:00Z" % (day, k)
                k += 1
                rows.append(reserve_row("r-%04x" % rid, ts, n, source, day="2026-12-%02d" % day, month="2026-12"))
    assert sum(r["images"] for r in rows) == 208
    # Measured: every request but a few early ones that add up to 7 images (208 - 7 = 201).
    skipped, gone = [], 0
    for r in rows:
        if gone < 7 and gone + r["images"] <= 7:
            skipped.append(r)
            gone += r["images"]
    assert gone == 7, gone
    measured = [r for r in rows if r not in skipped]
    assert sum(r["images"] for r in measured) == 201
    for r in measured:
        rows.append({"ts": r["ts"], "kind": "settle", "request": r["request"], "from": r["from"], "style": "clay",
                     "images": 0, "retries": 0, "text_calls": 0, "usage": [], "est_usd": 0, "blocked": 0,
                     "backend": "gemini", "day": "2026-12-10", "month": "2026-12", "adj_usd": round(-0.002 * r["images"], 6),
                     "measured": True, "thoughts": 0, "tries": []})
    odd = skipped[0]
    rows.append({"ts": odd["ts"], "kind": "settle", "request": odd["request"], "from": odd["from"], "style": "clay",
                 "images": 0, "retries": 2, "text_calls": 0, "usage": [], "est_usd": 0, "blocked": 0,
                 "backend": "gemini", "day": "2026-12-10", "month": "2026-12", "adj_usd": 0.58, "measured": False,
                 "thoughts": 0, "tries": []})
    rows.append({"ts": "2026-12-10T10:30:00Z", "kind": "text", "request": odd["request"], "from": "page", "style": "clay",
                 "images": 0, "retries": 0, "text_calls": 1, "usage": None, "est_usd": 0, "blocked": 0,
                 "backend": "gemini", "day": "2026-12-10", "month": "2026-12", "usd": 0.11, "measured": False,
                 "model": "gemini-3.1-flash-lite"})
    # November: a month that was reconciled with Google.
    rows.append(reserve_row("r-0aaa", "2026-11-20T10:00:00Z", 4, est=13.90, day="2026-11-20", month="2026-11"))
    rows.sort(key=lambda r: r["ts"])
    put_rows(env, rows)
    events = []
    for source, n in (("page", 18), ("mealy-admin", 8), ("billpod-admin", 5)):
        for i in range(n):
            events.append({"ts": "2026-12-%02dT15:00:00Z" % (1 + i % 16), "kind": "keep", "request": "r-%04x" % i,
                           "from": source, "icon": "clay/x%d" % i, "cohort": "2026-12"})
    for source, n in (("page", 1), ("mealy-admin", 3), ("session", 2)):
        for i in range(n):
            events.append({"ts": "2026-12-%02dT16:00:00Z" % (1 + i), "kind": "refuse", "request": "r-0bbb", "from": source,
                           "n": 4, "code": "budget_blocked", "reasons": ["day.images"]})
    with open(os.path.join(env["state"], "budget-events.jsonl"), "w") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")
    with open(os.path.join(env["state"], "budget-reconcile.jsonl"), "w") as f:
        f.write(json.dumps({"ts": "2026-12-03T07:00:00Z", "month": "2026-11", "currency": "CHF", "amount": 12.6,
                            "rate": 1.148, "actual_usd": 14.46, "ledger_usd": 13.9, "drift_pct": 4}) + "\n")
    return move
