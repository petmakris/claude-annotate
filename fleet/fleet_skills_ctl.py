"""Skills control: switch plugins and skills on and off, set how a skill loads, edit a skill's files, on this machine.

Stdlib only, Python 3.9+, imports only fleet_skills and fleet_profiles. The Skills view posts a list of changes; the
server hands them to `run(ctx, op)` here, on the machine they are for (`fleet _skills_op` reads one JSON op on stdin
for another machine). Nothing is written before a `preview` the user has seen: `apply` takes that preview's token and
refuses when a file or setting has changed since.

What a change is (each is checked against a fresh scan, never against a path the page names):
  plugin       {kind, cfg, id, on}               `enabledPlugins[id]` in the account's settings.json (documented: user
                                                 scope, `<name>@inline` for a --plugin-dir folder).
  mode         {kind, cfg, skill, mode}          how one skill loads for an account: on, name (name only), typed (typed
                                                 only) or off. A skill outside a plugin is set with `skillOverrides` in
                                                 the account's settings.json; a skill of a plugin that is not
                                                 an installed copy is set by its frontmatter `disable-model-invocation`
                                                 (on or typed), which holds for every account. A plugin's skill cannot be
                                                 set by skillOverrides (documented, and `/context` shows it), so a skill of an
                                                 installed copy has no switch.
  description  {kind, skill, text}               the `description:` of a skill's SKILL.md.
  file         {kind, path, text, base}          one text file of a skill, replaced; `base` is the sha1 of what was read.
An installed plugin copy is read only: an update replaces it.

Accounts that share a settings.json (a symlink) are one account with `shared` names. Every settings change is also
kept in `$FLEET_HOME/settings-overrides.json`, which the env repo's claude/install applies after its shared settings,
so a switch survives the next install. `apply` records an undo entry (`$FLEET_HOME/skills-changes.json`, the newest 20,
0600): `undo` restores the last change when what it wrote is still there.
"""
import copy
import difflib
import hashlib
import json
import os
import re
import subprocess
import time

import fleet_skills as sk
import fleet_profiles as prof

TEXT_LIMIT = 256 * 1024
KEEP = 20
MODES = ("on", "name", "typed", "off")
KIND_CHANGES = ("plugin", "mode", "description", "file")
MAX_CHANGES = 60
DIFF_LINES = 300


class CtlError(Exception):
    pass


def sha(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- text edits

def split_front(text):
    """(frontmatter lines or None, rest) of a file that starts with `---`."""
    if not text.startswith("---"):
        return None, text
    lines = text.split("\n")
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return lines[1:i], "\n".join(lines[i:])
    return None, text


def join_front(front, rest):
    return "---\n" + "\n".join(front) + "\n" + rest


def key_span(front, key):
    """(start, end) of a key's lines in frontmatter: the key line and the indented lines under it."""
    for i, ln in enumerate(front):
        if re.match(r"^%s\s*:" % re.escape(key), ln):
            j = i + 1
            while j < len(front) and front[j][:1] in (" ", "\t"):
                j += 1
            return i, j
    return None


def set_typed(text, on):
    front, rest = split_front(text)
    if front is None:
        raise CtlError("SKILL.md has no frontmatter, so the page cannot set how it loads")
    span = key_span(front, sk.TYPED_ONLY)
    if on:
        line = "%s: true" % sk.TYPED_ONLY
        if span:
            front[span[0]:span[1]] = [line]
        else:
            front.append(line)
    elif span:
        del front[span[0]:span[1]]
    return join_front(front, rest)


def yaml_scalar(text):
    one = " ".join(text.split())
    plain = re.match(r"^[A-Za-z0-9(][^:#\n]*$", one) and not one.endswith(":") and ": " not in one and " #" not in one
    return one if plain else json.dumps(one, ensure_ascii=False)


def set_description(text, desc):
    front, rest = split_front(text)
    if front is None:
        raise CtlError("SKILL.md has no frontmatter, so it has no description to change")
    if not desc.strip():
        raise CtlError("a description cannot be empty")
    line = "description: " + yaml_scalar(desc)
    span = key_span(front, "description")
    if span:
        front[span[0]:span[1]] = [line]
    else:
        front.append(line)
    return join_front(front, rest)


def unified(before, after, name):
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), "before " + name, "after " + name,
                                      lineterm="", n=2))
    if len(lines) > DIFF_LINES:
        lines = lines[:DIFF_LINES] + ["[... %d more diff lines ...]" % (len(lines) - DIFF_LINES)]
    return "\n".join(lines)


