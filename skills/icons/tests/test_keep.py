"""Keep, all or nothing (design 9.5): rollback at every step, the journal after a kill, ids, flock, the tree."""
import io
import json
import os
import subprocess
import sys
import threading
import time

import pytest

pytest.importorskip("numpy")
PIL = pytest.importorskip("PIL.Image")

from skills.icons import keep as keeping, requests as rq  # noqa: E402
from skills.icons.common import IconsError  # noqa: E402
from skills.icons.library import Library  # noqa: E402
from skills.icons.tests.kit import git_init, git_out, mint_picture, run, run_json  # noqa: E402

KW = {"en": ["pocket watch", "watch"], "el": ["ρολόι"], "es": ["reloj"], "fr": ["montre"], "it": ["orologio"]}


def drafted(env, name="pocket watch", style="glossy", kw=KW, rid="r-7f3a"):
    """A ready draw request with one candidate in drafts/, in a git library."""
    from skills.icons.cutout import cutout

    lib = env["lib"]
    if not os.path.isdir(os.path.join(lib, ".git")):
        git_init(env["tmp"] / "library")
    folder = os.path.join(lib, "drafts", rid)
    os.makedirs(folder, exist_ok=True)
    raw = PIL.open(io.BytesIO(mint_picture(256))).convert("RGB")
    raw.save(os.path.join(folder, "1.raw.webp"), "WEBP")
    cut, clear = cutout(raw)
    cut.save(os.path.join(folder, "1.webp"), "WEBP")
    item = {"id": rid, "proto": 2, "kind": "draw", "state": "ready", "text": name, "style": style, "n": 1,
            "from": "page", "created": "2026-12-05T10:00:00Z",
            "candidates": [{"n": 1, "file": "drafts/%s/1.webp" % rid, "raw": "drafts/%s/1.raw.webp" % rid, "clear": round(clear, 2)}],
            "suggest": {"name": name, "group": "accessories", "keywords": kw}}
    env["daemon"].put("req-" + rid, item)
    return item


def snapshot(lib):
    out = {}
    for dp, dns, fns in os.walk(lib):
        dns[:] = [d for d in dns if d not in (".git", "drafts")]
        for f in fns:
            p = os.path.join(dp, f)
            out[os.path.relpath(p, lib)] = open(p, "rb").read()
    return out


def test_keep_writes_the_entry_commits_its_paths_and_marks_the_request(env):
    drafted(env)
    code, data, err = run_json(["keep", "r-7f3a", "1"])
    assert code == 0, err
    assert data["ref"] == "glossy/pocket-watch" and data["pushed"] is False
    lib = Library(env["lib"])
    e = lib.entry("glossy/pocket-watch")
    assert e["licence"] == "generated" and e["new"] is True and e["sizes"] == [128, 512]
    for f in ("128.webp", "512.webp", "raw.webp", "icon.json"):
        assert os.path.isfile(os.path.join(env["lib"], "own/glossy/pocket-watch", f))
    assert git_out(env["lib"], "log", "-1", "--format=%s") == "add glossy/pocket-watch"
    assert git_out(env["lib"], "status", "--porcelain") == ""
    assert env["daemon"].get("req-r-7f3a")["state"] == "kept"
    assert lib.check() == []


@pytest.mark.parametrize("step", ["temp", "move", "catalog", "ledger", "check", "add", "commit"])
def test_a_failure_at_any_step_before_the_commit_puts_every_file_back(env, monkeypatch, step):
    drafted(env)
    before = snapshot(env["lib"])
    head = git_out(env["lib"], "rev-parse", "HEAD")
    monkeypatch.setenv("ICONS_FAIL_AT", step)
    code, _, err = run(["keep", "r-7f3a", "1"])
    assert code == 5 and step in err
    assert snapshot(env["lib"]) == before
    assert git_out(env["lib"], "rev-parse", "HEAD") == head
    assert git_out(env["lib"], "status", "--porcelain") == ""
    assert git_out(env["lib"], "diff", "--cached", "--name-only") == ""
    assert not os.path.exists(keeping.journal_path())


def test_a_keep_killed_after_the_move_and_before_the_commit_is_undone_at_the_next_start(env):
    drafted(env)
    before = snapshot(env["lib"])
    script = (
        "import os, signal, sys\n"
        "sys.path.insert(0, %r)\n"
        "from skills.icons import keep as k, daemon\n"
        "from skills.icons.tests.kit import FakeBackend\n"
        "import json\n"
        "orig = k._fail_at\n"
        "def die(step):\n"
        "    if step == 'check':\n"
        "        os.kill(os.getpid(), signal.SIGKILL)\n"
        "k._fail_at = die\n"
        "from skills.icons.library import Library\n"
        "item = json.loads(sys.argv[1])\n"
        "k.keep(Library(%r), item, 1)\n"
    ) % (os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), env["lib"])
    item = env["daemon"].get("req-r-7f3a")
    res = subprocess.run([sys.executable, "-c", script, json.dumps(item)], env=dict(os.environ), capture_output=True, text=True)
    assert res.returncode == -9, res.stderr
    assert os.path.isdir(os.path.join(env["lib"], "own/glossy/pocket-watch"))   # moved, catalog written, no commit
    assert os.path.isfile(keeping.journal_path())
    problems = keeping.repair(Library(env["lib"]))
    assert problems == []
    assert snapshot(env["lib"]) == before
    assert not os.path.exists(keeping.journal_path())


