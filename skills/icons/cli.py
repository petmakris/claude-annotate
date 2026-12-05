"""`icons`: find, choose, draw and hand out pictures from the shared icon library (design 5).

USE (local, no network, no daemon): find, get, export, embed, catalog, show, uses, check.
CHOOSE AND DRAW (home verbs; forwarded over ssh from a machine that is not home; refused on a work
account): pick, latest, draw, approve, keep, add, retire, restore, status, spend.
RUN: up, open, doctor, ping, sync, worker, gallery. UPKEEP: build, release, licences, export-golden,
import-lomem, import-env. `apply` swaps in the answers a headless run recorded.

Exit codes (design 5.2): 0 ok, 2 usage, 3 nothing found or no confident hit, 4 no library or a newer
schema or proto, 5 home not reachable, worker down, no key, draw running or refused account, 6 a request is
filed and its answer is pending, 7 page over --budget, 8 the budget refuses the draw (paused, blocked,
unreadable, unpriced, the same drawing running), 9 the draw needs a yes (nothing filed, nothing spent), 10 a raise,
resume or extension needs a person.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time

from . import common
from .common import (BUDGET_REFUSED, HOME_FAIL, NEEDS_PERSON, NEEDS_YES, NO_LIBRARY, NOTHING, OK, PENDING, PROTO, SCHEMA,
                     USAGE, IconsError, config, expand, headless, is_home, library_root, refused_account)
from .copyout import NeedImaging

HERE = os.path.dirname(os.path.abspath(__file__))
ICONS_PY = os.path.join(HERE, "icons.py")
IMAGING = ["pillow==11.3.0", "numpy==2.0.2"]
IMAGING_PYTHON = "3.12"

HOME_VERBS = {"pick", "latest", "draw", "approve", "keep", "add", "retire", "restore", "status", "spend", "budget",
              "up", "open", "import-lomem", "import-env", "release"}
RESERVED_FROM = ("page", "tty")      # names only the page and a person at a terminal may act as
HOME_ONLY = {"worker"}


class Out:
    def __init__(self, stream, json_mode):
        self.stream = stream
        self.json = json_mode

    def line(self, text=""):
        if not self.json:
            print(text, file=self.stream)

    def data(self, obj):
        if self.json:
            print(json.dumps(obj, ensure_ascii=False), file=self.stream)


def table(rows, head):
    widths = [max(len(str(r[i])) for r in [head] + rows) for i in range(len(head))]
    out = []
    for r in [head] + rows:
        out.append("   ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)).rstrip())
    return out


def lib_here(cfg):
    from .library import Library
    return Library(library_root(cfg))


# --- USE ------------------------------------------------------------------------------------------------

def do_find(a, cfg, out):
    from . import search, upkeep

    asks = search.split_asks(a.asks)
    if not asks:
        raise IconsError(USAGE, "find what? icons find camera wallet")
    try:
        lib = lib_here(cfg)
    except IconsError as e:
        if e.code == NO_LIBRARY and not is_home(cfg):
            raise IconsError(NO_LIBRARY, "no library at %s (exit 4). Run: icons sync --bootstrap" % library_root(cfg))
        raise
    lang = a.lang or "en"

    def run():
        cat = lib.catalog()
        if a.one_style:
            return search.one_style(cat, asks, lang=lang, size=a.size, on=a.on)
        return [search.find_one(cat, ask, style=a.style, set_=a.set, group=a.group, on=a.on, size=a.size, lang=lang,
                                n=a.n) for ask in asks]

    res = run()
    missing = (res["missing"] if a.one_style else [r["ask"] for r in res if not r["hits"]])
    if missing and upkeep.pull_on_miss(lib.root, cfg, is_home(cfg)):
        res = run()
    if a.one_style:
        out.data(res)
        out.line("style %s   covers %s" % (res["style"], ", ".join(res["covers"]) or "nothing"))
        for ask, ref in res["picks"].items():
            out.line("  %s -> %s" % (ask, ref))
        if res["missing"]:
            out.line("missing %s" % ", ".join(res["missing"]))
            for ask, alts in res["other"].items():
                out.line("  %s in another style: %s" % (ask, ", ".join("%s %s" % kv for kv in alts.items())))
        return NOTHING if res["missing"] else OK
    shown = [{k: v for k, v in r.items() if k != "confident"} for r in res]
    out.data(shown)
    if not out.json:
        for r in res:
            if len(res) > 1:
                out.line("%s" % r["ask"])
            if r["hits"]:
                rows = [[h["ref"], h["family"], h["name"], h["group"], h["style"]] for h in r["hits"]]
                for l in table(rows, ["ref", "family", "name", "group", "style"]):
                    out.line(l)
                n = len(r["hits"])
                out.line("%d hit%s   %s   not what you want?  icons pick %s"
                         % (n, "" if n == 1 else "s", "en el es fr it" if lang == "any" else lang, r["ask"]))
            else:
                near = ", ".join("%s (%d)" % (x["ref"], x["score"]) for x in r.get("near", []))
                out.line("no hit for %r%s" % (r["ask"], ("   near: " + near) if near else ""))
                out.line(r["hint"])
            if len(res) > 1:
                out.line()
    return OK if all(r["confident"] for r in res) else NOTHING


def do_get(a, cfg, out):
    from . import copyout

    lib = lib_here(cfg)
    res = copyout.get(lib, a.ref, size=a.size, as_=a.as_, out=a.out, built=a.built, plate=a.plate)
    text = res.pop("text", None)
    out.data(res)
    if not out.json:
        if a.out:
            out.line("%s   %dx%d   %s   %s   sha256 %s..   %s" % (res["file"], a.size, a.size, kb(res["bytes"]), a.ref,
                                                              res["sha256"][:6], res["licence"]))
        else:
            out.line(text)
    return OK


def kb(n):
    return "%.1f KB" % (n / 1024)


def do_export(a, cfg, out):
    from . import copyout

    res = copyout.export(lib_here(cfg), a.refs, a.to, size=a.size, fmt=a.format, name=a.name)
    out.data(res)
    for r in res["files"]:
        out.line("%s   %dx%d   %s   %s   sha256 %s.." % (r["file"], r["size"], r["size"], kb(r["bytes"]), r["ref"], r["sha256"][:6]))
    out.line("%s" % res["licences"])
    out.line("%s   %d entr%s" % (res["lock"], len(res["files"]), "y" if len(res["files"]) == 1 else "ies"))
    return OK


def do_embed(a, cfg, out):
    from . import embed

    code, rep = embed.embed(a.file, lib_here(cfg), budget=a.budget, check_only=a.check)
    out.data(dict(rep, exit=code))
    if a.check:
        out.line("%s   %d icon: left   %s" % (rep["file"], rep["left"], "ok" if code == OK else "(exit 3)"))
        return code
    if rep.get("over_budget"):
        out.line("%s   %d placeholders   +%s   over the %s budget   (exit 7; nothing written)"
                 % (rep["file"], rep["placeholders"], embed.human(rep["added_bytes"]), a.budget))
        return code
    out.line("%s   %d placeholders   %d pictures   +%s   data: URIs   budget %s ok"
             % (rep["file"], rep["placeholders"], rep["pictures"], embed.human(max(0, rep["added_bytes"])), a.budget))
    if rep["pictures"]:
        out.line("licences used: %s   (full text of each family written as an HTML comment at the top)"
                 % ", ".join(rep["licences"]))
    if rep["left"]:
        out.line("%d icon: left (exit 3)" % rep["left"])
    return code


def do_catalog(a, cfg, out):
    from . import search

    lib = lib_here(cfg)
    rows = [e for e in lib.catalog() if not e.get("retired")
            and (not a.style or e.get("style") == a.style)
            and (not a.set or e["ref"].split("/")[0] == a.set)
            and (not a.group or (e.get("group") or "").lower() == a.group.lower())]
    if out.json:
        out.data(rows)
        return OK
    for e in rows:
        if a.compact:
            kws = (e.get("keywords") or {}).get("en", [])[:3]
            print("%s|%s|%s" % (e["ref"], e.get("name", ""), ",".join(kws)), file=out.stream)
        else:
            print(json.dumps(e, ensure_ascii=False), file=out.stream)
    return OK


def do_show(a, cfg, out):
    lib = lib_here(cfg)
    e = lib.entry(a.ref)
    res = dict(e, path=lib.path(e["file128"]))
    out.data(res)
    for k in ("ref", "name", "family", "group", "style", "sizes", "tone", "licence", "redistribute", "sha256", "path"):
        out.line("%-13s %s" % (k, res.get(k)))
    return OK


def do_uses(a, cfg, out):
    lib = lib_here(cfg)
    lib.entry(a.ref)
    found, none = lib.uses(a.ref)
    out.data({"ref": a.ref, "uses": found, "none": none})
    for u in found:
        out.line("%-7s %s   %s  sha256 %s..   (%s)" % (u["app"], u["key"], u["ref"], u["sha256"][:6], u["lock"]))
    for app in none:
        out.line("%-7s (none)" % app)
    if not found and not none:
        out.line("nobody yet (consumers.json lists no app)")
    return OK


def do_check(a, cfg, out):
    from .library import check_folder

    if a.against:
        from .upkeep import check_against
        checked, problems = check_against(lib_here(cfg), a.against)
        out.data({"checked": checked, "problems": problems, "ok": not problems})
        out.line("%d own copies checked against %s" % (checked, a.against))
    elif a.folder:
        problems = check_folder(a.folder)
        out.data({"folder": a.folder, "problems": problems, "ok": not problems})
    else:
        lib = lib_here(cfg)
        problems = lib.check()
        out.data({"library": lib.root, "icons": len(lib.catalog()), "problems": problems, "ok": not problems})
        out.line("%s   %d icons   %s" % (lib.root, len(lib.catalog()), "ok" if not problems else "%d problems" % len(problems)))
    for p in problems:
        out.line("FAIL %s" % p)
    if not problems and (a.against or a.folder):
        out.line("ok")
    return OK if not problems else USAGE


# --- CHOOSE ---------------------------------------------------------------------------------------------

def source_of(a):
    if getattr(a, "from_", None):
        if a.from_ in RESERVED_FROM:
            raise IconsError(USAGE, "--from %s is reserved: it names the page or a person at a terminal, not a caller. "
                             "Use the name of your own tool." % a.from_)
        return a.from_
    if os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return "session"
    return "cli"


def picks_of(rid):
    from . import requests as rq

    item = rq.get(rid)
    if item.get("state") == "picked" and item.get("picks"):
        return item["picks"]
    ans = rq.answer(rid) or {}
    if ans.get("action") == "pick" and ans.get("picks"):
        return ans["picks"]
    if item.get("state") in ("withdrawn", "expired"):
        return {}
    return None


def print_picks(out, picks, item, took=None):
    words = "   ".join("%s -> %s" % kv for kv in picks.items())
    out.line("picked   %s%s" % (words, ("   (%s)" % took) if took else ""))


def do_pick(a, cfg, out):
    from . import daemon, requests as rq, search

    if a.resume:
        rid = rq.check_id(a.resume)
        item = rq.get(rid)
        picks = picks_of(rid)
        if picks is not None:
            out.data({"request": rid, "state": "picked" if picks else item.get("state"), "picks": picks})
            out.line("request  %s   %s" % (rid, "picked" if picks else item.get("state")))
            if picks:
                print_picks(out, picks, item)
            return OK if picks else NOTHING
    else:
        asks = search.split_asks(a.asks)
        if not asks:
            raise IconsError(USAGE, "pick what? icons pick \"bank, wallet, tooth\"")
        item = rq.create("pick", state="open", asks=asks, want=a.want or len(asks), text=", ".join(asks),
                         **{"for": a.for_ or "", "from": source_of(a)})
        rid = item["id"]
    link = rq.link(rid)
    if headless() or a.no_wait:
        lib = lib_here(cfg)
        nearest = {}
        for ask in item.get("asks") or []:
            ref, near = search.nearest(lib.catalog(), ask)
            nearest[ask] = {"ref": ref, "near": near}
        rows = record_pending(rid, nearest)
        out.data({"request": rid, "state": "open", "link": link, "waiting": False, "nearest": nearest,
                  "pending": rows})
        out.line("request  %s   open   (filed; not waiting: this run is headless)" % rid)
        out.line("link     %s" % link)
        out.line("nearest  " + "   ".join("%s -> %s%s" % (k, v["ref"], " (near)" if v["near"] else "")
                                         for k, v in nearest.items()))
        out.line("recorded icons-pending.json   %d entr%s     (exit 6)" % (len(rows), "y" if len(rows) == 1 else "ies"))
        return PENDING
    out.line("request  %s   open" % rid)
    out.line("link     %s" % link)
    out.line("waiting for a pick on the page ...")
    sys.stdout.flush()
    t0 = time.time()
    rq.update(rid, waiting=True)
    try:
        picks = daemon.watch(lambda: picks_of(rid), a.wait)
    finally:
        try:
            cur = rq.get(rid)
            cur["waiting"] = False
            if picks_of(rid):
                cur["state"] = "picked"
                cur["picks"] = picks_of(rid)
            rq.put(cur)
        except IconsError:
            pass
    if picks:
        took = "%dm%02ds" % divmod(int(time.time() - t0), 60)
        out.data({"request": rid, "state": "picked", "picks": picks})
        print_picks(out, picks, item, took)
        return OK
    out.data({"request": rid, "state": "open", "link": link, "picks": None})
    out.line("still open: icons latest --request %s, or icons pick --resume %s   (exit 6)" % (rid, rid))
    return PENDING


def record_pending(rid, nearest, path="icons-pending.json"):
    data = common.read_json(path, []) or []
    for ask, v in nearest.items():
        if v["ref"]:
            data.append({"place": ask, "ref": v["ref"], "request": rid, "near": v["near"]})
    common.write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    return [d for d in data if d["request"] == rid]


def do_latest(a, cfg, out):
    from . import requests as rq

    res = rq.latest(a.request)
    out.data(res)
    if "selection" in res:
        out.line("selection  %s   (%s)" % (res["selection"], res.get("at", "")))
        return OK
    out.line("request  %s   %s" % (res["request"], res["state"]))
    if res.get("picks"):
        print_picks(out, res["picks"], None)
    if res.get("kept"):
        out.line("kept     %s   commit %s" % (res["kept"].get("ref"), res["kept"].get("commit")))
    if res.get("error"):
        out.line("note     %s" % res["error"])
    return OK if res["state"] in ("picked", "kept", "ready") else (PENDING if res["state"] in
                                                                   ("open", "queued", "working", "awaiting-approval") else OK)


def do_apply(a, cfg, out):
    """Swap in the answers of requests a headless run recorded: each answered place's ref is replaced in its files."""
    data = common.read_json(a.file)
    if not isinstance(data, list):
        raise IconsError(USAGE, "%s is not a pending list" % a.file)
    answered, rewritten, left = 0, set(), []
    for row in data:
        res = latest_anywhere(cfg, row["request"])
        picks = res.get("picks") or {}
        new = picks.get(row["place"])
        if not new:
            left.append(row)
            continue
        answered += 1
        files = row.get("files") or grep_files(row["ref"])
        for f in files:
            try:
                text = open(f, encoding="utf-8").read()
            except (OSError, UnicodeDecodeError):
                continue
            if row["ref"] in text and new != row["ref"]:
                common.write_atomic(f, text.replace(row["ref"], new))
                rewritten.add(f)
        row["applied"] = new
        out.line("applied  %s -> %s" % (row["place"], new))
    common.write_atomic(a.file, json.dumps(left, ensure_ascii=False, indent=1) + "\n")
    out.data({"answered": answered, "of": len(data), "files": sorted(rewritten), "left": left})
    out.line("applied  %d of %d answered   (%d files rewritten)" % (answered, len(data), len(rewritten)))
    return OK if not left else PENDING


