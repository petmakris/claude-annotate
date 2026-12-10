---
name: annotate-doctor
description: Check that this machine can run claude-annotate and claude-ide-review — python3 and its version, bash, curl, uv and the webcompanion package it runs the skills with, node, leftover per-skill server files, the plugin's settings and where each value comes from, and the separately-installed webcompanion daemon that every skill that pushes to it (annotate, ask_diff, canvas, dataflow, deck, journey, show-diff, specimen, stage, talk, walkthrough) depends on. Invoked only when the user types `/annotate-doctor`; a failed preflight tells the user to type it. Never self-triggers. Reports problems and prints the command the user should run; for webcompanion specifically, offers to run that command itself once the user confirms — every other remedy stays report-only.
disable-model-invocation: true
allowed-tools:
  - Bash
  - Read
---

# /annotate-doctor — is this machine able to run the plugin?

Run the diagnostic and report what it says. It is POSIX `sh` and needs no
Python, which matters because the most common failure it diagnoses is Python
being absent.

## Run it

```bash
MARKER="skills/annotate-doctor/doctor.sh"
DOCTOR=""
# 1. Every bin/ directory on PATH — covers --plugin-dir and marketplace installs.
old_ifs="$IFS"; IFS=:
for entry in $PATH; do
  case "$entry" in
    */bin)
      root="${entry%/bin}"
      if [ -f "$root/$MARKER" ]; then DOCTOR="$root/$MARKER"; break; fi
      ;;
  esac
done
IFS="$old_ifs"
# 2. CLAUDE_PLUGIN_ROOT when it happens to be exported (hooks get it; the Bash tool does not).
if [ -z "$DOCTOR" ] && [ -n "${CLAUDE_PLUGIN_ROOT:-}" ] && [ -f "$CLAUDE_PLUGIN_ROOT/$MARKER" ]; then
  DOCTOR="$CLAUDE_PLUGIN_ROOT/$MARKER"
fi
# 3. Marketplace cache layout, last: cache/<marketplace>/<plugin>/<version>/.
#    Three levels, and matched by marker file rather than directory name — the
#    plugin directory is named for the PLUGIN (claude-annotate OR
#    claude-ide-review), so a name glob would miss half the installs.
if [ -z "$DOCTOR" ]; then
  for candidate in "$HOME"/.claude/plugins/cache/*/*/*/; do
    if [ -f "$candidate$MARKER" ]; then DOCTOR="$candidate$MARKER"; break; fi
  done
fi
[ -n "$DOCTOR" ] || { echo "claude-annotate: could not locate doctor.sh" >&2; exit 1; }
sh "$DOCTOR"
```

This scans `PATH` for directories ending in `bin/`, then checks whether the parent
contains our marker file. That covers both `--plugin-dir` installs (where Claude
Code adds `<plugin-root>/bin` to `PATH`) and marketplace installs (where the plugin's
`bin` is on `PATH`). It falls back to `CLAUDE_PLUGIN_ROOT` when the Bash tool has
access to it (only in hook contexts), and finally walks the marketplace cache layout
(`cache/<marketplace>/<plugin>/<version>/`) for a directory containing the marker.
In practice the first probe wins — Claude Code puts `<plugin-root>/bin` on `PATH` for
both install kinds — so the cache walk is the safety net for a trimmed `PATH`.
Every probe searches by marker file rather than directory name, so all three survive
clones under any directory name, and none of them assumes which of the two plugins
is installed.

The last part, under `settings`, is `check_settings.py` (the env repo's
`claude/plugin-settings/check_settings.py`, copied unchanged) run on the same
plugin folder, only when python3 works. For each setting the plugin declares in
`.claude-plugin/plugin.json` it prints the value in use and where it came from:
`default`, `saved` (`/config` or the admin page, for this account) or `variable`
(the variable the settings bridge would set is already set, and wins). A value
outside its options or of the wrong type is a `FAULT` and makes the line `FAIL`.

## Report

Show the user the output verbatim — it is already written for a human, and
paraphrasing loses the exact commands. Then add one sentence naming the single
most important thing to fix, if anything failed.

Do **not** run any remedy yourself, with exactly one exception: the
`webcompanion` line, covered next. For every other FAIL — python3, bash,
curl — the commands it prints install software on the user's machine; those
are theirs to run, and so is deleting a leftover `server.json` it reports. (The flowchart layout engine is not on that list: a missing
`node` degrades rather than breaks — the block still renders on the grid
layout — so `doctor.sh` reports it as info and never fails on it. Nor is
there a hook line any more: `doctor.sh` never checked one, and the PostToolUse
hook that used to exist was deleted when written narration replaced it.)
Offer to explain a line if they want, and stop there.

## Offering to fix webcompanion

`webcompanion` is the one line in this report naming something this plugin
does not ship — it lives in its own repository and is installed separately,
so it is also the one thing plausible for Claude to fix directly: the fix is
always a single `uv` or `webcompanion` command, never a system package
manager or a permissions change. If the report's `webcompanion` line is a
`FAIL` — not installed, stale contract, or installed but the service is not
running:

1. **Ask, in one sentence**, whether to install/fix it now, naming which of
   the two it is. Do not run anything before the user answers.
2. **If they decline or don't answer yet**, stop — same as any other line in
   this report.
3. **If they agree**, run exactly the command doctor.sh printed under that
   line's `fix` text (`uv tool install webcompanion && webcompanion
   install-service`, `uv tool upgrade webcompanion`, or `webcompanion
   install-service` on its own) via Bash. If `uv` itself is missing, say so
   and stop — installing `uv` is a system package-manager action and stays
   out of scope here, same as the python3/bash/curl remedies above.
4. **Re-run the diagnostic** (the `Run it` block above) and report the new
   `webcompanion` line, not just "done" — the user should see the same kind
   of evidence the rest of this report gives them.

**This line is not optional any more.** It used to be, and this section
used to say a machine that never touched `show-diff` could ignore it.
Every migrated skill (`annotate`, `deck`, `dataflow`, `specimen`,
`walkthrough`, `ask_diff`, `show-diff`) now ships no server of its own and opens every page
through the daemon, so a machine without it has a dead `/annotate` (or
`/deck`, or any of the others) — which is why the line reports `FAIL` rather
than `info`, and why it is worth offering to fix rather than merely noting.

If every check passes but the user still sees a problem, the useful next
questions are which skill they invoked, and what the terminal showed.