def test_the_flock_is_released_when_its_holder_dies(env):
    script = ("import sys, time\nsys.path.insert(0, %r)\nfrom skills.icons import drawing\n"
              "with drawing.flock('lock'):\n    print('held', flush=True)\n    time.sleep(60)\n"
              % os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, env=dict(os.environ))
    assert proc.stdout.readline().strip() == "held"
    from skills.icons import drawing
    with pytest.raises(TimeoutError):
        with drawing.flock("lock", wait=0.3):
            pass
    proc.kill()
    proc.wait()
    with drawing.flock("lock", wait=2):
        pass


def test_an_id_taken_in_the_same_style_moves_on_to_the_next_number(env):
    drafted(env, name="camera")
    code, data, _ = run_json(["keep", "r-7f3a", "1"])
    assert data["ref"] == "glossy/camera-2"
    assert data["note"] == "camera is taken by shared-glossy/camera: kept as glossy/camera-2"


def test_a_greek_subject_with_no_english_name_is_blocked(env):
    drafted(env, name="ρολόι τσέπης")
    code, _, err = run(["keep", "r-7f3a", "1"])
    assert code == 2 and "English name needed" in err
    code, data, _ = run_json(["keep", "r-7f3a", "1", "--name", "pocket watch"])
    assert code == 0 and data["ref"] == "glossy/pocket-watch"


def test_keep_needs_keywords_in_every_language(env):
    drafted(env, kw={"en": ["watch"], "el": [], "es": [], "fr": [], "it": []})
    code, _, err = run(["keep", "r-7f3a", "1"])
    assert code == 2 and "el es fr it" in err
    code, _, _ = run(["keep", "r-7f3a", "1", "--keywords", "en=watch el=ρολόι es=reloj fr=montre it=orologio"])
    assert code == 0


def test_a_tile_is_kept_only_with_force(env):
    item = drafted(env)
    item["candidates"][0]["flag"] = "tile"
    item["candidates"][0]["clear"] = 0.07
    env["daemon"].put("req-r-7f3a", item)
    assert run(["keep", "r-7f3a", "1"])[0] == 2
    assert run(["keep", "r-7f3a", "1", "--force"])[0] == 0


def test_keep_is_refused_on_a_dirty_tree(env):
    drafted(env)
    open(os.path.join(env["lib"], "stray.txt"), "w").write("x")
    code, _, err = run(["keep", "r-7f3a", "1"])
    assert code == 5 and "Keeps are off" in err and "stray.txt" in err


def test_the_commit_names_its_paths_so_a_staged_stray_file_is_not_swept_in(env):
    drafted(env)
    open(os.path.join(env["lib"], "NOTICE"), "a").write("edited\n")
    # A crashed Keep or a person left a change staged; Keep refuses a dirty tree, so stage it and hide it from status.
    subprocess.run(["git", "-C", env["lib"], "add", "NOTICE"], check=True)
    subprocess.run(["git", "-C", env["lib"], "commit", "-q", "-m", "notice"], check=True)
    open(os.path.join(env["lib"], "aliases.json"), "w").write('{"a": "b"}\n')
    subprocess.run(["git", "-C", env["lib"], "update-index", "--assume-unchanged", "aliases.json"], check=True)
    subprocess.run(["git", "-C", env["lib"], "add", "aliases.json"], check=True)
    run(["keep", "r-7f3a", "1"])
    changed = git_out(env["lib"], "show", "--name-only", "--format=", "HEAD").split()
    assert "aliases.json" not in changed
    assert "catalog.json" in changed and any(p.startswith("own/glossy/pocket-watch/") for p in changed)


def test_a_reader_looping_on_the_catalog_never_sees_a_parse_error(env):
    drafted(env)
    lib = Library(env["lib"])
    stop = threading.Event()
    errors = []

    def read():
        from skills.icons import library
        while not stop.is_set():
            library._cache.clear()
            try:
                Library(env["lib"]).catalog()
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    t = threading.Thread(target=read)
    t.start()
    try:
        assert run(["keep", "r-7f3a", "1"])[0] == 0
    finally:
        stop.set()
        t.join()
    assert errors == []
    assert "glossy/pocket-watch" in lib.by_ref()


def test_a_failed_push_keeps_the_commit_and_says_not_pushed(env, tmp_path):
    drafted(env)
    subprocess.run(["git", "-C", env["lib"], "remote", "add", "origin", str(tmp_path / "nowhere.git")], check=True)
    code, data, _ = run_json(["keep", "r-7f3a", "1"])
    assert code == 0 and data["pushed"] is False
    assert git_out(env["lib"], "log", "-1", "--format=%s") == "add glossy/pocket-watch"
