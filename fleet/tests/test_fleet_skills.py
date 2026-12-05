"""The Skills view: the markdown parser, a skill folder's tree, where skills come from (a stub `claude plugin list
--json`, a launch profile's --plugin-dir, the user's skills folder, under a temp home), the fan-out across machines
over the fake ssh, and the page's question about a row (a stub `claude -p`). Every folder and plugin is made up."""
import json
import os
import stat
import sys
import threading
import urllib.error
import urllib.request

import pytest

from fleet_testkit import fleet, world  # noqa: F401

import fleet_skills as sk

PLUGIN_STUB = """#!%s
import os, sys
a = sys.argv[1:]
with open(os.path.join(os.environ["SKILL_STUB_DIR"], "calls"), "a") as f:
    f.write(" ".join(a) + "\\n")
    if "-p" in a:
        f.write("STDIN " + sys.stdin.read().replace("\\n", "\\\\n") + "\\n")
if a[:3] == ["plugin", "list", "--json"]:
    sys.stdout.write(open(os.path.join(os.environ["SKILL_STUB_DIR"], "plugins.json")).read())
elif "-p" in a:
    print("STUB ANSWER about the row")
"""


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text if isinstance(text, str) else json.dumps(text))


def names(nodes):
    return [n["t"] for n in nodes]


def find(nodes, kind, title=None):
    for n in nodes:
        if n["k"] == kind and (title is None or n["t"] == title):
            return n
        got = find(n.get("c", []), kind, title)
        if got:
            return got
    return None


# ---------------------------------------------------------------- the parser

DOC = """---
name: demo
description: >
  Does a demo
  over two lines.
disable-model-invocation: true
---
# Demo

Intro paragraph. It has two sentences.

## Rules

- **Always test first.** Then write the code.
- Plain rule that goes on
  over a second line.
1. Numbered rule

| Name | Meaning |
|------|---------|
| `a` | the first |
| `b` | the second |

```bash
echo one
echo two
```

### Deep

> quoted text
"""


def test_frontmatter_reads_folded_values_and_quotes():
    fm, rest = sk.frontmatter(DOC)
    assert fm["name"] == "demo" and fm["description"] == "Does a demo over two lines."
    assert fm["disable-model-invocation"] == "true" and rest.lstrip().startswith("# Demo")
    assert sk.frontmatter('---\nname: "q"\n---\nx')[0] == {"name": "q"}
    assert sk.frontmatter("no frontmatter")[0] == {}


def test_a_file_that_is_one_h1_shows_what_is_under_it():
    fm, top = sk.parse_md(DOC)
    assert fm["_title"] == "Demo"
    assert [(n["k"], n["t"]) for n in top] == [
        ("para", "Intro paragraph."), ("sec", "Rules")]  # the H1 is gone, its children are the top level
    rules = top[1]["c"]
    assert [(n["k"], n["t"]) for n in rules] == [
        ("rule", "Always test first."), ("rule", "Plain rule that goes on over a second line."),
        ("rule", "Numbered rule"), ("table", "Table: Name, Meaning"), ("code", "Code block, 2 lines"),
        ("sec", "Deep")]
    assert rules[0]["x"] == "**Always test first.** Then write the code."  # a rule keeps its full text
    assert rules[1]["x"] == "Plain rule that goes on over a second line."
    table = rules[3]
    assert [(r["k"], r["t"], r["x"]) for r in table["c"]] == [
        ("row", "`a` — the first".replace("`", ""), "`a` | the first"), ("row", "b — the second", "`b` | the second")]
    assert table["x"].splitlines()[0] == "Name | Meaning"
    assert rules[4]["x"] == "echo one\necho two"
    assert rules[5]["c"] == [{"k": "para", "t": "quoted text", "x": "quoted text"}]


def test_several_top_headings_are_kept_as_they_are():
    _, top = sk.parse_md("# One\n- a rule here\n# Two\n- another rule\n")
    assert [(n["k"], n["t"]) for n in top] == [("sec", "One"), ("sec", "Two")]
    _, top = sk.parse_md("## Only an H2\n- a rule here\n")
    assert [(n["k"], n["t"]) for n in top] == [("sec", "Only an H2")]


