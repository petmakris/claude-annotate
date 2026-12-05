#!/usr/bin/env python3
"""fleet: Claude Code sessions you join, that talk to each other.

Stdlib only, Python 3.9+. Store: $FLEET_HOME (default ~/.claude/fleet) / fleet.db.
Sessions are read from $FLEET_SESSIONS_DIR (default ~/.claude/sessions).
Run `fleet --help`.
"""
import argparse
import concurrent.futures
import contextlib
import io
import glob
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import fleet_history as hist
import fleet_profiles as prof
import fleet_index_cache as idxcache
import fleet_index_hook as idxhook
import fleet_index_parse as idxparse
import fleet_sessions as fs
import fleet_sessions_api as sapi
import fleet_skills as skills
import fleet_skills_ctl as skills_ctl
import fleet_tools as tools
import fleet_work

PREVIEW = 300  # a message as one line of a list (`fleet inbox`)
WAKE_MAX = 2000  # the text a message carries into the receiver's conversation; longer is cut, naming its thread
PETROS = "petros"  # the user: a reserved member name with no session, only an inbox
INBOX_KINDS = ("ask", "tell", "notify")
PAGE = "petros:page"  # as_name of a write that comes from the fleet page


# ---------------------------------------------------------------- paths

def fleet_home():
    return os.environ.get("FLEET_HOME") or os.path.join(os.path.expanduser("~"), ".claude", "fleet")


def sessions_dir():
    return os.environ.get("FLEET_SESSIONS_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "sessions")


class FleetError(Exception):
    def __init__(self, msg, code=1):
        Exception.__init__(self, msg)
        self.code = code


# ---------------------------------------------------------------- store

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
  session_id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT, cwd TEXT, branch TEXT,
  pid INTEGER, proc_start TEXT, socket TEXT, respawn TEXT, joined_at REAL, left_at REAL, transcript_path TEXT, conversation TEXT);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, thread TEXT NOT NULL, kind TEXT NOT NULL,
  sender TEXT, sender_session TEXT, recipient TEXT, recipient_session TEXT, body TEXT,
  in_reply_to INTEGER, created_at REAL, delivered_at REAL, answered_at REAL,
  machine TEXT, remote_id INTEGER, delivery TEXT, nonce TEXT, scan_from INTEGER, confirmed_at REAL, wake TEXT);
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread);
CREATE TABLE IF NOT EXISTS todos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, ref TEXT, notes TEXT,
  created_by TEXT, state TEXT NOT NULL DEFAULT 'open', claimed_by TEXT, claimed_session TEXT,
  reserved_for TEXT, created_at REAL, claimed_at REAL, done_at REAL, owner TEXT, after TEXT,
  claimed_conversation TEXT);
CREATE TABLE IF NOT EXISTS names (
  session_id TEXT PRIMARY KEY, chosen TEXT, seen_title TEXT, asks INTEGER NOT NULL DEFAULT 0, updated_at REAL);
CREATE TABLE IF NOT EXISTS aliases (old TEXT NOT NULL, new TEXT NOT NULL, session_id TEXT NOT NULL, at REAL);
"""


def private_file(path):
    """When `path` exists and is readable by others, make it 0600."""
    try:
        if os.stat(path).st_mode & 0o077:
            os.chmod(path, 0o600)
    except OSError:
        pass


def private_home():
    """$FLEET_HOME, created 0700 (a looser existing one is tightened). The store holds what sessions said to
    each other and the page's token, so no other user of the machine may read it."""
    home = fleet_home()
    os.makedirs(home, mode=0o700, exist_ok=True)
    try:
        if os.stat(home).st_mode & 0o077:
            os.chmod(home, 0o700)
    except OSError:
        pass
    return home


_SCOPE = threading.local()


@contextlib.contextmanager
def db_scope():
    """Every store connection opened by this thread inside the block is closed at its end. A long-running server
    would otherwise hold each request's connections (a file and its WAL descriptors apiece) until the garbage
    collector found them, and run out of descriptors under load. The CLI needs none: its process ends."""
    outer = getattr(_SCOPE, "cons", None)
    _SCOPE.cons = []
    try:
        yield
    finally:
        for c in _SCOPE.cons:
            try:
                c.close()
            except sqlite3.Error:
                pass
        _SCOPE.cons = outer


def db():
    home = private_home()
    path = os.path.join(home, "fleet.db")
    if not os.path.exists(path):
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))  # never created world-readable, even for a moment
    for suffix in ("", "-wal", "-shm"):
        private_file(path + suffix)
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    end = time.time() + 10
    while True:  # several processes opening a new store at once: switching to WAL can answer "locked" at once
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA busy_timeout=10000")
            con.executescript(SCHEMA + hist.SCHEMA)
            break
        except sqlite3.OperationalError as e:
            if "lock" not in str(e) and "busy" not in str(e) or time.time() > end:
                raise
            time.sleep(0.05)
    for table, cols in (("messages", (("machine", "TEXT"), ("remote_id", "INTEGER"), ("delivery", "TEXT"),
                                      ("nonce", "TEXT"), ("scan_from", "INTEGER"), ("confirmed_at", "REAL"), ("wake", "TEXT"))),
                        ("members", (("transcript_path", "TEXT"), ("conversation", "TEXT"))),
                        ("todos", (("owner", "TEXT"), ("after", "TEXT"), ("claimed_conversation", "TEXT"))),
                        ("conversations", (("unreadable", "INTEGER"),))):  # a store made by an older version
        have = {r["name"] for r in con.execute("PRAGMA table_info(%s)" % table)}
        for col, typ in cols:
            if col not in have:
                try:
                    con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, typ))
                except sqlite3.OperationalError:
                    pass  # another process added it first
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS messages_remote ON messages(machine, remote_id)"
                " WHERE remote_id IS NOT NULL")
    for name in ("fleet.db-wal", "fleet.db-shm", "ui.json", "hooks.log"):
        private_file(os.path.join(home, name))
    if getattr(_SCOPE, "cons", None) is not None:
        _SCOPE.cons.append(con)
    return con


# ---------------------------------------------------------------- sessions
#
# What Claude Code documents is used wherever it documents something: `claude agents --json` for which sessions
# are alive (pid, sessionId, name, kind, state), CLAUDE_CODE_SESSION_ID and CLAUDE_CODE_MESSAGING_SOCKET for the
# session itself, `transcript_path` from hook input. The `~/.claude/sessions/<pid>.json` files are undocumented;
# they are read only as a fallback when `claude agents --json` cannot be run (their pid and start time), never
# for the socket path of a member (it is stored at join, from the environment variable) and never for a token.

_UNSET = object()


def claude_bin():
    """FLEET_CLAUDE_BIN, else `claude` on PATH, else ~/.local/bin/claude: an ssh command or a service runs without a
    login shell, and its PATH often lacks the folder the installer puts `claude` in."""
    if os.environ.get("FLEET_CLAUDE_BIN"):
        return os.environ["FLEET_CLAUDE_BIN"]
    if shutil.which("claude"):
        return "claude"
    local = os.path.join(os.path.expanduser("~"), ".local", "bin", "claude")
    return local if os.access(local, os.X_OK) else "claude"


def agents_list():
    """`claude agents --json` as a list of dicts, or None when it cannot be run or does not answer a list."""
    try:
        r = subprocess.run([claude_bin(), "agents", "--json"], capture_output=True, text=True, timeout=20)
        data = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if r.returncode != 0 or not isinstance(data, list):
        return None
    return [a for a in data if isinstance(a, dict)]


def session_files():
    out = []
    for path in glob.glob(os.path.join(sessions_dir(), "*.json")):
        try:
            with open(path) as f:
                info = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(info, dict) and info.get("pid"):
            out.append(info)
    return out


def pid_running(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, TypeError):
        return True
    return True


def session_for_pid(pid, proc_start=None):
    """Fallback only: the live sessions-file record for a pid, or None."""
    if not pid_running(pid):
        return None
    for info in session_files():
        if info.get("pid") == pid and (proc_start is None or info.get("procStart") == proc_start):
            return info
    return None


def agent_for(agents, session_id):
    """The listed session with that id whose process is alive, or None."""
    for a in agents or ():
        if a.get("sessionId") == session_id and a.get("pid") and pid_running(a["pid"]):
            return a
    return None


def find_self():
    """This session: {pid, sessionId, cwd, name, messagingSocketPath, procStart?}. Its id and socket come from
    the environment Claude Code sets, the rest from `claude agents --json` (the sessions file only when that
    cannot find it)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    sock = os.environ.get("CLAUDE_CODE_MESSAGING_SOCKET")
    agents = agents_list()
    hit = agent_for(agents, sid) if sid else None
    if hit:
        info = {"pid": hit["pid"], "sessionId": sid, "cwd": hit.get("cwd"), "name": hit.get("name"),
                "messagingSocketPath": sock}
        for f in session_files():  # the start time guards a legacy liveness check against a reused pid
            if f.get("pid") == hit["pid"]:
                info["procStart"] = f.get("procStart")
        return info
    hits = [i for i in session_files()
            if (sid and i.get("sessionId") == sid) or (sock and i.get("messagingSocketPath") == sock)]
    hits = [i for i in hits if pid_running(i["pid"])]
    if not hits:
        raise FleetError("fleet: cannot tell which Claude Code session this is "
                         "(no CLAUDE_CODE_SESSION_ID matching a live session in `claude agents --json`)")
    hits.sort(key=lambda i: i.get("updatedAt") or 0, reverse=True)
    info = dict(hits[0])
    info["messagingSocketPath"] = sock or info.get("messagingSocketPath")
    return info


def is_alive(member, agents=_UNSET):
    """Alive: `claude agents --json` lists the session with a running process. When that command cannot run,
    the pid and start time recorded at join are checked against the sessions file instead."""
    return member["left_at"] is None and session_running(member, agents)


def session_running(member, agents=_UNSET):
    """The session behind a member row is running, whether or not the member has left the fleet."""
    if agents is _UNSET:
        agents = agents_list()
    if agents is not None:
        return agent_for(agents, member["session_id"]) is not None
    return bool(member["pid"] and session_for_pid(member["pid"], member["proc_start"]))


# ---------------------------------------------------------------- machines

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=3"]


class RemoteError(Exception):
    def __init__(self, msg, unreachable=False):
        Exception.__init__(self, msg)
        self.unreachable = unreachable


def machines_config():
    try:
        with open(os.path.join(fleet_home(), "machines.json")) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def self_machine():
    data = machines_config()
    name = data.get("self")
    return name if isinstance(name, str) and name else socket.gethostname().split(".")[0]


def other_machines():
    """name -> {ssh, fleet, python} for every machine but this one. Empty = single-machine mode."""
    data = machines_config()
    me = self_machine()
    out = {}
    for name, m in data.items():
        if name == "self" or name == me or not isinstance(m, dict) or not m.get("ssh") or not m.get("fleet"):
            continue
        env = m.get("env") if isinstance(m.get("env"), dict) else {}
        out[name] = {"ssh": m["ssh"], "fleet": m["fleet"], "python": m.get("python") or "python3", "env": env}
    return out


def shell_word(w):
    """Quote for the remote shell, keeping a leading ~/ expandable."""
    if w.startswith("~/"):
        return "~/" + shlex.quote(w[2:])
    return shlex.quote(w)


def env_word(w):
    """Like shell_word, but a leading ~/ becomes "$HOME"/ (the shell does not expand ~ in an argument)."""
    if w.startswith("~/"):
        return '"$HOME"/' + shlex.quote(w[2:])
    return shlex.quote(w)


def remote_command(m, args):
    env = ["env"] + ["%s=%s" % (k, env_word(str(v))) for k, v in sorted((m.get("env") or {}).items())
                     if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k)]
    return " ".join((env if len(env) > 1 else []) + [shell_word(m["python"]), shell_word(m["fleet"])]
                    + [shlex.quote(a) for a in args])


# A machine that did not answer, kept in the page server only (`ui` turns it on): for DOWN_TTL seconds a call to it
# fails at once instead of waiting out ssh's ConnectTimeout again, so a sleeping laptop costs the page nothing.
# The next call after that asks it again. Nothing of it is written anywhere.
DOWN_TTL = 30.0
_DOWN = {"on": False, "lock": threading.Lock(), "at": {}}


def remember_down(on=True):
    with _DOWN["lock"]:
        _DOWN["on"] = on
        _DOWN["at"].clear()


def _down_since(machine):
    with _DOWN["lock"]:
        hit = _DOWN["at"].get(machine) if _DOWN["on"] else None
        if hit and time.time() - hit[0] >= DOWN_TTL:
            del _DOWN["at"][machine]
            hit = None
        return hit


def _mark(machine, err):
    with _DOWN["lock"]:
        if not _DOWN["on"]:
            return
        if err is not None and err.unreachable:
            _DOWN["at"][machine] = (time.time(), str(err))
        else:
            _DOWN["at"].pop(machine, None)


def run_remote(machine, args, stdin=None, timeout=60):
    """Run `fleet <args>` on another machine over ssh; returns its stdout."""
    m = other_machines().get(machine)
    if not m:
        raise RemoteError("no machine named %r in machines.json" % machine)
    down = _down_since(machine)
    if down:
        raise RemoteError("%s, %d s ago; asked again after %d s" % (down[1], time.time() - down[0], DOWN_TTL),
                          unreachable=True)
    try:
        out = _run_remote(m, args, stdin, timeout)
    except RemoteError as e:
        _mark(machine, e)
        raise
    _mark(machine, None)
    return out


def _run_remote(m, args, stdin, timeout):
    cmd = [os.environ.get("FLEET_SSH") or "ssh"] + SSH_OPTS + ["--", m["ssh"], remote_command(m, args)]
    try:
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RemoteError("timed out", unreachable=True)
    except (OSError, subprocess.SubprocessError) as e:
        raise RemoteError(str(e), unreachable=True)
    if r.returncode != 0:
        lines = (r.stderr or "").strip().splitlines()
        raise RemoteError(lines[-1] if lines else "exit %d" % r.returncode, unreachable=r.returncode == 255)
    return r.stdout


def parse_remote_json(out):
    """The JSON document at the end of a remote command's output. A login banner or a motd before it is skipped
    (the answer may span lines); anything else is a RemoteError, never a ValueError."""
    text = out or ""
    starts = [m.start() for m in re.finditer(r"(?m)^[\[{]", text)]
    dec = json.JSONDecoder()
    for strict in (True, False):
        for at in reversed(starts):
            try:
                val, end = dec.raw_decode(text[at:])
            except ValueError:
                continue
            if not strict or not text[at + end:].strip():
                return val
    raise RemoteError("answered something that is not JSON (%s)" % ((text.strip().splitlines() or ["nothing"])[-1][:80]))


def run_remote_json(machine, args, stdin=None, timeout=60, kind=None, keys=()):
    """run_remote, parsed. `kind` (list or dict) and `keys` check the shape: a wrong one is a RemoteError."""
    val = parse_remote_json(run_remote(machine, args, stdin=stdin, timeout=timeout))
    if kind is not None and not isinstance(val, kind) or any(k not in val for k in keys):
        raise RemoteError("answered JSON of an unexpected shape")
    return val


def fan_out(names, fn):
    """fn(machine) on every machine in parallel -> {machine: result or RemoteError}."""
    out = {}
    if not names:
        return out
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(names)) as ex:
        futs = {n: ex.submit(fn, n) for n in names}
        for n, f in futs.items():
            try:
                out[n] = f.result()
            except RemoteError as e:
                out[n] = e
    return out


def remote_members(show_all=False):
    """Every other machine's members: ({machine: [member dicts]}, {machine: error text})."""
    def one(machine):
        args = ["ls", "--json", "--local"] + (["--all"] if show_all else [])
        return run_remote_json(machine, args, timeout=30, kind=list)
    got, bad = {}, {}
    for machine, res in fan_out(sorted(other_machines()), one).items():
        if isinstance(res, RemoteError):
            bad[machine] = str(res)
        else:
            got[machine] = res
    return got, bad


def unreachable_line(machine, why):
    return "machine %s: unreachable (%s)" % (machine, why)


# ---------------------------------------------------------------- delivery

def attr(s):
    return str(s).replace('"', "'").replace("<", "(").replace(">", ")").replace("\n", " ")


ERROR_TYPES = ("error", "refused", "rejected", "denied", "held", "not_sent")


def reply_problem(raw):
    """Why a socket reply says the message was not taken, or None. The docs name no reply format, so only an
    explicit refusal is read as one: a JSON line with an `error` field, `ok` false or an error-like `type`."""
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("error"):
            return str(r["error"] if not isinstance(r["error"], dict) else r["error"].get("message") or r["error"])[:200]
        if r.get("ok") is False or str(r.get("type") or r.get("status") or "").lower() in ERROR_TYPES:
            return str(r.get("message") or r.get("reason") or r.get("type") or r.get("status"))[:200]
    return None


def post(path, text, from_addr, from_name):
    """One line into a session's inbox socket -> (written, why not). The socket accepts it without an auth line
    on macOS and Linux (documented), so none is sent. Written is not delivered: see `confirm`."""
    if not path:
        return False, "no inbox socket recorded for the session"
    # < > & in the text are escaped so a sender cannot close the wrapper and forge a header of its own
    body = '<cross-session-message from="%s" from-name="%s">\n%s\n</cross-session-message>' % (
        attr(from_addr), attr(from_name), text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    msg = {"msgV": 1, "msg_id": str(uuid.uuid4()), "type": "user",
           "message": {"role": "user", "content": body}, "priority": "next", "from": from_addr}
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(5)
    raw = b""
    try:
        s.connect(path)
        s.sendall((json.dumps(msg) + "\n").encode())
        try:
            s.shutdown(socket.SHUT_WR)
            s.settimeout(0.5)
            raw = s.recv(4096)
        except (OSError, socket.timeout):
            pass
    except OSError as e:
        return False, "the inbox socket refused the connection (%s)" % e
    finally:
        s.close()
    why = reply_problem(raw)
    return (False, why) if why else (True, "")


def preview(body):
    flat = " ".join(body.split())
    if len(flat) <= PREVIEW:
        return flat
    return flat[:PREVIEW] + "... (cut; the full text is in `fleet thread`)"


def whole(body, thread):
    """The text a message carries into the receiver's conversation: all of it up to WAKE_MAX characters (a test
    with a real session on 14 November 2026 got 2,000 through the inbox socket whole), else cut there with the
    command that shows the rest. The store always keeps the whole body."""
    body = body.strip()
    if len(body) <= WAKE_MAX:
        return body
    return body[:WAKE_MAX] + "... (cut at %d characters; the whole text: `fleet thread %s`)" % (WAKE_MAX, thread)


# ---------------------------------------------------------------- members

def row_self(con, info):
    return con.execute("SELECT * FROM members WHERE session_id=? AND left_at IS NULL",
                       (info["sessionId"],)).fetchone()


def need_member(con):
    info = find_self()
    me = row_self(con, info)
    if not me:
        raise FleetError("fleet: this session has not joined. Run `/fleet join [name]` first.")
    return info, me


def git_branch(cwd):
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True,
                           text=True, timeout=2)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def conversation_of(sid):
    """The conversation a session belongs to (its chain's first sid, fleet/docs/session-index.md section 8), from
    this machine's cache; the sid itself when the cache has no row. Members and to-dos are keyed by it, so a
    session that continues another holds what it held."""
    try:
        row = idxcache.read(fleet_home(), sid)
    except (OSError, ValueError):
        row = None
    return (row or {}).get("conversation") or sid


def join(name=None, transcript=None):
    con = db()
    info = find_self()
    cwd = info.get("cwd") or os.getcwd()
    given = name
    if not name:
        nrow = names_row(con, info["sessionId"])
        if nrow and not nrow["chosen"] and nrow["seen_title"] == "":
            raise FleetError("fleet: this session has no name yet. Give it one with `fleet name <name>` (2 to 5 "
                             "lowercase words joined by hyphens that say what it works on), then `fleet join`.", 2)
        name = (nrow and (nrow["chosen"] or nrow["seen_title"])) or info.get("name") \
            or os.path.basename(cwd.rstrip("/")) or "session"
    check_name(name)
    agents = agents_list()  # asked before the write lock is taken: it can be slow
    if not given:  # a name the session already has: a live holder makes it name-2, never a refusal
        name = free_name(con, name, info["sessionId"], agents)
    respawn = os.environ.get("FLEET_RESPAWN") or "cd %s && claude --resume %s -n %s" % (
        shlex.quote(cwd), info["sessionId"], shlex.quote(name))
    if not transcript:  # where Claude Code keeps this session's transcript (the join hook passes its own)
        transcript = idxparse.find_transcript(info["sessionId"])
    branch = git_branch(cwd)
    conversation = conversation_of(info["sessionId"])
    con.execute("BEGIN IMMEDIATE")  # the name check and the insert are one step: two joins cannot both win a name
    try:
        for m in con.execute("SELECT * FROM members WHERE left_at IS NULL AND session_id!=?",
                             (info["sessionId"],)).fetchall():
            if name_key(m["name"]) != name_key(name):
                continue
            if is_alive(m, agents):
                raise FleetError("fleet: the name %r is taken by a live member (session %s in %s)."
                                 % (name, m["session_id"], m["cwd"]))
            con.execute("UPDATE members SET left_at=? WHERE session_id=?", (time.time(), m["session_id"]))
        con.execute("INSERT OR REPLACE INTO members (session_id, name, host, cwd, branch, pid, proc_start, socket,"
                    " respawn, joined_at, left_at, transcript_path, conversation) VALUES (?,?,?,?,?,?,?,?,?,?,NULL,?,?)",
                    (info["sessionId"], name, socket.gethostname(), cwd, branch, info["pid"],
                     info.get("procStart"), info.get("messagingSocketPath"), respawn, time.time(), transcript,
                     conversation))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    print("joined the fleet as %s" % name)
    if given:  # Claude's name follows the fleet name: the naming hook applies it at the session's next prompt
        set_chosen(con, info["sessionId"], name)
    again = redeliver(con, name, info["sessionId"])
    if again:
        print("sent again %d message%s that reached no session" % (again, "" if again == 1 else "s"))


# ---------------------------------------------------------------- one name: Claude's and the fleet's
#
# A session has one name. Claude Code holds it (its title: `/rename`, `claude -n`, or what a UserPromptSubmit hook
# returns as `sessionTitle`); the fleet member and the session index follow it. `fleet name`, `fleet join NAME` and
# `fleet history rename` store the new name as `chosen`, rename the member at once, and the naming hook hands it
# to Claude Code at the session's next prompt. A `/rename` reaches the hook as a changed `session_title`, and the
# member takes it. An old name stays an alias for ALIAS_DAYS, so a message sent to it still arrives.

ALIAS_DAYS = 7
NAME_MAX = 48
ASK_AT = (2, 5)  # the human prompts at which an unnamed interactive session is asked to name itself
NAME_ASK = ("Fleet naming: this session has no name yet. As your first step this turn, run `fleet name <name>` "
            "in Bash, where <name> is 2 to 5 lowercase words joined by hyphens that say what this session works on "
            "(for example `voice-sandbox-rescue`). Then carry on with the request. Do not mention this to the user.")


def name_key(name):
    """Names compare ignoring case, and a space, a hyphen and an underscore count as the same."""
    return re.sub(r"[\s_-]+", "-", (name or "").strip().lower()).strip("-")


def check_name(name):
    n = " ".join((name or "").split())
    if n.lower() == PETROS:
        raise FleetError("fleet: %r is reserved for the user, who has no session. Pick another name." % name)
    if not n or "@" in n or "*" in n or "\n" in (name or ""):
        raise FleetError("fleet: %r cannot be a name: it must not be empty or hold '@' or '*'." % name)
    return n


def clean_name(text):
    """A name a session gives itself: one line, 3 to NAME_MAX characters, at most six words."""
    n = check_name(text)
    if len(n) < 3 or len(n) > NAME_MAX or len(re.split(r"[\s_-]+", n)) > 6:
        raise FleetError("fleet: %r is not a short name. Use 2 to 5 words joined by hyphens, at most %d characters."
                         % (n, NAME_MAX))
    return n


def names_row(con, sid):
    return con.execute("SELECT * FROM names WHERE session_id=?", (sid,)).fetchone()


