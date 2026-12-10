#!/usr/bin/env python3
"""Move saved settings of the old `claude-annotate` plugin, and of `claude-ide-review`, to the plugins that replaced them.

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
import shutil
import sys

OLD = ("claude-annotate", "claude-ide-review")
OWNERS = {
    "backdrop": ["talk", "pages"],
    "side_port": ["talk"], "side_url_base": ["talk"], "talk_port": ["talk"], "talk_url_base": ["talk"],
    "talk_stage_base": ["talk"], "talk_speech": ["talk"], "talk_language": ["talk"], "talk_voice": ["talk"],
    "talk_azure_region": ["talk"], "talk_talker": ["talk"], "talk_talker_model": ["talk"],
    "talk_local_stt_model": ["talk"], "talk_local_threads": ["talk"], "talk_local_prompt": ["talk"],
    "annotate_mode": ["pages"], "decks_dir": ["pages"], "slides_theme": ["pages"], "slides_audit_port": ["pages"],
    "specimen_profiles": ["pages"],
    "app_map_home": ["ide-review"], "ask_diff_local_exclude": ["ide-review"],
    "show_diff_history": ["ide-review"],
}


def migrate(path: str, apply: bool) -> int:
    path = os.path.realpath(path)  # a settings.json that is a link stays one: the file it names is written
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        print(f"{path}: skipped, cannot be read: {e}", file=sys.stderr)
        return 0
    configs = data.get("pluginConfigs") if isinstance(data, dict) else None
    if not isinstance(configs, dict):
        return 0
    moved = 0
    for pid in [k for k in configs if k.split("@")[0] in OLD]:
        source = pid.split("@", 1)[1] if "@" in pid else "inline"
        options = (configs[pid] or {}).get("options") or {}
        for key, value in options.items():
            for plugin in OWNERS.get(key, []):
                # ide-review has its own marketplace; an installed copy is ide-review@ide-review.
                new_source = "ide-review" if plugin == "ide-review" and source == "glasshouse" else source
                target = configs.setdefault(f"{plugin}@{new_source}", {}).setdefault("options", {})
                if key not in target:
                    target[key] = value
                    moved += 1
                    print(f"{path}: {pid} {key} -> {plugin}@{new_source}")
    if moved and apply:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    return moved


def main() -> int:
    apply = "--apply" in sys.argv[1:]
    found = glob.glob(os.path.expanduser("~/.claude*/settings.json"))
    files = sorted({os.path.realpath(f) for f in found if os.path.isfile(f)})  # two accounts may share one file
    total = sum(migrate(f, apply) for f in files)
    print(f"{len(files)} settings file(s) read; {total} value(s) {'moved' if apply else 'to move'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