# ---------------------------------------------------------------- files and git

def read_text_file(path):
    try:
        size = os.path.getsize(path)
        if size > TEXT_LIMIT:
            raise CtlError("the file is %d KB: the page edits files up to %d KB" % (size // 1024, TEXT_LIMIT // 1024))
        with open(path, "rb") as f:
            raw = f.read()
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CtlError("the file is not UTF-8 text")
    except OSError as e:
        raise CtlError("cannot read %s: %s" % (path, e))


def write_file(path, text):
    """Atomic; follows a symlink and keeps the mode."""
    real = os.path.realpath(path)
    tmp = "%s.fleet-%d" % (real, os.getpid())
    mode = os.stat(real).st_mode & 0o777 if os.path.exists(real) else 0o644
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, real)


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=30)
    if r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, args, r.stdout, r.stderr)
    return r.stdout


def repo_state(path):
    """{repo, branch, file (porcelain status of this file or ""), others [paths with other uncommitted changes]}, or {}
    when the file is not in a git work tree."""
    d = os.path.dirname(os.path.realpath(path))
    try:
        top = git(d, "rev-parse", "--show-toplevel").strip()
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(top))
        status = git(top, "status", "--porcelain", "--untracked-files=normal").splitlines()
        branch = git(top, "branch", "--show-current").strip()
    except (subprocess.SubprocessError, OSError):
        return {}
    mine, others = "", []
    for ln in status:
        p = ln[3:].split(" -> ")[-1].strip('"')
        if p == rel:
            mine = ln[:2].strip() or "?"
        else:
            others.append(p)
    return {"repo": top, "branch": branch or "(detached)", "file": mine, "others": others, "rel": rel}


# ---------------------------------------------------------------- the machine's state

