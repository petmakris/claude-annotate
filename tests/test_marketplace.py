"""The marketplace publishes three plugins, each from its own folder, and each folder is complete on its own."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
PLUGINS = ["talk", "pages", "claude-ide-review"]


def _marketplace() -> dict:
    return json.loads(MARKETPLACE.read_text(encoding="utf-8"))


def test_the_marketplace_publishes_the_three_plugins_each_from_its_own_folder():
    plugins = _marketplace()["plugins"]
    assert [p["name"] for p in plugins] == PLUGINS
    for plugin in plugins:
        assert plugin["source"] == f"./plugins/{plugin['name']}", plugin["name"]
        # strict: true, because every plugin folder has its own plugin.json (with strict: false Claude Code
        # refuses an entry whose folder also has a plugin.json: "conflicting manifests").
        assert plugin["strict"] is True, plugin["name"]
        assert plugin["description"], plugin["name"]
        assert plugin["version"], plugin["name"]


def test_every_plugin_folder_is_listed_and_has_its_own_manifest():
    on_disk = sorted(p.name for p in (ROOT / "plugins").iterdir() if p.is_dir() and not p.name.startswith("."))
    assert on_disk == sorted(PLUGINS)
    for name in PLUGINS:
        manifest = json.loads((ROOT / "plugins" / name / ".claude-plugin" / "plugin.json").read_text())
        assert manifest["name"] == name
        entry = next(p for p in _marketplace()["plugins"] if p["name"] == name)
        assert manifest["description"] == entry["description"], name


def test_a_skill_belongs_to_exactly_one_plugin():
    seen: dict[str, str] = {}
    for name in PLUGINS:
        for skill in (ROOT / "plugins" / name / "skills").iterdir():
            if (skill / "SKILL.md").is_file():
                assert skill.name not in seen, f"{skill.name} is in {seen[skill.name]} and {name}"
                seen[skill.name] = name
    assert {"talk", "stage", "side"} <= {s for s, p in seen.items() if p == "talk"}
    assert "annotate-doctor" in seen and seen["annotate-doctor"] == "pages"


def test_each_setting_is_declared_by_the_plugin_whose_skills_read_it():
    # backdrop is read by pages' spotlight and annotate and by talk's side window, so both declare it; no other key
    # is declared twice.
    keys = {name: set(json.loads((ROOT / "plugins" / name / ".claude-plugin" / "plugin.json").read_text())
                      .get("userConfig", {})) for name in PLUGINS}
    doubled = set.intersection(keys["talk"], keys["pages"]) | set.intersection(keys["pages"], keys["claude-ide-review"]) \
        | set.intersection(keys["talk"], keys["claude-ide-review"])
    assert doubled == {"backdrop"}
