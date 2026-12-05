"""Importers: `import-lomem` (lomem's picture library) and `import-env` (drawings kept elsewhere), design 4.3, T9.

`import-lomem` reads a lomem ref (default `origin/petros/next`, or `--ref <branch>`) through a `git worktree`
on home, never a working tree. It is idempotent: it adds refs the library lacks, never rewrites one, and
reports an own copy whose lomem source changed as `changed` (`--refresh` replaces those). Every ref stays
as lomem wrote it. A dry run writes nothing.

Free sets keep lomem's 72 px thumbs and get a 128 px file each, built from the upstream picture at the
pinned commit (the cache lomem's own fetch keeps on home is read first, then `~/.cache/icons`, then the
network). Own sets get a copy of lomem's runtime file at 128 px.

`import-env` takes folders of drawings (`<slug>/icon.json` with `chosen`, `<n>.webp`, `<n>.raw.webp`) into
`clay/<slug>`; the drawings not chosen stay in the folder as `alt-<n>.webp`.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request

from . import drawing
from .common import HOME_FAIL, NO_LIBRARY, SCHEMA, USAGE, IconsError, expand, state_dir, stamp, write_atomic
from .library import Library, catalog_text, git, sha256_bytes, sha256_file

LOMEM_LIB = "tools/pictures/library"
FREE = {
    "fluent": {"family": "Fluent 3D", "style": "3d", "licence": "mit", "files": ["fluent.txt"]},
    "noto": {"family": "Noto 3D", "style": "3d", "licence": "ofl", "files": ["noto-ofl.txt", "noto-apache.txt"]},
    "noto-flat": {"family": "Noto flat", "style": "flat", "licence": "apache", "files": ["noto-flat.txt"]},
}
LICENCES = {
    "mit": {"name": "MIT", "files": ["fluent.txt"]},
    "ofl": {"name": "SIL Open Font License 1.1 (the Noto 3D README also names Apache 2.0; both texts ship)",
            "files": ["noto-ofl.txt", "noto-apache.txt"]},
    "apache": {"name": "Apache License 2.0", "files": ["noto-flat.txt"]},
    "generated": {"name": "generated: drawn by a model, no exclusive right claimed", "files": []},
    "licensed-private": {"name": "licensed for private use", "files": []},
}
# lomem's licence file -> the library's (noto's Apache text is noto-flat's, the same Apache 2.0).
LICENCE_COPIES = {"fluent.txt": ["fluent.txt"], "noto.txt": ["noto-ofl.txt"], "noto-flat.txt": ["noto-flat.txt", "noto-apache.txt"],
                  "unicode.txt": ["unicode.txt"]}
NOTES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contract", "library", "licences")
HOOK = """#!/bin/sh
# Installed by `icons import-*`: the library has no CI, so a push runs its check first (design 4.6).
exec python3 "%s" check
"""


def style_of_family(family):
    return "glossy" if "glossy" in (family or "").lower() else "clay"


# --- the library skeleton ---------------------------------------------------------------------------------

def init_library(root):
    """A new library folder: library.json, an empty catalog, .gitignore, consumers.json, licence notes, git."""
    os.makedirs(root, exist_ok=True)
    if not os.path.isfile(os.path.join(root, "library.json")):
        meta = {"schema": SCHEMA, "version": "1.0", "sets": [
            {"set": "clay", "family": "Gemini clay", "style": "clay", "licence": "generated", "redistribute": "any", "kind": "own"},
            {"set": "glossy", "family": "Gemini glossy", "style": "glossy", "licence": "generated", "redistribute": "any", "kind": "own"}],
            "styles": ["clay", "glossy"], "licences": LICENCES}
        write_atomic(os.path.join(root, "library.json"), json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
    for name, text in ((".gitignore", "drafts/\nbuild/\n"), ("catalog.json", "[]\n"), ("consumers.json", "[]\n"),
                       ("aliases.json", "{}\n")):
        p = os.path.join(root, name)
        if not os.path.isfile(p):
            write_atomic(p, text)
    os.makedirs(os.path.join(root, "licences"), exist_ok=True)
    gem = os.path.join(root, "licences", "gemini.txt")
    if not os.path.isfile(gem) and os.path.isfile(os.path.join(NOTES_DIR, "gemini.txt")):
        shutil.copyfile(os.path.join(NOTES_DIR, "gemini.txt"), gem)
    if not os.path.isdir(os.path.join(root, ".git")):
        git(root, "init", "-q", "-b", "main")
    return Library(root)


def install_hook(lib):
    """The library's pre-push hook runs `icons check` (design 4.6)."""
    hooks = git(lib.root, "rev-parse", "--git-path", "hooks", check=False)
    if not hooks:
        return None
    hooks = hooks if os.path.isabs(hooks) else os.path.join(lib.root, hooks)
    os.makedirs(hooks, exist_ok=True)
    path = os.path.join(hooks, "pre-push")
    cli = os.environ.get("ICONS_CLI") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons.py")
    write_atomic(path, HOOK % cli, mode=0o755)
    return path