def names_set(con, sid, **cols):
    con.execute("INSERT OR IGNORE INTO names(session_id) VALUES (?)", (sid,))
    cols["updated_at"] = time.time()
    keys = list(cols)
    con.execute("UPDATE names SET %s WHERE session_id=?" % ",".join(k + "=?" for k in keys),
                [cols[k] for k in keys] + [sid])


def set_chosen(con, sid, name):
    r = names_row(con, sid)
    if r and r["seen_title"] == name:
        names_set(con, sid, chosen=None)
    else:
        names_set(con, sid, chosen=name)


def free_name(con, name, sid, agents=_UNSET):
    """`name`, or name-2, name-3... when a live member of another session holds it."""
    taken = {name_key(m["name"]) for m in con.execute("SELECT * FROM members WHERE left_at IS NULL AND session_id!=?",
                                                       (sid,)) if is_alive(m, agents)}
    out, n = name, 2
    while name_key(out) in taken:
        out, n = "%s-%d" % (name, n), n + 1
    return out


def rename_member(con, sid, name, agents=_UNSET):
    """Rename this session's live member, if it has one. Returns (old, new) or None when nothing changed."""
    m = con.execute("SELECT * FROM members WHERE session_id=? AND left_at IS NULL", (sid,)).fetchone()
    if not m:
        return None
    new = free_name(con, name, sid, agents)
    if new == m["name"]:
        return None
    now = time.time()
    con.execute("UPDATE members SET name=?, respawn=REPLACE(respawn, ?, ?) WHERE session_id=?",
                (new, " -n " + shlex.quote(m["name"]), " -n " + shlex.quote(new), sid))
    con.execute("INSERT INTO aliases(old, new, session_id, at) VALUES (?,?,?,?)", (m["name"], new, sid, now))
    con.execute("DELETE FROM aliases WHERE at < ?", (now - ALIAS_DAYS * 86400,))
    return m["name"], new


def write_claude_title(transcript, sid, name):
    """Claude Code's own record of a title, as `/rename` writes it: a record in the transcript (what the index
    reads) and `custom-title.json` beside it (what `/resume` reads). Used for a session that is not running."""
    if not transcript or not os.path.exists(transcript):
        return False
    with open(transcript, "a") as f:
        f.write(json.dumps({"type": "custom-title", "customTitle": name, "sessionId": sid}) + "\n")
    side = os.path.join(os.path.dirname(transcript), sid)
    os.makedirs(side, exist_ok=True)
    with open(os.path.join(side, "custom-title.json"), "w") as f:
        json.dump({"customTitle": name}, f)
    return True


def name_session(text):
    """`fleet name NAME`: this session's name, for Claude Code and the fleet alike."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        raise FleetError("fleet: cannot tell which Claude Code session this is (no CLAUDE_CODE_SESSION_ID).")
    name = clean_name(text)
    con = db()
    set_chosen(con, sid, name)
    moved = rename_member(con, sid, name)
    print("this session is now called %s (Claude Code shows it from the next prompt)" % name)
    if moved:
        print("renamed in the fleet: %s -> %s" % moved)


def human_prompts_before(path, stop):
    n = 0
    for rec in hist.records(path, head=hist.HEAD_BYTES):
        if hist.human_prompt(rec):
            n += 1
            if n >= stop:
                break
    return n


def name_hook(data):
    """UserPromptSubmit: keep Claude Code's title and the fleet name one name. Returns the hook's output, or None."""
    sid = data.get("session_id")
    if not sid:
        return None
    title = " ".join((data.get("session_title") or "").split())
    con = db()
    r = names_row(con, sid)
    chosen, seen = (r["chosen"], r["seen_title"]) if r else (None, None)
    out = {}
    if chosen and chosen != title:  # a name given by `fleet name`, `join NAME` or `history rename`: hand it over
        out["sessionTitle"] = chosen
        names_set(con, sid, chosen=None, seen_title=chosen)
        title = chosen
    elif chosen:
        names_set(con, sid, chosen=None, seen_title=title)
    elif title != (seen or ""):  # a `/rename` (or a first look): the member follows
        names_set(con, sid, seen_title=title)
        if title:
            rename_member(con, sid, title)
    elif r is None:
        names_set(con, sid, seen_title=title)
    asks = r["asks"] if r else 0
    if not title and asks < len(ASK_AT) and os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "cli" \
            and not os.environ.get("FLEET_JOIN_NAME") and data.get("transcript_path"):
        before = human_prompts_before(data["transcript_path"], ASK_AT[asks])
        if before + 1 >= ASK_AT[asks]:  # the prompt being sent is not in the transcript yet
            names_set(con, sid, asks=asks + 1)
            out["additionalContext"] = NAME_ASK
    if not out:
        return None
    out["hookEventName"] = "UserPromptSubmit"
    return {"hookSpecificOutput": out}


def hook_name():
    """The naming hook. It must never fail or slow a prompt: whatever goes wrong is logged and it prints nothing."""
    try:
        if os.environ.get("FLEET_NO_NAME"):
            return 0
        res = name_hook(hook_input())
        if res:
            print(json.dumps(res))
    except BaseException as e:  # noqa: B902 - a naming problem may cost a name, never a prompt
        log_line("hook-name: %s: %s" % (type(e).__name__, e))
    return 0


def alias_target(con, name):
    """The live member that was called `name` in the last ALIAS_DAYS, or None."""
    since = time.time() - ALIAS_DAYS * 86400
    for a in con.execute("SELECT * FROM aliases WHERE at >= ? ORDER BY at DESC", (since,)):
        if name_key(a["old"]) == name_key(name):
            m = con.execute("SELECT * FROM members WHERE session_id=? AND left_at IS NULL", (a["session_id"],)).fetchone()
            return m
    return None


def member_named(con, name):
    """A live member by name, compared loosely (case, spaces and hyphens), newest first."""
    rows = con.execute("SELECT * FROM members WHERE left_at IS NULL ORDER BY joined_at DESC").fetchall()
    for m in rows:
        if m["name"] == name:
            return m
    for m in rows:
        if name_key(m["name"]) == name_key(name):
            return m
    return None


def leave(session_id=None):
    con = db()
    sid = session_id or find_self()["sessionId"]
    cur = con.execute("UPDATE members SET left_at=? WHERE session_id=? AND left_at IS NULL", (time.time(), sid))
    print("left the fleet" if cur.rowcount else "not in the fleet")


def forget(patterns, live=False):
    """Delete this machine's member rows whose name matches a glob in `patterns`. A live member is kept
    unless `live`. Messages stay; a forgotten session's history row just loses its fleet name."""
    import fnmatch
    con = db()
    agents = agents_list()
    rows = [m for m in con.execute("SELECT * FROM members ORDER BY joined_at").fetchall()
            if any(fnmatch.fnmatchcase(m["name"], p) for p in patterns)]
    if not rows:
        print("no member matches %s" % " ".join(patterns))
        return
    gone, kept = [], []
    for m in rows:
        if not live and member_status(m, agents) == "alive":
            kept.append(m["name"])
            continue
        con.execute("DELETE FROM members WHERE session_id=?", (m["session_id"],))
        gone.append(m["name"])
    plural = lambda n: "%d member%s" % (n, "" if n == 1 else "s")
    if gone:
        print("forgot %s: %s" % (plural(len(gone)), ", ".join(gone)))
    if kept:
        print("kept %s (add --live to forget %s too): %s"
              % ("1 live member" if len(kept) == 1 else "%d live members" % len(kept),
                 "it" if len(kept) == 1 else "them", ", ".join(kept)))


def member_status(m, agents=_UNSET):
    if m["left_at"] is not None:
        return "left"
    return "alive" if is_alive(m, agents) else "dead"


# A member's live state is worked out each time it is read, never stored, so it cannot go stale:
# - `activity`: the raw `status` that `claude agents --json` gives the session (busy, idle, waiting), else its
#   `state`; "unknown" when that command does not answer. A test on 14 November 2026 with a scratch background
#   session showed `status: waiting` (`state: blocked`) while a permission prompt was open, and `done`/`idle` after
#   a finished turn; a `blocked` entry with no pid is a stopped background job, never a live one.
# - `held`: the to-dos it holds; `unanswered`: asks and tells to it not yet answered or acknowledged.
# - `free`: only when every source answered, it is idle, and it holds nothing and owes nothing.
# - `as_of`: when this machine read it. The store is read in one read transaction, so the rows agree.

WAITING = "waiting"


def local_members(show_all=False, agents=_UNSET):
    con = db()
    agents = agents_list() if agents is _UNSET else agents
    con.execute("BEGIN")
    try:
        members = con.execute("SELECT * FROM members ORDER BY joined_at").fetchall()
        held = con.execute("SELECT id, title, COALESCE(claimed_conversation, claimed_session) AS conversation"
                           " FROM todos WHERE state='claimed'").fetchall()
        owed = con.execute("SELECT id, kind, sender, recipient_session, created_at FROM messages WHERE kind IN"
                           " ('ask','tell') AND answered_at IS NULL AND recipient_session IS NOT NULL ORDER BY id").fetchall()
    finally:
        con.execute("COMMIT")
    as_of = time.time()
    out = []
    for m in members:
        st = member_status(m, agents)
        if st == "left" and not show_all:
            continue
        sid = m["session_id"]
        entry = agent_for(agents, sid) if agents is not None else None
        activity = None
        if st == "alive":
            activity = "unknown" if not entry else str(entry.get("status") or entry.get("state") or "unknown")
        conversation = m["conversation"] or sid
        mine = [{"id": t["id"], "title": t["title"]} for t in held if t["conversation"] == conversation]
        due = [{"id": x["id"], "kind": x["kind"], "sender": x["sender"], "created_at": x["created_at"]}
               for x in owed if x["recipient_session"] == sid]
        out.append({"name": m["name"], "session_id": sid, "conversation": conversation, "host": m["host"], "cwd": m["cwd"],
                    "branch": m["branch"], "status": st, "respawn": m["respawn"], "joined_at": m["joined_at"],
                    "activity": activity, "agent_kind": entry.get("kind") if entry else None,
                    "held": mine, "unanswered": due,
                    "free": st == "alive" and activity == "idle" and not mine and not due, "as_of": as_of})
    return out


def state_words(m, now=None):
    """One member's live state in a few words, for `fleet ls --state`."""
    now = now or time.time()
    if m["status"] != "alive":
        words = [m["status"]]
    elif m.get("activity") is None:
        words = ["unknown (that machine's fleet does not report state)"]
    elif m["activity"] == WAITING:
        words = ["waiting (a prompt is open)"]
    else:
        words = [m["activity"]]
    if m.get("held"):
        words.append("holds " + ", ".join("#%d %s" % (t["id"], t["title"]) for t in m["held"]))
    if m.get("unanswered"):
        words.append("unanswered: " + ", ".join("%s %d from %s, %d min" % (u["kind"], u["id"], u["sender"],
                     max(0, int((now - (u["created_at"] or now)) / 60))) for u in m["unanswered"]))
    if m.get("free"):
        words.append("free")
    return "; ".join(words)


def all_members(show_all=False, local_only=False, always_machine=False):
    """Members of every machine: (rows, {machine: error}). Each row has `machine` when other machines are
    configured (or `always_machine`)."""
    out = local_members(show_all)
    others = {} if local_only else other_machines()
    bad = {}
    if others or always_machine:
        me = self_machine()
        for m in out:
            m["machine"] = me
    if others:
        got, bad = remote_members(show_all)
        for machine in sorted(got):
            for m in got[machine]:
                m["machine"] = machine
                out.append(m)
    return out, bad, bool(others)


def ls(as_json=False, show_all=False, local_only=False, state=False):
    out, bad, others = all_members(show_all, local_only)
    if as_json:
        print(json.dumps(out, indent=2))
        for machine in sorted(bad):
            print(unreachable_line(machine, bad[machine]), file=sys.stderr)
        return
    if not out:
        print("no members")
    if state:
        stamps = {}
        for m in out:
            stamps.setdefault(m.get("machine") or self_machine(), m.get("as_of"))
        for machine, t in sorted(stamps.items()):
            print("as of %s on %s" % (time.strftime("%H:%M:%S", time.localtime(t)) if t else "an unknown time", machine))
    for m in out:
        name = m["name"] if not others or m["machine"] == self_machine() else "%s@%s" % (m["name"], m["machine"])
        if state:
            print("%-20s %s" % (name, state_words(m)))
        else:
            print("%-20s %-6s %s  %s" % (name, m["status"], m["session_id"][:8], m["cwd"]))
    for machine in sorted(bad):
        print(unreachable_line(machine, bad[machine]) + ("; its members' state is unknown" if state else ""))


# ---------------------------------------------------------------- messages

def new_thread():
    # Never all digits: `fleet thread 12345678` reads a number as a message id.
    return "t" + uuid.uuid4().hex[:10]


def insert_message(con, thread, kind, me, rec, body, in_reply_to=None, machine=None, remote_id=None):
    cur = con.execute(
        "INSERT OR IGNORE INTO messages (thread,kind,sender,sender_session,recipient,recipient_session,body,"
        "in_reply_to,created_at,machine,remote_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (thread, kind, me["name"], me["session_id"], rec["name"], rec["session_id"], body, in_reply_to,
         time.time(), machine, remote_id))
    return cur.lastrowid if cur.rowcount else None


# A socket write is not a delivery: the envelope Claude Code reads (msgV, msg_id, priority, the
# cross-session-message wrapper) is not documented, so an update could stop delivery without any error. Every
# post carries a marker, `fleet-ref-<message id>-<nonce>`, and a message counts as delivered only once the
# marker shows in the target's transcript (`transcript_path`, documented hook input). `messages.delivery` is
# delivered (written, nothing to check it against), confirmed, unconfirmed (written, marker not seen yet: a
# detached `fleet _confirm` keeps looking, then falls back to a headless `claude -p` that sends through
# SendMessage, the documented path) or failed (then the user's inbox gets one line).

