"""The library: a git repo of pictures, its catalog, its licences and the lock files it hands out (design 4, 10.1).

Layout (design 4.1): `library.json` (schema, version, sets, licences), `catalog.json` (one record per line),
`licences/`, `NOTICE`, `sources.json`, `consumers.json`, `thumbs/<set>/<id>.webp` (72 px, free sets),
`free/<set>/<id>.webp` (128 px, free sets), `own/<set>/<id>/` (128.webp always; 512.webp, raw.webp and
icon.json for drawn pictures), `spend/<month>.jsonl`, and the git-ignored `drafts/` and `build/`.

Readers retry once on a parse error and cache the catalog by mtime (design 9.5), because Keep replaces the
file while a reader may be reading it. Writers write pictures first and the catalog last, whole, with
os.replace.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import time

from .common import (NO_LIBRARY, NOTHING, OK, REF_RE, SCHEMA, USAGE, IconsError, dumps, expand, read_json,
                    write_atomic)

LICENCE_KEYS = ("mit", "ofl", "apache", "generated", "licensed-private")
REDISTRIBUTE = ("any", "in-product-only", "none")
TONES = ("any", "light", "dark")
LOCK_NAME = "icons.lock.json"
LICENCES_NAME = "LICENCES.txt"
FAMILY_ORDER = ["Gemini glossy", "Gemini clay", "Fluent 3D", "Noto 3D", "Noto flat"]
GIT_TIMEOUT = 120

_cache = {}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def catalog_text(entries):
    """The catalog as one record per line, so a git delta for one new picture is one line."""
    lines = [dumps(e) for e in entries]
    return "[\n" + ",\n".join(lines) + "\n]\n" if lines else "[]\n"


def git(root, *args, check=True, timeout=GIT_TIMEOUT, env=None):
    """Run git in `root`; the stripped stdout. A failure with `check` raises IconsError(5)."""
    try:
        res = subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True,
                             timeout=timeout, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        if check:
            raise IconsError(5, "git %s failed: %s" % (args[0], e))
        return ""
    if check and res.returncode != 0:
        raise IconsError(5, "git %s failed: %s" % (" ".join(args[:2]), (res.stderr or res.stdout).strip()[:300]))
    return res.stdout.strip() if res.returncode == 0 else ""


class Library:
    """One library folder. Every path it hands out is checked to stay inside the folder."""

    def __init__(self, root, must_exist=True):
        self.root = os.path.abspath(expand(root))
        if must_exist and not os.path.isfile(os.path.join(self.root, "library.json")):
            raise IconsError(NO_LIBRARY, "no library at %s. Run: icons sync --bootstrap" % self.root)
        if must_exist:
            self.meta()

    # --- reading -------------------------------------------------------------------------------------

    def path(self, rel):
        """The absolute path of a library-relative path, refused when it leaves the library."""
        full = os.path.realpath(os.path.join(self.root, rel))
        root = os.path.realpath(self.root)
        if full != root and not full.startswith(root + os.sep):
            raise IconsError(USAGE, "path %s leaves the library" % rel)
        return full

    def meta(self):
        meta = read_json(os.path.join(self.root, "library.json"))
        if not isinstance(meta, dict):
            raise IconsError(NO_LIBRARY, "library.json at %s is unreadable" % self.root)
        if int(meta.get("schema", 0)) > SCHEMA:
            raise IconsError(NO_LIBRARY, "the library's schema %s is newer than this program (%d). Update the plugin."
                             % (meta.get("schema"), SCHEMA))
        return meta

    def write_meta(self, meta):
        write_atomic(os.path.join(self.root, "library.json"), json.dumps(meta, ensure_ascii=False, indent=1) + "\n")

    def catalog(self):
        """Every record, read once per mtime; one retry on a parse error (a Keep may be replacing it)."""
        path = os.path.join(self.root, "catalog.json")
        for attempt in (0, 1):
            try:
                st = os.stat(path)
            except OSError:
                return []
            key = (path, st.st_mtime_ns, st.st_size)
            hit = _cache.get(path)
            if hit and hit[0] == key:
                return hit[1]
            try:
                with open(path, encoding="utf-8") as f:
                    entries = json.load(f)
            except ValueError:
                if attempt == 0:
                    time.sleep(0.05)
                    continue
                raise IconsError(NO_LIBRARY, "catalog.json at %s is not JSON" % self.root)
            _cache[path] = (key, entries)
            return entries
        return []

    def by_ref(self):
        return {e["ref"]: e for e in self.catalog()}

    def entry(self, ref):
        e = self.by_ref().get(ref)
        if e is None:
            raise IconsError(NOTHING, "no picture %s in the library" % ref)
        return e

    def write_catalog(self, entries):
        write_atomic(os.path.join(self.root, "catalog.json"), catalog_text(entries))
        _cache.pop(os.path.join(self.root, "catalog.json"), None)

    def sets(self):
        return {s["set"]: s for s in self.meta().get("sets", [])}

    def licences(self):
        return self.meta().get("licences", {})

    def version(self):
        """`1.0` at a release tag, else `1.0+<short commit>` (design 4.6)."""
        ver = str(self.meta().get("version", "0.0"))
        head = git(self.root, "rev-parse", "--short=6", "HEAD", check=False)
        if not head:
            return ver
        tagged = git(self.root, "tag", "--points-at", "HEAD", check=False).split()
        return ver if ("v" + ver) in tagged else "%s+%s" % (ver, head)

    def consumers(self):
        return read_json(os.path.join(self.root, "consumers.json"), []) or []

    def data_uri(self, ref):
        e = self.entry(ref)
        with open(self.path(e["file128"]), "rb") as f:
            data = f.read()
        return "data:%s;base64,%s" % (mime_of(e["file128"]), base64.b64encode(data).decode())

    # --- licences and locks ---------------------------------------------------------------------------

    def licence_text(self, key):
        """The full text a family's licence key ships with: every file `library.json` names for it."""
        info = self.licences().get(key, {})
        parts = []
        for name in info.get("files", []):
            p = self.path(os.path.join("licences", name))
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    parts.append(f.read().strip())
        return "\n\n".join(parts)

    def licences_block(self, entries):
        """LICENCES.txt for the families in `entries`: each family once, with its full text."""
        seen = {}
        for e in entries:
            seen.setdefault(e.get("family", "?"), e.get("licence", "generated"))
        out = []
        for family in sorted(seen, key=family_rank):
            key = seen[family]
            text = self.licence_text(key)
            out.append("== %s (%s) ==" % (family, key))
            if text:
                out.append(text)
            elif key == "generated":
                out.append("generated: no third-party text to show. Pictures drawn by a model; no exclusive right is claimed.")
            else:
                out.append("(no licence text in this library for %s)" % key)
            out.append("")
        return "\n".join(out).rstrip() + "\n"

    # --- checks ---------------------------------------------------------------------------------------

    def check(self, refs=None):
        """Problems with the library, one line each; an empty list is a pass.

        With `refs` (the fast check Keep runs) only those records are hashed; the whole catalog is still
        checked for unique refs."""
        problems = []
        try:
            meta = self.meta()
        except IconsError as e:
            return [e.message]
        lic = meta.get("licences", {})
        sets = {s["set"] for s in meta.get("sets", [])}
        seen = set()
        for e in self.catalog():
            ref = e.get("ref", "")
            if not REF_RE.match(ref) and not (LOMEM_REF_RE.match(ref) and imported_from_lomem(e)):
                problems.append("%s: not a ref (set/id, lower-case words joined by '-')" % ref)
                continue
            if ref in seen:
                problems.append("%s: listed twice" % ref)
            seen.add(ref)
            if refs is not None and ref not in refs:
                continue
            if ref.split("/")[0] not in sets:
                problems.append("%s: set %s is not in library.json" % (ref, ref.split("/")[0]))
            if e.get("licence") not in LICENCE_KEYS or e.get("licence") not in lic:
                problems.append("%s: licence %r has no entry in library.json" % (ref, e.get("licence")))
            if e.get("redistribute", "any") not in REDISTRIBUTE:
                problems.append("%s: redistribute %r" % (ref, e.get("redistribute")))
            for key in ("file", "file128"):
                rel = e.get(key)
                try:
                    if not rel or not os.path.isfile(self.path(rel)):
                        problems.append("%s: %s %s is missing" % (ref, key, rel))
                        continue
                except IconsError as err:
                    problems.append("%s: %s" % (ref, err.message))
                    continue
            f128 = e.get("file128")
            if f128 and os.path.isfile(self.path(f128)) and e.get("sha256") != sha256_file(self.path(f128)):
                problems.append("%s: sha256 of %s does not match the catalog" % (ref, f128))
        for key, info in lic.items():
            for name in info.get("files", []):
                if not os.path.isfile(os.path.join(self.root, "licences", name)):
                    problems.append("licence %s: licences/%s is missing" % (key, name))
        problems += self.check_pins()
        return problems

    def check_pins(self):
        """sources.json pins the first line of an upstream licence (Noto 3D's LICENSE, design 4.3)."""
        problems = []
        sources = read_json(os.path.join(self.root, "sources.json"), {}) or {}
        for s in sources.get("sets", []):
            pin = s.get("licence_check")
            if not pin:
                continue
            p = os.path.join(self.root, pin["file"])
            first = ""
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    first = f.readline().strip()
            if first != pin["first_line"]:
                problems.append("%s: the first line of %s is %r, pinned %r: upstream changed its licence; read it again"
                                % (s.get("set"), pin["file"], first, pin["first_line"]))
        return problems

    # --- who uses what --------------------------------------------------------------------------------

    def uses(self, ref):
        """Every consumer lock entry holding `ref`: [{app, key, ref, sha256, lock}], and the apps with none."""
        found, none = [], []
        for c in self.consumers():
            path = os.path.join(expand(c.get("repo", "")), c.get("lock", ""))
            lock = read_json(path, {}) or {}
            hits = [{"app": c.get("app"), "key": k, "ref": v.get("ref"), "sha256": v.get("sha256", ""),
                     "lock": c.get("lock")}
                    for k, v in sorted((lock.get("entries") or {}).items()) if v.get("ref") == ref]
            if hits:
                found += hits
            else:
                none.append(c.get("app"))
        return found, none

    def dirty(self):
        """`git status --porcelain` lines of the library (drafts/ and build/ are git-ignored)."""
        out = git(self.root, "status", "--porcelain", check=False)
        return [l for l in out.splitlines() if l.strip()]

    def unpushed(self):
        """Commits on this branch not on its upstream; 0 when there is no upstream."""
        out = git(self.root, "rev-list", "--count", "@{u}..HEAD", check=False)
        return int(out) if out.isdigit() else 0


