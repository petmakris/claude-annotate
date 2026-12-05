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

from .common import (EST_USD_PER_IMAGE, HOME_FAIL, LANGS, IconsError, auto_approved, config, expand, now, stamp,
                     state_dir)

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


# --- the ledger -------------------------------------------------------------------------------------------

def ledger_path():
    return os.path.join(state_dir(), "spend.jsonl")


def ledger(month=None, day=None):
    rows = []
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                ts = row.get("ts", "")
                if day and not ts.startswith(day):
                    continue
                if month and not ts.startswith(month):
                    continue
                rows.append(row)
    except OSError:
        pass
    return rows


def append(row):
    row.setdefault("ts", stamp())
    with open(ledger_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def today():
    return now().strftime("%Y-%m-%d")


def used_today(source=None):
    rows = ledger(day=today())
    return sum(int(r.get("images", 0)) for r in rows if source is None or r.get("from") == source)


def reserve(request, images, source, style, cfg=None, backend="gemini"):
    """Count `images` against today's caps before any call; refuses past either cap (exit 5).

    A `fake` draw (the free test stand-in, `fake.py`) counts against the caps too, at no cost."""
    cfg = cfg or config()
    with flock("ledger.lock"):
        day_used = used_today()
        src_used = used_today(source)
        cap, from_cap = int(cfg["daily_cap"]), int(cfg["from_cap"])
        if day_used + images > cap:
            raise IconsError(HOME_FAIL, "%d of %d images used today. The cap changes only in config.json." % (day_used, cap))
        # The page is the owner pressing Draw; the per-source cap guards against a stuck tool (design 9.4).
        if source != "page" and src_used + images > from_cap:
            raise IconsError(HOME_FAIL, "%s used %d of %d images today (per-source limit)." % (source, src_used, from_cap))
        return append({"kind": "reserve", "request": request, "from": source, "style": style, "n": images,
                       "images": images, "retries": 0, "text_calls": 0, "usage": None,
                       "est_usd": 0 if backend == "fake" else round(images * EST_USD_PER_IMAGE, 4), "blocked": 0,
                       "backend": backend})


def settle(request, source, style, usage, blocked, retries, backend="gemini"):
    """The real outcome of a reserved draw; images stay counted (a failed call may still be billed)."""
    return append({"kind": "settle", "request": request, "from": source, "style": style, "images": 0,
                   "retries": retries, "text_calls": 0, "usage": usage, "est_usd": 0, "blocked": blocked,
                   "backend": backend})


def spend_rows(month=None, by="from"):
    """Totals per `from` (or per day) for `icons spend`."""
    month = month or now().strftime("%Y-%m")
    out = {}
    for r in ledger(month=month):
        key = r.get(by) or "?"
        t = out.setdefault(key, {"images": 0, "retries": 0, "text_calls": 0, "est_usd": 0.0})
        t["images"] += int(r.get("images", 0))
        t["retries"] += int(r.get("retries", 0))
        t["text_calls"] += int(r.get("text_calls", 0))
        t["est_usd"] += float(r.get("est_usd", 0) or 0)
    return month, out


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
    """One image call failed; `billed` when Gemini may still charge for it (a safety block)."""

    def __init__(self, reason, billed=False, retries=0):
        super().__init__(reason)
        self.reason, self.billed, self.retries = reason, billed, retries


def _post(url, body, key, timeout=TIMEOUT_S):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def call(url, body, key, post=_post, sleep=time.sleep):
    """POST with 2 retries on 429 and 5xx (back-off 2, 4 s). Returns (answer, retries)."""
    retries = 0
    while True:
        try:
            return post(url, body, key), retries
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode(errors="replace"))["error"]["message"].split("\n")[0]
            except (ValueError, KeyError, TypeError, OSError):
                pass
            if (e.code == 429 or e.code >= 500) and retries < RETRIES:
                retries += 1
                sleep(2 ** retries)
                continue
            raise CellFailed("Gemini said %d: %s" % (e.code, detail or e.reason), retries=retries)
        except (urllib.error.URLError, OSError) as e:
            if retries < RETRIES:
                retries += 1
                sleep(2 ** retries)
                continue
            raise CellFailed("cannot reach Gemini: %s" % getattr(e, "reason", e), retries=retries)


def image_call(key, model, prompt, refs, post=_post, sleep=time.sleep):
    """One drawing: reference pictures first, then the prompt. Returns (image bytes, usage, retries)."""
    parts = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}} for data, mime in refs]
    parts.append({"text": prompt})
    body = {"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["IMAGE"]}}
    data, retries = call(GEMINI_URL % model, body, key, post=post, sleep=sleep)
    cand = (data.get("candidates") or [{}])[0]
    reason = cand.get("finishReason", "STOP")
    for part in (cand.get("content") or {}).get("parts", []):
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and reason == "STOP":
            return base64.b64decode(inline["data"]), data.get("usageMetadata"), retries
    raise CellFailed("blocked by Gemini: %s" % (reason if reason != "STOP" else "no picture in the answer"),
                     billed=True, retries=retries)


NAME_PROMPT = ("Name a picture for an icon library. The picture shows: {subject}\n"
               "Answer JSON only: {{\"name\": \"<short English name, 1 to 3 words, no brand>\", "
               "\"group\": \"<one English word for its group>\", \"keywords\": {{\"en\": [..], \"el\": [..], "
               "\"es\": [..], \"fr\": [..], \"it\": [..]}}}} with 4 to 8 keywords per language, the words "
               "people would type to find it.")


def text_call(key, subject, post=_post, sleep=time.sleep):
    """Name, group and keywords in five languages; one retry (design 9.5 item 7). None when it still fails."""
    body = {"contents": [{"parts": [{"text": NAME_PROMPT.format(subject=subject)}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    for _ in range(2):
        try:
            data, _r = call(GEMINI_URL % TEXT_MODEL, body, key, post=post, sleep=sleep)
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            got = json.loads(text)
            kws = got.get("keywords") or {}
            if got.get("name") and all(kws.get(l) for l in LANGS):
                return {"name": str(got["name"]), "group": str(got.get("group", "")),
                        "keywords": {l: [str(w) for w in kws[l]][:12] for l in LANGS}}
        except (CellFailed, KeyError, IndexError, ValueError, TypeError):
            continue
    return None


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


def draw_cells(key, style, prompt, refs, n, image=image_call):
    """n image calls in parallel; each result is ("ok", bytes, usage, retries) or ("failed", CellFailed)."""
    model = style.get("model", IMAGE_MODEL)
    out = [None] * n

    def one(i):
        try:
            data, usage, retries = image(key, model, prompt, refs)
            return ("ok", data, usage, retries)
        except CellFailed as e:
            return ("failed", e)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, n)) as pool:
        for i, res in enumerate(pool.map(one, range(n))):
            out[i] = res
    return out


def month_of(t=None):
    return (t or now()).strftime("%Y-%m")


def day_start():
    return datetime.datetime.combine(now().date(), datetime.time(), tzinfo=datetime.timezone.utc)