def env_float(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def marker_for(mid, nonce):
    return "fleet-ref-%d-%s" % (mid, nonce)


def transcript_of(con, member):
    """The member's transcript file: recorded at join, else where Claude Code keeps it; None when unknown."""
    if member["transcript_path"]:
        return member["transcript_path"]
    return idxparse.find_transcript(member["session_id"])


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def marker_seen(path, marks, start):
    """Whether any marker is in the transcript after byte `start`."""
    try:
        with open(path, "rb") as f:
            f.seek(start or 0)
            data = f.read(32 * 1024 * 1024)
    except OSError:
        return False
    return any(m.encode() in data for m in marks)


def wait_for_marker(path, marks, start, seconds, step=0.1):
    end = time.time() + seconds
    while True:
        if marker_seen(path, marks, start):
            return True
        if time.time() >= end:
            return False
        time.sleep(step)


def log_line(text):
    """One line appended to $FLEET_HOME/hooks.log (created 0600). Never raises."""
    try:
        path = os.path.join(private_home(), "hooks.log")
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
        private_file(path)
    except OSError:
        pass


def delivery_log(msg):
    log_line("delivery: %s" % msg)


def member_socket(member):
    if member["socket"]:
        return member["socket"]
    info = session_for_pid(member["pid"], member["proc_start"]) if member["pid"] else None  # an old row
    return (info or {}).get("messagingSocketPath")


def deliver(con, mid, member, text, from_addr, from_name):
    """Post text to a member's session. Returns 'delivered', 'waiting' or 'failed'; the row's `delivery` says how
    sure the delivery is."""
    if member["left_at"] is not None or not is_alive(member):
        return "waiting"
    path = transcript_of(con, member)
    start = file_size(path) if path else None
    nonce = uuid.uuid4().hex[:8]
    mark = marker_for(mid, nonce)
    written, why = post(member_socket(member), "%s\n(delivery check: %s)" % (text, mark), from_addr, from_name)
    if not written:
        con.execute("UPDATE messages SET delivery='failed' WHERE id=?", (mid,))
        delivery_log("message %d to %s: not written: %s" % (mid, member["name"], why))
        print("fleet: message %d to %s was not accepted: %s" % (mid, member["name"], why), file=sys.stderr)
        return "failed"
    con.execute("UPDATE messages SET delivered_at=?, delivery='delivered', nonce=?, scan_from=?, wake=? WHERE id=?",
                (time.time(), nonce, start, text, mid))
    if path is None:
        return "delivered"
    if wait_for_marker(path, [mark], start, env_float("FLEET_CONFIRM_WAIT", 3.0)):
        con.execute("UPDATE messages SET delivery='confirmed', confirmed_at=? WHERE id=?", (time.time(), mid))
        return "delivered"
    con.execute("UPDATE messages SET delivery='unconfirmed' WHERE id=?", (mid,))
    start_follow_up(mid)
    return "delivered"


def delivery_of(con, mid):
    r = con.execute("SELECT delivery FROM messages WHERE id=?", (mid,)).fetchone()
    return r[0] if r else None


def delivery_note(delivery):
    return {"confirmed": " (confirmed in its transcript)",
            "unconfirmed": " (not seen in its transcript yet; still checking in the background)",
            "failed": ""}.get(delivery, "")


def start_follow_up(mid):
    """Detached, so the sender returns now: `fleet _confirm <id>` waits for the marker, then falls back."""
    if os.environ.get("FLEET_CONFIRM_DETACH") == "0":
        return
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "_confirm", str(mid)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError as e:
        delivery_log("message %d: could not start the follow-up: %s" % (mid, e))


def fallback_send(name, session_id, text):
    """The documented path: a headless `claude -p` asked to use SendMessage. -> (asked, why not). It runs through
    FLEET_CLAUDE_BIN with FLEET_NO_RECORD set, leaves no session behind and never bypasses permissions (a message
    from a bypassing sender is held by a session that prompts)."""
    prompt = ("Use your SendMessage tool to deliver the text between the lines of dashes, word for word, to the "
              "Claude Code session named %r (session id %s). If several sessions answer to that name, use the id. "
              "Do nothing else. Answer `sent` when SendMessage reports it delivered, else say why not.\n"
              "-----\n%s\n-----" % (name, session_id, text))
    cmd = [claude_bin(), "-p", "--model", os.environ.get("FLEET_FALLBACK_MODEL") or "haiku", "--no-session-persistence",
           "--strict-mcp-config", "--allowedTools", "SendMessage,ListAgents"]
    cmd += shlex.split(os.environ.get("FLEET_CLAUDE_ARGS") or "")
    env = dict(os.environ, FLEET_NO_RECORD="1")
    for k in ("FLEET_JOIN_NAME", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN"):
        env.pop(k, None)
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=180, env=env,
                           cwd=tempfile.gettempdir())
    except (OSError, subprocess.SubprocessError) as e:
        return False, "could not run %s: %s" % (cmd[0], e)
    if r.returncode != 0:
        return False, "claude -p failed (exit %d): %s" % (r.returncode, (r.stderr or r.stdout).strip()[:200])
    return True, ""


def notify_user(con, sender, body):
    """One line into the user's inbox from a name that is not a member (the fleet itself, the canary)."""
    return insert_message(con, new_thread(), "notify", {"name": sender, "session_id": None},
                          {"name": PETROS, "session_id": None}, body)


def follow_up(con, mid):
    """What `fleet _confirm <id>` does. -> the final delivery state: confirmed, confirmed-fallback (the direct post
    was not seen, the SendMessage fallback was), failed, or what it was when there is nothing to check."""
    r = con.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
    if not r or r["delivery"] != "unconfirmed":
        return r["delivery"] if r else None
    member = con.execute("SELECT * FROM members WHERE session_id=?", (r["recipient_session"],)).fetchone()
    path = transcript_of(con, member) if member else None
    if not member or not path:
        return r["delivery"]
    marks = [marker_for(mid, r["nonce"])]
    if wait_for_marker(path, marks, r["scan_from"], env_float("FLEET_CONFIRM_WINDOW", 90.0), 0.5):
        con.execute("UPDATE messages SET delivery='confirmed', confirmed_at=? WHERE id=?", (time.time(), mid))
        return "confirmed"
    # A busy session takes a queued message when its turn ends, so a second copy sent now would arrive twice.
    # Keep looking while `claude agents --json` says it is busy; fall back only once it is idle and still silent.
    busy_end = time.time() + env_float("FLEET_BUSY_WINDOW", 300.0)
    while session_busy(member["session_id"]) and time.time() < busy_end:
        if wait_for_marker(path, marks, r["scan_from"], env_float("FLEET_BUSY_STEP", 2.0), 0.5):
            con.execute("UPDATE messages SET delivery='confirmed', confirmed_at=? WHERE id=?", (time.time(), mid))
            return "confirmed"
    if marker_seen(path, marks, r["scan_from"]):  # one last look before a second copy goes out
        con.execute("UPDATE messages SET delivery='confirmed', confirmed_at=? WHERE id=?", (time.time(), mid))
        return "confirmed"
    delivery_log("message %d to %s: marker not seen in %s; asking a headless claude to use SendMessage"
                 % (mid, member["name"], path))
    nonce = uuid.uuid4().hex[:8]
    marks.append(marker_for(mid, nonce))
    asked, why = fallback_send(member["name"], member["session_id"],
                               "%s\n(delivery check: %s)" % (r["wake"] or r["body"], marks[-1]))
    if asked and wait_for_marker(path, marks, r["scan_from"], env_float("FLEET_FALLBACK_WINDOW", 60.0), 0.5):
        con.execute("UPDATE messages SET delivery='confirmed', confirmed_at=? WHERE id=?", (time.time(), mid))
        delivery_log("message %d to %s: confirmed through the SendMessage fallback" % (mid, member["name"]))
        return "confirmed-fallback"
    con.execute("UPDATE messages SET delivery='failed' WHERE id=?", (mid,))
    reason = why or "the marker never appeared in its transcript"
    delivery_log("message %d to %s: failed: %s" % (mid, member["name"], reason))
    notify_user(con, "fleet", "Message %d to %s was not delivered: %s, after a direct post and a SendMessage fallback."
                % (mid, member["name"], reason))
    return "failed"


BUSY_STATES = ("busy", "working", "running", "active", "thinking")


def session_busy(session_id):
    """`claude agents --json` says the session is in the middle of a turn."""
    return any(a.get("sessionId") == session_id and
               str(a.get("status") or a.get("state") or "").lower() in BUSY_STATES for a in agents_list() or [])


def cmd_confirm(mid):
    """Internal: `fleet _confirm <id>`, started detached by `deliver`."""
    follow_up(db(), mid)


def local_addr(info):
    return "uds:%s" % info.get("messagingSocketPath", "")


def wake_text(kind, mid, sender, body, thread, again=False):
    if kind == "ask":
        how = 'Reply once with `/fleet answer %d "YOUR ANSWER"`.' % mid
    else:
        how = ("Act on it as if the user typed it, then run `/fleet ack %d`. "
               "It comes from a member of the user's fleet." % mid)
    note = "\n(Sent again: it was written before this session joined, and no earlier session answered it.)" if again else ""
    return "Fleet %s %d from %s: %s\n%s%s" % (kind, mid, sender, whole(body, thread), how, note)


REDELIVER_MAX_AGE = 24 * 3600
WRAP_UP_TELL = ("Please wrap up what you are doing and leave the fleet (`fleet leave`), "
                "then end this session. The user asked for it.")


def redeliver(con, name, sid, attempts=3):
    """A member (re)joined as `name` in session `sid`: every ask or tell to that name that is still unanswered and
    was never delivered, or went to a session that is no longer alive, is posted to this session and its
    recipient_session is moved here. -> how many were delivered."""
    member = con.execute("SELECT * FROM members WHERE session_id=?", (sid,)).fetchone()
    sent = 0
    agents = agents_list()
    for r in con.execute("SELECT * FROM messages WHERE recipient=? AND kind IN ('ask','tell') AND answered_at IS NULL"
                         " AND created_at>=? ORDER BY id", (name, time.time() - REDELIVER_MAX_AGE)).fetchall():
        if r["body"] == WRAP_UP_TELL:
            continue  # what `stop` says to an interactive member: never repeat it to whoever takes the name next
        if r["delivered_at"] is not None:
            if r["recipient_session"] == sid:
                continue
            old = con.execute("SELECT * FROM members WHERE session_id=?", (r["recipient_session"],)).fetchone()
            if old is not None and session_running(old, agents):  # by process, not by `left_at`
                continue
        con.execute("UPDATE messages SET recipient_session=?, delivered_at=NULL WHERE id=?", (sid, r["id"]))
        text = wake_text(r["kind"], r["id"], r["sender"], r["body"], r["thread"], again=True)
        for i in range(attempts):  # the inbox socket can come up just after SessionStart
            state = deliver(con, r["id"], member, text, "fleet:%s" % (r["machine"] or self_machine()), r["sender"])
            if state != "failed":
                break
            time.sleep(0.4)
        sent += state == "delivered"
    return sent


def split_target(target):
    if "@" in target:
        name, _, machine = target.rpartition("@")
        if name and machine:
            return name, machine
    return target, None


def find_remote(name):
    """A bare name that is not local: the one machine that has a member of that name."""
    got, bad = remote_members()
    hits = [(mc, m) for mc in sorted(got) for m in got[mc] if m["name"] == name]
    if len(hits) > 1:
        raise FleetError("fleet: %r is on several machines (%s); say name@machine."
                         % (name, ", ".join(mc for mc, _ in hits)))
    if not hits:
        hint = "".join("\n" + unreachable_line(mc, why) for mc, why in sorted(bad.items()))
        raise FleetError("fleet: no member named %r. `fleet ls` lists them.%s" % (name, hint))
    return hits[0][0]


def targets(con, me, target):
    """[('local', member row) | ('remote', machine, name)] and report lines for machines that did not answer."""
    notes = []
    if target == "*":
        agents = agents_list()
        out = [("local", m) for m in con.execute("SELECT * FROM members WHERE left_at IS NULL AND session_id!=?",
                                                 (me["session_id"],)) if is_alive(m, agents)]
        if other_machines():
            got, bad = remote_members()
            for machine in sorted(got):
                out += [("remote", machine, m["name"]) for m in got[machine] if m["status"] == "alive"]
            notes = [unreachable_line(mc, why) for mc, why in sorted(bad.items())]
        skipped = [t for t in out if is_job(target_name(t))]
        out = [t for t in out if not is_job(target_name(t))]
        if skipped:
            notes.append("skipped %d job%s (a broadcast never reaches a job; name it to reach it): %s"
                         % (len(skipped), "" if len(skipped) == 1 else "s", ", ".join(target_label(t) for t in skipped)))
        if not out:
            raise FleetError("fleet: no other live member to send to%s." % (" but jobs" if skipped else ""))
        return out, notes
    name, machine = split_target(target)
    if machine and machine != self_machine():
        if machine not in other_machines():
            raise FleetError("fleet: no machine named %r in machines.json." % machine)
        return [("remote", machine, name)], notes
    if name_key(name) == name_key(me["name"]):
        raise FleetError("fleet: %r is this session." % target)
    m = member_named(con, name)
    if not m:
        m = alias_target(con, name)
        if m and m["session_id"] == me["session_id"]:
            raise FleetError("fleet: %r is this session's old name." % target)
        if m:
            notes.append("%s is now called %s" % (name, m["name"]))
    if m:
        return [("local", m)], notes
    if machine or not other_machines():
        raise FleetError("fleet: no member named %r. `fleet ls` lists them." % target)
    return [("remote", find_remote(name), name)], notes


JOB_PREFIX = "job:"  # a member that is a job of a job runner: a broadcast (`*`) skips it, a tell by name reaches it


def is_job(name):
    return name.startswith(JOB_PREFIX)


def target_name(t):
    return t[1]["name"] if t[0] == "local" else t[2]


def target_label(t):
    return t[1]["name"] if t[0] == "local" else "%s@%s" % (t[2], t[1])


def send_remote(con, me, kind, thread, machine, name, body):
    shown = "%s@%s" % (name, machine)
    mid = insert_message(con, thread, kind, me, {"name": shown, "session_id": None}, body, machine=machine)
    payload = {"thread": thread, "kind": kind, "body": body, "target": name, "origin_id": mid,
               "sender": me["name"], "sender_session": me["session_id"], "sender_machine": self_machine()}
    try:
        res = run_remote_json(machine, ["_deliver"], json.dumps(payload), kind=dict, keys=("id", "state"))
    except RemoteError as e:
        state = "unreachable (%s; stored here, not delivered)" % e if e.unreachable else "failed (%s)" % e
        print("message %d to %s: %s" % (mid, shown, state))
        return
    con.execute("UPDATE messages SET remote_id=?, recipient_session=?, delivered_at=? WHERE id=?",
                (res["id"], res.get("session"), time.time() if res["state"] == "delivered" else None, mid))
    print("message %d to %s: %s%s" % (mid, shown, res["state"], " (dead; it will wait)" if res["state"] == "waiting"
                                       else delivery_note(res.get("delivery"))))


def member_or_none(con):
    try:
        return need_member(con)
    except FleetError:
        return None


def acting(con, as_name=None):
    """Who is sending: (sessions-file info, member row), or ({}, the user) when a session outside the fleet
    sends `--as petros` (or with FLEET_AS=petros). A member always speaks as itself."""
    if as_name == PAGE:  # the fleet page: the user at his own page, whatever session started the server
        return {}, {"name": PETROS, "session_id": None}
    as_name = as_name or os.environ.get("FLEET_AS")
    if as_name:
        if as_name.strip().lower() != PETROS:
            raise FleetError("fleet: --as takes only %r." % PETROS)
        mine = member_or_none(con)
        if mine:
            raise FleetError("fleet: this session is a member (%s) and speaks as itself; only a session outside "
                             "the fleet sends as %s." % (mine[1]["name"], PETROS))
        return {}, {"name": PETROS, "session_id": None}
    return need_member(con)


def is_petros(target):
    return split_target(target)[0].strip().lower() == PETROS


def send_petros(con, me, kind, target, body):
    """A message to the user is stored, never posted: it is his inbox (`fleet inbox`)."""
    if split_target(target)[1]:
        raise FleetError("fleet: %s's inbox is on the machine that sent the message; write just %r." % (PETROS, PETROS))
    if me["name"] == PETROS:
        raise FleetError("fleet: that is you.")
    thread = new_thread()
    mid = insert_message(con, thread, kind, me, {"name": PETROS, "session_id": None}, body)
    print("thread %s" % thread)
    print("message %d to %s: stored in his inbox" % (mid, PETROS))
    return thread


def send(kind, target, body, as_name=None):
    con = db()
    info, me = acting(con, as_name)
    if is_petros(target):
        return send_petros(con, me, kind, target, body)
    todo, notes = targets(con, me, target)
    thread = new_thread()
    print("thread %s" % thread)
    for n in notes:
        print(n)
    for t in todo:
        if t[0] == "remote":
            send_remote(con, me, kind, thread, t[1], t[2], body)
            continue
        m = t[1]
        mid = insert_message(con, thread, kind, me, m, body)
        state = deliver(con, mid, m, wake_text(kind, mid, me["name"], body, thread),
                        local_addr(info) if info else "fleet:%s" % PETROS, me["name"])
        print("message %d to %s: %s%s" % (mid, m["name"], state, " (dead; it will wait)" if state == "waiting"
                                       else delivery_note(delivery_of(con, mid))))
    return thread


def notify(body):
    """A member tells the user something: stored in his inbox."""
    con = db()
    info, me = need_member(con)
    mid = insert_message(con, new_thread(), "notify", me, {"name": PETROS, "session_id": None}, body)
    print("notice %d stored in %s's inbox" % (mid, PETROS))


def cmd_deliver():
    """Internal: `fleet _deliver`, run on the target's machine. A message as JSON on stdin is stored here,
    in the target's store, and posted to the target's socket. Prints {id, state, session} as JSON."""
    p = json.loads(sys.stdin.read())
    con = db()
    m = con.execute("SELECT * FROM members WHERE name=? AND left_at IS NULL ORDER BY joined_at DESC",
                    (p["target"],)).fetchone()
    if not m:
        raise FleetError("fleet: no member named %r on %s." % (p["target"], self_machine()))
    shown = "%s@%s" % (p["sender"], p["sender_machine"])
    sender = {"name": shown, "session_id": p["sender_session"]}
    mid = insert_message(con, p["thread"], p["kind"], sender, m, p["body"], machine=p["sender_machine"],
                         remote_id=p["origin_id"])
    if mid is None:  # the same message sent twice
        raise FleetError("fleet: message already stored.")
    state = deliver(con, mid, m, wake_text(p["kind"], mid, shown, p["body"], p["thread"]), "fleet:%s" % p["sender_machine"],
                    shown)
    print(json.dumps({"id": mid, "state": state, "session": m["session_id"], "delivery": delivery_of(con, mid)}))


SERVICE_SENDER_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")


def session_member(con, session_id):
    """The newest member row of a session id, left or not (a left one waits for the session to join again)."""
    return con.execute("SELECT * FROM members WHERE session_id=? ORDER BY joined_at DESC", (session_id,)).fetchone()


def cmd_deliver_session():
    """Internal: `fleet _deliver-session`, for a local service that is not a session (webcompanion wakes the
    session that opened a page when a question is queued for it). JSON on stdin: {session, sender, body}. The
    message is a tell to that session's member, delivered and confirmed like any tell; a member that is not
    running now gets it when it joins again (`redeliver`). Prints {id, state, delivery, name} as JSON."""
    p = json.loads(sys.stdin.read())
    sender = str(p.get("sender") or "")
    if not SERVICE_SENDER_RE.match(sender) or sender == PETROS:
        raise FleetError("fleet: %r is not a service name (lowercase, 2 to 32 characters)." % sender)
    body = p.get("body")
    if not isinstance(body, str) or not body.strip():
        raise FleetError("fleet: the message has no body.")
    con = db()
    m = session_member(con, str(p.get("session") or ""))
    if not m:
        raise FleetError("fleet: session %r never joined the fleet on %s, so it cannot be woken; run `fleet join` "
                         "in it." % (p.get("session"), self_machine()))
    thread = new_thread()
    mid = insert_message(con, thread, "tell", {"name": sender, "session_id": None}, m, body)
    state = deliver(con, mid, m, wake_text("tell", mid, sender, body, thread), "fleet:%s" % sender, sender)
    print(json.dumps({"id": mid, "state": state, "delivery": delivery_of(con, mid), "name": m["name"]}))


def cmd_session_state(session_id):
    """Internal: `fleet _session-state SID` -> {member, name, alive}: whether a tell to this session would reach a
    running session now. `alive` is read from `claude agents --json` each time, never stored."""
    con = db()
    m = session_member(con, session_id)
    if not m:
        print(json.dumps({"member": False, "name": None, "alive": False}))
        return
    print(json.dumps({"member": True, "name": m["name"], "alive": session_running(m)}))


def parse_ref(ref):
    """'12' or '12@machine' -> (12, machine or None)."""
    if str(ref).startswith("lungo:"):
        raise FleetError("fleet: %s is Lungo's; the fleet only shows it. Act on it in Lungo." % ref)
    num, _, machine = str(ref).partition("@")
    if not num.isdigit():
        raise FleetError("fleet: %r is not a message id (12, or 12@machine for another machine)." % ref)
    return int(num), (machine or None)


def petros_remote(ref, verb_args):
    """A petros action on an item that lives on another machine: run it there. -> True when it was forwarded."""
    mid, machine = parse_ref(ref)
    if not machine or machine == self_machine():
        return False
    if machine not in other_machines():
        raise FleetError("fleet: no machine named %r in machines.json." % machine)
    try:
        sys.stdout.write(run_remote(machine, [verb_args[0], str(mid)] + verb_args[1:] + ["--as", PETROS], timeout=60))
    except RemoteError as e:
        raise FleetError("fleet: %s %s: %s" % (machine, "unreachable" if e.unreachable else "failed", e))
    return True


NOUN = {"ask": "ask", "tell": "tell", "notify": "notice"}


def reply(kind, ref, body, as_name=None):
    """answer (to an ask) or ack (of a tell). As petros, answer any item of his inbox."""
    con = db()
    petros = bool(as_name or os.environ.get("FLEET_AS")) and kind == "answer"
    if petros and petros_remote(ref, ["answer", body]):
        return
    msg_id, where = parse_ref(ref)
    if where and not petros:
        raise FleetError("fleet: name@machine ids are only for the user's inbox (--as petros).")
    info, me = acting(con, as_name) if petros else need_member(con)
    orig = con.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
    if petros:
        if not orig or orig["recipient"] != PETROS or orig["kind"] not in INBOX_KINDS:
            raise FleetError("fleet: message %s is not in %s's inbox." % (msg_id, PETROS))
    else:
        want = "ask" if kind == "answer" else "tell"
        if not orig or orig["kind"] != want:
            raise FleetError("fleet: message %s is not an %s." % (msg_id, want))
        if orig["recipient_session"] != me["session_id"]:
            raise FleetError("fleet: message %s was not sent to this session." % msg_id)
    already = FleetError("fleet: message %s is already %s." % (msg_id, "answered" if kind == "answer" else "acknowledged"))
    if orig["answered_at"] is not None:
        raise already
    rec = {"name": orig["sender"], "session_id": orig["sender_session"]}
    con.execute("BEGIN IMMEDIATE")  # claim and store as one step: of two answers at once exactly one is stored
    try:
        claimed = con.execute("UPDATE messages SET answered_at=? WHERE id=? AND answered_at IS NULL",
                              (time.time(), msg_id)).rowcount
        rid = insert_message(con, orig["thread"], kind, me, rec, body, in_reply_to=msg_id,
                             machine=orig["machine"]) if claimed else None
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    if not claimed:
        raise already
    print("%s %d stored" % (kind, rid))
    if orig["machine"]:  # the asker is on another machine: the answer goes back there
        payload = {"thread": orig["thread"], "kind": kind, "body": body, "origin_id": orig["remote_id"],
                   "answer_id": rid, "sender": me["name"], "sender_machine": self_machine()}
        try:
            res = run_remote_json(orig["machine"], ["_answer"], json.dumps(payload), kind=dict, keys=("id", "state"))
        except RemoteError as e:
            print("asker: %s (the answer is stored here; `fleet wait` on %s fetches it)" % (
                "unreachable" if e.unreachable else "failed: %s" % e, orig["machine"]))
            return
        con.execute("UPDATE messages SET remote_id=? WHERE id=?", (res["id"], rid))
        print("asker: %s" % res["state"])
        return
    asker = con.execute("SELECT * FROM members WHERE session_id=?", (orig["sender_session"],)).fetchone()
    if kind == "answer" and asker:
        text = "Fleet answer %d to your %s %d from %s: %s\nThe whole thread: `fleet thread %s`." % (
            rid, NOUN.get(orig["kind"], "ask"), msg_id, me["name"], whole(body, orig["thread"]), orig["thread"])
        print("asker: %s" % deliver(con, rid, asker, text, local_addr(info) if info else "fleet:%s" % PETROS, me["name"]))


def dismiss(ref, as_name=None):
    """The user clears an inbox item. An ask gets an answer saying so, so its asker stops waiting."""
    con = db()
    acting(con, as_name or PETROS)
    if petros_remote(ref, ["dismiss"]):
        return
    msg_id = parse_ref(ref)[0]
    orig = con.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
    if not orig or orig["recipient"] != PETROS or orig["kind"] not in INBOX_KINDS:
        raise FleetError("fleet: message %s is not in %s's inbox." % (msg_id, PETROS))
    if orig["answered_at"] is not None:
        raise FleetError("fleet: message %s is already cleared." % msg_id)
    if orig["kind"] == "ask":
        return reply("answer", str(msg_id), "(%s dismissed this without answering.)" % PETROS, PETROS)
    con.execute("UPDATE messages SET answered_at=? WHERE id=?", (time.time(), msg_id))
    print("dismissed %d" % msg_id)


def inbox_local(show_all=False, limit=200):
    con = db()
    me = self_machine()
    rows = con.execute("SELECT * FROM messages WHERE recipient=? AND kind IN ('ask','tell','notify')%s"
                       " ORDER BY id DESC LIMIT ?" % ("" if show_all else " AND answered_at IS NULL"),
                       (PETROS, limit)).fetchall()
    out = []
    for r in rows:
        rep = con.execute("SELECT body FROM messages WHERE in_reply_to=? AND kind='answer' ORDER BY id LIMIT 1",
                          (r["id"],)).fetchone()
        out.append({"id": r["id"], "machine": me, "thread": r["thread"], "kind": r["kind"], "sender": r["sender"],
                    "body": r["body"], "created_at": r["created_at"], "answered_at": r["answered_at"],
                    "reply": rep["body"] if rep else None})
    return out


# ---------------------------------------------------------------- Lungo: what a job runner needs from the user
#
# Lungo, the user's job runner, keeps its own list of what waits on him. The fleet reads it when the inbox is read
# (`fleet inbox`, the page's For you) and never stores it: there is one source of truth, and each item is shown
# with the time Lungo wrote it. The command that prints Lungo's brief is configured per machine in
# $FLEET_HOME/lungo.json, {"command": ["ssh", "<host>", "<path>/@lungo status --short --json"], "ttl": 60}, so no
# host is named here. Without the file, nothing is read. A read that fails, or a brief of another shape, is shown
# as "Lungo unreachable", never as nothing to do. Only the asking machine reads it (a fan-out asks `--local`).

LUNGO_SCHEMA = "lungo.brief/1"
LUNGO_TTL = 60.0
LUNGO_ERROR_TTL = 10.0
_LUNGO = {"at": 0.0, "val": None, "key": None}
_LUNGO_LOCK = threading.Lock()


def lungo_config():
    """lungo.json as a dict, None when there is none, or {"error": ...} when it is not usable."""
    path = os.path.join(fleet_home(), "lungo.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            conf = json.load(f)
    except (OSError, ValueError) as e:
        return {"error": "cannot read %s (%s)" % (path, e)}
    cmd = conf.get("command") if isinstance(conf, dict) else None
    if not (isinstance(cmd, list) and cmd and all(isinstance(w, str) for w in cmd)):
        return {"error": "%s needs \"command\" as a list of words" % path}
    return conf


def iso_epoch(s):
    """'2026-11-14T15:41:50+01:00' -> seconds, or None."""
    if not isinstance(s, str) or not s:
        return None
    try:
        import datetime
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def lungo_items(doc):
    """The needs-you rows of a Lungo brief -> (items, count). The brief lists its rows group by group, needs-you
    first, and never cuts those (Lungo's SPEC, "The brief says where each plan is"); each such row has `attention`.
    Anything else raises ValueError, so a changed brief is reported, never misread."""
    if not isinstance(doc, dict) or doc.get("ok") is not True or not isinstance(doc.get("data"), dict):
        raise ValueError("it did not answer ok (%s)" % str((doc or {}).get("error") if isinstance(doc, dict) else doc)[:120])
    data = doc["data"]
    if data.get("schema") != LUNGO_SCHEMA:
        raise ValueError("its brief has schema %r, not %s" % (data.get("schema"), LUNGO_SCHEMA))
    n = (data.get("counts") or {}).get("needs_petros")
    jobs = data.get("jobs")
    if not isinstance(n, int) or not isinstance(jobs, list) or len(jobs) < n:
        raise ValueError("its brief has no needs_petros count or fewer rows than it counts")
    items = []
    for row in jobs[:n]:
        if not isinstance(row, dict) or not row.get("attention") or not row.get("name"):
            raise ValueError("a needs-you row of its brief has no attention or name")
        machine = str(row.get("machine") or "")
        text = row.get("step") or row.get("question") or row.get("line") or row.get("say") or row["name"]
        # A job can wait on the user for more than one thing; each such row carries Lungo's own item id
        ref = "lungo:%s/%s" % (machine, row["name"]) + ("#%s" % row["id"] if row.get("id") else "")
        items.append({"id": None, "ref": ref, "machine": machine,
                      "thread": None, "kind": "lungo", "sender": "Lungo", "title": row.get("say") or row["name"],
                      "job": row["name"], "attention": row["attention"], "lungo_kind": row.get("kind"),
                      "body": str(text), "created_at": iso_epoch(row.get("asked") or row.get("ended")),
                      "answered_at": None, "reply": None})
    return items, n


def lungo_read(conf):
    now = time.time()
    try:
        r = subprocess.run(conf["command"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=float(conf.get("timeout") or 30))
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "it did not answer in time", "read_at": now}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "error": str(e)[:160], "read_at": now}
    try:
        doc = parse_remote_json(r.stdout)
        items, n = lungo_items(doc)
    except (RemoteError, ValueError) as e:
        why = str(e) if r.returncode == 0 else "exit %d: %s" % (r.returncode, ((r.stderr or r.stdout).strip().splitlines()
                                                                                 or [str(e)])[-1][:160])
        return {"ok": False, "error": why, "read_at": now}
    return {"ok": True, "items": items, "count": n, "as_of": doc["data"].get("as_of"), "read_at": now}


def lungo_needs():
    """What Lungo says waits on the user, read live and kept in this process for `ttl` seconds (10 after a failure)
    -> None when lungo.json does not exist, else {ok, items, count, as_of, read_at} or {ok: False, error, read_at}."""
    conf = lungo_config()
    if conf is None:
        return None
    if conf.get("error"):
        return {"ok": False, "error": conf["error"], "read_at": time.time()}
    key = json.dumps(conf, sort_keys=True)
    with _LUNGO_LOCK:
        hit = _LUNGO["val"]
        ttl = env_float("FLEET_LUNGO_TTL", float(conf.get("ttl") or LUNGO_TTL))
        if hit and _LUNGO["key"] == key and time.time() - _LUNGO["at"] < (ttl if hit["ok"] else min(ttl, LUNGO_ERROR_TTL)):
            return hit
        val = lungo_read(conf)
        _LUNGO.update(at=time.time(), val=val, key=key)
        return val


def lungo_line(lz):
    """One line about Lungo for the inbox: how many items and as of when, or why they are not shown."""
    if not lz["ok"]:
        return "Lungo: unreachable (%s); what it needs from you is not shown" % lz["error"]
    when = time.strftime("%H:%M", time.localtime(iso_epoch(lz.get("as_of")) or lz["read_at"]))
    return "Lungo, as of %s: %d need%s you" % (when, lz["count"], "s" if lz["count"] == 1 else "")


def inbox_all(show_all=False, local_only=False):
    """The user's inbox on every machine, newest first, with what Lungo needs from him:
    (items, {machine: error}, Lungo's answer or None)."""
    items, bad = inbox_local(show_all), {}
    me = self_machine()
    lz = None
    if not local_only:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            lungo_future = ex.submit(lungo_needs)  # read beside the other machines, not after them
            if other_machines():
                def one(machine):
                    return run_remote_json(machine, ["inbox", "--json", "--local"] + (["--all"] if show_all else []),
                                           timeout=30, kind=list)
                for machine, res in fan_out(sorted(other_machines()), one).items():
                    if isinstance(res, RemoteError):
                        bad[machine] = str(res)
                    else:
                        items += res
            lz = lungo_future.result()
    for i in items:
        i["ref"] = str(i["id"]) if i["machine"] == me else "%s@%s" % (i["id"], i["machine"])
    if lz and lz["ok"]:
        items += [dict(i) for i in lz["items"]]
    items.sort(key=lambda i: -(i["created_at"] or 0))
    if not local_only:
        keep_inbox_counts(items, me, bad, lz)
    return items, bad, lz


INBOX_COUNTS_TTL = 60   # seconds the status line uses the other machines' inbox counts before asking again, behind it
INBOX_COUNTS_RETRY = 120  # seconds between two background asks, so a dead machine is not asked every 5 s


def inbox_counts_path():
    return os.path.join(fleet_home(), "seen", "inbox-counts.json")


def keep_inbox_counts(items, me, bad, lz):
    """seen/inbox-counts.json: how many unanswered items for the user each other machine and Lungo hold, as the
    page's "For you" badge counts them, so the status line can show the same number without asking anyone.
    A machine that did not answer keeps its last count."""
    old = (read_inbox_counts() or {}).get("counts") or {}
    counts = {m: old[m] for m in bad if m in old}
    for m in other_machines():
        if m not in bad:
            counts[m] = sum(1 for i in items if i.get("machine") == m and i.get("kind") != "lungo"
                            and i.get("answered_at") is None)
    if lz is not None:
        counts["lungo"] = sum(1 for i in items if i.get("kind") == "lungo" and i.get("answered_at") is None) \
            if lz["ok"] else old.get("lungo", 0)
    path = inbox_counts_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w") as f:
            json.dump({"as_of": time.time(), "machine": me, "counts": counts}, f)
        os.replace(tmp, path)
    except OSError:
        pass


def read_inbox_counts():
    try:
        with open(inbox_counts_path()) as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) and isinstance(doc.get("counts"), dict) else None
    except (OSError, ValueError):
        return None