# lomem wrote a few ids in camelCase (mealy-units/fluidOunce); an imported ref keeps lomem's spelling (design 4.3).
LOMEM_REF_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$")


def imported_from_lomem(entry):
    origin = entry.get("origin") or {}
    return origin.get("how") == "imported" and str(origin.get("from", "")).startswith("lomem")


def family_rank(family):
    return FAMILY_ORDER.index(family) if family in FAMILY_ORDER else len(FAMILY_ORDER)


def mime_of(path):
    ext = os.path.splitext(path)[1].lower()
    return {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".svg": "image/svg+xml", ".gif": "image/gif"}.get(ext, "application/octet-stream")


def lock_text(entries):
    """A lock: one line per key, keys sorted, no top-level library line (design 10.1)."""
    keys = sorted(entries)
    lines = ["  %s:%s" % (json.dumps(k, ensure_ascii=False), dumps(entries[k])) for k in keys]
    return '{"entries":{\n' + ",\n".join(lines) + "}}\n" if lines else '{"entries":{}}\n'


def lock_entry(lib, e, sha, size, file=None):
    entry = {"ref": e["ref"], "lib": lib.version(), "sha256": sha, "size": size,
             "family": e.get("family", ""), "licence": e.get("licence", "")}
    if file:
        entry["file"] = file
    return entry


