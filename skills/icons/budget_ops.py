"""Changing the budget: the switch, the numbers, the extension, ask-every-time, and the file's own care (seed,
repair, the monthly reconciliation).

Who may change what (design 6): lowering is open to every surface, anything that lets more through needs a
person (the page, or a real terminal), and nothing goes above the ceiling only a hand edit of config.json moves.
`who` is `{source, person}`; the CLI sets `person` from `has_tty()` and the page's items set it true.
"""
from __future__ import annotations

import copy
import datetime
import json
import os
import re
import shutil

from . import budget, common
from .budget import (MICRO, deep_merge, dollars, event, fmt_local, money, periods, usd_u)
from .common import BUDGET_REFUSED, NEEDS_PERSON, USAGE, IconsError, config, state_dir, stamp

KEYS = ("day.images", "day.usd", "month.images", "month.usd", "burst.images", "burst.minutes", "per-request", "warn",
        "confirm", "notify", "price")
RECONCILE_LIMIT_PCT = 15


def _err(code, exit_, text):
    return IconsError(exit_, text, {"code": code})


def needs_person(what):
    return _err("budget_needs_person", NEEDS_PERSON,
                "%s needs a person. Use a terminal or the Budget page. Nothing changed." % what)


def parse_until(text, now_, tz):
    """An end time as an absolute UTC instant: `none`, `tomorrow` (local midnight), `+2h`, `+30m`, `+1d`, a local
    `HH:MM` (today, else tomorrow), or a UTC stamp. None means no end."""
    if text is None or str(text).strip().lower() in ("", "none"):
        return None
    t = str(text).strip().lower()
    if t == "tomorrow":
        return budget.local_midnight(budget.next_day(periods(now_, tz)[0]), tz)
    m = re.match(r"^\+(\d+)([mhd])$", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return now_ + datetime.timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[unit]: n})
    m = re.match(r"^(\d{1,2}):(\d{2})$", t)
    if m:
        local = now_.astimezone(budget._zone(tz))
        at = local.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if at <= local:
            at += datetime.timedelta(days=1)
        return at.astimezone(datetime.timezone.utc)
    got = budget.as_time(text)
    if got is None:
        raise IconsError(USAGE, "cannot read the time %r: use none, tomorrow, +2h or HH:MM" % text)
    return got


# --- the switch ----------------------------------------------------------------------------------------

def pause(reason="", until=None, who=None, now_=None, at=None):
    """Write PAUSED. A pause by anything but a person defaults to two hours unless it names an end (`none` is an end
    of nothing), so a mistaken pause by a session cannot last overnight. Returns (result, effects)."""
    who = who or {}
    now_ = now_ or budget._now()
    tz = budget.tz_name()
    if until is None and not who.get("person"):
        until_dt = now_ + datetime.timedelta(hours=2)
    else:
        until_dt = parse_until(until, now_, tz)
    data = {"reason": reason or "", "by": who.get("source") or "cli",
            "session": os.environ.get("CLAUDE_CODE_SESSION_ID") or who.get("session"),
            "profile": os.environ.get("CLAUDE_LAUNCH_PROFILE") or who.get("profile"),
            "at": at or stamp(now_), "until": stamp(until_dt) if until_dt else None}
    common.write_atomic(budget.paused_path(), json.dumps(data))
    detail = " ".join(x for x in (data["profile"], (data["session"] or "")[:8]) if x)
    text = "Icons: drawing paused by %s%s%s%s." % (
        data["by"], " (%s)" % detail if data["by"] == "session" and detail else "",
        ": %s" % reason if reason else "", ", until %s" % budget.fmt_local(until_dt, tz)[-5:] if until_dt else "")
    until_txt = (" until %s" % fmt_local(until_dt, tz)) if until_dt else ""
    res = {"op": "pause", "paused": True, "until": data["until"],
           "text": "Drawing is paused%s.%s" % (until_txt, " Reason: %s." % reason if reason else "")}
    effects = [("event", {"kind": "pause", "by": data["by"], "reason": reason, "until": data["until"],
                          "session": data["session"], "profile": data["profile"]}),
               ("push", dict(key=None, text=text))]
    return res, effects