def grep_files(ref):
    res = subprocess.run(["git", "grep", "-l", "-F", ref], capture_output=True, text=True)
    return [l for l in res.stdout.splitlines() if l and l != "icons-pending.json"]


def latest_anywhere(cfg, rid):
    """`latest --request` here on home, or over ssh."""
    if is_home(cfg):
        from . import requests as rq
        return rq.latest(rid)
    from . import forward
    res = subprocess.run(forward.line(cfg, "latest", ["--request", rid, "--json"]), capture_output=True, text=True)
    try:
        return json.loads(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {}


# --- DRAW -----------------------------------------------------------------------------------------------

def _draw_request(a, cfg, source, n, backend):
    """The budget's view of a draw asked for here: how many, from whom, which model at which size."""
    model, size = "gemini-3.1-flash-image", "1K"
    try:
        from . import drawing
        style = drawing.style_of(lib_here(cfg), a.style)
        model, size = style.get("model", model), style.get("size", size)
    except IconsError:
        pass
    return {"n": n, "source": source, "model": model, "size": size, "backend": backend}


def _in_flight_twin(subject, style, source):
    """The id of a request for the same drawing (text, style, source) still queued, working or waiting."""
    from . import requests as rq

    for rid, v in sorted(rq.all_requests().items()):
        if v.get("kind") == "draw" and v.get("state") in ("queued", "working", "awaiting-approval") and \
                (v.get("text"), v.get("style"), v.get("from")) == (subject, style, source):
            return rid
    return None


def _strip_yes(text):
    import re
    return re.sub(r" Say yes to .*$", "", text).strip()


def _ask(text):
    """One question at the terminal; the answer is a yes only for y or yes. Holds no lock."""
    sys.stdout.write(text)
    sys.stdout.flush()
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _yes_for_draw(a, cfg, source, block, n, out):
    """Who said yes to this draw: "tty" (a person at a terminal), "yes:<source>" (a tool the config lets say it) or
    None when nothing needs a yes. Returns False when the person said no. Raises exit 9 or 10 when a yes is needed
    and cannot be given: nothing is filed then."""
    est = block["request"]["est_usd"]
    backend = block["backend"]
    where = "fake (test drawings, no cost)" if backend == "fake" else "gemini for about $%.2f" % est
    tty_ok = common.has_tty() and not out.json
    if block["state"] == "confirm":
        base = _strip_yes(block["text"])
        if tty_ok:
            if a.yes or _ask("icons: %s Draw %d on %s? [y/N] " % (base, n, where)):
                return "tty"
            return False
        if a.yes:
            if source in (cfg.get("confirm_from") or []):
                return "yes:%s" % source
            raise IconsError(NEEDS_PERSON, "a yes from %s is not accepted: only a terminal, the page or an app the "
                             "config lists may say yes. Nothing was filed. Nothing was spent." % source,
                             {"code": "budget_needs_person", "budget": block})
        raise IconsError(NEEDS_YES, "Not drawn. %s This needs a yes: add --yes (a terminal or an app that may say yes), "
                         "or press Draw anyway on the page. Nothing was filed. Nothing was spent." % base,
                         {"code": "budget_confirm_required", "budget": block})
    if tty_ok:
        if a.yes or _ask("Draw %d on %s? [y/N] " % (n, where)):
            return "tty"
        return False
    return None


def do_draw(a, cfg, out):
    from . import budget, daemon, drawing, fake, requests as rq, worker

    subject = (a.subject or "").strip()
    if a.request:
        parked = rq.get(a.request)
        if parked.get("state") != "awaiting-approval":
            raise IconsError(USAGE, "%s is %s, not waiting for a yes" % (a.request, parked.get("state")))
        subject, a.style = parked.get("text") or "", parked.get("style") or a.style
        a.n = int(parked.get("n") or a.n)
    if not subject:
        raise IconsError(USAGE, "draw what? icons draw \"pocket watch\" --style glossy")
    source = source_of(a)
    asked = "fake" if (a.backend == "fake" or os.environ.get("ICONS_DRAW", "").strip().lower() == "fake") else None
    backend = asked or fake.backend(cfg)
    bud, _ = budget.try_load()
    n = max(1, min(a.n, 4, bud["per_request_images"] if bud else 4))
    request = _draw_request(a, cfg, source, n, backend)
    twin = None if (a.request or a.key and any(v.get("key") == a.key for v in rq.all_requests().values())) else \
        _in_flight_twin(subject, a.style, source)
    block = budget.preview(request, cfg, duplicate_id=twin)
    est = "$0.00 (test drawings, no cost)" if backend == fake.FAKE else "about $%.2f (estimate)" % block["request"]["est_usd"]
    if backend == fake.FAKE:
        out.line("backend  fake: test drawings from the library, stamped TEST, no cost, no network")
    basics = {"images": n, "estimate": est, "today": block["used"]["day_images"], "cap": block["caps"]["day_images"],
              "backend": backend}
    if block["state"] in ("off", "blocked", "unreadable", "unpriced") or (a.estimate and block["state"] == "confirm"):
        code = BUDGET_REFUSED if block["state"] != "confirm" else NEEDS_YES
        raise IconsError(code, block["text"], dict(basics, code=block["code"], budget=block))
    if a.estimate:
        out.data(dict(basics, budget=block))
        out.line("estimate %d images   %s   today %d of %d" % (n, est, block["used"]["day_images"], block["caps"]["day_images"]))
        if block["state"] == "warn":
            print("icons: warning: %s" % block["text"], file=sys.stderr)
        return OK
    if block["state"] == "warn":
        print("icons: warning: %s" % block["text"], file=sys.stderr)
    yes_by = _yes_for_draw(a, cfg, source, block, n, out)
    if yes_by is False:
        out.line("nothing drawn")
        return OK
    approved = drawing.approval(source, yes_by == "tty", cfg)
    if approved and not worker.alive():
        waiting = [r for r, v in rq.all_requests().items() if v.get("state") == "queued"]
        raise IconsError(HOME_FAIL, "worker is down%s. Nothing was spent." % (", %d requests wait" % len(waiting) if waiting else ""))
    confirm = {}
    if block["state"] == "confirm" and yes_by:
        confirm = {"confirmed_at": common.stamp(), "confirmed_by": yes_by, "seen": budget.seen_of(block)}
    fields = {"text": subject, "style": a.style, "n": n, "refs": a.ref or [], "ref_files": a.ref_file or [],
              "from": source, "for": a.for_ or "", "estimate": est, "backend": backend, "key": a.key}
    fields.update(confirm)
    attached = next((r for r, v in rq.all_requests().items() if a.key and v.get("key") == a.key), None)
    if a.request:
        rid = a.request
        rq.update(rid, approved=approved, state="queued" if approved else "awaiting-approval", needs=None if approved else "approval",
                  **confirm)
        item = rq.get(rid)
    elif attached:
        rid, item = attached, rq.get(attached)
    elif not approved:
        item = rq.create("draw", state="awaiting-approval", approved=None, needs="approval", **fields)
        link = rq.link(item["id"])
        out.data({"request": item["id"], "state": "awaiting-approval", "images": n, "estimate": est, "link": link})
        out.line("request  %s   awaiting-approval   %d images   %s" % (item["id"], n, est))
        out.line("approve  %s   (press Draw there)" % link)
        print("icons: nothing was spent. The request waits for approval on the page.", file=sys.stderr)
        budget.push("waits:%s" % item["id"], "Icons: a session waits for your yes (%d images, about $%.2f)." % (
            n, block["request"]["est_usd"]), tab="requests", cfg=cfg)
        return PENDING
    else:
        item = rq.create("draw", state="queued", approved=approved, waiting=True, **fields)
    rid = item["id"]
    if not approved and not attached:
        out.line("request  %s   awaiting-approval" % rid)
        return PENDING
    rq.update(rid, waiting=True)
    out.line("request  %s   queued   (%s)" % (rid, "approved at the terminal" if approved == "tty" else "approved: %s" % approved))
    sys.stdout.flush()
    t0 = time.time()
    try:
        if a.queue_wait is not None:
            started = daemon.watch(lambda: True if rq.get(rid).get("state") != "queued" else None, a.queue_wait)
            if not started:
                busy = next((r for r, v in rq.all_requests().items() if v.get("state") == "working"), None)
                rq.update(rid, state="withdrawn", waiting=False, error="another draw was running")
                raise IconsError(HOME_FAIL, "another draw is running (%s). Withdrawn; try again in a minute." % (busy or "?"))
        done = daemon.watch(lambda: rq.get(rid) if rq.get(rid).get("state") in ("ready", "failed", "kept", "withdrawn",
                                                                                 "awaiting-approval") else None, a.wait)
    finally:
        try:
            rq.update(rid, waiting=False)
        except IconsError:
            pass
    if done is None:
        out.data({"request": rid, "state": rq.get(rid).get("state"), "link": rq.link(rid, draft=True)})
        out.line("still drawing: icons status %s   (exit 6)" % rid)
        print("icons: a draw may be running (%s). Check: icons status %s. A repeated command will not draw twice."
              % (rid, rid), file=sys.stderr)
        return PENDING
    if done["state"] == "awaiting-approval" and done.get("needs") == "confirm":
        # The numbers moved between the preview and the worker. This caller cannot answer the new question: take
        # its own request back so nothing waits on the page for a draw nobody is watching.
        rq.update(rid, state="withdrawn", error="withdrawn: the budget moved and a yes is needed again")
        raise IconsError(NEEDS_YES, "Not drawn. %s This needs a yes: run the draw again. Nothing was spent."
                         % _strip_yes((done.get("budget") or {}).get("text") or "The numbers changed."),
                         {"code": "budget_confirm_required", "budget": done.get("budget")})
    secs = int(time.time() - t0)
    cands = done.get("candidates") or []
    after = budget.preview(request, cfg)
    res = {"request": rid, "state": done["state"], "candidates": cands, "suggest": done.get("suggest"),
           "error": done.get("error"), "link": rq.link(rid, draft=True), "seconds": secs, "estimate": est,
           "today": after["used"]["day_images"], "cap": after["caps"]["day_images"],
           "backend": done.get("backend") or backend, "budget": after}
    out.data(res)
    if done["state"] == "failed":
        code = done.get("code")
        exit_ = BUDGET_REFUSED if (code or "").startswith("budget_") or code == "duplicate_in_flight" else HOME_FAIL
        raise IconsError(exit_, done.get("error") or "the draw failed", dict(res, code=code))
    out.line("drawing  %s   %d s   %s" % ("  ".join("%d/%d" % (i + 1, n) for i in range(n)), secs, done.get("model", drawing.IMAGE_MODEL)))
    clears = []
    for c in cands:
        if c.get("file"):
            clears.append("%.2f%s" % (c["clear"], " !" if c.get("flag") else ""))
        else:
            clears.append("failed (%s)" % c.get("error", "?"))
    out.line("cutout   clear %s" % " ".join(clears))
    s = done.get("suggest") or {}
    out.line("names    %s   group %s   keywords %s" % (s.get("name") or "(English name needed)", s.get("group") or "-",
                                                     "suggestion failed: retry" if s.get("failed") else "en/el/es/fr/it suggested"))
    if res["backend"] == fake.FAKE:
        est = "$0.00 (test drawings, no cost)"
    out.line("cost     %d images   %s   today %d of %d" % (n, est, res["today"], res["cap"]))
    out.line("review   %s" % res["link"])
    return OK


def do_approve(a, cfg, out):
    from . import budget, requests as rq

    item = rq.get(a.request)
    if item.get("state") != "awaiting-approval":
        raise IconsError(USAGE, "%s is %s, not awaiting approval" % (a.request, item.get("state")))
    if not common.has_tty():
        raise IconsError(USAGE, "approve needs a person at a terminal; or press Draw on the page")
    n = int(item.get("n") or 4)
    req = {"n": n, "source": item.get("from") or "cli", "model": item.get("model") or "gemini-3.1-flash-image",
           "size": "1K", "backend": "fake" if item.get("backend") == "fake" else None or "gemini"}
    block = budget.preview(req, cfg)
    if block["state"] in ("off", "blocked", "unreadable", "unpriced"):
        raise IconsError(BUDGET_REFUSED, block["text"], {"code": block["code"], "budget": block})
    est = "$0.00 (test drawings, no cost)" if block["backend"] == "fake" else "about $%.2f" % block["request"]["est_usd"]
    base = (_strip_yes(block["text"]) + " ") if block["state"] in ("confirm", "warn") else ""
    if not _ask("%s: %s (%s), %d images, %s. %sDraw %d? [y/N] " % (a.request, item.get("text"), item.get("style"), n, est, base, n)):
        out.line("nothing drawn")
        return OK
    fields = {"approved": "tty", "state": "queued", "needs": None}
    if block["state"] == "confirm":
        fields.update(confirmed_at=common.stamp(), confirmed_by="tty", seen=budget.seen_of(block))
    rq.update(a.request, **fields)
    out.line("request  %s   queued   (approved at the terminal)" % a.request)
    return OK


def parse_keywords(items):
    if not items:
        return None
    out = {}
    for it in items:
        for part in it.split():
            lang, _, words = part.partition("=")
            out[lang] = [w for w in words.split(",") if w]
    return out


def do_keep(a, cfg, out):
    from . import keep as keeping, requests as rq
    from .copyout import imaging

    imaging()
    item = rq.get(a.request)
    res = keeping.keep(lib_here(cfg), item, a.n, id_=a.id, name=a.name, group=a.group,
                       keywords=parse_keywords(a.keywords), force=a.force)
    item.update(state="kept", kept={"ref": res["ref"], "commit": res["commit"], "pushed": res["pushed"]})
    rq.put(item)
    out.data(res)
    if res.get("note"):
        out.line("note     %s" % res["note"])
    from . import fake
    test_copy = fake.is_test_copy(lib_here(cfg).root)
    out.line('kept     %s   commit %s "add %s"   %s' % (res["ref"], res["commit"], res["ref"],
                                                       "in the test copy, never pushed" if test_copy else
                                                       "pushed" if res["pushed"] else "not pushed (the worker retries)"))
    return OK


def do_add(a, cfg, out):
    from . import requests as rq, worker
    from .copyout import imaging

    imaging()
    item = worker.add_picture(lib_here(cfg), a.file, a.subject, a.style)
    link = rq.link(item["id"], draft=True)
    out.data({"request": item["id"], "state": item["state"], "candidates": item["candidates"], "link": link})
    out.line("request %s   draft   review %s" % (item["id"], link))
    return OK


def do_retire(a, cfg, out):
    from . import upkeep

    res = upkeep.retire(lib_here(cfg), a.ref, a.replace_with)
    out.data(res)
    out.line("retired  %s   library %s -> %s   (reversible: icons restore %s)" % (a.ref, res["from"], res["to"], a.ref))
    return OK


def do_restore(a, cfg, out):
    from . import upkeep

    res = upkeep.restore(lib_here(cfg), a.ref)
    out.data(res)
    out.line("restored %s" % a.ref)
    return OK


def do_status(a, cfg, out):
    a.request = a.request_id
    return do_latest(a, cfg, out)


def do_spend(a, cfg, out):
    from . import budget_report

    by = {"from": "source"}.get(a.by, a.by)
    tbl = budget_report.spend_table(by=by, day=a.day, month=a.month or None)
    rows = {k: {"images": t["images"], "retries": t["retries"], "text_calls": t["text_calls"],
                "est_usd": round(t["usd_u"] / 1e6, 6), "usd": round(t["usd_u"] / 1e6, 6), "kept": t["kept"],
                "refused": t["refused"]} for k, t in tbl["rows"].items()}
    total = {"images": tbl["total"]["images"], "usd": round(tbl["total"]["usd_u"] / 1e6, 6),
             "est_usd": round(tbl["total"]["usd_u"] / 1e6, 6), "kept": tbl["total"]["kept"],
             "refused": tbl["total"]["refused"], "retries_naming_usd": round(tbl["extras_u"] / 1e6, 6)}
    out.data({"month": tbl["month"], "day": tbl["day"], "by": by, "rows": rows, "total": total,
              "note": "list price in US dollars; the Google console is the truth"})
    for l in budget_report.spend_lines(tbl):
        out.line(l)
    if tbl["fakes"]:
        out.line("test     %d of these images were test drawings (fake backend), at no cost and not counted" % tbl["fakes"])
    out.line("list price, before Google's conversion and tax; compare with the Google console")
    return OK


# --- RUN ------------------------------------------------------------------------------------------------

def page_dir():
    return os.path.join(HERE, "static")


def page_hash(folder):
    import hashlib
    h = hashlib.sha256()
    if not os.path.isdir(folder):
        return None
    for name in sorted(os.listdir(folder)):
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            h.update(name.encode())
            h.update(open(p, "rb").read())
    return h.hexdigest()[:12]


def do_up(a, cfg, out):
    from . import daemon, drawing, worker

    b = daemon.backend()
    lib = lib_here(cfg)
    sid = b.session(lib.root)
    rows = [["daemon", "webcompanion", "ok"], ["session", "icons", "ok  (%s)" % sid]]
    b.mount(lib.root)
    page = page_dir()
    served = os.path.join(common.state_dir(), "page")
    entry = "icons.js"
    if os.path.isfile(os.path.join(page, entry)):
        shutil.rmtree(served, ignore_errors=True)
        shutil.copytree(page, served, ignore=shutil.ignore_patterns("tests", "*.test.*"))
        b.assets(served, entry)
        rows.append(["page", "static", "copied  (%s)" % page_hash(served)])
    else:
        rows.append(["page", "static", "not in this checkout"])
    rows.append(["library", lib.root, "v%s   %d icons   %s" % (lib.version(), len(lib.catalog()),
                                                              "clean" if not lib.dirty() else "NOT clean")])
    try:
        from . import upkeep
        s = upkeep.build_sheets(lib)
        rows.append(["sheets", "%d sets" % s["sets"], "built %d   (cached %d)" % (s["built"], s["cached"])])
    except NeedImaging:
        rows.append(["sheets", "-", "need pillow: icons build"])
    pid = worker.alive()
    rows.append(["worker", "icons worker", "running (pid %d)" % pid if pid else "DOWN"])
    if not pid:
        # The page's header says so; a running worker rewrites this item itself.
        worker.Worker(lib, cfg).write_status(alive=False)
    rows.append(["key", "gemini", "set (name only)" if cfg.get("key_command") or os.environ.get("GEMINI_API_KEY") else "none"])
    rows.append(["draw", draw_backend_text(cfg), ""])
    rows.append(["budget", "today", _budget_word(cfg)])
    link = b.link()
    rows.append(["link", link, ""])
    out.data({"session": sid, "library": lib.version(), "icons": len(lib.catalog()), "worker": bool(pid), "link": link})
    for l in table(rows, ["", "", ""])[1:]:
        out.line(l)
    return OK


def _budget_word(cfg):
    """One line of where the budget stands, for `up` and `doctor`: the decision for four images from the page."""
    from . import budget, fake

    block = budget.preview({"n": 4, "source": "page", "backend": fake.backend(cfg)}, cfg)
    return "%s   day %d of %d images, month %s of %s" % (block["state"], block["used"]["day_images"],
                                                         block["caps"]["day_images"],
                                                         "$%.2f" % block["used"]["month_usd"], "$%.2f" % block["caps"]["month_usd"])


def draw_backend_text(cfg):
    from . import fake
    b = fake.backend(cfg)
    return "fake (test drawings, no cost)" if b == fake.FAKE else "gemini (paid)"


def do_test_library(a, cfg, out):
    """A copy of the library a test drawing may be kept in: no remote, marked as a test copy."""
    from . import fake

    source = library_root(cfg)
    if fake.is_test_copy(source):
        raise IconsError(USAGE, "%s is already a test copy; give the real library as the source" % source)
    dest = fake.make_test_copy(source, a.dir or os.path.join(common.state_dir(), "test-library"))
    out.data({"library": dest, "source": source, "test_copy": True})
    out.line("test copy  %s   (no remote; Keeps of test drawings land here only)" % dest)
    out.line("use it     export ICON_LIBRARY=%s" % dest)
    return OK


def do_open(a, cfg, out):
    from . import daemon

    link = daemon.backend().link()
    out.data({"link": link})
    out.line(link)
    return OK


def find_uv():
    for p in (expand("~/.local/bin/uv"), shutil.which("uv") or ""):
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def do_doctor(a, cfg, out):
    from . import drawing, worker

    checks = []

    def add(name, ok, text, level=None):
        checks.append({"check": name, "ok": ok, "text": text, "level": level or ("ok" if ok else "fail")})

    res = {"python": platform.python_version(), "proto": PROTO, "schema": SCHEMA}
    if is_home(cfg):
        res["forward"] = "n/a (home)"
    else:
        from . import forward
        ok, secs, info = forward.ping(cfg)
        res["forward"] = "ok %.1f s" % secs if ok else info
        add("forward", ok, ("ssh %s python3 %s ping   %.1f s" % (cfg["home"], cfg.get("remote_cli"), secs)) if ok else info)
    uv = find_uv()
    res["uv"] = uv
    if not a.env_minimal:
        add("uv", bool(uv), uv or "no uv: image verbs cannot run")
    try:
        lib = lib_here(cfg)
        problems = lib.check()
        res["library"] = lib.version()
        add("library", not problems, "%s   %d icons   %s" % (lib.version(), len(lib.catalog()),
                                                             "check ok" if not problems else problems[0]))
        dirty = lib.dirty()
        add("tree", not dirty, "clean" if not dirty else "NOT clean: %s" % dirty[0])
        res["unpushed"] = lib.unpushed()
        add("unpushed", res["unpushed"] == 0, "%d commits" % res["unpushed"])
        size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(lib.root) for f in fs) // (1 << 20)
        add("disk", size < 400, "repo %d MB (warn at 400)" % size)
    except IconsError as e:
        res["library"] = None
        add("library", False, e.message)
    if is_home(cfg):
        pid = worker.alive()
        res["worker"] = "running" if pid else "down"
        add("worker", bool(pid), "running (pid %d)" % pid if pid else "down: start the icons service")
        has_key = bool(cfg.get("key_command") or os.environ.get("GEMINI_API_KEY"))
        res["key"] = "set (name only)" if has_key else "none"
        from . import fake
        res["draw"] = fake.backend(cfg)
        if res["draw"] == fake.FAKE:
            add("key", True, "not needed: draws use the fake backend (test drawings, no cost)")
        else:
            add("key", has_key, "set (name only)" if has_key else "no Gemini key command. Drawing is off. Browsing works.")
        add("draw", True, draw_backend_text(cfg))
        budget_checks(cfg, add)
        served = os.path.join(common.state_dir(), "page")
        here, there = page_hash(page_dir()), page_hash(served)
        res["page_hash"] = "match" if here == there else ("not served" if there is None else "differs")
        if here:
            add("code", here == there, "page file hash matches the code" if here == there else "page is older than the code: icons up")
    acct = refused_account(cfg)
    if acct:
        add("account", True, "%s: read verbs only" % acct)
    res["ok"] = all(c["ok"] for c in checks)
    res["checks"] = checks
    out.data(res)
    for c in checks:
        out.line("%-4s %-9s %s" % ({"ok": "ok", "warn": "WARN", "fail": "FAIL"}[c["level"]], c["check"], c["text"]))
    return OK if res["ok"] else HOME_FAIL


