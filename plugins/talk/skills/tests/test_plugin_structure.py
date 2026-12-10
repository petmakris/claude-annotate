"""Guards for one plugin's structure: its settings, its hooks, its runner and the paths its skill docs name.

These assert the things that break silently: a runner command a skill doc names that does not exist, a settings
bridge that maps an undeclared setting, a hook that execs a deleted script, a reference nobody links. The same file
sits in every plugin, so each plugin's suite passes alone.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
BINS = sorted(p for p in (ROOT / "bin").glob("*") if p.is_file()) if (ROOT / "bin").is_dir() else []
RUNNER = BINS[0] if BINS else None
needs_runner = pytest.mark.skipif(RUNNER is None, reason="this plugin ships no runner")

# Fenced shell blocks and inline code spans: the places a command is written.
FENCE_RE = re.compile(r"^```(?:bash|sh)\n(.*?)^```", re.DOTALL | re.MULTILINE)
INLINE_RE = re.compile(r"`([^`\n]+)`")
HEREDOC_RE = re.compile(r"<<-?\s*'?(\w+)'?\n.*?^\1$", re.DOTALL | re.MULTILINE)
SHELL_COMMENT_RE = re.compile(r"^\s*#.*$", re.MULTILINE)
# The python probe each SKILL.md used to paste before the runner existed.
PASTED_PROBE_RE = re.compile(r'NAME, MARKER = "|known_marketplaces\.json')
# The doctor cannot use the runner: it diagnoses a missing python3, so its locator is plain sh and names its marker
# as a shell assignment.
SHELL_MARKER_RE = re.compile(r'^MARKER="([^"]+)"$', re.MULTILINE)
# In command position only (start of a line or span, after `$(`, or after a pipe or `&&`), so prose that merely names
# the runner is not a command.
RUNNER_CMD_RE = re.compile(
    r"(?:^|\$\(|[;&|]\s*)[ \t]*\"?" + re.escape(RUNNER.name if RUNNER else "no-runner") + r"\s+([A-Za-z0-9._-]+)"
    r"(?:\s+-m\s+([\w.]+))?", re.MULTILINE)
ROOT_PATH_RE = re.compile(r'\$\(' + re.escape(RUNNER.name if RUNNER else "no-runner") + r' root\)/([\w./-]+)')
ROOT_VAR_RE = re.compile(r'(\w+)="\$\(' + re.escape(RUNNER.name if RUNNER else "no-runner") + r' root\)/([\w./-]+)"')


def _skill_docs() -> list[Path]:
    return sorted(ROOT.glob("skills/**/*.md"))


def _code_in(doc: Path) -> list[str]:
    text = doc.read_text(encoding="utf-8")
    fenced = [SHELL_COMMENT_RE.sub("", HEREDOC_RE.sub("", b)) for b in FENCE_RE.findall(text)]
    return fenced + INLINE_RE.findall(FENCE_RE.sub("", text))


def _module_file(module: str) -> Path:
    return ROOT / (module.replace(".", "/") + ".py")


def _runner_target(cmd: str) -> Path | None:
    """The file `<runner> <cmd>` would run, per the runner's own rules."""
    module = cmd.replace("-", "_")
    annotate = _module_file("skills.annotate." + module)
    if "annotate" in RUNNER.read_text() and annotate.is_file():
        return annotate
    if "." in module and _module_file("skills." + module).is_file():
        return _module_file("skills." + module)
    return None


def _runner_references() -> list[tuple[str, str, str | None]]:
    return [(str(doc.relative_to(ROOT)), cmd, mod)
            for doc in _skill_docs() for code in _code_in(doc) for cmd, mod in RUNNER_CMD_RE.findall(code)]


@needs_runner
def test_the_runner_is_executable_and_used():
    assert RUNNER.stat().st_mode & 0o111
    used = {doc for doc, _, _ in _runner_references()}
    assert used, f"no skill doc of {MANIFEST['name']} calls {RUNNER.name}: did the invocation format change?"


@needs_runner
def test_every_runner_command_in_a_skill_doc_resolves():
    broken = []
    for doc, cmd, mod in _runner_references():
        if cmd == "root":
            continue
        if cmd == "python":
            if mod and not _module_file(mod).is_file():
                broken.append((doc, f"python -m {mod}"))
            continue
        if _runner_target(cmd) is None:
            broken.append((doc, cmd))
    assert not broken, f"{RUNNER.name} commands that do not exist: {broken}"


@needs_runner
def test_every_path_under_the_plugin_root_exists():
    missing = []
    for doc in _skill_docs():
        for code in _code_in(doc):
            for rel in ROOT_PATH_RE.findall(code):
                if not (ROOT / rel).exists():
                    missing.append((str(doc.relative_to(ROOT)), rel))
        text = doc.read_text(encoding="utf-8")
        for var, base in ROOT_VAR_RE.findall(text):
            if not (ROOT / base).exists():
                missing.append((str(doc.relative_to(ROOT)), base))
            for rel in re.findall(r"\$\{?" + var + r"\}?/([\w./-]*\w)", text):
                if not (ROOT / base / rel).exists():
                    missing.append((str(doc.relative_to(ROOT)), f"{base}/{rel}"))
    assert not missing, f"skill docs name files the plugin does not ship: {missing}"


