"""Upkeep of the library: retire and restore, release, sheets, the static gallery, sync and the golden file.

Retire never deletes: it flips a reversible flag, refuses while a consumer's lock holds the ref (unless
`--replace-with REF`), and bumps MAJOR (design 16.11). Sheets are built per machine and git-ignored
(design 4.5). The gallery is one read-only HTML file: free sets only unless `--with-own` (design 16.12).
"""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import os
import subprocess

from . import drawing
from .common import HOME_FAIL, NOTHING, OK, USAGE, IconsError, expand, write_atomic
from .library import FAMILY_ORDER, Library, git, refuse_redistribution, sha256_bytes, sha256_file

SHEET_CELL = 72
SHEET_COLS = 40
FREE_SETS = ("fluent", "noto", "noto-flat")


def _set_flag(lib, ref, retired, replace_with=None):
    entries = lib.catalog()
    found = False
    for e in entries:
        if e["ref"] == ref:
            found = True
            e["retired"] = retired
            if replace_with:
                e["replaced_by"] = replace_with
            elif not retired:
                e.pop("replaced_by", None)
    if not found:
        raise IconsError(NOTHING, "no picture %s in the library" % ref)
    return entries


def _bump(meta, major):
    a, _, b = str(meta.get("version", "1.0")).partition(".")
    a, b = int(a or 1), int(b or 0)
    meta["version"] = "%d.0" % (a + 1) if major else "%d.%d" % (a, b + 1)
    return meta["version"]


def _commit(lib, paths, message):
    if not git(lib.root, "rev-parse", "--git-dir", check=False):
        return None
    git(lib.root, "add", "--", *paths)
    git(lib.root, "commit", "-q", "-m", message, "--", *paths)
    return git(lib.root, "rev-parse", "--short=6", "HEAD")


def retire(lib, ref, replace_with=None):
    users, _ = lib.uses(ref)
    if users and not replace_with:
        places = ", ".join("%s/%s" % (u["app"], u["key"]) if "/" not in u["key"] else u["key"] for u in users)
        raise IconsError(USAGE, "%s is used by %d place%s (%s). Use --replace-with REF."
                         % (ref, len(users), "" if len(users) == 1 else "s", places), {"users": users})
    if replace_with:
        lib.entry(replace_with)
    with drawing.flock("lock"):
        entries = _set_flag(lib, ref, True, replace_with)
        meta = lib.meta()
        old = meta.get("version", "1.0")
        new = _bump(meta, major=True)
        lib.write_catalog(entries)
        lib.write_meta(meta)
        commit = _commit(lib, ["catalog.json", "library.json"], "retire %s" % ref)
    return {"ref": ref, "retired": True, "from": old, "to": new, "commit": commit, "replaced_by": replace_with,
            "users": users}


def restore(lib, ref):
    with drawing.flock("lock"):
        entries = _set_flag(lib, ref, False)
        lib.write_catalog(entries)
        commit = _commit(lib, ["catalog.json"], "restore %s" % ref)
    return {"ref": ref, "retired": False, "commit": commit}


def release(lib):
    """Bump MINOR (pictures added since the last tag) and tag `vMAJOR.MINOR`."""
    with drawing.flock("lock"):
        meta = lib.meta()
        new = _bump(meta, major=False)
        lib.write_meta(meta)
        commit = _commit(lib, ["library.json"], "release v%s" % new)
        git(lib.root, "tag", "v%s" % new)
    return {"version": new, "commit": commit, "tag": "v%s" % new}


# --- sheets ----------------------------------------------------------------------------------------------

def sheet_hash(entries):
    h = hashlib.sha256()
    for e in entries:
        h.update(json.dumps(e, sort_keys=True).encode())
    return h.hexdigest()[:8]