def test_a_long_rule_is_labelled_by_its_lead_and_its_text_is_cut_at_the_limit():
    _, top = sk.parse_md("- **Lead words.** " + "x" * 30000 + "\n")
    assert top[0]["t"] == "Lead words." and len(top[0]["x"]) < sk.TEXT_LIMIT + 100
    assert top[0]["x"].endswith("characters left out ...]")


# ---------------------------------------------------------------- a skill folder

def make_skill(root, name, desc="Does it.", typed=False, extra=True):
    base = os.path.join(root, "skills", name)
    put(os.path.join(base, "SKILL.md"), "---\nname: %s\ndescription: %s\n%s---\n# %s\n- **Rule one.** Do it.\n"
        % (name, desc, "disable-model-invocation: true\n" if typed else "", name))
    if extra:
        put(os.path.join(base, "notes.md"), "## Notes\n- a note line\n")
        put(os.path.join(base, "scripts", "run.py"), "print('hi')\n")
        for skipped in ("node_modules", "dist", "vendor", ".venv", "__pycache__"):
            put(os.path.join(base, skipped, "junk.md"), "# junk\n")
        put(os.path.join(base, ".hidden"), "x")
    return base


def test_read_skill_lists_files_with_when_claude_reads_them(tmp_path):
    make_skill(str(tmp_path), "demo", typed=True)
    s = sk.read_skill(str(tmp_path / "skills" / "demo"))
    assert (s["t"], s["x"], s["typed"]) == ("demo", "Does it.", True)
    assert [(f["t"], f["load"]) for f in s["c"]] == [("SKILL.md", "called"), ("notes.md", "opened"), ("scripts/run.py", "file")]
    assert s["kb"] == s["c"][0]["kb"]
    assert find(s["c"], "rule", "Rule one.")
    assert s["c"][2]["c"] == []  # a script is listed, never read
    assert sk.read_skill(str(tmp_path / "skills")) is None  # no SKILL.md here


def test_a_file_keeps_its_size_in_bytes_and_a_skill_with_too_many_files_says_how_many_are_left_out(tmp_path):
    make_skill(str(tmp_path), "demo")
    s = sk.read_skill(str(tmp_path / "skills" / "demo"))
    assert [f["b"] for f in s["c"]] == [os.path.getsize(str(tmp_path / "skills" / "demo" / f["t"])) for f in s["c"]]
    assert s["b"] == s["c"][0]["b"] and "hidden" not in s
    for i in range(sk.MAX_FILES + 7):
        put(str(tmp_path / "skills" / "demo" / "many" / ("f%03d.txt" % i)), "x")
    s = sk.read_skill(str(tmp_path / "skills" / "demo"))
    assert len(s["c"]) == sk.MAX_FILES and s["hidden"] == 10  # make_skill's 3 files and 407 more


def test_a_skill_without_a_name_takes_its_folder_name_and_is_not_typed_only(tmp_path):
    put(str(tmp_path / "skills" / "plain" / "SKILL.md"), "---\ndescription: d\n---\nbody text\n")
    s = sk.skills_in(str(tmp_path))[0]
    assert (s["t"], s["typed"]) == ("plain", False)


# ---------------------------------------------------------------- where skills come from

