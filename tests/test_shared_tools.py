"""The talk render harness and the settings migration: they find this repository's files and say when they checked nothing."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RENDER = ROOT / "plugins" / "talk" / "tools" / "talk_render"
MIGRATE = ROOT / "tools" / "migrate_plugin_settings.py"


def load(path, monkeypatch):
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, path.stem, mod)
    spec.loader.exec_module(mod)
    return mod


def test_the_render_harness_finds_talk_in_a_checkout_and_in_the_plugins_folder(monkeypatch, tmp_path):
    render = load(RENDER / "render.py", monkeypatch)
    assert render.talk_folder(ROOT) == ROOT / "plugins" / "talk"
    assert render.talk_folder(ROOT / "plugins" / "talk") == ROOT / "plugins" / "talk"
    with pytest.raises(SystemExit, match="no plugins/talk"):
        render.talk_folder(tmp_path)


def test_the_render_harness_starts_on_a_checkout(tmp_path):
    # Past --repo and stopped at --code, so no server starts.
    (tmp_path / "a.txt").write_text("Hello.")
    r = subprocess.run([sys.executable, str(RENDER / "render.py"), "--repo", str(ROOT), "--answer", str(tmp_path / "a.txt"),
                        "--code", str(tmp_path / "gone"), "--out", str(tmp_path / "out")], capture_output=True, text=True)
    assert "--code: not a folder" in r.stderr, r.stderr


def test_the_demo_answers_are_found_in_a_checkout():
    r = subprocess.run([sys.executable, str(RENDER / "demo_answer.py"), str(ROOT), "--list"], capture_output=True, text=True)
    assert r.returncode == 0 and len(r.stdout.splitlines()) > 1, r.stderr


SHOT = {"file": "p01.png", "width": 390, "theme": "light"}


@pytest.mark.parametrize("frames, code", [([], 1), ([SHOT], 1), ([{**SHOT, "fit": {"kind": "map", "issues": []}}], 0),
                                          ([{**SHOT, "fit": {"kind": "map", "issues": ["cut"]}}], 1)])
def test_the_phone_check_never_passes_on_shots_with_no_board(monkeypatch, tmp_path, frames, code):
    fit = load(RENDER / "phone_fit.py", monkeypatch)
    (tmp_path / "frames.json").write_text(json.dumps(frames))
    assert fit.report(tmp_path) == code


def test_the_table_check_never_passes_on_shots_with_no_table(monkeypatch, tmp_path):
    grid = load(RENDER / "grid_check.py", monkeypatch)
    (tmp_path / "frames.json").write_text(json.dumps([SHOT]))
    assert grid.main([str(tmp_path)]) == 1


def test_the_migration_keeps_a_linked_settings_file_its_mode_and_skips_a_broken_one(tmp_path):
    old = {"pluginConfigs": {"claude-annotate@inline": {"options": {"talk_port": 9000}}}}
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text(json.dumps(old))
    real.chmod(0o600)
    for name, make in ((".claude", lambda p: p.symlink_to(real)), (".claude-a", lambda p: p.write_text("{"))):
        (tmp_path / name).mkdir()
        make(tmp_path / name / "settings.json")
    r = subprocess.run([sys.executable, str(MIGRATE), "--apply"], env={**os.environ, "HOME": str(tmp_path)},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / ".claude" / "settings.json").is_symlink()
    assert json.loads(real.read_text())["pluginConfigs"]["talk@inline"]["options"] == {"talk_port": 9000}
    assert stat.S_IMODE(real.stat().st_mode) == 0o600
    assert (tmp_path / ".claude-a" / "settings.json").read_text() == "{"