class State:
    """A scan and the structures the changes are checked against."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.cfgs = sk.config_dirs(ctx)
        self.launches = sk.launch_list(ctx)
        self.sources = []
        for src in sk.discover(ctx):
            src["c"] = sk.skills_in(src["root"], ctx.tilde)
            if src["c"]:
                sk.writable_facts(ctx, src)
                self.sources.append(src)
        self.skills = {}
        self.files = {}
        for src in self.sources:
            for s in src["c"]:
                self.skills[s["path"]] = (src, s)
                for f in s["c"]:
                    self.files[f["path"]] = (src, s, f)

    def cfg(self, name):
        for c in self.cfgs:
            if c["name"] == name or name in c["shared"]:
                return c
        raise CtlError("no account %r on this machine" % name)

    def skill(self, path):
        if path not in self.skills:
            raise CtlError("no skill at %s" % path)
        return self.skills[path]

    def source_by_id(self, pid):
        for src in self.sources:
            if src["pid"] == pid and src["kind"] in (sk.KIND_PLUGIN, sk.KIND_PROFILE):
                return src
        raise CtlError("no plugin %r on this machine" % pid)

    def real(self, shown):
        return shown.replace("~", self.ctx.home, 1) if shown.startswith("~") else shown

    def totals(self):
        return sk.compute(self.sources, self.cfgs, self.launches)["totals"]


def overrides_path(ctx):
    return os.path.join(ctx.fleet_home or os.path.join(ctx.home, ".claude", "fleet"), "settings-overrides.json")


def journal_path(ctx):
    return os.path.join(ctx.fleet_home or os.path.join(ctx.home, ".claude", "fleet"), "skills-changes.json")


def load_journal(ctx):
    v = sk.read_json(journal_path(ctx)).get("entries")
    return v if isinstance(v, list) else []


def save_private(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp-%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- planning

def plan(ctx, changes, state=None):
    """Checks the changes and works out what each writes. Returns {items, file_ops, set_ops, totals_before,
    totals_after, warnings}. Raises CtlError for a change that cannot be made."""
    if not isinstance(changes, list) or not changes:
        raise CtlError("no change given")
    if len(changes) > MAX_CHANGES:
        raise CtlError("too many changes at once (%d)" % MAX_CHANGES)
    st = state or State(ctx)
    cost_before = st.totals()
    texts = {}      # real file -> [before, after]
    sets = {}       # (real settings, section, key) -> {before, after, cfg}
    items, warns = [], []

    def text_of(path):
        r = os.path.realpath(path)
        if r not in texts:
            t = read_text_file(r)
            texts[r] = [t, t]
        return texts[r]

    def set_setting(cfg, section, key, after):
        """after: a value, or None to remove the key."""
        k = (cfg["settings"], section, key)
        if cfg["bad"]:
            raise CtlError("%s: %s" % (cfg["name"], cfg["bad"]))
        cur = (cfg["plugins"] if section == "enabledPlugins" else cfg["overrides"])
        before = cur.get(key)
        if k in sets:
            before = sets[k]["before"]
        sets[k] = {"before": before, "after": after, "cfg": cfg["name"], "section": section, "key": key,
                   "settings": cfg["settings"]}
        # keep the in-memory view in step, so a later change in the list and the cost see this one
        if after is None:
            cur.pop(key, None)
        else:
            cur[key] = after

    def need_writable(src, what):
        if src["ro"]:
            raise CtlError("%s: %s" % (what, src["ro"]))

    for ch in changes:
        if not isinstance(ch, dict) or ch.get("kind") not in KIND_CHANGES:
            raise CtlError("unknown change")
        kind = ch["kind"]
        if kind == "plugin":
            cfg = st.cfg(str(ch.get("cfg")))
            src = st.source_by_id(str(ch.get("id")))
            on = ch.get("on")
            if not isinstance(on, bool):
                raise CtlError("on must be true or false")
            set_setting(cfg, "enabledPlugins", src["pid"], on)
            items.append({"label": "%s %s for %s" % (src["t"], "on" if on else "off", cfg["name"]), "kind": kind,
                          "machine": ctx.machine})
            if on and src["pinned"]:
                warns.append("%s is switched off by the launch profile %s, so its sessions keep it off."
                             % (src["t"], ", ".join(src["pinned"])))
            if cfg["shared"]:
                warns.append("%s shares its settings with %s." % (cfg["name"], ", ".join(cfg["shared"])))
        elif kind == "mode":
            cfg = st.cfg(str(ch.get("cfg")))
            src, s = st.skill(str(ch.get("skill")))
            mode = ch.get("mode")
            if mode not in MODES:
                raise CtlError("mode must be one of %s" % ", ".join(MODES))
            plug = src["kind"] in (sk.KIND_PLUGIN, sk.KIND_PROFILE)
            md = os.path.join(st.real(s["path"]), "SKILL.md")
            if plug:
                if mode not in ("on", "typed"):
                    raise CtlError("%s: a plugin's skill is either listed or typed only; to remove it turn the plugin off"
                                   % s["t"])
                need_writable(src, s["t"])
                t = text_of(md)
                t[1] = set_typed(t[1], mode == "typed")
                warns.append("%s is set in its SKILL.md, so it holds for every account on this machine." % s["t"])
            else:
                fm_typed = s["typed"]
                want_override = {"on": None, "name": "name-only", "typed": None if fm_typed else "user-invocable-only",
                                 "off": "off"}[mode]
                if fm_typed and mode in ("on", "name"):
                    need_writable(src, s["t"])
                    t = text_of(md)
                    t[1] = set_typed(t[1], False)
                    warns.append("%s is typed only in its SKILL.md: that line is removed, for every account." % s["t"])
                set_setting(cfg, "skillOverrides", s["t"], want_override)
            items.append({"label": "%s %s for %s" % (s["t"], {"on": "loads by itself", "name": "name only",
                          "typed": "typed only", "off": "off"}[mode], cfg["name"] if not plug else "this machine"),
                          "kind": kind, "machine": ctx.machine})
        elif kind == "description":
            src, s = st.skill(str(ch.get("skill")))
            need_writable(src, s["t"])
            text = ch.get("text")
            if not isinstance(text, str):
                raise CtlError("text must be a string")
            t = text_of(os.path.join(st.real(s["path"]), "SKILL.md"))
            t[1] = set_description(t[1], text)
            items.append({"label": "%s: description" % s["t"], "kind": kind, "machine": ctx.machine})
        else:
            path = str(ch.get("path"))
            if path not in st.files:
                raise CtlError("no file at %s in any skill" % path)
            src, s, f = st.files[path]
            need_writable(src, f["t"])
            text = ch.get("text")
            if not isinstance(text, str) or len(text.encode("utf-8")) > TEXT_LIMIT:
                raise CtlError("text must be a string up to %d KB" % (TEXT_LIMIT // 1024))
            t = text_of(st.real(path))
            if ch.get("base") != sha(t[0]):
                raise CtlError("%s changed since it was read: open it again" % path)
            t[1] = text
            items.append({"label": "%s: %s" % (s["t"], f["t"]), "kind": kind, "machine": ctx.machine})

    # the cost after: the same arithmetic as the scan, on the changed settings and the changed SKILL.md files
    for src, s in st.skills.values():
        md = os.path.realpath(os.path.join(st.real(s["path"]), "SKILL.md"))
        if md in texts and texts[md][0] != texts[md][1]:
            fm, _ = sk.parse_md(texts[md][1])
            s["x"], s["typed"] = fm.get("description", ""), sk.truthy(fm.get(sk.TYPED_ONLY, ""))
    cost_after = st.totals()
    cost = {}
    for c, row in cost_after.items():
        diff = {l: [cost_before[c][l], n] for l, n in row.items() if cost_before[c][l] != n}
        if diff:
            cost[c] = diff
    file_ops = []
    for path, (b, a) in texts.items():
        if a == b:
            continue
        shown = ctx.tilde(path)
        rs = repo_state(path)
        file_ops.append({"path": path, "shown": shown, "before": b, "after": a, "diff": unified(b, a, shown),
                         "repo": ctx.tilde(rs["repo"]) if rs else "", "branch": rs.get("branch", "") if rs else "",
                         "dirty": rs.get("file", "") if rs else "", "others": len(rs.get("others", [])) if rs else 0})
    set_ops = [v for v in sets.values() if v["before"] != v["after"]]
    by_file = {}
    for v in set_ops:
        by_file.setdefault(v["settings"], []).append(v)
    settings_diffs = []
    for path, vs in by_file.items():
        before = sk.read_json(path)
        after = copy.deepcopy(before)
        for v in vs:
            sec = after.setdefault(v["section"], {})
            if not isinstance(sec, dict):
                raise CtlError("%s: %s is not an object" % (ctx.tilde(path), v["section"]))
            if v["after"] is None:
                sec.pop(v["key"], None)
                if not sec and v["section"] == "skillOverrides":
                    after.pop("skillOverrides", None)
            else:
                sec[v["key"]] = v["after"]
        settings_diffs.append({"path": path, "shown": ctx.tilde(path),
                               "diff": unified(json.dumps(before, indent=2) + "\n", json.dumps(after, indent=2) + "\n",
                                               ctx.tilde(path))})
    if not file_ops and not set_ops:
        raise CtlError("nothing would change")
    token = sha(json.dumps({"f": [[o["path"], sha(o["before"]), sha(o["after"])] for o in file_ops],
                            "s": [[v["settings"], v["section"], v["key"], v["before"], v["after"]] for v in set_ops]},
                           sort_keys=True))
    return {"state": st, "items": items, "file_ops": file_ops, "set_ops": set_ops, "settings_diffs": settings_diffs,
            "warnings": list(dict.fromkeys(warns)), "cost": cost, "token": token,
            "totals": {c: cost_after[c] for c in cost_after}, "totals_before": cost_before}


def preview(ctx, changes):
    p = plan(ctx, changes)
    files = [{"path": o["shown"], "diff": o["diff"], "repo": o["repo"], "branch": o["branch"], "dirty": o["dirty"],
              "others": o["others"]} for o in p["file_ops"]]
    notes = []
    for o in p["file_ops"]:
        if o["dirty"]:
            notes.append("%s already has uncommitted changes in %s: your edit is added to them, and the page will not "
                         "commit this file." % (o["shown"], o["repo"]))
        if o["others"]:
            notes.append("%s has %d other uncommitted change%s that this save leaves alone."
                         % (o["repo"], o["others"], "" if o["others"] == 1 else "s"))
    return {"token": p["token"], "items": p["items"], "files": files,
            "settings": [{"path": d["shown"], "diff": d["diff"]} for d in p["settings_diffs"]],
            "cost": p["cost"], "warnings": p["warnings"] + notes, "machine": ctx.machine}


# ---------------------------------------------------------------- writing

def apply_setting(path, section, key, after):
    data = sk.read_json(path) if os.path.exists(path) else {}
    sec = data.get(section)
    if not isinstance(sec, dict):
        sec = data[section] = {}
    if after is None:
        sec.pop(key, None)
        if not sec and section == "skillOverrides":
            data.pop(section, None)
    else:
        sec[key] = after
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600
    tmp = "%s.fleet-%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_setting(path, section, key):
    sec = sk.read_json(path).get(section)
    return sec.get(key) if isinstance(sec, dict) else None


def recorded(ctx, settings, section, key):
    """[has, value] of what the overrides file holds for this key."""
    sec = (sk.read_json(overrides_path(ctx)).get(ctx.tilde(settings)) or {}).get(section) or {}
    return [key in sec, sec.get(key)]


def record_override(ctx, settings, section, key, after):
    """Keeps the choice where the env repo's install reads it, so the next install leaves it alone."""
    path = overrides_path(ctx)
    data = sk.read_json(path)
    ent = data.setdefault(ctx.tilde(settings), {})
    sec = ent.setdefault(section, {})
    if after is None:
        sec.pop(key, None)
    else:
        sec[key] = after
    if not sec:
        ent.pop(section, None)
    if not ent:
        data.pop(ctx.tilde(settings), None)
    save_private(path, data)