def ensure_set(meta, set_, info):
    if not any(s["set"] == set_ for s in meta["sets"]):
        meta["sets"].append(dict({"set": set_}, **info))


# --- lomem ------------------------------------------------------------------------------------------------

class Worktree:
    """A detached worktree of one commit of a repo, removed on exit."""

    def __init__(self, repo, commit):
        self.repo, self.commit = repo, commit
        self.path = tempfile.mkdtemp(prefix="lomem-%s-" % commit[:7], dir=state_dir())

    def __enter__(self):
        os.rmdir(self.path)
        git(self.repo, "worktree", "add", "-q", "--detach", self.path, self.commit, timeout=600)
        return self.path

    def __exit__(self, *exc):
        git(self.repo, "worktree", "remove", "--force", self.path, check=False, timeout=600)
        shutil.rmtree(self.path, ignore_errors=True)


def resolve_ref(repo, ref, fetch=True):
    """The commit of `origin/<ref>` after a fetch (a fetch that fails offline uses what is there)."""
    branch = ref[len("origin/"):] if ref.startswith("origin/") else ref
    if fetch:
        git(repo, "fetch", "-q", "origin", branch, check=False, timeout=300)
    commit = git(repo, "rev-parse", "--verify", "-q", "origin/%s^{commit}" % branch, check=False)
    if not commit:
        commit = git(repo, "rev-parse", "--verify", "-q", "%s^{commit}" % branch, check=False)
    if not commit:
        raise IconsError(USAGE, "lomem has no branch %s" % ref)
    return "origin/%s" % branch, commit


def upstream_png(set_, entry, family_index, sources, fetch_url=None):
    """The upstream 512 px picture of a free-set entry: lomem's cache on home, ours, then the network."""
    fam = next((f for f in sources.get("families", []) if f.get("family") == set_), None)
    idx = family_index.get(set_, {}).get(entry["ref"].split("/", 1)[1])
    if not fam or not idx or not idx.get("upstream"):
        return None
    commit = fam["commit"]
    name = "%s-%s.png" % (commit[:12], entry["ref"].split("/", 1)[1])
    for cache in (expand("~/.cache/lomem/pictures/%s" % set_), expand("~/.cache/icons/%s" % set_)):
        p = os.path.join(cache, name)
        if os.path.isfile(p):
            return open(p, "rb").read()
    url = fam["fileUrl"].replace("<commit>", commit).replace("<path>", urllib.request.quote(idx["upstream"]))
    data = (fetch_url or _fetch)(url)
    if data:
        cache = expand("~/.cache/icons/%s" % set_)
        os.makedirs(cache, exist_ok=True)
        write_atomic(os.path.join(cache, name), data)
    return data


