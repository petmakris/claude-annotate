"""The icons budget: one check, `admit()`, before any Gemini call (design: `contract/budget-contract.md`).

`decide()` is pure: caps, totals, a request and the situation go in, one decision comes out, in the shape and
words `contract/budget-golden.json` pins. Everything else here reads or writes files around it: the budget
file, the switch, the ledger totals, the audit log and the phone pushes.

Money is whole micro-dollars (1 USD = 1,000,000) wherever a limit is compared, so an edge is exact. The
ledger and `budget.json` write dollars; `usd_u()` and `dollars()` convert at the border.

Locks, always in this order and never held across a prompt, a network call or a sleep:
`lock`, then `ledger.lock`, then `budget.lock` (`drawing.flock`).
"""
from __future__ import annotations

import copy
import datetime
import json
import os
import re
import shutil

from . import common
from .common import BUDGET_REFUSED, NEEDS_PERSON, NEEDS_YES, IconsError, config, config_dir, read_json, stamp, state_dir

MICRO = 1_000_000
FILE_V = 1
YES_MINUTES = 15            # a yes is bound to what was seen and expires after this long
CLOCK_AHEAD_MIN = 10        # a ledger row this far ahead of the clock means the clock went back
DEFAULT_TZ = "Europe/Zurich"
LEVELS = {"ok": 0, "warn": 1, "confirm": 2, "blocked": 3}
SEQ = ["burst", "day.images", "day.usd", "month.images", "month.usd"]
NAMES = {"burst": "Burst", "day.images": "Day images", "day.usd": "Day dollars", "month.images": "Month images",
         "month.usd": "Month dollars"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# What a limit is held to while the key shares a project with another app (no Google-side backstop yet).
HELD = {"burst_images": 16, "day_images": 40, "day_usd_u": 3_000_000, "month_images": 400, "month_usd_u": 25_000_000}

IMAGE_MODEL = "gemini-3.1-flash-image"
TEXT_MODEL = "gemini-3.1-flash-lite"


def _entry(in_m, img_m, text_m, tokens, fallback):
    return {"in_per_m": in_m, "img_out_per_m": img_m, "text_out_per_m": text_m, "img_tokens": tokens,
            "fallback_usd": fallback}


# List prices in USD (Google's price page), `icons find` and `draw --estimate` read these constants (they run
# on machines with no budget file); `budget.json` keeps the editable copy the worker decides with.
# A model that is not listed is refused as unpriced, never guessed.
DEFAULT_PRICES = {
    "as_of": "2026-12-05",
    "image_size": "1K",
    "models": {
        "gemini-3.1-flash-image": {"1K": _entry(0.50, 60.0, 3.0, 1120, 0.069)},
        "gemini-3-pro-image": {"1K": _entry(2.00, 120.0, 12.0, 1120, 0.136)},
        "gemini-2.5-flash-image": {"1K": _entry(0.30, 30.0, 2.5, 1290, 0.041)},
    },
    "text": {"gemini-3.1-flash-lite": {"in_per_m": 0.25, "text_out_per_m": 1.50, "fallback_usd": 0.0005}},
}

DEFAULT_BUDGET = {
    "v": FILE_V,
    "tz": DEFAULT_TZ,
    "limits": {"burst": {"images": 16, "minutes": 15}, "day": {"images": 40, "usd": 3.0},
               "month": {"images": 400, "usd": 25.0}},
    "per_source_day": {"default": 12},
    "per_request_images": 4,
    "warn_pct": 50,
    "confirm_pct": 70,
    "confirm_every_draw": {"on": False, "until": None},
    "price": DEFAULT_PRICES,
    "extension": {"day": None, "images": 0, "usd": 0},
    "notify": {"on": True, "topic": None, "click": None},
}


# --- money and time ------------------------------------------------------------------------------------

def usd_u(dollars):
    """Dollars (a float written in a file) to whole micro-dollars."""
    return int(round(float(dollars) * MICRO))


def dollars(u):
    return round(u / MICRO, 6)


def money(u):
    """`$14.92`: dollars and cents, half up."""
    sign = "-" if u < 0 else ""
    c = (abs(u) + 5_000) // 10_000
    return "%s$%d.%02d" % (sign, c // 100, c % 100)


def _zone(tz):
    import zoneinfo

    for name in (tz, DEFAULT_TZ):
        try:
            return zoneinfo.ZoneInfo(name or DEFAULT_TZ)
        except Exception:  # an unknown zone name, or a machine with no tz database: never a crash in a reader
            continue
    return datetime.timezone.utc


def as_time(ts):
    """A datetime (UTC, aware) from a ledger stamp or a datetime; None when it cannot be read."""
    if isinstance(ts, datetime.datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=datetime.timezone.utc)
    return common.parse_stamp(ts) if isinstance(ts, str) else None


def periods(ts, tz=DEFAULT_TZ):
    """(local day `YYYY-MM-DD`, local month `YYYY-MM`) of a UTC stamp: the one helper every reader uses."""
    t = as_time(ts)
    if t is None:
        return None, None
    local = t.astimezone(_zone(tz))
    return local.strftime("%Y-%m-%d"), local.strftime("%Y-%m")


def local_midnight(day, tz=DEFAULT_TZ):
    """The instant (UTC, aware) a local day `YYYY-MM-DD` starts."""
    y, m, d = (int(x) for x in day.split("-"))
    return datetime.datetime(y, m, d, tzinfo=_zone(tz)).astimezone(datetime.timezone.utc)


def next_day(day):
    y, m, d = (int(x) for x in day.split("-"))
    return (datetime.date(y, m, d) + datetime.timedelta(days=1)).strftime("%Y-%m-%d")


def next_month_day(day):
    y, m, _ = (int(x) for x in day.split("-"))
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return "%04d-%02d-01" % (y, m)


def fmt_local(t, tz=DEFAULT_TZ):
    """`Fri 18 Dec 00:00` in the budget's zone, English names whatever the locale."""
    local = as_time(t).astimezone(_zone(tz))
    return "%s %d %s %s" % (WEEKDAYS[local.weekday()], local.day, MONTHS[local.month - 1], local.strftime("%H:%M"))


def iso_local(t, tz=DEFAULT_TZ):
    return as_time(t).astimezone(_zone(tz)).isoformat(timespec="seconds")


def _now():
    return common.now()


# --- the pure decision ---------------------------------------------------------------------------------

def _pct(after, cap):
    if cap:
        return after * 100 // cap
    return 0 if after == 0 else 10_000


def _effective_caps(b, now_day):
    """Caps after today's extension, clipped to the ceiling; the ceiling is held at the defaults while the key
    has no project of its own."""
    lim, ceil, ext = b["limits"], dict(b["ceiling"]), b["extension"]
    if not b.get("google_isolated"):
        ceil = dict(HELD)
    on = ext.get("day") == now_day
    return {
        "burst": min(lim["burst"]["images"], ceil["burst_images"]),
        "day.images": min(lim["day"]["images"] + (ext["images"] if on else 0), ceil["day_images"]),
        "day.usd": min(lim["day"]["usd_u"] + (ext["usd_u"] if on else 0), ceil["day_usd_u"]),
        "month.images": min(lim["month"]["images"], ceil["month_images"]),
        "month.usd": min(lim["month"]["usd_u"], ceil["month_usd_u"]),
    }


def _used(t):
    return {"burst": t["burst_images"], "day.images": t["day_images"], "day.usd": t["day_usd_u"],
            "month.images": t["month_images"], "month.usd": t["month_usd_u"]}


def _evaluate(b, t, request, now_day, n, tries):
    caps, used = _effective_caps(b, now_day), _used(t)
    every = b["confirm_every_draw"]["on"]
    reasons = []
    for limit in SEQ:
        is_usd = limit.endswith(".usd")
        after = used[limit] + (n * request["price_u"] if is_usd else n)
        pct = _pct(after, caps[limit])
        if limit != "burst" and after > caps[limit]:
            level = "blocked"
        elif pct >= b["confirm_pct"]:
            level = "confirm"
        elif pct >= b["warn_pct"]:
            level = "warn"
        else:
            level = "ok"
        if every and level in ("ok", "warn"):
            level = "confirm"
        # The worst case of a dollar cap: every try of every image bills.
        if is_usd and used[limit] + n * request["price_u"] * tries > caps[limit]:
            level = "blocked"
        reasons.append({"limit": limit, "used": used[limit], "cap": caps[limit], "after": after, "pct": pct,
                        "level": level})
    source = request["source"]
    if source not in b["confirm_from"]:
        cap = b["per_source_day"].get(source, b["per_source_day"]["default"])
        used_by = t["source_day"].get(source, 0)
        if used_by + n > cap:
            reasons.append({"limit": "source:" + source, "used": used_by, "cap": cap, "after": used_by + n,
                            "pct": _pct(used_by + n, cap), "level": "blocked"})
    reasons.sort(key=lambda r: (-r["pct"], SEQ.index(r["limit"]) if r["limit"] in SEQ else 99))
    worst = max((r["level"] for r in reasons), key=lambda lv: LEVELS[lv])
    return worst, reasons


def _fmt(limit, value):
    if limit.startswith("source:"):
        return str(value)
    return money(value) if limit.endswith(".usd") else str(value)


_UI = {"ok": ("plain", None, True, "Draw"), "warn": ("amber", "warn", True, "Draw"),
       "confirm": ("orange", "confirm", True, "Draw anyway"), "blocked": ("red", "blocked", False, "Draw"),
       "off": ("red", "paused", False, "Draw"), "unreadable": ("red", "unreadable", False, "Draw"),
       "unpriced": ("red", "blocked", False, "Draw")}


def _finish(out):
    tone, banner, enabled, label = _UI[out["state"]]
    out["ui"] = {"tone": tone, "banner": banner, "draw_enabled": enabled, "draw_label": label}
    for r in out["reasons"]:
        r["used_text"] = _fmt(r["limit"], r["used"])
        r["after_text"] = _fmt(r["limit"], r["after"])
    return out


def decide(b, t, request, env, tries=3):
    """The decision for `request` against caps `b` and totals `t` (no files, no clock).

    `b`: limits (`usd_u` in micro-dollars), per_source_day, per_request_images, warn_pct, confirm_pct,
    confirm_every_draw {on, until_text}, extension {day, images, usd_u}, ceiling, source_ceiling, confirm_from,
    google_isolated. `t`: burst_images, burst_oldest_age_min, day_images, day_usd_u, month_images, month_usd_u,
    source_day. `request`: n, source, price_u. `env`: now_day, tz_label, backend, switch (`on` or `paused`),
    pause_text, budget_file (`ok` or why not), priced, duplicate_id, model, size.
    `tries` is the number of calls one image may make (the code's RETRIES + 1).
    """
    n = request["n"]
    out = {"state": None, "code": None, "exit": 0, "text": "", "fits": 0, "needs": None, "reasons": []}

    def done(state, code, exit_, text, fits=0):
        out.update(state=state, code=code, exit=exit_, text=text, fits=fits)
        if code == "duplicate_in_flight":
            out["state"] = "blocked"
        res = _finish(out)
        if code == "duplicate_in_flight":
            res["ui"].update(tone="red", banner="blocked", draw_enabled=False)
        return res

    if env["switch"] == "paused":
        return done("off", "budget_off", BUDGET_REFUSED,
                    "Not drawn. Drawing is paused: %s. Resume on the page or at a terminal. Nothing was spent."
                    % env["pause_text"])
    if env["backend"] == "fake":
        return done("ok", None, 0, "", n)
    if env["budget_file"] != "ok":
        return done("unreadable", "budget_unreadable", BUDGET_REFUSED,
                    "Not drawn. The budget file cannot be read (%s). Run icons budget repair at a terminal. "
                    "Nothing was spent." % env["budget_file"])
    if not env["priced"]:
        return done("unpriced", "budget_unpriced_model", BUDGET_REFUSED,
                    "Not drawn. No price for %s at %s. Add it on the Rules card. Nothing was spent."
                    % (env["model"], env["size"]))
    if env.get("duplicate_id"):
        return done("duplicate", "duplicate_in_flight", BUDGET_REFUSED,
                    "Not drawn. The same drawing is already running (%s). Nothing more was spent." % env["duplicate_id"])
    now_day = env["now_day"]
    worst, reasons = _evaluate(b, t, request, now_day, n, tries)
    fits = 0
    for k in range(min(n, b["per_request_images"]), 0, -1):
        if _evaluate(b, t, request, now_day, k, tries)[0] != "blocked":
            fits = k
            break
    if worst == "blocked":
        blocked = [r for r in reasons if r["level"] == "blocked"]
        first = blocked[0]
        out["reasons"] = blocked
        if first["limit"].startswith("source:"):
            text = ("Not drawn. %s used %d of %d images today. Raise it on the page (Budget, By source). "
                    "Nothing was spent." % (first["limit"][7:], first["used"], first["cap"]))
        else:
            limit = first["limit"]
            if fits:
                fit = "Draw at most %d instead, or raise the %s cap on the page" % (fits, limit.split(".")[0])
            else:
                which = "month" if any(r["limit"].startswith("month") for r in blocked) else "day"
                fit = "Nothing fits until %s (%s)" % (_reset_text(now_day, which, env), env.get("tz_label", "Zurich"))
            used = "%s of %s used" % (_fmt(limit, first["used"]), _fmt(limit, first["cap"]))
            if limit.endswith(".usd"):
                worst_u = n * request["price_u"] * tries
                text = ("Not drawn. %s: %s; this draw needs up to %s with retries. %s. Nothing was spent."
                        % (NAMES[limit], used, money(worst_u), fit))
            else:
                text = "Not drawn. %s: %s. %s. Nothing was spent." % (NAMES[limit], used, fit)
        return done("blocked", "budget_blocked", BUDGET_REFUSED, text, fits)
    if worst == "ok":
        return done("ok", None, 0, "", fits)
    shown = [r for r in reasons if LEVELS[r["level"]] >= LEVELS[worst]]
    out["reasons"] = shown
    first = shown[0]
    if worst == "warn":
        text = "%s at %d%% after this draw (%s of %s). Drawing goes on." % (
            NAMES[first["limit"]], first["pct"], _fmt(first["limit"], first["after"]), _fmt(first["limit"], first["cap"]))
        return done("warn", None, 0, text, fits)
    every = b["confirm_every_draw"]
    if every["on"] and all(r["pct"] < b["confirm_pct"] for r in shown):
        text = "Ask-every-time is on%s. Say yes to draw." % every.get("until_text", "")
    else:
        hit = [r for r in shown if r["pct"] >= b["confirm_pct"]] or shown
        out["reasons"] = shown = hit
        first = hit[0]
        if first["limit"] == "burst":
            minutes = b["limits"]["burst"]["minutes"]
            wait = max(1, minutes - t["burst_oldest_age_min"])
            text = "%d images in the last %d minutes. Say yes to go on, or try again in %d minutes." % (
                first["after"], minutes, wait)
        else:
            text = "%s would reach %d%% (%s of %s). Say yes to draw." % (
                NAMES[first["limit"]], first["pct"], _fmt(first["limit"], first["after"]),
                _fmt(first["limit"], first["cap"]))
    out["needs"] = "confirm"
    return done("confirm", "budget_confirm_required", NEEDS_YES, text, fits)


def _reset_text(now_day, which, env):
    day = next_day(now_day) if which == "day" else next_month_day(now_day)
    y, m, d = (int(x) for x in day.split("-"))
    return "%s %d %s 00:00" % (WEEKDAYS[datetime.date(y, m, d).weekday()], d, MONTHS[m - 1])


# --- files ---------------------------------------------------------------------------------------------

def budget_path():
    return os.path.join(state_dir(), "budget.json")


def events_path():
    return os.path.join(state_dir(), "budget-events.jsonl")


def notify_path():
    return os.path.join(state_dir(), "budget-notify.json")


def watermark_path():
    return os.path.join(state_dir(), "budget-watermark.json")


def reconcile_path():
    return os.path.join(state_dir(), "budget-reconcile.jsonl")


def paused_path():
    return os.path.join(config_dir(), "PAUSED")


class Unreadable(Exception):
    """budget.json (or the ledger) cannot be trusted: paid drawing stops until it is fixed."""

    def __init__(self, why):
        super().__init__(why)
        self.why = why


class BudgetRefused(IconsError):
    """The budget says no (exit 8). `why` is the code of the decision, `decision` the whole block."""

    def __init__(self, why, text, block=None):
        super().__init__(BUDGET_REFUSED, text, {"code": why, "budget": block})
        self.why = why


class NeedsConfirm(IconsError):
    """The draw is at the confirm level and carries no valid yes (exit 9)."""

    def __init__(self, text, block=None):
        super().__init__(NEEDS_YES, text, {"code": "budget_confirm_required", "budget": block})
        self.why = "budget_confirm_required"


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def check_values(b):
    """The first thing wrong with a budget's values, as a short phrase, or None."""
    lim = b.get("limits")
    if not isinstance(lim, dict):
        return "limits is missing"
    for name, keys in (("burst", ("images", "minutes")), ("day", ("images", "usd")), ("month", ("images", "usd"))):
        part = lim.get(name)
        if not isinstance(part, dict):
            return "limits.%s is missing" % name
        for k in keys:
            ok = _is_num(part.get(k)) if k == "usd" else _is_int(part.get(k))
            if not ok:
                return "limits.%s.%s must be a number of 0 or more (there is no 'no cap')" % (name, k)
    if not isinstance(b.get("per_source_day"), dict) or not _is_int(b["per_source_day"].get("default")) or \
            not all(_is_int(v) for v in b["per_source_day"].values()):
        return "per_source_day needs a default and whole numbers"
    if not _is_int(b.get("per_request_images")) or not 1 <= b["per_request_images"] <= 4:
        return "per_request_images must be 1 to 4"
    w, c = b.get("warn_pct"), b.get("confirm_pct")
    if not (_is_int(w) and _is_int(c) and 1 <= w < c <= 100):
        return "warn_pct and confirm_pct need 1 <= warn < confirm <= 100"
    every = b.get("confirm_every_draw")
    if not isinstance(every, dict) or not isinstance(every.get("on"), bool) or \
            not (every.get("until") is None or isinstance(every.get("until"), str)):
        return "confirm_every_draw is malformed"
    ext = b.get("extension")
    if not isinstance(ext, dict) or not _is_int(ext.get("images")) or not _is_num(ext.get("usd")) or \
            not (ext.get("day") is None or isinstance(ext.get("day"), str)):
        return "extension is malformed"
    price = b.get("price")
    if not isinstance(price, dict) or not isinstance(price.get("models"), dict) or not isinstance(price.get("text"), dict):
        return "price is malformed"
    for model, sizes in price["models"].items():
        for size, e in (sizes or {}).items():
            if not all(_is_num((e or {}).get(k)) for k in ("in_per_m", "img_out_per_m", "text_out_per_m", "img_tokens",
                                                           "fallback_usd")):
                return "price of %s at %s is malformed" % (model, size)
    if not isinstance(b.get("tz"), str):
        return "tz is missing"
    return None


def read_budget(path=None):
    """budget.json as a dict, or raises `Unreadable(why)`: missing, zero length, not JSON, a version this program
    does not know, a value out of range."""
    path = path or budget_path()
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        raise Unreadable("budget.json: missing")
    except OSError as e:
        raise Unreadable("budget.json: %s" % (e.strerror or e))
    if not raw.strip():
        raise Unreadable("budget.json: zero length")
    try:
        b = json.loads(raw)
    except ValueError as e:
        raise Unreadable("budget.json: not valid JSON (line %d)" % getattr(e, "lineno", 1))
    if not isinstance(b, dict):
        raise Unreadable("budget.json: not an object")
    if b.get("v") != FILE_V:
        raise Unreadable("budget.json: version %s is not known" % b.get("v"))
    b = deep_merge({k: v for k, v in DEFAULT_BUDGET.items() if k in ("notify",)}, b)
    problem = check_values(b)
    if problem:
        raise Unreadable("budget.json: %s" % problem)
    return b


def try_load():
    """(budget, "ok") or (None, why)."""
    try:
        return read_budget(), "ok"
    except Unreadable as e:
        return None, e.why


def tz_name():
    """The budget's zone, read best-effort (a broken file gives the default)."""
    b = common.read_json(budget_path(), {})
    return b.get("tz") if isinstance(b, dict) and isinstance(b.get("tz"), str) else DEFAULT_TZ


def ceiling_u(cfg):
    c = dict(common.DEFAULTS["budget_ceiling"], **(cfg.get("budget_ceiling") or {}))
    return {"burst_images": int(c["burst_images"]), "day_images": int(c["day_images"]), "day_usd_u": usd_u(c["day_usd"]),
            "month_images": int(c["month_images"]), "month_usd_u": usd_u(c["month_usd"])}


def google_isolated(cfg):
    return bool((cfg.get("google") or {}).get("isolated"))


def effective_ceiling(cfg):
    """The most a cap may be raised to: the config's ceiling, held at the defaults while the key has no project
    of its own."""
    return ceiling_u(cfg) if google_isolated(cfg) else dict(HELD)


def decide_input(b, cfg, now_):
    """`b` (a file's budget) and the config in the shape `decide()` takes."""
    tz = b["tz"]
    day, _ = periods(now_, tz)
    lim, ext, every = b["limits"], b["extension"], b["confirm_every_draw"]
    until = as_time(every.get("until"))
    on = bool(every["on"]) and (until is None or until > now_)
    return {
        "limits": {"burst": dict(lim["burst"]), "day": {"images": lim["day"]["images"], "usd_u": usd_u(lim["day"]["usd"])},
                   "month": {"images": lim["month"]["images"], "usd_u": usd_u(lim["month"]["usd"])}},
        "per_source_day": dict(b["per_source_day"]), "per_request_images": b["per_request_images"],
        "warn_pct": b["warn_pct"], "confirm_pct": b["confirm_pct"],
        "confirm_every_draw": {"on": on, "until_text": (" until " + fmt_local(until, tz)) if (on and until) else ""},
        "extension": {"day": ext.get("day"), "images": ext["images"], "usd_u": usd_u(ext["usd"])},
        "ceiling": ceiling_u(cfg),
        "source_ceiling": dict(cfg.get("source_ceiling") or {"default": 80}),
        "confirm_from": list(cfg.get("confirm_from") or []),
        "google_isolated": google_isolated(cfg),
    }


# --- prices and the cost of a call ---------------------------------------------------------------------

def price_entry(b, model, size):
    """The price entry of an image model at a size, or None (refused as unpriced)."""
    sizes = ((b or {}).get("price") or {}).get("models", {}).get(model) or {}
    return sizes.get(size)


def text_entry(b, model):
    return ((b or {}).get("price") or {}).get("text", {}).get(model) or DEFAULT_PRICES["text"].get(model)


def fallback_u(entry):
    return usd_u(entry["fallback_usd"])


def default_price_u(model=IMAGE_MODEL, size="1K"):
    """What `icons find` and `draw --estimate` print without a budget file (R13)."""
    entry = (DEFAULT_PRICES["models"].get(model) or {}).get(size) or DEFAULT_PRICES["models"][IMAGE_MODEL]["1K"]
    return fallback_u(entry)


def _tokens(usage, kind):
    """(prompt, image, text, thoughts) token counts of a `usageMetadata`, or None when it holds none."""
    if not isinstance(usage, dict):
        return None
    try:
        prompt = int(usage.get("promptTokenCount") or 0)
        thoughts = int(usage.get("thoughtsTokenCount") or 0)
        image = text = 0
        details = usage.get("candidatesTokensDetails")
        if isinstance(details, list) and details:
            for d in details:
                if str(d.get("modality", "")).upper() == "IMAGE":
                    image += int(d.get("tokenCount") or 0)
                else:
                    text += int(d.get("tokenCount") or 0)
        else:
            cand = int(usage.get("candidatesTokenCount") or 0)
            if kind == "image":
                image = cand
            else:
                text = cand
    except (TypeError, ValueError, AttributeError):
        return None
    if not (prompt or image or text or thoughts):
        return None
    return prompt, image, text, thoughts


def cost_of(usage, entry, kind="image"):
    """(micro-dollars, measured) of one call from its `usageMetadata`. Tokens times a price per million tokens is
    exactly micro-dollars. Missing fields never raise: they give the fallback with `measured` False, and so does
    an image cost outside 0.5x to 2x of the fallback."""
    fb = fallback_u(entry)
    tokens = _tokens(usage, kind)
    if tokens is None:
        return fb, False
    prompt, image, text, thoughts = tokens
    try:
        u = int(round(prompt * entry["in_per_m"] + image * entry.get("img_out_per_m", 0) +
                      (text + thoughts) * entry["text_out_per_m"]))
    except (KeyError, TypeError):
        return fb, False
    if kind == "image" and not fb * 0.5 <= u <= fb * 2:
        return fb, False
    return u, True


def try_cost(try_, entry, kind="image"):
    """(micro-dollars, measured) of one try: ok from its tokens, a 429 nothing (rejected before it ran), a 5xx,
    a timeout or a network failure the fallback (a timeout bills unseen, the safe side), a block its usage."""
    cls = (try_ or {}).get("class", "ok")
    usage = (try_ or {}).get("usage")
    if cls == "429":
        return 0, True
    if cls == "ok":
        return cost_of(usage, entry, kind)
    if _tokens(usage, kind) is not None:
        return cost_of(usage, entry, kind)
    return fallback_u(entry), False


def price_tries(tries, entry, kind="image"):
    """(micro-dollars, all measured, thought tokens, [{class, usd}]) of every try of a request."""
    total, measured, thoughts, rows = 0, True, 0, []
    for t in tries or []:
        u, m = try_cost(t, entry, kind)
        total += u
        measured = measured and m
        tok = _tokens((t or {}).get("usage"), kind)
        thoughts += tok[3] if tok else 0
        rows.append({"class": (t or {}).get("class", "ok"), "usd": dollars(u)})
    return total, measured, thoughts, rows


# --- the switch ----------------------------------------------------------------------------------------

def read_switch(now_=None, tz=None):
    """The switch as it stands: `paused` is True for a PAUSED file whose end (if it has one) has not passed. An
    empty or malformed file also pauses, with no end."""
    now_ = now_ or _now()
    tz = tz or tz_name()
    off = {"paused": False, "on": True, "reason": "", "by": None, "session": None, "at": None, "until": None,
           "requested": False, "text": ""}
    path = paused_path()
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return off
    except OSError:
        raw = b""
    data = None
    if raw.strip():
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    if not isinstance(data, dict):
        data = {}
    until = as_time(data.get("until"))
    if until is not None and until <= now_:
        return off
    reason = str(data.get("reason") or "")
    text = (reason or "no reason given") + ((" (until %s)" % fmt_local(until, tz)) if until else "")
    return {"paused": True, "on": False, "reason": reason, "by": data.get("by"), "session": data.get("session"),
            "at": data.get("at"), "until": iso_local(until, tz) if until else None, "requested": False, "text": text,
            "until_utc": until}


# --- totals from the ledger ----------------------------------------------------------------------------

def counted(row):
    """A row counts against every limit unless it is a free test drawing."""
    return row.get("backend") != "fake"


def row_usd_u(row):
    return sum(usd_u(row.get(k) or 0) for k in ("est_usd", "adj_usd", "usd"))


def row_periods(row, tz):
    day, month = row.get("day"), row.get("month")
    if not (day and month):
        d2, m2 = periods(row.get("ts"), tz)
        day, month = day or d2, month or m2
    return day, month


def totals_of(rows, now_, tz, burst_minutes=15):
    """The decision's `totals`: this local day and month, and the burst window, over counted rows."""
    day, month = periods(now_, tz)
    t = {"burst_images": 0, "burst_oldest_age_min": 0, "day_images": 0, "day_usd_u": 0, "month_images": 0,
         "month_usd_u": 0, "source_day": {}}
    oldest = None
    for r in rows:
        if not counted(r):
            continue
        d, m = row_periods(r, tz)
        imgs = int(r.get("images") or 0)
        usd = row_usd_u(r)
        if m == month:
            t["month_images"] += imgs
            t["month_usd_u"] += usd
        if d == day:
            t["day_images"] += imgs
            t["day_usd_u"] += usd
            if r.get("from"):
                t["source_day"][r["from"]] = t["source_day"].get(r["from"], 0) + imgs
        if r.get("kind") == "reserve" and imgs:
            at = as_time(r.get("ts"))
            if at is not None and now_ - datetime.timedelta(minutes=burst_minutes) < at <= now_ + datetime.timedelta(
                    minutes=CLOCK_AHEAD_MIN):
                t["burst_images"] += imgs
                oldest = at if oldest is None or at < oldest else oldest
    for k in ("day_usd_u", "month_usd_u"):
        t[k] = max(0, t[k])
    if oldest is not None:
        t["burst_oldest_age_min"] = max(0, int((now_ - oldest).total_seconds() // 60))
    return t


# --- events and pushes ---------------------------------------------------------------------------------

def event(kind, **fields):
    """One line in the audit log. Never raises: the log must not stop a draw."""
    row = {"ts": stamp(), "kind": kind}
    row.update(fields)
    try:
        with open(events_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return row


def read_events():
    rows = []
    try:
        with open(events_path(), encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def _notify_state():
    st = common.read_json(notify_path(), {})
    st = st if isinstance(st, dict) else {}
    st.setdefault("sent", {})
    st.setdefault("pending", [])
    return st


def _save_notify(st):
    common.write_atomic(notify_path(), json.dumps(st, sort_keys=True))


def _address(cfg, b):
    note = cfg.get("notify") or {}
    url = (note.get("url") or "").rstrip("/")
    topic = ((b or {}).get("notify") or {}).get("topic") or note.get("topic") or ""
    on = ((b or {}).get("notify") or {}).get("on", True)
    return (url, topic) if (on and url and topic) else (None, None)


def _click(tab, b):
    base = ((b or {}).get("notify") or {}).get("click")
    if not base:
        try:
            from . import daemon
            base = daemon.backend().link()
        except Exception:  # no daemon: a push without a link is still a push
            base = ""
    base = (base or "").split("#")[0]
    return "%s#%s" % (base, tab) if base else ""


def _send_one(cfg, b, p, send):
    url, topic = _address(cfg, b)
    if not url:
        return False
    try:
        return bool(send(url, topic, p["title"], p["text"], p["priority"], p.get("tags", ""), _click(p["tab"], b)))
    except Exception:  # a dead server never stops a draw
        return False


def push(key, text, priority="default", tab="budget", title="Icons budget", tags="money_with_wings", cfg=None,
         b=None, send=None):
    """Send one phone push now, once per `key` (None: every time). The key is stored only after a 2xx; a push that
    failed waits in `pending` and goes out at the next event (`flush_pending`)."""
    from . import drawing, notify

    cfg = cfg or config()
    send = send or notify.send
    if b is None:
        b = try_load()[0]
    p = {"key": key, "title": title, "text": text, "priority": priority, "tab": tab, "tags": tags}
    with drawing.flock("budget.lock"):
        st = _notify_state()
        if key and key in st["sent"]:
            return False
        if key and any(q.get("key") == key for q in st["pending"]):
            return False
    ok = _send_one(cfg, b, p, send)
    with drawing.flock("budget.lock"):
        st = _notify_state()
        if ok:
            if key:
                st["sent"][key] = stamp()
        elif not any(q.get("key") == key and q.get("text") == text for q in st["pending"]):
            st["pending"].append(p)
        _save_notify(st)
    event("push", key=key, text=text, sent=ok)
    return ok


def mark_sent(keys):
    """Remember pushes that need no POST: a lower level passed on the way to a higher one."""
    from . import drawing

    with drawing.flock("budget.lock"):
        st = _notify_state()
        for k in keys:
            st["sent"].setdefault(k, stamp())
        _save_notify(st)


def flush_pending(cfg=None, b=None, send=None):
    """Try each push that failed before, once. Returns how many went out."""
    from . import drawing, notify

    cfg = cfg or config()
    send = send or notify.send
    with drawing.flock("budget.lock"):
        waiting = list(_notify_state()["pending"])
    if not waiting:
        return 0
    if b is None:
        b = try_load()[0]
    done = []
    for p in waiting:
        if _send_one(cfg, b, p, send):
            done.append(p)
            event("push", key=p.get("key"), text=p["text"], sent=True, retry=True)
    if done:
        with drawing.flock("budget.lock"):
            st = _notify_state()
            st["pending"] = [q for q in st["pending"] if not any(q is d or q == d for d in done)]
            for p in done:
                if p.get("key"):
                    st["sent"][p["key"]] = stamp()
            _save_notify(st)
    return len(done)


def run_effects(effects, cfg=None, b=None):
    """After the lock is released: the audit rows and the pushes `admit` and `after_reserve` collected, then a retry
    of any push that failed before."""
    cfg = cfg or config()
    for kind, args in effects:
        try:
            if kind == "event":
                event(args.pop("kind"), **args)
            elif kind == "push":
                push(cfg=cfg, b=b, **args)
            elif kind == "mark":
                mark_sent(args["keys"])
        except Exception as e:  # nothing here may stop a draw
            event("effect-failed", effect=kind, error=str(e)[:200])
    if effects:
        try:
            flush_pending(cfg, b)
        except Exception:
            pass


# --- the situation: everything a decision depends on ---------------------------------------------------

def situate(request, cfg=None, now_=None, duplicate_id=None):
    """Read the switch, the budget, the price and the ledger and decide. Never raises: whatever cannot be read is
    the decision's `unreadable` state. `request`: n, source, model, size, backend."""
    cfg = cfg or config()
    now_ = now_ or _now()
    backend = request.get("backend") or "gemini"
    model = request.get("model") or IMAGE_MODEL
    size = request.get("size") or "1K"
    b, why = try_load()
    tz = b["tz"] if b else tz_name()
    switch = read_switch(now_, tz)
    entry = price_entry(b, model, size) if b else None
    rows, problems, totals = [], [], None
    if backend != "fake" and b is not None:
        from . import drawing
        try:
            rows = drawing.ledger_strict(tz, now_)
        except Unreadable as e:
            why = e.why
    if backend != "fake":
        from . import drawing
        _, found = drawing.ledger()
        problems = ["spend.jsonl line %d: %s" % (p["line"], p["kind"]) for p in found]
    base = b or deep_merge(DEFAULT_BUDGET, {})
    dinput = decide_input(base, cfg, now_)
    totals = totals_of(rows, now_, tz, base["limits"]["burst"]["minutes"])
    n = int(request.get("n") or 4)
    price_u = fallback_u(entry) if entry else default_price_u()
    day, _ = periods(now_, tz)
    env = {"now_day": day, "tz_label": tz.split("/")[-1].replace("_", " "), "backend": backend,
           "switch": "paused" if switch["paused"] else "on", "pause_text": switch["text"], "budget_file": why,
           "priced": entry is not None, "duplicate_id": duplicate_id, "model": model, "size": size}
    from . import drawing
    decision = decide(dinput, totals, {"n": n, "source": request.get("source") or "cli", "price_u": price_u}, env,
                      tries=drawing.RETRIES + 1)
    return {"cfg": cfg, "now": now_, "tz": tz, "bud": b, "base": base, "why": why, "switch": switch, "entry": entry,
            "rows": rows, "problems": problems, "totals": totals, "dinput": dinput, "decision": decision,
            "price_u": price_u, "request": dict(request, n=n, model=model, size=size, backend=backend), "env": env}


def _valid_until(s):
    """The earliest instant a decision can change: a pause or ask-every-time ending, the oldest burst row leaving
    the window, the next local midnight, the next month."""
    now_, tz, base = s["now"], s["tz"], s["base"]
    day, _ = periods(now_, tz)
    marks = [local_midnight(next_day(day), tz), local_midnight(next_month_day(day), tz)]
    if s["switch"].get("until_utc"):
        marks.append(s["switch"]["until_utc"])
    until = as_time(base["confirm_every_draw"].get("until"))
    if base["confirm_every_draw"]["on"] and until:
        marks.append(until)
    minutes = base["limits"]["burst"]["minutes"]
    if s["totals"]["burst_images"]:
        age = s["totals"]["burst_oldest_age_min"]
        marks.append(now_ + datetime.timedelta(minutes=max(1, minutes - age)))
    marks = [m for m in marks if m > now_]
    return iso_local(min(marks), tz)


def block_of(s, measured=None):
    """The `budget` block every surface carries (design section 8)."""
    d, t, di = s["decision"], s["totals"], s["dinput"]
    tz, now_, req = s["tz"], s["now"], s["request"]
    day, _ = periods(now_, tz)
    caps = _effective_caps(di, day)
    n, price_u = req["n"], s["price_u"]
    from . import drawing
    fake = req["backend"] == "fake"
    left = {"burst_images": max(0, caps["burst"] - t["burst_images"]),
            "day_images": max(0, caps["day.images"] - t["day_images"]),
            "day_usd": dollars(max(0, caps["day.usd"] - t["day_usd_u"])),
            "month_images": max(0, caps["month.images"] - t["month_images"]),
            "month_usd": dollars(max(0, caps["month.usd"] - t["month_usd_u"]))}
    trueup = None
    for row in _jsonl(reconcile_path()):
        trueup = {"month": row.get("month"), "drift_pct": row.get("drift_pct")}
    g = s["cfg"].get("google") or {}
    ceil = effective_ceiling(s["cfg"])
    can_confirm = d["state"] == "confirm" and (req.get("source") in (di["confirm_from"] or []))
    block = {
        "state": d["state"], "code": d["code"], "text": d["text"], "reasons": d["reasons"],
        "request": {"n": n, "model": req["model"], "size": req["size"], "est_usd": 0 if fake else dollars(n * price_u),
                    "worst_usd": 0 if fake else dollars(n * price_u * (drawing.RETRIES + 1))},
        "left": left, "fits": d["fits"], "needs": d["needs"], "backend": req["backend"],
        "switch": {k: s["switch"][k] for k in ("on", "reason", "by", "until", "requested")},
        "confirm_every_draw": bool(di["confirm_every_draw"]["on"]),
        "resets": {"day": iso_local(local_midnight(next_day(day), tz), tz),
                   "month": iso_local(local_midnight(next_month_day(day), tz), tz)},
        "valid_until": _valid_until(s), "can_confirm": can_confirm,
        "price": {"image_usd": dollars(price_u), "measured_usd": (measured or {}).get("usd"),
                  "measured_over": (measured or {}).get("images", 0), "label": "list price"},
        "google": {"isolated": bool(g.get("isolated")), "quota_verified_at": g.get("quota_verified_at"),
                   "last_trueup": trueup},
        "caps": {"burst_images": caps["burst"], "day_images": caps["day.images"], "day_usd": dollars(caps["day.usd"]),
                 "month_images": caps["month.images"], "month_usd": dollars(caps["month.usd"])},
        "used": {"burst_images": t["burst_images"], "day_images": t["day_images"], "day_usd": dollars(t["day_usd_u"]),
                 "month_images": t["month_images"], "month_usd": dollars(t["month_usd_u"])},
        "ceiling": {"burst_images": ceil["burst_images"], "day_images": ceil["day_images"],
                    "day_usd": dollars(ceil["day_usd_u"]), "month_images": ceil["month_images"],
                    "month_usd": dollars(ceil["month_usd_u"])},
        "problems": list(s["problems"]),
        "ui": d["ui"],
    }
    if s["why"] != "ok":
        block["problems"].append(s["why"])
    return block


def _jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def preview(request, cfg=None, now_=None, duplicate_id=None, measured=None):
    """The block for a request without spending or writing anything: what `admit` would say now."""
    s = situate(request, cfg, now_, duplicate_id)
    return block_of(s, measured)


# --- admit ---------------------------------------------------------------------------------------------

def yes_is_valid(request, decision, now_, price_u):
    """A yes is bound to what the person saw: under 15 minutes old, and no limit past what was seen plus this
    draw's own images (design 7.4)."""
    at = as_time(request.get("confirmed_at"))
    seen = request.get("seen")
    if at is None or not isinstance(seen, dict):
        return False
    age = (now_ - at).total_seconds()
    if age < -60 or age > YES_MINUTES * 60:
        return False
    n = int(request.get("n") or 0)
    for r in decision["reasons"]:
        room = n * price_u if r["limit"].endswith(".usd") else n
        if r["limit"] not in seen or r["after"] > int(seen[r["limit"]]) + room:
            return False
    return True


def seen_of(decision):
    """`seen`: the `after` of every limit at confirm in a decision, to bind a yes to it."""
    return {r["limit"]: r["after"] for r in decision["reasons"] if r["level"] == "confirm"}


def admit(request, cfg=None, now_=None, effects=None):
    """Decide a draw under `ledger.lock` (the caller holds it). Returns the admission for an allowed draw; raises
    `BudgetRefused` or `NeedsConfirm`, and appends to `effects` the audit rows and pushes to run after the lock."""
    effects = effects if effects is not None else []
    cfg = cfg or config()
    now_ = now_ or _now()
    s = situate(request, cfg, now_)
    d = s["decision"]
    block = block_of(s)
    req = s["request"]
    adm = {"decision": d, "block": block, "totals": s["totals"], "tz": s["tz"], "price_u": s["price_u"], "s": s}
    if d["state"] in ("ok", "warn"):
        return adm
    if d["state"] == "confirm":
        if yes_is_valid(request, d, now_, s["price_u"]):
            return adm
        effects.append(("event", {"kind": "needs-confirm", "request": request.get("id"), "from": req.get("source"),
                                  "n": req["n"], "limits": [r["limit"] for r in d["reasons"]]}))
        raise NeedsConfirm(d["text"], block)
    reasons = [r["limit"] for r in d["reasons"]]
    effects.append(("event", {"kind": "refuse", "request": request.get("id"), "from": req.get("source"), "n": req["n"],
                              "code": d["code"], "reasons": reasons}))
    if d["state"] == "blocked" and d["code"] == "budget_blocked" and d["reasons"]:
        lim = d["reasons"][0]["limit"]
        period = periods(now_, s["tz"])[1] if lim.startswith("month") else periods(now_, s["tz"])[0]
        effects.append(("push", dict(key="block:%s:%s" % (period, lim), priority="high",
                                     text="Icons: not drawn. %s" % _push_block_text(d))))
    if d["state"] == "unreadable":
        effects.append(("push", dict(key="unreadable:%s" % periods(now_, s["tz"])[0], priority="high",
                                     text="Icons: not drawing. The budget file cannot be read.")))
    raise BudgetRefused(d["code"], d["text"], block)


def _push_block_text(d):
    """`Month dollars $24.50 of $25.00. Nothing was spent.` from a blocked decision."""
    r = d["reasons"][0]
    if r["limit"].startswith("source:"):
        return "%s used %s of %s images today. Nothing was spent." % (r["limit"][7:], r["used"], r["cap"])
    return "%s %s of %s. Nothing was spent." % (NAMES[r["limit"]], r["used_text"], _fmt(r["limit"], r["cap"]))


def crossings(s, row):
    """The limits that crossed a warn or confirm line with the draw just reserved, highest level of each:
    [(limit, level, pct, used_text, cap_text, period)]. Burst reports only its confirm line."""
    di, totals, tz, now_ = s["dinput"], s["totals"], s["tz"], s["now"]
    day, month = periods(now_, tz)
    caps = _effective_caps(di, day)
    used = _used(totals)
    n, price_u = int(row.get("images") or 0), s["price_u"]
    out = []
    for lim in SEQ:
        add = n * price_u if lim.endswith(".usd") else n
        after = used[lim] + add
        pct = _pct(after, caps[lim])
        was = _pct(used[lim], caps[lim])
        level = "confirm" if pct >= di["confirm_pct"] else ("warn" if pct >= di["warn_pct"] else None)
        prev = "confirm" if was >= di["confirm_pct"] else ("warn" if was >= di["warn_pct"] else None)
        if level is None or lim == "burst" and level != "confirm":
            continue
        period = month if lim.startswith("month") else day
        out.append({"limit": lim, "level": level, "pct": pct, "after": after, "cap": caps[lim], "period": period,
                    "prev": prev})
    return out


def after_reserve(adm, row, effects):
    """Collect the crossing pushes of a reserved draw (fake rows cross nothing) and the first-real-draw push."""
    s = adm["s"]
    if row.get("backend") == "fake":
        return
    for c in crossings(s, row):
        lim, name = c["limit"], NAMES[c["limit"]]
        key = "%s:%s:%s" % (c["period"], lim, c["level"])
        shown_after, shown_cap = _fmt(lim, c["after"]), _fmt(lim, c["cap"])
        if lim == "burst":
            minutes = s["base"]["limits"]["burst"]["minutes"]
            bucket = int(s["now"].timestamp() // (minutes * 60))
            effects.append(("push", dict(key="burst:%d" % bucket,
                                         text="Icons: %d images in %d minutes. Slow down?" % (c["after"], minutes))))
            continue
        if c["level"] == "confirm":
            lower = "%s:%s:warn" % (c["period"], lim)
            effects.append(("mark", {"keys": [lower]}))
            effects.append(("push", dict(key=key, priority="high",
                                         text="Icons: %s at %d%% (%s of %s). Draws now need a yes." % (
                                             name.lower(), c["pct"], shown_after, shown_cap))))
        else:
            effects.append(("push", dict(key=key, text="Icons: %s at %d%% (%s of %s). Drawing goes on." % (
                name.lower(), c["pct"], shown_after, shown_cap))))
    first = [r for r in s["rows"] if counted(r) and r.get("kind") == "reserve"]
    if not first:
        effects.append(("push", dict(key="first-real-draw", text="Icons: first real drawing. Gemini is now paying.")))


def over_caps(s):
    """[(limit, used, cap)] for each non-burst limit whose used total is past its cap: a settle that billed more
    than was reserved."""
    di, totals = s["dinput"], s["totals"]
    day, _ = periods(s["now"], s["tz"])
    caps, used = _effective_caps(di, day), _used(totals)
    return [(lim, used[lim], caps[lim]) for lim in SEQ[1:] if used[lim] > caps[lim]]