def apply(ctx, changes, token):
    p = plan(ctx, changes)
    if p["token"] != token:
        raise CtlError("something changed on disk since the preview: preview again")
    done_files, done_sets = [], []
    entry = {"id": "c%d" % int(time.time() * 1000), "at": time.time(), "machine": ctx.machine,
             "label": "; ".join(i["label"] for i in p["items"])[:300], "files": [], "sets": []}
    try:
        for o in p["file_ops"]:
            write_file(o["path"], o["after"])
            done_files.append(o)
        for v in p["set_ops"]:
            apply_setting(v["settings"], v["section"], v["key"], v["after"])
            done_sets.append(v)
    except OSError as e:
        for o in done_files:
            write_file(o["path"], o["before"])
        for v in done_sets:
            apply_setting(v["settings"], v["section"], v["key"], v["before"])
        raise CtlError("a write failed (%s); what was written has been put back" % e)
    for v in p["set_ops"]:
        v["rec"] = recorded(ctx, v["settings"], v["section"], v["key"])
        record_override(ctx, v["settings"], v["section"], v["key"], v["after"])
    confirmed = []
    for o in p["file_ops"]:
        ok = read_text_file(o["path"]) == o["after"]
        confirmed.append({"what": o["shown"], "ok": ok})
        entry["files"].append({"path": o["path"], "shown": o["shown"], "before": o["before"], "after_sha": sha(o["after"]),
                               "repo": o["repo"], "clean_before": not o["dirty"] and bool(o["repo"]), "committed": ""})
    for v in p["set_ops"]:
        ok = read_setting(v["settings"], v["section"], v["key"]) == v["after"]
        confirmed.append({"what": "%s: %s in %s" % (v["section"], v["key"], ctx.tilde(v["settings"])), "ok": ok})
        entry["sets"].append({k: v[k] for k in ("settings", "section", "key", "before", "after", "rec")})
    journal = (load_journal(ctx) + [entry])[-KEEP:]
    save_private(journal_path(ctx), {"entries": journal})
    return {"id": entry["id"], "confirmed": confirmed, "all_ok": all(c["ok"] for c in confirmed),
            "read_at": time.time(), "label": entry["label"]}


