"""What was said in a session, for search: read on the machine that holds the transcript.

Every machine sends the hub the text of its own sessions that may leave it (`sync`), as it grows: after a turn
ends (the recorder's Stop and SessionEnd entries) and, by hand, for every transcript (`fleet session sync-text
--all`). Only what a person asked and the text Claude answered is sent, never tool output. A session whose words
must stay on its machine (the work rule, section 7; an account no listed config folder holds, by the transcript's
`session-owner` record) sends only facts that are no words (`entrypoint`, `turns`, `work`), and its text is
searched where it is (`search_local`), when the hub asks, from its messages kept on this machine
(`index/local/<sid>.jsonl`, never sent anywhere). Contract: `fleet/docs/session-index.md`, section 19.
Stdlib only, Python 3.9+, no fleet imports.
"""
import calendar
import glob
import json
import os
import time

import fleet_history as hist
import fleet_index_cache as cache
import fleet_index_parse as parse
import fleet_work

STATE = "text.json"           # {sid: {"offset", "turns", "entrypoint", "size", "skip"}} under $FLEET_HOME/index
LOCAL = "local"               # $FLEET_HOME/index/local/<sid>.jsonl: the messages of a session whose words stay here
BATCH_CHARS = 600_000         # characters of text one batch to the hub carries
SEARCH_BUDGET = 8.0           # seconds a local search may take
SKIP_KINDS = ("job", "worker")


def claude_home():
    """The folder that holds this machine's Claude config folders (`FLEET_CLAUDE_HOME` for tests, else ~)."""
    return os.environ.get("FLEET_CLAUDE_HOME") or os.path.expanduser("~")


def _state_path(fleet_home):
    d = os.path.join(fleet_home, "index")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return os.path.join(d, STATE)


def load_state(fleet_home):
    try:
        with open(_state_path(fleet_home)) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(fleet_home, state):
    path = _state_path(fleet_home)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def local_path(fleet_home, sid):
    d = os.path.join(fleet_home, "index", LOCAL)
    os.makedirs(d, mode=0o700, exist_ok=True)
    return os.path.join(d, sid + ".jsonl")


def keep_local(fleet_home, sid, messages, replace):
    """Append (or with `replace`, write anew) the messages of a session whose words stay on this machine, so a
    search reads them instead of the whole transcript. The file never leaves the machine."""
    path = local_path(fleet_home, sid)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if replace else os.O_APPEND), 0o600)
    with os.fdopen(fd, "w") as f:
        for m in messages:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")


def read_local(fleet_home, sid):
    """The kept messages of a session whose words stay here, or None when there is no such file."""
    try:
        with open(os.path.join(fleet_home, "index", LOCAL, sid + ".jsonl")) as f:
            out = []
            for line in f:
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if isinstance(m, dict) and isinstance(m.get("text"), str):
                    out.append(m)
            return out
    except OSError:
        return None


def drop_local(fleet_home, keep):
    """Remove the kept messages of sessions whose transcript is gone (`keep`: the sids that still have one)."""
    d = os.path.join(fleet_home, "index", LOCAL)
    for name in os.listdir(d) if os.path.isdir(d) else []:
        if name.endswith(".jsonl") and name[:-len(".jsonl")] not in keep:
            try:
                os.unlink(os.path.join(d, name))
            except OSError:
                pass


# ---------------------------------------------------------------- reading

