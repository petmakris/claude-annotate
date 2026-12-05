"""Keep: one drafted picture becomes a library entry, all or nothing (design 9.5).

1. Take the lock (`flock` on `~/.local/state/icons/lock`), after the startup repair: temp folders gone,
   a clean tree and a passing fast check, else Keep is refused.
2. The id comes from the English name only; an empty one blocks Keep. An id taken in any set of the style
   moves on to `<id>-2`, `<id>-3`.
3. Write `512.webp`, `128.webp` (the built rule), `raw.webp` and `icon.json` into a temp folder.
4. A journal names what the Keep will change. Move the folder into `own/<style>/<id>/` first, then write
   the whole new catalog (temp file and os.replace) and copy the month's ledger.
5. Fast check of the new entry, `git add <paths>`, `git commit -- <paths>`, `git push`.
6. Any failure before the commit puts every file back. A Keep killed outside Python leaves its journal,
   and the next start (worker start or the next Keep) undoes it from the journal. A failed push leaves
   the commit; the worker retries with `git pull --rebase`.

`FAIL_AT` (the env var `ICONS_FAIL_AT`) makes a step raise, for the tests.
"""
from __future__ import annotations

import io
import json
import os
import shutil

from . import budget, common, drawing, fake
from .common import HOME_FAIL, OK, USAGE, IconsError, slug_of, state_dir, stamp, write_atomic
from .library import Library, git, sha256_file

STEPS = ("temp", "move", "catalog", "ledger", "check", "add", "commit", "push")
TEMP_PREFIX = ".keep-tmp-"


def _fail_at(step):
    if os.environ.get("ICONS_FAIL_AT") == step:
        raise IconsError(HOME_FAIL, "stopped at %s (ICONS_FAIL_AT)" % step)


def journal_path():
    return os.path.join(state_dir(), "keep.journal")


def free_id(lib, style, want):
    """`want`, or `want-2`, `want-3` ... when a set of the same style already holds it (design 4.3)."""
    taken = {e["ref"].split("/", 1)[1] for e in lib.catalog() if e.get("style") == style}
    if want not in taken:
        return want, None
    clash = next(e["ref"] for e in lib.catalog() if e.get("style") == style and e["ref"].endswith("/" + want))
    n = 2
    while "%s-%d" % (want, n) in taken:
        n += 1
    return "%s-%d" % (want, n), clash


def repair(lib):
    """Startup repair: undo a Keep left half done, remove temp folders, then report what still blocks Keeps.

    Returns the problems (dirty tree lines, check failures); an empty list means Keeps may run."""
    j = journal_path()
    if os.path.isfile(j):
        undo(lib, json.load(open(j, encoding="utf-8")))
        os.unlink(j)
    own = os.path.join(lib.root, "own")
    if os.path.isdir(own):
        for style in os.listdir(own):
            d = os.path.join(own, style)
            if os.path.isdir(d):
                for name in os.listdir(d):
                    if name.startswith(TEMP_PREFIX):
                        shutil.rmtree(os.path.join(d, name), ignore_errors=True)
    problems = ["not clean: " + l for l in lib.dirty()]
    if not problems:
        problems = lib.check(refs=set())
    return problems


def undo(lib, j):
    """Put back what a journal names, unless its commit already landed."""
    if j.get("commit") or (j.get("ref") and _committed(lib, j["ref"])):
        return
    folder = j.get("folder")
    if folder and os.path.isdir(lib.path(folder)):
        shutil.rmtree(lib.path(folder), ignore_errors=True)
    for rel in j.get("restore", []):
        backup = j["backups"].get(rel)
        target = lib.path(rel)
        if backup is None:
            if os.path.exists(target):
                os.unlink(target)
        else:
            write_atomic(target, open(backup, "rb").read())
    git(lib.root, "reset", "-q", "--", *([folder] if folder else []), *j.get("restore", []), check=False)


def _committed(lib, ref):
    msg = git(lib.root, "log", "-1", "--format=%s", check=False)
    return msg == "add %s" % ref