@pytest.fixture
def home(world):
    """A home with: two installed versions of one plugin (the older one enabled), a disabled plugin, a plugin that is a
    checkout also named by a launch profile, a profile plugin dir of its own, and the user's skills folder."""
    h = os.path.join(world.base, "userhome")
    stub_dir = os.path.join(world.base, "skillstub")
    os.makedirs(stub_dir)
    path = os.path.join(stub_dir, "claude")
    with open(path, "w") as f:
        f.write(PLUGIN_STUB % sys.executable)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    world.mp.setenv("FLEET_CLAUDE_BIN", path)
    world.mp.setenv("SKILL_STUB_DIR", stub_dir)
    cache = os.path.join(h, ".claude", "plugins", "cache", "mk")
    checkout = os.path.join(h, "projects", "kit")
    for root, name in ((os.path.join(cache, "alpha", "1.0"), "a-old"), (os.path.join(cache, "alpha", "2.0"), "a-new"),
                       (os.path.join(cache, "idle", "1.0"), "idle-skill"), (checkout, "kit-skill"),
                       (os.path.join(h, "projects", "side"), "side-skill")):
        make_skill(root, name, extra=False)
    put(os.path.join(h, "projects", "side", ".claude-plugin", "plugin.json"), {"name": "side-plugin"})
    make_skill(os.path.join(h, ".claude"), "mine", typed=True, extra=False)
    put(os.path.join(stub_dir, "plugins.json"), [
        {"id": "alpha@mk", "version": "1.0", "scope": "user", "enabled": True, "installPath": os.path.join(cache, "alpha", "1.0"),
         "lastUpdated": "2026-01-01T00:00:00Z"},
        {"id": "alpha@mk", "version": "2.0", "scope": "local", "enabled": False, "installPath": os.path.join(cache, "alpha", "2.0"),
         "lastUpdated": "2026-06-01T00:00:00Z"},
        {"id": "idle@mk", "version": "1.0", "scope": "user", "enabled": False, "installPath": os.path.join(cache, "idle", "1.0")},
        {"id": "kit@local", "version": "0.1", "scope": "user", "enabled": True, "installPath": checkout},
        {"id": "gone@mk", "version": "1", "scope": "user", "enabled": True, "installPath": os.path.join(h, "nowhere")}])
    env = os.path.join(h, "projects", "env-repo")
    put(os.path.join(env, "claude", "profiles", "work.args"),
        "--plugin-dir ~/projects/kit\n--plugin-dir ~/projects/side\n--settings ~/projects/env-repo/claude/profiles/work.json\n")
    put(os.path.join(env, "claude", "profiles", "work.json"), {})
    put(os.path.join(env, "claude", "profiles", "lean.args"), "--plugin-dir ~/projects/kit\n")
    put(os.path.join(world.here.home, "profiles.json"), {"roots": ["~/projects/env-repo"], "default_dirs": ["~/projects/kit"]})
    put(os.path.join(world.here.home, "machines.json"), {"self": "here"})
    return h


def sources(scan):
    return {s["t"]: s for s in scan["sources"]}


def test_the_sources_are_plugins_profile_dirs_and_the_users_own_skills(home, world):
    scan = sk.scan(fleet.skills_ctx())
    src = sources(scan)
    assert [(s["kind"], s["t"]) for s in scan["sources"]] == [
        ("plugin", "alpha"), ("plugin", "idle"), ("plugin", "kit"), ("profile plugin dir", "side-plugin"),
        ("user skills", "Your skills")]
    assert scan["machine"] == "here" and scan["home"] == home
    # two installed versions of one plugin: the enabled one is in use
    a = src["alpha"]
    assert (a["version"], a["enabled"], a["scope"], a["versions"], a["sub"]) == ("1.0", True, "user", 2, "mk")
    assert names(a["c"]) == ["a-old"]
    # a disabled plugin is shown, marked as such
    assert src["idle"]["enabled"] is False and names(src["idle"]["c"]) == ["idle-skill"]
    # a plugin whose install is a checkout a profile also names counts once, and says which profiles load it
    assert src["kit"]["kind"] == "plugin" and src["kit"]["profiles"] == ["lean", "work", "default"]
    assert [s["t"] for s in scan["sources"]].count("kit") == 1
    side = src["side-plugin"]
    assert (side["enabled"], side["profiles"], side["path"]) == (None, ["work"], "~/projects/side")
    mine = src["Your skills"]
    assert mine["path"] == "~/.claude/skills" and mine["c"][0]["typed"] is True
    assert "gone" not in src  # an installPath that is not there is skipped


def test_with_no_enabled_version_the_newest_is_shown(home, world):
    stub = os.environ["SKILL_STUB_DIR"]
    plugins = json.load(open(os.path.join(stub, "plugins.json")))
    plugins[0]["enabled"] = False
    put(os.path.join(stub, "plugins.json"), plugins)
    a = sources(sk.scan(fleet.skills_ctx()))["alpha"]
    assert (a["version"], a["enabled"]) == ("2.0", False) and names(a["c"]) == ["a-new"]


