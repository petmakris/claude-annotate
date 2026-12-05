"""Licences travel with every copy; redistribution rules; the public-repo guard; the Noto pin (design 4.6, 16.12)."""
import json
import os
import re

import pytest

from skills.icons.library import Library, catalog_text, check_folder
from skills.icons.tests.kit import run, run_json

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(SKILL))
IMAGE_EXT = (".webp", ".png", ".jpg", ".jpeg", ".gif", ".svg")
GUARD_LIMIT = 20 * 1024
# The fixture library is the one catalog allowed here: 20 records of plain shapes (contract/make_fixture.py).
FIXTURE_CATALOG = os.path.join("contract", "library", "catalog.json")
PRIVATE = [r"petros-main", r"okimotus", r"/Users/", r"/home/[a-z]", r"gemini-image", r"evooq", r"lomem-mealy",
           r"\bssh main\b", r"@secrets", r"tailnet"]


def guard(root):
    """What the public plugin must never hold (design 4.6): pictures over 20 KB, data:image over 20 KB, a
    catalog.json other than the fixture's, anything under styles/, any icon.json, a private name."""
    bad = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in ("__pycache__", "node_modules")]
        rel_dir = os.path.relpath(dp, root)
        if rel_dir.split(os.sep)[0] == "styles" or os.sep + "styles" + os.sep in os.sep + rel_dir + os.sep:
            bad += ["%s: under styles/" % os.path.join(rel_dir, f) for f in fns]
        for f in fns:
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, root)
            size = os.path.getsize(p)
            if f == "icon.json":
                bad.append("%s: icon.json" % rel)
            if f == "catalog.json" and rel != FIXTURE_CATALOG:
                bad.append("%s: catalog.json" % rel)
            if f.lower().endswith(IMAGE_EXT) and size > GUARD_LIMIT:
                bad.append("%s: picture of %d KB" % (rel, size // 1024))
            if size > GUARD_LIMIT and not f.lower().endswith(IMAGE_EXT):
                try:
                    if "data:image" in open(p, encoding="utf-8", errors="ignore").read():
                        bad.append("%s: data:image in a file of %d KB" % (rel, size // 1024))
                except OSError:
                    pass
            if f.endswith((".py", ".md", ".json", ".js", ".css", ".html", ".txt")) and "licences" not in rel:
                text = open(p, encoding="utf-8", errors="ignore").read()
                for pat in PRIVATE:
                    if re.search(pat, text) and not rel.startswith("tests" + os.sep + "test_licences"):
                        bad.append("%s: private name %s" % (rel, pat))
    return bad


def test_the_public_plugin_holds_no_art_and_no_private_name():
    assert guard(SKILL) == []
    cat = json.load(open(os.path.join(SKILL, FIXTURE_CATALOG)))
    assert len(cat) == 20


@pytest.mark.parametrize("path,data", [
    ("big.webp", b"x" * (GUARD_LIMIT + 1)),
    ("static/pic.png", b"x" * (GUARD_LIMIT + 1)),
    ("page.html", "<img src='data:image/webp;base64,%s'>" % ("A" * GUARD_LIMIT)),
    ("lib/catalog.json", "[]"),
    ("styles/clay/style.json", "{}"),
    ("own/clay/x/icon.json", "{}"),
    ("notes.md", "forward to petros-main over ssh"),
])
def test_the_guard_catches_each_case(tmp_path, path, data):
    p = tmp_path / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    assert guard(str(tmp_path)) != []


def test_export_writes_licences_and_the_lock(env):
    to = env["tmp"] / "ui"
    code, data, _ = run_json(["export", "fluent/camera", "noto/watch", "shared-clay/key", "--to", str(to)])
    assert code == 0
    lock = json.load(open(to / "icons.lock.json"))
    assert sorted(lock["entries"]) == ["camera", "key", "watch"]
    assert lock["entries"]["watch"]["licence"] == "ofl" and lock["entries"]["watch"]["file"] == "watch.webp"
    text = (to / "LICENCES.txt").read_text()
    assert "== Fluent 3D (mit) ==" in text and "MIT License" in text
    assert "== Noto 3D (ofl) ==" in text and "SIL Open Font License" in text and "Apache License" in text
    assert "== Gemini clay (generated) ==" in text
    assert check_folder(str(to)) == []
    raw = (to / "icons.lock.json").read_text().splitlines()
    assert raw[0] == '{"entries":{' and len(raw) == 4 and '"lib"' not in raw[0]


def test_export_renames_one_picture_and_check_folder_catches_a_hand_edit(env):
    to = env["tmp"] / "fleet"
    run(["export", "shared-clay/key", "--name", "machine-main", "--to", str(to)])
    assert (to / "machine-main.webp").is_file()
    (to / "machine-main.webp").write_bytes(b"edited")
    assert check_folder(str(to)) == ["machine-main: machine-main.webp does not match the lock (edited by hand?)"]
    code, _, _ = run(["check", str(to)])
    assert code == 2


def set_redistribute(env, ref, value):
    cat = os.path.join(env["lib"], "catalog.json")
    entries = json.load(open(cat))
    for e in entries:
        if e["ref"] == ref:
            e["redistribute"] = value
    open(cat, "w").write(catalog_text(entries))


def test_none_is_refused_by_embed_export_and_left_out_of_the_gallery(env):
    set_redistribute(env, "fluent/camera", "none")
    assert run(["export", "fluent/camera", "--to", str(env["tmp"] / "x")])[0] == 2
    assert run(["get", "fluent/camera", "--as", "data-uri"])[0] == 2
    page = env["tmp"] / "p.html"
    page.write_text("icon:fluent/camera")
    assert run(["embed", str(page)])[0] == 2
    code, data, _ = run_json(["gallery", "--out", str(env["tmp"] / "g.html")])
    assert data["left_out"] == 1
    assert "fluent/camera" not in (env["tmp"] / "g.html").read_text()


def test_in_product_only_goes_out_only_through_get_built(env):
    set_redistribute(env, "fluent/watch", "in-product-only")
    assert run(["get", "fluent/watch", "--as", "data-uri"])[0] == 2
    assert run(["export", "fluent/watch", "--to", str(env["tmp"] / "x")])[0] == 2
    assert run(["get", "fluent/watch", "--built", "--out", str(env["tmp"] / "app" / "w.webp")])[0] == 0


def test_the_gallery_is_free_sets_only_unless_with_own(env):
    out = env["tmp"] / "g.html"
    code, data, _ = run_json(["gallery", "--out", str(out)])
    text = out.read_text()
    assert data["pictures"] == 13 and "shared-glossy/camera" not in text and "fluent/camera" in text
    assert "read only" in text and "data:image/webp;base64," in text
    code, data, _ = run_json(["gallery", "--out", str(out), "--with-own"])
    assert data["pictures"] == 20


def test_check_fails_when_the_pinned_noto_licence_line_changes(env):
    p = os.path.join(env["lib"], "licences", "noto-ofl.txt")
    text = open(p).read()
    open(p, "w").write("Changed upstream\n" + text)
    problems = Library(env["lib"]).check()
    assert any("noto: the first line of licences/noto-ofl.txt" in x for x in problems)


def test_retire_is_refused_while_used_and_reversible(env):
    import subprocess
    from skills.icons.tests.kit import git_init
    git_init(env["tmp"] / "library")
    app = env["tmp"] / "lomem"
    app.mkdir()
    (app / "used.json").write_text(json.dumps({"entries": {"mealy/movementSource": {"ref": "fluent/watch", "sha256": "9c1e04aa"}}}))
    json.dump([{"app": "lomem", "repo": str(app), "lock": "used.json"}], open(os.path.join(env["lib"], "consumers.json"), "w"))
    subprocess.run(["git", "-C", env["lib"], "commit", "-qam", "consumers"], check=True)
    code, _, err = run(["retire", "fluent/watch"])
    assert code == 2 and "fluent/watch is used by 1 place (mealy/movementSource). Use --replace-with REF." in err
    code, data, _ = run_json(["retire", "fluent/camera"])
    assert code == 0 and data["from"] == "1.0" and data["to"] == "2.0"
    lib = Library(env["lib"])
    assert lib.entry("fluent/camera")["retired"] is True
    assert run_json(["find", "camera"])[1][0]["hits"][0]["ref"] != "fluent/camera"
    assert all(h["ref"] != "fluent/camera" for h in run_json(["find", "camera"])[1][0]["hits"])
    run(["restore", "fluent/camera"])
    assert Library(env["lib"]).entry("fluent/camera")["retired"] is False