def keep(lib, item, n, id_=None, name=None, group=None, keywords=None, force=False, image_lib=None):
    """Keep candidate `n` of draw request `item`. Returns {ref, commit, pushed, note}."""
    from .copyout import imaging

    if item.get("state") not in ("ready", "failed") or not item.get("candidates"):
        raise IconsError(USAGE, "request %s has no drawings to keep (state %s)" % (item["id"], item.get("state")))
    cand = next((c for c in item["candidates"] if c.get("n") == n and c.get("file")), None)
    if cand is None:
        raise IconsError(USAGE, "request %s has no drawing %s" % (item["id"], n))
    fake.refuse_keep(lib, item, cand)
    if cand.get("flag") == "tile" and not force:
        raise IconsError(USAGE, "drawing %s drew a tile (clear %.2f). Keep it anyway with --force." % (n, cand.get("clear", 0)))
    suggest = item.get("suggest") or {}
    name = (name or suggest.get("name") or "").strip()
    want = id_ or slug_of(name)
    if not want:
        raise IconsError(USAGE, "English name needed: the id is made only from an English name (--name or --id)")
    keywords = keywords or suggest.get("keywords") or {}
    if not drawing.keywords_complete(keywords):
        missing = [l for l in ("en", "el", "es", "fr", "it") if not keywords.get(l)]
        raise IconsError(USAGE, "keywords missing in %s: Keep needs every language (--keywords en=a,b el=...)" % " ".join(missing))
    style = item.get("style") or "clay"
    Image = imaging()
    with drawing.flock("lock"):
        problems = repair(lib)
        if problems:
            raise IconsError(HOME_FAIL, "Keeps are off: %s" % problems[0])
        new_id, clash = free_id(lib, style, want)
        ref = "%s/%s" % (style, new_id)
        folder = "own/%s/%s" % (style, new_id)
        tmp = lib.path("own/%s/%s%s" % (style, TEMP_PREFIX, new_id))
        backups_dir = os.path.join(state_dir(), "keep-backup")
        shutil.rmtree(backups_dir, ignore_errors=True)
        os.makedirs(backups_dir)
        tz = budget.tz_name()
        month = budget.periods(common.now(), tz)[1]
        ledger_rel = "spend/%s.jsonl" % month
        restore = ["catalog.json", ledger_rel]
        backups = {}
        for rel in restore:
            p = lib.path(rel)
            if os.path.isfile(p):
                b = os.path.join(backups_dir, rel.replace("/", "__"))
                shutil.copyfile(p, b)
                backups[rel] = b
            else:
                backups[rel] = None
        journal = {"ref": ref, "folder": folder, "restore": restore, "backups": backups, "commit": None, "at": stamp()}
        moved = False
        try:
            _fail_at("temp")
            os.makedirs(tmp)
            src = lib.path(cand["file"])
            img = Image.open(src).convert("RGBA")
            img.save(os.path.join(tmp, "512.webp"), "WEBP", quality=90, method=4)
            from .cutout import build_128, tone_of
            small = build_128(img)
            small.save(os.path.join(tmp, "128.webp"), "WEBP", quality=90, method=6)
            raw = cand.get("raw") or cand["file"].replace(".webp", ".raw.webp")
            if os.path.isfile(lib.path(raw)):
                shutil.copyfile(lib.path(raw), os.path.join(tmp, "raw.webp"))
            meta = {"subject": item.get("text", ""), "style": style, "model": item.get("model") or drawing.IMAGE_MODEL,
                    "backend": item.get("backend") or "gemini",
                    "prompt": item.get("prompt", ""), "date": stamp()[:10], "from": item.get("from", ""),
                    "clear": cand.get("clear"), "parent": (item.get("refs") or [None])[0], "request": item["id"]}
            write_atomic(os.path.join(tmp, "icon.json"), json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
            sha = sha256_file(os.path.join(tmp, "128.webp"))
            tone = tone_of(small)
            write_atomic(journal_path(), json.dumps(journal))
            _fail_at("move")
            os.replace(tmp, lib.path(folder))
            moved = True
            entry = {"ref": ref, "family": "Gemini %s" % style, "name": name, "group": group or suggest.get("group", ""),
                     "keywords": keywords, "file": folder + "/128.webp", "file128": folder + "/128.webp",
                     "style": style, "sizes": [128, 512], "tone": tone, "sha256": sha, "licence": "generated",
                     "redistribute": "any", "origin": {"how": "drawn", "model": meta["model"], "date": meta["date"],
                                                       "request": item["id"]},
                     "retired": False, "new": True}
            _fail_at("catalog")
            lib.write_catalog(lib.catalog() + [entry])
            _fail_at("ledger")
            os.makedirs(lib.path("spend"), exist_ok=True)
            # The tolerant ledger, split by the local month each row carries: a damaged ledger never makes Keep fail.
            rows = [r for r in drawing.ledger()[0] if budget.row_periods(r, tz)[1] == month]
            write_atomic(lib.path(ledger_rel), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
            _fail_at("check")
            bad = lib.check(refs={ref})
            if bad:
                raise IconsError(HOME_FAIL, "check failed: %s" % bad[0])
            paths = [folder, "catalog.json", ledger_rel]
            _fail_at("add")
            git(lib.root, "add", "--", *paths)
            _fail_at("commit")
            git(lib.root, "commit", "-q", "-m", "add %s" % ref, "--", *paths)
            commit = git(lib.root, "rev-parse", "--short=6", "HEAD")
        except BaseException:
            journal["commit"] = None
            if moved or os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
            undo(lib, journal)
            if os.path.isfile(journal_path()):
                os.unlink(journal_path())
            raise
        os.unlink(journal_path())
        pushed = push(lib)
        if (item.get("backend") or "gemini") != "fake":
            reserved = drawing.reserve_row(item["id"]) or {}
            budget.event("keep", request=item["id"], **{"from": item.get("from", "")}, icon=ref,
                         cohort=reserved.get("month") or month)
        note = None
        if clash:
            note = "%s is taken by %s: kept as %s" % (want, clash, ref)
        return {"ref": ref, "commit": commit, "pushed": pushed, "note": note}


def push(lib):
    """Push to origin if it exists; on a refusal, `git pull --rebase` once and push again. True when pushed."""
    if not git(lib.root, "remote", check=False):
        return False
    try:
        _fail_at("push")
        git(lib.root, "push", "-q", "origin", "HEAD")
        return True
    except IconsError:
        try:
            git(lib.root, "pull", "-q", "--rebase", "origin", git(lib.root, "rev-parse", "--abbrev-ref", "HEAD"))
            git(lib.root, "push", "-q", "origin", "HEAD")
            return True
        except IconsError:
            git(lib.root, "rebase", "--abort", check=False)
            return False


def unpushed_hours(lib):
    """Hours the oldest unpushed commit has waited; 0 when nothing waits."""
    out = git(lib.root, "log", "--format=%ct", "@{u}..HEAD", check=False)
    times = [int(t) for t in out.split() if t.isdigit()]
    if not times:
        return 0
    import time as _t
    return (_t.time() - min(times)) / 3600
