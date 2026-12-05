"""Forwarding home verbs from a machine that is not home (design 3.1, 16.1, 16.2).

The line is `ssh -o ServerAliveInterval=30 <home> python3 <remote_cli> <verb> ...`: an absolute program
path from config.json, never a bare `icons`, because a non-interactive ssh has no `icons`, `uv` or secret
tool on its PATH. A local file argument is streamed to `<remote_state>/incoming/<id>/` first (tar over the
same ssh) and its path rewritten in the forwarded line.
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

from .common import HOME_FAIL, USAGE, IconsError

SSH_OPTS = ["-o", "ServerAliveInterval=30"]


def remote_word(path):
    """Shell-quote a remote path but keep a leading `~/` for the remote shell to expand."""
    if path.startswith("~/"):
        return "~/" + shlex.quote(path[2:])
    return shlex.quote(path)


def line(cfg, verb, args, tty=False):
    """The argv that runs `verb args` on home. With `tty` ssh gets a terminal of its own (`-t`), so home's own
    question (a yes, a raise, a resume) is asked of the person at this keyboard with home's real numbers."""
    cli = cfg.get("remote_cli") or ""
    if not cli:
        raise IconsError(HOME_FAIL, "home is %s but config.json names no remote_cli (the program's path there)" % cfg["home"])
    # A path streamed to home starts with `~/`: the remote shell must expand it, so it stays unquoted there.
    remote = " ".join(["python3", remote_word(cli), shlex.quote(verb)] + [remote_word(a) for a in args])
    return ["ssh"] + (["-t"] if tty else []) + SSH_OPTS + [cfg["home"], remote]


def stream_files(cfg, paths, run=None):
    """Send local files or folders to home's incoming folder; {local path: remote path}."""
    run = run or subprocess.run
    rid = secrets.token_hex(2)
    base = "%s/incoming/%s" % ((cfg.get("remote_state") or "~/.local/state/icons").rstrip("/"), rid)
    tmp = tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False)
    tmp.close()
    try:
        with tarfile.open(tmp.name, "w:gz") as tar:
            for p in paths:
                tar.add(p, arcname=os.path.basename(os.path.normpath(p)))
        size = os.path.getsize(tmp.name)
        cmd = ["ssh"] + SSH_OPTS + [cfg["home"], "mkdir -p %s && tar -xzf - -C %s" % (remote_word(base), remote_word(base))]
        with open(tmp.name, "rb") as f:
            res = run(cmd, stdin=f, capture_output=True)
        if res.returncode != 0:
            err = (res.stderr or b"").decode(errors="replace").strip().splitlines()
            raise IconsError(HOME_FAIL, "%s is not reachable over ssh: %s" % (cfg["home"], err[-1] if err else "ssh failed"))
    finally:
        os.unlink(tmp.name)
    return {p: "%s/%s" % (base, os.path.basename(os.path.normpath(p))) for p in paths}, size, base


def file_args(verb, args):
    """Which positional arguments of `verb` are local files to stream (design 16.2)."""
    if verb == "add" and args:
        return [args[0]] if os.path.exists(args[0]) else []
    if verb == "import-env" and args and not args[0].startswith("-"):
        return [args[0]] if os.path.isdir(args[0]) else []
    out = []
    for i, a in enumerate(args[:-1]):
        if a == "--ref-file" and os.path.exists(args[i + 1]):
            out.append(args[i + 1])
    return out


def _chunks(stream, tty):
    """What home printed, as it comes. Over a terminal a prompt has no newline, so read whatever has arrived
    instead of waiting for a whole line."""
    if tty and hasattr(stream, "read1"):
        while True:
            chunk = stream.read1(4096)
            if not chunk:
                return
            yield chunk
    else:
        yield from iter(stream.readline, b"")