def _epoch(ts):
    if not isinstance(ts, str) or len(ts) < 19:
        return None
    try:
        return float(calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None


def messages_with(raw, words):
    """The messages of a transcript's bytes (`raw`, lower case is fine to pass) that may hold one of `words`: a
    line is parsed only when it holds one of the ASCII words (all lines when a word is not ASCII, which is compared
    folded later)."""
    quick = [w.encode("utf-8") for w in words] if all(w.isascii() for w in words) else None
    out = []
    for line in raw.splitlines():
        if quick is not None and not any(q in line.lower() for q in quick):
            continue
        if b'"user"' not in line and b'"assistant"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if hist.human_prompt(rec):
            text = parse._prompt_text(rec) or hist.human_prompt(rec)
            out.append({"role": "user", "text": text, "at": _epoch(rec.get("timestamp"))})
            continue
        said = parse._answer_text(rec)
        if said:
            out.append({"role": "assistant", "text": said, "at": _epoch(rec.get("timestamp"))})
    return out


def read_from(path, offset):
    """The messages, prompts and entry point in the whole lines of `path` from byte `offset` on (a last line still
    being written is left for the next read). -> {"messages": [{role, text, at}], "turns": n, "entrypoint": str or
    None, "cwd": str or None, "end": the offset after the last whole line}."""
    out = {"messages": [], "turns": 0, "entrypoint": None, "cwd": None, "end": offset}
    try:
        f = open(path, "rb")
    except OSError:
        return out
    with f:
        f.seek(offset)
        pos = offset
        for line in f:
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            if not line.strip() or (b'"user"' not in line and b'"assistant"' not in line):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            if out["cwd"] is None and isinstance(rec.get("cwd"), str):
                out["cwd"] = rec["cwd"]
            typed = hist.human_prompt(rec)
            if typed:
                out["turns"] += 1
                if out["entrypoint"] is None and isinstance(rec.get("entrypoint"), str):
                    out["entrypoint"] = rec["entrypoint"][:32]
                text = parse._prompt_text(rec) or typed
                out["messages"].append({"role": "user", "text": text, "at": _epoch(rec.get("timestamp"))})
                continue
            said = parse._answer_text(rec)
            if said:
                out["messages"].append({"role": "assistant", "text": said, "at": _epoch(rec.get("timestamp"))})
        out["end"] = pos
    return out


def transcripts(home=None):
    """{sid: path} of every transcript in this machine's Claude config folders, each file once (two config folders
    may share one transcript folder through a link)."""
    home = home or claude_home()
    out, seen = {}, set()
    for d in [os.path.join(home, ".claude", "projects")] + sorted(glob.glob(os.path.join(home, ".claude-*",
                                                                                      "projects"))):
        for path in glob.glob(os.path.join(glob.escape(d), "*", "*.jsonl")):
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            sid = os.path.basename(path)[:-len(".jsonl")]
            if parse.SID_RE.match(sid) and (sid not in out or os.path.getmtime(path) > os.path.getmtime(out[sid])):
                out[sid] = path
    return out


# ---------------------------------------------------------------- what may leave

def stays_here(fleet_home, sid, path, rules, cached=None, cwd=None):
    """Why a session's words must stay on this machine, or "" when its text may go to the hub: the cache holds it
    as work, the work rule says work (an account no listed folder holds, by the transcript's `session-owner`), or
    it is a background job of a work session."""
    cached = cached if cached is not None else (cache.read(fleet_home, sid) or {})
    if cached.get("work"):
        return "work"
    folder = cwd or cached.get("cwd")
    if fleet_work.is_work(folder, path, rules):
        return "work rule"
    if folder:
        import fleet_index_hook
        if fleet_index_hook.parent_is_work(fleet_home, folder):
            return "job of a work session"
    return ""


# ---------------------------------------------------------------- sending

def _item(fleet_home, sid, path, st, rules, known=None):
    """One `text_batch` item for a session, and the state it leaves when the hub takes it; None when nothing
    changed since the last send. `known` ({sid: {kind, work}}, the hub's rows of this machine) skips a transcript
    the index has no row of, or holds as a job or a worker, without reading it."""
    if known is not None:
        k = known.get(sid)
        if not k:
            return None, None
        if k.get("kind") in SKIP_KINDS:
            # a job's or a worker's text is not kept, but a work one the hub does not know as work is masked
            if k.get("work") or (st.get(sid) or {}).get("skip") == "work" \
                    or not stays_here(fleet_home, sid, path, rules, dict(k, **(cache.read(fleet_home, sid) or {}))):
                return None, None
            return {"sid": sid, "facts": {"work": True}}, dict(st.get(sid) or {}, skip="work")
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, None
    prev = st.get(sid) or {}
    unkept = prev.get("skip") == "work" and not os.path.exists(os.path.join(fleet_home, "index", LOCAL, sid + ".jsonl"))
    if unkept:
        prev = {}  # a session whose words stay here, synced before they were kept here: read it whole again
    if prev.get("size") == size and prev.get("offset", 0) >= size:
        return None, None
    offset = prev.get("offset", 0) if prev.get("offset", 0) <= size else 0
    replace = offset == 0
    got = read_from(path, offset)
    cached = dict((known or {}).get(sid) or {}, **(cache.read(fleet_home, sid) or {}))
    turns = (prev.get("turns", 0) if not replace else 0) + got["turns"]
    entry = prev.get("entrypoint") if not replace else None
    entry = entry or got["entrypoint"]
    cwd = cached.get("cwd") or got["cwd"] or prev.get("cwd")
    why = stays_here(fleet_home, sid, path, rules, cached, cwd)
    facts = {"turns": turns}
    if entry:
        facts["entrypoint"] = entry
    if why:
        facts["work"] = True
    item = {"sid": sid, "facts": facts}
    if why:
        keep_local(fleet_home, sid, got["messages"], replace)
    skip = prev.get("skip")
    if not why and cached.get("kind") not in SKIP_KINDS and skip != "kind":
        item["text"] = {"offset": offset, "end": got["end"], "replace": replace, "messages": got["messages"]}
    new = {"offset": got["end"], "turns": turns, "entrypoint": entry, "size": size, "cwd": cwd,
           "skip": "work" if why else skip}
    return item, new


def sync(fleet_home, machine, send, *, sids=None, every=False, home=None, rules=None, known=None):
    """Send the hub what changed in this machine's transcripts: `sids` (those sessions), or `every` transcript.
    `send(batch)` posts one `text_batch` and returns the hub's reply. -> {"sent", "applied", "refused", "batches"}.
    A session the hub has no row of is left for a later sync."""
    rules = rules or fleet_work.load_rules(fleet_home)
    found = transcripts(home)
    if sids is not None:
        paths = {s: found.get(s) or parse.find_transcript(s, home=home) for s in sids}
        paths = {s: p for s, p in paths.items() if p}
    elif every:
        paths = found
    else:
        return {"sent": 0, "applied": 0, "refused": 0, "batches": 0}
    st = load_state(fleet_home)
    report = {"sent": 0, "applied": 0, "refused": 0, "batches": 0}
    batch, pending, chars = [], {}, 0

    def flush_batch(batch, pending):
        if not batch:
            return
        reply = send({"machine": machine, "items": batch})
        report["batches"] += 1
        report["sent"] += len(batch)
        for res in reply.get("results") or []:
            sid = res.get("sid")
            if sid not in pending:
                continue
            out = res.get("outcome")
            if out in ("applied", "work-refused", "kind"):
                st[sid] = dict(pending[sid], skip=pending[sid].get("skip") or (out if out != "applied" else None))
                if out == "work-refused":
                    st[sid]["skip"] = "work"
                report["applied" if out == "applied" else "refused"] += 1
            elif out == "need":
                # the hub holds a different part (this machine lost its state, or the hub its copy): the next sync
                # sends the whole conversation again
                st[sid] = {"offset": 0, "size": None, "turns": 0}
            else:
                report["refused"] += 1
        save_state(fleet_home, st)

    if every:
        drop_local(fleet_home, set(found))
    for sid, path in sorted(paths.items()):
        item, new = _item(fleet_home, sid, path, st, rules, known)
        if item is None:
            continue
        if (new or {}).get("skip") == "work":
            st[sid] = new  # its messages are kept here already, whatever the hub answers
        n = sum(len(m["text"]) for m in (item.get("text") or {}).get("messages") or [])
        if batch and chars + n > BATCH_CHARS:
            flush_batch(batch, pending)
            batch, pending, chars = [], {}, 0
        batch.append(item)
        pending[sid] = new
        chars += n
    flush_batch(batch, pending)
    return report


# ---------------------------------------------------------------- searching what stays here

def search_local(fleet_home, q, *, home=None, limit=200, budget=SEARCH_BUDGET):
    """Search the sessions whose words stay on this machine for every word of `q`, in what was said: the ones the
    last sync found must stay (`skip: "work"` in text.json; a session syncs at the end of every turn), from the
    messages kept for them here (`keep_local`), else from the transcript.
    -> {"hits": [{sid, line, role, at, n}], "searched": n, "complete": bool}."""
    import fleet_index_store as store
    words = store.words_of(q)
    out = {"hits": [], "searched": 0, "complete": True}
    if not words:
        return out
    st = load_state(fleet_home)
    start = time.time()
    local = [s for s, v in st.items() if isinstance(v, dict) and v.get("skip") == "work"]
    found = transcripts(home) if local else {}
    paths = [(s, found[s]) for s in local if s in found]
    for sid, path in sorted(paths, key=lambda kv: -os.path.getmtime(kv[1])):
        if time.time() - start > budget:
            out["complete"] = False
            break
        out["searched"] += 1
        msgs = read_local(fleet_home, sid)
        if msgs is None:  # not kept yet: the transcript itself
            try:
                with open(path, "rb") as f:
                    raw = f.read()
            except OSError:
                continue
            low = raw.lower()
            if not all(w.encode("utf-8") in low for w in words if w.isascii()):
                continue  # a quick look first; a word with letters beyond ASCII is compared folded, below
            msgs = messages_with(raw, words)
        for m in msgs:
            m["fold"] = store.fold(m["text"])
        hold = [m for m in msgs if any(w in m["fold"] for w in words)]
        covered = {w for m in hold for w in words if w in m["fold"]}
        if covered != set(words):
            continue
        best = min(hold, key=lambda m: (-sum(1 for w in words if w in m["fold"]),
                                        0 if m["role"] == "user" else 1, m["at"] or 0))
        out["hits"].append({"sid": sid, "line": store.hit_line(best["text"], words), "role": best["role"],
                            "at": best["at"], "n": len(hold)})
        if len(out["hits"]) >= limit:
            out["complete"] = False
            break
    return out
