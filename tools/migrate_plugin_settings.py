#!/usr/bin/env python3
"""Move saved settings of the old `claude-annotate` plugin to the plugins that replaced it.

Claude Code saves a plugin's settings in the account's settings.json as pluginConfigs["<plugin>@<source>"].options.<key>
(source `inline` for --plugin-dir, the marketplace name for an installed plugin). The old plugin held every key; each
key now belongs to the plugin whose skills read it (`backdrop` to both talk and pages). Run it once per computer:

    python3 tools/migrate_plugin_settings.py            # shows what it would move
    python3 tools/migrate_plugin_settings.py --apply    # writes it

It looks in every ~/.claude*/settings.json, leaves the old entry in place and never overwrites a value already saved
under the new plugin. Standard library only.
"""
import glob
import json
import os
import sys

OLD = "claude-annotate"
OWNERS = {
    "backdrop": ["talk", "pages"],
    "side_port": ["talk"], "side_url_base": ["talk"], "talk_port": ["talk"], "talk_url_base": ["talk"],
    "talk_stage_base": ["talk"], "talk_speech": ["talk"], "talk_language": ["talk"], "talk_voice": ["talk"],
    "talk_azure_region": ["talk"], "talk_talker": ["talk"], "talk_talker_model": ["talk"],
    "talk_local_stt_model": ["talk"], "talk_local_threads": ["talk"], "talk_local_prompt": ["talk"],
    "annotate_mode": ["pages"], "decks_dir": ["pages"], "slides_theme": ["pages"], "slides_audit_port": ["pages"],
    "specimen_profiles": ["pages"],
    "app_map_home": ["claude-ide-review"], "ask_diff_local_exclude": ["claude-ide-review"],
    "show_diff_history": ["claude-ide-review"],
}


def migrate(path: str, apply: bool) -> int:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    configs = data.get("pluginConfigs")
    if not isinstance(configs, dict):
        return 0
    moved = 0
    for pid in [k for k in configs if k.split("@")[0] == OLD]:
        source = pid.split("@", 1)[1] if "@" in pid else "inline"
        options = (configs[pid] or {}).get("options") or {}
        for key, value in options.items():
            for plugin in OWNERS.get(key, []):
                target = configs.setdefault(f"{plugin}@{source}", {}).setdefault("options", {})
                if key not in target:
                    target[key] = value
                    moved += 1
                    print(f"{path}: {pid} {key} -> {plugin}@{source}")
    if moved and apply:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    return moved


def main() -> int:
    apply = "--apply" in sys.argv[1:]
    files = sorted(glob.glob(os.path.expanduser("~/.claude*/settings.json")))
    total = sum(migrate(f, apply) for f in files if os.path.isfile(f) and not os.path.islink(f) or os.path.isfile(f))
    print(f"{len(files)} settings file(s) read; {total} value(s) {'moved' if apply else 'to move'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