def run(cfg, verb, args, out=None, err=None, popen=None, run_=None, quiet=False, tty=False):
    """Forward and stream; the remote exit code, or 5 with the real ssh error when ssh itself failed."""
    out, err = out or sys.stdout, err or sys.stderr
    popen, run_ = popen or subprocess.Popen, run_ or subprocess.run
    if not quiet:
        print("asking %s (ssh) ..." % cfg["home"], file=err)
    files = file_args(verb, args)
    if files:
        mapping, size, base = stream_files(cfg, files, run=run_)
        if not quiet:
            print("sending  %s   %d file%s   %d KB   to %s:%s/   (path rewritten)"
                  % (", ".join(os.path.basename(f) for f in files), len(files), "" if len(files) == 1 else "s",
                     max(1, size // 1024), cfg["home"], base), file=err)
        args = [mapping.get(a, a) for a in args]
    argv = line(cfg, verb, args, tty)
    proc = popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    shown = []
    for chunk in _chunks(proc.stdout, tty):
        text = chunk.decode("utf-8", "replace")
        shown.append(text)
        out.write(text)
        out.flush()
    stderr = proc.stderr.read().decode("utf-8", "replace")
    code = proc.wait()
    if code == 255:
        last = [l for l in stderr.strip().splitlines() if l.strip()]
        print("icons: %s is not reachable over ssh. Reads still work (icons find)." % cfg["home"], file=err)
        if last:
            print("       %s" % last[-1], file=err)
        if verb == "draw":
            # The request may already be filed and drawing on home: say which, so a repeat is not a second draw.
            rids = ANSWER_RID.findall("".join(shown))
            if rids:
                print("       A draw may be running (%s). Check: icons status %s" % (rids[0], rids[0]), file=err)
        return HOME_FAIL
    if stderr:
        err.write(stderr)
    return code


DRAFT_RID = re.compile(r"drafts/(r-[0-9a-f]+)/")
ANSWER_RID = re.compile(r'(?:"request":\s*"|^request\s+)(r-[0-9a-f]+)', re.M)


def draft_requests(verb, text):
    """The requests whose drafts a forwarded answer points at: a draw's own, and any `drafts/<id>/` it names."""
    rids = DRAFT_RID.findall(text)
    if verb == "draw":
        rids = ANSWER_RID.findall(text) + rids
    return list(dict.fromkeys(rids))


def fetch_drafts(cfg, rids, root, run_=None):
    """Copy `drafts/<id>/` of each request from home's library into this machine's (tar over the same ssh).

    Readers such as an app's admin page read a candidate from the local library, so a draw made on home must
    leave its files here too. {request id: number of drawings copied}; a request with no drafts on home is left
    out, and a member of the archive outside its own folder is refused."""
    run_ = run_ or subprocess.run
    lib = remote_word((cfg.get("remote_library") or "~/projects/icons").rstrip("/"))
    got = {}
    for rid in rids:
        folder = "drafts/%s" % rid
        cmd = ["ssh"] + SSH_OPTS + [cfg["home"], "cd %s && test -d %s && tar -czf - %s" % (lib, folder, folder)]
        res = run_(cmd, capture_output=True)
        if res.returncode != 0 or not res.stdout:
            continue
        with tarfile.open(fileobj=io.BytesIO(res.stdout), mode="r:gz") as tar:
            # macOS tar adds a "._name" entry beside any file that has extended attributes: not a drawing, left out
            members = [m for m in tar.getmembers() if not os.path.basename(m.name).startswith("._")]
            for m in members:
                parts = m.name.split("/")
                if not (m.isfile() or m.isdir()) or parts[:2] != ["drafts", rid] or ".." in parts:
                    raise IconsError(HOME_FAIL, "refused a draft archive from %s: %s" % (cfg["home"], m.name))
            dest = os.path.join(root, folder)
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            for m in members:
                if m.isfile():
                    target = os.path.join(root, m.name)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with tar.extractfile(m) as src, open(target, "wb") as f:
                        shutil.copyfileobj(src, f)
            got[rid] = len([m for m in members if m.isfile() and not m.name.endswith(".raw.webp")])
    return got


def ping(cfg, run_=None, timeout=20):
    """The forward line as a real no-op: (ok, seconds, the real error)."""
    import time

    run_ = run_ or subprocess.run
    t = time.time()
    try:
        res = run_(line(cfg, "ping", ["--json"]), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, timeout, "ssh timed out after %d s" % timeout
    except OSError as e:
        return False, 0, str(e)
    dt = time.time() - t
    if res.returncode != 0:
        lines = [l for l in (res.stderr or "").strip().splitlines() if l.strip()]
        return False, dt, lines[-1] if lines else "exit %d" % res.returncode
    try:
        return True, dt, json.loads(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return True, dt, res.stdout.strip()