def last_change(ctx):
    """The newest change that can still be undone: {id, at, label, files: [{shown, repo, clean_before, committed}]}."""
    j = [e for e in load_journal(ctx) if not e.get("undone")]
    if not j:
        return None
    e = j[-1]
    return {"id": e["id"], "at": e["at"], "label": e["label"],
            "files": [{k: f.get(k) for k in ("shown", "repo", "clean_before", "committed")} for f in e["files"]],
            "sets": len(e["sets"])}


def undo(ctx, cid):
    journal = load_journal(ctx)
    live = [e for e in journal if not e.get("undone")]
    if not live or live[-1]["id"] != cid:
        raise CtlError("only the newest change can be undone")
    e = live[-1]
    for f in e["files"]:
        if sha(read_text_file(f["path"])) != f["after_sha"]:
            raise CtlError("%s was changed again after the page saved it; it is left as it is" % f["shown"])
    for v in e["sets"]:
        if read_setting(v["settings"], v["section"], v["key"]) != v["after"]:
            raise CtlError("%s: %s was changed again after the page saved it; it is left as it is"
                           % (ctx.tilde(v["settings"]), v["key"]))
    for f in e["files"]:
        write_file(f["path"], f["before"])
    for v in e["sets"]:
        apply_setting(v["settings"], v["section"], v["key"], v["before"])
        record_override(ctx, v["settings"], v["section"], v["key"], v["rec"][1] if v["rec"][0] else None)
    e["undone"] = time.time()
    save_private(journal_path(ctx), {"entries": journal})
    return {"id": cid, "label": e["label"], "read_at": time.time(),
            "confirmed": [{"what": f["shown"], "ok": sha(read_text_file(f["path"])) == sha(f["before"])} for f in e["files"]]
            + [{"what": "%s: %s" % (v["section"], v["key"]), "ok": read_setting(v["settings"], v["section"], v["key"]) == v["before"]}
               for v in e["sets"]]}