def _fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.read()
    except OSError:
        return None


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _built_128(data):
    """The built rule on picture bytes; a 128 px WebP is returned as it is (byte-exact)."""
    from .copyout import imaging
    from .cutout import build_128

    Image = imaging()
    img = Image.open(io.BytesIO(data))
    if img.format == "WEBP" and img.size == (128, 128):
        return data
    out = io.BytesIO()
    build_128(img.convert("RGBA")).save(out, "WEBP", quality=90, method=6)
    return out.getvalue()


def import_lomem(lib_root, repo, ref="petros/next", apply=False, refresh=False, fetch=True, fetch_url=None):
    """Plan, and with `apply` do, the import. Returns the report the CLI prints (screen T9)."""
    repo = expand(repo)
    if not os.path.isdir(os.path.join(repo, ".git")) and not os.path.isfile(os.path.join(repo, ".git")):
        raise IconsError(USAGE, "no lomem repo at %s (config.json lomem_repo)" % repo)
    label, commit = resolve_ref(repo, ref, fetch=fetch)
    with Worktree(repo, commit) as wt:
        src = os.path.join(wt, LOMEM_LIB)
        catalog = _read_json(os.path.join(src, "catalog.json"))
        if not isinstance(catalog, list):
            raise IconsError(USAGE, "%s has no %s/catalog.json" % (label, LOMEM_LIB))
        sources = _read_json(os.path.join(src, "sources.json"), {}) or {}
        family_index = {}
        for set_ in FREE:
            rows = _read_json(os.path.join(src, "%s.json" % set_), []) or []
            family_index[set_] = {r["id"]: r for r in rows}
        places = {}
        apps_dir = os.path.join(wt, "apps")
        for app in sorted(os.listdir(apps_dir)) if os.path.isdir(apps_dir) else []:
            p = os.path.join(apps_dir, app, "frontend", "src", "pictures", "places.json")
            if os.path.isfile(p):
                places[app] = {k: v.get("picture") for k, v in (_read_json(p, {}) or {}).get("places", {}).items()}
        exists = os.path.isfile(os.path.join(expand(lib_root), "library.json"))
        lib = Library(lib_root) if exists else None
        have = lib.by_ref() if lib else {}
        report = {"source": label, "commit": commit[:7], "dry_run": not apply, "free": {}, "own": {},
                  "thumbs": 0, "thumbs_match": 0, "built_128": 0, "own_total": 0, "own_match": 0, "kept": 0,
                  "new": 0, "renamed": 0, "collisions": 0, "changed": [], "missing_files": [],
                  "places": {}, "places_missing": [], "licences": 0}
        plan = []
        for e in catalog:
            ref = e["ref"]
            set_ = ref.split("/", 1)[0]
            free = set_ in FREE
            bucket = report["free"] if free else report["own"]
            bucket[set_] = bucket.get(set_, 0) + 1
            file_path = os.path.join(wt, e["file"])
            if not os.path.isfile(file_path):
                report["missing_files"].append(ref)
                continue
            src_sha = sha256_file(file_path)
            if free:
                report["thumbs"] += 1
            else:
                report["own_total"] += 1
            old = have.get(ref)
            if old is not None:
                origin = old.get("origin") or {}
                if origin.get("how") != "imported" or not str(origin.get("from", "")).startswith("lomem"):
                    report["collisions"] += 1
                    continue
                if origin.get("source_sha256") != src_sha:
                    report["changed"].append(ref)
                    if refresh:
                        plan.append((e, src_sha, True))
                        continue
                report["kept"] += 1
                if free:
                    report["thumbs_match"] += 1
                else:
                    report["own_match"] += 1
                continue
            report["new"] += 1
            if free:
                report["thumbs_match"] += 1
            else:
                report["own_match"] += 1
            plan.append((e, src_sha, False))
        known = set(have) | {e["ref"] for e in catalog}
        for app, ps in places.items():
            report["places"][app] = len(ps)
            for place, pic in sorted(ps.items()):
                if pic not in known:
                    report["places_missing"].append("%s/%s: %s" % (app, place, pic))
        report["licences"] = len([n for n in LICENCE_COPIES if os.path.isfile(os.path.join(src, "licences", n))])
        if not apply:
            report["built_128"] = sum(1 for e, _, _ in plan if e["ref"].split("/")[0] in FREE)
            return report
        with drawing.flock("lock"):
            lib = init_library(expand(lib_root)) if lib is None else lib
            report.update(_apply_lomem(lib, wt, src, plan, sources, family_index, commit, label, fetch_url))
            install_hook(lib)
        return report