def resume(who=None, now_=None):
    """Remove PAUSED. Looser, so the caller has checked a person asked. Returns (result, effects)."""
    who = who or {}
    sw = budget.read_switch(now_ or budget._now())
    try:
        os.unlink(budget.paused_path())
    except FileNotFoundError:
        pass
    by = who.get("source") or "cli"
    res = {"op": "resume", "paused": False, "text": "Drawing is on.", "was": sw.get("text") or None}
    effects = []
    if sw["paused"] or sw.get("at"):
        effects = [("event", {"kind": "resume", "by": by}), ("push", dict(key=None, text="Icons: drawing resumed by %s." % by))]
    return res, effects


# --- the numbers ---------------------------------------------------------------------------------------

def _cap_label(key):
    return key.replace(".", " ").replace("usd", "dollars")


def _show(key, v):
    return money(usd_u(v)) if key.endswith("usd") else str(v)


def _ceiling_of(key, cfg):
    """(ceiling value in the budget's own units, how to say it) for a cap key, or None for a key with none."""
    ce = budget.effective_ceiling(cfg)
    table = {"burst.images": ce["burst_images"], "day.images": ce["day_images"], "day.usd": dollars(ce["day_usd_u"]),
             "month.images": ce["month_images"], "month.usd": dollars(ce["month_usd_u"])}
    if key in table:
        return table[key]
    if key.startswith("source."):
        sc = cfg.get("source_ceiling") or {}
        return sc.get(key[7:], sc.get("default", 80))
    return None


def over_ceiling(b, cfg):
    """A sentence for the first cap of `b` above its ceiling, or None."""
    checks = [("burst.images", b["limits"]["burst"]["images"]), ("day.images", b["limits"]["day"]["images"]),
              ("day.usd", b["limits"]["day"]["usd"]), ("month.images", b["limits"]["month"]["images"]),
              ("month.usd", b["limits"]["month"]["usd"])]
    checks += [("source." + k, v) for k, v in b["per_source_day"].items()]
    for key, v in checks:
        ce = _ceiling_of(key, cfg)
        if ce is not None and v > ce:
            return _over_text(key, v, ce, cfg)
    return None


def _over_text(key, v, ce, cfg):
    held = "" if budget.google_isolated(cfg) else \
        " The ceiling is held at the defaults until the key has a project of its own (google.isolated in config.json)."
    return ("%s is above the ceiling of %s. The ceiling changes only in config.json on main.%s Nothing changed."
            % (_show(key, v), _show(key, ce), held))


def loosening(old, new):
    """True when `new` lets more through than `old`: judged by comparing the two, never by who asks."""
    ol, nl = old["limits"], new["limits"]
    for part in ("burst", "day", "month"):
        for k in ("images", "usd"):
            if k in nl[part] and nl[part][k] > ol[part][k]:
                return True
    if nl["burst"]["minutes"] < ol["burst"]["minutes"]:
        return True
    for k, v in new["per_source_day"].items():
        if v > old["per_source_day"].get(k, 0 if k != "default" else v):
            return True
    if new["per_request_images"] > old["per_request_images"] or new["warn_pct"] > old["warn_pct"] or \
            new["confirm_pct"] > old["confirm_pct"]:
        return True
    if old["confirm_every_draw"]["on"] and not new["confirm_every_draw"]["on"]:
        return True
    oe, ne = old["extension"], new["extension"]
    if ne.get("day") and (ne["images"] > (oe["images"] if oe.get("day") == ne["day"] else 0) or
                          ne["usd"] > (oe["usd"] if oe.get("day") == ne["day"] else 0)):
        return True
    if old["price"] != new["price"]:
        return True
    if old["notify"].get("on", True) and not new["notify"].get("on", True):
        return True
    return False