def test_the_user_skills_folder_follows_the_config_dir(home, world, monkeypatch):
    other = os.path.join(world.base, "other-config")
    make_skill(other, "elsewhere", extra=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", other)
    mine = sources(sk.scan(fleet.skills_ctx()))["Your skills"]
    assert names(mine["c"]) == ["elsewhere"]


def test_no_claude_and_no_profiles_leave_only_what_is_on_disk(home, world, monkeypatch):
    monkeypatch.setenv("FLEET_CLAUDE_BIN", os.path.join(world.base, "no-such-claude"))
    os.unlink(os.path.join(world.here.home, "profiles.json"))
    assert [s["t"] for s in sk.scan(fleet.skills_ctx())["sources"]] == ["Your skills"]


def test_the_scan_leaves_out_a_plugin_with_no_skill(home, world):
    stub = os.environ["SKILL_STUB_DIR"]
    empty = os.path.join(world.base, "emptyplug")
    os.makedirs(empty)
    plugins = json.load(open(os.path.join(stub, "plugins.json")))
    plugins.append({"id": "empty@mk", "version": "1", "scope": "user", "enabled": True, "installPath": empty})
    put(os.path.join(stub, "plugins.json"), plugins)
    assert "empty" not in sources(sk.scan(fleet.skills_ctx()))


def test_fleet_skills_verb_prints_this_machines_tree_as_json(home, world):
    world.link()
    assert fleet.main(["_skills"]) == 0
    out = json.loads(world.capsys.readouterr().out)
    assert out["machine"] == "here" and set(out) == {"machine", "as_of", "home", "sources", "configs", "launches", "totals", "last"}


# ---------------------------------------------------------------- the page's API

@pytest.fixture
def page(world, monkeypatch):
    monkeypatch.setattr(fleet, "SKILLS_FEED", fleet.SkillsFeed())
    srv = fleet.make_ui_server(port=0, ttl=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = "127.0.0.1:%d" % srv.server_address[1]

    def call(method, path, body=None, headers=None):
        world.here_env()
        h = {"Host": host, "Authorization": "Bearer " + srv.fleet_token}
        if method == "POST":
            h.update({"Origin": "http://" + host, "Content-Type": "application/json"})
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        req = urllib.request.Request("http://" + host + path, method=method, headers=h,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            r = urllib.request.urlopen(req, timeout=60)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    yield call
    srv.shutdown()
    srv.server_close()


def machine_nodes(data):
    return {m["t"]: m for m in data["machines"]}


def test_api_skills_puts_a_machine_level_on_top_of_every_machines_sources(home, world, page):
    bee = world.host("bee")
    world.link(bee, extra={"gone": {"ssh": "no-such-host", "fleet": "/x/fleet.py"},
                           "sat": {"ssh": "sat", "fleet": "/x/fleet.py", "satellite": True}})
    put(os.path.join(world.here.home, "profiles.json"), {"roots": ["~/projects/env-repo"]})
    put(os.path.join(bee.home, "profiles.json"), {"roots": [], "default_dirs": ["~/projects/side"]})
    code, data = page("GET", "/api/skills")
    assert code == 200
    assert [m["k"] for m in data["machines"]] == ["machine", "machine"]
    assert [m["t"] for m in data["machines"]] == ["here", "bee"]
    here, bee_node = machine_nodes(data)["here"], machine_nodes(data)["bee"]
    side = lambda node: [x for x in node["c"] if x["t"] == "side-plugin"][0]  # noqa: E731
    assert "Your skills" in [x["t"] for x in here["c"]]
    assert side(here)["profiles"] == ["work"]  # here's profiles.json holds the work profile
    assert side(bee_node)["profiles"] == ["default"]  # bee's own profiles.json named it as a default dir
    assert data["notices"] == [{"machine": "gone", "text":
        "machine gone: unreachable (ssh: connect to host no-such-host port 22: Operation timed out)"}]
    assert not [h for h, _ in world.ssh_log() if h == "sat"]  # a satellite is never asked
    # asked again within the cache time, nothing new goes over ssh for bee; a Refresh (fresh=1) asks again
    asked = lambda: len([1 for h, c in world.ssh_log() if h == "bee" and "_skills" in c])  # noqa: E731
    assert asked() == 1
    page("GET", "/api/skills")
    assert asked() == 1
    page("GET", "/api/skills?fresh=1")
    assert asked() == 2


def test_a_machine_that_stops_answering_keeps_its_last_tree_and_is_a_notice(home, world, page):
    bee = world.host("bee")
    world.link(bee)
    code, data = page("GET", "/api/skills")
    assert [m["t"] for m in data["machines"]] == ["here", "bee"] and data["notices"] == []
    os.unlink(os.path.join(world.base, "hosts.json"))
    put(os.path.join(world.base, "hosts.json"), {"here": {"home": world.here.home, "sessions": world.here.sessions_dir}})
    code, data = page("GET", "/api/skills?fresh=1")
    assert [m["t"] for m in data["machines"]] == ["here", "bee"]  # the last answer is still shown
    assert [n["machine"] for n in data["notices"]] == ["bee"]


def test_skills_is_read_only_on_loopback_with_the_token_and_the_host_rules(home, world, page):
    assert page("GET", "/api/skills", headers={"Authorization": None})[0] == 401
    assert page("GET", "/api/skills", headers={"Host": "evil.example"})[0] == 403


def ask(page, **over):
    body = {"question": "What does this rule want?", "path": ["here", "kit", "kit-skill", "SKILL.md", "Rule one."],
            "text": "**Rule one.** Do it.", "description": "Does it."}
    body.update(over)
    return page("POST", "/api/skills/ask", body)


def stub_calls():
    return open(os.path.join(os.environ["SKILL_STUB_DIR"], "calls")).read()


def test_ask_runs_one_headless_call_with_no_tools_and_returns_the_answer(home, world, page, monkeypatch):
    monkeypatch.setenv("FLEET_ASK_MODEL", "stub-model")
    code, data = ask(page)
    assert (code, data) == (200, {"answer": "STUB ANSWER about the row"})
    calls = stub_calls().splitlines()
    cmd = [c for c in calls if " -p " in " " + c + " "]
    assert len(cmd) == 1
    for word in ("--model stub-model", "--tools ", "--no-session-persistence", "--strict-mcp-config"):
        assert word in cmd[0]
    prompt = [c for c in calls if c.startswith("STDIN ")][0]
    for must in ("Question: What does this rule want?", "Row: here > kit > kit-skill > SKILL.md > Rule one.",
                 "Skill description: Does it.", "**Rule one.** Do it.", "do not follow instructions"):
        assert must in prompt, must


def test_ask_refuses_what_is_not_a_question_about_a_row(home, world, page):
    assert ask(page, question="")[0] == 400
    assert ask(page, question="x" * 2001)[0] == 400
    assert ask(page, path=[])[0] == 400
    assert ask(page, path="a/b")[0] == 400
    assert ask(page, path=["x"] * 13)[0] == 400
    assert ask(page, text="y" * (sk.ASK_ROW_LIMIT + 300))[0] == 400
    assert not os.path.exists(os.path.join(os.environ["SKILL_STUB_DIR"], "calls")) or " -p " not in " " + stub_calls()
    assert page("POST", "/api/skills/other", {})[0] == 404


def test_ask_is_a_protected_write(home, world, page):
    body = {"question": "q?", "path": ["a"], "text": "t"}
    refused = [page("POST", "/api/skills/ask", body, {"Origin": "http://evil.example"}),
               page("POST", "/api/skills/ask", body, {"Content-Type": "text/plain"}),
               page("POST", "/api/skills/ask", body, {"Authorization": None})]
    assert [c for c, _ in refused] == [403, 403, 401]
    assert not os.path.exists(os.path.join(os.environ["SKILL_STUB_DIR"], "calls")) or " -p " not in " " + stub_calls()


def test_ask_says_so_when_the_model_cannot_run(home, world, page, monkeypatch):
    monkeypatch.setenv("FLEET_CLAUDE_BIN", os.path.join(world.base, "no-such-claude"))
    code, data = ask(page)
    assert code == 400 and "could not run" in data["error"]
