"""Drawing: the spend ledger and its caps, the Gemini key, the Gemini calls and who may approve a spend.

Only the worker calls Gemini (design 3.3): every draw is a request it executes, one at a time under one
lock. Images are reserved in the ledger before a call, under the ledger's own `flock`, so two draws cannot
overshoot the cap by reading before either writes, and a crash leaves the reservation counted (design 9.4).

Approval (design 16.5): `page` (the Draw button), `tty` (a `y` at a real terminal), or `auto:<from>` when
`from` matches `auto_approve_from`. Anything else waits as `awaiting-approval` and spends nothing.
"""
from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import datetime
import fcntl
import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.request

from . import budget, common
from .common import HOME_FAIL, LANGS, IconsError, auto_approved, config, expand, stamp, state_dir

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
IMAGE_MODEL = "gemini-3.1-flash-image"
TEXT_MODEL = "gemini-3.1-flash-lite"
TIMEOUT_S = 180
RETRIES = 2
SUBJECT_RULE = "No brands, logos, trademarks or real people."


@contextlib.contextmanager
def flock(name, wait=None):
    """Hold `~/.local/state/icons/<name>` with flock; the OS frees it when the process dies.

    `wait` None waits as long as it takes; a number gives up after that many seconds (raises TimeoutError)."""
    path = os.path.join(state_dir(), name)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if wait is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            deadline = time.time() + wait
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() >= deadline:
                        raise TimeoutError(name)
                    time.sleep(0.2)
        yield fd
    finally:
        os.close(fd)


def hold(name):
    """Take `<state>/<name>` with flock without waiting and keep it until the fd is closed or the process ends.
    The fd is not inherited by a child (os.open sets close-on-exec). Raises TimeoutError when another holds it."""
    path = os.path.join(state_dir(), name)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise TimeoutError(name)
    return fd


# --- the ledger -------------------------------------------------------------------------------------------

def ledger_path():
    return os.path.join(state_dir(), "spend.jsonl")