def _number(v, kind):
    try:
        x = float(v) if kind == "usd" else int(float(v))
    except (TypeError, ValueError):
        raise _err("budget_invalid", USAGE, "%r is not a number" % (v,))
    if x < 0 or (kind != "usd" and float(v) != x):
        raise _err("budget_invalid", USAGE, "%r must be a whole number of 0 or more" % (v,))
    return x


def apply_set(b, key, value):
    """A copy of `b` with one setting changed, and (old, new) of it; raises budget_invalid for a bad key."""
    new = copy.deepcopy(b)
    if isinstance(key, str) and key.startswith("price|"):
        _, model, size = key.split("|", 2)
        usd = _number(value.get("usd") if isinstance(value, dict) else value, "usd")
        sizes = new["price"]["models"].setdefault(model, {})
        entry = sizes.setdefault(size, {"in_per_m": 0, "img_out_per_m": 0, "text_out_per_m": 0, "img_tokens": 0,
                                        "fallback_usd": usd})
        old_v = entry["fallback_usd"]
        entry["fallback_usd"] = usd
        return new, old_v, usd
    if key in ("day.images", "month.images", "burst.images"):
        part, k = key.split(".")
        old_v, v = new["limits"][part][k], _number(value, "int")
        new["limits"][part][k] = v
    elif key in ("day.usd", "month.usd"):
        part = key.split(".")[0]
        old_v, v = new["limits"][part]["usd"], _number(value, "usd")
        new["limits"][part]["usd"] = v
    elif key == "burst.minutes":
        old_v, v = new["limits"]["burst"]["minutes"], _number(value, "int")
        if v < 1:
            raise _err("budget_invalid", USAGE, "burst.minutes must be 1 or more")
        new["limits"]["burst"]["minutes"] = v
    elif isinstance(key, str) and key.startswith("source."):
        name = key[7:]
        if not name:
            raise _err("budget_invalid", USAGE, "source.<name> needs a name")
        old_v, v = new["per_source_day"].get(name), _number(value, "int")
        new["per_source_day"][name] = v
    elif key == "per-request":
        old_v, v = new["per_request_images"], _number(value, "int")
        new["per_request_images"] = v
    elif key in ("warn", "confirm"):
        old_v, v = new[key + "_pct"], _number(value, "int")
        new[key + "_pct"] = v
    elif key == "notify":
        flag = str(value).strip().lower()
        if flag not in ("on", "off", "true", "false"):
            raise _err("budget_invalid", USAGE, "notify is on or off")
        old_v, v = new["notify"].get("on", True), flag in ("on", "true")
        new["notify"]["on"] = v
    else:
        raise _err("budget_invalid", USAGE, "%r is not a setting you can change (%s)" % (key, ", ".join(KEYS)))
    return new, old_v, v


def save(b, cfg=None):
    """Validate the whole file and write it durably, keeping the previous valid version as `budget.json.bak`.
    The caller holds `budget.lock`. Refuses a bad file (budget_invalid) or a cap above its ceiling."""
    cfg = cfg or config()
    problem = budget.check_values(b)
    if problem:
        raise _err("budget_invalid", USAGE, "the budget would be invalid: %s. Nothing changed." % problem)
    over = over_ceiling(b, cfg)
    if over:
        raise _err("budget_above_ceiling", BUDGET_REFUSED, over)
    path = budget.budget_path()
    try:
        budget.read_budget(path)
        shutil.copyfile(path, path + ".bak")
    except (budget.Unreadable, OSError):
        pass
    durable_write(path, json.dumps(b, indent=1, ensure_ascii=False) + "\n")