def budget_checks(cfg, add):
    """Doctor's budget lines: red when drawing is off, blocked, unreadable or unpriced; amber at warn, without a
    Google backstop, with a quota older than the last tier change, and for a month nobody reconciled."""
    from . import budget, budget_ops, fake

    block = budget.preview({"n": 4, "source": "page", "backend": "gemini" if fake.backend(cfg) == fake.GEMINI else "fake"}, cfg)
    state = block["state"]
    if not block["switch"]["on"] or state in ("off", "blocked", "unreadable", "unpriced"):
        add("budget", False, ("paused: %s" % budget.read_switch()["text"]) if state == "off" else
            block["text"].replace("Not drawn. ", ""))
    elif state == "warn":
        add("budget", True, block["text"], "warn")
    else:
        add("budget", True, "%s   day %d of %d images, month $%.2f of $%.2f" % (
            state, block["used"]["day_images"], block["caps"]["day_images"], block["used"]["month_usd"],
            block["caps"]["month_usd"]))
    g = cfg.get("google") or {}
    if not g.get("isolated"):
        add("google", True, "no Google backstop yet: ceilings held at the defaults", "warn")
    elif g.get("last_tier_change") and (g.get("quota_verified_at") or "") < g["last_tier_change"]:
        add("google", True, "quota verified %s, older than the last tier change (%s)" % (g.get("quota_verified_at"),
                                                                                       g["last_tier_change"]), "warn")
    last = budget_ops.unreconciled_last_month()
    if last:
        add("trueup", True, "%s is not reconciled with Google yet: icons budget trueup %s <amount>" % (last, last), "warn")
    moved = budget_ops.moved_keys(cfg)
    if moved:
        add("budget-keys", True, "%s moved into budget.json; the config.json keys are ignored" % " and ".join(moved), "warn")


