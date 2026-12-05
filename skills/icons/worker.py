"""The worker (`icons worker`): the one process on home that calls Gemini and writes the library (design 3.3, 8).

It binds no port. It holds the session's stream and acts on `item-changed` for `req-*` and `ans-*`:
a queued draw, an approval, a pick, a Keep, a discard, a redo, a retire or a restore. One request at a
time, oldest first, under the lock Keep and the importers also take.

One check stands in front of every Gemini call: `drawing.reserve()` runs `budget.admit()` under the ledger
lock. A second thread, the control thread, answers the page's budget items (pause, resume, set, extend,
ask-every-time, refresh) at once, even while a draw runs; it uses only `budget.lock` and files.

On start, the recovery: a request left `working` with no candidates goes back to `queued` unless it had already
been billed (then it fails: "billed, press Redo", never repeated by itself), one with candidates becomes
`failed` (still keepable); old requests expire or are archived and deleted; an unpushed commit is pushed
again; the startup repair decides whether Keeps may run. Each step leaves the worker's state in the `status`
item the page's header reads.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import threading
import time

from . import budget, budget_ops, budget_report, common, daemon, drawing, fake, keep as keeping, requests as rq
from .common import HOME_FAIL, LANGS, OK, PROTO, IconsError, config, slug_of, stamp, state_dir
from .library import Library

STATUS = "status"
BILLED_TEXT = "worker restarted during a paid draw; billed, press Redo"
CONFIRM_FIELDS = {"confirmed_at": None, "confirmed_by": None, "seen": None}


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


def is_budget_item(body):
    return isinstance(body, dict) and body.get("action") == "budget"


class Worker:
    def __init__(self, lib, cfg=None, image=None, text=None, key=None):
        self.lib = lib
        self._fixed_cfg = cfg
        self.image = image or drawing.image_call
        self.text = text or drawing.text_call
        self._key = key
        self.handled = {}
        try:
            self.handled = json.load(open(_answers_path(), encoding="utf-8"))
        except (OSError, ValueError):
            self.handled = {}
        self.keep_problems = []
        self._hlock = threading.Lock()
        self._status_lock = threading.Lock()
        self._lockfd = None
        self._stop = threading.Event()

    @property
    def cfg(self):
        """This machine's settings read afresh each time: a change of `draw.backend` or a ceiling needs no restart."""
        return self._fixed_cfg if self._fixed_cfg is not None else config()

    # --- state ----------------------------------------------------------------------------------------

    def key(self):
        return self._key or drawing.api_key(self.cfg)

    def backend(self):
        """`fake` (the free test stand-in) or `gemini`, from the config as it is now; an injected key counts as a
        known key."""
        return fake.backend(self.cfg, self._key)

    def key_state(self):
        if self._key or os.environ.get("GEMINI_API_KEY"):
            return "ok"
        return "ok" if self.cfg.get("key_command") else "missing"

    def request_of(self, item, backend=None):
        """The budget's view of a request item: how many, from whom, which model at which size, on which backend."""
        model, size = drawing.IMAGE_MODEL, "1K"
        try:
            style = drawing.style_of(self.lib, item.get("style") or "clay")
            model, size = style.get("model", drawing.IMAGE_MODEL), style.get("size", "1K")
        except IconsError:
            pass
        b, _ = budget.try_load()
        per = b["per_request_images"] if b else 4
        return {"id": item.get("id"), "n": max(1, min(per, int(item.get("n") or 4))), "source": item.get("from") or "cli",
                "model": model, "size": size, "backend": backend or ("fake" if item.get("backend") == "fake" else self.backend()),
                "app": item.get("for") or ""}

    def write_status(self, alive=True):
        """The `status` item the page's header and banners read (design S1, S8). Never raises on a bad ledger."""
        import socket
        from .cli import page_hash

        with self._status_lock:
            b = daemon.backend()
            reqs = rq.all_requests()
            dirty = self.lib.dirty()
            hours = keeping.unpushed_hours(self.lib)
            backend = self.backend()
            status = {"version": self.lib.version(), "home": self.cfg.get("home_label") or socket.gethostname().split(".")[0],
                      "worker": bool(alive), "pid": os.getpid() if alive else None, "at": stamp(),
                      "key": self.key_state() == "ok", "draw": backend, "backend": backend,
                      "dirty": bool(dirty) or bool(self.keep_problems), "dirty_lines": (dirty or self.keep_problems)[:10],
                      "unpushed": {"count": self.lib.unpushed(), "hours": round(hours, 1)},
                      "unpushed_alert_hours": float(self.cfg["unpushed_alert_hours"]),
                      "page_hash": page_hash(os.path.join(state_dir(), "page")),
                      "measured": False, "per_image": None,
                      "awaiting": sorted(r for r, v in reqs.items() if v.get("state") == "awaiting-approval"),
                      "waiting": sorted(r for r, v in reqs.items() if v.get("state") == "queued")}
            status.update(self._budget_status(backend, b))
            b.put(STATUS, status)
            return status

    def _budget_status(self, backend, daemon_backend):
        """The `budget` block (the decision for a default request), the rollup `stats` and the numbers the page
        always read. A failure is a field of its own, never an exception."""
        out = {}
        try:
            roll = budget_report.rollup()
            block = budget.preview({"n": 4, "source": "page", "backend": backend, "model": drawing.IMAGE_MODEL,
                                    "size": "1K"}, self.cfg, measured=roll.get("price"))
            pending = False
            for anchor, body in daemon_backend.items().items():
                if anchor.startswith("ans-") and is_budget_item(body) and body.get("op") == "pause" and \
                        self.handled.get(anchor) != _digest(body):
                    pending = True
            block["switch"]["requested"] = pending
            out.update(budget=block, stats=roll, month_usd=roll["month"]["usd"], month_images=roll["month"]["images"],
                       today=block["used"]["day_images"], cap=block["caps"]["day_images"])
        except Exception as e:  # the header must still draw
            out.update(budget={"state": "unreadable", "code": "budget_unreadable", "text": "status: %s" % e,
                               "problems": [str(e)]}, today=0, cap=0, month_images=0, month_usd=0)
        return out

    def save_handled(self):
        from .common import write_atomic
        with self._hlock:
            write_atomic(_answers_path(), json.dumps(self.handled))

    def mark_handled(self, anchor, digest):
        with self._hlock:
            self.handled[anchor] = digest
        self.save_handled()

    def is_handled(self, anchor, digest):
        with self._hlock:
            return self.handled.get(anchor) == digest

    # --- start ----------------------------------------------------------------------------------------

    def recover(self, t=None):
        """The start-up recovery of design 8; returns what it changed, for the log and the tests.

        A draw cut off after it was reserved on the paid backend is never started again by itself: it fails as
        billed and a person presses Redo. Spend can be overstated by a crash, never repeated."""
        changed = []
        b = daemon.backend()
        rows, _ = drawing.ledger()
        paid = {r.get("request") for r in rows if r.get("kind") == "reserve" and budget.counted(r)}
        for rid, item in sorted(rq.all_requests().items()):
            state = item.get("state")
            if state == "working":
                drawn = [c for c in item.get("candidates") or [] if c.get("file")]
                if drawn:
                    item.update(state="failed", error="worker restarted: kept the %d pictures drawn" % len(drawn))
                elif rid in paid:
                    item.update(state="failed", error=BILLED_TEXT, code=None)
                    budget.event("recover-billed", request=rid)
                    budget.push("recover:%s" % rid, "Icons: a draw was cut off by a restart and billed. Not repeated. "
                                "Redo on the page.", priority="high", tab="requests", cfg=self.cfg)
                else:
                    item.update(state="queued", error="worker restarted: asked again", **CONFIRM_FIELDS)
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

    def lock_for_life(self):
        """The single-instance guard: `worker.lock` held until this process ends (its fd is not inherited by any
        child). A second worker exits."""
        try:
            self._lockfd = drawing.hold("worker.lock")
        except TimeoutError:
            raise IconsError(HOME_FAIL, "worker already runs")

    def release_lock(self):
        if self._lockfd is not None:
            try:
                os.close(self._lockfd)
            except OSError:
                pass
            self._lockfd = None

    def start(self):
        self.lock_for_life()
        with open(pid_path(), "w") as f:
            f.write(str(os.getpid()))
        budget_ops.seed(self.cfg)
        self.recover()
        if self.lib.unpushed():
            keeping.push(self.lib)
        with drawing.flock("lock"):
            self.keep_problems = keeping.repair(self.lib)
        self.write_status()

    # --- one pass -------------------------------------------------------------------------------------

    def _scan_answers(self):
        """Act on every answer not handled yet (the page's budget items go to the control thread). The digest is
        stored after the action is applied, so a crash between the two repeats an idempotent action, never loses
        one."""
        did = []
        items = daemon.backend().items()
        for anchor in sorted(a for a in items if a.startswith("ans-")):
            body = items[anchor]
            if not isinstance(body, dict) or (is_budget_item(body) and body.get("op") not in ("confirm", "cancel")):
                continue
            d = _digest(body)
            if self.is_handled(anchor, d):
                continue
            try:
                did.append(self.answer(anchor[4:], body))
            except IconsError as e:
                rid = anchor[4:]
                try:
                    rq.update(rid, error=e.message)
                except IconsError:
                    pass
                did.append((rid, "error", e.message))
            self.mark_handled(anchor, d)
        return did

    def handle_all(self):
        """Act on every unhandled answer, then run the queued draws oldest first, looking at the answers again
        between two draws so a Pause or a Discard reaches the next one."""
        did = self._scan_answers()
        while True:
            queued = sorted((v.get("created", ""), r, v.get("kind")) for r, v in rq.all_requests().items()
                            if v.get("state") == "queued" and v.get("kind") in ("draw", "add"))
            if not queued:
                break
            _, rid, kind = queued[0]
            did.append(self.draw(rid) if kind == "draw" else self.add(rid))
            did += self._scan_answers()
            if self.lib.unpushed():
                keeping.push(self.lib)
            self.write_status()
        if did:
            if self.lib.unpushed():
                keeping.push(self.lib)
            self.write_status()
        return did

    # --- the control thread ---------------------------------------------------------------------------

    def control_pass(self):
        """Apply every unhandled budget item the page wrote (pause, resume, set, extend, ask-every-time, refresh)."""
        did = []
        items = daemon.backend().items()
        for anchor in sorted(a for a in items if a.startswith("ans-")):
            body = items[anchor]
            if not is_budget_item(body) or body.get("op") in ("confirm", "cancel"):
                continue
            d = _digest(body)
            if self.is_handled(anchor, d):
                continue
            did.append(self._budget_item(anchor[4:], body))
            self.mark_handled(anchor, d)
        if did:
            try:
                self.write_status()
            except Exception as e:  # a status that cannot be written must not kill the thread
                print("icons worker: status: %s" % e, file=sys.stderr)
        return did

    def _budget_item(self, rid, body):
        op, args = body.get("op"), body.get("args") or {}
        result, code, error, state = None, None, None, "ready"
        try:
            result = budget_ops.perform(op, args, {"source": "page", "person": True}, self.cfg, at=body.get("at"))
        except IconsError as e:
            state, error, code = "failed", e.message, (e.data or {}).get("code")
        except Exception as e:  # never leave the page waiting on an item
            state, error, code = "failed", "%s" % e, "budget_invalid"
        self._budget_result(rid, state, result, code, error)
        return (rid, "budget-%s" % op, state)

    def _budget_result(self, rid, state, result, code, error):
        daemon.backend().put(rq.req_anchor(rid), {"id": rid, "proto": PROTO, "kind": "budget", "state": state,
                                                   "result": result, "code": code, "error": error, "created": stamp()})

    def run_control(self):
        """The control thread's loop: its own event stream, only the budget items, until the worker stops."""
        attempt = 0
        b = daemon.backend()
        try:
            self.control_pass()
        except Exception as e:
            print("icons worker: control: %s" % e, file=sys.stderr)
        while not self._stop.is_set():
            try:
                for name, data in b.events(3600):
                    attempt = 0
                    anchor = (data or {}).get("anchor", "")
                    if name == "item-changed" and anchor.startswith("ans-"):
                        self.control_pass()
                    if self._stop.is_set():
                        return
            except Exception as e:
                pause = daemon.BACKOFF[min(attempt, len(daemon.BACKOFF) - 1)]
                attempt += 1
                print("icons worker: control stream dropped (%s); again in %d s" % (str(e).splitlines()[0] if str(e) else type(e).__name__, pause),
                      file=sys.stderr)
                self._stop.wait(pause)
                try:
                    self.control_pass()
                except Exception as e2:
                    print("icons worker: control: %s" % e2, file=sys.stderr)

    def answer(self, rid, ans):
        action = ans.get("action")
        if action in ("retire", "restore"):
            from .upkeep import retire, restore
            ref = ans.get("ref")
            res = retire(self.lib, ref, ans.get("replace_with")) if action == "retire" else restore(self.lib, ref)
            return (rid, action, res)
        if action == "budget":
            return self._confirm_or_cancel(rid, ans)
        item = rq.get(rid)
        if action == "approve":
            if item.get("state") != "awaiting-approval":
                return (rid, "approve", "not awaiting approval")
            item.update(approved="page", state="queued", needs=None)
            item.update(self._yes_for(item))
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
            # A redo draws on whichever backend is chosen now and is judged under the parent request's source;
            # it passes the "same drawing is running" check because a person asked for it again.
            new = rq.create("draw", state="queued", approved="page", text=item.get("text"), style=item.get("style"),
                            n=item.get("n", 4), refs=item.get("refs") or [], ref_files=[cand["file"]] if cand else [],
                            note=ans.get("note"), parent=rid, redo=True, **{"from": item.get("from") or "page",
                                                                            "for": item.get("for")})
            return (rid, "redo", new["id"])
        return (rid, "unknown action %s" % action)

    def _yes_for(self, item):
        """A press of Approve (or Confirm) at the confirm level is the person's yes, bound to the numbers they saw."""
        block = budget.preview(self.request_of(item), self.cfg)
        if block["state"] == "confirm":
            return {"confirmed_at": stamp(), "confirmed_by": "page", "seen": budget.seen_of(block)}
        return dict(CONFIRM_FIELDS)

    def _confirm_or_cancel(self, rid, ans):
        """The page's `confirm` and `cancel` items name a parked request; the answer is a `req-<id>` result."""
        op, args = ans.get("op"), ans.get("args") or {}
        target = args.get("request")
        state, code, error, result = "ready", None, None, None
        try:
            item = rq.get(target)
            if item.get("state") != "awaiting-approval":
                raise IconsError(2, "%s is %s, not waiting" % (target, item.get("state")), {"code": "budget_invalid"})
            if op == "confirm":
                item.update(approved="page", state="queued", needs=None)
                item.update(self._yes_for(item))
                result = {"request": target, "state": "queued"}
            else:
                item.update(state="withdrawn", needs=None)
                self._drop_drafts(target)
                result = {"request": target, "state": "withdrawn"}
            rq.put(item)
        except IconsError as e:
            state, error, code = "failed", e.message, (e.data or {}).get("code") or "budget_invalid"
        self._budget_result(rid, state, result, code, error)
        return (rid, "budget-%s" % op, state)

    def _drop_drafts(self, rid):
        shutil.rmtree(os.path.join(self.lib.root, "drafts", rid), ignore_errors=True)

    def _duplicate_of(self, item):
        """The id of an older request for the same drawing (text, style, source) still queued, working or waiting;
        a redo skips the check."""
        if item.get("redo"):
            return None
        mine = (item.get("created", ""), item["id"])
        for rid, other in rq.all_requests().items():
            if rid == item["id"] or other.get("kind") != "draw":
                continue
            if other.get("state") not in ("queued", "working", "awaiting-approval"):
                continue
            if (other.get("text"), other.get("style"), other.get("from")) != (item.get("text"), item.get("style"), item.get("from")):
                continue
            if (other.get("created", ""), rid) < mine:
                return rid
        return None

    def _fail(self, item, err):
        """A request that the budget (or the key, or the ledger) refused: failed, with its code and decision."""
        data = err.data or {}
        item.update(state="failed", error=err.message, code=data.get("code"), budget=data.get("budget"), needs=None)
        rq.put(item)
        return (item["id"], "failed", err.message)

    def draw(self, rid):
        """Execute one queued draw. Spends only for an approved request (design 16.5), in this order: the request
        is read again and must still be queued; the switch; the backend from the config as it is now; the style's
        model and size and their price; the key; then `reserve`, which is the budget's one check."""
        item = rq.get(rid)
        if item.get("state") != "queued":
            return (rid, "skipped", item.get("state"))
        if not drawing.approved_ok(item, self.cfg):
            item.update(state="awaiting-approval", needs="approval")
            rq.put(item)
            return (rid, "awaiting-approval")
        source = item.get("from") or "cli"
        style_name = item.get("style") or "clay"
        with drawing.flock("lock"):
            item = rq.get(rid)
            if item.get("state") != "queued":
                return (rid, "skipped", item.get("state"))
            try:
                backend = "fake" if item.get("backend") == "fake" else self.backend()
                req = self.request_of(item, backend)
                n = req["n"]
                dup = self._duplicate_of(item)
                if dup:
                    block = budget.preview(req, self.cfg, duplicate_id=dup)
                    raise budget.BudgetRefused("duplicate_in_flight", block["text"], block)
                # The switch and the budget file and the price come before the key: a paused worker never
                # reads the vault.
                early = budget.preview(req, self.cfg)
                if early["state"] in ("off", "unreadable", "unpriced"):
                    raise budget.BudgetRefused(early["code"], early["text"], early)
                style = drawing.style_of(self.lib, style_name)
                # The fake backend never asks for a key: it reads no vault and calls no network.
                key = self.key() if backend != fake.FAKE else None
                confirm = {k: item.get(k) for k in ("confirmed_at", "confirmed_by", "seen")}
                drawing.reserve(rid, n, source, style_name, self.cfg, backend=backend, model=req["model"],
                                size=req["size"], confirm=confirm, app=req["app"])
            except budget.NeedsConfirm as e:
                item.update(state="awaiting-approval", needs="confirm", error=None, budget=(e.data or {}).get("budget"),
                            code=None, **CONFIRM_FIELDS)
                rq.put(item)
                self._announce_waiting(item, e.data and e.data.get("budget"))
                return (rid, "awaiting-approval", "confirm")
            except IconsError as e:
                return self._fail(item, e)
            is_fake = backend == fake.FAKE
            item.update(state="working", started=stamp(), candidates=[{"n": i + 1} for i in range(n)],
                        backend=backend, model=fake.MODEL if is_fake else req["model"], needs=None, code=None,
                        error=None)
            rq.put(item)
            prompt = drawing.prompt_of(style, item.get("text", ""), item.get("note"))
            item["prompt"] = prompt
            bud, _ = budget.try_load()
            if is_fake:
                try:
                    cells = fake.cells(self.lib, style_name, style, item.get("text", ""), n)
                except (IconsError, OSError) as e:
                    cells = [("failed", drawing.CellFailed("test drawing: %s" % getattr(e, "message", e)))] * n
            else:
                refs = self._references(item, style)
                cells = drawing.draw_cells(key, style, prompt, refs, n, image=self.image, size=req["size"])
            cands, tries, blocked, retries = self._save_cells(rid, cells)
            if is_fake:
                for c in cands:
                    c["fake"] = True
            entry = None if is_fake else budget.price_entry(bud, req["model"], req["size"])
            try:
                drawing.settle(rid, source, style_name, tries, blocked, retries, backend=backend, entry=entry)
            except IconsError as e:
                budget.event("settle-lost", request=rid, error=e.message)
            if is_fake:
                try:
                    suggest = fake.suggest(self.lib, item.get("text", ""), style_name)
                except IconsError:
                    suggest = None
                text_tries = []
            else:
                suggest, text_tries = self.text(key, item.get("text", ""))
            try:
                drawing.text_row(rid, source, style_name, backend, text_tries,
                                 None if is_fake else budget.text_entry(bud, drawing.TEXT_MODEL), drawing.TEXT_MODEL)
            except IconsError as e:
                budget.event("settle-lost", request=rid, error=e.message)
            if not is_fake:
                self._after_settle()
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

    def _announce_waiting(self, item, block):
        """A push for a request that waits for a person's yes, when its source is not one that auto-approves."""
        if item.get("from") in (self.cfg.get("auto_approve_from") or []):
            return
        n = item.get("n") or 4
        est = (block or {}).get("request", {}).get("est_usd")
        budget.push("waits:%s" % item["id"], "Icons: a session waits for your yes (%d images, about $%.2f)." % (
            n, est if est is not None else 0), tab="requests", cfg=self.cfg)

    def _after_settle(self):
        """A settle that carried a limit past its cap says so once per period (the retries billed more than
        reserved)."""
        try:
            s = budget.situate({"n": 1, "source": "page", "backend": "gemini"}, self.cfg)
            for lim, used, cap in budget.over_caps(s):
                period = budget.periods(s["now"], s["tz"])[1 if lim.startswith("month") else 0]
                budget.event("settle-over", limit=lim, used=used, cap=cap)
                budget.push("settle-over:%s:%s" % (period, lim), "Icons: %s %s of %s after retries." % (
                    budget.NAMES[lim].lower(), budget._fmt(lim, used), budget._fmt(lim, cap)), priority="high", cfg=self.cfg)
        except Exception as e:
            budget.event("effect-failed", effect="settle-over", error=str(e)[:200])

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
        cands, tries, blocked, retries = [], [], 0, 0
        for i, res in enumerate(cells):
            n = i + 1
            if res[0] == "ok":
                _, data, got = res
                retries += max(0, len(got) - 1)
                tries += got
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
                tries += err.tries
                blocked += 1 if err.billed else 0
                cands.append({"n": n, "error": err.reason, "billed": err.billed})
        return cands, tries, blocked, retries

    # --- the loop -------------------------------------------------------------------------------------

    def run(self, once=False):
        try:
            self.start()
            self.handle_all()
            if once:
                return OK
            threading.Thread(target=self.run_control, name="icons-control", daemon=True).start()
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
        finally:
            self._stop.set()
            self.release_lock()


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