def test_no_skill_doc_pastes_its_own_root_probe():
    pasted = [str(doc.relative_to(ROOT)) for doc in _skill_docs() if PASTED_PROBE_RE.search(doc.read_text(encoding="utf-8"))]
    assert not pasted, f"use the runner in bin/ instead of a pasted probe: {pasted}"


def test_every_shell_marker_file_exists():
    # The sh locator accepts a candidate root only if MARKER exists inside it, so a stale marker path makes the skill
    # unfindable.
    found = [(str(doc.relative_to(ROOT)), marker) for doc in _skill_docs()
             for marker in SHELL_MARKER_RE.findall(doc.read_text(encoding="utf-8"))]
    missing = [(doc, marker) for doc, marker in found if not (ROOT / marker).is_file()]
    assert not missing, f"shell markers do not exist: {missing}"


def test_the_plugin_json_declares_settings_and_names_no_components():
    # Components are found by their folders (skills/, hooks/, bin/); a version lives in the marketplace entry.
    assert set(MANIFEST) <= {"name", "description", "author", "userConfig"}, sorted(MANIFEST)
    for key, spec in MANIFEST.get("userConfig", {}).items():
        assert spec.get("title") and spec.get("description"), key
        if "options" in spec:
            assert spec.get("default") in spec["options"], key


def test_the_settings_bridge_maps_only_declared_settings():
    declared = MANIFEST.get("userConfig", {})
    mapping = json.loads((ROOT / "hooks" / "settings-env.json").read_text())
    assert set(mapping) <= set(declared), sorted(set(mapping) - set(declared))
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    assert any("settings_bridge.py" in h["command"] for e in hooks["SessionStart"] for h in e["hooks"])


# A deleted script that hooks.json still execs turns a silent no-op into an error on every tool call.
_HOOK_COMMAND_SCRIPT_RE = re.compile(r'"((?:\$\{CLAUDE_PLUGIN_ROOT\}|/)[^"]*\.(?:py|sh))"')


def test_every_hook_command_names_a_script_that_exists():
    missing = []
    for hooks_json in sorted(ROOT.rglob("hooks.json")):
        if any(part in {"node_modules", ".gradle", "build"} for part in hooks_json.relative_to(ROOT).parts):
            continue
        data = json.loads(hooks_json.read_text(encoding="utf-8"))
        for entries in data.get("hooks", {}).values():
            for entry in entries:
                for h in entry.get("hooks", []):
                    for script in _HOOK_COMMAND_SCRIPT_RE.findall(h.get("command", "")):
                        resolved = script.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT))
                        if not Path(resolved).is_file():
                            missing.append(f"{hooks_json.relative_to(ROOT)}: {resolved}")
    assert not missing, f"hook command names a script that does not exist: {missing}"


def test_every_reference_file_is_linked_from_its_skill():
    # A reference nobody routes to is never read. Linked means SKILL.md, or another reference of the same skill, names it.
    orphans = []
    for skill_md in sorted(ROOT.glob("skills/*/SKILL.md")):
        refs = sorted((skill_md.parent / "references").rglob("*.md"))
        for ref in refs:
            others = [skill_md, *(r for r in refs if r != ref)]
            rel = ref.relative_to(skill_md.parent).as_posix()
            if not any(rel in o.read_text(encoding="utf-8")
                       or (ref.name in o.read_text(encoding="utf-8") and o.parent == ref.parent)
                       for o in others):
                orphans.append(str(ref.relative_to(ROOT)))
    assert not orphans, f"reference files no SKILL.md or sibling links to: {orphans}"


def test_no_skill_reaches_into_a_folder_outside_this_plugin():
    # What several skills share is in the webcompanion package. A skill file naming `../../../<other plugin>/` or
    # a sibling plugin's folder would break when the plugin is installed alone.
    names = {p.name for p in ROOT.parent.iterdir() if p.is_dir() and p != ROOT}
    offenders = []
    for f in ROOT.rglob("*"):
        if not f.is_file() or f.suffix not in {".py", ".sh", ".js", ".mjs", ".html", ".json"}:
            continue
        if any(part in {"node_modules", "__pycache__", "vendor", "tests", ".gradle", "build"} for part in f.relative_to(ROOT).parts):
            continue
        if any(part.endswith(".built") for part in f.relative_to(ROOT).parts):   # a build's output (webcompanion's page files), not source
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        for n in names:
            if re.search(r"plugins[/\\]" + re.escape(n) + r"\b|\.\./\.\./\.\./" + re.escape(n), text):
                offenders.append((str(f.relative_to(ROOT)), n))
    assert not offenders, offenders