def do_ping(a, cfg, out):
    try:
        ver = lib_here(cfg).version()
    except IconsError:
        ver = None
    res = {"ok": True, "proto": PROTO, "schema": SCHEMA, "python": platform.python_version(), "library": ver,
           "home": is_home(cfg)}
    out.data(res)
    out.line("pong   proto %d   library %s   python %s" % (PROTO, ver, res["python"]))
    return OK


def do_sync(a, cfg, out):
    from . import upkeep

    if a.push and not is_home(cfg):
        raise IconsError(USAGE, "sync --push runs on home, the only writer")
    res = upkeep.sync(library_root(cfg), cfg, push=a.push, bootstrap=a.bootstrap, is_home=is_home(cfg))
    out.data(res)
    if res["action"] == "cloned":
        out.line("cloning from %s ... %d icons ... ok" % (res["from"], res["icons"]))
    else:
        out.line("%s   %s%s" % (res["library"], res["action"], ("   %d icons" % res["icons"]) if "icons" in res else ""))
    return OK


def do_worker(a, cfg, out):
    from . import worker
    from .copyout import imaging

    imaging()
    return worker.Worker(lib_here(cfg), cfg).run(once=a.once)


def do_gallery(a, cfg, out):
    from . import upkeep

    res = upkeep.gallery(lib_here(cfg), a.out, with_own=a.with_own)
    out.data(res)
    out.line("%s   %d pictures%s   read only" % (res["file"], res["pictures"],
                                                 ("   %d left out (licence)" % res["left_out"]) if res["left_out"] else ""))
    return OK


