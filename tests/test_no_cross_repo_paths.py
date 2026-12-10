"""Every tool is its own sandbox: no code names another repository's checkout by path.

This repository's own default checkout (`~/projects/glasshouse`, used for a remote machine's journey path) is not another repository."""
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAD = re.compile(r"projects/(?!glasshouse(?![\w-]))[A-Za-z0-9_.-]+|\$HOME/projects|\$\{HOME\}/projects")
CODE = {".py", ".js", ".mjs", ".sh", ".toml", ".json", ".yml", ".yaml", ".css", ".html", ".kts", ".java", ".kt", ".ts"}
SKIP = {".git", ".scratch", ".claude", "node_modules", "build", "dist", "__pycache__", "docs", ".venv", "fixtures"}


def files_of(root: Path):
    """The repository's own files, committed or about to be: never what git ignores (a `.worktrees/` copy of an old
    branch, a build), which differs from machine to machine."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    names = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           check=True, capture_output=True, text=True, env=env).stdout.split("\0")
    return [root / n for n in sorted(set(names)) if n and (root / n).is_file()]


def offenders(root: Path) -> list:
    hits = []
    for p in files_of(root):
        rel = p.relative_to(root)
        if SKIP & set(rel.parts):
            continue
        if p.suffix not in CODE and not (p.parent.name == "bin" or p.parent.name == ".githooks"):
            continue
        if p.name == "test_no_cross_repo_paths.py":
            continue
        for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if BAD.search(line):
                hits.append(f"{rel}:{n}: {line.strip()[:110]}")
    return hits


def test_code_names_no_checkout_path():
    assert files_of(ROOT), "git lists no file here"
    hits = offenders(ROOT)
    assert not hits, "\n".join(hits)


def test_it_reads_the_repositorys_files_and_nothing_git_ignores(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True,
                   env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    (tmp_path / ".gitignore").write_text(".worktrees/\n")
    for name, line in ((".worktrees/old/a.py", "X = '~/projects/other/x'"), ("mine.py", "X = '~/projects/glasshouse/x'"),
                       ("new.py", "X = '~/projects/glasshouse-copy/x'")):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(line + "\n")
    assert [h.split(":")[0] for h in offenders(tmp_path)] == ["new.py"]