def ledger():
    """(rows, problems): every readable row, and what is wrong with the file. Tolerant: Keep, the status item,
    `spend` and `doctor` read it, show the problems and never raise because of them. A problem is
    `{line, kind: damaged | torn}`; a torn last line (no newline: a crash mid-write) is not a damaged one."""
    rows, problems = [], []
    try:
        with open(ledger_path(), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return rows, problems
    lines = text.split("\n")
    ends_whole = text.endswith("\n")
    last = max((i for i, l in enumerate(lines) if l.strip()), default=-1)
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("not an object")
        except ValueError:
            torn = i == last and not ends_whole
            problems.append({"line": i + 1, "kind": "torn" if torn else "damaged"})
            continue
        rows.append(row)
    return rows, problems


def watermark():
    return common.read_json(budget.watermark_path(), {}) or {}


def month_totals(rows, tz):
    """{month: {images, usd_u}} over counted rows, by the month each row carries."""
    out = {}
    for r in rows:
        if not budget.counted(r):
            continue
        _, month = budget.row_periods(r, tz)
        t = out.setdefault(month, {"images": 0, "usd_u": 0})
        t["images"] += int(r.get("images") or 0)
        t["usd_u"] += budget.row_usd_u(r)
    return out


def touch_watermark(tz=None):
    """Record the month totals just written: a ledger that later shows less was lost or cut, and is refused."""
    rows, _ = ledger()
    totals = month_totals(rows, tz or budget.tz_name())
    old = watermark()
    for month, t in totals.items():
        old[month] = {"images": t["images"], "usd_u": t["usd_u"]}
    common.write_atomic(budget.watermark_path(), json.dumps(old, sort_keys=True))


def ledger_strict(tz=None, now_=None):
    """The rows, or raises `budget.Unreadable` for what `admit` must not draw on: a damaged line in the middle,
    month totals below the watermark, or a last row stamped more than 10 minutes after the clock."""
    tz = tz or budget.tz_name()
    now_ = now_ or common.now()
    rows, problems = ledger()
    for p in problems:
        if p["kind"] == "damaged":
            raise budget.Unreadable("spend.jsonl: line %d is damaged" % p["line"])
    if rows:
        latest = max((budget.as_time(r.get("ts")) for r in rows if budget.as_time(r.get("ts"))), default=None)
        if latest is not None and latest > now_ + datetime.timedelta(minutes=budget.CLOCK_AHEAD_MIN):
            ahead = int((latest - now_).total_seconds() // 60)
            raise budget.Unreadable("clock is behind the ledger by %d min" % ahead)
    low = watermark()
    if low:
        have = month_totals(rows, tz)
        for month, w in low.items():
            t = have.get(month) or {"images": 0, "usd_u": 0}
            if t["images"] < int(w.get("images", 0)) or t["usd_u"] < int(w.get("usd_u", 0)):
                raise budget.Unreadable("spend.jsonl is shorter than its watermark (%s)" % month)
    return rows


def _heal_tail(path):
    """A last line with no newline is a torn write. A whole row only missing its newline gets one; anything else
    moves to `spend.jsonl.bad` so the next row starts on a line of its own. Returns the size to roll back to."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return 0
    if not data or data.endswith(b"\n"):
        return len(data)
    cut = data.rfind(b"\n") + 1
    tail = data[cut:]
    try:
        if not isinstance(json.loads(tail.decode("utf-8")), dict):
            raise ValueError("not an object")
        with open(path, "ab") as f:
            f.write(b"\n")
        return len(data) + 1
    except ValueError:
        with open(path + ".bad", "ab") as f:
            f.write(tail + b"\n")
        with open(path, "r+b") as f:
            f.truncate(cut)
            os.fsync(f.fileno())
        budget.event("torn-line", bytes=len(tail))
        return cut


def _append(row):
    """Write one row to the ledger and make it durable. Takes no lock: the caller holds `ledger.lock`. On any
    error the file is cut back to its size before the write, so no call is ever made without a whole row."""
    row.setdefault("ts", stamp())
    path = ledger_path()
    size = _heal_tail(path)
    line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with open(path, "ab") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    except BaseException as e:
        try:
            with open(path, "r+b") as f:
                f.truncate(size)
        except OSError:
            pass
        if isinstance(e, OSError):
            raise IconsError(HOME_FAIL, "cannot write the spend ledger (%s). Nothing was spent." % (e.strerror or e))
        raise
    try:
        touch_watermark()
    except OSError:
        pass
    return row


def append(row):
    """`_append` under `ledger.lock`: the lock `reserve` holds, so a settle or a naming row never interleaves."""
    try:
        with flock("ledger.lock", wait=10):
            return _append(row)
    except TimeoutError:
        raise IconsError(HOME_FAIL, "the spend ledger is busy (ledger.lock held for 10 s)")


def reserve(request, images, source, style, cfg=None, backend="gemini", model=None, size="1K", confirm=None, app="",
            now_=None):
    """Admit and count `images` before any call, under `ledger.lock`, through `budget.admit()`.

    Refuses with `budget.BudgetRefused` (exit 8), `budget.NeedsConfirm` (exit 9) or an `IconsError` when the
    ledger cannot be written. A `fake` draw (the free test stand-in) is only stopped by the switch and counts
    nothing. Returns the reserve row."""
    cfg = cfg or config()
    now_ = now_ or common.now()
    req = {"id": request, "n": images, "source": source, "model": model or IMAGE_MODEL, "size": size,
           "backend": backend, "style": style, "app": app}
    req.update(confirm or {})
    effects = []
    try:
        try:
            with flock("ledger.lock", wait=10):
                adm = budget.admit(req, cfg, now_, effects)
                day, month = budget.periods(now_, adm["tz"])
                est = 0 if backend == "fake" else adm["price_u"] * images
                row = _append({"ts": stamp(now_), "kind": "reserve", "request": request, "from": source, "style": style,
                               "n": images, "images": images, "retries": 0, "text_calls": 0, "usage": None,
                               "est_usd": budget.dollars(est), "blocked": 0, "backend": backend, "day": day,
                               "month": month, "level": adm["decision"]["state"], "confirmed_by": req.get("confirmed_by"),
                               "model": req["model"], "size": size, "app": app or ""})
                budget.after_reserve(adm, row, effects)
        except TimeoutError:
            raise budget.BudgetRefused("budget_unreadable", "Not drawn. The budget file cannot be read (ledger busy). "
                                       "Run icons budget repair at a terminal. Nothing was spent.")
    finally:
        budget.run_effects(effects, cfg)
    return row


def reserve_row(request):
    """The `reserve` row of a request, or None."""
    rows, _ = ledger()
    return next((r for r in rows if r.get("kind") == "reserve" and r.get("request") == request), None)


def settle(request, source, style, tries, blocked, retries, backend="gemini", entry=None):
    """The real outcome of a reserved draw. Images stay counted (a failed call may still be billed); every try is
    priced and the difference from the reserved price is `adj_usd`, which can be negative."""
    reserved = reserve_row(request) or {}
    row = {"kind": "settle", "request": request, "from": source, "style": style, "images": 0, "retries": retries,
           "text_calls": 0, "usage": [t.get("usage") for t in tries or [] if t.get("usage")], "est_usd": 0,
           "blocked": blocked, "backend": backend, "day": reserved.get("day"), "month": reserved.get("month")}
    if backend != "fake" and entry is not None:
        real, measured, thoughts, rows_ = budget.price_tries(tries, entry)
        row.update(adj_usd=budget.dollars(real - budget.usd_u(reserved.get("est_usd") or 0)), measured=measured,
                   thoughts=thoughts, tries=rows_)
    else:
        row.update(adj_usd=0, measured=False, thoughts=0, tries=[])
    return append(row)


def text_row(request, source, style, backend, tries, entry, model):
    """The naming call's row: its cost from its usage (0 for fake)."""
    reserved = reserve_row(request) or {}
    usd, measured = 0, False
    if backend != "fake" and entry is not None:
        usd, measured, _, _ = budget.price_tries(tries, entry, kind="text")
    return append({"kind": "text", "request": request, "from": source, "style": style, "images": 0, "retries": 0,
                   "text_calls": 1, "usage": None, "est_usd": 0, "blocked": 0, "backend": backend,
                   "day": reserved.get("day"), "month": reserved.get("month"), "usd": budget.dollars(usd),
                   "measured": measured, "model": model})


# --- approval ---------------------------------------------------------------------------------------------

def approval(source, tty_yes=False, cfg=None):
    """`page`, `tty`, `auto:<from>` or None (the request waits for a person)."""
    if source == "page":
        return "page"
    if tty_yes:
        return "tty"
    if auto_approved(source, cfg):
        return "auto:%s" % source
    return None


def approved_ok(item, cfg=None):
    """The worker's own check before it spends: a stored `auto:<from>` must still match the config."""
    a = item.get("approved") or ""
    if a in ("page", "tty"):
        return True
    if a.startswith("auto:"):
        return a[5:] == item.get("from") and auto_approved(item.get("from"), cfg)
    return False


# --- the key and Gemini -----------------------------------------------------------------------------------

def api_key(cfg=None):
    """`$GEMINI_API_KEY`, else the output of config's `key_command`, else exit 5 with the fix."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    cfg = cfg or config()
    cmd = cfg.get("key_command") or ""
    if cmd:
        argv = shlex.split(cmd)
        argv[0] = expand(argv[0])
        try:
            res = subprocess.run(argv, capture_output=True, text=True, timeout=60)
            key = res.stdout.strip() if res.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            key = ""
    if not key:
        raise IconsError(HOME_FAIL, "no Gemini key on this machine (config.json key_command%s). Drawing is off."
                         % ("" if cmd else " is not set"))
    return key


class CellFailed(Exception):
    """One image call failed; `billed` when Gemini may still charge for it (a safety block). `tries` lists every
    try with its class and usage, `usage` is the block's own `usageMetadata`."""

    def __init__(self, reason, billed=False, retries=0, usage=None, tries=None):
        super().__init__(reason)
        self.reason, self.billed, self.retries = reason, billed, retries
        self.usage = usage
        self.tries = tries if tries is not None else []


def _post(url, body, key, timeout=TIMEOUT_S):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _class_of_http(code):
    return "429" if code == 429 else ("5xx" if code >= 500 else "4xx")


def _class_of_error(e):
    reason = getattr(e, "reason", e)
    if isinstance(e, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
        return "timeout"
    return "network"


def call(url, body, key, post=_post, sleep=time.sleep):
    """POST with 2 retries on 429 and 5xx, a timeout or a network failure (back-off 2, 4 s). Returns
    (answer, tries): every try with its class (`ok`, `429`, `5xx`, `4xx`, `timeout`, `network`) and, for the
    last, the answer's usage. A failure raises CellFailed carrying the tries."""
    tries = []
    while True:
        try:
            data = post(url, body, key)
            tries.append({"class": "ok", "usage": data.get("usageMetadata") if isinstance(data, dict) else None})
            return data, tries
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode(errors="replace"))["error"]["message"].split("\n")[0]
            except (ValueError, KeyError, TypeError, OSError):
                pass
            tries.append({"class": _class_of_http(e.code), "usage": None})
            if (e.code == 429 or e.code >= 500) and len(tries) <= RETRIES:
                sleep(2 ** len(tries))
                continue
            raise CellFailed("Gemini said %d: %s" % (e.code, detail or e.reason), retries=len(tries) - 1, tries=tries)
        except (urllib.error.URLError, OSError) as e:
            tries.append({"class": _class_of_error(e), "usage": None})
            if len(tries) <= RETRIES:
                sleep(2 ** len(tries))
                continue
            raise CellFailed("cannot reach Gemini: %s" % getattr(e, "reason", e), retries=len(tries) - 1, tries=tries)


def image_call(key, model, prompt, refs, post=_post, sleep=time.sleep, size=None):
    """One drawing: reference pictures first, then the prompt. Returns (image bytes, tries).

    The body pins `imageConfig.imageSize` (1K) even though it is the documented default, so a default changed at
    Google cannot raise the price unseen."""
    parts = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}} for data, mime in refs]
    parts.append({"text": prompt})
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"imageSize": size or "1K"}}}
    data, tries = call(GEMINI_URL % model, body, key, post=post, sleep=sleep)
    cand = (data.get("candidates") or [{}])[0]
    reason = cand.get("finishReason", "STOP")
    for part in (cand.get("content") or {}).get("parts", []):
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and reason == "STOP":
            return base64.b64decode(inline["data"]), tries
    tries[-1] = dict(tries[-1], **{"class": "blocked"})
    raise CellFailed("blocked by Gemini: %s" % (reason if reason != "STOP" else "no picture in the answer"),
                     billed=True, retries=len(tries) - 1, usage=data.get("usageMetadata"), tries=tries)