def durable_write(path, text):
    """Write a file whole or not at all and fsync it and its folder, so a power loss leaves the old or the new."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=folder, prefix="." + os.path.basename(path) + ".", suffix=".tmp")
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    dfd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _load_or_refuse():
    try:
        return budget.read_budget()
    except budget.Unreadable as e:
        raise budget.BudgetRefused("budget_unreadable",
                                   "The budget file cannot be read (%s). Run icons budget repair at a terminal. "
                                   "Nothing changed." % e.why)


def plan(op, args, who, cfg=None, now_=None):
    """Check a change without writing: raises for a bad value, a cap above the ceiling or a loosening with no
    person behind it. Returns {looser, prompt, ...} so a terminal can ask before `perform`."""
    cfg = cfg or config()
    now_ = now_ or budget._now()
    person = bool(who.get("person"))
    if op == "resume":
        sw = budget.read_switch(now_)
        if sw["paused"] and not person:
            raise needs_person("resuming")
        said = ("Paused %s by %s: %s." % (fmt_local(budget.as_time(sw["at"]), budget.tz_name()), sw.get("by") or "?",
                                          sw.get("reason") or "no reason given")) if sw["paused"] and sw.get("at") else \
            "Drawing is paused."
        return {"looser": True, "prompt": "%s Resume drawing?" % said, "paused": sw["paused"]}
    if op == "pause":
        return {"looser": False, "prompt": None}
    b = _load_or_refuse()
    if op == "set":
        new, old_v, v = apply_set(b, args["key"], args["value"])
        problem = budget.check_values(new)
        if problem:
            raise _err("budget_invalid", USAGE, "%s. Nothing changed." % problem)
        key = args["key"]
        ce = _ceiling_of(key, cfg)
        if ce is not None and isinstance(v, (int, float)) and v > ce:
            raise _err("budget_above_ceiling", BUDGET_REFUSED, _over_text(key, v, ce, cfg))
        looser = loosening(b, new)
        if looser and not person:
            raise needs_person("changing a price" if str(key).startswith("price") else
                               ("turning notifications off" if key == "notify" else "raising a limit"))
        prompt = None
        if looser:
            if str(key).startswith("price"):
                prompt = "Change the price from %s to %s?" % (money(usd_u(old_v)), money(usd_u(v)))
            elif ce is not None:
                prompt = "Raise %s from %s to %s? The ceiling is %s." % (_cap_label(key), _show(key, old_v),
                                                                       _show(key, v), _show(key, ce))
            else:
                prompt = "Change %s from %s to %s?" % (key, old_v, v)
        return {"looser": looser, "prompt": prompt, "key": key, "old": old_v, "new": v}
    if op == "extend":
        new = _extended(b, args, cfg, now_)
        if not person:
            raise needs_person("extending a limit")
        return {"looser": True, "prompt": None}
    if op == "ask-every-time":
        on = bool(args.get("on"))
        if not on and b["confirm_every_draw"]["on"] and not person:
            raise needs_person("turning ask-every-time off")
        return {"looser": not on and b["confirm_every_draw"]["on"], "prompt": None}
    if op == "refresh":
        return {"looser": False, "prompt": None}
    raise _err("budget_invalid", USAGE, "%r is not a budget action" % op)


def _extended(b, args, cfg, now_):
    new = copy.deepcopy(b)
    images = _number(args.get("images") or 0, "int")
    usd = _number(args.get("usd") or 0, "usd")
    day = periods(now_, b["tz"])[0]
    ce = budget.effective_ceiling(cfg)
    if b["limits"]["day"]["images"] + images > ce["day_images"]:
        raise _err("budget_above_ceiling", BUDGET_REFUSED,
                   "%d images is above the ceiling of %d for a day. The ceiling changes only in config.json on main."
                   " Nothing changed." % (b["limits"]["day"]["images"] + images, ce["day_images"]))
    if usd_u(b["limits"]["day"]["usd"] + usd) > ce["day_usd_u"]:
        raise _err("budget_above_ceiling", BUDGET_REFUSED,
                   "%s is above the ceiling of %s for a day. The ceiling changes only in config.json on main. "
                   "Nothing changed." % (money(usd_u(b["limits"]["day"]["usd"] + usd)), money(ce["day_usd_u"])))
    new["extension"] = {"day": day, "images": images, "usd": usd}
    return new


def perform(op, args, who, cfg=None, now_=None, at=None):
    """Make one change. Takes `budget.lock` for the read-change-write (never across a prompt: ask first with
    `plan`), then runs the audit rows and pushes. Returns the result dict. Every action sets a value, so
    repeating it is harmless."""
    from . import drawing

    cfg = cfg or config()
    now_ = now_ or budget._now()
    who = dict(who or {})
    effects = []
    try:
        if op == "pause":
            with drawing.flock("budget.lock"):
                res, eff = pause(args.get("reason", ""), args.get("until"), who, now_, at=at)
            effects += eff
            return res
        if op == "resume":
            plan(op, args, who, cfg, now_)
            with drawing.flock("budget.lock"):
                res, eff = resume(who, now_)
            effects += eff
            return res
        if op == "refresh":
            return {"op": "refresh", "text": "refreshed"}
        with drawing.flock("budget.lock"):
            plan(op, args, who, cfg, now_)
            b = _load_or_refuse()
            by = who.get("source") or "cli"
            if op == "set":
                new, old_v, v = apply_set(b, args["key"], args["value"])
                save(new, cfg)
                key = args["key"]
                word = "raised" if loosening(b, new) else ("lowered" if old_v != v else "unchanged")
                shown = key.split("|")[0] if str(key).startswith("price") else key
                text = "%s  %s -> %s  (%s by %s)" % (shown, _show(key, old_v), _show(key, v), word, by)
                res = {"op": "set", "key": key, "old": old_v, "new": v, "text": text}
                if old_v != v:
                    effects.append(("event", {"kind": "change", "by": by, "key": key, "old": old_v, "new": v}))
                    label = _cap_label(key)
                    effects.append(("push", dict(key=None, text="Icons: %s %s %s to %s by %s." % (
                        label, word, _show(key, old_v), _show(key, v), by))))
            elif op == "extend":
                new = _extended(b, args, cfg, now_)
                save(new, cfg)
                e = new["extension"]
                d = b["limits"]["day"]
                ce = budget.effective_ceiling(cfg)
                text = ("Today only (%s): day images %d -> %d, day dollars %s -> %s. Ends at 00:00. Ceiling: %d images, %s."
                        % (fmt_local(now_, b["tz"])[:-6], d["images"], d["images"] + e["images"], money(usd_u(d["usd"])),
                           money(usd_u(d["usd"] + e["usd"])), ce["day_images"], money(ce["day_usd_u"])))
                res = {"op": "extend", "extension": e, "text": text}
                effects.append(("event", {"kind": "change", "by": by, "key": "extension", "old": b["extension"], "new": e}))
                effects.append(("push", dict(key=None, text="Icons: today's limit raised by %s (%d images, %s)." % (
                    by, e["images"], money(usd_u(e["usd"]))))))
            elif op == "ask-every-time":
                new = copy.deepcopy(b)
                on = bool(args.get("on"))
                tz = b["tz"]
                until = parse_until(args.get("until"), now_, tz) if on else None
                new["confirm_every_draw"] = {"on": on, "until": stamp(until) if until else None}
                save(new, cfg)
                if on:
                    text = "Every real draw now needs a yes%s." % ((" until %s" % fmt_local(until, tz)) if until else "")
                else:
                    text = "Ask-every-time is off."
                res = {"op": "ask-every-time", "on": on, "text": text}
                effects.append(("event", {"kind": "change", "by": by, "key": "confirm_every_draw", "old": b["confirm_every_draw"],
                                          "new": new["confirm_every_draw"]}))
            else:
                raise _err("budget_invalid", USAGE, "%r is not a budget action" % op)
        return res
    finally:
        budget.run_effects(effects, cfg)


# --- first start, repair and the reconciliation --------------------------------------------------------

def seed(cfg=None):
    """First ever start (no budget.json and no audit log): write the defaults, taking `daily_cap` as the day images
    and `from_cap` as the per-source default, back config.json up to `config.json.pre-budget`, and turn the old
    `auto_approve_from` glob into the three exact names. A later missing budget.json is never seeded again.
    Returns True when it wrote the file."""
    from . import drawing

    if os.path.exists(budget.budget_path()) or os.path.exists(budget.events_path()):
        return False
    with drawing.flock("budget.lock"):
        if os.path.exists(budget.budget_path()) or os.path.exists(budget.events_path()):
            return False
        raw = common.read_json(common.config_path(), {}) or {}
        ce = common.DEFAULTS["budget_ceiling"]
        b = copy.deepcopy(budget.DEFAULT_BUDGET)
        day = raw.get("daily_cap")
        src = raw.get("from_cap")
        if isinstance(day, int) and not isinstance(day, bool) and 0 <= day <= ce["day_images"]:
            b["limits"]["day"]["images"] = day
        if isinstance(src, int) and not isinstance(src, bool) and 0 <= src <= 80:
            b["per_source_day"]["default"] = src
        durable_write(budget.budget_path(), json.dumps(b, indent=1, ensure_ascii=False) + "\n")
        cpath = common.config_path()
        if os.path.isfile(cpath):
            if not os.path.exists(cpath + ".pre-budget"):
                shutil.copyfile(cpath, cpath + ".pre-budget")
            if raw.get("auto_approve_from") == ["*-admin", "page"]:
                raw["auto_approve_from"] = list(common.DEFAULTS["auto_approve_from"])
                common.write_atomic(cpath, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
        event("seeded", day_images=b["limits"]["day"]["images"], from_cap=b["per_source_day"]["default"])
    return True


def moved_keys(cfg=None):
    """The old cap keys still in config.json: ignored now, and `doctor` says so."""
    raw = common.read_json(common.config_path(), {}) or {}
    return [k for k in ("daily_cap", "from_cap") if k in raw]


def repair(cfg=None, from_backup=False):
    """Terminal only (the CLI checks). Brings back a readable budget.json (the `.bak` if it is valid, else the
    defaults) and mends the ledger: bad lines move to `spend.jsonl.bad`, the rest stays; `from_backup` also
    restores rows from the library's `spend/<month>.jsonl` of this and the last month. Takes `lock`, then
    `ledger.lock`; the CLI has asked its question before and holds nothing. Returns what it did."""
    from . import drawing

    cfg = cfg or config()
    did = []
    with drawing.flock("lock"):
        with drawing.flock("ledger.lock", wait=30):
            tz = budget.tz_name()
            try:
                budget.read_budget()
            except budget.Unreadable:
                path = budget.budget_path()
                try:
                    budget.read_budget(path + ".bak")
                    shutil.copyfile(path + ".bak", path)
                    did.append("budget.json restored from budget.json.bak")
                except (budget.Unreadable, OSError):
                    durable_write(path, json.dumps(budget.DEFAULT_BUDGET, indent=1) + "\n")
                    did.append("budget.json reset to the defaults")
                    event("seeded", reason="repair")
            lpath = drawing.ledger_path()
            rows, problems = drawing.ledger()
            if problems:
                with open(lpath, encoding="utf-8", errors="replace") as f:
                    lines = f.read().split("\n")
                bad = [lines[p["line"] - 1] for p in problems]
                with open(lpath + ".bad", "a", encoding="utf-8") as f:
                    f.write("\n".join(bad) + "\n")
                did.append("%d damaged ledger line%s moved to spend.jsonl.bad" % (len(bad), "" if len(bad) == 1 else "s"))
            if from_backup:
                have = {json.dumps(r, sort_keys=True) for r in rows}
                added = 0
                now_ = budget._now()
                this = periods(now_, tz)[1]
                y, m = int(this[:4]), int(this[5:])
                last = "%04d-%02d" % ((y - 1, 12) if m == 1 else (y, m - 1))
                root = common.library_root(cfg)
                for month in (last, this):
                    for r in drawing_rows_of(os.path.join(root, "spend", "%s.jsonl" % month)):
                        k = json.dumps(r, sort_keys=True)
                        if k not in have:
                            have.add(k)
                            rows.append(r)
                            added += 1
                did.append("%d row%s restored from the library's spend files" % (added, "" if added == 1 else "s"))
            if problems or from_backup:
                rows.sort(key=lambda r: r.get("ts", ""))
                common.write_atomic(lpath, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
            # The ledger as it now stands is the truth: the watermark follows it, down as well as up.
            common.write_atomic(budget.watermark_path(), json.dumps(
                {mo: {"images": t["images"], "usd_u": t["usd_u"]} for mo, t in drawing.month_totals(rows, tz).items()},
                sort_keys=True))
    event("repair", did=did)
    return did


def drawing_rows_of(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if isinstance(r, dict):
                        out.append(r)
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def ledger_month_usd(month):
    from . import drawing

    rows, _ = drawing.ledger()
    tz = budget.tz_name()
    return sum(budget.row_usd_u(r) for r in rows if budget.counted(r) and budget.row_periods(r, tz)[1] == month)


def trueup(month, amount, currency="USD", rate=None, cfg=None, now_=None):
    """Store Google's actual cost of a month next to the ledger's: actual in USD (amount times the rate), the
    ledger total and the drift (against the ledger, whole percent). A drift over 15% sends a push."""
    cfg = cfg or config()
    if not re.match(r"^\d{4}-\d{2}$", month or ""):
        raise IconsError(USAGE, "the month is YYYY-MM, like 2026-11")
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        raise IconsError(USAGE, "%r is not an amount" % (amount,))
    currency = (currency or "USD").upper()
    if currency != "USD" and rate is None:
        raise IconsError(USAGE, "give --rate: how many US dollars one %s is" % currency)
    rate = 1.0 if currency == "USD" else float(rate)
    actual_u = usd_u(amount * rate)
    ledger_u = ledger_month_usd(month)
    drift = abs(actual_u - ledger_u) * 100.0 / ledger_u if ledger_u else (0.0 if actual_u == 0 else 100.0)
    row = {"ts": stamp(now_), "month": month, "currency": currency, "amount": amount, "rate": rate,
           "actual_usd": round(actual_u / MICRO, 2), "ledger_usd": round(ledger_u / MICRO, 2),
           "drift_pct": int(round(drift))}
    from . import drawing

    with drawing.flock("budget.lock"):
        with open(budget.reconcile_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    event("trueup", **{k: row[k] for k in ("month", "actual_usd", "ledger_usd", "drift_pct")})
    over = drift > RECONCILE_LIMIT_PCT
    if over:
        name = budget.MONTHS[int(month[5:]) - 1]
        full = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                "November", "December"][int(month[5:]) - 1]
        budget.push("trueup:%s" % month, "Icons: %s ledger %s, Google %s %.2f: drift %d%%." % (
            full, money(ledger_u), currency, amount, row["drift_pct"]), priority="high", cfg=cfg)
    row["over"] = over
    row["name"] = budget.MONTHS[int(month[5:]) - 1]
    return row


def unreconciled_last_month(now_=None):
    """The last month when it has spend but no reconciliation row, and today is the 5th or later; else None."""
    now_ = now_ or budget._now()
    tz = budget.tz_name()
    day, this = periods(now_, tz)
    if int(day[8:]) < 5:
        return None
    y, m = int(this[:4]), int(this[5:])
    last = "%04d-%02d" % ((y - 1, 12) if m == 1 else (y, m - 1))
    if not ledger_month_usd(last):
        return None
    if any(r.get("month") == last for r in budget._jsonl(budget.reconcile_path())):
        return None
    return last