def _apply_lomem(lib, wt, src, plan, sources, family_index, commit, label, fetch_url):
    meta = lib.meta()
    entries = lib.catalog()
    index = {e["ref"]: i for i, e in enumerate(entries)}
    touched = set()
    built, unbuilt = 0, []
    today = stamp()[:10]
    for e, src_sha, replace in plan:
        ref = e["ref"]
        set_, id_ = ref.split("/", 1)
        data = open(os.path.join(wt, e["file"]), "rb").read()
        if set_ in FREE:
            info = FREE[set_]
            ensure_set(meta, set_, {"family": info["family"], "style": info["style"], "licence": info["licence"],
                                    "redistribute": "any", "kind": "free"})
            thumb = "thumbs/%s/%s.webp" % (set_, id_)
            write_atomic(lib.path(thumb), data)
            touched.add("thumbs/%s" % set_)
            up = upstream_png(set_, e, family_index, sources, fetch_url)
            file128 = "free/%s/%s.webp" % (set_, id_)
            if up is None:
                unbuilt.append(ref)
                continue
            out = _built_128(up)
            write_atomic(lib.path(file128), out)
            touched.add("free/%s" % set_)
            built += 1
            record = {"ref": ref, "family": info["family"], "name": e.get("name", id_), "group": e.get("group", ""),
                      "keywords": e.get("keywords", {}), "file": thumb, "file128": file128, "style": info["style"],
                      "sizes": [72, 128], "tone": "any", "sha256": sha256_bytes(out), "licence": info["licence"],
                      "redistribute": "any",
                      "origin": {"how": "imported", "from": "lomem %s" % today, "source": e["file"],
                                 "source_sha256": src_sha, "commit": commit[:12]},
                      "retired": False, "new": False}
        else:
            style = style_of_family(e.get("family"))
            ensure_set(meta, set_, {"family": e.get("family", "Gemini clay"), "style": style, "licence": "generated",
                                    "redistribute": "any", "kind": "own", "owner": "lomem"})
            out = _built_128(data)
            file128 = "own/%s/%s/128.webp" % (set_, id_)
            write_atomic(lib.path(file128), out)
            touched.add("own/%s" % set_)
            record = {"ref": ref, "family": e.get("family", "Gemini clay"), "name": e.get("name", id_),
                      "group": e.get("group", ""), "keywords": e.get("keywords", {}), "file": file128,
                      "file128": file128, "style": style, "sizes": [128], "tone": "any", "sha256": sha256_bytes(out),
                      "licence": "generated", "redistribute": "any",
                      "origin": {"how": "imported", "from": "lomem %s" % today, "source": e["file"],
                                 "source_sha256": src_sha, "commit": commit[:12]},
                      "retired": False, "new": False}
        if replace and ref in index:
            entries[index[ref]] = record
        else:
            index[ref] = len(entries)
            entries.append(record)
    for name, targets in LICENCE_COPIES.items():
        p = os.path.join(src, "licences", name)
        if os.path.isfile(p):
            for t in targets:
                shutil.copyfile(p, lib.path("licences/%s" % t))
    sources_out = {"from": label, "commit": commit, "sets": []}
    for fam in sources.get("families", []):
        s = {"set": fam["family"], "repo": fam.get("repo"), "commit": fam.get("commit"),
             "licence": FREE.get(fam["family"], {}).get("licence"), "redistribute": "any", "licence_text": fam.get("licence")}
        if fam["family"] == "noto":
            first = ""
            p = lib.path("licences/noto-ofl.txt")
            if os.path.isfile(p):
                first = open(p, encoding="utf-8").readline().strip()
            s["licence_check"] = {"file": "licences/noto-ofl.txt", "first_line": first}
            s["note"] = ("The repo's LICENSE is the OFL 1.1 text and fonts/LICENSE does not exist at this commit; the "
                         "README says images are Apache 2.0 and links ./LICENSE. Recorded as ofl; both texts ship.")
        sources_out["sets"].append(s)
    if sources.get("cldr"):
        sources_out["cldr"] = sources["cldr"]
    write_atomic(lib.path("sources.json"), json.dumps(sources_out, ensure_ascii=False, indent=1) + "\n")
    write_atomic(lib.path("NOTICE"), notice_text(sources_out))
    meta["licences"] = dict(LICENCES, **{k: v for k, v in meta.get("licences", {}).items() if k not in LICENCES})
    lib.write_meta(meta)
    lib.write_catalog(entries)
    paths = sorted(touched) + ["catalog.json", "library.json", "sources.json", "NOTICE", "licences", ".gitignore",
                               "consumers.json", "aliases.json"]
    paths = [p for p in paths if os.path.exists(lib.path(p))]
    git(lib.root, "add", "--", *paths)
    commit_out = None
    staged = subprocess.run(["git", "-C", lib.root, "diff", "--cached", "--quiet", "--"] + paths).returncode != 0
    if staged:
        git(lib.root, "commit", "-q", "-m", "import lomem %s (%s)" % (commit[:7], label), "--", *paths)
        commit_out = git(lib.root, "rev-parse", "--short=6", "HEAD")
    return {"built_128": built, "unbuilt": unbuilt, "library_commit": commit_out, "icons": len(entries)}


