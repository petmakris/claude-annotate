"""import-lomem through a worktree of origin/<branch>, idempotent, --ref, --refresh; import-env (design 4.3, T9)."""
import io
import json
import os
import shutil
import subprocess

import pytest

pytest.importorskip("numpy")
PIL = pytest.importorskip("PIL.Image")

from skills.icons import importers  # noqa: E402
from skills.icons.library import Library, sha256_file  # noqa: E402
from skills.icons.tests.kit import FIXTURE, git_out, run, run_json, set_config  # noqa: E402

FLUENT = "1ffb34c752ecf5d402f04cfb4b392c77f57c54bc"


def webp(size, colour=(200, 40, 40, 255)):
    img = PIL.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(colour, (size // 4, size // 4, size * 3 // 4, size * 3 // 4))
    buf = io.BytesIO()
    img.save(buf, "WEBP" if size != 512 else "PNG")
    return buf.getvalue()


def sh(*args, cwd=None):
    subprocess.run(list(args), cwd=cwd, check=True, capture_output=True)


def commit_all(repo, msg):
    sh("git", "-C", str(repo), "add", "-A")
    sh("git", "-C", str(repo), "-c", "user.email=t@example.com", "-c", "user.name=T", "-c", "commit.gpgsign=false",
       "commit", "-q", "-m", msg)


@pytest.fixture
def lomem(env, tmp_path, monkeypatch):
    """An upstream lomem with petros/next, and a clone of it (the repo the importer reads)."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    up = tmp_path / "lomem-origin"
    lib = up / "tools/pictures/library"
    (lib / "thumbs/fluent").mkdir(parents=True)
    (lib / "licences").mkdir()
    for name in ("fluent.txt", "noto-flat.txt"):
        shutil.copy(os.path.join(FIXTURE, "licences", name), lib / "licences" / name)
    shutil.copy(os.path.join(FIXTURE, "licences", "noto-ofl.txt"), lib / "licences" / "noto.txt")
    (lib / "thumbs/fluent/camera.webp").write_bytes(webp(72))
    (lib / "thumbs/fluent/watch.webp").write_bytes(webp(72, (40, 40, 200, 255)))
    food = up / "apps/mealy/backend/assets/food-pictures"
    food.mkdir(parents=True)
    (food / "almonds.webp").write_bytes(webp(128, (180, 120, 60, 255)))
    units = up / "apps/mealy/frontend/assets/unit-icons"
    units.mkdir(parents=True)
    (units / "bowl.png").write_bytes(webp(512))
    kw = {"en": ["camera"], "el": ["κάμερα"], "es": ["cámara"], "fr": ["appareil"], "it": ["fotocamera"]}
    catalog = [
        {"ref": "fluent/camera", "family": "Fluent 3D", "name": "camera", "group": "light-video", "keywords": kw, "file": "tools/pictures/library/thumbs/fluent/camera.webp"},
        {"ref": "fluent/watch", "family": "Fluent 3D", "name": "watch", "group": "time", "keywords": kw, "file": "tools/pictures/library/thumbs/fluent/watch.webp"},
        {"ref": "mealy-foods/almonds", "family": "Gemini clay", "name": "almonds", "group": "nuts", "keywords": kw, "file": "apps/mealy/backend/assets/food-pictures/almonds.webp"},
        {"ref": "mealy-units/bowl", "family": "Gemini clay", "name": "bowl", "group": "units", "keywords": kw, "file": "apps/mealy/frontend/assets/unit-icons/bowl.png"},
    ]
    (lib / "catalog.json").write_text(json.dumps(catalog))
    (lib / "fluent.json").write_text(json.dumps([{"id": "camera", "upstream": "assets/Camera/3D/camera_3d.png"},
                                                 {"id": "watch", "upstream": "assets/Watch/3D/watch_3d.png"}]))
    (lib / "sources.json").write_text(json.dumps({"families": [
        {"family": "fluent", "title": "Fluent 3D", "repo": "microsoft/fluentui-emoji", "commit": FLUENT,
         "licence": "MIT License.", "fileUrl": "https://example.invalid/<commit>/<path>"}]}))
    places = up / "apps/mealy/frontend/src/pictures"
    places.mkdir(parents=True)
    (places / "places.json").write_text(json.dumps({"places": {
        "movementSource": {"picture": "fluent/watch"}, "snack": {"picture": "mealy-foods/almonds"}}}))
    sh("git", "init", "-q", "-b", "petros/next", str(up))
    commit_all(up, "pictures")
    cache = tmp_path / "home/.cache/lomem/pictures/fluent"
    cache.mkdir(parents=True)
    for id_ in ("camera", "watch"):
        (cache / ("%s-%s.png" % (FLUENT[:12], id_))).write_bytes(webp(512))
    clone = tmp_path / "lomem"
    sh("git", "clone", "-q", str(up), str(clone))
    shutil.rmtree(env["lib"])
    set_config(env, lomem_repo=str(clone), library=env["lib"])
    for k, v in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"), ("GIT_COMMITTER_NAME", "T"),
                 ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(k, v)
    return {"origin": up, "clone": clone}


def test_the_dry_run_counts_and_writes_nothing(env, lomem):
    code, data, err = run_json(["import-lomem"])
    assert code == 0, err
    assert data["source"] == "origin/petros/next" and data["dry_run"] is True
    assert data["free"] == {"fluent": 2} and data["own"] == {"mealy-foods": 1, "mealy-units": 1}
    assert data["thumbs"] == 2 and data["own_total"] == 2 and data["new"] == 4 and data["renamed"] == 0
    assert data["places"] == {"mealy": 2} and data["places_missing"] == []
    assert not os.path.exists(env["lib"])
    assert git_out(lomem["clone"], "worktree", "list").count("\n") == 0


def test_apply_imports_every_ref_as_it_is_and_installs_the_hook(env, lomem):
    code, data, err = run_json(["import-lomem", "--apply"])
    assert code == 0, err
    lib = Library(env["lib"])
    refs = sorted(lib.by_ref())
    assert refs == ["fluent/camera", "fluent/watch", "mealy-foods/almonds", "mealy-units/bowl"]
    cam = lib.entry("fluent/camera")
    assert cam["file"] == "thumbs/fluent/camera.webp" and cam["file128"] == "free/fluent/camera.webp"
    assert cam["licence"] == "mit" and cam["sizes"] == [72, 128]
    alm = lib.entry("mealy-foods/almonds")
    src = os.path.join(lomem["origin"], "apps/mealy/backend/assets/food-pictures/almonds.webp")
    assert open(lib.path(alm["file128"]), "rb").read() == open(src, "rb").read()   # a 128 WebP is copied byte for byte
    assert alm["origin"]["source_sha256"] == sha256_file(src) and alm["licence"] == "generated"
    bowl = lib.entry("mealy-units/bowl")
    assert PIL.open(lib.path(bowl["file128"])).size == (128, 128)
    assert lib.check() == []
    assert os.path.isfile(os.path.join(env["lib"], ".git/hooks/pre-push"))
    assert git_out(env["lib"], "log", "-1", "--format=%s").startswith("import lomem ")
    assert open(lib.path("licences/noto-apache.txt")).read() == open(lib.path("licences/noto-flat.txt")).read()


def test_running_it_again_changes_nothing_and_reports_a_changed_source(env, lomem):
    run(["import-lomem", "--apply"])
    head = git_out(env["lib"], "rev-parse", "HEAD")
    code, data, _ = run_json(["import-lomem", "--apply"])
    assert data["new"] == 0 and data["kept"] == 4 and data["changed"] == []
    assert git_out(env["lib"], "rev-parse", "HEAD") == head
    food = lomem["origin"] / "apps/mealy/backend/assets/food-pictures/almonds.webp"
    food.write_bytes(webp(128, (10, 200, 10, 255)))
    commit_all(lomem["origin"], "redraw almonds")
    code, data, _ = run_json(["import-lomem"])
    assert data["changed"] == ["mealy-foods/almonds"]
    code, data, _ = run_json(["import-lomem", "--apply", "--refresh"])
    lib = Library(env["lib"])
    assert lib.entry("mealy-foods/almonds")["origin"]["source_sha256"] == sha256_file(str(food))
    assert len(lib.catalog()) == 4


def test_ref_reads_another_branch(env, lomem):
    run(["import-lomem", "--apply"])
    sh("git", "-C", str(lomem["origin"]), "checkout", "-q", "-b", "petros/plan-x")
    cat_path = lomem["origin"] / "tools/pictures/library/catalog.json"
    cat = json.loads(cat_path.read_text())
    food = lomem["origin"] / "apps/mealy/backend/assets/food-pictures/figs.webp"
    food.write_bytes(webp(128, (90, 30, 90, 255)))
    cat.append(dict(cat[2], ref="mealy-foods/figs", name="figs", file="apps/mealy/backend/assets/food-pictures/figs.webp"))
    cat_path.write_text(json.dumps(cat))
    commit_all(lomem["origin"], "figs")
    code, data, _ = run_json(["import-lomem", "--apply", "--ref", "petros/plan-x"])
    assert data["source"] == "origin/petros/plan-x" and data["new"] == 1
    assert "mealy-foods/figs" in Library(env["lib"]).by_ref()


def test_a_place_whose_picture_is_nowhere_is_reported(env, lomem):
    p = lomem["origin"] / "apps/mealy/frontend/src/pictures/places.json"
    p.write_text(json.dumps({"places": {"weight": {"picture": "shared-glossy/scale"}}}))
    commit_all(lomem["origin"], "place")
    code, data, _ = run_json(["import-lomem"])
    assert data["places_missing"] == ["mealy/weight: shared-glossy/scale"]


def test_check_against_compares_own_copies_with_lomems_files(env, lomem):
    run(["import-lomem", "--apply"])
    code, data, _ = run_json(["check", "--against", str(lomem["origin"])])
    assert code == 0 and data["checked"] == 2
    (lomem["origin"] / "apps/mealy/backend/assets/food-pictures/almonds.webp").write_bytes(b"x")
    code, data, _ = run_json(["check", "--against", str(lomem["origin"])])
    assert code == 2 and "mealy-foods/almonds" in data["problems"][0]


def env_drawings(root):
    from skills.icons.tests.kit import mint_picture
    for slug, numbers, chosen in (("desktop-tower-white", [1, 2], 2), ("laptop-graphite-blue", [1], 1)):
        d = root / slug
        d.mkdir(parents=True)
        for n in numbers:
            img = PIL.new("RGBA", (64, 64), (0, 0, 0, 0))
            img.paste((240, 240, 240, 255), (8, 8, 56, 56))
            img.save(d / ("%d.webp" % n), "WEBP", lossless=True)
            PIL.open(io.BytesIO(mint_picture(64))).save(d / ("%d.raw.webp" % n), "WEBP")
        (d / "icon.json").write_text(json.dumps({"slug": slug, "subject": "a computer", "chosen": chosen,
                                                 "drawings": [{"n": n, "drawn_at": "2026-12-05", "how": "added", "model": None,
                                                               "clear": 0.79} for n in numbers]}))


def test_import_env_dry_run_and_apply(env, tmp_path):
    src = tmp_path / "drawings"
    env_drawings(src)
    subprocess.run(["git", "-C", env["lib"], "init", "-q", "-b", "main"], check=True)
    for k, v in (("user.email", "t@example.com"), ("user.name", "T"), ("commit.gpgsign", "false")):
        subprocess.run(["git", "-C", env["lib"], "config", k, v], check=True)
    code, data, _ = run_json(["import-env", str(src)])
    assert data["refs"] == 2 and data["alternates"] == 1 and data["drawings"] == 3 and data["arrived"] == 3
    assert data["dry_run"] is True
    code, out, _ = run(["import-env", str(src)])
    assert out.startswith("arrived  3 of 3 on home     dry run: clay 2   alternates 1   sha256 match 3   0 collisions")
    code, data, _ = run_json(["import-env", str(src), "--apply"])
    lib = Library(env["lib"])
    e = lib.entry("clay/desktop-tower-white")
    folder = os.path.join(env["lib"], "own/clay/desktop-tower-white")
    assert sorted(os.listdir(folder)) == ["128.webp", "512.webp", "alt-1.webp", "icon.json", "raw.webp"]
    assert e["origin"]["how"] == "imported" and e["licence"] == "generated"
    code, data, _ = run_json(["import-env", str(src)])
    assert data["collisions"] == 2 and data["refs"] == 0


def test_a_sent_manifest_counts_what_arrived(env, tmp_path):
    src = tmp_path / "drawings"
    env_drawings(src)
    sent = importers.manifest(str(src))
    sent["laptop-graphite-blue/9.webp"] = "0" * 64
    sent["desktop-tower-white/1.webp"] = "f" * 64
    rep = importers.import_env(env["lib"], str(src), sent=sent)
    assert rep["drawings"] == 4 and rep["arrived"] == 3 and rep["sha256_match"] == 2
