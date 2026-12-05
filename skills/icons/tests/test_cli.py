"""The CLI's arguments, exit codes and --json shapes on the fixture library (design 5.1, 5.2)."""
import json
import os
import subprocess
import sys

from skills.icons.tests.kit import ICONS_PY, run, run_json, set_config

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def test_find_prints_hits_and_exits_0_when_every_ask_is_confident(env):
    code, data, _ = run_json(["find", "camera", "wallet"])
    assert code == 0
    assert [a["ask"] for a in data] == ["camera", "wallet"]
    hit = data[0]["hits"][0]
    assert set(hit) == {"ref", "name", "family", "style", "group", "score", "licence", "via"}
    assert hit["ref"] == "shared-glossy/camera" and hit["score"] == 10


def test_find_exits_3_on_a_miss_and_still_prints_json(env):
    code, data, _ = run_json(["find", "camera", "pocket watch"])
    assert code == 3
    assert data[1]["hits"] == [] and "hint" in data[1]


def test_find_splits_comma_lists(env):
    code, data, _ = run_json(["find", "bank, wallet, tooth"])
    assert [a["ask"] for a in data] == ["bank", "wallet", "tooth"]


def test_find_human_form_is_aligned_columns(env):
    code, out, _ = run(["find", "tooth"])
    lines = out.splitlines()
    assert lines[0].split() == ["ref", "family", "name", "group", "style"]
    assert lines[1].split()[0] == "billpod-categories/dentist"
    assert lines[0].index("family") == lines[1].index("Gemini clay")
    assert lines[2].startswith("1 hit") and "icons pick tooth" in lines[2]


def test_no_library_exits_4_with_the_bootstrap_line(env):
    set_config(env, library=str(env["tmp"] / "none"))
    code, _, err = run(["find", "camera"])
    assert code == 4 and "icons sync --bootstrap" in err


def test_a_newer_schema_exits_4(env):
    meta = json.load(open(os.path.join(env["lib"], "library.json")))
    meta["schema"] = 9
    json.dump(meta, open(os.path.join(env["lib"], "library.json"), "w"))
    code, _, err = run(["find", "camera"])
    assert code == 4 and "newer" in err


def test_usage_errors_exit_2(env):
    assert run(["find", "--size", "x"])[0] == 2
    assert run(["nope"])[0] == 2
    assert run([])[0] == 2
    assert run(["get", "fluent/camera", "--size", "33"])[0] == 2


def test_get_as_data_uri_is_the_stored_file(env):
    code, out, _ = run(["get", "fluent/camera", "--as", "data-uri"])
    assert code == 0 and out.startswith("data:image/webp;base64,")
    code, data, _ = run_json(["get", "fluent/camera", "--as", "data-uri"])
    assert set(data) == {"ref", "size", "bytes", "sha256", "library", "licence"}


def test_get_out_copies_byte_for_byte_and_writes_the_lock(env):
    out = env["tmp"] / "app" / "movementSource.webp"
    code, data, _ = run_json(["get", "fluent/watch", "--built", "--size", "128", "--out", str(out)])
    assert code == 0
    assert out.read_bytes() == open(os.path.join(env["lib"], "free/fluent/watch.webp"), "rb").read()
    lock = json.load(open(env["tmp"] / "app" / "icons.lock.json"))
    entry = lock["entries"]["movementSource"]
    assert entry["ref"] == "fluent/watch" and entry["licence"] == "mit" and entry["family"] == "Fluent 3D"
    assert "MIT License" in (env["tmp"] / "app" / "LICENCES.txt").read_text()
    assert data["note"] == "the stored 128 px file, copied byte for byte"


def test_catalog_compact_is_one_line_per_picture(env):
    code, out, _ = run(["catalog", "--compact", "--style", "clay"])
    assert out.splitlines() == ["billpod-categories/dentist|tooth|tooth,dentist,teeth",
                                "billpod-categories/wallet|wallet|wallet,purse,money",
                                "shared-clay/key|house key|key,house,door"]


def test_show_gives_the_record_and_its_path(env):
    code, data, _ = run_json(["show", "shared-clay/key"])
    assert data["name"] == "house key" and data["path"].endswith("own/shared-clay/key/128.webp")
    assert run(["show", "shared-clay/nope"])[0] == 3