def update_lock(folder, new_entries, lib):
    """Merge entries into `folder/icons.lock.json` and rewrite `LICENCES.txt` for every family the lock holds."""
    path = os.path.join(folder, LOCK_NAME)
    lock = read_json(path, {}) or {}
    entries = dict(lock.get("entries") or {})
    entries.update(new_entries)
    write_atomic(path, lock_text(entries))
    by_ref = lib.by_ref()
    used = []
    for v in entries.values():
        e = by_ref.get(v["ref"]) or {"family": v.get("family"), "licence": v.get("licence")}
        used.append(e)
    write_atomic(os.path.join(folder, LICENCES_NAME), lib.licences_block(used))
    return path


def check_folder(folder, lib=None):
    """A consumer folder against its lock: each file's sha256, and a licence text for each family."""
    problems = []
    lock_path = os.path.join(folder, LOCK_NAME)
    lock = read_json(lock_path)
    if not isinstance(lock, dict):
        return ["%s: no lock file" % lock_path]
    lic_path = os.path.join(folder, LICENCES_NAME)
    lic = ""
    if os.path.isfile(lic_path):
        with open(lic_path, encoding="utf-8") as f:
            lic = f.read()
    for key, v in sorted((lock.get("entries") or {}).items()):
        name = v.get("file")
        if name:
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                problems.append("%s: %s is missing" % (key, name))
            elif sha256_file(p) != v.get("sha256"):
                problems.append("%s: %s does not match the lock (edited by hand?)" % (key, name))
        family = v.get("family", "")
        if ("== %s (" % family) not in lic:
            problems.append("%s: family %s has no text in %s" % (key, family, LICENCES_NAME))
    return problems


def refuse_redistribution(entries, verb):
    """embed, export and gallery refuse `none`; `in-product-only` goes out only through `get --built`."""
    bad = [e["ref"] for e in entries if e.get("redistribute", "any") != "any"]
    if bad:
        raise IconsError(USAGE, "%s refuses %s: its licence does not allow a standalone copy (redistribute is not 'any')"
                         % (verb, ", ".join(bad)))
    return OK