def do_build(a, cfg, out):
    from . import upkeep

    res = upkeep.build_sheets(lib_here(cfg), only_missing=False)
    out.data(res)
    out.line("sheets   %d sets   built %d" % (res["sets"], res["built"]))
    return OK


def do_release(a, cfg, out):
    from . import upkeep

    res = upkeep.release(lib_here(cfg))
    out.data(res)
    out.line("released v%s   commit %s   tag %s" % (res["version"], res["commit"], res["tag"]))
    return OK


def do_licences(a, cfg, out):
    lib = lib_here(cfg)
    fam = {}
    for e in lib.catalog():
        fam.setdefault(e.get("family"), e.get("licence"))
    rows = [{"family": f, "licence": k, "files": lib.licences().get(k, {}).get("files", [])} for f, k in fam.items()]
    out.data(rows)
    for r in rows:
        out.line("%-14s %-10s %s" % (r["family"], r["licence"], " ".join("licences/" + f for f in r["files"]) or "-"))
    return OK


def do_export_golden(a, cfg, out):
    from . import upkeep

    res = upkeep.export_golden(os.path.join(HERE, "contract", "golden-search.json"), a.dir)
    budget_res = upkeep.export_golden(os.path.join(HERE, "contract", "budget-golden.json"), a.dir, "budget-golden")
    res.update(budget_file=budget_res["file"], budget_sha256=budget_res["sha256"])
    out.data(res)
    out.line("%s   sha256 %s" % (res["file"], res["sha256"]))
    out.line("%s   sha256 %s" % (budget_res["file"], budget_res["sha256"]))
    return OK