def notice_text(sources):
    lines = ["Icon library: notices", "",
             "Pictures of the free sets were trimmed, centred and re-encoded as WebP (72 px and 128 px).",
             "Noto 3D refs say noto/, never \"Noto Color Emoji\".", ""]
    for s in sources.get("sets", []):
        lines.append("%s: %s, from %s at %s. Files were changed. Licence text: licences/%s"
                     % (s["set"], s.get("licence_text") or s.get("licence"), s.get("repo"), (s.get("commit") or "")[:12],
                        ", licences/".join(FREE.get(s["set"], {}).get("files", []))))
    if sources.get("cldr"):
        lines.append("Keywords: %s (%s). Licence text: licences/unicode.txt" % (sources["cldr"].get("title"), sources["cldr"].get("licence")))
    lines.append("Gemini drawings (sets clay, glossy and lomem's own): licence 'generated'; see licences/gemini.txt.")
    return "\n".join(lines) + "\n"


# --- env drawings -----------------------------------------------------------------------------------------

def manifest(folder):
    """{relative path: sha256} of every picture and icon.json under `folder`."""
    out = {}
    for slug in sorted(os.listdir(folder)):
        d = os.path.join(folder, slug)
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if name.endswith(".webp") or name == "icon.json":
                out["%s/%s" % (slug, name)] = sha256_file(os.path.join(d, name))
    return out


