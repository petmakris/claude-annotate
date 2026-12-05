"""The worker (`icons worker`): the one process on home that calls Gemini and writes the library (design 3.3, 8).

It binds no port. It holds the session's stream and acts on `item-changed` for `req-*` and `ans-*`:
a queued draw, an approval, a pick, a Keep, a discard, a redo, a retire or a restore. One request at a
time, oldest first, under the lock Keep and the importers also take.

On start, the recovery: a request left `working` with no candidates goes back to `queued`, one with
candidates becomes `failed` (still keepable); old requests expire or are archived and deleted; an
unpushed commit is pushed again; the startup repair decides whether Keeps may run. Each step leaves the
worker's state in the `status` item the page's header reads.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import time

from . import daemon, drawing, fake, keep as keeping, requests as rq
from .common import (HOME_FAIL, LANGS, OK, IconsError, config, now, slug_of, stamp, state_dir)
from .library import Library

STATUS = "status"


def pid_path():
    return os.path.join(state_dir(), "worker.pid")


def alive():
    """The worker's pid when it runs on this machine, else None."""
    try:
        pid = int(open(pid_path()).read().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def _answers_path():
    return os.path.join(state_dir(), "answers.json")


def _digest(body):
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]


class Worker:
    def __init__(self, lib, cfg=None, image=None, text=None, key=None):
        self.lib = lib
        self.cfg = cfg or config()
        self.image = image or drawing.image_call
        self.text = text or drawing.text_call
        self._key = key
        self.handled = {}
        try:
            self.handled = json.load(open(_answers_path(), encoding="utf-8"))
        except (OSError, ValueError):
            self.handled = {}
        self.keep_problems = []

    # --- state ----------------------------------------------------------------------------------------

    def key(self):
        return self._key or drawing.api_key(self.cfg)

    def backend(self):
        """`fake` (the free test stand-in) or `gemini`; an injected key counts as a known key."""
        return fake.backend(self.cfg, self._key)

    def key_state(self):
        if self._key or os.environ.get("GEMINI_API_KEY"):
            return "ok"
        return "ok" if self.cfg.get("key_command") else "missing"

    def write_status(self, alive=True):
        """The `status` item the page's header and banners read (design S1, S8)."""
        import socket
        from .cli import page_hash

        b = daemon.backend()
        reqs = rq.all_requests()
        dirty = self.lib.dirty()
        hours = keeping.unpushed_hours(self.lib)
        month = drawing.ledger(month=drawing.month_of())
        status = {"version": self.lib.version(), "home": self.cfg.get("home_label") or socket.gethostname().split(".")[0],
                  "worker": bool(alive), "pid": os.getpid() if alive else None, "at": stamp(),
                  "key": self.key_state() == "ok", "draw": self.backend(), "today": drawing.used_today(), "cap": int(self.cfg["daily_cap"]),
                  "month_images": sum(int(r.get("images", 0)) for r in month),
                  "dirty": bool(dirty) or bool(self.keep_problems), "dirty_lines": (dirty or self.keep_problems)[:10],
                  "unpushed": {"count": self.lib.unpushed(), "hours": round(hours, 1)},
                  "unpushed_alert_hours": float(self.cfg["unpushed_alert_hours"]),
                  "page_hash": page_hash(os.path.join(state_dir(), "page")),
                  "measured": False, "per_image": None,
                  "awaiting": sorted(r for r, v in reqs.items() if v.get("state") == "awaiting-approval"),
                  "waiting": sorted(r for r, v in reqs.items() if v.get("state") == "queued")}
        b.put(STATUS, status)
        return status

    def save_handled(self):
        from .common import write_atomic
        write_atomic(_answers_path(), json.dumps(self.handled))

    # --- start ----------------------------------------------------------------------------------------

    def recover(self, t=None):
        """The start-up recovery of design 8; returns what it changed, for the log and the tests."""
        changed = []
        b = daemon.backend()
        for rid, item in sorted(rq.all_requests().items()):
            state = item.get("state")
            if state == "working":
                drawn = [c for c in item.get("candidates") or [] if c.get("file")]
                if drawn:
                    item.update(state="failed", error="worker restarted: kept the %d pictures drawn" % len(drawn))
                else:
                    item.update(state="queued", error="worker restarted: asked again")
                rq.put(item)
                changed.append((rid, item["state"]))
            elif state in ("open", "ready", "awaiting-approval") and rq.age_days(item, t) > rq.EXPIRE_DAYS:
                item["state"] = "expired"
                rq.put(item)
                self._drop_drafts(rid)
                changed.append((rid, "expired"))
            elif state in rq.TERMINAL and rq.age_days(item, t) > rq.DELETE_DAYS:
                rq.archive(item)
                b.delete(rq.req_anchor(rid))
                b.delete(rq.ans_anchor(rid))
                self._drop_drafts(rid)
                changed.append((rid, "deleted"))
        return changed

    def start(self):
        with open(pid_path(), "w") as f:
            f.write(str(os.getpid()))
        self.recover()
        if self.lib.unpushed():
            keeping.push(self.lib)
        with drawing.flock("lock"):
            self.keep_problems = keeping.repair(self.lib)
        self.write_status()

    # --- one pass -------------------------------------------------------------------------------------

    def handle_all(self):
        """Act on every unhandled answer, then run the queued draws oldest first."""
        b = daemon.backend()
        items = b.items()
        did = []
        for anchor in sorted(a for a in items if a.startswith("ans-")):
            body = items[anchor]
            if not isinstance(body, dict):
                continue
            d = _digest(body)
            if self.handled.get(anchor) == d:
                continue
            self.handled[anchor] = d
            self.save_handled()
            try:
                did.append(self.answer(anchor[4:], body))
            except IconsError as e:
                rid = anchor[4:]
                try:
                    rq.update(rid, error=e.message)
                except IconsError:
                    pass
                did.append((rid, "error", e.message))
        queued = sorted((v.get("created", ""), r, v.get("kind")) for r, v in rq.all_requests().items()
                        if v.get("state") == "queued" and v.get("kind") in ("draw", "add"))
        for _, rid, kind in queued:
            did.append(self.draw(rid) if kind == "draw" else self.add(rid))
        if did:
            if self.lib.unpushed():
                keeping.push(self.lib)
            self.write_status()
        return did

    def answer(self, rid, ans):
        action = ans.get("action")
        if action in ("retire", "restore"):
            from .upkeep import retire, restore
            ref = ans.get("ref")
            res = retire(self.lib, ref, ans.get("replace_with")) if action == "retire" else restore(self.lib, ref)
            return (rid, action, res)
        item = rq.get(rid)
        if action == "approve":
            if item.get("state") != "awaiting-approval":
                return (rid, "approve", "not awaiting approval")
            item.update(approved="page", state="queued")
            rq.put(item)
            return (rid, "approved")
        if action == "pick":
            item.update(state="picked", picks=ans.get("picks") or {})
            rq.put(item)
            return (rid, "picked")
        if action == "discard":
            item.update(state="withdrawn")
            rq.put(item)
            self._drop_drafts(rid)
            return (rid, "withdrawn")
        if action == "keep":
            res = keeping.keep(self.lib, item, int(ans.get("n", 0)), id_=ans.get("id"), name=ans.get("name"),
                               group=ans.get("group"), keywords=ans.get("keywords"), force=bool(ans.get("force")))
            item.update(state="kept", kept={"ref": res["ref"], "commit": res["commit"], "pushed": res["pushed"]},
                        error=res.get("note"))
            rq.put(item)
            self._drop_drafts(rid)
            return (rid, "kept", res["ref"])
        if action == "redo":
            cand = next((c for c in item.get("candidates") or [] if c.get("n") == ans.get("n")), None)
            # A redo draws on whichever backend is chosen now; the new request records it when it runs.
            new = rq.create("draw", state="queued", approved="page", text=item.get("text"), style=item.get("style"),
                            n=item.get("n", 4), refs=item.get("refs") or [], ref_files=[cand["file"]] if cand else [],
                            note=ans.get("note"), parent=rid, **{"from": "page", "for": item.get("for")})
            return (rid, "redo", new["id"])
        return (rid, "unknown action %s" % action)

    def _drop_drafts(self, rid):
        shutil.rmtree(os.path.join(self.lib.root, "drafts", rid), ignore_errors=True)

    def draw(self, rid):
        """Execute one queued draw. Spends only for an approved request (design 16.5)."""
        item = rq.get(rid)
        if item.get("state") != "queued":
            return (rid, "skipped", item.get("state"))
        if not drawing.approved_ok(item, self.cfg):
            item["state"] = "awaiting-approval"
            rq.put(item)
            return (rid, "awaiting-approval")
        source = item.get("from") or "cli"
        n = max(1, min(4, int(item.get("n") or 4)))
        style_name = item.get("style") or "clay"
        with drawing.flock("lock"):
            try:
                backend = self.backend()
                style = drawing.style_of(self.lib, style_name)
                # The fake backend never asks for a key: it reads no vault and calls no network.
                key = self.key() if backend != fake.FAKE else None
                drawing.reserve(rid, n, source, style_name, self.cfg, backend=backend)
            except IconsError as e:
                item.update(state="failed", error=e.message)
                rq.put(item)
                return (rid, "failed", e.message)
            is_fake = backend == fake.FAKE
            item.update(state="working", started=stamp(), candidates=[{"n": i + 1} for i in range(n)],
                        backend=backend, model=fake.MODEL if is_fake else style.get("model", drawing.IMAGE_MODEL))
            rq.put(item)
            prompt = drawing.prompt_of(style, item.get("text", ""), item.get("note"))
            item["prompt"] = prompt
            if is_fake:
                try:
                    cells = fake.cells(self.lib, style_name, style, item.get("text", ""), n)
                except (IconsError, OSError) as e:
                    cells = [("failed", drawing.CellFailed("test drawing: %s" % getattr(e, "message", e)))] * n
            else:
                refs = self._references(item, style)
                cells = drawing.draw_cells(key, style, prompt, refs, n, image=self.image)
            cands, usage, blocked, retries = self._save_cells(rid, cells)
            if is_fake:
                for c in cands:
                    c["fake"] = True
            drawing.settle(rid, source, style_name, usage, blocked, retries, backend=backend)
            if is_fake:
                try:
                    suggest = fake.suggest(self.lib, item.get("text", ""), style_name)
                except IconsError:
                    suggest = None
            else:
                suggest = self.text(key, item.get("text", ""))
            drawing.append({"kind": "text", "request": rid, "from": source, "style": style_name, "images": 0,
                            "retries": 0, "text_calls": 1, "usage": None, "est_usd": 0, "blocked": 0,
                            "backend": backend})
            if suggest is not None and item.get("english"):
                suggest["name"] = item["english"]
            if suggest is None:
                name = item.get("english") or (item.get("text", "") if slug_of(item.get("text", "")) else "")
                suggest = {"name": name, "group": "", "keywords": {l: [] for l in LANGS}, "failed": True}
                suggest["keywords"]["en"] = [item.get("text", "")] if name else []
            ok = [c for c in cands if c.get("file")]
            item.update(candidates=cands, suggest=suggest, finished=stamp(),
                        state="ready" if ok else "failed",
                        error=None if ok else next((c.get("error") for c in cands if c.get("error")), "no drawing"))
            rq.put(item)
            return (rid, item["state"])

    def add(self, rid):
        """A picture the page uploaded (`upload`, a path on this machine): cut out into a draft, no Gemini."""
        item = rq.get(rid)
        path = item.get("upload") or ""
        if not os.path.isfile(path):
            item.update(state="failed", error="the uploaded picture is not on this machine: %s" % path)
            rq.put(item)
            return (rid, "failed")
        with drawing.flock("lock"):
            fill_draft(self.lib, item, path)
        return (rid, item["state"])

    def _references(self, item, style):
        refs = []
        if style.get("reference"):
            p = os.path.join(style["dir"], style["reference"])
            if os.path.isfile(p):
                refs.append((open(p, "rb").read(), "image/jpeg"))
        by_ref = self.lib.by_ref()
        for ref in item.get("refs") or []:
            e = by_ref.get(ref)
            if e:
                refs.append((open(self.lib.path(e["file128"]), "rb").read(), "image/webp"))
        for rel in item.get("ref_files") or []:
            p = rel if os.path.isabs(rel) else self.lib.path(rel)
            if os.path.isfile(p):
                ext = os.path.splitext(p)[1].lower()
                refs.append((open(p, "rb").read(), {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
                             .get(ext, "image/webp")))
        return refs

    def _save_cells(self, rid, cells):
        from .copyout import imaging
        from .cutout import cutout, flag_of

        Image = imaging()
        folder = os.path.join(self.lib.root, "drafts", rid)
        os.makedirs(folder, exist_ok=True)
        cands, usage, blocked, retries = [], [], 0, 0
        for i, res in enumerate(cells):
            n = i + 1
            if res[0] == "ok":
                _, data, use, r = res
                retries += r
                usage.append(use)
                raw = Image.open(io.BytesIO(data)).convert("RGB")
                raw.save(os.path.join(folder, "%d.raw.webp" % n), "WEBP", quality=90, method=4)
                cut, clear = cutout(raw)
                cut.save(os.path.join(folder, "%d.webp" % n), "WEBP", quality=90, method=4)
                c = {"n": n, "file": "drafts/%s/%d.webp" % (rid, n), "raw": "drafts/%s/%d.raw.webp" % (rid, n),
                     "clear": round(clear, 2)}
                if flag_of(clear):
                    c["flag"] = flag_of(clear)
                cands.append(c)
            else:
                err = res[1]
                retries += err.retries
                blocked += 1 if err.billed else 0
                cands.append({"n": n, "error": err.reason, "billed": err.billed})
        return cands, usage, blocked, retries

    # --- the loop -------------------------------------------------------------------------------------

    def run(self, once=False):
        self.start()
        self.handle_all()
        if once:
            return OK
        attempt = 0
        b = daemon.backend()
        while True:
            try:
                for name, data in b.events(3600):
                    attempt = 0
                    anchor = (data or {}).get("anchor", "")
                    if name == "item-changed" and (anchor.startswith("req-") or anchor.startswith("ans-")):
                        self.handle_all()
            except (OSError, IconsError, Exception) as e:  # a dropped stream: reconnect, list again
                pause = daemon.BACKOFF[min(attempt, len(daemon.BACKOFF) - 1)]
                attempt += 1
                print("icons worker: stream dropped (%s); again in %d s" % (str(e).splitlines()[0] if str(e) else type(e).__name__, pause),
                      file=sys.stderr)
                time.sleep(pause)
                try:
                    self.handle_all()
                except Exception as e2:  # keep running; the next frame tries again
                    print("icons worker: %s" % e2, file=sys.stderr)


def add_picture(lib, path, subject, style="clay"):
    """`icons add`: cut out a picture drawn elsewhere into a draft request (no Gemini, no spend)."""
    from .copyout import imaging

    imaging()
    if not os.path.isfile(path):
        raise IconsError(2, "no file %s" % path)
    with drawing.flock("lock"):
        item = rq.create("add", state="working", approved="page", text=subject, style=style, n=1,
                         **{"from": "cli"})
        return fill_draft(lib, item, path)


def fill_draft(lib, item, path):
    """Cut `path` out into `drafts/<id>/1.webp` and make the request ready with one candidate."""
    from .copyout import imaging
    from .cutout import cutout, flag_of

    Image = imaging()
    rid = item["id"]
    folder = os.path.join(lib.root, "drafts", rid)
    os.makedirs(folder, exist_ok=True)
    raw = Image.open(path).convert("RGB")
    raw.save(os.path.join(folder, "1.raw.webp"), "WEBP", quality=90, method=4)
    cut, clear = cutout(raw)
    cut.save(os.path.join(folder, "1.webp"), "WEBP", quality=90, method=4)
    c = {"n": 1, "file": "drafts/%s/1.webp" % rid, "raw": "drafts/%s/1.raw.webp" % rid, "clear": round(clear, 2)}
    if flag_of(clear):
        c["flag"] = flag_of(clear)
    subject = item.get("text", "")
    name = subject if slug_of(subject) else ""
    keywords = {l: [] for l in LANGS}
    if name:
        keywords["en"] = [subject]
    item.update(state="ready", candidates=[c], suggest={"name": name, "group": "", "keywords": keywords})
    rq.put(item)
    return item