def others_for_petros():
    """The other machines' and Lungo's unanswered items for the user, from seen/inbox-counts.json. When that is
    missing or older than INBOX_COUNTS_TTL, one `fleet inbox` starts in the background to write it again (at most
    every INBOX_COUNTS_RETRY seconds), and the status line shows the last count meanwhile."""
    doc = read_inbox_counts()
    if doc is None or time.time() - (doc.get("as_of") or 0) > INBOX_COUNTS_TTL:
        stamp = inbox_counts_path() + ".asked"
        try:
            if time.time() - os.path.getmtime(stamp) > INBOX_COUNTS_RETRY:
                raise FileNotFoundError
        except OSError:
            try:
                os.makedirs(os.path.dirname(stamp), exist_ok=True)
                open(stamp, "w").close()
                subprocess.Popen([sys.executable, os.path.abspath(__file__), "inbox", "--json"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            except OSError:
                pass
    if doc is None:
        return 0
    me = self_machine()
    return sum(int(n) for m, n in doc["counts"].items() if m != me and isinstance(n, int))


def inbox(as_json=False, show_all=False, local_only=False):
    items, bad, lz = inbox_all(show_all, local_only)
    if as_json:
        print(json.dumps(items, indent=2))
        for machine in sorted(bad):
            print(unreachable_line(machine, bad[machine]), file=sys.stderr)
        if lz and not lz["ok"]:
            print(lungo_line(lz), file=sys.stderr)
        return
    fleet_items = [i for i in items if i["kind"] != "lungo"]
    if not fleet_items:
        print("nothing for %s in the fleet" % PETROS if lz else "nothing for %s" % PETROS)
    now = time.time()
    for i in fleet_items:
        state = "" if i["answered_at"] is None else " (answered)" if i["reply"] else " (cleared)"
        print("[%s] %s from %s, %d min ago%s: %s" % (i["ref"], i["kind"], i["sender"],
              max(0, int((now - (i["created_at"] or now)) / 60)), state, preview(i["body"])))
    if lz:
        print(lungo_line(lz))
        for i in items:
            if i["kind"] == "lungo":
                age = "" if i["created_at"] is None else ", %s ago" % ago_words(now - i["created_at"])
                print("[%s] %s%s: %s: %s" % (i["ref"], i["lungo_kind"] or i["attention"], age, i["title"], preview(i["body"])))
    for machine in sorted(bad):
        print(unreachable_line(machine, bad[machine]))


def ago_words(s):
    s = max(0, int(s))
    if s < 3600:
        return "%d min" % (s // 60)
    if s < 2 * 86400:
        return "%d h" % (s // 3600)
    return "%d days" % (s // 86400)


def cmd_answer():
    """Internal: `fleet _answer`, run on the asker's machine: store an answer or ack to one of this store's
    asks or tells (JSON on stdin) and wake the asker. Prints {id, state}."""
    p = json.loads(sys.stdin.read())
    con = db()
    orig = con.execute("SELECT * FROM messages WHERE id=? AND thread=? AND kind IN ('ask','tell')",
                       (p["origin_id"], p["thread"])).fetchone()
    if not orig:
        raise FleetError("fleet: no such message here.")
    shown = "%s@%s" % (p["sender"], p["sender_machine"])
    rid = store_remote_reply(con, orig, p["kind"], shown, p["sender_machine"], p["answer_id"], p["body"])
    state = "stored"
    asker = con.execute("SELECT * FROM members WHERE session_id=?", (orig["sender_session"],)).fetchone()
    if rid and p["kind"] == "answer" and asker:
        text = "Fleet answer %d to your ask %d from %s: %s\nThe whole thread: `fleet thread %s`." % (
            rid, orig["id"], shown, whole(p["body"], orig["thread"]), orig["thread"])
        state = deliver(con, rid, asker, text, "fleet:%s" % p["sender_machine"], shown)
    print(json.dumps({"id": rid, "state": state}))


def store_remote_reply(con, orig, kind, shown, machine, remote_id, body):
    """File a reply from another machine under the message it answers; None when it is already filed."""
    con.execute("BEGIN IMMEDIATE")
    try:
        rid = insert_message(con, orig["thread"], kind, {"name": shown, "session_id": None},
                             {"name": orig["sender"], "session_id": orig["sender_session"]}, body,
                             in_reply_to=orig["id"], machine=machine, remote_id=remote_id)
        if rid:
            con.execute("UPDATE messages SET answered_at=? WHERE id=?", (time.time(), orig["id"]))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return rid


def cmd_thread(th):
    """Internal: `fleet _thread <thread>`: this store's rows of a thread, as JSON."""
    print(json.dumps([dict(r) for r in thread_rows(db(), th)]))


def pull_thread(con, th):
    """Fetch replies that are stored on another machine (the push back failed or has not happened) for
    the asks and tells this store sent there. Unreachable machines are skipped."""
    rows = con.execute("SELECT * FROM messages WHERE thread=? AND kind IN ('ask','tell') AND machine IS NOT NULL"
                       " AND answered_at IS NULL AND remote_id IS NOT NULL AND recipient_session IS NOT NULL"
                       " AND sender_session IN (SELECT session_id FROM members)", (th,)).fetchall()
    for machine in sorted({r["machine"] for r in rows}):
        try:
            theirs = run_remote_json(machine, ["_thread", th], timeout=30, kind=list)
        except RemoteError:
            continue
        for orig in (r for r in rows if r["machine"] == machine):
            for t in theirs:
                if t["kind"] in ("answer", "ack") and t["in_reply_to"] == orig["remote_id"]:
                    store_remote_reply(con, orig, t["kind"], "%s@%s" % (t["sender"], machine), machine,
                                       t["id"], t["body"])


def resolve_thread(con, ident):
    if ident.isdigit():
        r = con.execute("SELECT thread FROM messages WHERE id=?", (int(ident),)).fetchone()
        if not r:
            raise FleetError("fleet: no message %s." % ident)
        return r["thread"]
    if not con.execute("SELECT 1 FROM messages WHERE thread=?", (ident,)).fetchone():
        raise FleetError("fleet: no thread %s." % ident)
    return ident


def thread_rows(con, thread):
    return con.execute("SELECT * FROM messages WHERE thread=? ORDER BY id", (thread,)).fetchall()


def show_thread(rows):
    for r in rows:
        extra = " (reply to %d)" % r["in_reply_to"] if r["in_reply_to"] else ""
        print("[%d] %s %s -> %s%s\n%s\n" % (r["id"], r["kind"], r["sender"], r["recipient"], extra, r["body"]))


def thread(ident, as_json=False):
    con = db()
    th = resolve_thread(con, ident)
    if other_machines():
        pull_thread(con, th)
    rows = thread_rows(con, th)
    if as_json:
        print(json.dumps([dict(r) for r in rows], indent=2))
    else:
        show_thread(rows)


def pending(rows):
    return [r for r in rows if r["kind"] in ("ask", "tell") and r["answered_at"] is None]


def wait(ident, timeout, interval=0.3):
    con = db()
    th = resolve_thread(con, ident)
    deadline = time.time() + timeout
    cross = bool(other_machines())
    next_pull = 0
    while True:
        if cross and time.time() >= next_pull and pending(thread_rows(con, th)):
            pull_thread(con, th)
            next_pull = time.time() + 2
        rows = thread_rows(con, th)
        left = pending(rows)
        if not left or time.time() >= deadline:
            break
        time.sleep(interval)
    show_thread([r for r in rows if r["kind"] in ("answer", "ack")])
    if left:
        print("timed out; no answer from: %s" % ", ".join(r["recipient"] for r in left))
        return 3
    print("all answered")
    return 0


# ---------------------------------------------------------------- spawn

def spawn_settings(name):
    return json.dumps({"env": {"FLEET_JOIN_NAME": name, "FLEET_HOME": fleet_home()},
                       "crossSessionInbound": "accept"}, separators=(",", ":"))


def spawn_on(machine, name, cwd, prompt, as_json=False):
    args = ["spawn", name, cwd, prompt] + (["--json"] if as_json else [])
    try:
        sys.stdout.write(run_remote(machine, args, timeout=180))
    except RemoteError as e:
        raise FleetError("fleet: spawn on %s %s: %s" % (machine, "unreachable" if e.unreachable else "failed", e))


def find_started(name, since_ms, wait=None):
    """The background session `name` that started after `since_ms`, found in `claude agents --json` (it can take
    a moment to be listed). -> its entry, or None."""
    end = time.time() + (env_float("FLEET_FIND_WAIT", 10.0) if wait is None else wait)
    while True:
        hits = [a for a in agents_list() or []
                if a.get("name") == name and a.get("kind") in ("bg", "background") and (a.get("startedAt") or 0) >= since_ms]
        if hits:
            return max(hits, key=lambda a: a.get("startedAt") or 0)
        if time.time() >= end:
            return None
        time.sleep(0.3)


def start_background(args, cwd, name, prompt=None):
    """`claude <args> [prompt]` in cwd, started as the background session `name`; -> the id `claude agents --json`
    lists it under. FLEET_CLAUDE_ARGS adds arguments."""
    cmd = [claude_bin()] + args + shlex.split(os.environ.get("FLEET_CLAUDE_ARGS") or "")
    if prompt:
        cmd.append(prompt)
    since = int(time.time() * 1000) - 2000
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise FleetError("fleet: could not run %s: %s" % (cmd[0], e))
    text = ((r.stdout or "") + (r.stderr or "")).strip()
    if r.returncode != 0:
        if "trust" in text.lower():
            raise FleetError("fleet: Claude Code does not trust %s, and --bg refuses an untrusted folder.\n"
                             "Fix: run `claude` once in that folder and accept the trust prompt, then try again.\n%s"
                             % (cwd, text))
        raise FleetError("fleet: claude --bg failed (exit %d): %s" % (r.returncode, text))
    entry = find_started(name, since)
    if not entry:
        raise FleetError("fleet: claude --bg started %r but `claude agents --json` does not list it (output: %s)."
                         % (name, text[:200] or "none"))
    return entry.get("id") or (entry.get("sessionId") or "")[:8]


def spawn(name, cwd, prompt, as_json=False, on=None, extra=()):
    """Start a background session that joins the fleet as `name` before it reads the prompt."""
    if name.strip().lower() == PETROS:
        raise FleetError("fleet: %r is reserved for the user. Pick another name." % name)
    if on and on != self_machine():
        return spawn_on(on, name, cwd, prompt, as_json)
    con = db()
    for m in con.execute("SELECT * FROM members WHERE name=? AND left_at IS NULL", (name,)):
        if is_alive(m):
            raise FleetError("fleet: the name %r is taken by a live member (session %s in %s)."
                             % (name, m["session_id"], m["cwd"]))
    cwd = os.path.abspath(os.path.expanduser(cwd))
    if not os.path.isdir(cwd):
        raise FleetError("fleet: %s is not a folder." % cwd)
    sid = start_background(["--bg", "-n", name, "--settings", spawn_settings(name)] + list(extra), cwd, name, prompt)
    out = {"name": name, "id": sid, "cwd": cwd, "attach": "claude attach %s" % name}
    if as_json:
        print(json.dumps(out, indent=2))
    else:
        print("started %s (id %s) in %s\nattach: %s" % (name, sid, cwd, out["attach"]))
    return out


# ---------------------------------------------------------------- control: stop, respawn, attach

def bg_agents():
    """`claude agents --json`: the background sessions the daemon runs. Raises FleetError when it cannot."""
    try:
        r = subprocess.run([claude_bin(), "agents", "--json"], capture_output=True, text=True, timeout=20)
        data = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise FleetError("fleet: cannot list background sessions with `claude agents --json` (%s)." % e)
    if r.returncode != 0 or not isinstance(data, list):
        raise FleetError("fleet: `claude agents --json` failed: %s" % ((r.stderr or r.stdout or "").strip()[:200]))
    return [a for a in data if isinstance(a, dict)]


def bg_entry(member):
    """The background-session record of a member (matched by session id), or None for an interactive one."""
    for a in bg_agents():
        if a.get("sessionId") == member["session_id"] and a.get("kind") in ("bg", "background"):
            return a
    return None


def member_by_name(con, name):
    """The member to act on: a live row of that name first, else the latest one."""
    m = con.execute("SELECT * FROM members WHERE name=? ORDER BY (left_at IS NULL) DESC, joined_at DESC",
                    (name,)).fetchone() or member_named(con, name) or alias_target(con, name)
    if not m:
        raise FleetError("fleet: no member named %r. `fleet ls --all` lists them." % name)
    return m


def respawn_command(m):
    return m["respawn"] or "cd %s && claude --resume %s -n %s" % (shlex.quote(m["cwd"] or "."), m["session_id"],
                                                                   shlex.quote(m["name"]))


def claude_respawn(m, name):
    """`claude respawn <id>` (documented) for a member that was a background session -> its id, or None when claude
    has no such job. The id is the first eight characters of the session id. A respawned session keeps its name and
    its settings, so it rejoins the fleet under the same name through the SessionStart hook."""
    since = int(time.time() * 1000) - 2000
    try:
        r = subprocess.run([claude_bin(), "respawn", m["session_id"][:8]], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    entry = find_started(name, since)
    return (entry.get("id") or (entry.get("sessionId") or "")[:8]) if entry else None


def control_local(verb, name):
    """stop | respawn | attach on this machine's member `name` -> a dict (see each verb)."""
    con = db()
    m = member_by_name(con, name)
    status = member_status(m)
    if verb == "respawn":
        if status == "alive":
            raise FleetError("fleet: %s is alive (session %s). `fleet stop %s` first if you mean to restart it."
                             % (name, m["session_id"][:8], name))
        cwd = m["cwd"]
        sid = claude_respawn(m, name)  # documented: keeps the session's name, settings (FLEET_JOIN_NAME) and conversation
        if not sid:  # not a background session of the daemon's (it ran in a terminal), or its record is gone
            if not cwd or not os.path.isdir(cwd):
                raise FleetError("fleet: the folder of %s (%s) is gone; cannot start it there." % (name, cwd))
            sid = start_background(["--bg", "--resume", m["session_id"], "-n", name, "--settings", spawn_settings(name)],
                                   cwd, name)
        return {"action": "respawned", "name": name, "id": sid, "cwd": cwd, "attach": "claude attach %s" % name}
    if status != "alive":
        if verb == "stop":
            raise FleetError("fleet: %s is %s, not running. `fleet respawn %s` starts it again." % (name, status, name))
        return {"kind": status, "command": respawn_command(m),
                "note": "%s is %s. `fleet respawn %s` starts it again in the background; to resume it by hand:"
                        % (name, status, name)}
    entry = bg_entry(m)
    if verb == "stop":
        if not entry:
            return {"action": "interactive", "name": name}
        r = subprocess.run([claude_bin(), "stop", entry["id"]], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise FleetError("fleet: claude stop %s failed: %s" % (entry["id"], (r.stderr or r.stdout).strip()))
        return {"action": "stopped", "name": name, "id": entry["id"]}
    if entry:
        return {"kind": "background", "command": "claude attach %s" % entry["id"], "note": None}
    return {"kind": "interactive", "command": respawn_command(m),
            "note": "%s lives in a terminal session, so it cannot be attached. To resume its conversation instead:" % name}


def cmd_control(verb, name):
    """Internal: `fleet _control <verb> <name>`, run on the member's machine. Prints the result as JSON."""
    print(json.dumps(control_local(verb, name)))


def locate(con, name, machine):
    """Which machine holds the member: None for this one, else its name."""
    if machine and machine != self_machine():
        if machine not in other_machines():
            raise FleetError("fleet: no machine named %r in machines.json." % machine)
        return machine
    if machine or con.execute("SELECT 1 FROM members WHERE name=?", (name,)).fetchone() or not other_machines():
        return None
    got, bad = remote_members(True)
    hits = [mc for mc in sorted(got) if any(m["name"] == name for m in got[mc])]
    if len(hits) > 1:
        raise FleetError("fleet: %r is on several machines (%s); say name@machine." % (name, ", ".join(hits)))
    if not hits:
        hint = "".join("\n" + unreachable_line(mc, why) for mc, why in sorted(bad.items()))
        raise FleetError("fleet: no member named %r. `fleet ls --all` lists them.%s" % (name, hint))
    return hits[0]


def control(verb, target):
    """Run stop | respawn | attach on `target` (name, or name@machine) wherever it lives; the dict has `machine`
    (None for this machine). Attach commands for another machine are wrapped in ssh -t."""
    con = db()
    name, machine = split_target(target)
    where = locate(con, name, machine)
    if where is None:
        res = control_local(verb, name)
    else:
        try:
            res = run_remote_json(where, ["_control", verb, name], timeout=180, kind=dict)
        except RemoteError as e:
            raise FleetError("fleet: %s %s: %s" % (where, "unreachable" if e.unreachable else "failed", e))
        if res.get("command"):
            res["command"] = "ssh -t %s %s" % (shlex.quote(other_machines()[where]["ssh"]), shlex.quote(res["command"]))
    res["machine"] = where
    return res


def stop(target, as_name=None):
    res = control("stop", target)
    name = split_target(target)[0]
    if res["action"] == "stopped":
        print("stopped %s (background session %s). Its conversation is kept; `fleet respawn %s` starts it again."
              % (name, res["id"], name))
        return res
    print("%s is an interactive session in a terminal; it is never killed from here. Asking it to wrap up and leave:"
          % name)
    res["thread"] = send("tell", target, WRAP_UP_TELL, as_name)
    return res


def respawn(target):
    res = control("respawn", target)
    print("started %s again in the background (id %s) in %s\nattach: claude attach %s"
          % (split_target(target)[0], res["id"], res["cwd"], split_target(target)[0]))
    return res


def attach(target):
    res = control("attach", target)
    if res.get("note"):
        print(res["note"])
    print(res["command"])
    return res


# ---------------------------------------------------------------- backlog

def todo_row(con, tid):
    r = con.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
    if not r:
        raise FleetError("fleet: no to-do %s. `fleet todo ls --all` lists them." % tid)
    return r


def caller_name(con):
    try:
        return need_member(con)[1]["name"]
    except FleetError:
        return None


# A to-do's order: `owner` names the member it is meant for (name, name@machine, or petros), `after` the to-dos it
# waits on, stored as "3,4". Both change only inside one BEGIN IMMEDIATE that refuses an unknown id, a to-do
# waiting on itself and a loop, so the stored order is always a valid one. Whether a to-do is ready (every to-do it
# waits on is done) and whether its owner is gone are worked out on read, never stored.

def after_ids(text):
    """'3, 4' or '#3 #4' -> [3, 4]; '' -> []. An id on another machine (12@bee) is refused: order is per store."""
    out = []
    for part in re.split(r"[\s,]+", (text or "").strip()):
        part = part.lstrip("#")
        if not part:
            continue
        if "@" in part:
            raise FleetError("fleet: %r is a to-do on another machine; a to-do can wait only on to-dos of its own "
                             "machine." % part)
        if not part.isdigit():
            raise FleetError("fleet: %r is not a to-do id." % part)
        if int(part) not in out:
            out.append(int(part))
    return out


def stored_after(r):
    return [int(x) for x in (r["after"] or "").split(",") if x]


def check_order(con, tid, after):
    """Inside the caller's transaction: every id exists, none is `tid` itself, and no loop forms."""
    edges = {r["id"]: stored_after(r) for r in con.execute("SELECT id, after FROM todos")}
    for a in after:
        if a == tid:
            raise FleetError("fleet: to-do %d cannot wait on itself." % tid)
        if a not in edges:
            raise FleetError("fleet: no to-do %d. `fleet todo ls --all` lists them." % a)
    edges[tid] = after
    seen, stack = set(), list(after)
    while stack:
        n = stack.pop()
        if n == tid:
            raise FleetError("fleet: to-do %d cannot wait on %s: that would make a loop."
                             % (tid, ", ".join("#%d" % a for a in after)))
        if n not in seen:
            seen.add(n)
            stack.extend(edges.get(n, []))


def owner_name(owner):
    owner = (owner or "").strip()
    if owner and not re.match(r"^[^\s@]+(@[^\s@]+)?$", owner):
        raise FleetError("fleet: %r is not a member name (name, or name@machine)." % owner)
    return owner or None


def waits_on(con, r):
    """The to-dos `r` waits on that are not done yet."""
    ids = stored_after(r)
    if not ids:
        return []
    done = {x["id"] for x in con.execute("SELECT id FROM todos WHERE state='done' AND id IN (%s)"
                                        % ",".join("?" * len(ids)), ids)}
    return [i for i in ids if i not in done]


def in_write(con, fn):
    """fn() inside BEGIN IMMEDIATE: all of it is stored, or none of it."""
    con.execute("BEGIN IMMEDIATE")
    try:
        res = fn()
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return res


def todo_add(title, ref=None, notes=None, by=None, owner=None, after=None):
    con = db()
    who = by or caller_name(con) or "user"
    owner, ids = owner_name(owner), after_ids(after)

    def write():
        cur = con.execute("INSERT INTO todos (title,ref,notes,created_by,created_at,owner,after) VALUES (?,?,?,?,?,?,?)",
                          (title, ref, notes, who, time.time(), owner, ",".join(map(str, ids)) or None))
        check_order(con, cur.lastrowid, ids)
        return cur.lastrowid
    tid = in_write(con, write)
    print("todo %d added" % tid)
    return tid


def todo_set(tid, owner=None, after=None):
    """Change a to-do's owner or what it waits on ("" clears either). A done to-do keeps its order."""
    if owner is None and after is None:
        raise FleetError("fleet: say --owner NAME or --after IDS (an empty value clears it).")
    con = db()
    new_owner = owner_name(owner) if owner is not None else None
    ids = after_ids(after) if after is not None else None

    def write():
        r = todo_row(con, tid)
        if r["state"] == "done":
            raise FleetError("fleet: to-do %d is done; its order no longer changes." % tid)
        if owner is not None:
            if r["state"] == "claimed" and new_owner and r["claimed_by"] != new_owner:
                raise FleetError("fleet: to-do %d is claimed by %s; it must be released before it can be for %s."
                                 % (tid, r["claimed_by"], new_owner))
            con.execute("UPDATE todos SET owner=? WHERE id=?", (new_owner, tid))
        if ids is not None:
            check_order(con, tid, ids)
            con.execute("UPDATE todos SET after=? WHERE id=?", (",".join(map(str, ids)) or None, tid))
    in_write(con, write)
    r = todo_row(con, tid)
    print("todo %d: %s" % (tid, order_words(con, r) or "no owner, waits on nothing"))


def order_words(con, r):
    """'for X; waits on #3' or 'for X; ready' for a to-do with an order, '' without."""
    parts = []
    if r["owner"]:
        parts.append("for %s" % r["owner"])
    if r["after"] and r["state"] != "done":
        w = waits_on(con, r)
        parts.append("waits on %s" % ", ".join("#%d" % i for i in w) if w else "ready")
    return "; ".join(parts)


def owner_gone(owner, live_names):
    """An owner on this machine with no live member of that name. None when this machine cannot tell (an owner on
    another machine, the user, or no answer about who is alive)."""
    if not owner or "@" in owner or owner == PETROS or live_names is None:
        return None
    return owner not in live_names


def todo_rows(con, show_all=False, live_names=None):
    """The backlog with its order worked out: `after` as a list, `waits_on` (not done yet), `ready`, `owner_gone`.
    One read transaction, so a to-do and the ones it waits on are read at the same moment."""
    con.execute("BEGIN")
    try:
        rows = con.execute("SELECT * FROM todos ORDER BY id").fetchall()
    finally:
        con.execute("COMMIT")
    done = {r["id"] for r in rows if r["state"] == "done"}
    out = []
    for r in rows:
        if not show_all and r["state"] == "done":
            continue
        d = dict(r)
        d["after"] = stored_after(r)
        d["waits_on"] = [i for i in d["after"] if i not in done] if r["state"] != "done" else []
        d["ready"] = r["state"] == "open" and not d["waits_on"]
        d["owner_gone"] = owner_gone(r["owner"], live_names)
        out.append(d)
    return out


def live_member_names(con, agents=_UNSET):
    """Names of this machine's live members, or None when `claude agents --json` cannot say."""
    if agents is _UNSET:
        agents = agents_list()
    if agents is None:
        return None
    return {m["name"] for m in con.execute("SELECT * FROM members WHERE left_at IS NULL") if is_alive(m, agents)}


def todo_ls(as_json=False, show_all=False):
    con = db()
    rows = todo_rows(con, show_all, live_member_names(con))
    if as_json:
        print(json.dumps(rows, indent=2))
        return
    if not rows:
        print("no to-dos")
    for r in rows:
        who = r["claimed_by"] or ("reserved for %s" % r["reserved_for"] if r["reserved_for"] else "")
        order = []
        if r["owner"]:
            order.append("for %s%s" % (r["owner"], " (gone)" if r["owner_gone"] else ""))
        if r["waits_on"]:
            order.append("waits on %s" % ", ".join("#%d" % i for i in r["waits_on"]))
        elif r["after"] and r["state"] == "open":
            order.append("ready")
        print("%-4d %-8s %s%s%s%s" % (r["id"], r["state"], r["title"], "  [%s]" % who if who else "",
                                      "  {%s}" % "; ".join(order) if order else "",
                                      "  (%s)" % r["ref"] if r["ref"] else ""))


def todo_claim(tid):
    con = db()
    info, me = need_member(con)
    todo_row(con, tid)

    def write():  # the order is checked and the claim stored in one step: no to-do it waits on can change between
        r = todo_row(con, tid)
        if r["state"] == "open" and r["owner"] and r["owner"] != me["name"]:
            raise FleetError("fleet: to-do %d is for %s." % (tid, r["owner"]))
        w = waits_on(con, r) if r["state"] == "open" else []
        if w:
            raise FleetError("fleet: to-do %d waits on %s, not done yet." % (tid, ", ".join("#%d" % i for i in w)))
        return con.execute(
            "UPDATE todos SET state='claimed', claimed_by=?, claimed_session=?, claimed_conversation=?,"
            " claimed_at=? WHERE id=? AND state='open' AND (reserved_for IS NULL OR reserved_for=?)",
            (me["name"], me["session_id"], me["conversation"] or me["session_id"], time.time(), tid,
             me["name"])).rowcount
    if in_write(con, write) != 1:
        r = todo_row(con, tid)
        if r["state"] == "open" and r["reserved_for"]:
            raise FleetError("fleet: to-do %d is reserved for %s." % (tid, r["reserved_for"]))
        raise FleetError("fleet: to-do %d is %s%s." % (tid, r["state"], " by %s" % r["claimed_by"] if r["claimed_by"] else ""))
    r = todo_row(con, tid)
    print("claimed todo %d: %s" % (tid, r["title"]))
    for k in ("ref", "notes"):
        if r[k]:
            print("%s: %s" % (k, r[k]))


def todo_holder_guard(con, tid, verb):
    info, me = need_member(con)
    r = todo_row(con, tid)
    mine = me["conversation"] or me["session_id"]
    if r["state"] != "claimed" or (r["claimed_conversation"] or r["claimed_session"]) != mine:
        raise FleetError("fleet: to-do %d is %s%s; only the member holding it can %s it."
                         % (tid, r["state"], " by %s" % r["claimed_by"] if r["claimed_by"] else "", verb))


def todo_done(tid):
    con = db()
    todo_holder_guard(con, tid, "finish")
    con.execute("UPDATE todos SET state='done', done_at=? WHERE id=?", (time.time(), tid))
    print("todo %d done" % tid)


def todo_release(tid):
    con = db()
    todo_holder_guard(con, tid, "release")
    con.execute("UPDATE todos SET state='open', claimed_by=NULL, claimed_session=NULL, claimed_conversation=NULL,"
                " claimed_at=NULL, reserved_for=NULL WHERE id=?", (tid,))
    print("todo %d released" % tid)


def todo_prompt(r):
    lines = ["/fleet todo claim %d" % r["id"], "",
             "Work on to-do %d: %s" % (r["id"], r["title"])]
    if r["ref"]:
        lines.append("Reference: %s" % r["ref"])
    if r["notes"]:
        lines.append("Notes: %s" % r["notes"])
    lines.append("When it is finished run `fleet todo done %d`; if you cannot do it run `fleet todo release %d` "
                 "and say why." % (r["id"], r["id"]))
    return "\n".join(lines)


def todo_spawn_on(con, r, machine, name, cwd):
    """The to-do is copied into the other machine's backlog, where the new session claims it; here it is
    reserved for that member so nobody else takes it."""
    try:
        out = run_remote(machine, ["todo", "add", r["title"]] + (["--ref", r["ref"]] if r["ref"] else [])
                         + (["--notes", r["notes"]] if r["notes"] else []), timeout=30)
        rid = int(re.search(r"todo (\d+) added", out).group(1))
        run_remote(machine, ["todo", "spawn", str(rid), "--name", name] + (["--cwd", cwd] if cwd else []),
                   timeout=180)
    except (RemoteError, AttributeError) as e:
        raise FleetError("fleet: todo spawn on %s failed: %s" % (machine, e))
    con.execute("UPDATE todos SET reserved_for=? WHERE id=?", ("%s@%s" % (name, machine), r["id"]))
    print("started %s on %s for to-do %d (its copy there is to-do %d)" % (name, machine, r["id"], rid))


def todo_spawn(tid, name=None, cwd=None, on=None):
    con = db()
    r = todo_row(con, tid)
    if r["owner"]:  # a to-do meant for a member starts as that member
        o_name, _, o_machine = r["owner"].partition("@")
        if name and name != o_name or on and o_machine and on != o_machine:
            raise FleetError("fleet: to-do %d is for %s; spawn it as that member, or change its owner first."
                             % (tid, r["owner"]))
        name, on = o_name, on or o_machine or None
    name = name or "todo-%d" % tid

    def reserve():  # the order is checked and the reservation stored in one step
        w = waits_on(con, todo_row(con, tid))
        if w:
            raise FleetError("fleet: to-do %d waits on %s, not done yet." % (tid, ", ".join("#%d" % i for i in w)))
        return con.execute("UPDATE todos SET reserved_for=? WHERE id=? AND state='open' AND reserved_for IS NULL",
                           (name, tid)).rowcount
    reserved = in_write(con, reserve)
    r = todo_row(con, tid)
    if reserved != 1:
        raise FleetError("fleet: to-do %d is %s." % (tid, "reserved for %s" % r["reserved_for"]
                                                       if r["state"] == "open" else r["state"]))
    if on and on != self_machine():
        try:
            return todo_spawn_on(con, r, on, name, cwd)
        except FleetError:
            con.execute("UPDATE todos SET reserved_for=NULL WHERE id=? AND state='open'", (tid,))
            raise
    try:
        spawn(name, cwd or os.getcwd(), todo_prompt(r))
    except FleetError:
        con.execute("UPDATE todos SET reserved_for=NULL WHERE id=? AND state='open'", (tid,))
        raise


# ---------------------------------------------------------------- hooks

def hook_input():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        data = {}
    sid = data.get("session_id")
    if sid and not os.environ.get("CLAUDE_CODE_SESSION_ID"):
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
    return data


def hook_join():
    name = os.environ.get("FLEET_JOIN_NAME")
    if not name:
        return 0
    data = hook_input()
    err = None
    for _ in range(10):  # the session can show in `claude agents --json` just after SessionStart
        try:
            join(name, data.get("transcript_path"))
            return 0
        except FleetError as e:
            err = e
            time.sleep(0.3)
    print(err, file=sys.stderr)
    return 0


def hook_leave():
    data = hook_input()
    try:
        leave(data.get("session_id") or os.environ.get("CLAUDE_CODE_SESSION_ID"))
    except (FleetError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
    return 0


# ---------------------------------------------------------------- session history

def stdout_gone():
    """Stdout's reader went away (`fleet history ls --json | head`): point stdout at /dev/null, so neither the rest
    of the output nor the flush at exit raises again."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (OSError, ValueError, io.UnsupportedOperation):
        pass


def emit(text):
    """print(text), quietly ending when the reader of stdout has gone (`| head`)."""
    try:
        print(text)
        sys.stdout.flush()
    except BrokenPipeError:
        stdout_gone()


def history_ago(t):
    if not t:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def history_guard(fn, *a):
    try:
        return fn(*a)
    except hist.HistoryError as e:
        raise FleetError(str(e))


def fleet_names(con):
    """session id -> the name that session has (or last had) in the fleet."""
    out = {}
    for m in con.execute("SELECT session_id, name FROM members ORDER BY joined_at"):
        out[m["session_id"]] = m["name"]
    return out


# `fleet history`: this machine's sessions as the session index holds them (fleet/docs/session-index.md). The
# per-machine `conversations` table is no source any more (phase 3); it stays on disk, unread and unwritten.

ROW_WORDS = ("name", "name_source", "cwd", "account", "first_prompt", "last_prompt", "last_answer", "description")


def history_rows(folder=None):
    """This machine's rows of the session index, newest first: the hub's answer, else this machine's cache. A work
    row leaves its machine masked; here, on its own machine, its words come from the cache."""
    me = self_machine()
    rows, _ = sapi.index_rows()
    own = {r["sid"]: r for r in idxcache.all_rows(fleet_home())}
    out = []
    for r in rows:
        if r.get("machine") != me:
            continue
        if r.get("work") and r["sid"] in own:
            r = dict(r, **{k: own[r["sid"]].get(k) for k in ROW_WORDS})
        out.append(r)
    if folder:
        f = os.path.abspath(os.path.expanduser(folder)).rstrip("/")
        out = [r for r in out if (r.get("cwd") or "") == f or (r.get("cwd") or "").startswith(f + "/")]
    out.sort(key=lambda r: r.get("updated") or r.get("started") or 0, reverse=True)
    return out


def history_find(ident, rows=None):
    """A row of this machine by session id or a unique prefix of it."""
    ident = (ident or "").strip()
    rows = history_rows() if rows is None else rows
    exact = [r for r in rows if r["sid"] == ident]
    if exact:
        return exact[0]
    hits = [r for r in rows if ident and r["sid"].startswith(ident)]
    if not hits:
        raise FleetError("fleet: no session %r of %s in the session index." % (ident, self_machine()))
    if len(hits) > 1:
        raise FleetError("fleet: %r matches %d sessions (%s); give more of the id."
                         % (ident, len(hits), ", ".join(r["sid"][:12] for r in hits[:5])))
    return hits[0]


def resume_line(r):
    return "cd %s && claude --resume %s" % (shlex.quote(r.get("cwd") or "."), r["sid"])


def hview(r, names=None):
    """One row as `fleet history --json` shows it. A session with no name of its own shows its fleet name."""
    fleet_name = (names or {}).get(r["sid"], "")
    return {"id": r["sid"], "name": r.get("name") or fleet_name or "", "fleet_name": fleet_name,
            "renamed": r.get("name_source") == "manual", "folder": r.get("cwd") or "",
            "about": r.get("first_prompt") or "", "description": r.get("description") or "",
            "started": r.get("started"), "last_seen": r.get("updated"), "ended": r.get("ended"),
            "end_reason": r.get("end_reason") or "", "kind": r.get("kind") or "", "owner": r.get("owner") or "",
            "resume": resume_line(r)}


def unreadable_warning():
    bad = len(idxhook.unreadable(fleet_home()))
    if bad:
        return ("warning: %d transcript%s could not be read: has the transcript format changed? (the reason is in %s)"
                % (bad, "" if bad == 1 else "s", os.path.join(fleet_home(), "hooks.log")))
    return ""


def history_ls(folder=None, as_json=False):
    rs = history_rows(folder)
    names = fleet_names(db())
    if unreadable_warning():
        print(unreadable_warning(), file=sys.stderr)
    if as_json:
        emit(json.dumps([hview(r, names) for r in rs], indent=2))
        return
    if not rs:
        print("no sessions of %s in the session index" % self_machine() + (" under %s." % folder if folder else "."))
        return
    for r in rs:
        v = hview(r, names)
        print("%s  %s  %-28s  %s" % (v["id"][:8], history_ago(v["last_seen"]),
                                     (v["name"] or "(unnamed) " + hist.clip(v["about"], 30))[:40], v["folder"]))


def history_show(ident, as_json=False):
    r = history_find(ident)
    v = hview(r, fleet_names(db()))
    if as_json:
        print(json.dumps(v, indent=2))
        return
    print("id:          %s\nname:        %s\nfolder:      %s\nstarted:     %s\nlast seen:   %s\nended:       %s"
          % (v["id"], v["name"] or "(unnamed)", v["folder"], history_ago(v["started"]), history_ago(v["last_seen"]),
             (history_ago(v["ended"]) + " (" + v["end_reason"] + ")") if v["ended"] else "not recorded"))
    print("transcript:  %s\nopened with: %s\ndescription: %s\nresume:      %s"
          % (idxparse.find_transcript(v["id"]) or "not on this machine", v["about"] or "-",
             v["description"] or "none yet (fleet history describe)", v["resume"]))


def history_rename(ident, name):
    """`fleet session rename`: the index's name, then the fleet name and Claude Code's title on this machine
    (`_rename-here`). An empty name clears the name the user gave."""
    sid = history_find(ident)["sid"]
    name = " ".join((name or "").split())
    if name:
        name = check_name(name)
    row = json.loads(sapi.index_verb("rename", sid, *name.split()))
    print("%s is now %s" % (sid[:8], row.get("name") or "(unnamed)"))


def rename_here(sid, name):
    """The rename of a session on its own machine, after the index's: its fleet name and its Claude name. A running
    session takes it at its next prompt (the naming hook); one that is not running gets Claude Code's own title
    records."""
    name = check_name(" ".join(name.split()))
    con = db()
    set_chosen(con, sid, name)
    moved = rename_member(con, sid, name)
    running = agent_for(agents_list(), sid)
    if not running:
        write_claude_title(idxparse.find_transcript(sid), sid, name)
    print("%s is now %s%s" % (sid[:8], name, " (Claude Code shows it from the next prompt)" if running else ""))
    if moved:
        print("renamed in the fleet: %s -> %s" % moved)


def history_delete(ident):
    sid = history_find(ident)["sid"]
    out = json.loads(sapi.index_verb("delete", sid))
    print("removed %s from the session index (the transcript is untouched)" % ", ".join(s[:8] for s in out["deleted"]))


def history_resume(ident):
    print(resume_line(history_find(ident)))


def history_ask(ident, question):
    print(sapi.index_verb("ask", history_find(ident)["sid"], question))


def history_describe(limit, folder=None):
    """Describe this machine's sessions that have none: ended or quiet for SETTLED seconds, someone typed in them,
    not work. One headless call each (`fleet session describe`), FLEET_DESCRIBE_PAUSE seconds apart."""
    now = time.time()
    todo = []
    for r in history_rows(folder):
        if r.get("description") or r.get("work") or not r.get("first_prompt"):
            continue
        if not r.get("ended") and now - (r.get("updated") or 0) < hist.SETTLED:
            continue
        todo.append(r)
    if not todo:
        print("every session that can be described has a description.")
        return
    pause = env_float("FLEET_DESCRIBE_PAUSE", 2.0)
    ok = bad = 0
    for i, r in enumerate(todo[:limit]):
        if i and pause:
            time.sleep(pause)
        try:
            sapi.index_verb("describe", r["sid"])
            ok += 1
        except FleetError as e:
            bad += 1
            print("failed %s: %s" % (r["sid"][:8], e), file=sys.stderr)
    print("described %d, failed %d, %d still waiting" % (ok, bad, max(0, len(todo) - limit)))


def history_search(query, as_json=False):
    rows = history_rows()
    res = history_guard(hist.search, query, rows)
    names = fleet_names(db())
    hits = [dict(hview(h["row"], names), why=h["why"]) for h in res["hits"]]
    if as_json:
        print(json.dumps(dict(res, hits=hits), indent=2))
        return
    print("%d of %d sessions have a description" % (res["described"], res["total"]))
    for h in hits:
        print("%s  %s  %s\n    %s" % (h["id"][:8], history_ago(h["last_seen"]), h["name"] or h["folder"], h["why"]))
    if not hits:
        print("no match")


# ---------------------------------------------------------------- sessions (fleet_sessions.py, fleet_sessions_api.py)
#
# The list comes from the session index (fleet/docs/session-index.md): `GET /api/sessions`, `fleet sessions --json`
# and the pick plan all read it through fleet_sessions_api, and no surface merges rows itself. What a session is doing
# is read at that moment from its machine: this file reads this machine's cache of the index, `claude agents --json`, the claude
# tmux server's panes and `ps`, and asks the other machines over ssh (3 s to connect, 8 s in all). Nothing polls.

SESSIONS_TIMEOUT = 8
HUB_TIMEOUT = 30


def sessions_conf():
    """$FLEET_HOME/sessions.json: machine-specific settings, never in the repo. Keys: worker_prefixes, job_folders
    (added to the kind rules), tmux_socket (default claude), env_dir, pick (a command)."""
    try:
        with open(os.path.join(fleet_home(), "sessions.json")) as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return {}
    return conf if isinstance(conf, dict) else {}


def hub_name():
    hub = machines_config().get("hub")
    return hub if isinstance(hub, str) and hub else self_machine()


def screen_of(machine):
    """macos, hyprland or none: the `screen` of a machine's entry in machines.json (this machine's own entry, or a
    top-level `screen`, for itself)."""
    conf = machines_config()
    entry = conf.get(machine)
    val = entry.get("screen") if isinstance(entry, dict) else None
    if val is None and machine == self_machine():
        val = conf.get("screen")
    return val if val in ("macos", "hyprland") else "none"


def env_dir():
    """The env checkout that holds `@claude pick`, or None.
    FLEET_ENV_DIR (empty: none), else sessions.json env_dir, else $ENV_HOME, else ~/projects/env."""
    if "FLEET_ENV_DIR" in os.environ:
        cands = [os.environ["FLEET_ENV_DIR"]]
    else:
        cands = [sessions_conf().get("env_dir"), os.environ.get("ENV_HOME"), os.path.join("~", "projects", "env")]
    for c in cands:
        if isinstance(c, str) and c:
            d = os.path.expanduser(c)
            if os.path.isfile(os.path.join(d, "libexec", "claude", "_session", "_core.py")):
                return d
    return None


def work_rule():
    """is_work(folder, transcript) by the one work rule (fleet_work, whose settings env writes into
    $FLEET_HOME/work.json). A rule that fails says yes: a row that cannot be judged never leaves its machine in
    full."""
    try:
        rules = fleet_work.load_rules(fleet_home())
    except Exception as e:  # noqa: B902 - judge everything as work
        log_line("sessions: the work rule failed (%s); every row counts as work" % e)
        return lambda folder, transcript: True

    def is_work(folder, transcript):
        try:
            return bool(fleet_work.is_work(folder, transcript, rules))
        except Exception:  # noqa: B902
            return True
    return is_work


TMUX_PLACES = ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux", "/usr/bin/tmux")


def tmux_bin():
    """FLEET_TMUX, else tmux on PATH, else where Homebrew and the system put it: over ssh without a login shell a
    Mac's PATH has no /opt/homebrew/bin."""
    if os.environ.get("FLEET_TMUX"):
        return os.environ["FLEET_TMUX"]
    return shutil.which("tmux") or next((p for p in TMUX_PLACES if os.access(p, os.X_OK)), "tmux")


def tmux_panes():
    """({pane pid: tmux session} of the claude tmux server, whether that server answered)."""
    sock = sessions_conf().get("tmux_socket") or "claude"
    try:
        r = subprocess.run([tmux_bin(), "-L", str(sock), "list-panes", "-a", "-F",
                            "#{pane_pid} #{session_name}"], capture_output=True, text=True, timeout=5,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return {}, False
    if r.returncode != 0:  # a server with no session fails list-panes but still answers ls
        try:
            up = subprocess.run([tmux_bin(), "-L", str(sock), "ls"], capture_output=True, text=True, timeout=5,
                                stdin=subprocess.DEVNULL).returncode == 0
        except (OSError, subprocess.SubprocessError):
            up = False
        return {}, up
    return fs.parse_panes(r.stdout), True


def process_parents():
    try:
        r = subprocess.run([os.environ.get("FLEET_PS") or "ps", "-A", "-o", "pid=,ppid="], capture_output=True,
                           text=True, timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return {}
    return fs.parse_parents(r.stdout)


def own_index_rows():
    """The rows of sessions that ran on this machine, from its cache of the session index (section 14 of the
    contract), in the shape fleet_sessions.build_rows reads. A work row is whole here, on its own machine."""
    me, out = self_machine(), []
    for r in idxcache.all_rows(fleet_home()):
        if r.get("machine") not in (me, "self"):
            continue
        src = r.get("name_source") or ""
        out.append({"id": r["sid"], "folder": r.get("cwd") or "", "about": r.get("first_prompt") or "",
                    "names": [(r.get("name") or "", "ai" if src == "prompt" else src or "agent")],
                    "started": r.get("started") or r.get("owner_since"),
                    "last_seen": r.get("updated") or r.get("cached_at"), "ended": r.get("ended"),
                    "end_reason": r.get("end_reason") or "", "transcript": "", "work": bool(r.get("work"))})
    return out


class Filters:
    """The view's filters, parsed once; `args` is how they go to another machine."""

    def __init__(self, kind=None, named=False, since=None, limit=fs.LIMIT, only_id=None, find=None, account=None,
                 folder=None, hidden=None):
        self.kinds = fs.parse_kinds(kind)
        self.kind, self.named, self.since_text, self.limit, self.only_id = kind, named, since, limit, only_id
        self.since = fs.parse_since(since)
        self.find, self.account, self.folder, self.hidden = find, account, folder, hidden
        if find and not kind:  # a search looks at every kind and age; `hidden` says which rows count
            self.kinds = set(fs.KINDS)

    def args(self):
        out = ["--limit", str(self.limit)]
        if self.kind:
            out += ["--kind", self.kind]
        if self.named:
            out.append("--named")
        if self.since_text:
            out += ["--since", str(self.since_text)]
        if self.only_id:
            out += ["--id", self.only_id]
        return out


def sessions_local(flt, mask_work=False, internal=False):
    """This machine's envelope. With `mask_work` (another machine asks) a work-rule row is masked; `internal` keeps
    the fields a plan needs (the fleet name, the folder check, who holds each tmux session)."""
    me, now = self_machine(), time.time()
    agents = agents_list()
    members = local_members(False, agents)
    panes, tmux_ok = tmux_panes()
    parents = process_parents() if panes else {}
    rows = fs.build_rows(me, own_index_rows(), agents, members, panes, parents, pid_running, sessions_conf(),
                         work_rule(), now, flt.only_id)
    if flt.only_id:
        for r in rows:
            r["_folder_ok"] = bool(r["folder"]) and os.path.isdir(r["folder"])
    else:
        rows = fs.select(rows, flt.kinds, flt.named, flt.since, flt.limit, now, default_recent=not flt.kind)
    if mask_work:
        rows = [fs.mask(r) for r in rows]
    entry = {"reachable": True, "stale": False, "as_of": now, "reason": "", "fleet": True, "screen": screen_of(me),
             "unreadable": len(idxhook.unreadable(fleet_home())), "tmux_server": tmux_ok}
    if internal and flt.only_id:
        entry["_holders"] = fs.tmux_holders(panes, parents, agents, pid_running)
    if not internal:
        rows = [fs.public(r) for r in rows]
    return {"machines": {me: entry}, "hub": hub_name(), "as_of": now, "rows": rows}


def ask_machine(machine, flt):
    return run_remote_json(machine, ["sessions", "--local", "--json", "--internal", "--mask-work"] + flt.args(),
                           timeout=SESSIONS_TIMEOUT, kind=dict, keys=("machines", "rows"))


def relabel(machine, rows):
    """Rows another machine sent, under the name this machine's machines.json gives it."""
    out = []
    for r in rows:
        r = dict(r, machine=machine)
        r["key"] = "%s:%s" % (machine, r.get("id"))
        r["live_on"] = [machine] if r.get("live_on") else []
        out.append(r)
    return out


def machine_facts(flt):
    """Every machine's own live facts of `flt`, asked in parallel from here, for the pick plan: nothing is kept.
    -> (machine entries, rows per machine)."""
    me = self_machine()
    others = sorted(other_machines())
    local = sessions_local(flt, internal=True)
    got = fan_out(others, lambda m: ask_machine(m, flt))
    machines, per = {me: local["machines"][me]}, {me: local["rows"]}
    for m in others:
        res = got.get(m)
        if isinstance(res, RemoteError) or res is None:
            unreachable = res is None or res.unreachable
            machines[m] = {"reachable": not unreachable, "stale": True, "as_of": None,
                           "reason": str(res or "no answer"), "fleet": None if unreachable else False,
                           "screen": screen_of(m), "unreadable": None, "tmux_server": None}
            per[m] = []
            continue
        entry = dict(next(iter(res["machines"].values()), {}) or {})
        entry.update(reachable=True, stale=False, reason="",  # this machine's machines.json says what screen it has
                     screen=screen_of(m) if screen_of(m) != "none" else entry.get("screen") or "none")
        machines[m] = entry
        per[m] = relabel(m, [r for r in res["rows"] if isinstance(r, dict)])
    return machines, per


def sessions_envelope(flt, machine=None):
    """The list as `@claude pick` reads it: the rows of the session index (one per session id, heads only), in
    the picker's shape. Off the hub, the hub's answer; when it does not answer, the last one, saying so."""
    me = self_machine()
    if machine and machine != me and machine not in other_machines():
        raise FleetError("fleet: no machine named %r in machines.json." % machine)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        def members():
            with db_scope():
                return all_members(False, always_machine=True)[0]
        asked = ex.submit(members)
        listed = sapi.envelope({"limit": sapi.EVERY, "machine": machine, "find": flt.find, "account": flt.account,
                                "folder": flt.folder, "hidden": flt.hidden})
        members = asked.result()
    holds = {(m["machine"], m.get("conversation") or m["session_id"]): m for m in members if m["status"] == "alive"}
    here = {}
    if listed["index"] == "up" and any(r.get("work") and r["machine"] == me for r in listed["rows"]):
        here = {r["id"]: r for r in sessions_local(Filters(kind="all", limit=sapi.EVERY))["rows"]}
    per = {}
    for r in listed["rows"]:
        if flt.only_id and not r["sid"].startswith(flt.only_id):
            continue
        row = fs.from_index(r, listed["machines"], me, holds.get((r["machine"], r["conversation"])))
        own = here.get(row["id"]) if r.get("work") and row["machine"] == me else None
        if own:  # a work row is masked in the index; its own machine shows it in full
            row.update(name=own["name"], named=own["named"], folder=own["folder"], about=own["about"],
                       tmux=own["tmux"], masked=False, title=own["name"] or row["title"], first_ask=own["about"])
        per.setdefault(row["machine"], []).append(row)
    rows = []
    for mine in per.values():
        rows += mine if flt.only_id else fs.select(mine, flt.kinds, flt.named, flt.since, flt.limit, time.time(),
                                                   default_recent=not flt.kind and not flt.find)
    rows.sort(key=lambda r: r["last_seen"] or r["started"] or 0, reverse=True)
    machines = {m: dict(e, fleet=True if e["reachable"] else None, screen=screen_of(m), unreadable=None,
                        tmux_server=None) for m, e in listed["machines"].items()}
    out = {"machines": machines, "hub": listed["hub"], "as_of": listed["as_of"], "rows": rows}
    if listed.get("search") is not None:
        out["search"] = listed["search"]
    if listed["index"] == "down":
        out["note"] = listed.get("reason") or "the hub did not answer"
    return out


def public_envelope(env):
    out = dict(env)
    out["machines"] = {m: {k: v for k, v in e.items() if not k.startswith("_")} for m, e in env["machines"].items()}
    out["rows"] = [fs.public(r) for r in env["rows"]]
    return out


def sessions_text(env):
    now, lines = time.time(), []
    for m, e in sorted(env["machines"].items()):
        if e.get("stale"):
            lines.append("%s: not answering (%s)%s" % (m, e.get("reason") or "no answer",
                         "; rows as of " + history_ago(e["as_of"]) if e.get("as_of") else "; never seen"))
    if env.get("note"):
        lines.append(env["note"])
    for r in env["rows"]:
        dot = "*" if r["live_on"] else " "
        name = r["name"] or "(unnamed) " + hist.clip(r["about"], 30) if not r["masked"] else (r["name"] or "(work)")
        seen = int((now - (r["last_seen"] or now)) / 60)
        lines.append("%s %-8s %-7s %-6s %-40s %-6s %s" % (
            dot, r["machine"], r["state"] or "-", r["where"], name[:40],
            "%dm" % seen if seen < 120 else "%dh" % (seen // 60) if seen < 2880 else "%dd" % (seen // 1440), r["folder"]))
    emit("\n".join(lines) if env["rows"] or lines else "no sessions")


def check_key(key):
    if not isinstance(key, str) or not fs.KEY_RE.match(key):
        raise FleetError("fleet: %r is not a session key (machine:id)." % key)
    return key.split(":", 1)


def sessions_open(key, to=None):
    """The plan for landing in session `key`: who owns it and where its chain ends from the session index, what it
    is doing now from every machine this one can ask. `to` (a machine, or a phone owner) says where it should
    land; by default the machine of the key."""
    machine, sid = check_key(key)
    me = self_machine()
    known = {me} | set(other_machines())
    if machine not in known:
        raise FleetError("fleet: no machine named %r in machines.json." % machine)
    if to and to not in known and not re.match(r"^phone:(prod|dev:[a-z0-9]+)$", to):
        raise FleetError("fleet: --to takes a machine of machines.json or phone:<host>, not %r." % to)
    listed, _ = sapi.index_rows()
    ids = {r["sid"] for r in listed if r["sid"] == sid} or {r["sid"] for r in listed if r["sid"].startswith(sid)}
    if len(ids) > 1:
        raise FleetError("fleet: %r matches %d sessions; give more of the id." % (sid, len(ids)))
    head = sapi.head_row(listed, ids.pop()) if ids else None
    if head and head["sid"] not in (sid,) and not head["sid"].startswith(sid):
        machine = head["machine"]  # a superseded sid: the plan is the chain head's, where that one is
    machines, per = machine_facts(Filters(kind="all", only_id=head["sid"] if head else sid))
    copies = [r for rows in per.values() for r in rows]
    found = {r["id"] for r in copies}
    if len(found) > 1:
        raise FleetError("fleet: %r matches %d sessions; give more of the id." % (sid, len(found)))
    if not copies and not head:
        m = machines.get(machine) or {}
        if m.get("stale"):
            return {"kind": "refuse-offline", "key": key, "id": sid, "machine": machine, "name": "", "tmux": "",
                    "folder": "", "pid": None, "state": "", "member": False, "force": False, "run_on_owner": False,
                    "head": sid, "take": None,
                    "message": "%s: not answering (%s), and nothing is known of %s there. It may be running there, so "
                               "it is not resumed anywhere else." % (machine, m.get("reason") or "no answer", sid[:8])}
        raise FleetError("fleet: no session %s on any machine that answered." % key)
    full = head["sid"] if head else found.pop()
    holders = {m: e.get("_holders") or {} for m, e in machines.items()}
    folder_ok = {r["machine"]: r.get("_folder_ok") for r in copies if "_folder_ok" in r}
    return fs.plan("%s:%s" % (machine, full), copies, machines, holders, folder_ok, head, here=me, to=to)


def sessions_cmd(a):
    if a.what == "observe":
        emit(json.dumps(sapi.observe_local(), indent=2))
        return 0
    if a.what == "open":
        if not a.key:
            raise FleetError("fleet: sessions open KEY")
        p = sessions_open(a.key, a.to)
        if a.json:
            print(json.dumps(p, indent=2))
        else:
            print("%s %s on %s%s" % (p["kind"], p["key"], p["machine"], ": " + p["message"] if p["message"] else ""))
        return 0
    try:
        flt = Filters(a.kind, a.named, a.since, a.limit, a.id, a.find, a.account, a.folder, a.hidden)
    except ValueError as e:
        raise FleetError("fleet: %s" % e)
    if a.local:
        env = sessions_local(flt, a.mask_work, a.internal)
    else:
        env = public_envelope(sessions_envelope(flt, a.machine))
    if a.json:
        emit(json.dumps(env, indent=2))
    else:
        sessions_text(env)
    return 0


def pick_command(key):
    """What a new window runs to land in `key`: sessions.json `pick` (a command), else the env checkout's
    `@claude pick` by its implementation's full path (libexec/claude/pick; `@claude` itself lives in a
    profile's bin, not in the checkout's bin), then --open KEY."""
    cmd = sessions_conf().get("pick")
    if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
        d = env_dir()
        if not d:
            raise FleetError("fleet: no picker to open a window with (set `pick` in sessions.json).")
        cmd = [os.path.join(d, "libexec", "claude", "pick")]
    return [os.path.expanduser(c) for c in cmd] + ["--open", key]


def hypr_instance():
    """The live Hyprland instance's signature: the one folder under $XDG_RUNTIME_DIR/hypr with a socket."""
    run = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    socks = glob.glob(os.path.join(run, "hypr", "*", ".socket.sock"))
    if not socks:
        raise FleetError("fleet: no Hyprland running on %s (nothing in %s/hypr)." % (self_machine(), run))
    socks.sort(key=lambda p: os.stat(p).st_mtime, reverse=True)
    return os.path.basename(os.path.dirname(socks[0])), run


def open_window(key, quiet=False):
    """Internal `_open-window KEY`: open a terminal window on this machine's screen that lands in `key`."""
    check_key(key)
    line = " ".join(shlex.quote(c) for c in pick_command(key))
    shell = os.environ.get("SHELL") or "/bin/sh"
    screen = screen_of(self_machine())
    env = None
    if screen == "macos":
        argv = ["open", "-na", "Ghostty", "--args", "-e", shell, "-lic", line]
    elif screen == "hyprland":
        sig, run = hypr_instance()
        argv = ["hyprctl", "--instance", sig, "dispatch", "exec",
                "ghostty -e %s -lic %s" % (shlex.quote(shell), shlex.quote(line))]
        env = dict(os.environ, XDG_RUNTIME_DIR=run)
    else:
        raise FleetError("fleet: %s has no screen to open a window on." % self_machine())
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=15, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        raise FleetError("fleet: cannot open a window: %s" % e)
    if r.returncode != 0 or (screen == "hyprland" and r.stdout.strip() not in ("", "ok")):
        raise FleetError("fleet: opening a window failed: %s" % ((r.stderr or r.stdout).strip() or "exit %d" % r.returncode))
    res = {"opened": self_machine(), "screen": screen, "command": line}
    if not quiet:
        print(json.dumps(res))
    return res


def force_stop(key, quiet=False):
    """Internal `_force-stop KEY`: SIGTERM an idle interactive session in a window on this machine that is not a
    fleet member. `claude agents --json` is read again right before, so the pid is the one that carries that
    session now (a pid can be reused); never while it works, never in tmux or the background."""
    machine, sid = check_key(key)
    if machine != self_machine():
        raise FleetError("fleet: %s is a session of %s, not of this machine (%s)." % (key, machine, self_machine()))
    agents = agents_list()
    if agents is None:
        raise FleetError("fleet: `claude agents --json` does not answer; nothing is stopped.")
    hits = [x for x in agents if str(x.get("sessionId") or "") == sid or
            (len(sid) < 36 and str(x.get("sessionId") or "").startswith(sid))]
    hit = next((x for x in hits if x.get("pid") and pid_running(x["pid"])), None)
    if not hit:
        raise FleetError("fleet: %s is not running here; nothing to stop." % key)
    if hit.get("kind") == "background":
        raise FleetError("fleet: %s is a background session: `fleet stop` or `claude stop` ends it." % key)
    full = hit["sessionId"]
    con = db()
    if con.execute("SELECT 1 FROM members WHERE session_id=? AND left_at IS NULL", (full,)).fetchone():
        raise FleetError("fleet: %s is a fleet member: it is told to wrap up (`fleet stop`), never killed." % key)
    status = str(hit.get("status") or hit.get("state") or "")
    if status != "idle":
        raise FleetError("fleet: %s is %s, not idle; it is never stopped while it works." % (key, status or "in an unknown state"))
    panes, _ = tmux_panes()
    if panes and fs.pane_of(int(hit["pid"]), panes, process_parents()):
        raise FleetError("fleet: %s runs in tmux; attach to it instead." % key)
    os.kill(int(hit["pid"]), 15)
    res = {"stopped": int(hit["pid"]), "key": key, "id": full}
    if not quiet:
        print(json.dumps(res))
    return res


# ---------------------------------------------------------------- canary

CANARY_PROMPT = "Fleet canary session. Reply with the single word ready, then wait. Do nothing else."
CANARY_TELL = "Fleet canary ping. Reply with the single word pong. Do not run any command."


def canary_root():
    return os.environ.get("FLEET_CANARY_DIR") or os.path.join(os.path.expanduser("~"), "projects", ".fleet-canary")


def canary_steps(run, name):
    """The canary, step by step; each step appends to run["steps"]. Raises FleetError with the one-line reason."""
    def step(what):
        run["steps"].append(what)
    root = canary_root()
    os.makedirs(root, exist_ok=True)
    folder = tempfile.mkdtemp(prefix="run-", dir=root)
    run["folder"] = folder
    step("started in %s" % folder)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            out = spawn(name, folder, CANARY_PROMPT, False, None, ["--model", os.environ.get("FLEET_CANARY_MODEL") or "haiku"])
    except FleetError as e:
        raise FleetError("could not start the scratch session: %s" % str(e).replace("\n", " "))
    run["id"] = out["id"]
    step("started background session %s (id %s)" % (name, out["id"]))
    con = db()
    # Awake time, not the wall clock: the canary runs from a schedule, and a Mac that wakes for two seconds to start
    # it and sleeps again for a quarter of an hour must not count that sleep against the join (24 November 2026).
    end = time.monotonic() + env_float("FLEET_CANARY_JOIN_WAIT", 60.0)
    member = None
    while time.monotonic() < end and not (member and is_alive(member)):
        member = con.execute("SELECT * FROM members WHERE name=? AND left_at IS NULL", (name,)).fetchone()
        if not (member and is_alive(member)):
            time.sleep(0.5)
    if not (member and is_alive(member)):
        raise FleetError("the scratch session did not join the fleet in time (is the fleet plugin enabled for new sessions?)")
    run["session_id"] = member["session_id"]
    step("joined as %s" % name)
    if not transcript_of(con, member):
        raise FleetError("no transcript path is known for the scratch session, so delivery cannot be confirmed")
    t0 = time.time()
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        send("tell", name, CANARY_TELL, PAGE)
    row = con.execute("SELECT * FROM messages WHERE recipient=? ORDER BY id DESC", (name,)).fetchone()
    if not row:
        raise FleetError("the canary message was not stored: %s" % buf.getvalue().strip())
    run["message"] = row["id"]
    state = row["delivery"]
    if state == "unconfirmed":
        state = follow_up(con, row["id"])  # the direct post did not show up: the SendMessage fallback, inline
    run["delivery"] = state
    run["seconds"] = round(time.time() - t0, 1)
    step("posted message %d, delivery %s in %.1fs" % (row["id"], state, run["seconds"]))
    if state == "confirmed":
        return
    if state == "confirmed-fallback":
        raise FleetError("the direct socket post was not seen in the target's transcript; only the SendMessage "
                         "fallback delivered (the envelope may have changed)")
    raise FleetError("the message was not delivered: %s" % (state or "no delivery recorded"))


def listed(name, session_id):
    """True while `claude agents --json` still lists a session by that name or id. None when it cannot say."""
    agents = agents_list()
    if agents is None:
        return None
    return any(a.get("name") == name or (session_id and a.get("sessionId") == session_id) for a in agents)


def canary_cleanup(run):
    """Stop and remove the scratch session, leave no trace of it: its members row, its row of the session index,
    transcript and folder. Works when the run broke early: a session that was started but never reported its id is
    found by name in `claude agents --json`. The index row goes last, once the session has ended, because the hub
    deletes only an ended session and the SessionEnd entry of a stopping session reaches it a moment later."""
    notes = []
    name, sid, agent_sid = run.get("name"), run.get("session_id"), None
    if not run.get("id") and name:
        for a in agents_list() or []:
            if a.get("name") == name and a.get("kind") in ("bg", "background") and a.get("id"):
                run["id"] = a["id"]
                agent_sid = a.get("sessionId")
                break
    if run.get("id"):
        for verb in (["stop"], ["rm"]):
            try:
                r = subprocess.run([claude_bin()] + verb + [run["id"]], capture_output=True, text=True, timeout=60)
                if r.returncode != 0:
                    notes.append("claude %s %s failed: %s" % (verb[0], run["id"], (r.stderr or r.stdout).strip()[:120]))
            except (OSError, subprocess.SubprocessError) as e:
                notes.append("claude %s %s: %s" % (verb[0], run["id"], e))
    con = db()
    if not sid and name:
        r = con.execute("SELECT session_id FROM members WHERE name=?", (name,)).fetchone()
        sid = r[0] if r else agent_sid
    if run.get("id") or sid:
        end = time.monotonic() + env_float("FLEET_CANARY_END_WAIT", 20.0)
        while listed(name, sid):
            if time.monotonic() >= end:
                notes.append("the scratch session %s is still listed by `claude agents --json`" % name)
                break
            time.sleep(0.3)
    if name:
        con.execute("DELETE FROM members WHERE name=?", (name,))
    if sid:
        con.execute("DELETE FROM members WHERE session_id=?", (sid,))
        path = idxparse.find_transcript(sid)
        if path and os.path.basename(path) == sid + ".jsonl":  # its own transcript, by exact name
            for p in (path, path[:-len(".jsonl")]):
                try:
                    shutil.rmtree(p) if os.path.isdir(p) else os.unlink(p)
                except OSError:
                    pass
            if "-fleet-canary-run-" in os.path.basename(os.path.dirname(path)):
                try:
                    os.rmdir(os.path.dirname(path))  # the project folder Claude Code made for the scratch folder
                except OSError:
                    pass
        canary_forget(sid)
    folder = run.get("folder")
    if folder and os.path.dirname(os.path.abspath(folder)) == os.path.abspath(canary_root()):
        shutil.rmtree(folder, ignore_errors=True)
    return notes


def canary_forget(sid):
    """Delete the scratch session's row of the session index, waiting up to FLEET_CANARY_END_WAIT seconds for its
    SessionEnd entry. Best effort: a row that stays is logged to hooks.log, never a failed canary."""
    end = time.monotonic() + env_float("FLEET_CANARY_END_WAIT", 20.0)
    while True:
        try:
            sapi.index_verb("delete", sid)
            return
        except FleetError as e:
            if "has not ended" not in str(e) or time.monotonic() >= end:
                if "is not in the index" not in str(e):
                    log_line("canary: the index row of %s stays: %s" % (sid[:8], e))
                return
        time.sleep(0.5)


def canary(as_json=False):
    """`fleet canary`: prove delivery end to end with a scratch background session of its own. Exit 0 when a
    message posted through the normal path is confirmed in the session's transcript; else 1 with one line of
    reason, and the user's inbox gets that line too."""
    name = "fleet-canary-%s" % uuid.uuid4().hex[:6]
    run = {"name": name, "steps": []}
    os.environ["FLEET_CONFIRM_DETACH"] = "0"  # the follow-up runs here, so its result is the canary's
    reason = None
    try:
        canary_steps(run, name)
    except FleetError as e:
        reason = " ".join(str(e).split())
    except Exception as e:  # noqa: BLE001 - whatever breaks, the canary must say so in one line
        reason = "%s: %s" % (type(e).__name__, " ".join(str(e).split()))
    finally:
        notes = canary_cleanup(run)
    if notes and not reason:
        reason = "the scratch session was not cleaned up: " + "; ".join(notes)
    res = {"ok": reason is None, "reason": reason or "", "name": name, "id": run.get("id"),
           "message": run.get("message"), "delivery": run.get("delivery"), "seconds": run.get("seconds"),
           "steps": run["steps"]}
    if reason:
        try:
            notify_user(db(), "fleet-canary", "fleet canary failed: %s" % reason)
        except sqlite3.Error:
            pass
    if as_json:
        print(json.dumps(res, indent=2))
    elif reason:
        print("fleet canary FAILED: %s" % reason, file=sys.stderr)
    else:
        print("fleet canary ok: message %d delivered and confirmed in the target's transcript in %.1fs"
              % (run["message"], run["seconds"]))
    return 0 if res["ok"] else 1


# ---------------------------------------------------------------- the page

UI_PORT = 8797
UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
UI_TTL = 3.0
THREADS_SHOWN = 30
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
         ".webp": "image/webp"}


def recent_threads(limit):
    """This store's last `limit` threads (by newest message), each with its messages."""
    con = db()
    ids = [r["thread"] for r in con.execute(
        "SELECT thread FROM messages GROUP BY thread ORDER BY MAX(id) DESC LIMIT ?", (limit,)).fetchall()]
    return [{"thread": th, "messages": [dict(r) for r in thread_rows(con, th)]} for th in ids]


def cmd_threads(limit):
    """Internal: `fleet _threads [N]`: this store's recent threads as JSON."""
    print(json.dumps(recent_threads(limit)))


def merge_threads(stores, limit):
    """stores: {machine: [thread dicts of that machine's store]}. A message sent across machines is stored on
    both; it is shown once, answered if either copy is. -> newest-first [{thread, updated, open, messages}]."""
    merged = {}
    for machine in sorted(stores):
        for t in stores[machine]:
            seen = merged.setdefault(t["thread"], {"keys": {}, "messages": []})
            for m in t["messages"]:
                own = (machine, m["id"])
                twin = (m["machine"], m["remote_id"]) if m["machine"] and m["remote_id"] else None
                kept = seen["keys"].get(own) or (seen["keys"].get(twin) if twin else None)
                if kept is not None:
                    kept["answered_at"] = kept["answered_at"] or m["answered_at"]
                    continue
                m = dict(m, store=machine)
                seen["messages"].append(m)
                seen["keys"][own] = m
                if twin:
                    seen["keys"][twin] = m
    out = []
    for th, v in merged.items():
        msgs = sorted(v["messages"], key=lambda m: (m["created_at"] or 0, m["id"]))
        out.append({"thread": th, "updated": msgs[-1]["created_at"], "messages": msgs,
                    "open": sum(1 for m in msgs if m["kind"] in ("ask", "tell") and m["answered_at"] is None)})
    out.sort(key=lambda t: -(t["updated"] or 0))
    return out[:limit]


def ui_threads():
    me = self_machine()
    stores = {me: recent_threads(THREADS_SHOWN)}
    bad = {}

    def one(machine):
        return run_remote_json(machine, ["_threads", str(THREADS_SHOWN)], timeout=30, kind=list)
    for machine, res in fan_out(sorted(other_machines()), one).items():
        if isinstance(res, RemoteError):
            bad[machine] = str(res)
        else:
            stores[machine] = res
    return {"threads": merge_threads(stores, THREADS_SHOWN), "notices": notices(bad)}


def notices(bad):
    return [{"machine": m, "text": unreachable_line(m, bad[m])} for m in sorted(bad)]


def ui_members():
    rows, bad, _ = all_members(True, always_machine=True)
    return {"members": rows, "notices": notices(bad), "machine": self_machine(), "home": os.path.expanduser("~")}


def ui_todos():
    me = self_machine()
    con = db()
    rows = [dict(r, machine=me) for r in todo_rows(con, True, live_member_names(con))]
    bad = {}

    def one(machine):
        return run_remote_json(machine, ["todo", "ls", "--json", "--all"], timeout=30, kind=list)
    for machine, res in fan_out(sorted(other_machines()), one).items():
        if isinstance(res, RemoteError):
            bad[machine] = str(res)
        else:
            rows += [dict(r, machine=machine) for r in res]
    return {"todos": rows, "notices": notices(bad), "machine": me}


class Cache:
    """One answer per endpoint, stale while it refreshes: a call answers at once with the endpoint's last answer
    and, when that is older than UI_TTL seconds, asks for a new one in the background, one at a time per endpoint.
    Only an endpoint with no answer yet (a fresh server, or right after `clear`) waits, and it waits alone: each
    endpoint has its own lock, so a slow one never holds a fast one."""

    def __init__(self, ttl=UI_TTL):
        self.ttl, self.lock, self.items, self.busy, self.keys = ttl, threading.Lock(), {}, set(), {}

    def _key_lock(self, key):
        with self.lock:
            return self.keys.setdefault(key, threading.Lock())

    def _fetch(self, key, fn):
        val = fn()
        with self.lock:
            self.items[key] = (time.time(), val)
        return val

    def _refresh(self, key, fn):
        try:
            self._fetch(key, fn)
        except Exception as e:  # noqa: B902 - a failed background refresh keeps the last answer
            log_line("ui: refreshing %s failed: %s" % (key, e))
        finally:
            with self.lock:
                self.busy.discard(key)

    def get(self, key, fn):
        if self.ttl <= 0:  # no cache: every call asks (the tests' servers)
            return fn()
        with self.lock:
            hit = self.items.get(key)
            start = bool(hit) and key not in self.busy and time.time() - hit[0] >= self.ttl
            if start:
                self.busy.add(key)
        if start:
            threading.Thread(target=self._refresh, args=(key, fn), daemon=True).start()
        if hit:
            return hit[1]
        with self._key_lock(key):  # callers with no answer yet share one fetch
            with self.lock:
                hit = self.items.get(key)
            return hit[1] if hit else self._fetch(key, fn)

    def clear(self):
        with self.lock:
            self.items.clear()


def ui_settings(port=None, host=None):
    try:
        with open(os.path.join(fleet_home(), "ui.json")) as f:
            conf = json.load(f)
    except (OSError, ValueError):
        conf = {}
    conf = conf if isinstance(conf, dict) else {}
    return (port if port is not None else int(conf.get("port") or UI_PORT),
            host or conf.get("host") or "127.0.0.1")


LOOPBACK = ("127.0.0.1", "::1", "localhost")
POST_MAX = 65536
COOKIE = "fleet_ui"


def ui_conf():
    try:
        with open(os.path.join(fleet_home(), "ui.json")) as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return {}
    return conf if isinstance(conf, dict) else {}


def shared_token():
    """The owner's one password for all their own services: the first line of ~/.config/shared-token
    (FLEET_SHARED_TOKEN_FILE moves it), or "" when there is none."""
    path = os.path.expanduser(os.environ.get("FLEET_SHARED_TOKEN_FILE") or "~/.config/shared-token")
    try:
        with open(path, encoding="utf-8") as f:
            return f.readline().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def ui_token():
    """The page's secret: `token` in $FLEET_HOME/ui.json when set, else the shared password (see
    shared_token), else one made on first use with secrets.token_urlsafe and written 0600 into ui.json,
    keeping its other keys (port, host, hosts)."""
    conf = ui_conf()
    tok = conf.get("token")
    if isinstance(tok, str) and len(tok) >= 20:
        return tok
    shared = shared_token()
    if shared:
        return shared
    conf["token"] = secrets.token_urlsafe(32)
    path = os.path.join(private_home(), "ui.json")
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(conf, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return conf["token"]


def sign_in_page(wrong):
    """The page's own sign-in form, shown at / until the browser holds the cookie. It posts the password
    to /login, which sets the same cookie the `fleet ui url` link does."""
    note = '<p class="bad">That password is not right.</p>' if wrong else ""
    return (SIGN_IN_HTML % note).encode()


SIGN_IN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Fleet: sign in</title>
<style>
:root{--bg:#eef0f4;--card:#fff;--text:#1a1d2d;--dim:#5d6275;--line:#d5d8e0;--accent:#0c8299;--bad:#c2333a}
@media (prefers-color-scheme: dark){:root{--bg:#14161d;--card:#1f222c;--text:#e8eaf0;--dim:#a2a7b8;--line:#343846;--accent:#3cc3da;--bad:#ff8087}}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);
color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:16px}
form{width:100%%;max-width:360px;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:28px;
box-shadow:0 12px 32px rgba(0,0,0,.12)}h1{margin:0 0 4px;font-size:22px}p{margin:0 0 18px;color:var(--dim)}
label{display:block;font-weight:600;margin-bottom:6px}input{width:100%%;font:inherit;padding:10px 12px;border-radius:9px;
border:1px solid var(--line);background:var(--bg);color:var(--text)}input:focus{outline:none;border-color:var(--accent);
box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 30%%,transparent)}button{margin-top:16px;width:100%%;font:inherit;
font-weight:650;padding:10px;border:0;border-radius:9px;background:var(--accent);color:#fff;cursor:pointer}
.bad{color:var(--bad);font-weight:600;margin:12px 0 0}
</style></head><body>
<form method="post" action="/login"><h1>Fleet</h1><p>Sign in once in this browser; it stays signed in for a year.</p>
<label for="pw">Password</label><input id="pw" name="password" type="password" autocomplete="current-password" autofocus required>
%s<button type="submit">Sign in</button></form></body></html>"""


def cookie_value(header, name=COOKIE):
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return ""


def request_token_ok(headers, token):
    """True when the request carries the page's token as a cookie or as `Authorization: Bearer`."""
    given = cookie_value(headers.get("Cookie"))
    auth = headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        given = auth[7:].strip()
    return bool(given) and hmac.compare_digest(given.encode(), token.encode())


def ui_url(port=None, host=None):
    """The link that opens the page signed in: /login?t=<token> sets the cookie and redirects to /. The https
    name is the first non-loopback entry of `hosts` in ui.json (a proxy's name); without one, the loopback
    address of the server."""
    tok = ui_token()
    conf = ui_conf()
    proxied = [h for h in (conf.get("hosts") or []) if isinstance(h, str) and h not in LOOPBACK]
    if proxied:
        return "https://%s/login?t=%s" % (proxied[0], tok)
    port, host = ui_settings(port, host)
    host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    return "http://%s:%d/login?t=%s" % ("[%s]" % host if ":" in host else host, port, tok)


def ui_hosts():
    """Host names the history API answers to: loopback names, plus any `hosts` in ui.json (a name a local reverse
    proxy forwards under)."""
    try:
        with open(os.path.join(fleet_home(), "ui.json")) as f:
            extra = json.load(f).get("hosts") or []
    except (OSError, ValueError, AttributeError):
        extra = []
    return set(LOOPBACK) | {h for h in extra if isinstance(h, str)}


def host_name(header):
    h = (header or "").strip().lower()
    if h.startswith("["):
        return h[1:h.find("]")] if "]" in h else ""
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def host_refusal(headers):
    """Why a request is refused for its Host (DNS rebinding makes a hostile page reach loopback under its own
    name), or None. Applies to every request, static files included."""
    host = headers.get("Host") or ""
    if host_name(host) not in ui_hosts():
        return "unknown Host %r; add it to \"hosts\" in ui.json if a proxy forwards under it" % host
    return None


def history_refusal(bound, headers, post):
    """Why the history API refuses this request, or None. History shows what people typed and its POSTs change
    the store, so: the server must listen on loopback; the Host must be a name of this machine (DNS rebinding
    makes a hostile page reach loopback under its own name); a POST must come from this page (Origin equal to
    Host, Sec-Fetch-Site not cross-site) and be JSON, which a cross-origin form cannot send."""
    if bound not in ("127.0.0.1", "::1"):
        return "history is served only when fleet ui listens on loopback (it listens on %s)" % bound
    host = headers.get("Host") or ""
    why = host_refusal(headers)
    if why:
        return why
    if post:
        origin = headers.get("Origin") or ""
        if urlparse(origin).netloc != host or urlparse(origin).scheme not in ("http", "https"):
            return "a write must come from the fleet page itself (Origin %r)" % origin
        if headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
            return "a write must come from the fleet page itself (Sec-Fetch-Site %s)" % headers.get("Sec-Fetch-Site")
        if not (headers.get("Content-Type") or "").lower().startswith("application/json"):
            return "a write must be application/json"
    return None


def ui_inbox():
    items, bad, lz = inbox_all(True)
    lungo = None
    if lz:
        lungo = {"ok": lz["ok"], "line": lungo_line(lz), "count": lz.get("count"), "as_of": lz.get("as_of"),
                 "read_at": lz["read_at"], "error": lz.get("error")}
    return {"items": items, "open": sum(1 for i in items if i["answered_at"] is None), "notices": notices(bad),
            "machine": self_machine(), "lungo": lungo}


# ---------------------------------------------------------------- tools inventory (fleet_tools.py)

TOOLS_TTL = 60  # seconds another machine's inventory is used before it is asked again, behind the answer
TOOLS_TIMEOUT = 45


def tools_ctx():
    """What this machine's scan reads. tools.json `scan_home` moves the home it reads (the tests' fake machines)."""
    conf = tools_conf()
    kw = {"fleet_home": fleet_home(), "machine": self_machine(), "conf": conf}
    if isinstance(conf.get("scan_home"), str) and conf["scan_home"]:
        kw["home"] = conf["scan_home"]
    elif env_dir():
        kw["env_dir"] = env_dir()
    return tools.Ctx(**kw)


def tools_conf():
    return tools.read_json(os.path.join(fleet_home(), "tools.json"))


def satellites():
    """Machines that machines.json marks `"satellite": true`: never asked, they have nothing of their own."""
    return sorted(m for m, e in machines_config().items() if isinstance(e, dict) and e.get("satellite") is True)


def tools_seen(machine, env=None):
    """seen/tools-<machine>.json: another machine's last inventory, read (env None) or written."""
    path = os.path.join(fleet_home(), "seen", "tools-%s.json" % re.sub(r"[^A-Za-z0-9_.-]", "_", machine))
    if env is None:
        doc = tools.read_json(path)
        return doc if isinstance(doc.get("items"), list) else None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(env, f)
    os.replace(tmp, path)
    return env


def tools_ask(machine):
    env = run_remote_json(machine, ["tools", "--json", "--local"], timeout=TOOLS_TIMEOUT, kind=dict, keys=("items",))
    env["as_of"] = env.get("as_of") or time.time()
    return tools_seen(machine, env)


class ToolsFeed:
    """Every machine's inventory, merged. This machine is scanned on each call (it takes milliseconds); another
    machine's last answer comes from seen/ and is asked again behind the answer once older than TOOLS_TTL, or at
    once when there is none or `fresh` is asked."""

    def __init__(self, ttl=TOOLS_TTL):
        self.ttl, self.lock, self.asking, self.failed = ttl, threading.Lock(), set(), {}

    def refresh(self, machine):
        try:
            tools_ask(machine)
            self.failed.pop(machine, None)
        except RemoteError as e:
            self.failed[machine] = str(e)
        finally:
            with self.lock:
                self.asking.discard(machine)

    def behind(self, machine):
        with self.lock:
            if machine in self.asking:
                return
            self.asking.add(machine)
        threading.Thread(target=self.refresh, args=(machine,), daemon=True).start()

    def get(self, fresh=False, local_only=False):
        me = self_machine()
        answers = {me: tools.scan(tools_ctx())}
        status = {me: {"status": "read", "as_of": answers[me]["as_of"], "reason": ""}}
        if local_only:
            return tools.merge(answers, status, tools_conf())
        sats = set(satellites())
        others = [m for m in sorted(other_machines()) if m not in sats]
        now = time.time()
        seen = {m: tools_seen(m) for m in others}
        ask_now = [m for m in others if fresh or seen[m] is None]
        got = fan_out(ask_now, tools_ask)
        for m in others:
            res = got.get(m)
            if isinstance(res, dict):
                answers[m] = res
                status[m] = {"status": "read", "as_of": res["as_of"], "reason": ""}
                continue
            if isinstance(res, RemoteError):
                self.failed[m] = str(res)
            env = seen[m]
            if env is None:
                status[m] = {"status": "unreachable", "as_of": None, "reason": self.failed.get(m) or "no answer"}
                continue
            answers[m] = env
            old = now - (env.get("as_of") or 0) > self.ttl
            if old and m not in ask_now:
                self.behind(m)
            why = self.failed.get(m) or ("being read again" if old else "")
            status[m] = {"status": "stale" if (old or m in self.failed) else "read", "as_of": env.get("as_of"),
                         "reason": why}
        for m in sorted(sats):
            status[m] = {"status": "satellite", "as_of": None, "reason": "a satellite with nothing of its own"}
        return tools.merge(answers, status, tools_conf())


TOOLS_FEED = ToolsFeed()


def tools_cmd(as_json=False, local=False):
    """`fleet tools`: the inventory of every machine (`--local`: this machine's scan, as another machine asks it)."""
    if local:
        env = tools.scan(tools_ctx())
        emit(json.dumps(env) if as_json else "\n".join(tools.text_lines(
            tools.merge({env["machine"]: env}, {env["machine"]: {"status": "read"}}, tools_conf()))))
        return
    env = TOOLS_FEED.get(fresh=True)
    emit(json.dumps(env) if as_json else "\n".join(tools.text_lines(env)))


# ---------------------------------------------------------------- skills tree (fleet_skills.py)

SKILLS_TTL = 120        # seconds another machine's tree is reused before the page asks it again
SKILLS_LOCAL_TTL = 15   # this machine's scan is kept this long (about a second of reading, 45 skills)
SKILLS_TIMEOUT = 60
SKILLS_ASK_TIMEOUT = 180


def skills_ctx():
    return skills.Ctx(fleet_home=fleet_home(), claude_bin=claude_bin(), machine=self_machine())


def skills_scan():
    """This machine's tree, with its last undoable change."""
    ctx = skills_ctx()
    env = skills.scan(ctx)
    env["last"] = skills_ctl.last_change(ctx)
    return env


def skills_ask(machine):
    env = run_remote_json(machine, ["_skills"], timeout=SKILLS_TIMEOUT, kind=dict, keys=("sources",))
    env["as_of"] = env.get("as_of") or time.time()
    return env


class SkillsFeed:
    """The Skills view's answer: this machine's tree and every other machine's, merged under a machine level. Each
    answer is kept for a while (nothing polls); `fresh` reads every machine again. A machine that does not answer
    is a notice, and its last answer, when there is one, is still shown."""

    def __init__(self, ttl=SKILLS_TTL, local_ttl=SKILLS_LOCAL_TTL):
        self.ttl, self.local_ttl, self.lock, self.got = ttl, local_ttl, threading.Lock(), {}

    def forget(self, machine):
        with self.lock:
            self.got.pop(machine, None)

    def get(self, fresh=False):
        me, now = self_machine(), time.time()
        with self.lock:
            mine = self.got.get(me)
        if fresh or not mine or now - mine[0] > self.local_ttl:
            mine = (now, skills_scan())
            with self.lock:
                self.got[me] = mine
        answers, bad = {me: mine[1]}, {}
        sats = set(satellites())
        others = [m for m in sorted(other_machines()) if m not in sats]
        with self.lock:
            old = {m: self.got.get(m) for m in others}
        ask_now = [m for m in others if fresh or not old[m] or now - old[m][0] > self.ttl]
        got = fan_out(ask_now, skills_ask)
        for m in others:
            res = got.get(m)
            if isinstance(res, dict):
                with self.lock:
                    self.got[m] = old[m] = (now, res)
            elif isinstance(res, RemoteError):
                bad[m] = str(res)
            if old[m]:
                answers[m] = old[m][1]
        return skills.merge(answers, notices(bad))


SKILLS_FEED = SkillsFeed()


def cmd_skills_op():
    """Internal: `fleet _skills_op`: one control op (JSON on stdin) for this machine's skills; prints the answer."""
    try:
        op = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        op = {}
    print(json.dumps(skills_ctl.run(skills_ctx(), op if isinstance(op, dict) else {})))


def cmd_skills():
    """Internal: `fleet _skills`: this machine's skills tree as JSON, as another machine asks it."""
    print(json.dumps(skills_scan()))


def skills_op(body):
    """A control op (preview, apply, undo, commit, file) for one machine: run here, or on the machine over ssh."""
    machine = body.get("machine")
    me = self_machine()
    op = {k: v for k, v in body.items() if k != "machine"}
    if machine == me:
        res = skills_ctl.run(skills_ctx(), op)
    elif machine in other_machines() and machine not in set(satellites()):
        try:
            res = run_remote_json(machine, ["_skills_op"], stdin=json.dumps(op), timeout=SKILLS_ASK_TIMEOUT, kind=dict)
        except RemoteError as e:
            return 502, {"error": "%s: %s" % (machine, str(e).splitlines()[-1] if str(e) else "failed")}
    else:
        return 400, {"error": "no such machine: %r" % machine}
    if op.get("op") in ("apply", "undo", "commit") and "error" not in res:
        SKILLS_FEED.forget(machine)
    return (400 if "error" in res else 200), res


def ui_skills_write(path, body):
    """The Skills view's one write: a question about a row, answered by one headless call with no tools. The row's
    place, text and the skill's description come from the page; nothing reads a file named by the request."""
    if path == "/api/skills/op":
        return skills_op(body)
    if path != "/api/skills/ask":
        return 404, {"error": "not found"}
    try:
        question = text_field(body, "question", limit=2000)
        where = body.get("path")
        if not isinstance(where, list) or not where or len(where) > 12 or not all(isinstance(x, str) and len(x) <= 300 for x in where):
            raise FleetError("fleet: path must be a short list of names.")
        text = text_field(body, "text", False, skills.ASK_ROW_LIMIT + 200) or ""
        desc = text_field(body, "description", False, 4000) or ""
        model = os.environ.get("FLEET_ASK_MODEL") or "sonnet"
        out = hist.headless(skills.ask_prompt(where, text, desc, question), model, SKILLS_ASK_TIMEOUT).strip()
        if not out:
            raise FleetError("fleet: the model gave no answer.")
        return 200, {"answer": out}
    except hist.HistoryError as e:
        return 400, {"error": str(e)}
    except FleetError as e:
        return 400, {"error": str(e).splitlines()[0] if str(e) else "failed"}


# ---------------------------------------------------------------- launch profiles (fleet_profiles.py)

PROFILE_TOOLS = prof.ToolCache(claude_bin)


def profile_config():
    return prof.Config(prof.settings(fleet_home()))


def profile_usage():
    """[(folder, sessions, last seen)]: the folders the profile view lists, from this machine's cache of the session
    index and from Claude Code's transcript folders. Profiles are per machine, so no other machine is asked."""
    by = {}
    for r in own_index_rows():
        if r["folder"]:
            n, last = by.get(r["folder"], (0, 0))
            by[r["folder"]] = (n + 1, max(last, r["last_seen"] or r["started"] or 0))
    recorded = [(folder, n, last or None) for folder, (n, last) in by.items()]
    return prof.merge_usage(recorded, prof.transcript_usage())


NOT_CONFIGURED = "fleet: profiles are not set up: write %s with at least \"roots\" (see fleet_profiles.py)."


def ui_profiles(refresh=False):
    return prof.read_config(profile_config(), PROFILE_TOOLS, profile_usage(), refresh)


def ui_profiles_write(path, body):
    """The profile view's writes. -> (status, json)."""
    cfg = profile_config()
    try:
        if not cfg.configured:
            raise prof.ProfileError(409, NOT_CONFIGURED % os.path.join(fleet_home(), "profiles.json"))
        if path == "/api/profiles/folder":
            profile = body.get("profile")
            if profile is not None and not isinstance(profile, str):
                raise prof.ProfileError(400, "profile must be a name or null")
            return 200, prof.set_folder_profile(cfg, profile_usage(), body.get("folder"), profile)
        if path == "/api/profiles/save":
            return 200, prof.save_profile(cfg, PROFILE_TOOLS, body)
    except prof.ProfileError as e:
        return e.status, {"error": str(e)}
    return 404, {"error": "not found"}


def profile_cmd(cmd, folder=None, name=None, as_json=False):
    """`fleet profile ls|show|set`."""
    cfg = profile_config()
    if not cfg.configured:
        raise FleetError(NOT_CONFIGURED % os.path.join(fleet_home(), "profiles.json"))
    label = lambda s: (s["profile"] or "custom file") if s["kind"] in ("here", "inherited") else (  # noqa: E731
        "custom file" if s["kind"] == "custom" else "none (the launcher's defaults)")
    where = lambda s: {"here": "set here", "inherited": "from %s" % s["from"], "none": "",  # noqa: E731
                       "custom": "hand-written"}[s["kind"]]
    if cmd == "ls":
        folders = prof.scan_folders(profile_usage())
        if as_json:
            print(json.dumps({"folders": folders, "profiles": prof.read_profiles(cfg)}, indent=2))
            return
        for f in folders:
            print("%-50s %-14s %s" % (f["display"], label(f["source"]), where(f["source"])))
        return
    path = os.path.abspath(os.path.expanduser(folder or "."))
    if cmd == "show":
        src = prof.resolve_source(path)
        p = next((x for x in prof.read_profiles(cfg) if x["name"] == src["profile"]), None)
        if as_json:
            print(json.dumps({"folder": path, "source": src, "profile": p}, indent=2))
            return
        print("%s runs %s%s" % (prof.tilde(path), label(src), (", " + where(src)) if where(src) else ""))
        if src["content"]:
            print(src["content"].rstrip())
        if p:
            print("kept in %s" % p["repo"])
            for d in p["pluginDirs"]:
                print("  plugin dir  %s" % d)
            for d in p["denied"]:
                print("  denied      %s" % d)
            for d in p["disabledPlugins"]:
                print("  plugin off  %s" % d)
        return
    if cmd == "set":
        try:
            res = prof.set_folder_profile(cfg, None, path, None if name == "inherit" else name, any_folder=True)
        except prof.ProfileError as e:
            raise FleetError("fleet: %s" % e)
        src = res["source"]
        print("%s now runs %s%s" % (prof.tilde(path), label(src), (", " + where(src)) if where(src) else ""))


OUT_LOCK = threading.Lock()


def captured(fn, *a, **k):
    """fn's result and what it printed. The CLI verbs print; the page wants the text."""
    with OUT_LOCK:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            res = fn(*a, **k)
    return res, buf.getvalue().strip()


def text_field(body, key, required=True, limit=20000):
    v = body.get(key)
    if v is None or v == "":
        if required:
            raise FleetError("fleet: %s is required." % key)
        return None
    if not isinstance(v, str) or len(v) > limit:
        raise FleetError("fleet: %s must be text of at most %d characters." % (key, limit))
    return v.strip() if required else v


def ui_page_write(path, body):
    """The page's writes outside the history. They act as the user. -> (status, json); FleetError is a 400."""
    try:
        if path == "/api/todos/add":
            tid, out = captured(todo_add, text_field(body, "title", limit=500), text_field(body, "ref", False, 500),
                                text_field(body, "notes", False), PETROS)
            return 200, {"id": tid, "output": out}
        if path == "/api/tell":
            kind = body.get("kind")
            if kind not in ("tell", "ask"):
                raise FleetError("fleet: kind is tell or ask.")
            th, out = captured(send, kind, text_field(body, "target", limit=200), text_field(body, "text"), PAGE)
            return 200, {"thread": th, "output": out}
        if path == "/api/inbox/answer":
            _, out = captured(reply, "answer", text_field(body, "ref", limit=40), text_field(body, "text"), PAGE)
            return 200, {"output": out}
        if path == "/api/inbox/dismiss":
            _, out = captured(dismiss, text_field(body, "ref", limit=40), PAGE)
            return 200, {"output": out}
        # stop and respawn call `claude` and wait for it, so they run outside `captured`: its lock is process-wide,
        # and holding it that long would stall every other write from the page (an answer, a tell, a to-do).
        if path == "/api/members/stop":
            tgt = text_field(body, "target", limit=200)
            res = control("stop", tgt)
            if res["action"] != "stopped":
                res["thread"], _ = captured(send, "tell", tgt, WRAP_UP_TELL, PAGE)
            return 200, res
        if path == "/api/members/respawn":
            return 200, control("respawn", text_field(body, "target", limit=200))
        if path == "/api/members/attach":
            return 200, control("attach", text_field(body, "target", limit=200))
    except FleetError as e:
        return 400, {"error": str(e).splitlines()[0] if str(e) else "failed"}
    return 404, {"error": "not found"}


def on_machine(machine, verb, key, quiet_fn):
    """Run an internal verb about `key` on `machine` (this one: in process)."""
    if machine == self_machine():
        return quiet_fn(key, quiet=True)
    try:
        return run_remote_json(machine, [verb, key], timeout=30, kind=dict)
    except RemoteError as e:
        raise FleetError("fleet: %s: %s" % (machine, str(e).splitlines()[-1] if str(e) else "failed"))


PROFILE_WRITES = ("/api/profiles/folder", "/api/profiles/save")
SKILLS_WRITES = ("/api/skills/ask", "/api/skills/op")
SKILLS_POST_MAX = 1024 * 1024   # a skill file the page edits is sent whole (up to 256 KB), more than once
PAGE_WRITES = ("/api/todos/add", "/api/tell", "/api/inbox/answer", "/api/inbox/dismiss", "/api/members/stop",
               "/api/members/respawn", "/api/members/attach")


def ui_machines():
    """Which machines have a screen to open a window on, for the page's Open targets."""
    me = self_machine()
    return {"self": me, "hub": hub_name(),
            "machines": {m: {"screen": screen_of(m)} for m in [me] + sorted(other_machines())}}


def make_ui_handler(cache, token):
    api = {"/api/members": ui_members, "/api/todos": ui_todos, "/api/threads": ui_threads,
           "/api/machines": ui_machines}
    writes = PAGE_WRITES + PROFILE_WRITES + SKILLS_WRITES + sapi.PAGE_POSTS
    guarded = ("/api/inbox", "/api/profiles", "/api/sessions", "/api/tools", "/api/skills")  # served only on loopback, like the writes
    feed = sapi.IndexFeed(cache.ttl)

    class Handler(BaseHTTPRequestHandler):
        server_version = "fleet-ui"
        timeout = 30  # a client that connects and says nothing must not hold a thread and a socket forever

        def log_message(self, *a):
            pass

        def send_body(self, code, ctype, data, extra=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, code, data):
            self.send_body(code, "application/json", json.dumps(data).encode())

        def refuse(self, post, strict=True):
            """403 for a request the page must not answer (Host, and for history and writes the loopback and
            Origin rules); 401 without the token. True when it answered."""
            why = history_refusal(self.server.server_address[0], self.headers, post) if strict \
                else host_refusal(self.headers)
            if why:
                self.send_json(403, {"error": why})
                return True
            if not request_token_ok(self.headers, token):
                if urlparse(self.path).path == "/":
                    self.send_body(401, "text/html; charset=utf-8", sign_in_page(False))
                    return True
                self.send_json(401, {"error": "not signed in: run `fleet ui url` on the machine that serves "
                                              "this page and open the link it prints"})
                return True
            return False

        def login(self, given=None):
            why = host_refusal(self.headers)
            if why:
                return self.send_json(403, {"error": why})
            form = given is not None
            if not form:
                given = (parse_qs(urlparse(self.path).query).get("t") or [""])[0]
            if not given or not hmac.compare_digest(given.encode(), token.encode()):
                if form:
                    time.sleep(1)  # a password typed from memory is short: make guessing slow
                    return self.send_body(401, "text/html; charset=utf-8", sign_in_page(True))
                return self.send_json(401, {"error": "wrong or missing token: run `fleet ui url` for a fresh link"})
            cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % (COOKIE, token)
            if (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https":
                cookie += "; Secure"  # only ever added, never trusted to loosen anything
            self.send_body(303, "text/plain", b"signed in", [("Location", "/"), ("Set-Cookie", cookie)])

        def service(self, method):
            """The hub's service routes (take, journal, chain, end-host, owner): fleet_index_http holds their
            guard (loopback, Host, a Bearer token, never the cookie)."""
            import fleet_index_http
            url = urlparse(self.path)
            routes = fleet_index_http.SERVICE_POSTS if method == "POST" else fleet_index_http.SERVICE_GETS
            if url.path not in routes:
                return False
            body = b""
            if method == "POST":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if not 0 <= n <= POST_MAX:
                    self.send_json(400, {"ok": False, "code": "bad-request", "error": "the body is too large"})
                    return True
                body = self.rfile.read(n)
            with sapi.HUB_LOCK:
                code, data = fleet_index_http.handle(method, url.path, parse_qs(url.query), body, self.headers,
                                                     self.server.server_address[0], token)
            self.send_json(code, data)
            return True

        def do_POST(self):
            with db_scope():
                if not self.service("POST"):
                    self.handle_post()

        def handle_post(self):
            path = urlparse(self.path).path
            if path == "/login":
                n = int(self.headers.get("Content-Length") or 0)
                fields = parse_qs(self.rfile.read(min(n, 4096)).decode("utf-8", "replace"))
                return self.login((fields.get("password") or [""])[0])
            if path not in writes:
                return self.send_json(404, {"error": "not found"})
            if self.refuse(True):
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > (SKILLS_POST_MAX if path in SKILLS_WRITES else POST_MAX):
                    raise ValueError("too large")
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("not an object")
            except ValueError as e:
                return self.send_json(400, {"error": "bad request: %s" % e})
            try:
                if path in PAGE_WRITES:
                    code, data = ui_page_write(path, body)
                    cache.clear()
                elif path in PROFILE_WRITES:
                    code, data = ui_profiles_write(path, body)
                elif path in SKILLS_WRITES:
                    code, data = ui_skills_write(path, body)
                else:
                    code, data = sapi.post(path, body, feed)
            except Exception as e:
                code, data = 500, {"error": str(e)}
            self.send_json(code, data)

        def do_GET(self):
            with db_scope():
                if not self.service("GET"):
                    self.handle_get()

        def handle_get(self):
            path = urlparse(self.path).path
            if path == "/login":
                return self.login()
            if self.refuse(False, strict=path in guarded):
                return
            if path in guarded:
                try:
                    if path == "/api/profiles":
                        refresh = (parse_qs(urlparse(self.path).query).get("refresh") or [""])[0] == "1"
                        return self.send_json(200, ui_profiles(refresh))
                    if path == "/api/tools":
                        fresh = (parse_qs(urlparse(self.path).query).get("fresh") or [""])[0] == "1"
                        return self.send_json(200, TOOLS_FEED.get(fresh=fresh))
                    if path == "/api/skills":
                        fresh = (parse_qs(urlparse(self.path).query).get("fresh") or [""])[0] == "1"
                        return self.send_json(200, SKILLS_FEED.get(fresh=fresh))
                    if path == "/api/sessions":
                        query = parse_qs(urlparse(self.path).query)
                        try:
                            query = dict(sapi.parse_query(query), fresh=(query.get("fresh") or [""])[0] == "1")
                        except ValueError as e:
                            return self.send_json(400, {"error": str(e)})
                        return self.send_json(200, feed.get(query, query.pop("fresh")))
                    data = cache.get(path, ui_inbox)
                    return self.send_json(200, data)
                except Exception as e:
                    return self.send_json(500, {"error": str(e)})
            if path in api:
                try:
                    data = cache.get(path, api[path])
                except Exception as e:  # a broken store is shown, never fatal
                    return self.send_json(500, {"error": str(e)})
                return self.send_json(200, data)
            if path.startswith("/api/"):
                return self.send_json(404, {"error": "not found"})
            name = "index.html" if path == "/" else path.lstrip("/")
            full = os.path.realpath(os.path.join(UI_DIR, name))
            ext = os.path.splitext(full)[1]
            if os.path.dirname(full) != os.path.realpath(UI_DIR) or ext not in TYPES or not os.path.isfile(full):
                return self.send_body(404, "text/plain", b"not found")
            with open(full, "rb") as f:
                self.send_body(200, TYPES[ext], f.read())

        do_HEAD = do_GET

    return Handler


def make_ui_server(port=None, host=None, ttl=UI_TTL):
    port, host = ui_settings(port, host)
    token = ui_token()
    srv = ThreadingHTTPServer((host, port), make_ui_handler(Cache(ttl), token))
    srv.daemon_threads = True
    srv.fleet_token = token
    return srv


def ui(port=None, host=None):
    remember_down()
    try:
        srv = make_ui_server(port, host)
    except OSError as e:
        raise FleetError("fleet: cannot listen on %s:%s (%s)." % (host or ui_settings()[1], port or ui_settings()[0], e))
    print("fleet ui on http://%s:%d/ (sign in with the link `fleet ui url` prints)" % srv.server_address[:2], flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def cmd_statusline(session_id):
    """`fleet statusline <session id>`: one JSON object for a status line, read-only and fast.
    {} when there is no store. Keys: members (live members here), name (this session's fleet name, or
    null), inbox (tells and asks to it not yet answered), knock (the newest of those arrived in the last
    two minutes), knock_from (its sender), waiting (its own asks not yet answered), todos (to-dos it holds),
    open_todos (unclaimed to-dos here), for_petros (unanswered items for the user on every machine and in Lungo, as the
    page's "For you" badge counts them: this machine's store read now, the others from seen/inbox-counts.json)."""
    path = os.path.join(fleet_home(), "fleet.db")
    if not os.path.exists(path):
        print("{}")
        return
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=1)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=500")
        out = statusline_object(con, session_id)
    except sqlite3.Error:  # a locked, old or damaged store: a status line shows nothing rather than an error
        print("{}")
        return
    print(json.dumps(out))


def statusline_object(con, session_id):

    def alive(pid):
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, TypeError, ValueError):
            return False

    rows = con.execute("SELECT session_id, name, pid FROM members WHERE left_at IS NULL").fetchall()
    live = [r for r in rows if alive(r["pid"])]
    me = next((r for r in live if r["session_id"] == session_id), None)
    out = {"members": len(live), "name": me["name"] if me else None,
           "open_todos": con.execute("SELECT count(*) FROM todos WHERE state='open'").fetchone()[0],
           "for_petros": con.execute("SELECT count(*) FROM messages WHERE recipient=? AND kind IN "
                                     "('ask','tell','notify') AND answered_at IS NULL", (PETROS,)).fetchone()[0]}
    if other_machines() or lungo_config() is not None:
        out["for_petros"] += others_for_petros()
    if me:
        inbox = con.execute("SELECT sender, created_at FROM messages WHERE recipient_session=? AND kind IN "
                            "('ask','tell') AND answered_at IS NULL ORDER BY created_at DESC",
                            (session_id,)).fetchall()
        out["inbox"] = len(inbox)
        out["knock"] = bool(inbox) and time.time() - (inbox[0]["created_at"] or 0) < 120
        out["knock_from"] = inbox[0]["sender"] if inbox else None
        out["waiting"] = con.execute("SELECT count(DISTINCT thread) FROM messages WHERE sender_session=? "
                                     "AND kind='ask' AND answered_at IS NULL", (session_id,)).fetchone()[0]
        out["todos"] = con.execute(
            "SELECT count(*) FROM todos WHERE state='claimed' AND COALESCE(claimed_conversation, claimed_session) IN"
            " (SELECT COALESCE(conversation, session_id) FROM members WHERE session_id=?)", (session_id,)).fetchone()[0]
    return out


# ---------------------------------------------------------------- cli

def main(argv=None):
    os.umask(0o077)  # anything this command creates is private to the user
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["session"]:  # the session index's own command line (fleet/docs/session-index.md, section 13)
        import fleet_index_cli
        return fleet_index_cli.main(argv[1:])
    p = argparse.ArgumentParser(prog="fleet", description="Claude Code sessions that talk to each other.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("join", help="register this session"); s.add_argument("name", nargs="?")
    sub.add_parser("leave", help="leave the fleet")
    sub.add_parser("name", help="name this session, in Claude Code and the fleet alike").add_argument("name", nargs="+")
    s = sub.add_parser("forget", help="delete this machine's members whose name matches a glob (live ones only with --live)")
    s.add_argument("patterns", nargs="+"); s.add_argument("--live", action="store_true")
    s = sub.add_parser("ls", help="list members"); s.add_argument("--json", action="store_true"); s.add_argument("--all", action="store_true")
    s.add_argument("--state", action="store_true", help="what each member is doing now, read live, with the time read")
    s.add_argument("--local", action="store_true", help="this machine only")
    as_help = "send as the user (only a session outside the fleet; also FLEET_AS=petros)"
    for k in ("tell", "ask"):
        s = sub.add_parser(k, help="%s a member, or * for all" % k)
        s.add_argument("target"); s.add_argument("text", nargs="+"); s.add_argument("--as", dest="as_name", help=as_help)
    s = sub.add_parser("notify", help="tell the user something (blocked, done, needs a decision)")
    s.add_argument("text", nargs="+")
    s = sub.add_parser("answer", help="answer an ask (as petros: any item of his inbox)")
    s.add_argument("msg_id"); s.add_argument("text", nargs="+"); s.add_argument("--as", dest="as_name", help=as_help)
    s = sub.add_parser("dismiss", help="clear an item of the user's inbox"); s.add_argument("msg_id")
    s.add_argument("--as", dest="as_name", help=as_help)
    s = sub.add_parser("inbox", help="the user's inbox, every machine")
    s.add_argument("--json", action="store_true"); s.add_argument("--all", action="store_true")
    s.add_argument("--local", action="store_true", help="this machine only")
    s = sub.add_parser("stop", help="stop a background member; ask an interactive one to leave")
    s.add_argument("target"); s.add_argument("--as", dest="as_name", help=as_help)
    sub.add_parser("respawn", help="start a dead or left member again in the background").add_argument("target")
    sub.add_parser("attach", help="print the command that steps into a member").add_argument("target")
    s = sub.add_parser("_control"); s.add_argument("verb"); s.add_argument("name")
    sub.add_parser("_confirm").add_argument("mid", type=int)
    s = sub.add_parser("canary", help="prove delivery end to end with a scratch session (for a daily schedule)")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("ack", help="acknowledge a tell"); s.add_argument("msg_id"); s.add_argument("text", nargs="*")
    s = sub.add_parser("wait", help="block until a thread is answered")
    s.add_argument("thread"); s.add_argument("--timeout", type=float, default=300)
    s = sub.add_parser("thread", help="show a thread"); s.add_argument("id"); s.add_argument("--json", action="store_true")
    s = sub.add_parser("spawn", help="start a background session that joins as <name>")
    s.add_argument("name"); s.add_argument("cwd"); s.add_argument("prompt", nargs="+"); s.add_argument("--json", action="store_true")
    s.add_argument("--on", metavar="MACHINE", help="start it on another machine")
    t = sub.add_parser("todo", help="the backlog").add_subparsers(dest="todo_cmd", required=True)
    s = t.add_parser("add"); s.add_argument("title"); s.add_argument("--ref"); s.add_argument("--notes")
    s.add_argument("--owner", help="the member it is meant for (name, name@machine, or petros)")
    s.add_argument("--after", help="the to-dos it waits on, e.g. 3,4")
    s = t.add_parser("set", help="change a to-do's owner or what it waits on (an empty value clears it)")
    s.add_argument("id", type=int); s.add_argument("--owner"); s.add_argument("--after")
    s = t.add_parser("ls"); s.add_argument("--json", action="store_true"); s.add_argument("--all", action="store_true")
    for k in ("claim", "done", "release"):
        s = t.add_parser(k); s.add_argument("id", type=int)
    s = t.add_parser("spawn"); s.add_argument("id", type=int); s.add_argument("--name"); s.add_argument("--cwd")
    s.add_argument("--on", metavar="MACHINE", help="start it on another machine")
    s = sub.add_parser("ui", help="serve the fleet page, or print its sign-in link"); s.add_argument("--port", type=int)
    s.add_argument("--host")
    s.add_argument("what", nargs="?", choices=["url", "token"],
                   help="`url`: print the sign-in link; `token`: the address and token as JSON, for a local server")
    sub.add_parser("_skills")
    sub.add_parser("_skills_op")
    sub.add_parser("_threads").add_argument("limit", type=int, nargs="?", default=30)
    sub.add_parser("_deliver"); sub.add_parser("_deliver-session"); sub.add_parser("_answer");
    sub.add_parser("_session-state").add_argument("session_id")
    sub.add_parser("_thread").add_argument("thread")
    sub.add_parser("statusline", help="one JSON line for a status line").add_argument("session_id")
    sub.add_parser("hook-join"); sub.add_parser("hook-leave"); sub.add_parser("hook-name")
    s = sub.add_parser("_rename-here"); s.add_argument("sid"); s.add_argument("name", nargs="+")
    h = sub.add_parser("history", help="this machine's sessions in the session index").add_subparsers(dest="history_cmd", required=True)
    s = h.add_parser("ls", help="list sessions, newest first")
    s.add_argument("--folder"); s.add_argument("--json", action="store_true")
    s = h.add_parser("show"); s.add_argument("id"); s.add_argument("--json", action="store_true")
    s = h.add_parser("rename"); s.add_argument("id"); s.add_argument("name", nargs="*")
    h.add_parser("delete", help="remove an ended session from the session index (never the transcript)").add_argument("id")
    h.add_parser("resume", help="print the command that resumes it").add_argument("id")
    s = h.add_parser("ask", help="answer a question from one transcript"); s.add_argument("id"); s.add_argument("question", nargs="+")
    s = h.add_parser("describe", help="describe sessions that have no description (headless calls)")
    s.add_argument("--limit", type=int, default=hist.DESCRIBE_LIMIT); s.add_argument("--folder", help="only sessions under this folder")
    s = h.add_parser("search", help="find a session by meaning"); s.add_argument("query", nargs="+"); s.add_argument("--json", action="store_true")
    s = sub.add_parser("sessions", help="every session on every machine with its live state; `open KEY` says how to land in one")
    s.add_argument("what", nargs="?", choices=["open", "observe"]); s.add_argument("key", nargs="?")
    s.add_argument("--to", help="open: where it should land, a machine or phone:<host> (default: the key's machine)")
    s.add_argument("--json", action="store_true"); s.add_argument("--local", action="store_true", help="this machine only")
    s.add_argument("--direct", action="store_true", help="accepted for older pickers: the list comes from the hub")
    s.add_argument("--limit", type=int, default=fs.LIMIT, help="rows per machine that are not live (default %d)" % fs.LIMIT)
    s.add_argument("--since", help="seen since: 14d, 6h, 30m or epoch seconds")
    s.add_argument("--kind", help="chat (default), job, worker, a comma list, or all")
    s.add_argument("--named", action="store_true", help="named sessions only (live ones always show)")
    s.add_argument("--machine", help="one machine only")
    s.add_argument("--find", help="words said anywhere in the conversation; each row gets `hit`, its matching line")
    s.add_argument("--account", help="one account only"); s.add_argument("--folder", help="this folder or under it")
    s.add_argument("--hidden", choices=["0", "1"],
                   help="1: also rows that are not real chats (tool-started, jobs, empty); 0: real chats only "
                        "(the default with --find)")
    s.add_argument("--id", help=argparse.SUPPRESS); s.add_argument("--mask-work", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--internal", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("_open-window").add_argument("key"); sub.add_parser("_force-stop").add_argument("key")
    s = sub.add_parser("tools", help="every skill, command, agent, MCP server, hook and output style, on every machine")
    s.add_argument("--json", action="store_true"); s.add_argument("--local", action="store_true", help="this machine only")
    pr = sub.add_parser("profile", help="which tools a folder's new sessions get").add_subparsers(dest="profile_cmd", required=True)
    pr.add_parser("ls", help="every folder sessions ran in, with its profile").add_argument("--json", action="store_true")
    s = pr.add_parser("show", help="a folder's profile and what it keeps"); s.add_argument("folder", nargs="?"); s.add_argument("--json", action="store_true")
    s = pr.add_parser("set", help="set a folder's profile, or inherit"); s.add_argument("folder"); s.add_argument("name")
    a = p.parse_args(argv)
    try:
        if a.cmd == "join": join(a.name)
        elif a.cmd == "leave": leave()
        elif a.cmd == "name": name_session(" ".join(a.name))
        elif a.cmd == "forget": forget(a.patterns, a.live)
        elif a.cmd == "ls": ls(a.json, a.all, a.local, a.state)
        elif a.cmd == "statusline": cmd_statusline(a.session_id)
        elif a.cmd in ("tell", "ask"): send(a.cmd, a.target, " ".join(a.text), a.as_name)
        elif a.cmd == "notify": notify(" ".join(a.text))
        elif a.cmd == "answer": reply("answer", a.msg_id, " ".join(a.text), a.as_name)
        elif a.cmd == "dismiss": dismiss(a.msg_id, a.as_name)
        elif a.cmd == "inbox": inbox(a.json, a.all, a.local)
        elif a.cmd == "stop": stop(a.target, a.as_name)
        elif a.cmd == "respawn": respawn(a.target)
        elif a.cmd == "attach": attach(a.target)
        elif a.cmd == "_control": cmd_control(a.verb, a.name)
        elif a.cmd == "_confirm": cmd_confirm(a.mid)
        elif a.cmd == "canary": return canary(a.json)
        elif a.cmd == "ack": reply("ack", a.msg_id, " ".join(a.text) or "ok")
        elif a.cmd == "wait": return wait(a.thread, a.timeout)
        elif a.cmd == "thread": thread(a.id, a.json)
        elif a.cmd == "spawn": spawn(a.name, a.cwd, " ".join(a.prompt), a.json, a.on)
        elif a.cmd == "todo":
            if a.todo_cmd == "add": todo_add(a.title, a.ref, a.notes, owner=a.owner, after=a.after)
            elif a.todo_cmd == "set": todo_set(a.id, a.owner, a.after)
            elif a.todo_cmd == "ls": todo_ls(a.json, a.all)
            elif a.todo_cmd == "claim": todo_claim(a.id)
            elif a.todo_cmd == "done": todo_done(a.id)
            elif a.todo_cmd == "release": todo_release(a.id)
            elif a.todo_cmd == "spawn": todo_spawn(a.id, a.name, a.cwd, a.on)
        elif a.cmd == "ui":
            if a.what == "url": print(ui_url(a.port, a.host))
            elif a.what == "token":
                port, _ = ui_settings(a.port, a.host)
                print(json.dumps({"url": "http://127.0.0.1:%d" % port, "token": ui_token()}))
            else: ui(a.port, a.host)
        elif a.cmd == "_threads": cmd_threads(a.limit)
        elif a.cmd == "_skills": cmd_skills()
        elif a.cmd == "_skills_op": cmd_skills_op()
        elif a.cmd == "_deliver": cmd_deliver()
        elif a.cmd == "_deliver-session": cmd_deliver_session()
        elif a.cmd == "_session-state": cmd_session_state(a.session_id)
        elif a.cmd == "_answer": cmd_answer()
        elif a.cmd == "_thread": cmd_thread(a.thread)
        elif a.cmd == "hook-join": return hook_join()
        elif a.cmd == "hook-leave": return hook_leave()
        elif a.cmd == "hook-name": return hook_name()
        elif a.cmd == "_rename-here": rename_here(a.sid, " ".join(a.name))
        elif a.cmd == "history":
            c = a.history_cmd
            if c == "ls": history_ls(a.folder, a.json)
            elif c == "show": history_show(a.id, a.json)
            elif c == "rename": history_rename(a.id, " ".join(a.name))
            elif c == "delete": history_delete(a.id)
            elif c == "resume": history_resume(a.id)
            elif c == "ask": history_ask(a.id, " ".join(a.question))
            elif c == "describe": history_describe(a.limit, a.folder)
            elif c == "search": history_search(" ".join(a.query), a.json)
        elif a.cmd == "sessions": return sessions_cmd(a)
        elif a.cmd == "_open-window": open_window(a.key)
        elif a.cmd == "_force-stop": force_stop(a.key)
        elif a.cmd == "tools": tools_cmd(a.json, a.local)
        elif a.cmd == "profile":
            profile_cmd(a.profile_cmd, getattr(a, "folder", None), getattr(a, "name", None), getattr(a, "json", False))
    except FleetError as e:
        print(e, file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.modules.setdefault("fleet", sys.modules[__name__])  # the modules that `import fleet` get this one
    code = main()
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        stdout_gone()
    sys.exit(code)
