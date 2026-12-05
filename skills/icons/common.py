"""What every part of the icons program shares: exit codes, the one error, the machine's config and paths.

Stdlib only and Python 3.9-clean: the read verbs must run with nothing installed (design 12).

The machine's settings are `~/.config/icons/config.json` (`ICONS_CONFIG` moves it), written by the
person's own installer, never by this public plugin: it names the home machine, the library folder, the
program path on home and the command that reads the Gemini key. Without the file this machine is its own
home and holds no key command.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sys
import tempfile

OK = 0
USAGE = 2
NOTHING = 3          # nothing found, no confident hit, a leftover `icon:` after embed
NO_LIBRARY = 4       # no library, or a schema or proto newer than this program
HOME_FAIL = 5        # home not reachable, worker down, no key, cap reached, draw running, refused account
PENDING = 6          # a request is filed and its answer is pending
BUDGET = 7           # embed would pass --budget
BUDGET_REFUSED = 8   # the budget refuses the draw: paused, blocked, unreadable, unpriced or the same draw running
NEEDS_YES = 9        # the draw needs a yes: nothing was filed, nothing was spent
NEEDS_PERSON = 10    # a raise, a resume or an extension needs a person at a terminal or on the page

SCHEMA = 1           # library.json schema this program reads
PROTO = 2            # request item protocol (design 8)
KIND = "icons"       # webcompanion kind and slug
SLUG = "icons"
STYLES = ("clay", "glossy")
LANGS = ("en", "el", "es", "fr", "it")
ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
REF_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*$")
REQUEST_RE = re.compile(r"^r-[0-9a-f]{4,8}$")
DEFAULTS = {
    "home": "local",
    "library": "~/projects/icons",
    "remote_cli": "",
    "remote_library": "~/projects/icons",
    "remote_state": "~/.local/state/icons",
    "key_command": "",
    # The budget's own numbers live in budget.json (budget.py). These keys change only by a hand edit of this file.
    "budget_ceiling": {"burst_images": 30, "day_images": 80, "day_usd": 6.0, "month_images": 600, "month_usd": 40.0},
    "source_ceiling": {"default": 80},
    "confirm_from": ["page", "mealy-admin", "billpod-admin"],
    "auto_approve_from": ["page", "mealy-admin", "billpod-admin"],
    "notify": {},
    "google": {},
    "unpushed_alert_hours": 24,
    "refuse_accounts": [],
    "accounts_file": "~/.config/env/claude-accounts",
    "lomem_repo": "~/projects/lomem",
    "lomem_ref": "petros/next",
    "library_remote": "",
    "link": "",
}


class IconsError(Exception):
    """A failure the CLI reports as one line on stderr and an exit code."""

    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def expand(path):
    return os.path.expanduser(os.path.expandvars(path)) if path else path


def config_path():
    return expand(os.environ.get("ICONS_CONFIG") or "~/.config/icons/config.json")


def config():
    """This machine's settings over the defaults. A broken file is a usage error, not a silent default."""
    cfg = dict(DEFAULTS)
    path = config_path()
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                given = json.load(f)
            for key in ("budget_ceiling", "source_ceiling"):
                if isinstance(given.get(key), dict):
                    given[key] = dict(DEFAULTS[key], **given[key])
            cfg.update(given)
        except (OSError, ValueError) as e:
            raise IconsError(USAGE, "cannot read %s: %s" % (path, e))
    return cfg


def is_home(cfg=None):
    return (cfg or config()).get("home", "local") in ("local", "", None)


def home_name(cfg=None):
    cfg = cfg or config()
    return "this machine" if is_home(cfg) else cfg["home"]


def state_dir():
    path = expand(os.environ.get("ICONS_STATE") or "~/.local/state/icons")
    os.makedirs(path, exist_ok=True)
    return path


def library_root(cfg=None):
    return expand(os.environ.get("ICON_LIBRARY") or (cfg or config())["library"])


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def stamp(t=None):
    return (t or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(text):
    """A UTC time written by this program (`...:03Z`) or by a browser's toISOString (`...:03.123Z`)."""
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ"):
        try:
            return datetime.datetime.strptime(text, fmt).replace(tzinfo=datetime.timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


def write_atomic(path, data, mode=0o644):
    """Write a file whole or not at all: a temp file in the same folder, then os.replace."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix="." + os.path.basename(path) + ".", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=False)


def config_dir():
    """The folder of config.json: the switch file `PAUSED` lives beside it."""
    return os.path.dirname(config_path())


def personal_accounts(cfg):
    """The account names this machine lists as personal (one per line; `default` and `#` lines skipped),
    or None when the machine keeps no such list."""
    path = expand(cfg.get("accounts_file") or "")
    if not path or not os.path.isfile(path):
        return None
    names = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            word = line.strip()
            if word and not word.startswith("#") and not word.startswith("default"):
                names.append(word.split()[0])
    return names


def refused_account(cfg=None, env=None):
    """Why this session may only read, or None (design 16.8).

    A session runs on the account of its Claude config folder (`CLAUDE_CONFIG_DIR`: `~/.claude` or
    `~/.claude-<name>`). A folder named in `refuse_accounts`, or a `.claude-<name>` folder whose name the
    machine's personal accounts file does not list, is a work account: home verbs are refused there and
    nothing is forwarded. Inside a session only the folder can be read: the launcher unsets
    `CLAUDE_START_ACCOUNT` before Claude starts.
    """
    cfg = cfg or config()
    env = os.environ if env is None else env
    folder = (env.get("CLAUDE_CONFIG_DIR") or "").rstrip("/")
    if not folder:
        return None
    base = os.path.basename(folder)
    refused = [os.path.basename(str(a).rstrip("/")) for a in cfg.get("refuse_accounts") or []]
    if base in refused or ("." + base.lstrip(".")) in ["." + r.lstrip(".") for r in refused]:
        return base
    if base == ".claude" or not base.startswith(".claude-"):
        return None
    listed = personal_accounts(cfg)
    if listed is None:
        return None
    return None if base[len(".claude-"):] in listed else base


def auto_approved(source, cfg=None):
    """True when requests from `source` start without a person pressing Draw: an exact name, never a pattern."""
    names = (cfg or config()).get("auto_approve_from") or []
    return bool(source) and source in names


def has_tty():
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def headless(env=None):
    """A run nobody watches: a detached job (design 16.9)."""
    env = os.environ if env is None else env
    return env.get("CLAUDE_LAUNCH_PROFILE") == "job"


def slug_of(name):
    """An id from an English name: lower-case Latin words joined by '-' ("Pocket watch" is `pocket-watch`).
    A name with no Latin word (a Greek subject) gives "" and Keep is blocked (design 9.5)."""
    import unicodedata

    text = unicodedata.normalize("NFD", name or "")
    text = "".join(c for c in text if not unicodedata.category(c).startswith("M")).lower()
    words = [w for w in re.split(r"[^a-z0-9]+", text) if w]
    # A word made only of non-Latin letters leaves nothing behind in the split above.
    return "-".join(words)[:48].strip("-")
