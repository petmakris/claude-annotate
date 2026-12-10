"""Every tool is its own sandbox: no code names another repository's checkout by path.

This repository's own default checkout (`~/projects/glasshouse`, used for a remote machine's journey path) is not another repository."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAD = re.compile(r"projects/(?!glasshouse\b)[A-Za-z0-9_.-]+|\$HOME/projects|\$\{HOME\}/projects")
CODE = {".py", ".js", ".mjs", ".sh", ".toml", ".json", ".yml", ".yaml", ".css", ".html", ".kts", ".java", ".kt", ".ts"}
SKIP = {".git", ".scratch", ".claude", "node_modules", "build", "dist", "__pycache__", "docs", ".venv", "fixtures"}


def test_code_names_no_checkout_path():
    hits = []
    for p in ROOT.rglob("*"):
        rel = p.relative_to(ROOT)
        if not p.is_file() or SKIP & set(rel.parts):
            continue
        if p.suffix not in CODE and not (p.parent.name == "bin" or p.parent.name == ".githooks"):
            continue
        if p.name == "test_no_cross_repo_paths.py":
            continue
        for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if BAD.search(line):
                hits.append(f"{rel}:{n}: {line.strip()[:110]}")
    assert not hits, "\n".join(hits)