def do_import_lomem(a, cfg, out):
    from . import importers

    if a.apply:
        from .copyout import imaging
        imaging()
    ref = a.ref or cfg.get("lomem_ref") or "petros/next"
    rep = importers.import_lomem(library_root(cfg), a.repo or cfg["lomem_repo"], ref=ref, apply=a.apply,
                                 refresh=a.refresh)
    out.data(rep)
    if a.quiet:
        return OK if not rep["places_missing"] else NOTHING
    free = "   ".join("%s %s" % (k, f"{v:,}") for k, v in rep["free"].items())
    own = "  ".join("%s %d" % kv for kv in rep["own"].items())
    out.line("source    %s of lomem, read through a worktree   (commit %s)" % (rep["source"], rep["commit"]))
    out.line("dry run (nothing written; add --apply)" if rep["dry_run"] else "applied   library commit %s" % rep.get("library_commit"))
    out.line("free      %s     thumbs %d  sha256 match %d   128 px built %d" % (free, rep["thumbs"], rep["thumbs_match"], rep["built_128"]))
    out.line("own       %s" % own)
    out.line("          %d total   sha256 match %d" % (rep["own_total"], rep["own_match"]))
    out.line("refs      %d kept   %d new   %d renamed   %d collisions" % (rep["kept"], rep["new"], rep["renamed"], rep["collisions"]))
    total = sum(rep["places"].values())
    apps = ", ".join("%d %s" % (v, k) for k, v in rep["places"].items())
    out.line("places    every picture in %d places (%s) %s   %d missing" % (total, apps, "resolves" if not rep["places_missing"] else "-", len(rep["places_missing"])))
    for m in rep["places_missing"][:10]:
        out.line("          missing %s" % m)
    out.line("licences  %d copied (noto: OFL and Apache)" % rep["licences"])
    out.line("changed   %d own copies differ from lomem's runtime files%s" % (len(rep["changed"]), "" if not rep["changed"] else ": " + ", ".join(rep["changed"][:5])))
    if rep.get("unbuilt"):
        out.line("unbuilt   %d free pictures had no upstream file (left out): %s" % (len(rep["unbuilt"]), ", ".join(rep["unbuilt"][:5])))
    return OK if not rep["places_missing"] and not rep.get("unbuilt") else NOTHING


def do_import_env(a, cfg, out):
    from . import importers

    if a.apply:
        from .copyout import imaging
        imaging()
    sent = common.read_json(a.manifest) if a.manifest else None
    rep = importers.import_env(library_root(cfg), a.dir, apply=a.apply, sent=sent)
    out.data(rep)
    out.line("arrived  %d of %d on %s     %s: clay %d   alternates %d   sha256 match %d   %d collisions"
             % (rep["arrived"], rep["drawings"], "home" if not sent else "home", "dry run" if rep["dry_run"] else "applied",
                rep["refs"], rep["alternates"], rep["sha256_match"], rep["collisions"]))
    return OK


# --- BUDGET ---------------------------------------------------------------------------------------------

BUDGET_ACTIONS = ("show", "set", "ask-every-time", "pause", "resume", "extend", "log", "repair", "trueup")


def budget_who(a):
    """Who is asking: a person at a real terminal (`tty`), or a caller by its name. Whether a person is there is
    main's own `has_tty()`, never a flag."""
    person = common.has_tty()
    return {"source": "tty" if person else source_of(a), "person": person}


