#!/usr/bin/env python3
"""Settings bridge: a SessionStart hook that hands plugin settings to programs.

Claude Code gives a plugin's hooks every setting as CLAUDE_PLUGIN_OPTION_<KEY>,
but commands run through the Bash tool do not get them. This hook reads
settings-env.json next to it, a map from setting key to the variable a program
already reads, and writes `export NAME=value` lines to $CLAUDE_ENV_FILE, which
Claude Code sources before every Bash command of the session.

Claude Code sets CLAUDE_PLUGIN_OPTION_<KEY> only for a value someone saved
(tested on 2.1.337), so for an unsaved key the hook uses the `default` from
the plugin's .claude-plugin/plugin.json. A variable that is already set is
never overridden, so a person's own value (a shell export, a .env) keeps
winning. Two plugins may declare one setting, each with its own saved value, and Claude Code
sources every plugin's lines: a default is written so that it only fills a variable still unset,
and never wipes out the value saved under the other plugin. A key with no entry in the map is not exported. Python 3.9 standard library only. Copy this file and hooks.json
unchanged; only settings-env.json differs per plugin.
"""
import json
import os
import re
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def option_variable(key):
    """The variable Claude Code gives a hook for a setting key."""
    return "CLAUDE_PLUGIN_OPTION_" + re.sub(r"[^A-Za-z0-9_]", "_", key).upper()


def defaults(root):
    """Each setting's default from the plugin's userConfig."""
    try:
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            config = json.load(f).get("userConfig") or {}
    except (OSError, ValueError):
        return {}
    return {k: v["default"] for k, v in config.items() if isinstance(v, dict) and "default" in v}


def as_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    return str(value)


def lines_for(mapping, environ, fallback):
    out = []
    for key, name in mapping.items():
        if not isinstance(name, str) or not NAME_RE.match(name):
            print(f"settings bridge: skipped {key}: {name!r} is not a variable name", file=sys.stderr)
            continue
        if name in environ:
            continue
        value = environ.get(option_variable(key))
        if value is not None:
            out.append(f"export {name}={shlex.quote(value)}\n")
        elif key in fallback:
            out.append(f'[ -n "${{{name}+set}}" ] || export {name}={shlex.quote(as_text(fallback[key]))}\n')
    return out


def main():
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return 0
    try:
        with open(os.path.join(HERE, "settings-env.json"), encoding="utf-8") as f:
            mapping = json.load(f)
    except (OSError, ValueError) as e:
        print(f"settings bridge: cannot read settings-env.json: {e}", file=sys.stderr)
        return 0
    root = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HERE)
    lines = lines_for(mapping, os.environ, defaults(root))
    if lines:
        try:
            # A value that is not valid UTF-8 goes out as the bytes it came in as; the first newline ends a line
            # another hook left open.
            with open(env_file, "ab") as f:
                f.write("".join(["\n", *lines]).encode("utf-8", "surrogateescape"))
        except OSError as e:
            print(f"settings bridge: cannot write the session's settings: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