def test_check_passes_on_the_fixture_and_fails_on_a_changed_file(env):
    assert run(["check"])[0] == 0
    with open(os.path.join(env["lib"], "free/fluent/camera.webp"), "ab") as f:
        f.write(b"x")
    code, data, _ = run_json(["check"])
    assert code == 2 and any("sha256" in p for p in data["problems"])


def test_check_keeps_a_lomem_ref_as_lomem_wrote_it_and_refuses_one_drawn_here(env):
    # lomem's mealy-units/fluidOunce is imported as it is (design 4.3: nothing is renamed).
    path = os.path.join(env["lib"], "catalog.json")
    entries = json.load(open(path))
    ref = entries[0]["ref"].split("/")[0] + "/fluidOunce"
    copy = dict(entries[0], ref=ref, origin={"how": "imported", "from": "lomem 2026-12-05"})
    json.dump(entries + [copy], open(path, "w"))
    code, data, _ = run_json(["check"])
    assert (code, data["problems"]) == (0, [])
    copy["origin"] = {"how": "drawn"}
    json.dump(entries + [copy], open(path, "w"))
    code, data, _ = run_json(["check"])
    assert code == 2 and data["problems"] == [ref + ": not a ref (set/id, lower-case words joined by '-')"]


def test_ping_answers_with_proto_and_schema(env):
    code, data, _ = run_json(["ping"])
    assert code == 0 and data["proto"] == 2 and data["schema"] == 1 and data["home"] is True


def test_the_program_runs_as_a_script_under_a_bare_environment(env, tmp_path):
    res = subprocess.run([sys.executable, ICONS_PY, "find", "camera", "--json"], capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ICON_LIBRARY": env["lib"],
                              "ICONS_STATE": env["state"], "ICONS_NO_PULL": "1"})
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)[0]["hits"][0]["ref"] == "shared-glossy/camera"


def test_bin_icons_names_a_program_that_exists():
    shim = open(os.path.join(ROOT, "bin", "icons")).read()
    assert '"$(dirname "$0")/../skills/icons/icons.py"' in shim
    assert os.path.isfile(os.path.join(ROOT, "skills", "icons", "icons.py"))
    assert os.access(os.path.join(ROOT, "bin", "icons"), os.X_OK)
    assert len([l for l in shim.splitlines() if l.strip() and not l.startswith("#")]) == 1


def test_bin_icons_runs(env):
    res = subprocess.run([os.path.join(ROOT, "bin", "icons"), "ping", "--json"], capture_output=True, text=True,
                         env=dict(os.environ, ICONS_CONFIG=env["cfg"]))
    assert res.returncode == 0 and json.loads(res.stdout)["proto"] == 2


def test_uses_reads_the_consumers_locks(env):
    app = env["tmp"] / "lomem"
    (app / "packages").mkdir(parents=True)
    (app / "packages" / "used.json").write_text(json.dumps({"entries": {"mealy/movementSource": {
        "ref": "fluent/watch", "lib": "1.0", "sha256": "9c1e04aa", "size": 128, "family": "Fluent 3D", "licence": "mit"}}}))
    json.dump([{"app": "lomem", "repo": str(app), "lock": "packages/used.json"},
               {"app": "fleet", "repo": str(env["tmp"] / "fleet"), "lock": "ui/icons.lock.json"}],
              open(os.path.join(env["lib"], "consumers.json"), "w"))
    code, data, _ = run_json(["uses", "fluent/watch"])
    assert data["uses"] == [{"app": "lomem", "key": "mealy/movementSource", "ref": "fluent/watch", "sha256": "9c1e04aa",
                             "lock": "packages/used.json"}]
    assert data["none"] == ["fleet"]


def test_up_mounts_the_library_serves_the_page_and_says_the_worker_is_down(env):
    import pytest
    pytest.importorskip("PIL.Image")
    pytest.importorskip("numpy")
    code, data, err = run_json(["up"])
    assert code == 0, err
    fake = env["daemon"]
    assert fake.mounted == env["lib"]
    page = os.path.join(ROOT, "skills", "icons", "static", "icons.js")
    if os.path.isfile(page):
        root, entry = fake.assets_at
        assert entry == "icons.js" and os.path.isfile(os.path.join(root, "icons.js"))
        assert not os.path.exists(os.path.join(root, "tests"))
    assert data["worker"] is False and fake.get("status")["worker"] is False
    assert data["link"] == "https://companion.example/s/icons/"
    sheets = os.listdir(os.path.join(env["lib"], "build", "sheets"))
    assert len([s for s in sheets if s.endswith(".webp")]) == 6