def do_budget(a, cfg, out):
    from . import budget, budget_ops, budget_report, fake

    act = a.action or "show"
    rest = list(a.args or [])
    who = budget_who(a)
    if act == "show":
        backend = fake.backend(cfg)
        block = budget.preview({"n": 4, "source": "page", "backend": backend}, cfg)
        roll = budget_report.rollup()
        out.data({"budget": block, "stats": roll})
        for l in budget_report.show_lines(block, roll, cfg, budget._now()):
            out.line(l)
        return OK
    if act == "log":
        lines = budget_report.log_lines(a.days or 1)
        out.data({"log": [e for e in budget.read_events()][-200:]})
        for l in lines:
            out.line(l)
        return OK
    if act == "trueup":
        if len(rest) < 2:
            raise IconsError(USAGE, "icons budget trueup <month> <amount> [--currency CHF] [--rate R]")
        row = budget_ops.trueup(rest[0], rest[1], a.currency, a.rate, cfg)
        out.data(row)
        out.line("%s: Google %s %.2f = $%.2f at %s; ledger $%.2f; drift %d%% (limit %d%%). Stored." % (
            row["name"], row["currency"], row["amount"], row["actual_usd"], row["rate"], row["ledger_usd"],
            row["drift_pct"], budget_ops.RECONCILE_LIMIT_PCT))
        return OK
    if act == "repair":
        if not who["person"]:
            raise needs_person_error("repairing the budget")
        if not _ask("Repair the budget file and the spend ledger? Damaged lines move to spend.jsonl.bad. [y/N] "):
            out.line("nothing changed")
            return OK
        did = budget_ops.repair(cfg, from_backup=a.from_backup)
        out.data({"repaired": did})
        for line in did or ["nothing needed repair"]:
            out.line(line)
        return OK
    if act == "set":
        if len(rest) < 2:
            raise IconsError(USAGE, "icons budget set <key> <value>   (%s)" % ", ".join(budget_ops.KEYS))
        key, value = rest[0], rest[1]
        if key == "price":
            if len(rest) < 4:
                raise IconsError(USAGE, "icons budget set price <model> <size> <usd>")
            key, value = "price|%s|%s" % (rest[1], rest[2]), rest[3]
        args = {"key": key, "value": value}
    elif act == "ask-every-time":
        if not rest or rest[0] not in ("on", "off"):
            raise IconsError(USAGE, "icons budget ask-every-time on|off [--until tomorrow|+2h|<time>]")
        args = {"on": rest[0] == "on", "until": a.until}
    elif act == "pause":
        args = {"reason": " ".join(rest), "until": a.until}
    elif act == "extend":
        if not a.today:
            raise IconsError(USAGE, "icons budget extend --today +20 [--usd +1.50]")
        args = {"images": str(a.today).lstrip("+"), "usd": str(a.usd or "0").lstrip("+")}
    else:
        args = {}
    plan = budget_ops.plan(act, args, who, cfg)
    if plan.get("looser") and plan.get("prompt") and who["person"]:
        if not _ask("%s [y/N] " % plan["prompt"]):
            out.line("nothing changed")
            return OK
    res = budget_ops.perform(act, args, who, cfg)
    out.data(res)
    out.line(res["text"])
    return OK


def needs_person_error(what):
    from . import budget_ops
    return budget_ops.needs_person(what)


# --- the parser -----------------------------------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(prog="icons", description="Find, choose, draw and hand out pictures from the shared icon library.")
    sub = p.add_subparsers(dest="verb")

    def verb(name, fn, help_):
        s = sub.add_parser(name, help=help_)
        s.add_argument("--json", action="store_true", help="answer as JSON")
        s.set_defaults(fn=fn)
        return s

    s = verb("find", do_find, "find pictures for words in any language")
    s.add_argument("asks", nargs="*")
    s.add_argument("--style")
    s.add_argument("--one-style", action="store_true")
    s.add_argument("--set")
    s.add_argument("--group")
    s.add_argument("--on", choices=["light", "dark"])
    s.add_argument("--size", type=int)
    s.add_argument("--lang", choices=["en", "el", "es", "fr", "it", "any"])
    s.add_argument("-n", type=int, default=5)
    s = verb("get", do_get, "one picture as a file, data URI, SVG symbol or PNG")
    s.add_argument("ref")
    s.add_argument("--size", type=int, default=128)
    s.add_argument("--as", dest="as_", default="file", choices=["file", "data-uri", "svg-symbol", "png"])
    s.add_argument("--out")
    s.add_argument("--built", action="store_true")
    s.add_argument("--plate", action="store_true")
    s = verb("export", do_export, "copy pictures into a folder with the lock and LICENCES.txt")
    s.add_argument("refs", nargs="+")
    s.add_argument("--to", required=True)
    s.add_argument("--size", type=int, default=128)
    s.add_argument("--format", default="webp", choices=["webp", "png"])
    s.add_argument("--name")
    s.add_argument("--with-licences", action="store_true", help="always on")
    s = verb("embed", do_embed, "replace icon:<ref> placeholders in a file with data URIs")
    s.add_argument("file")
    s.add_argument("--size", type=int, default=128)
    s.add_argument("--budget", default="5MB")
    s.add_argument("--check", action="store_true")
    s = verb("catalog", do_catalog, "print records (--compact: ref|name|3 keywords)")
    s.add_argument("--compact", action="store_true")
    s.add_argument("--style")
    s.add_argument("--group")
    s.add_argument("--set")
    s = verb("show", do_show, "one record and its file")
    s.add_argument("ref")
    s = verb("uses", do_uses, "which apps' locks hold a picture")
    s.add_argument("ref")
    s = verb("check", do_check, "check the library, a consumer folder, or own copies against lomem")
    s.add_argument("folder", nargs="?")
    s.add_argument("--against")
    s = verb("pick", do_pick, "ask for a choice on the page")
    s.add_argument("asks", nargs="*")
    s.add_argument("--for", dest="for_")
    s.add_argument("--want", type=int)
    s.add_argument("--wait", type=int, default=3600)
    s.add_argument("--no-wait", action="store_true")
    s.add_argument("--resume")
    s.add_argument("--from", dest="from_")
    s = verb("latest", do_latest, "a request's state, or the last selection made with no request open")
    s.add_argument("--request")
    s = verb("draw", do_draw, "file a draw request for the worker")
    s.add_argument("subject", nargs="?")
    s.add_argument("--style", default="clay", choices=list(common.STYLES))
    s.add_argument("-n", type=int, default=4)
    s.add_argument("--ref", action="append")
    s.add_argument("--ref-file", action="append", help=argparse.SUPPRESS)
    s.add_argument("--from", dest="from_")
    s.add_argument("--for", dest="for_")
    s.add_argument("--estimate", action="store_true")
    s.add_argument("--yes", action="store_true")
    s.add_argument("--queue-wait", type=int)
    s.add_argument("--wait", type=int, default=180)
    s.add_argument("--request", help="a parked request: say yes to it")
    s.add_argument("--key", help="a token that makes a repeated command the same request")
    s.add_argument("--backend", choices=["fake"], help="draw the free test drawings")
    s = verb("approve", do_approve, "spend an awaiting-approval draw (a person at a terminal)")
    s.add_argument("request")
    s = verb("keep", do_keep, "keep one drawing as a library entry")
    s.add_argument("request")
    s.add_argument("n", type=int)
    s.add_argument("--id")
    s.add_argument("--name")
    s.add_argument("--group")
    s.add_argument("--keywords", action="append")
    s.add_argument("--force", action="store_true")
    s = verb("add", do_add, "cut out a picture drawn elsewhere into a draft")
    s.add_argument("file")
    s.add_argument("subject")
    s.add_argument("--style", default="clay")
    s = verb("apply", do_apply, "swap in answers recorded in icons-pending.json")
    s.add_argument("file")
    s = verb("retire", do_retire, "hide a picture (reversible; refused while used)")
    s.add_argument("ref")
    s.add_argument("--replace-with")
    s = verb("restore", do_restore, "undo a retire")
    s.add_argument("ref")
    s = verb("status", do_status, "a request's state")
    s.add_argument("request_id")
    s = verb("spend", do_spend, "images and dollars (list price) by source, day, style or request")
    s.add_argument("--month", nargs="?", const="", help="a month YYYY-MM (the current month when given alone)")
    s.add_argument("--day", help="a day YYYY-MM-DD")
    s.add_argument("--by", default="source", choices=["source", "from", "day", "style", "request"])
    s = verb("budget", do_budget, "the budget: numbers, the switch, the log (show, set, pause, resume, extend, log, ...)")
    s.add_argument("action", nargs="?", default="show", choices=list(BUDGET_ACTIONS))
    s.add_argument("args", nargs="*")
    s.add_argument("--until")
    s.add_argument("--today")
    s.add_argument("--usd")
    s.add_argument("--days", type=int, default=1)
    s.add_argument("--from", dest="from_")
    s.add_argument("--from-backup", action="store_true")
    s.add_argument("--currency", default="USD")
    s.add_argument("--rate")
    verb("up", do_up, "start the page session, mount the library, build sheets")
    verb("open", do_open, "print the page's link")
    s = verb("doctor", do_doctor, "check this machine")
    s.add_argument("--env-minimal", action="store_true")
    verb("ping", do_ping, "a no-op that proves the program runs")
    s = verb("test-library", do_test_library, "copy the library for test drawings (no remote, marked)")
    s.add_argument("dir", nargs="?")
    s = verb("sync", do_sync, "pull the library, push it (home), or clone it")
    s.add_argument("--push", action="store_true")
    s.add_argument("--bootstrap", action="store_true")
    s = verb("worker", do_worker, "the drawing worker (home, as a service)")
    s.add_argument("--once", action="store_true")
    s = verb("gallery", do_gallery, "one read-only HTML page")
    s.add_argument("--out", required=True)
    s.add_argument("--with-own", action="store_true")
    verb("build", do_build, "rebuild the sprite sheets")
    verb("release", do_release, "bump the library's version and tag it")
    verb("licences", do_licences, "each family and its licence files")
    s = verb("export-golden", do_export_golden, "write golden-search.json and its sha256 into a folder")
    s.add_argument("dir")
    s = verb("import-lomem", do_import_lomem, "import lomem's picture library (dry run unless --apply)")
    s.add_argument("repo", nargs="?")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--refresh", action="store_true")
    s.add_argument("--ref")
    s.add_argument("--quiet", action="store_true")
    s = verb("import-env", do_import_env, "import drawing folders into clay/ (dry run unless --apply)")
    s.add_argument("dir")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--manifest", help=argparse.SUPPRESS)
    return p