def import_env(lib_root, folder, apply=False, sent=None):
    """Plan, and with `apply` do, the import of drawing folders into `clay/<slug>` (screen T9)."""
    folder = expand(folder)
    if not os.path.isdir(folder):
        raise IconsError(USAGE, "no folder %s" % folder)
    got = manifest(folder)
    drawings = [p for p in got if p.endswith(".webp") and not p.endswith(".raw.webp")]
    report = {"folder": folder, "dry_run": not apply, "folders": 0, "refs": 0, "alternates": 0,
              "drawings": len(drawings), "arrived": len(drawings), "sha256_match": len(drawings), "collisions": 0,
              "items": []}
    if sent is not None:
        sent_drawings = [p for p in sent if p.endswith(".webp") and not p.endswith(".raw.webp")]
        report["drawings"] = len(sent_drawings)
        report["arrived"] = len([p for p in sent_drawings if p in got])
        report["sha256_match"] = len([p for p in sent_drawings if got.get(p) == sent[p]])
    lib = Library(lib_root) if os.path.isfile(os.path.join(expand(lib_root), "library.json")) else None
    have = lib.by_ref() if lib else {}
    plans = []
    for slug in sorted(os.listdir(folder)):
        d = os.path.join(folder, slug)
        meta = _read_json(os.path.join(d, "icon.json"))
        if not os.path.isdir(d) or not isinstance(meta, dict):
            continue
        report["folders"] += 1
        numbers = [x["n"] for x in meta.get("drawings", []) if os.path.isfile(os.path.join(d, "%d.webp" % x["n"]))]
        if not numbers:
            continue
        chosen = meta.get("chosen") or numbers[-1]
        ref = "clay/%s" % slug
        if ref in have:
            report["collisions"] += 1
            continue
        report["refs"] += 1
        alts = [n for n in numbers if n != chosen]
        report["alternates"] += len(alts)
        report["items"].append({"ref": ref, "chosen": chosen, "alternates": alts})
        plans.append((slug, d, meta, chosen, alts))
    if not apply:
        return report
    from .copyout import imaging
    from .cutout import build_128, tone_of

    Image = imaging()
    with drawing.flock("lock"):
        lib = init_library(expand(lib_root)) if lib is None else lib
        entries = lib.catalog()
        paths = []
        for slug, d, meta, chosen, alts in plans:
            rel = "own/clay/%s" % slug
            out = lib.path(rel)
            os.makedirs(out, exist_ok=True)
            img = Image.open(os.path.join(d, "%d.webp" % chosen)).convert("RGBA")
            img.save(os.path.join(out, "512.webp"), "WEBP", quality=90, method=4)
            small = build_128(img)
            small.save(os.path.join(out, "128.webp"), "WEBP", quality=90, method=6)
            raw = os.path.join(d, "%d.raw.webp" % chosen)
            if os.path.isfile(raw):
                shutil.copyfile(raw, os.path.join(out, "raw.webp"))
            for n in alts:
                Image.open(os.path.join(d, "%d.webp" % n)).convert("RGBA").save(
                    os.path.join(out, "alt-%d.webp" % n), "WEBP", quality=90, method=4)
            drawn = next((x for x in meta.get("drawings", []) if x["n"] == chosen), {})
            info = {"subject": meta.get("subject", ""), "style": "clay", "model": drawn.get("model"),
                    "prompt": "", "date": drawn.get("drawn_at", stamp()[:10]), "from": "env",
                    "clear": drawn.get("clear"), "parent": None, "how": drawn.get("how")}
            write_atomic(os.path.join(out, "icon.json"), json.dumps(info, ensure_ascii=False, indent=1) + "\n")
            name = slug.replace("-", " ")
            entries.append({"ref": "clay/%s" % slug, "family": "Gemini clay", "name": name, "group": "",
                            "keywords": {"en": [name] + slug.split("-")[:3], "el": [], "es": [], "fr": [], "it": []},
                            "file": rel + "/128.webp", "file128": rel + "/128.webp", "style": "clay",
                            "sizes": [128, 512], "tone": tone_of(small), "sha256": sha256_file(os.path.join(out, "128.webp")),
                            "licence": "generated", "redistribute": "any",
                            "origin": {"how": "imported", "from": "env %s" % stamp()[:10]},
                            "retired": False, "new": True})
            paths.append(rel)
        lib.write_catalog(entries)
        if paths:
            git(lib.root, "add", "--", "catalog.json", *paths)
            git(lib.root, "commit", "-q", "-m", "import %d drawings into clay/" % len(paths), "--", "catalog.json", *paths)
            report["library_commit"] = git(lib.root, "rev-parse", "--short=6", "HEAD")
        install_hook(lib)
    return report