def single_line(msg):
    msg = (msg or "").strip()
    if not msg or "\n" in msg or "\r" in msg:
        raise CtlError("the commit message is one line")
    if len(msg) > 200:
        raise CtlError("the commit message is longer than 200 characters")
    return msg


def commit(ctx, cid, message, push=False):
    """Commits the files of one saved change that were clean before it, only those paths, and pushes when asked."""
    msg = single_line(message)
    journal = load_journal(ctx)
    e = next((x for x in journal if x["id"] == cid and not x.get("undone")), None)
    if not e:
        raise CtlError("no such change to commit")
    todo = {}
    for f in e["files"]:
        if f["repo"] and f["clean_before"] and not f.get("committed"):
            todo.setdefault(ctx_real(ctx, f["repo"]), []).append(f)
    if not todo:
        raise CtlError("nothing of this change can be committed by the page (its files are outside a git checkout, "
                       "already committed, or had other uncommitted changes)")
    done = []
    for repo, files in todo.items():
        paths = [os.path.relpath(f["path"], os.path.realpath(repo)) for f in files]
        try:
            prof._assert_can_commit(repo)
        except prof.ProfileError as ex:
            raise CtlError(str(ex))
        try:
            git(repo, "commit", "--only", "-q", "-m", msg, "--", *paths)
        except subprocess.CalledProcessError as ex:
            raise CtlError("not committed: %s" % (ex.stderr or ex.stdout or str(ex)).strip()[-400:])
        h = git(repo, "rev-parse", "--short", "HEAD").strip()
        res = {"repo": ctx.tilde(repo), "commit": h, "pushed": False, "push_error": ""}
        if push:
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_SSH_COMMAND="ssh -oBatchMode=yes")
            r = subprocess.run(["git", "-C", repo, "push", "-q"], capture_output=True, text=True, timeout=180, env=env,
                               stdin=subprocess.DEVNULL)
            res["pushed"] = r.returncode == 0
            res["push_error"] = "" if r.returncode == 0 else (r.stderr or r.stdout).strip()[-300:]
        for f in files:
            f["committed"] = h
        done.append(res)
    save_private(journal_path(ctx), {"entries": journal})
    return {"commits": done}


def ctx_real(ctx, shown):
    return shown.replace("~", ctx.home, 1) if shown.startswith("~") else shown


# ---------------------------------------------------------------- reading a file

def file_get(ctx, path):
    st = State(ctx)
    if path not in st.files:
        raise CtlError("no file at %s in any skill" % path)
    src, s, f = st.files[path]
    real = st.real(path)
    text = read_text_file(real)
    rs = repo_state(real)
    return {"path": path, "text": text, "base": sha(text), "ro": src["ro"], "repo": ctx.tilde(rs["repo"]) if rs else "",
            "branch": rs.get("branch", "") if rs else "", "dirty": rs.get("file", "") if rs else "",
            "others": len(rs.get("others", [])) if rs else 0}


def run(ctx, op):
    """One op from the page: {op: preview|apply|undo|commit|file, ...} -> a JSON-able answer. A refusal is
    {"error": text}."""
    try:
        name = op.get("op")
        if name == "preview":
            return preview(ctx, op.get("changes"))
        if name == "apply":
            return apply(ctx, op.get("changes"), str(op.get("token")))
        if name == "undo":
            return undo(ctx, str(op.get("id")))
        if name == "commit":
            return commit(ctx, str(op.get("id")), op.get("message"), bool(op.get("push")))
        if name == "file":
            return file_get(ctx, str(op.get("path")))
        raise CtlError("unknown op")
    except CtlError as e:
        return {"error": str(e)}