def rerun_with_imaging(argv):
    """Run the same command again under uv with the pinned Pillow and numpy (design 12)."""
    if os.environ.get("ICONS_UV"):
        raise IconsError(HOME_FAIL, "Pillow and numpy are not importable even under uv")
    uv = find_uv()
    if not uv:
        raise IconsError(HOME_FAIL, "this verb needs Pillow and numpy, and uv is not installed to fetch them")
    env = dict(os.environ, ICONS_UV="1")
    cmd = [uv, "run", "-q", "--python", IMAGING_PYTHON] + sum((["--with", d] for d in IMAGING), []) + \
          ["python", ICONS_PY] + list(argv)
    os.execve(uv, cmd, env)


def forward_argv(verb, argv, cfg):
    """A home verb on a machine that is not home. Nothing is asked here: home asks, with its own backend and its
    own numbers, on a terminal of its own (`ssh -t`) when this machine has one. A draw gets a random `--key`, so
    a command repeated after a dropped ssh is the same request, and `ICONS_DRAW=fake` travels as `--backend fake`."""
    args = list(argv[1:])
    if verb == "draw":
        if "--key" not in args:
            import secrets
            args += ["--key", secrets.token_hex(4)]
        if os.environ.get("ICONS_DRAW", "").strip().lower() == "fake" and "--backend" not in args:
            args += ["--backend", "fake"]
    if verb == "import-env" and args and os.path.isdir(args[0]):
        from .importers import manifest
        man = os.path.join(args[0], ".icons-manifest.json")
        common.write_atomic(man, json.dumps(manifest(args[0])))
        args += ["--manifest", None]  # filled after the folder is sent
    return args


def wants_terminal(verb, args):
    """A verb whose answer home may ask for at a keyboard: forwarded with `ssh -t` when this machine has one and
    the answer is not JSON."""
    return verb in ("draw", "approve", "budget") and common.has_tty() and "--json" not in args and "--estimate" not in args


def main(argv=None, stdout=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    stdout = stdout or sys.stdout
    p = parser()
    if not argv or argv[0] in ("-h", "--help", "help"):
        p.print_help(stdout)
        return OK if argv else USAGE
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return USAGE if e.code else OK
    if not getattr(a, "fn", None):
        p.print_help(stdout)
        return USAGE
    out = Out(stdout, getattr(a, "json", False))
    try:
        cfg = config()
        verb = a.verb
        if verb in HOME_VERBS or verb in HOME_ONLY or (verb == "sync" and a.push):
            acct = refused_account(cfg)
            if acct:
                raise IconsError(HOME_FAIL, "this session is on a work account (%s). Home verbs are off. Ask the library's owner." % acct)
            if not is_home(cfg):
                if verb in HOME_ONLY:
                    raise IconsError(USAGE, "the worker runs only on home (%s)" % cfg["home"])
                return run_forward(verb, argv, cfg, stdout)
        return a.fn(a, cfg, out)
    except NeedImaging:
        try:
            rerun_with_imaging(argv)
        except IconsError as e:
            print("icons: %s" % e.message, file=sys.stderr)
            return e.code
    except IconsError as e:
        if out.json:
            out.data(dict(e.data or {}, error=e.message, exit=e.code))
        print("icons: %s" % e.message, file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        return 130


# Forwarded verbs whose answer can point at drafts on home; their files are copied into this machine's library.
DRAFT_VERBS = ("draw", "latest", "pick")


class Tee:
    """Writes through to `out` and keeps a copy, so the forwarded answer can be read after it streamed."""

    def __init__(self, out):
        self.out, self.parts = out, []

    def write(self, s):
        self.parts.append(s)
        return self.out.write(s)

    def flush(self):
        self.out.flush()

    def text(self):
        return "".join(self.parts)


def run_forward(verb, argv, cfg, stdout):
    from . import forward

    args = forward_argv(verb, argv, cfg)
    if args is None:
        return OK
    tty = wants_terminal(verb, args)
    if verb == "import-env" and None in args:
        # The manifest travels inside the folder; its path on home follows the folder's.
        i = args.index(None)
        folder = args[0]
        mapping, size, base = forward.stream_files(cfg, [folder])
        remote_folder = mapping[folder]
        args[0] = remote_folder
        args[i] = remote_folder + "/.icons-manifest.json"
        print("sending  %s   to %s:%s/" % (os.path.basename(os.path.normpath(folder)), cfg["home"], base), file=sys.stderr)
        code = forward.run(cfg, verb, args, out=stdout, quiet=True)
        os.unlink(os.path.join(folder, ".icons-manifest.json"))
        return code
    tee = Tee(stdout) if verb in DRAFT_VERBS else stdout
    code = forward.run(cfg, verb, args, out=tee, tty=tty)
    if code == OK and verb in DRAFT_VERBS:
        rids = forward.draft_requests(verb, tee.text())
        try:
            got = forward.fetch_drafts(cfg, rids, library_root(cfg)) if rids else {}
            for rid, n in got.items():
                print("copied %d drawing%s of %s from %s into %s" % (n, "" if n == 1 else "s", rid, cfg["home"],
                                                                   os.path.join(library_root(cfg), "drafts", rid)), file=sys.stderr)
        except (IconsError, OSError, tarfile.TarError) as e:
            print("icons: copying the drafts from %s: %s" % (cfg["home"], getattr(e, "message", e)), file=sys.stderr)
    if code == OK and verb in ("keep", "retire", "restore", "import-lomem", "import-env"):
        from . import upkeep
        try:
            res = upkeep.sync(library_root(cfg), cfg, is_home=False)
            print("syncing %s ...   %s" % (res["library"], res["action"]), file=sys.stderr)
        except IconsError as e:
            print("icons: sync after %s: %s" % (verb, e.message), file=sys.stderr)
    return code
