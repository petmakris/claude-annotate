"""End-to-end UI test of the fleet page, in Playwright's headless Chromium, against a scratch world.

Nothing here touches the real fleet store, the real env repository or the real ~/.claude: the server runs with
HOME and FLEET_HOME inside a scratch folder, a stub `claude`, and profiles kept in a scratch git repository with a
bare remote. Every check is printed as PASS or FAIL; the exit code is the number of failures.

    uv run --with playwright python tools/fleet_ui_e2e.py fleet

It needs Playwright's Chromium (`uv run --with playwright python -m playwright install chromium-headless-shell`).
It is not part of the pytest suite, which starts no browser. The scratch world and the screenshots go to a new
temp folder, printed at the end. FLEET_E2E_PORT picks the port (default 8901).
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request

from playwright.sync_api import sync_playwright, expect

FLEET = os.path.abspath(sys.argv[1])
OUT = tempfile.mkdtemp(prefix="fleet-e2e-")
BASE = os.path.join(OUT, "world")
HOME = os.path.join(BASE, "home")
FH = os.path.join(HOME, ".claude", "fleet")
PORT = int(os.environ.get("FLEET_E2E_PORT", "8901"))
TOKEN = "e2e-token-0123456789abcdefghij"
URL = "http://127.0.0.1:%d" % PORT
ENV_REPO = os.path.join(HOME, "projects", "env-repo")
PDIR = os.path.join(ENV_REPO, "claude", "profiles")
REMOTE = os.path.join(BASE, "remote.git")
FAILFLAG = os.path.join(BASE, "mcp-fail")
SHOTS = os.path.join(OUT, "shots")

STUB = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
open(os.path.join(%(base)r, "claude-calls.log"), "a").write(" ".join(a) + "\n")
if a[:2] == ["mcp", "list"]:
    if os.path.exists(%(flag)r):
        sys.stderr.write("cannot reach the servers\n"); sys.exit(1)
    print("Checking MCP server health...\n")
    print("github: npx -y github-server - ✓ Connected")
    print("claude.ai Mail Box: https://mail.example/mcp - ✓ Connected")
    print("notes: notes-server - ✓ Connected")
    sys.exit(0)
if a[:2] == ["agents", "--json"]:
    pid = int(open(os.path.join(%(base)r, "alive.pid")).read())  # a real sleeping process stands in for the session
    print(json.dumps([{"sessionId": "s-builder", "pid": pid, "name": "builder", "kind": "background", "state": "working", "status": "busy"}]))
    sys.exit(0)
if a[:3] == ["plugin", "list", "--json"]:
    sys.stdout.write(open(os.path.join(%(base)r, "plugins.json")).read())
    sys.exit(0)
if "-p" in a:
    prompt = sys.stdin.read()
    if "Row text:" in prompt:
        print("STUB SKILL ANSWER: it asks for the quartz check first.")
    elif "They are looking for" in prompt:
        print('[{"n": 1, "why": "it planned the export job"}]')
    elif "Question:" in prompt:
        print("STUB ANSWER: the session wrote an export plan.")
    else:
        print("A described session.")
    sys.exit(0)
sys.exit(0)
'''

results = []


AFTER_FAIL = []  # run after a failed check, so an open dialog does not fail the checks that follow


def check(name, fn):
    try:
        fn()
        results.append((name, True, ""))
        print("PASS  " + name, flush=True)
    except Exception as e:  # noqa: BLE001
        msg = " / ".join((str(e).strip().splitlines() or [repr(e)])[:12])[:1500]
        results.append((name, False, msg))
        print("FAIL  " + name + "\n      " + msg, flush=True)
        for fix in AFTER_FAIL:
            try:
                fix()
            except Exception:  # noqa: BLE001
                pass
        if os.environ.get("E2E_TRACE"):
            traceback.print_exc()


def git(cwd, *a):
    return subprocess.run(["git", "-C", cwd] + list(a), check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


# ---------------------------------------------------------------- the scratch world

shutil.rmtree(BASE, ignore_errors=True)
os.makedirs(FH, mode=0o700)
ENV = dict(os.environ, HOME=HOME, FLEET_HOME=FH, FLEET_SESSIONS_DIR=os.path.join(BASE, "sessions"),
           FLEET_CLAUDE_BIN=os.path.join(BASE, "bin", "claude"), FLEET_NO_RECORD="1",
           CLAUDE_SESSIONS_DIR=os.path.join(BASE, "registry"), FLEET_BACKUP_DIR=os.path.join(BASE, "backups"),
           FLEET_DESCRIBE_PAUSE="0",
           GIT_AUTHOR_NAME="E2E", GIT_AUTHOR_EMAIL="e2e@example.invalid", GIT_COMMITTER_NAME="E2E",
           GIT_COMMITTER_EMAIL="e2e@example.invalid", GIT_CONFIG_NOSYSTEM="1")
for k in ("FLEET_JOIN_NAME", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "FLEET_AS"):
    ENV.pop(k, None)
ENV["CLAUDE_CONFIG_DIR"] = os.path.join(HOME, ".claude")  # never the real account's folder
os.makedirs(os.path.join(BASE, "sessions"))
write(ENV["FLEET_CLAUDE_BIN"], STUB % {"base": BASE, "flag": FAILFLAG})
os.chmod(ENV["FLEET_CLAUDE_BIN"], 0o755)

write(os.path.join(PDIR, "work.args"), "# work\n--plugin-dir ~/projects/skills\n--plugin-dir ~/projects/kit\n"
      "--settings ~/projects/env-repo/claude/profiles/work.json\n")
write(os.path.join(PDIR, "work.json"), json.dumps({"permissions": {"deny": ["mcp__notes", "Bash(rm:*)"]}}, indent=2) + "\n")
write(os.path.join(PDIR, "bare.args"), "--plugin-dir ~/projects/skills\n--settings ~/projects/env-repo/claude/profiles/bare.json\n")
write(os.path.join(PDIR, "bare.json"), "{}\n")
subprocess.run(["git", "init", "-q", "-b", "main", ENV_REPO], check=True, env=ENV)
git(ENV_REPO, "add", "-A")
git(ENV_REPO, "commit", "-q", "-m", "init")
subprocess.run(["git", "init", "-q", "--bare", REMOTE], check=True, env=ENV)
git(ENV_REPO, "remote", "add", "origin", REMOTE)
git(ENV_REPO, "push", "-q", "-u", "origin", "main")

APP = os.path.join(HOME, "projects", "app")
LIB = os.path.join(HOME, "projects", "group", "lib")
CUSTOM = os.path.join(HOME, "projects", "custom")
for d in (APP, LIB, CUSTOM, os.path.join(HOME, "projects", "skills"), os.path.join(HOME, "projects", "kit")):
    os.makedirs(d, exist_ok=True)
write(os.path.join(HOME, "projects", "group", ".claude-launch"),
      "# Tools this tree gets: see ~/projects/env-repo/claude/profiles/bare.args\nprofile bare\n")
write(os.path.join(CUSTOM, ".claude-launch"), "--plugin-dir ~/projects/kit\n")
def make_skill(root, name, desc, body, typed=False):
    write(os.path.join(root, "skills", name, "SKILL.md"), "---\nname: %s\ndescription: %s\n%s---\n# %s\n%s" % (
        name, desc, "disable-model-invocation: true\n" if typed else "", name, body))


PLUG = os.path.join(HOME, ".claude", "plugins", "cache", "mk", "alpha", "1.0")
make_skill(PLUG, "export-guide", "Use when exporting billing data.",
           "## Steps\n- **Run the quartz check.** Always do it before exporting.\n- Write the file.\n\n"
           "| Flag | Meaning |\n|---|---|\n| `-n` | dry run |\n\n```sh\nexport --dry\n```\n")
write(os.path.join(PLUG, "skills", "export-guide", "reference.md"), "## Formats\n- csv is the default\n")
write(os.path.join(PLUG, "skills", "export-guide", "scripts", "run.sh"), "echo hi\n")
make_skill(PLUG, "typed-helper", "Only when typed.", "- A step.\n", typed=True)
make_skill(os.path.join(HOME, "projects", "skills"), "profile-skill", "From a profile folder.", "- **Profile rule.** Read me.\n")
make_skill(os.path.join(HOME, ".claude"), "own-skill", "The user's own.", "- **Own rule.** Mine.\n")
write(os.path.join(BASE, "plugins.json"), json.dumps([
    {"id": "alpha@mk", "version": "1.0", "scope": "user", "enabled": True, "installPath": PLUG},
    {"id": "dormant@mk", "version": "1.0", "scope": "user", "enabled": False,
     "installPath": os.path.join(HOME, ".claude", "plugins", "cache", "mk", "dormant", "1.0")}]))
make_skill(os.path.join(HOME, ".claude", "plugins", "cache", "mk", "dormant", "1.0"), "sleeper", "Off for now.", "- A step.\n")

write(os.path.join(HOME, ".claude", "settings.json"), json.dumps({"enabledPlugins": {"alpha@mk": True, "beta@mk": True}}))
write(os.path.join(FH, "profiles.json"), json.dumps({
    "roots": ["~/projects/env-repo"], "default_dirs": ["~/projects/skills", "~/projects/kit"],
    "locked": {"~/projects/skills": "your skills"}, "hidden": []}))
write(os.path.join(FH, "ui.json"), json.dumps({"token": TOKEN, "port": PORT}))
os.chmod(os.path.join(FH, "ui.json"), 0o600)

# the store, made by the CLI, then seeded with a member, a thread, an ask for the user and to-dos
subprocess.run([sys.executable, os.path.join(FLEET, "fleet.py"), "todo", "ls", "--json"], env=ENV, check=True, capture_output=True)
con = sqlite3.connect(os.path.join(FH, "fleet.db"))
now = time.time()
con.executemany("INSERT INTO members(session_id, name, host, cwd, joined_at, left_at) VALUES (?,?,?,?,?,?)", [
    ("s-builder", "builder", None, APP, now - 600, None),
    ("s-old", "reviewer", None, LIB, now - 7200, now - 3600)])
con.executemany("INSERT INTO messages(thread, kind, sender, recipient, body, in_reply_to, created_at, answered_at, delivery) "
                "VALUES (?,?,?,?,?,?,?,?,?)", [
    ("t0aa1", "ask", "builder", "reviewer", "Which branch has the export fix?", None, now - 3000, now - 2900, "confirmed"),
    ("t0aa1", "answer", "reviewer", "builder", "feature/export, rebased this morning.", 1, now - 2900, None, "confirmed"),
    ("t0bb2", "ask", "builder", "petros", "May I delete the old export table?", None, now - 120, None, None),
    ("t0cc3", "notify", "builder", "petros", "The nightly build is green again.", None, now - 60, None, None)])
con.executemany("INSERT INTO todos(title, ref, notes, created_by, state, claimed_by, created_at) VALUES (?,?,?,?,?,?,?)", [
    ("Write the export job", "docs/export.md", "after the schema lands", "builder", "open", None, now - 500),
    ("Review the schema", None, None, "builder", "claimed", "reviewer", now - 400),
    ("Old cleanup", None, None, "builder", "done", "builder", now - 9000)])
con.execute("UPDATE todos SET owner='builder', after='2' WHERE title='Write the export job'")
for i, (sid, cwd, name, prompt) in enumerate([
        ("aaaa1111-0000-0000-0000-000000000001", APP, "Export plan", "Plan the billing export"),
        ("aaaa1111-0000-0000-0000-000000000002", APP, None, "Fix the flaky test"),
        ("aaaa1111-0000-0000-0000-000000000003", LIB, "Lib refactor", "Split the parser"),
        ("aaaa1111-0000-0000-0000-000000000004", CUSTOM, "Custom thing", "Try the custom launcher"),
        ("aaaa1111-0000-0000-0000-000000000005", APP, "Throwaway", "A session to delete")]):
    # where Claude Code keeps a transcript, which ask and describe read, and this machine's cache of the index,
    # which Profiles counts folders from
    tp = os.path.join(HOME, ".claude", "projects", cwd.replace("/", "-"), sid + ".jsonl")
    write(tp, json.dumps({"type": "user", "cwd": cwd, "message": {"role": "user", "content": prompt}}) + "\n")
    write(os.path.join(FH, "index", "cache", sid + ".json"), json.dumps({
        "v": 1, "sid": sid, "conversation": sid, "owner": "here", "epoch": 1, "owner_since": now - 5000 + i,
        "name": name or "", "name_source": "custom" if name else "", "kind": "chat", "env": "prod", "machine": "here",
        "work": False, "superseded_by": None, "cwd": cwd, "first_prompt": prompt, "started": now - 5000 + i,
        "updated": now - 1000 + i, "ended": now - 1000 + i, "end_reason": "exit", "cached_at": now,
        "source": "local"}))
con.commit()
con.close()

# the session index, on this one machine: the five above (ended), the live member, a phone's chat and a work one
write(os.path.join(FH, "machines.json"), json.dumps({"self": "here", "screen": "macos"}))
write(os.path.join(FH, "work.json"), json.dumps({"accounts": ["me"], "profile_paths": [os.path.join(HOME, "work")],
                                                  "own_profiles": os.path.join(HOME, "profiles")}))
sys.path.insert(0, FLEET)
import fleet_index_store as store  # noqa: E402

hub = store.connect(os.path.join(FH, "index", "hub.db"))
SEQ = [0]


def index(sid, fields, ago, event="start"):
    SEQ[0] += 1
    r = store.apply_batch(hub, {"machine": "here", "entries": [{
        "v": 1, "machine": "here", "seq": SEQ[0], "as": "here", "sid": sid, "epoch_seen": 1, "event": event,
        "at": now - ago, "fields": fields}]}, hub="here", machines={"here"}, now=now - ago)
    assert r["results"][0]["outcome"] == "applied", r


def chat(sid, name, cwd, prompt, ago, ended=True, description=None):
    f = {"cwd": cwd, "first_prompt": prompt, "kind": "chat", "work": False}
    if name:
        f.update(name=name, name_source="custom")
    index(sid, f, ago)
    if description:
        index(sid, {"description": description, "work": False}, ago, "describe")
    if ended:
        index(sid, {"end_reason": "exit", "work": False}, ago, "end")


S = "aaaa1111-0000-0000-0000-00000000000%d"
chat(S % 1, "Export plan", APP, "Plan the billing export", 1000, description="Planned the billing export job.")
chat(S % 2, None, APP, "Fix the flaky test", 999)
chat(S % 3, "Lib refactor", LIB, "Split the parser", 998)
chat(S % 4, "Custom thing", CUSTOM, "Try the custom launcher", 997)
chat(S % 5, "Throwaway", APP, "A session to delete", 996)
chat("s-builder", "builder", APP, "Build the export", 30, ended=False)
chat("bbbb2222-0000-0000-0000-000000000001", "Kitchen plans from the phone, with a long name that is cut", APP,
     "Plan the kitchen", 500, ended=False)
store.take(hub, "bbbb2222-0000-0000-0000-000000000001", "phone:prod", 1, "here", hub="here", machines={"here"})
index("cccc3333-0000-0000-0000-000000000001", {"kind": "chat", "work": True, "name": "standup",
                                                 "name_source": "custom"}, 700)
hub.close()
# the machine's journal goes on from the numbers the seeding used
write(os.path.join(FH, "index", "journal.state.json"), json.dumps({"next_seq": SEQ[0] + 1, "acked_seq": SEQ[0]}))


def indexed(sid):
    c = store.connect(os.path.join(FH, "index", "hub.db"))
    try:
        return store.get_row(c, sid)
    finally:
        c.close()



# Lungo, the job runner: a command that prints a brief with one item that waits on the user
write(os.path.join(BASE, "brief.json"), json.dumps({"ok": True, "data": {
    "schema": "lungo.brief/1", "as_of": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - 300)),
    "counts": {"needs_petros": 1}, "jobs": [{"machine": "main", "name": "watch-check", "say": "The watch sync",
                                             "attention": "hands", "kind": "action", "step": "Plug the watch in."}]}}))
write(os.path.join(FH, "lungo.json"), json.dumps({"command": ["cat", os.path.join(BASE, "brief.json")]}))

sleeper = subprocess.Popen(["sleep", "3600"])
write(os.path.join(BASE, "alive.pid"), str(sleeper.pid))
server = subprocess.Popen([sys.executable, os.path.join(FLEET, "fleet.py"), "ui", "--port", str(PORT), "--host", "127.0.0.1"],
                          env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
for _ in range(50):
    try:
        urllib.request.urlopen(URL + "/login?t=" + TOKEN, timeout=1)
        break
    except Exception:  # noqa: BLE001
        time.sleep(0.2)


def db():
    c = sqlite3.connect(os.path.join(FH, "fleet.db"))
    c.row_factory = sqlite3.Row
    return c


def launch_file(d):
    p = os.path.join(d, ".claude-launch")
    return open(p).read() if os.path.exists(p) else None


# ---------------------------------------------------------------- the browser

os.makedirs(SHOTS, exist_ok=True)
console_errors = []
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()  # Playwright's own headless Chromium, never a Chrome app
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.set_default_timeout(8000)
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e) + " " + str(getattr(e, "stack", "") or "")[:300]))
        dialogs = []
        confirm_answer = {"accept": False}  # what the next confirm() is answered (never page.evaluate inside a dialog)

        def on_dialog(d):
            dialogs.append(d.message)
            d.accept() if confirm_answer["accept"] else d.dismiss()
        page.on("dialog", on_dialog)
        page.goto(URL + "/login?t=" + TOKEN)

        def view(name):
            page.click('#tabs button[data-view="%s"]' % name)
            expect(page.locator("#view-" + name)).to_be_visible()

        # ---- shell
        def shell():
            expect(page.locator("#tabs button")).to_have_count(6)
            expect(page.locator("#stamp")).to_contain_text("Live")
            expect(page.locator('#tabs button[data-view="foryou"] .badge')).to_have_text("3")
            assert page.title() == "(3) Fleet", page.title()
        check("App bar: six tabs, live status, the For you badge counts the open ask, the notice and Lungo's item", shell)

        # ---- Fleet view
        view("fleet")

        def members():
            rows = page.locator(".ml-row")
            expect(rows.nth(0)).to_contain_text("builder")
            expect(rows.nth(0).locator(".ml-status .pill")).to_have_text("alive")
            expect(rows.nth(0).locator(".ml-folder")).to_have_text("~/projects/app")
            expect(page.locator("#n-members .n")).to_have_text("1")  # the left member is not counted
            expect(page.locator("#n-members")).to_contain_text("1 alive")
            expect(page.locator(".ml-row.left")).not_to_be_visible()
            toggle = page.locator(".ml-left > summary")
            expect(toggle).to_have_text("Show 1 left")
            toggle.click()
            expect(page.locator(".ml-row.left .pill")).to_have_text("left")
            expect(toggle).to_have_text("Hide 1 left")
            page.wait_for_timeout(6000)  # one poll passes and keeps it open
            expect(page.locator(".ml-row.left")).to_be_visible()
            toggle.click()
            expect(page.locator(".ml-row.left")).not_to_be_visible()
        check("Members: alive first, home folder shown as ~, left members behind a Show N left toggle that survives a poll", members)

        def live_state():
            row = page.locator(".ml-row").nth(0)
            pill = row.locator(".ml-now .pill")
            expect(pill).to_have_text("busy")
            assert "Working on a turn" in pill.get_attribute("title"), pill.get_attribute("title")
            expect(row.locator(".ml-now .tag.free")).to_have_count(0)
            expect(page.locator("#n-members")).to_contain_text("state read")
            color = pill.evaluate("e => getComputedStyle(e).color")
            ok = page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--ok').trim()")
            print("      (busy pill color %s, --ok %s)" % (color, ok))
            assert color != "rgb(0, 0, 0)", color
        check("Members: each live member shows the status Claude Code reports, read when the page asked, and is not free while busy", live_state)

        def backlog_order():
            row = page.locator(".td-row", has_text="Write the export job")
            expect(row).to_contain_text("for builder")
            expect(row).to_contain_text("waits on #2")
        check("Backlog: a to-do shows its owner and the to-dos it waits on", backlog_order)

        def compose():
            row = page.locator(".ml-row").nth(0)
            row.get_by_role("button", name="Tell").click()
            box = page.locator(".compose textarea")
            expect(box).to_be_focused()
            box.fill("draft that must survive a refresh")
            page.wait_for_timeout(6000)  # one poll passes
            expect(page.locator(".compose textarea")).to_have_value("draft that must survive a refresh")
            page.get_by_role("button", name="Cancel").click()
            expect(page.locator(".compose")).to_have_count(0)
        check("Members: Tell opens a box under the row, a poll keeps the draft, Cancel closes it", compose)

        def stop_confirm():
            b = page.locator(".ml-row").nth(0).get_by_role("button", name="Stop")
            b.click()
            expect(page.locator(".ml-row").nth(0).get_by_role("button", name="Confirm stop")).to_be_visible()
            page.wait_for_timeout(4300)
            expect(page.locator(".ml-row").nth(0).get_by_role("button", name="Stop")).to_be_visible()
        check("Members: Stop asks for a second press and resets after 4 s without acting", stop_confirm)

        def todos():
            expect(page.locator(".td-row.open")).to_have_count(1)
            expect(page.locator(".td-row.claimed")).to_contain_text("reviewer")
            page.fill("#todo-title", "E2E to-do from the page")
            page.fill("#todo-ref", "notes/e2e.md")
            page.click("#todo-form button[type=submit]")
            expect(page.locator("#todo-msg")).to_contain_text("Added to-do")
            expect(page.locator(".td-row.open")).to_have_count(2)
            r = db().execute("SELECT * FROM todos WHERE title='E2E to-do from the page'").fetchone()
            assert r and r["created_by"] == "petros" and r["ref"] == "notes/e2e.md", dict(r) if r else None
            expect(page.locator("#todo-title")).to_have_value("")
        check("Backlog: grouped by state; Add to-do stores it as the user and lists it", todos)

        def toast_fades():
            expect(page.locator("#todo-msg")).to_be_hidden(timeout=8000)
        check("Notices: a success notice fades by itself", toast_fades)

        def tell_send():
            row = page.locator(".ml-row").nth(0)
            row.get_by_role("button", name="Tell").click()
            page.locator(".compose textarea").fill("E2E: please run the tests")
            page.get_by_role("button", name="Send instruction").click()
            expect(page.locator("#m-msg")).to_contain_text("Not delivered to builder", timeout=20000)
            expect(page.locator("#m-msg")).to_have_class("h-msg toast bad on")
            r = db().execute("SELECT recipient, body, delivery FROM messages WHERE body LIKE 'E2E: please%'").fetchone()
            assert r and r["recipient"] == "builder", dict(r) if r else None
            print("      (delivery to a member with no socket: %s; page said: %s)" % (r["delivery"], page.inner_text("#m-msg")[:160]))
        check("Members: Send instruction stores the tell as the user and the page reports the outcome", tell_send)

        def respawn():
            page.locator(".ml-left > summary").click()
            row = page.locator(".ml-row.left")
            row.get_by_role("button", name="Respawn").click()
            row.get_by_role("button", name="Confirm respawn").click()
            expect(page.locator("#m-msg")).to_contain_text("reviewer", timeout=40000)
            calls = open(os.path.join(BASE, "claude-calls.log")).read()
            assert "respawn" in calls or "--resume" in calls, calls[-300:]
            print("      (page said: %s)" % page.inner_text("#m-msg")[:160])
        check("Members: Respawn needs a second press, runs claude, and reports what happened", respawn)

        def backlog_notes():
            row = page.locator(".td-row", has_text="Write the export job")
            notes = row.locator(".td-notes")
            expect(notes.locator("summary")).to_have_text("Notes")
            assert not notes.evaluate("d => d.open"), "notes start closed"
            notes.locator("summary").click()
            assert notes.evaluate("d => d.open"), "a click opens the notes"
            expect(page.locator("#threads")).to_have_count(0)
        check("Backlog: a to-do shows its title, its notes behind a Notes toggle; no threads panel", backlog_notes)

        # ---- For you
        view("foryou")

        def lungo():
            expect(page.locator(".fy-source")).to_contain_text("Lungo, as of")
            expect(page.locator(".fy-source")).to_contain_text("1 needs you")
            item = page.locator(".fy-item.k-lungo")
            expect(item).to_contain_text("The watch sync")
            expect(item).to_contain_text("Plug the watch in.")
            expect(item).to_contain_text("Act on it in Lungo")
            expect(item.locator("textarea")).to_have_count(0)
            expect(item.get_by_role("button")).to_have_count(0)
        check("For you: Lungo's item is listed read-only, with a line saying when Lungo wrote it", lungo)

        def dismiss():
            item = page.locator(".fy-item", has_text="nightly build")
            item.get_by_role("button", name="Dismiss").click()
            expect(page.locator("#fy-msg")).to_contain_text("Dismissed")
            expect(page.locator(".fy-item:not(.done)", has_text="nightly build")).to_have_count(0)
            r = db().execute("SELECT answered_at FROM messages WHERE thread='t0cc3'").fetchone()
            assert r["answered_at"], "notice not cleared"
        check("For you: Dismiss clears a notice", dismiss)

        def foryou():
            item = page.locator(".fy-item", has_text="May I delete")
            expect(item).to_contain_text("May I delete the old export table?")
            item.locator("textarea").fill("Yes, after the backup.")
            item.get_by_role("button", name="Answer").click()
            expect(page.locator("#fy-msg")).to_contain_text("Answered")
            expect(page.locator(".fy-item:not(.done)", has_text="May I delete")).to_have_count(0)
            expect(page.locator(".fy > .fy-item:not(.done)")).to_have_count(1)  # only Lungo's item is left
            r = db().execute("SELECT answered_at FROM messages WHERE thread='t0bb2' AND kind='ask'").fetchone()
            assert r["answered_at"], "ask not marked answered"
            reply = db().execute("SELECT body FROM messages WHERE thread='t0bb2' AND kind='answer'").fetchone()
            assert reply and reply["body"] == "Yes, after the backup.", reply
            expect(page.locator('#tabs button[data-view="foryou"] .badge')).to_have_text("1")
        check("For you: answering stores the reply, clears the item, and the badge counts only Lungo's item", foryou)

        # ---- History
        view("sessions")

        def shut():  # a check that failed with the card open must not block the ones after it
            page.evaluate("() => { const d = document.getElementById('s-card'); if (d.open) d.close(); }")
        srow = lambda text: page.locator("#s-rows .s-row:not(.s-head)", has_text=text)  # noqa: E731
        every = page.locator("#s-rows .s-row:not(.s-head)")
        LAYOUT = """() => [...document.querySelectorAll('#s-rows .s-row:not(.s-head)')].map(r =>
          [...r.children].filter(c => getComputedStyle(c).display !== 'none').map(c => Math.round(c.getBoundingClientRect().x)).join(','))"""
        BUTTONS = """() => [...document.querySelectorAll('#s-rows .s-row:not(.s-head)')].map(r =>
          [...r.querySelectorAll('.s-btn')].filter(b => b.getBoundingClientRect().width > 0).map(b => Math.round(b.getBoundingClientRect().x)).join(','))"""

        def slist():
            expect(every).to_have_count(8)
            expect(page.locator('#tabs button[data-view="history"]')).to_have_count(0)
            expect(page.locator('#tabs button[data-view="profiles"]')).to_have_text("Profiles on here")
            for key, want in (("cells", LAYOUT), ("buttons", BUTTONS)):
                got = page.evaluate(want)
                print("      (1440 px %s, left edges per row: %s)" % (key, sorted(set(got))))
                assert len(set(got)) == 1, got
            words = page.evaluate("() => [...document.querySelectorAll('#s-rows .s-row:not(.s-head) .s-btn .w')].map(w => getComputedStyle(w).display)")
            assert words and "none" not in words, "wide: icon and word"
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 0, over
            expect(srow("Kitchen plans").locator('[data-col="owner"]')).to_have_text("phone")
            expect(srow("builder").locator('[data-col="held"]')).to_have_text("–")
            page.screenshot(path=os.path.join(SHOTS, "sessions-1440.png"), full_page=True)
        check("Sessions: one row per session at 1440 px, columns and buttons aligned, icon and word, no History tab", slist)

        def sfilter():
            page.fill("#s-q", "lib refactor")
            expect(every).to_have_count(1)
            page.fill("#s-q", "")
            expect(every).to_have_count(8)
        check("Sessions: the filter box narrows the list as you type", sfilter)

        def sdays():
            expect(page.locator("#s-rows .s-day").first).to_contain_text("Today")
            times = page.evaluate("() => [...document.querySelectorAll('#s-rows .s-row:not(.s-head) [data-col=seen]')].map(c => c.textContent)")
            assert times and all(re.fullmatch(r"\d\d:\d\d", t) for t in times), times
            sw = page.locator("#s-menus .fx-hid .tgl")
            expect(sw).to_have_attribute("aria-checked", "false")
            sw.click()
            expect(page.locator("#s-menus .fx-hid .tgl")).to_have_attribute("aria-checked", "true")
            page.locator("#s-menus .fx-hid .tgl").click()
            expect(page.locator("#s-menus .fx-hid .tgl")).to_have_attribute("aria-checked", "false")
            expect(every).to_have_count(8)
        check("Sessions: rows under day headings with their time, and the hidden switch turns on and off", sdays)

        def sfind():
            page.fill("#s-q", "billing")
            expect(page.locator("#s-found")).to_contain_text("said", timeout=20000)
            expect(page.locator("#s-rows .s-hit mark").first).to_have_text(re.compile("billing", re.I))
            srow("Export plan").locator('[data-col="name"]').click()
            card = page.locator("#s-card")
            expect(card.locator(".s-left")).to_contain_text("ended")
            expect(card).to_contain_text("First ask")
            expect(card.locator(".s-hit mark").first).to_have_text(re.compile("billing", re.I))
            page.screenshot(path=os.path.join(SHOTS, "sessions-find-card-1440.png"))
            card.get_by_role("button", name="Close").click()
            page.fill("#s-q", "")
            expect(every).to_have_count(8)
        check("Sessions: the box searches what was said, each hit shows its line, the card shows it with the first ask", sfind)

        def srename():
            expect(srow("Fix the flaky test").get_by_role("button", name="Rename")).to_have_count(0)  # a row keeps only Open
            srow("Fix the flaky test").locator('[data-col="name"]').click()
            page.locator("#s-card").get_by_role("button", name="Rename").click()
            inp = page.locator("#s-card .s-rename")
            expect(inp).to_be_focused()
            inp.fill("Flaky test hunt")
            inp.press("Enter")
            expect(srow("Flaky test hunt")).to_have_count(1, timeout=20000)
            page.locator("#s-card").get_by_role("button", name="Close").click()
            r = indexed(S % 2)
            assert (r["name"], r["name_source"]) == ("Flaky test hunt", "manual"), r
        check("Sessions: a row keeps only Open; Rename in the card, Enter saves it to the index", srename)

        def sask():
            srow("Export plan").locator('[data-col="name"]').click()
            card = page.locator("#s-card")
            expect(card).to_be_visible()
            card.locator("#s-ask").focus()
            expect(card).to_contain_text("Planned the billing export job.")
            expect(card.locator("#s-ask")).to_be_focused()
            card.locator("#s-ask").fill("What did it plan?")
            card.locator("#s-ask").press("Enter")
            expect(card.locator(".h-answer")).to_contain_text("STUB ANSWER", timeout=30000)
            page.screenshot(path=os.path.join(SHOTS, "sessions-card-1440.png"))
            card.get_by_role("button", name="Close").click()
        check("Sessions: Ask in the card answers from the transcript of the index row", sask)

        def sdescribe():
            srow("Lib refactor").locator('[data-col="name"]').click()
            card = page.locator("#s-card")
            card.get_by_role("button", name="Describe").click()
            expect(card).to_contain_text("A described session.", timeout=30000)
            assert indexed(S % 3)["description"] == "A described session.", indexed(S % 3)["description"]
            card.get_by_role("button", name="Close").click()
        check("Sessions: Describe writes the description into the index row", sdescribe)

        def ssearch():
            shut()
            page.fill("#s-q", "the export")
            page.click("#s-meaning")
            expect(page.locator("#s-found")).to_contain_text("Matches by meaning", timeout=30000)
            expect(every).to_have_count(1)
            page.click("#s-clear")
            expect(every).to_have_count(8)
        check("Sessions: Search by meaning lists the hits, Clear returns to all", ssearch)

        def sdelete():
            shut()
            card = page.locator("#s-card")
            srow("builder").locator('[data-col="name"]').click()
            expect(card.get_by_role("button", name="Delete")).to_be_disabled()
            card.get_by_role("button", name="Close").click()
            srow("Throwaway").locator('[data-col="name"]').click()
            card.get_by_role("button", name="Delete").click()
            expect(card.locator(".s-btn.confirming")).to_have_text("Confirm")
            card.locator(".s-btn.confirming").click()
            expect(every).to_have_count(7, timeout=20000)
            assert indexed(S % 5) is None
            assert os.path.exists(os.path.join(HOME, ".claude", "projects", APP.replace("/", "-"), S % 5 + ".jsonl")), "the transcript must stay"
        check("Sessions: Delete is for an ended session, needs a second press, keeps the transcript", sdelete)

        def snarrow():
            shut()
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(400)
            got = page.evaluate(LAYOUT)
            print("      (390 px cells, left edges per row: %s)" % sorted(set(got)))
            assert len(set(got)) == 1, got
            sizes = page.evaluate("() => [...document.querySelectorAll('#s-rows .s-row:not(.s-head) .s-btn')].filter(b => b.getBoundingClientRect().width > 0).map(b => [Math.round(b.getBoundingClientRect().width), Math.round(b.getBoundingClientRect().height), getComputedStyle(b.querySelector('.w') || b).display])")
            print("      (390 px row buttons [width, height, word display]: %s)" % sorted({tuple(x) for x in sizes}))
            assert all(w >= 40 and h >= 40 and d == "none" for w, h, d in sizes), sizes
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 0, over
            page.screenshot(path=os.path.join(SHOTS, "sessions-390.png"), full_page=True)
            srow("Export plan").locator('[data-col="name"]').click()
            card = page.locator("#s-card")
            expect(card).to_be_visible()
            for word in ("Open", "Wrap up", "Rename", "Describe", "Copy", "Delete", "Ask"):
                expect(card.get_by_role("button", name=word, exact=True).locator(".w")).to_be_visible()
            low = card.evaluate("e => [...e.querySelectorAll('.s-btn, input, select')].filter(b => b.getBoundingClientRect().height < 40).map(b => b.outerHTML.slice(0, 80))")
            assert not low, low
            wide = card.evaluate("e => e.scrollWidth - e.clientWidth")
            assert wide <= 0, wide
            page.screenshot(path=os.path.join(SHOTS, "sessions-card-390.png"))
            card.get_by_role("button", name="Close").click()
            page.set_viewport_size({"width": 1440, "height": 1000})
        check("Sessions at 390 px: aligned icon rows, 40 px targets, a tapped row opens as a card with words", snarrow)

        def smiddle():
            shut()
            clipped = """() => [...document.querySelectorAll('#s-rows .s-btn')].filter(b => b.getBoundingClientRect().width > 0 &&
              b.getBoundingClientRect().right > document.querySelector('#s-rows').getBoundingClientRect().right - 4).length"""
            for width in (1440, 1321, 1320, 1100, 1041, 1040, 960, 800, 721, 390):
                page.set_viewport_size({"width": width, "height": 900})
                page.wait_for_timeout(300)
                got = page.evaluate(LAYOUT)
                assert len(set(got)) == 1, (width, got)
                over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                assert over <= 0, (width, over)
                assert page.evaluate(clipped) == 0, "%d px: %d buttons cross the list's edge" % (width, page.evaluate(clipped))
                page.screenshot(path=os.path.join(SHOTS, "sessions-%d.png" % width), full_page=True)
            page.set_viewport_size({"width": 1440, "height": 1000})
        check("Sessions at ten widths from 1440 to 390 px: columns aligned, no button clipped, nothing scrolls sideways", smiddle)

        # ---- Profiles
        view("profiles")
        page.wait_for_selector(".tl-row")
        tree = lambda name: page.locator("#p-tree .t-row", has_text=name).first  # noqa: E731

        def ptree():
            expect(tree("group").locator(".chip")).to_have_text("bare")
            expect(tree("lib").locator(".chip.ghost")).to_have_text("bare")
            expect(tree("app").locator(".chip")).to_have_count(0)
            expect(page.locator(".pl-row")).to_have_count(2)
        check("Profiles: tree chips show set-here (solid) and inherited (dashed); every profile listed", ptree)

        def pset_keyboard():
            tree("app").click()
            expect(page.locator(".src-line")).to_contain_text("launcher's defaults")
            btn = page.locator(".src-set .dd-btn")
            btn.focus()
            btn.press("ArrowDown")
            expect(page.locator(".src-set .dd-menu")).to_be_visible()
            page.keyboard.press("ArrowDown")  # inherit -> bare
            page.keyboard.press("ArrowDown")  # bare -> work
            page.keyboard.press("Enter")
            expect(page.locator("#p-msg")).to_contain_text("now uses work")
            assert launch_file(APP) == "# Tools this tree gets: see ~/projects/env-repo/claude/profiles/work.args\nprofile work\n", launch_file(APP)
            expect(page.locator(".src-line")).to_contain_text("set in this folder")
            expect(tree("app").locator(".chip")).to_have_text("work")
        check("Profiles: the custom select works by keyboard and writes the standard .claude-launch", pset_keyboard)

        def pdd_close():
            page.locator(".src-set .dd-btn").click()
            expect(page.locator(".src-set .dd-menu")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.locator(".src-set .dd-menu")).to_be_hidden()
            expect(page.locator(".src-set .dd-btn")).to_be_focused()
            page.locator(".src-set .dd-btn").click()
            page.mouse.click(5, 500)
            expect(page.locator(".src-set .dd-menu")).to_be_hidden()
        check("Profiles: the select closes on Escape (focus returns) and on a click outside", pdd_close)

        def pinherit():
            page.locator(".src-set .dd-btn").click()
            page.locator(".src-set .dd-menu li", has_text="inherit").click()
            expect(page.locator("#p-msg")).to_contain_text("now inherits")
            assert launch_file(APP) is None
        check("Profiles: choosing inherit by mouse removes the folder's file", pinherit)

        def pcustom():
            tree("custom").click()
            expect(page.locator(".src-line")).to_contain_text("hand-written")
            expect(page.locator(".p-pre")).to_contain_text("--plugin-dir ~/projects/kit")
            expect(page.locator(".src-set")).to_have_count(0)
        check("Profiles: a hand-written file is shown and cannot be changed from the page", pcustom)

        def plocked():
            page.locator("#p-tree .t-all").click()
            page.locator(".pl-row", has_text="work").locator("button").click()
            sw = page.get_by_role("switch", name="your skills")
            expect(sw).to_be_disabled()
            expect(sw).to_have_attribute("aria-checked", "true")
        check("Profiles: a locked plugin folder is on and cannot be switched", plocked)

        def pdirty_revert():
            page.get_by_role("switch", name="github").click()
            page.get_by_role("switch", name="beta").click()
            expect(page.locator(".savebar")).to_contain_text("2 unsaved changes to work")
            expect(page.locator(".tl-row.changed")).to_have_count(2)
            page.get_by_role("button", name="Revert").click()
            expect(page.locator(".savebar")).to_contain_text("No unsaved changes")
            expect(page.get_by_role("button", name="Save and push")).to_be_disabled()
        check("Profiles: switches count unsaved changes, mark changed rows, Revert clears them", pdirty_revert)

        def pguard():
            page.get_by_role("switch", name="github").click()
            confirm_answer["accept"] = False
            tree("lib").click()
            assert dialogs and "Discard unsaved changes to work" in dialogs[-1], dialogs
            expect(page.locator(".savebar")).to_contain_text("1 unsaved change")
            confirm_answer["accept"] = True
            tree("lib").click()
            expect(page.locator(".src-line")).to_contain_text("inherited from")
            page.locator("#p-tree .t-all").click()
            page.locator(".pl-row", has_text="work").locator("button").click()
            expect(page.locator(".savebar")).to_contain_text("No unsaved changes")
        check("Profiles: leaving unsaved switches asks; Cancel stays, OK discards", pguard)

        def psave():
            page.get_by_role("switch", name="github").click()   # mcp: deny it
            page.get_by_role("switch", name="notes").click()    # mcp: allow it again
            page.get_by_role("switch", name="kit").click()      # plugin dir: drop it
            page.get_by_role("switch", name="alpha").click()    # marketplace plugin: disable it
            page.get_by_role("button", name="Save and push").click()
            expect(page.locator("#p-msg")).to_contain_text("Saved and pushed", timeout=20000)
            msg = git(ENV_REPO, "log", "-1", "--format=%s")
            assert msg == "profiles: work — kit off, github off, notes on, alpha off", msg
            assert git(REMOTE, "log", "-1", "--format=%s", "main") == msg
            assert git(ENV_REPO, "show", "--name-only", "--format=", "HEAD").split() == ["claude/profiles/work.args", "claude/profiles/work.json"]
            js = json.load(open(os.path.join(PDIR, "work.json")))
            assert js["permissions"]["deny"] == ["Bash(rm:*)", "mcp__github"], js
            assert js["enabledPlugins"] == {"alpha@mk": False}, js
            assert "--plugin-dir ~/projects/kit" not in open(os.path.join(PDIR, "work.args")).read()
            expect(page.locator(".savebar")).to_contain_text("No unsaved changes")
            expect(page.get_by_role("switch", name="github")).to_have_attribute("aria-checked", "false")
        check("Profiles: Save and push rewrites both files, commits only them and pushes", psave)

        def pmcp_down():
            open(FAILFLAG, "w").close()
            page.get_by_role("button", name="Refresh tools").click()
            expect(page.locator("#p-main .h-msg.bad")).to_contain_text("MCP servers unavailable")
            expect(page.get_by_role("switch", name="github")).to_have_count(0)
            page.get_by_role("switch", name="beta").click()
            page.get_by_role("button", name="Save and push").click()
            expect(page.locator("#p-msg")).to_contain_text("MCP server list unavailable")
            os.unlink(FAILFLAG)
            page.get_by_role("button", name="Revert").click()
            page.get_by_role("button", name="Refresh tools").click()
            expect(page.get_by_role("switch", name="github")).to_have_count(1)
            expect(page.locator("#p-msg")).to_be_hidden()
        check("Profiles: with the MCP list down the page says so and a save is refused", pmcp_down)

        # ---- Skills view
        SKROW = "#sk-tree .sk-row[data-id]"

        def skrow(text, kind=None):
            sel = SKROW + (".k-" + kind if kind else "")
            return page.locator(sel).filter(has=page.locator(".sk-t", has_text=text)).first

        def skopen():
            view("skills")
            expect(page.locator(SKROW).first).to_be_visible()
            expect(page.locator(SKROW + ".k-machine")).to_have_count(1)
            srcs = page.locator(SKROW + ".k-source .sk-t").all_inner_texts()
            assert set(srcs) == {"alpha", "dormant", "skills", "Your skills"}, srcs
            kinds = page.locator(SKROW + ".k-source .sk-kind").all_inner_texts()
            assert sorted(kinds) == ["Plugin", "Plugin", "Profile dir", "User skills"], kinds
            read = page.locator(SKROW + ".k-source .sk-read").all_inner_texts()
            assert "Disabled" in read and "Enabled" in read and any(r.startswith("Profile: ") and "work" in r and "bare" in r for r in read), read
            expect(page.locator("#n-skills .n")).to_have_text("5")
        check("Skills: opens with the machine, its four sources (plugin on and off, profile dir, user skills) and the count", skopen)

        def skexpand():
            expect(skrow("export-guide", "skill")).to_be_visible()
            assert page.locator(SKROW + ".k-file").count() == 0  # a skill's files stay folded until it is opened
            skrow("export-guide", "skill").locator("[data-t]").click()
            expect(skrow("SKILL.md", "file")).to_be_visible()
            expect(skrow("reference.md", "file")).to_be_visible()
            expect(skrow("scripts/run.sh", "file")).to_be_visible()
            assert skrow("SKILL.md", "file").locator(".sk-read").inner_text() == "When called"
            assert skrow("reference.md", "file").locator(".sk-read").inner_text() == "When pointed to"
            assert skrow("scripts/run.sh", "file").locator(".sk-read").inner_text() == "Script or asset"
            assert skrow("typed-helper", "skill").locator(".sk-read").inner_text() == "Typed only"
            assert skrow("export-guide", "skill").locator(".sk-read").inner_text() == "Every session"
            skrow("SKILL.md", "file").locator("[data-t]").click()
            skrow("Steps", "sec").locator("[data-t]").click()
            expect(skrow("Run the quartz check.", "rule")).to_be_visible()
            expect(skrow("Table: Flag, Meaning", "table")).to_be_visible()
            expect(skrow("Code block, 1 lines", "code")).to_be_visible()
        check("Skills: a skill opens to its files, a file to its sections, a section to its rules, tables and code; the Read column says when each is read", skexpand)

        def skcolumns():
            lefts = page.evaluate("""() => { const rows = [...document.querySelectorAll('#sk-tree .sk-row')];
              return [1, 2, 3, 4, 5, 6, 7].map(i => [...new Set(rows.map(r => Math.round(r.children[i - 1].getBoundingClientRect().left) + '|' + Math.round(r.children[i - 1].getBoundingClientRect().width)))]); }""")
            # the name column follows the same grid, so columns 2 to 7 start at one place and share one width in every row
            assert all(len(c) == 1 for c in lefts[1:]), lefts
            assert len(lefts[0]) == 1 or len({x.split("|")[0] for x in lefts[0]}) == 1, lefts  # names start at one place
        check("Skills: the rows line up in columns (Kind, Read, Tokens, Mode, Size, Inside start at one place in every row)", skcolumns)

        def sksearch():
            page.fill("#sk-q", "quartz")
            expect(page.locator("#sk-stat")).to_have_text("1 match")
            expect(page.locator(SKROW + " mark")).to_have_text("quartz")
            rows = page.locator(SKROW + " .sk-t").all_inner_texts()
            assert "export-guide" in rows and "Run the quartz check." in rows and "Own rule." not in rows, rows  # the parents are open
            page.fill("#sk-q", "no-such-words-anywhere")
            expect(page.locator("#sk-tree")).to_contain_text("Nothing matches.")
            page.fill("#sk-q", "")
            expect(page.locator("#sk-stat")).to_contain_text("skills,")
        check("Skills: the search finds a word inside a rule and shows it with its parents open and highlighted", sksearch)

        def skread():
            skrow("Run the quartz check.", "rule").click()
            pane = page.locator("#sk-pane")
            expect(pane.locator("h2")).to_contain_text("Run the quartz check.")
            expect(pane.locator(".sk-body")).to_have_text("Run the quartz check. Always do it before exporting.")  # the bold marks are drawn, not shown
            expect(pane.locator(".sk-body b")).to_have_text("Run the quartz check.")
            crumb = pane.locator(".sk-crumb").inner_text().replace("\n", " ")
            assert "alpha" in crumb and "export-guide" in crumb and "SKILL.md" in crumb and "Steps" in crumb, crumb
            skrow("export-guide", "skill").click()
            expect(pane.locator(".sk-body").first).to_have_text("Use when exporting billing data.")
            expect(pane.locator(".sk-kid")).to_have_count(3)
            pane.locator(".sk-kid", has_text="reference.md").click()  # a listed child opens
            expect(pane.locator("h2")).to_contain_text("reference.md")
        check("Skills: the reading pane shows the row's full text, its breadcrumb and what is inside, and a child opens from it", skread)

        def skask():
            skrow("Run the quartz check.", "rule").click()
            page.fill(".sk-ask-q", "What should I run first?")
            page.click("#sk-pane .sk-ask button[type=submit]")
            expect(page.locator("#sk-pane .sk-answer")).to_contain_text("STUB SKILL ANSWER")
            log = open(os.path.join(BASE, "claude-calls.log")).read()
            last = [ln for ln in log.splitlines() if ln.startswith("-p ")][-1]
            assert "--tools " in last and "--no-session-persistence" in last, last
        check("Skills: Ask Claude sends the question through the protected POST and shows the answer under the box", skask)

        def skrefresh():
            page.click("#sk-refresh")
            expect(page.locator("#sk-msg")).to_contain_text("Read again")
        check("Skills: Refresh reads every machine again", skrefresh)

        def keyboard():
            page.locator('#tabs button[data-view="fleet"]').focus()
            page.keyboard.press("Tab")
            expect(page.locator('#tabs button[data-view="foryou"]')).to_be_focused()
            page.keyboard.press("Enter")
            expect(page.locator("#view-foryou")).to_be_visible()
            view("profiles")
            row = page.locator("#p-tree .t-row", has_text="lib").first
            row.focus()
            page.keyboard.press("Enter")
            expect(page.locator(".src-line")).to_contain_text("inherited from")
            sw = page.get_by_role("switch", name="beta")
            sw.focus()
            page.keyboard.press("Space")
            expect(page.get_by_role("switch", name="beta")).to_have_attribute("aria-checked", "false")
            expect(page.get_by_role("switch", name="beta")).to_be_focused()
            page.get_by_role("button", name="Revert").click()
        check("Keyboard: Tab and Enter switch views, pick a folder, and Space flips a switch (focus kept)", keyboard)

        def contrast():
            def lum(c):
                import re as _re
                r, g, b = [int(x) / 255 for x in _re.findall(r"[\d.]+", c)[:3]]
                f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
                return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
            def ratio(a, b):
                la, lb = sorted((lum(a), lum(b)), reverse=True)
                return (la + 0.05) / (lb + 0.05)
            cols = page.evaluate("""() => { const p = document.createElement('p'); document.querySelector('.card').append(p);
              const get = v => { p.style.color = 'var(' + v + ')'; return getComputedStyle(p).color; };
              const out = { text: get('--text'), dim: get('--dim'), accent: get('--accent'), card: getComputedStyle(document.querySelector('.card')).backgroundColor,
                bar: getComputedStyle(document.querySelector('.top')).backgroundColor, barText: get('--bar-text'), barDim: get('--bar-dim'), barAccent: get('--bar-accent') };
              p.remove(); return out; }""")
            bad = ["card %s %.2f < %s" % (n, ratio(cols[n], cols["card"]), need) for n, need in (("text", 7), ("dim", 4.5), ("accent", 3)) if ratio(cols[n], cols["card"]) < need]
            bad += ["bar %s %.2f < %s" % (n, ratio(cols[n], cols["bar"]), need) for n, need in (("barText", 7), ("barDim", 4.5), ("barAccent", 3)) if ratio(cols[n], cols["bar"]) < need]
            assert not bad, bad
        check("Contrast, one theme: cards text 7:1, dim 4.5:1, accent 3:1; the dark bar the same", contrast)

        def one_theme():
            assert page.locator("#theme").count() == 0
            page.emulate_media(color_scheme="dark")
            assert page.evaluate("getComputedStyle(document.querySelector('.card')).backgroundColor") == "rgb(255, 255, 255)"
            page.emulate_media(color_scheme="light")
        check("One theme: no switch, and a dark system setting leaves the cards light", one_theme)

        def phone():
            page.set_viewport_size({"width": 390, "height": 844})
            wide = []
            for v in ("sessions", "fleet", "foryou", "profiles", "skills"):
                view(v)
                page.wait_for_timeout(300)
                page.screenshot(path=os.path.join(SHOTS, "phone-%s.png" % v), full_page=True)
                over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                if over > 0:
                    wide.append("%s +%dpx" % (v, over))
            page.set_viewport_size({"width": 1440, "height": 1000})
            assert not wide, "horizontal scroll at 390 px: " + ", ".join(wide)
        check("Phone width (390 px): no view scrolls sideways", phone)

        def skphone():
            page.set_viewport_size({"width": 390, "height": 844})
            view("skills")
            page.wait_for_timeout(300)
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 0, "sideways scroll +%dpx" % over
            row = skrow("export-guide", "skill")
            expect(row.locator(".sk-nm")).to_be_visible()
            for hidden in (".sk-kind", ".sk-read"):
                assert not row.locator(hidden).is_visible(), hidden + " shows on a phone"
            row.locator(".sk-t").click()  # a tap opens the row as a full card
            card = page.locator("#sk-card")
            expect(card).to_be_visible()
            expect(card.locator("h2")).to_contain_text("export-guide")
            box = card.bounding_box()
            assert box["width"] >= 389 and box["height"] >= 843, box
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 0, "sideways scroll with the card open +%dpx" % over
            assert card.evaluate("c => c.scrollWidth - c.clientWidth") <= 0
            page.get_by_role("button", name="Back").click()
            expect(card).to_be_hidden()
            page.set_viewport_size({"width": 1440, "height": 1000})
        check("Skills at 390 px: icon and name only, a tapped row opens the full card with a Back button, no sideways scroll", skphone)

        def skdesc():
            view("skills")
            page.fill("#sk-q", "typed-helper")
            skrow("typed-helper", "skill").click()
            head = page.locator("#sk-pane h4.sk-deschead").inner_text()
            assert "every session" not in head and "typed" in head, head
            page.fill("#sk-q", "sleeper")
            skrow("sleeper", "skill").click()
            head = page.locator("#sk-pane h4.sk-deschead").inner_text()
            assert "every session" not in head and "plugin is off" in head, head
            page.fill("#sk-q", "export-guide")
            skrow("export-guide", "skill").click()
            assert "every session" in page.locator("#sk-pane h4.sk-deschead").inner_text()
            page.fill("#sk-q", "")
        check("Skills: the description heading says a typed-only or plugin-off skill's description is not in a session", skdesc)

        def skcompare():
            import json as _json

            def two_machines(route):
                data = route.fetch().json()
                far = _json.loads(_json.dumps(data["machines"][0]))
                far["t"] = "far"
                gone = next(src["c"] for src in far["c"] if len(src["c"]) > 1).pop()
                for src in far["c"]:
                    if src["t"] == "Your skills":
                        for sk in src["c"]:
                            sk["x"] = sk["x"] + " (older)"
                data["machines"].append(far)
                route.fulfill(json=data)
            page.route("**/api/skills?fresh=1", two_machines)
            try:
                view("skills")
                page.click("#sk-refresh")
                expect(page.locator(SKROW + ".k-machine")).to_have_count(2)
                page.locator(SKROW + ".k-machine").first.click()
                facts = page.locator("#sk-pane").inner_text()
                assert "Only here, not on far" in facts, facts
                assert "Differs on far" in facts and "Your skills/" in facts, facts
                page.fill("#sk-q", "export-guide")
                skrow("export-guide", "skill").click()
                note = page.locator("#sk-pane").inner_text()
                assert "On far" in note, note
                page.fill("#sk-q", "")
            finally:
                page.unroute("**/api/skills?fresh=1")
                page.click("#sk-refresh")
                expect(page.locator(SKROW + ".k-machine")).to_have_count(1)
        check("Skills: a machine's pane lists what only one side has and what differs, and a skill says how it differs on the other machines", skcompare)

        def skchev():
            view("skills")
            page.fill("#sk-q", "")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(200)
            box = skrow("export-guide", "skill").locator("[data-t]").bounding_box()
            page.set_viewport_size({"width": 1440, "height": 1000})
            assert box["width"] >= 44 and box["height"] >= 44, box
        check("Skills at 390 px: the open and close arrow of a row is a 44 px tap target", skchev)

        def sksmall():
            view("skills")
            page.fill("#sk-q", "run.sh")
            size = skrow("scripts/run.sh", "file").locator(".sk-num:not(.sk-tok)").first.inner_text()
            assert re.fullmatch(r"\d+ B", size), size  # a few bytes, not "0 KB"
            page.fill("#sk-q", "")
        check("Skills: a small file shows its size in bytes, not 0 KB", sksmall)

        def skhidden():
            def more(route):
                data = route.fetch().json()
                for m in data["machines"]:
                    for src in m["c"]:
                        for sk in src["c"]:
                            if sk["t"] == "export-guide":
                                sk["hidden"] = 7
                route.fulfill(json=data)
            page.route("**/api/skills?fresh=1", more)
            try:
                view("skills")
                page.click("#sk-refresh")
                page.fill("#sk-q", "export-guide")
                skrow("export-guide", "skill").click()
                expect(page.locator("#sk-pane")).to_contain_text("7 more files are not listed")
            finally:
                page.unroute("**/api/skills?fresh=1")
                page.fill("#sk-q", "")
                page.click("#sk-refresh")
        check("Skills: a skill with files left out says how many are not listed", skhidden)

        def sksel():
            view("skills")
            page.fill("#sk-q", "quartz")
            skrow("Run the quartz check.", "rule").click()
            page.fill("#sk-q", "")
            page.reload()
            view("skills")
            expect(page.locator("#sk-pane h2")).to_contain_text("Run the quartz check.")
            expect(page.locator(SKROW + ".sel")).to_have_count(1)
        check("Skills: a reload keeps the selected row and shows it again", sksel)

        def skphonesearch():
            view("skills")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(200)
            h = page.locator("#sk-q").bounding_box()["height"]
            page.set_viewport_size({"width": 1440, "height": 1000})
            assert h >= 44, h
        check("Skills at 390 px: the search box is 44 px tall", skphonesearch)

        def skcontrast():
            def parse(c):
                import re as _re
                v = [float(x) for x in _re.findall(r"-?[\d.]+(?:e-?\d+)?", c)]
                if c.startswith("color("):
                    v = [x * 255 for x in v[:3]] + v[3:]
                return v
            def lum(c):
                f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4  # noqa: E731
                r, g, b = [f(x / 255) for x in parse(c)[:3]]
                return 0.2126 * r + 0.7152 * g + 0.0722 * b
            def ratio(a, b):
                la, lb = sorted((lum(a), lum(b)), reverse=True)
                return (la + 0.05) / (lb + 0.05)
            view("skills")
            skrow("Run the quartz check.", "rule").click()
            page.fill("#sk-q", "quartz")
            bad = []
            for scheme in ("light", "dark"):
                page.emulate_media(color_scheme=scheme)
                page.wait_for_timeout(200)
                found = page.evaluate("""() => { const out = [];
                  const bg = el => { for (let e = el; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor;
                    if (!/rgba?\\(.*, 0\\)$/.test(c) && c !== 'transparent' && !c.endsWith('/ 0)')) return c; } return 'rgb(255, 255, 255)'; };
                  for (const el of document.querySelectorAll('#view-skills .sk-row *, #sk-pane *, #sk-bar *, #sk-stat')) {
                    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
                    if (!own || !el.offsetParent) continue;
                    out.push([el.className.toString() || el.tagName, getComputedStyle(el).color, bg(el)]); }
                  return out; }""")
                assert len(found) > 20, len(found)
                for name, fg, back in found:
                    r = ratio(fg, back)
                    if r < 4.5:
                        bad.append("%s %s: %s on %s = %.2f" % (scheme, name, fg, back, r))
            page.emulate_media(color_scheme="light")
            page.fill("#sk-q", "")
            assert not bad, sorted(set(bad))[:6]
        check("Skills: every text on the tree, the pane and the bar is at least 4.5:1 against its background, with a light and a dark system setting", skcontrast)

        # ---- Skills control
        SETTINGS = os.path.join(HOME, ".claude", "settings.json")
        OWN_MD = os.path.join(HOME, ".claude", "skills", "own-skill", "SKILL.md")
        PROF_MD = os.path.join(HOME, "projects", "skills", "skills", "profile-skill", "SKILL.md")

        def tidy():
            page.keyboard.press("Escape")
            page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

        AFTER_FAIL.append(tidy)

        def modesel(text, kind="skill"):
            return skrow(text, kind).locator(".sk-mode-cell .dd-btn, .sk-mode-cell .tgl")

        def pickmode(btn, word):
            btn.click()
            menu = page.locator(".dd-menu:visible")
            expect(menu).to_have_count(1)
            menu.get_by_role("option", name=word, exact=True).click()
            expect(page.locator(".dd-menu:visible")).to_have_count(0)

        def skmodecol():
            view("skills")
            expect(page.locator(SKROW).first).to_be_visible()
            assert modesel("own-skill").is_enabled() and modesel("profile-skill").is_enabled()
            locked = modesel("export-guide")  # a skill of an installed plugin copy: shown, cannot be switched
            assert locked.is_disabled() and "plugin" in (locked.get_attribute("title") or "").lower(), locked.get_attribute("title")
            assert modesel("alpha", "source").is_enabled() and modesel("skills", "source").is_enabled()
            assert page.locator(SKROW + ".k-machine select").count() == 0
            tok = skrow("own-skill", "skill").locator(".sk-tok").inner_text()
            assert re.fullmatch(r"~\d+", tok), tok
        check("Skills: every skill and plugin row has its Mode control in one column; an installed plugin copy's skills are shown locked, with the reason", skmodecol)

        def skstage():
            view("skills")
            before = open(SETTINGS).read()
            pickmode(modesel("own-skill"), "Off")
            bar = page.locator("#sk-pend")
            expect(bar).to_contain_text("1 change staged")
            expect(bar).to_contain_text("every session of ~/.claude: ~")   # the cost change, worked out by the machine
            assert open(SETTINGS).read() == before, "a staged change wrote something"
            page.get_by_role("button", name="Review and save").click()
            rv = page.locator("#sk-review")
            expect(rv).to_be_visible()
            expect(rv).to_contain_text("own-skill off for ~/.claude")
            expect(rv.locator(".sk-diff").first).to_contain_text("skillOverrides")
            assert open(SETTINGS).read() == before, "the review wrote something"
            rv.get_by_role("button", name="Save").click()
            expect(page.locator("#sk-done")).to_contain_text("Read back from disk")
            expect(page.locator("#sk-done")).to_contain_text("1 of 1 confirmed")
            expect(page.locator("#sk-done")).to_contain_text("/reload-plugins")
            assert json.load(open(SETTINGS))["skillOverrides"] == {"own-skill": "off"}
            assert json.load(open(os.path.join(FH, "settings-overrides.json")))
            expect(skrow("own-skill", "skill").locator(".sk-read")).to_have_text("Off")
            assert skrow("own-skill", "skill").locator(".sk-tok").inner_text() == "~0"
            page.locator("#sk-done").get_by_role("button", name="Undo").click()
            expect(page.locator("#sk-done").get_by_role("button", name="Undo")).to_have_count(0)
            expect(skrow("own-skill", "skill").locator(".sk-read")).to_have_text("Every session")
            assert "skillOverrides" not in json.load(open(SETTINGS))
        check("Skills: a switch is staged with its cost, reviewed with the file diff, saved, read back from disk and undone from the page", skstage)

        def skplugin():
            view("skills")
            modesel("skills", "source").click()
            expect(page.locator("#sk-pend")).to_contain_text("1 change staged")
            expect(page.locator("#sk-pend")).to_contain_text("→ ~")
            page.get_by_role("button", name="Discard").click()
            expect(page.locator("#sk-pend")).to_be_hidden()
            assert modesel("skills", "source").get_attribute("aria-checked") == "true"
            modesel("dormant", "source").click()
            page.get_by_role("button", name="Review and save").click()
            page.locator("#sk-review").get_by_role("button", name="Save").click()
            expect(page.locator("#sk-done")).to_contain_text("dormant on for ~/.claude")
            expect(page.locator("#sk-done")).to_contain_text("1 of 1 confirmed")
            assert json.load(open(SETTINGS))["enabledPlugins"]["dormant@mk"] is True
            assert json.load(open(SETTINGS))["enabledPlugins"]["alpha@mk"] is True   # the other keys stay
            page.locator("#sk-done").get_by_role("button", name="Undo").click()
            expect(page.locator("#sk-done").get_by_role("button", name="Undo")).to_have_count(0)
            expect(skrow("dormant", "source").locator(".sk-read")).to_have_text("Disabled")
        check("Skills: a plugin is switched on from its row, a discard drops the staged change, an undo puts the setting back", skplugin)

        def skedit():
            view("skills")
            skrow("profile-skill", "skill").click()
            page.get_by_role("button", name="Edit description").click()
            ta = page.locator("#sk-pane textarea")
            expect(ta).to_have_value("From a profile folder.")
            ta.fill("Shorter.")
            page.get_by_role("button", name="Stage change").click()
            expect(page.locator("#sk-pend")).to_contain_text("1 change staged")
            expect(page.locator("#sk-pane")).to_contain_text("A change to this description is staged")
            page.get_by_role("button", name="Review and save").click()
            rv = page.locator("#sk-review")
            expect(rv.locator(".sk-diff .add").first).to_contain_text("description: Shorter.")
            expect(rv.locator(".sk-diff .del").first).to_contain_text("From a profile folder.")
            expect(rv).to_contain_text("not in a git checkout")
            rv.get_by_role("button", name="Save").click()
            expect(page.locator("#sk-done")).to_contain_text("profile-skill: description")
            expect(page.locator("#sk-done")).to_contain_text("1 of 1 confirmed")
            assert "description: Shorter." in open(PROF_MD).read()
            expect(page.locator("#sk-done")).to_contain_text("Left uncommitted")
            page.locator("#sk-done").get_by_role("button", name="Undo").click()
            expect(page.locator("#sk-done").get_by_role("button", name="Undo")).to_have_count(0)
            assert "From a profile folder." in open(PROF_MD).read()
        check("Skills: a description is edited in the pane, shown as a diff before saving, saved to the file, and undone", skedit)

        def skreadonly():
            view("skills")
            skrow("export-guide", "skill").click()
            expect(page.locator("#sk-pane .sk-note").first).to_be_visible()
            expect(page.locator("#sk-pane")).to_contain_text("Read only")
            assert page.get_by_role("button", name="Edit description").count() == 0
        check("Skills: a skill of an installed plugin copy has no edit button and says why", skreadonly)

        def skcontrolphone():
            page.set_viewport_size({"width": 390, "height": 844})
            view("skills")
            page.wait_for_timeout(200)
            skrow("own-skill", "skill").locator(".sk-t").click()
            card = page.locator("#sk-card")
            expect(card).to_be_visible()
            sel = card.locator(".sk-acct-sel .dd-btn").first
            assert sel.bounding_box()["height"] >= 44, sel.bounding_box()
            sel.click()
            menu = page.locator(".dd-menu:visible")
            for o in menu.get_by_role("option").all():
                assert o.bounding_box()["height"] >= 44, o.bounding_box()
            page.screenshot(path=os.path.join(SHOTS, "phone-menu-open.png"))
            menu.get_by_role("option", name="Off", exact=True).click()
            expect(page.locator("#sk-pend")).to_contain_text("1 change staged")
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 0, over
            page.screenshot(path=os.path.join(SHOTS, "phone-skill-control.png"))
            page.get_by_role("button", name="Back").click()
            page.get_by_role("button", name="Discard").click()
            page.set_viewport_size({"width": 1440, "height": 1000})
        check("Skills at 390 px: the card holds the mode controls (44 px tall) and a staged change shows above the list", skcontrolphone)

        def ddmenu():
            view("skills")
            btn = modesel("own-skill")
            assert btn.get_attribute("aria-haspopup") == "listbox" and btn.get_attribute("aria-expanded") == "false"
            btn.click()
            menu = page.locator(".dd-menu:visible")
            expect(menu).to_have_count(1)
            assert menu.get_attribute("role") == "listbox" and btn.get_attribute("aria-expanded") == "true"
            opts = menu.get_by_role("option")
            assert opts.count() == 4 and opts.first.get_attribute("aria-selected") in ("true", "false")
            assert menu.locator("[aria-selected=true] .dd-check svg").count() == 1  # the current one carries the check
            vw, vh = page.evaluate("[innerWidth, innerHeight]")
            b = menu.bounding_box()
            assert b["x"] >= 0 and b["y"] >= 0 and b["x"] + b["width"] <= vw and b["y"] + b["height"] <= vh, (b, vw, vh)
            page.screenshot(path=os.path.join(SHOTS, "wide-menu-open.png"))
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Escape")
            expect(menu).to_have_count(0)
            assert page.evaluate("document.activeElement.className").find("dd-btn") >= 0   # focus is back on the button
            btn.click()
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")                                                  # a key picks and stages
            expect(page.locator("#sk-pend")).to_contain_text("1 change staged")
            page.get_by_role("button", name="Discard").click()
            btn.click()
            page.mouse.click(5, 5)
            expect(page.locator(".dd-menu:visible")).to_have_count(0)                    # an outside click closes it
        check("Skills: the page's own dropdown (button with aria-haspopup, listbox, options with aria-selected) opens, marks the current one, picks by key, closes on Escape and outside click, and stays inside the window", ddmenu)

        def ddflip():
            view("skills")
            page.set_viewport_size({"width": 1440, "height": 500})
            page.wait_for_timeout(200)
            rows = page.locator(SKROW + ".k-skill .sk-mode-cell .dd-btn")
            btn = rows.last
            btn.scroll_into_view_if_needed()
            btn.click()
            menu = page.locator(".dd-menu:visible")
            expect(menu).to_have_count(1)
            b, r = menu.bounding_box(), btn.bounding_box()
            assert b["y"] >= 0 and b["y"] + b["height"] <= 500, (b, r)
            page.keyboard.press("Escape")
            page.set_viewport_size({"width": 1440, "height": 1000})
        check("Skills: a menu near the bottom of the window stays inside it", ddflip)

        def nonative():
            for v in ("sessions", "fleet", "foryou", "profiles", "tools", "skills"):
                view(v)
                page.wait_for_timeout(300)
                n = page.evaluate("document.querySelectorAll('select').length")
                assert n == 0, "%d native <select> in the %s view" % (n, v)
        check("No native <select> is left in any view of the rendered page", nonative)

        PROBE = """(sels) => sels.map(s => { const e = document.querySelector(s); const r = e.getBoundingClientRect(); const c = getComputedStyle(e);
            return [s, Math.round(r.height * 10) / 10, Math.round(r.top * 10) / 10, c.borderTopWidth, c.borderTopLeftRadius, c.fontSize, c.fontWeight, c.borderTopColor]; })"""

        def toolbar_same(width):
            page.set_viewport_size({"width": width, "height": 900})
            view("skills")
            page.wait_for_timeout(250)
            got = page.evaluate(PROBE, ["#sk-q", "#sk-acct .dd-btn", "#sk-launch .dd-btn", "#sk-open", "#sk-close", "#sk-refresh"])
            heights = {g[1] for g in got}
            assert len(heights) == 1, got
            if width > 860:   # a phone wraps the toolbar onto lines: there only the height is one
                tops = {g[2] for g in got[:5]}   # the toolbar row; Refresh sits in the card head above it
                assert len(tops) == 1, got
            want = 44 if width < 861 else 32
            assert heights == {want}, (heights, want)
            style = {tuple(g[3:6] + g[7:]) for g in got}
            assert len(style) == 1, got   # one border width, radius, font size and border colour
            weights = {g[6] for g in got[1:]}  # buttons and menus: one weight
            assert len(weights) == 1, got

        def sktoolbar():
            try:
                toolbar_same(1440)
                toolbar_same(390)
            finally:
                page.set_viewport_size({"width": 1440, "height": 1000})
        check("Skills: the search box, both menus and the buttons have one height, top, border, radius and font (32 px wide, 44 px at 390 px)", sktoolbar)

        def skmodecells():
            view("skills")
            page.click("#sk-open")
            cells = page.evaluate("""() => [...document.querySelectorAll('#sk-tree .sk-row.k-skill, #sk-tree .sk-row.k-source')].map(r => {
                const c = r.querySelector('.sk-mode-cell .dd-btn, .sk-mode-cell .tgl'); if (!c) return null; const b = c.getBoundingClientRect();
                const t = r.querySelector('.sk-tag'); const tb = t ? t.getBoundingClientRect() : null;
                const cs = getComputedStyle(c);
                return [r.className.split(' ')[1], Math.round(b.left), c.classList.contains('tgl') ? 140 : Math.round(b.width), Math.round(b.height * 10) / 10, c.disabled, c.classList.contains('tgl') ? '1px' : cs.borderTopWidth, cs.display,
                        tb ? Math.round(tb.height * 10) / 10 : 0, tb ? Math.round(((tb.top + tb.bottom) - (b.top + b.bottom))) : 0]; })""")
            cells = [c for c in cells if c]
            assert len(cells) >= 6, cells
            assert len({c[1] for c in cells}) == 1 and len({c[2] for c in cells}) == 1, cells    # one left, one width
            assert len({c[3] for c in cells}) == 1 and cells[0][3] == 24, cells                   # one height
            assert any(c[4] for c in cells) and any(not c[4] for c in cells), cells               # locked and changeable rows both there
            assert len({c[5] for c in cells}) == 1 and cells[0][5] == "1px", cells                # a locked row has the same box, no bare text
            assert all(c[7] == 24 and abs(c[8]) <= 1 for c in cells), cells                      # the Read pill: same height and centre
        check("Skills: every Mode cell is the same box (left, width, height, border), a locked row shows it quietly, and the Read pill shares its height and centre", skmodecells)

        def tabcontrols():
            page.set_viewport_size({"width": 1440, "height": 900})
            view("tools")
            page.wait_for_selector("#tt-q")
            got = page.evaluate(PROBE, ["#tt-q", "#tt-prov .dd-btn", "#tt-prof .dd-btn", "#tt-acct .dd-btn", ".tt-chip"])
            assert {g[1] for g in got} == {32.0}, got
            assert len({g[2] for g in got[:4]}) == 1, got
            view("sessions")
            hs = page.evaluate("[...document.querySelectorAll('#view-sessions .s-btn, #view-sessions .act')].filter(e => e.offsetParent).map(e => Math.round(e.getBoundingClientRect().height))")
            assert set(hs) <= {32}, set(hs)
        check("Tools and Sessions: their buttons, menus, chips and boxes are the same 32 px control", tabcontrols)

        def sbar():
            page.set_viewport_size({"width": 1440, "height": 900})
            view("sessions")
            page.wait_for_selector("#s-rows .s-row:not(.s-head)")
            got = page.evaluate("""() => { const q = (s) => [...document.querySelectorAll(s)];
              const box = (e) => e.getBoundingClientRect();
              const bar = [...q('#s-filter > *'), ...q('#s-menus > *')].filter(e => box(e).width > 0);
              return { tops: [...new Set(bar.map(e => box(e).top))], heights: [...new Set(bar.map(e => box(e).height))],
                clear: getComputedStyle(document.querySelector('#s-clear')).display, on: q('#s-menus .fx-dd.on').length,
                gap: box(document.querySelector('#s-strip > *')).top - box(document.querySelector('#s-q')).bottom,
                head: [...new Set(q('.s-head .s-c').map(e => getComputedStyle(e).fontSize))],
                row: [...new Set(q('#s-rows .s-row:not(.s-head) .s-c').map(e => getComputedStyle(e).fontSize))],
                mid: q('#s-rows .s-row:not(.s-head)').slice(0, 1).map(r => [...r.children].map(c => Math.round((box(c).top + box(c).bottom) - (box(r).top + box(r).bottom))))[0] }; }""")
            assert len(got["tops"]) == 1 and got["heights"] == [32], got   # the search box, the menus and the buttons: one line, one height
            assert got["clear"] == "none" and got["on"] == 0, got         # the hidden Clear stays hidden; no menu is lit with nothing picked
            assert got["gap"] == 8, got                                    # the facet row sits 8 px under the search row, no rule between
            assert len(got["head"]) == 1 and len(got["row"]) == 1, got     # one text size in the head, one in the rows
            assert all(abs(m) <= 2 for m in got["mid"]), got               # every cell centred on its row
        check("Sessions: the search row is one line of 32 px controls, the unused Clear is hidden, head and rows have one text size each", sbar)

        def skswitch():
            view("skills")
            sw = modesel("alpha", "source")
            assert sw.get_attribute("role") == "switch" and sw.get_attribute("aria-checked") == "true"
            assert modesel("dormant", "source").get_attribute("aria-checked") == "false"
            assert page.locator(SKROW + ".k-source .sk-mode-cell select, " + SKROW + ".k-source .sk-mode-cell .dd-btn").count() == 0   # no menu left on a plugin row
            # the switch sits at the Mode boxes' left, centred on its row, and the track is 36 x 20
            geo = page.evaluate("""() => { const sw = document.querySelector('#sk-tree .sk-row.k-source .tgl'), row = sw.closest('.sk-row'), box = document.querySelector('#sk-tree .sk-row.k-skill .sk-mode-cell .dd-btn');
                const t = sw.querySelector('.tgl-track').getBoundingClientRect(), r = row.getBoundingClientRect(), s = sw.getBoundingClientRect(), k = sw.querySelector('.tgl-knob').getBoundingClientRect();
                return [Math.round(s.left) - Math.round(box.getBoundingClientRect().left), Math.round(t.width), Math.round(t.height), Math.abs((t.top + t.bottom) - (r.top + r.bottom)) <= 1, Math.round(k.left - t.left), getComputedStyle(sw.querySelector('.tgl-track')).backgroundColor]; }""")
            assert geo[0] == 0 and geo[1:3] == [36, 20] and geo[3] is True, geo
            on_color = geo[5]
            dorm = modesel("dormant", "source")
            dorm.focus()
            page.keyboard.press("Space")   # a key flips it and stages the change
            expect(dorm).to_have_attribute("aria-checked", "true")
            expect(page.locator("#sk-pend")).to_contain_text("1 change staged")
            expect(page.locator("#sk-pend")).to_contain_text("→ ~")      # the cost preview
            assert page.evaluate("(e) => getComputedStyle(e.querySelector('.tgl-track')).backgroundColor", dorm.element_handle()) == on_color
            kl = page.evaluate("(e) => e.querySelector('.tgl-knob').getBoundingClientRect().left - e.querySelector('.tgl-track').getBoundingClientRect().left", dorm.element_handle())
            assert round(kl) == 18, kl      # knob on the right when on (2 px in from the 36 px track's far end)
            page.keyboard.press("Enter")    # Enter flips it back and drops the staged change
            expect(dorm).to_have_attribute("aria-checked", "false")
            expect(page.locator("#sk-pend")).to_be_hidden()
            dorm.click()
            page.get_by_role("button", name="Discard").click()
            expect(dorm).to_have_attribute("aria-checked", "false")
            page.screenshot(path=os.path.join(SHOTS, "wide-switches.png"))
        check("Skills: a plugin row has a switch (role, aria-checked) at the Mode column's left, centred, 36 x 20; Space and Enter flip it, stage the change with its cost, and unstage it", skswitch)

        def skswitchphone():
            page.set_viewport_size({"width": 390, "height": 844})
            try:
                view("skills")
                page.wait_for_timeout(200)
                skrow("alpha", "source").locator(".sk-t").click()
                card = page.locator("#sk-card")
                expect(card).to_be_visible()
                sw = card.locator(".tgl").first
                b = sw.bounding_box()
                assert b["height"] >= 44 and b["width"] >= 44, b
                assert sw.locator(".tgl-track").bounding_box()["width"] == 36
                page.screenshot(path=os.path.join(SHOTS, "phone-switch-card.png"))
                page.get_by_role("button", name="Back").click()
            finally:
                page.set_viewport_size({"width": 1440, "height": 1000})
        check("Skills at 390 px: the switch's hit area is 44 px while its track stays 36 px", skswitchphone)


        for v in ("sessions", "fleet", "foryou", "profiles", "skills"):
            view(v)
            page.wait_for_timeout(300)
            page.screenshot(path=os.path.join(SHOTS, "desktop-%s.png" % v), full_page=True)

        def no_errors():
            real = [e for e in console_errors if "favicon" not in e and "status of 4" not in e and "status of 503" not in e]  # 4xx and the 503 are the refusals the checks provoke
            assert not real, real[:3]
        check("No script errors in the console across the whole run", no_errors)
        browser.close()
finally:
    sleeper.terminate()
    server.terminate()
    out = server.communicate(timeout=5)[0]
    if out:
        print("server said:", out.decode()[-1500:])

failed = [r for r in results if not r[1]]
print("\n%d checks, %d passed, %d failed; screenshots in %s" % (len(results), len(results) - len(failed), len(failed), SHOTS))
sys.exit(len(failed))
