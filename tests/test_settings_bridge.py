"""Each plugin's settings bridge, run as Claude Code runs it: the hook's command writes a file every Bash command sources."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ["talk", "pages"]
SYSTEM = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8"}


def command(plugin):
    hooks = json.loads((ROOT / "plugins" / plugin / "hooks" / "hooks.json").read_text())["hooks"]
    return next(h["command"] for e in hooks["SessionStart"] for h in e["hooks"] if "settings_bridge" in h["command"])


def bridge(plugin, env_file, sh="/bin/sh", **env):
    return subprocess.run([sh, "-c", command(plugin)], capture_output=True, text=True, errors="surrogateescape",
                          env={**SYSTEM, "CLAUDE_PLUGIN_ROOT": str(ROOT / "plugins" / plugin),
                               "CLAUDE_ENV_FILE": str(env_file), **env})


def sourced(env_file, name):
    return subprocess.run(["sh", "-c", f'. "{env_file}"; printf %s "${name}"'], capture_output=True, env=SYSTEM).stdout


def test_both_plugins_carry_the_same_bridge():
    a, b = (ROOT / "plugins" / p / "hooks" / "settings_bridge.py" for p in PLUGINS)
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize("order", [PLUGINS, PLUGINS[::-1]])
@pytest.mark.parametrize("saved_by", PLUGINS)
def test_a_value_saved_under_one_plugin_is_not_wiped_out_by_the_others_default(tmp_path, order, saved_by):
    f = tmp_path / "env.sh"
    for plugin in order:
        r = bridge(plugin, f, **({"CLAUDE_PLUGIN_OPTION_BACKDROP": "dusk"} if plugin == saved_by else {}))
        assert (r.returncode, r.stderr) == (0, "")
    assert sourced(f, "CLAUDE_ANNOTATE_BACKDROP") == b"dusk"


def test_a_default_is_handed_over_when_nothing_was_saved(tmp_path):
    f = tmp_path / "env.sh"
    bridge("pages", f)
    assert sourced(f, "CLAUDE_ANNOTATE_BACKDROP") == b"mist"


@pytest.mark.parametrize("value", ["/a folder/it's \"here\" $HOME `x`", "Ελληνικά\nδύο γραμμές", "", "a;b&c"])
def test_an_odd_value_arrives_as_it_was_saved(tmp_path, value):
    f = tmp_path / "env file.sh"
    assert bridge("pages", f, CLAUDE_PLUGIN_OPTION_DECKS_DIR=value).returncode == 0
    assert sourced(f, "SLIDES_DECKS_DIR") == value.encode()


def test_a_value_that_is_not_utf8_does_not_lose_the_others(tmp_path):
    f = tmp_path / "env.sh"
    r = bridge("pages", f, CLAUDE_PLUGIN_OPTION_DECKS_DIR=os.fsdecode(b"/d/\xe9"))
    assert (r.returncode, r.stderr) == (0, "")
    assert sourced(f, "SLIDES_DECKS_DIR") == b"/d/\xe9" and sourced(f, "CLAUDE_ANNOTATE_BACKDROP") == b"mist"


def test_a_line_another_hook_left_open_is_not_run_into(tmp_path):
    f = tmp_path / "env.sh"
    f.write_text("export OTHER=1")
    bridge("pages", f, CLAUDE_PLUGIN_OPTION_BACKDROP="dusk")
    assert sourced(f, "OTHER") == b"1" and sourced(f, "CLAUDE_ANNOTATE_BACKDROP") == b"dusk"


@pytest.mark.parametrize("plugin", PLUGINS)
def test_a_session_file_that_cannot_be_written_is_one_line_and_never_fails_the_start(tmp_path, plugin):
    r = bridge(plugin, tmp_path / "gone" / "env.sh")
    assert r.returncode == 0
    assert len(r.stderr.splitlines()) == 1 and r.stderr.startswith("settings bridge:")


@pytest.mark.parametrize("plugin", PLUGINS)
def test_a_machine_with_no_python_starts_a_session_quietly(tmp_path, plugin):
    r = bridge(plugin, tmp_path / "env.sh", PATH=str(tmp_path / "empty"))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