NAME_PROMPT = ("Name a picture for an icon library. The picture shows: {subject}\n"
               "Answer JSON only: {{\"name\": \"<short English name, 1 to 3 words, no brand>\", "
               "\"group\": \"<one English word for its group>\", \"keywords\": {{\"en\": [..], \"el\": [..], "
               "\"es\": [..], \"fr\": [..], \"it\": [..]}}}} with 4 to 8 keywords per language, the words "
               "people would type to find it.")


def text_call(key, subject, post=_post, sleep=time.sleep):
    """Name, group and keywords in five languages; one retry (design 9.5 item 7). Returns (result, tries): the
    result is None when it still fails, `tries` every call it made with its class and usage."""
    body = {"contents": [{"parts": [{"text": NAME_PROMPT.format(subject=subject)}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    tries = []
    for _ in range(2):
        try:
            data, got = call(GEMINI_URL % TEXT_MODEL, body, key, post=post, sleep=sleep)
            tries += got
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
            kws = parsed.get("keywords") or {}
            if parsed.get("name") and all(kws.get(l) for l in LANGS):
                return {"name": str(parsed["name"]), "group": str(parsed.get("group", "")),
                        "keywords": {l: [str(w) for w in kws[l]][:12] for l in LANGS}}, tries
        except CellFailed as e:
            tries += e.tries
        except (KeyError, IndexError, ValueError, TypeError):
            continue
    return None, tries


def keywords_complete(keywords):
    """Keep needs at least one keyword in every language (design S5)."""
    return all((keywords or {}).get(l) for l in LANGS)


def style_of(lib, name):
    """`styles/<name>/style.json` of the library: the only copy of a prompt (design 9.1)."""
    path = os.path.join(lib.root, "styles", name, "style.json")
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        raise IconsError(HOME_FAIL, "the library has no style %s (styles/%s/style.json)" % (name, name))
    st["dir"] = os.path.dirname(path)
    return st


def prompt_of(style, subject, note=None):
    text = style["template"].replace("{subject}", subject)
    if SUBJECT_RULE not in text:
        text = text.rstrip() + " " + SUBJECT_RULE
    if note:
        text += " Change from the reference: " + note
    return text


def draw_cells(key, style, prompt, refs, n, image=image_call, size="1K"):
    """n image calls in parallel; each result is ("ok", bytes, tries) or ("failed", CellFailed)."""
    model = style.get("model", IMAGE_MODEL)
    out = [None] * n

    def one(i):
        try:
            data, tries = image(key, model, prompt, refs, size=size) if image is image_call else \
                image(key, model, prompt, refs)
            return ("ok", data, tries)
        except CellFailed as e:
            return ("failed", e)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, n)) as pool:
        for i, res in enumerate(pool.map(one, range(n))):
            out[i] = res
    return out