def build_sheets(lib, only_missing=True):
    """One sheet per set in `build/sheets/`: 72 px cells, 40 columns, plus the ref list. Needs Pillow."""
    from .copyout import imaging

    by_set = {}
    for e in lib.catalog():
        by_set.setdefault(e["ref"].split("/")[0], []).append(e)
    out_dir = os.path.join(lib.root, "build", "sheets")
    os.makedirs(out_dir, exist_ok=True)
    built, cached = 0, 0
    for set_, entries in sorted(by_set.items()):
        name = "%s-%s" % (set_, sheet_hash(entries))
        if only_missing and os.path.isfile(os.path.join(out_dir, name + ".webp")):
            cached += 1
            continue
        Image = imaging()
        rows = (len(entries) + SHEET_COLS - 1) // SHEET_COLS
        sheet = Image.new("RGBA", (SHEET_COLS * SHEET_CELL, max(1, rows) * SHEET_CELL), (0, 0, 0, 0))
        for i, e in enumerate(entries):
            src = lib.path(e.get("file") if "thumbs/" in e.get("file", "") else e["file128"])
            img = Image.open(src).convert("RGBA").resize((SHEET_CELL, SHEET_CELL), Image.LANCZOS)
            sheet.paste(img, ((i % SHEET_COLS) * SHEET_CELL, (i // SHEET_COLS) * SHEET_CELL))
        sheet.save(os.path.join(out_dir, name + ".webp"), "WEBP", quality=85, method=4)
        write_atomic(os.path.join(out_dir, name + ".json"), json.dumps([e["ref"] for e in entries]) + "\n")
        for old in os.listdir(out_dir):
            if old.startswith(set_ + "-") and not old.startswith(name) and old.count("-") == name.count("-"):
                os.unlink(os.path.join(out_dir, old))
        built += 1
    return {"sets": len(by_set), "built": built, "cached": cached}


# --- gallery ----------------------------------------------------------------------------------------------

GALLERY = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Icons</title>
<style>
:root{color-scheme:light dark;--bg:#f6f7f9;--ink:#1a1f29;--line:#d9dde4;--card:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#0b0d12;--ink:#e8eaee;--line:#2a303b;--card:#151922}}
body{margin:0;font:15px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--ink)}
header{display:flex;gap:12px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
header b{font-size:17px}header span{opacity:.7}
.bar{display:flex;flex-wrap:wrap;gap:8px;padding:12px 16px}
input{flex:1 1 240px;font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:inherit}
button.chip{font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:999px;background:var(--card);color:inherit;cursor:pointer}
button.chip[aria-pressed=true]{border-color:currentColor;font-weight:600}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(88px,1fr));gap:8px;padding:0 16px 24px}
.tile{display:flex;flex-direction:column;align-items:center;gap:4px;padding:8px 4px;border:1px solid transparent;border-radius:10px;background:none;color:inherit;font:inherit;cursor:pointer}
.tile:hover,.tile:focus-visible{border-color:var(--line);background:var(--card)}
.tile img{width:56px;height:56px}.tile small{font-size:12px;text-align:center;overflow-wrap:anywhere}
dialog{border:1px solid var(--line);border-radius:12px;background:var(--card);color:inherit;max-width:min(420px,92vw)}
dialog img{width:128px;height:128px;display:block;margin:0 auto 8px}
dialog dl{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:0}dialog dt{opacity:.7}
code{font:13px ui-monospace,monospace}
@media (max-width:599px){.tile small{display:none}main{grid-template-columns:repeat(5,1fr)}}
</style></head><body>
<header><b>Icons</b><span>v__VERSION__</span><span>read only</span></header>
<div class="bar"><input id="q" placeholder="Search in any language" aria-label="Search"><span id="chips"></span></div>
<main id="grid"></main>
<dialog id="card"><img id="cimg" alt=""><dl id="facts"></dl><p><button class="chip" id="copy">Copy ref</button> <button class="chip" id="close">Close</button></p></dialog>
<script>
const DATA = __DATA__;
const words = t => t.normalize("NFD").replace(/\\p{M}/gu,"").toLowerCase().replace(/ς/g,"σ").split(/[^\\p{L}\\p{N}]+/u).filter(Boolean);
let family = null;
const chips = document.getElementById("chips");
const fams = [...new Set(DATA.map(d => d.family))];
for (const f of [null, ...fams]) {
  const b = document.createElement("button"); b.className = "chip"; b.type = "button";
  b.textContent = (f || "All") + " " + DATA.filter(d => !f || d.family === f).length;
  b.setAttribute("aria-pressed", String(f === family));
  b.onclick = () => { family = f; for (const c of chips.children) c.setAttribute("aria-pressed", "false"); b.setAttribute("aria-pressed", "true"); paint(); };
  chips.appendChild(b);
}
function matches(d, q) {
  if (!q.length) return true;
  const hay = words(d.name + " " + Object.values(d.keywords || {}).flat().join(" "));
  return q.every(w => hay.some(h => h.startsWith(w)));
}
function paint() {
  const q = words(document.getElementById("q").value);
  const grid = document.getElementById("grid"); grid.textContent = "";
  for (const d of DATA) {
    if (family && d.family !== family) continue;
    if (!matches(d, q)) continue;
    const t = document.createElement("button"); t.className = "tile"; t.type = "button"; t.title = d.ref;
    const i = document.createElement("img"); i.src = d.src; i.alt = d.name; i.loading = "lazy";
    const s = document.createElement("small"); s.textContent = d.name;
    t.append(i, s); t.onclick = () => open(d); grid.appendChild(t);
  }
}
function open(d) {
  document.getElementById("cimg").src = d.src;
  const dl = document.getElementById("facts"); dl.textContent = "";
  for (const [k, v] of [["ref", d.ref], ["name", d.name], ["family", d.family], ["group", d.group], ["licence", d.licence]]) {
    const dt = document.createElement("dt"); dt.textContent = k; const dd = document.createElement("dd");
    if (k === "ref") { const c = document.createElement("code"); c.textContent = v; dd.appendChild(c); } else dd.textContent = v;
    dl.append(dt, dd);
  }
  document.getElementById("copy").onclick = () => navigator.clipboard && navigator.clipboard.writeText(d.ref);
  document.getElementById("card").showModal();
}
document.getElementById("close").onclick = () => document.getElementById("card").close();
document.getElementById("q").oninput = paint;
paint();
</script>
</body></html>
"""


def gallery(lib, out, with_own=False):
    """One read-only HTML page; pictures whose licence forbids a copy are left out and counted."""
    sets = lib.sets()
    chosen, refused = [], 0
    for e in lib.catalog():
        if e.get("retired"):
            continue
        kind = sets.get(e["ref"].split("/")[0], {}).get("kind")
        if not with_own and kind != "free":
            continue
        if e.get("redistribute", "any") != "any":
            refused += 1
            continue
        chosen.append(e)
    data = []
    for e in sorted(chosen, key=lambda e: (FAMILY_ORDER.index(e["family"]) if e.get("family") in FAMILY_ORDER else 9, e["ref"])):
        src = e.get("file") if "thumbs/" in e.get("file", "") else e["file128"]
        with open(lib.path(src), "rb") as f:
            uri = "data:image/webp;base64," + base64.b64encode(f.read()).decode()
        data.append({"ref": e["ref"], "name": e.get("name", ""), "family": e.get("family", ""),
                     "group": e.get("group", ""), "licence": e.get("licence", ""), "keywords": e.get("keywords", {}),
                     "src": uri})
    page = GALLERY.replace("__VERSION__", html.escape(lib.version())).replace(
        "__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    write_atomic(out, page)
    return {"file": out, "pictures": len(data), "left_out": refused, "own": with_own}


# --- check against lomem ------------------------------------------------------------------------------------

def check_against(lib, lomem):
    """Each imported own copy against lomem's runtime file it came from (by the source's sha256)."""
    problems, checked = [], 0
    sets = lib.sets()
    for e in lib.catalog():
        origin = e.get("origin") or {}
        src = origin.get("source")
        if origin.get("how") != "imported" or not src or sets.get(e["ref"].split("/")[0], {}).get("kind") == "free":
            continue
        p = os.path.join(expand(lomem), src)
        checked += 1
        if not os.path.isfile(p):
            problems.append("%s: lomem has no %s" % (e["ref"], src))
        elif sha256_file(p) != origin.get("source_sha256"):
            problems.append("%s: lomem's %s changed (run icons import-lomem --refresh)" % (e["ref"], src))
    return checked, problems


# --- sync ------------------------------------------------------------------------------------------------

def sync(root, cfg, push=False, bootstrap=False, is_home=True):
    """`icons sync`: pull on a reader, push on home, or clone a missing library (`--bootstrap`)."""
    root = expand(root)
    if bootstrap:
        if os.path.isfile(os.path.join(root, "library.json")):
            return {"library": root, "action": "present"}
        sources = []
        if not is_home and cfg.get("home"):
            sources.append(("%s over ssh" % cfg["home"], "%s:%s" % (cfg["home"], cfg.get("remote_library") or "~/projects/icons")))
        if cfg.get("library_remote"):
            sources.append(("GitHub", cfg["library_remote"]))
        if not sources:
            raise IconsError(4, "no library at %s and nowhere to clone it from (config.json home or library_remote)" % root)
        errors = []
        for label, url in sources:
            res = subprocess.run(["git", "clone", "-q", url, root], capture_output=True, text=True, timeout=1800)
            if res.returncode == 0:
                n = len(Library(root).catalog())
                return {"library": root, "action": "cloned", "from": label, "icons": n}
            errors.append("%s: %s" % (label, res.stderr.strip()[:200]))
        raise IconsError(HOME_FAIL, "cannot clone the library: " + "; ".join(errors))
    lib = Library(root)
    if push:
        from .keep import push as do_push
        return {"library": root, "action": "push", "pushed": do_push(lib), "unpushed": lib.unpushed()}
    if lib.dirty():
        return {"library": root, "action": "skipped", "why": "the library has local changes"}
    git(root, "pull", "-q", "--ff-only")
    return {"library": root, "action": "pulled", "icons": len(lib.catalog()), "version": lib.version()}


def pull_on_miss(root, cfg, is_home):
    """Freshness on a miss, never on a timer (design 3.1): one `git pull --ff-only` on a reader, at most a
    minute apart, when the tree is clean. Home never pulls: it is the only writer. True when it pulled."""
    import time
    from .common import state_dir

    if is_home or os.environ.get("ICONS_NO_PULL"):
        return False
    stamp_file = os.path.join(state_dir(), "last-pull")
    try:
        if time.time() - os.path.getmtime(stamp_file) < 60:
            return False
    except OSError:
        pass
    try:
        lib = Library(root)
    except IconsError:
        return False
    if lib.dirty() or not git(root, "remote", check=False):
        return False
    with open(stamp_file, "w") as f:
        f.write("")
    before = git(root, "rev-parse", "HEAD", check=False)
    git(root, "pull", "-q", "--ff-only", check=False, timeout=60)
    return git(root, "rev-parse", "HEAD", check=False) != before


# --- the golden search file ------------------------------------------------------------------------------

def export_golden(src, out_dir, name="golden-search"):
    """Copy a golden file into a consumer's fixtures with its sha256 beside it (design 16.10): `golden-search.json`,
    or with `name` another (`budget-golden`)."""
    with open(src, "rb") as f:
        data = f.read()
    os.makedirs(out_dir, exist_ok=True)
    write_atomic(os.path.join(out_dir, name + ".json"), data)
    sha = sha256_bytes(data)
    write_atomic(os.path.join(out_dir, name + ".sha256"), sha + "  %s.json\n" % name)
    return {"file": os.path.join(out_dir, name + ".json"), "sha256": sha}
