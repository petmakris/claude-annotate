"""Skills control: what a plugin or skill costs every session, the changes the Skills view makes (plugin on and off, a
skill's mode, a description, a file), what is read only, undo, commit, the overrides file claude/install honours, and
the page's /api/skills/op over HTTP and over ssh. Every home, plugin and repository is made up under a temp folder."""
import json
import os
import subprocess

import pytest

from fleet_testkit import fleet, world  # noqa: F401
from test_fleet_skills import home, make_skill, page, put, sources  # noqa: F401

import fleet_skills as sk
import fleet_skills_ctl as ctl

FOOT = "plugin cache"


def ctx():
    return fleet.skills_ctx()


def settings_path(h, account=".claude"):
    return os.path.join(h, account, "settings.json")


def jread(path):
    with open(path) as f:
        return json.load(f)


def git_init(path):
    run = lambda *a: subprocess.run(["git", "-C", path] + list(a), check=True, capture_output=True)  # noqa: E731
    run("init", "-q", ".")
    run("config", "user.email", "t@t")  # the page's own commit runs in this repo too, under a HOME with no identity
    run("config", "user.name", "t")
    run("add", "-A")
    run("commit", "-qm", "init")


def op(name, **kw):
    return ctl.run(ctx(), dict(kw, op=name))


def do(changes):
    """preview then apply, as the page does; returns the apply answer."""
    p = op("preview", changes=changes)
    assert "error" not in p, p
    return op("apply", changes=changes, token=p["token"])


@pytest.fixture
def acct(home):
    put(settings_path(home), {"enabledPlugins": {"alpha@mk": True, "idle@mk": False, "kit@local": True}, "model": "x"})
    return home


def skill_path(h, rel):
    return "~/" + rel


# ---------------------------------------------------------------- cost

def test_the_token_estimate_matches_what_claude_code_measured():
    # `claude -p /context` listed audit-code-health (name 17, description 434 characters) at about 150 tokens,
    # audit-demo (10 + 660) at about 230: one token per 3 characters
    assert sk.listing_tokens("x" * 17, "d" * 434) == 151
    assert sk.listing_tokens("x" * 10, "d" * 660) == 224
    assert sk.listing_tokens("name", "d" * 5000) == sk.listing_tokens("name", "d" * sk.DESC_CAP)  # the listing cuts at 1536
    assert sk.listing_tokens("name", "d" * 100, name_only=True) == sk.est_tokens(4)


def test_the_scan_prices_every_skill_per_account_and_totals_per_launch(acct):
    scan = sk.scan(ctx())
    by = sources(scan)
    cfg = {c["name"]: c for c in scan["configs"]}["~/.claude"]
    assert cfg["plugins"] == {"alpha@mk": True, "idle@mk": False, "kit@local": True}
    a_new = by["alpha"]["c"][0]
    assert a_new["q"] == "alpha:a-old" or a_new["q"].startswith("alpha:")
    assert a_new["tl"] == sk.listing_tokens(a_new["q"], "Does it.") and a_new["tn"] < a_new["tl"]
    assert by["alpha"]["on"]["~/.claude"] is True and by["idle"]["on"]["~/.claude"] is False
    assert by["idle"]["c"][0]["cost"]["~/.claude"] == 0       # a plugin that is off adds nothing
    mine = by["Your skills"]["c"][0]
    assert (mine["typed"], mine["mode"]["~/.claude"], mine["cost"]["~/.claude"]) == (True, "typed", 0)
    assert scan["totals"]["~/.claude"]["default"] == sum(
        s["cost"]["~/.claude"] for src in scan["sources"] if src["kind"] != "project skills"
        and (src["kind"] != "profile plugin dir" or src["key"] in scan["launches"][0]["dirs"]) for s in src["c"])
    assert [l["name"] for l in scan["launches"]] == ["default", "lean", "work"]


def test_a_launch_profile_that_switches_a_plugin_off_pins_it(acct):
    put(os.path.join(acct, "projects", "env-repo", "claude", "profiles", "work.json"),
        {"enabledPlugins": {"alpha@mk": False}})
    by = sources(sk.scan(ctx()))
    assert by["alpha"]["pinned"] == ["work"]


# ---------------------------------------------------------------- plugin on and off

def test_a_plugin_switch_writes_the_account_settings_records_it_and_reads_it_back(acct):
    r = do([{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}])
    assert r["all_ok"] and r["confirmed"][0]["ok"]
    s = jread(settings_path(acct))
    assert s["enabledPlugins"]["idle@mk"] is True and s["model"] == "x"       # nothing else is touched
    assert jread(ctl.overrides_path(ctx()))["~/.claude/settings.json"]["enabledPlugins"] == {"idle@mk": True}
    assert oct(os.stat(ctl.journal_path(ctx())).st_mode & 0o777) == "0o600"
    assert sources(sk.scan(ctx()))["idle"]["on"]["~/.claude"] is True


def test_the_preview_says_what_the_change_does_to_every_session_before_anything_is_written(acct):
    before = open(settings_path(acct)).read()
    p = op("preview", changes=[{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}])
    assert open(settings_path(acct)).read() == before
    t = sk.scan(ctx())["totals"]["~/.claude"]["default"]
    idle_tokens = sources(sk.scan(ctx()))["idle"]["c"][0]["tl"]
    assert p["cost"]["~/.claude"]["default"] == [t, t + idle_tokens]
    assert '+    "idle@mk": true' in p["settings"][0]["diff"] and "-    \"idle@mk\": false" in p["settings"][0]["diff"]


def test_apply_refuses_when_the_disk_changed_after_the_preview(acct):
    ch = [{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}]
    p = op("preview", changes=ch)
    s = jread(settings_path(acct))
    s["enabledPlugins"]["idle@mk"] = True
    put(settings_path(acct), s)
    out = op("apply", changes=ch, token=p["token"])
    assert "changed on disk" in out["error"] or "nothing would change" in out["error"]
    out = op("apply", changes=[{"kind": "plugin", "cfg": "~/.claude", "id": "alpha@mk", "on": False}], token=p["token"])
    assert "changed on disk" in out["error"]


def test_a_plugin_folder_loaded_by_a_profile_is_switched_through_its_inline_id(acct):
    do([{"kind": "plugin", "cfg": "~/.claude", "id": "side-plugin@inline", "on": False}])
    assert jread(settings_path(acct))["enabledPlugins"]["side-plugin@inline"] is False
    assert sources(sk.scan(ctx()))["side-plugin"]["on"]["~/.claude"] is False


def test_accounts_that_share_a_settings_file_are_one_account_with_shared_names(acct):
    os.makedirs(os.path.join(acct, ".claude-b"))
    os.symlink(settings_path(acct), settings_path(acct, ".claude-b"))
    cfgs = sk.config_dirs(ctx())
    assert [c["name"] for c in cfgs] == ["~/.claude"] and cfgs[0]["shared"] == ["~/.claude-b"]
    do([{"kind": "plugin", "cfg": "~/.claude-b", "id": "idle@mk", "on": True}])   # the shared name finds the account
    assert os.path.islink(settings_path(acct, ".claude-b")) and jread(settings_path(acct))["enabledPlugins"]["idle@mk"]


def test_an_unknown_account_plugin_or_kind_is_refused(acct):
    for ch in ({"kind": "plugin", "cfg": "~/.nope", "id": "idle@mk", "on": True},
               {"kind": "plugin", "cfg": "~/.claude", "id": "nope@mk", "on": True},
               {"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": "yes"},
               {"kind": "rm"}):
        assert "error" in op("preview", changes=[ch])
    assert "error" in op("preview", changes=[])


# ---------------------------------------------------------------- a skill's mode

def test_a_skill_outside_a_plugin_is_set_with_skill_overrides(acct):
    mine = "~/.claude/skills/mine"
    make_skill(os.path.join(acct, ".claude"), "free", extra=False)
    free = "~/.claude/skills/free"
    do([{"kind": "mode", "cfg": "~/.claude", "skill": free, "mode": "name"}])
    assert jread(settings_path(acct))["skillOverrides"] == {"free": "name-only"}
    assert sources(sk.scan(ctx()))["Your skills"]["c"][0]["mode"]["~/.claude"] in ("name", "on", "typed")
    do([{"kind": "mode", "cfg": "~/.claude", "skill": free, "mode": "off"}])
    assert jread(settings_path(acct))["skillOverrides"] == {"free": "off"}
    do([{"kind": "mode", "cfg": "~/.claude", "skill": free, "mode": "on"}])
    assert "skillOverrides" not in jread(settings_path(acct))                       # on is the absence of an entry
    assert "skillOverrides" not in jread(ctl.overrides_path(ctx())).get("~/.claude/settings.json", {})
    do([{"kind": "mode", "cfg": "~/.claude", "skill": free, "mode": "typed"}])
    assert jread(settings_path(acct))["skillOverrides"] == {"free": "user-invocable-only"}
    assert mine


def test_a_skill_typed_only_in_its_file_gets_listed_again_by_editing_that_file(acct):
    mine = "~/.claude/skills/mine"
    p = op("preview", changes=[{"kind": "mode", "cfg": "~/.claude", "skill": mine, "mode": "on"}])
    assert "-disable-model-invocation: true" in p["files"][0]["diff"]
    assert any("every account" in w for w in p["warnings"])
    do([{"kind": "mode", "cfg": "~/.claude", "skill": mine, "mode": "on"}])
    assert "disable-model-invocation" not in open(os.path.join(acct, ".claude/skills/mine/SKILL.md")).read()
    assert sources(sk.scan(ctx()))["Your skills"]["c"][0]["mode"]["~/.claude"] == "on"


def test_a_plugin_skill_is_typed_only_by_its_frontmatter_when_the_folder_is_writable(acct):
    kit = "~/projects/kit/skills/kit-skill"
    do([{"kind": "mode", "cfg": "~/.claude", "skill": kit, "mode": "typed"}])
    assert "disable-model-invocation: true" in open(os.path.join(acct, "projects/kit/skills/kit-skill/SKILL.md")).read()
    assert "error" in op("preview", changes=[{"kind": "mode", "cfg": "~/.claude", "skill": kit, "mode": "off"}])
    assert not os.path.exists(ctl.overrides_path(ctx())) or "skillOverrides" not in open(ctl.overrides_path(ctx())).read()


def test_a_skill_of_an_installed_plugin_copy_cannot_be_changed_and_says_where_the_source_is(acct):
    put(os.path.join(acct, ".claude", "plugins", "known_marketplaces.json"), {"mk": {"source": {"source": "github", "repo": "someone/mk"}}})
    a = sources(sk.scan(ctx()))["alpha"]
    assert "plugin cache" in a["ro"] and "someone/mk" in a["ro"]
    path = a["c"][0]["path"]
    for ch in ({"kind": "mode", "cfg": "~/.claude", "skill": path, "mode": "typed"},
               {"kind": "description", "skill": path, "text": "new"},
               {"kind": "file", "path": path + "/SKILL.md", "text": "x", "base": "y"}):
        out = op("preview", changes=[ch])
        assert "plugin cache" in out["error"]


# ---------------------------------------------------------------- text edits

def test_a_description_replaces_a_folded_block_and_quotes_what_yaml_would_misread():
    text = "---\nname: n\ndescription: >\n  one\n  two\ndisable-model-invocation: true\n---\nbody\n"
    out = ctl.set_description(text, "Plain words here")
    assert out == "---\nname: n\ndescription: Plain words here\ndisable-model-invocation: true\n---\nbody\n"
    assert 'description: "Use when: a colon follows"' in ctl.set_description(text, "Use when: a colon follows")
    assert sk.parse_md(ctl.set_description(text, "Use when: a colon follows"))[0]["description"] == "Use when: a colon follows"
    assert ctl.set_typed("---\nname: n\n---\nb\n", True) == "---\nname: n\ndisable-model-invocation: true\n---\nb\n"
    assert ctl.set_typed(text, False) == "---\nname: n\ndescription: >\n  one\n  two\n---\nbody\n"
    with pytest.raises(ctl.CtlError):
        ctl.set_typed("no frontmatter\n", True)


def test_a_file_edit_shows_a_diff_needs_the_text_it_was_read_from_and_changes_the_cost(acct):
    kit = "~/projects/kit/skills/kit-skill"
    got = op("file", path=kit + "/SKILL.md")
    assert got["ro"] == "" and "Does it." in got["text"]
    new = got["text"].replace("Does it.", "Does it, and a good deal more than that.")
    out = op("preview", changes=[{"kind": "file", "path": kit + "/SKILL.md", "text": new, "base": got["base"]}])
    assert "+description: Does it, and a good deal more than that." in out["files"][0]["diff"]
    assert out["cost"]["~/.claude"]["default"][1] > out["cost"]["~/.claude"]["default"][0]
    stale = op("preview", changes=[{"kind": "file", "path": kit + "/SKILL.md", "text": new, "base": "0" * 40}])
    assert "changed since it was read" in stale["error"]
    assert "error" in op("file", path="~/projects/kit/skills/kit-skill/../../../../../../etc/passwd")
    assert "error" in op("file", path="~/.claude/settings.json")                  # only a skill's own files


def test_a_description_change_is_priced_and_written_through_the_skill_file(acct):
    kit = "~/projects/kit/skills/kit-skill"
    r = do([{"kind": "description", "skill": kit, "text": "Short"}])
    assert r["all_ok"]
    s = [x for x in sources(sk.scan(ctx()))["kit"]["c"]][0]
    assert s["x"] == "Short" and s["tl"] == sk.listing_tokens(s["q"], "Short")


# ---------------------------------------------------------------- undo and commit

def test_undo_puts_back_the_last_change_and_refuses_after_a_later_edit(acct):
    kit = "~/projects/kit/skills/kit-skill"
    md = os.path.join(acct, "projects/kit/skills/kit-skill/SKILL.md")
    orig = open(md).read()
    r = do([{"kind": "mode", "cfg": "~/.claude", "skill": kit, "mode": "typed"},
            {"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}])
    assert ctl.last_change(ctx())["id"] == r["id"]
    u = op("undo", id=r["id"])
    assert all(c["ok"] for c in u["confirmed"])
    assert open(md).read() == orig and jread(settings_path(acct))["enabledPlugins"]["idle@mk"] is False
    assert ctl.last_change(ctx()) is None
    assert "idle@mk" not in json.dumps(jread(ctl.overrides_path(ctx())))
    r = do([{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}])
    s = jread(settings_path(acct)); s["enabledPlugins"]["idle@mk"] = False; put(settings_path(acct), s)
    assert "changed again" in op("undo", id=r["id"])["error"]
    assert "newest" in op("undo", id="c1")["error"]


def test_commit_takes_only_the_edited_file_one_line_no_trailer_and_leaves_other_work(acct):
    kit_root = os.path.join(acct, "projects", "kit")
    git_init(kit_root)
    put(os.path.join(kit_root, "OTHER.txt"), "someone else's work\n")
    kit = "~/projects/kit/skills/kit-skill"
    r = do([{"kind": "description", "skill": kit, "text": "Shorter"}])
    last = ctl.last_change(ctx())
    assert last["files"][0]["clean_before"] is True and last["files"][0]["repo"] == "~/projects/kit"
    assert "one line" in op("commit", id=r["id"], message="a\nb")["error"]
    out = op("commit", id=r["id"], message="skills: kit-skill description shorter")
    assert out["commits"][0]["pushed"] is False
    log = subprocess.run(["git", "-C", kit_root, "log", "-1", "--stat", "--format=%B"], capture_output=True, text=True).stdout
    assert log.strip().splitlines()[0] == "skills: kit-skill description shorter" and "SKILL.md" in log and "OTHER.txt" not in log
    assert "?? OTHER.txt" in subprocess.run(["git", "-C", kit_root, "status", "--short"], capture_output=True, text=True).stdout
    assert "nothing of this change" in op("commit", id=r["id"], message="again")["error"]


def test_a_file_that_already_had_uncommitted_changes_is_saved_but_never_committed_by_the_page(acct):
    kit_root = os.path.join(acct, "projects", "kit")
    git_init(kit_root)
    md = os.path.join(kit_root, "skills", "kit-skill", "SKILL.md")
    with open(md, "a") as f:
        f.write("someone's unfinished line\n")
    kit = "~/projects/kit/skills/kit-skill"
    p = op("preview", changes=[{"kind": "description", "skill": kit, "text": "Shorter"}])
    assert any("already has uncommitted changes" in w for w in p["warnings"])
    r = do([{"kind": "description", "skill": kit, "text": "Shorter"}])
    assert "nothing of this change" in op("commit", id=r["id"], message="skills: x")["error"]
    assert "someone's unfinished line" in open(md).read()


# ---------------------------------------------------------------- the survival of a switch

def test_the_choice_is_kept_where_the_env_install_reads_it(acct):
    do([{"kind": "plugin", "cfg": "~/.claude", "id": "alpha@mk", "on": False}])
    rec = jread(os.path.join(os.environ["FLEET_HOME"], "settings-overrides.json"))
    assert rec == {"~/.claude/settings.json": {"enabledPlugins": {"alpha@mk": False}}}


# ---------------------------------------------------------------- the page's route

def test_api_skills_op_runs_ops_and_the_scan_carries_the_last_change(acct, world, page):
    code, p = page("POST", "/api/skills/op", {"machine": "here", "op": "preview", "changes": [{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}]})
    assert code == 200 and p["token"]
    code, r = page("POST", "/api/skills/op", {"machine": "here", "op": "apply", "token": p["token"], "changes": [{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}]})
    assert code == 200 and r["all_ok"]
    code, data = page("GET", "/api/skills")
    here = data["machines"][0]
    assert here["last"]["id"] == r["id"] and here["configs"][0]["name"] == "~/.claude" and "totals" in here
    code, e = page("POST", "/api/skills/op", {"machine": "nowhere", "op": "preview", "changes": []})
    assert code == 400 and "no such machine" in e["error"]
    code, e = page("POST", "/api/skills/op", {"machine": "here", "op": "preview", "changes": [{"kind": "plugin", "cfg": "~/.nope", "id": "x", "on": True}]})
    assert code == 400 and "no account" in e["error"]


def test_api_skills_op_is_guarded_like_every_write(acct, world, page):
    body = {"machine": "here", "op": "preview", "changes": []}
    assert page("POST", "/api/skills/op", body, {"Origin": "http://evil.example"})[0] == 403
    assert page("POST", "/api/skills/op", body, {"Authorization": None})[0] == 401
    assert page("POST", "/api/skills/op", body, {"Content-Type": "text/plain"})[0] == 403


def test_an_op_for_another_machine_runs_there_over_ssh_and_keeps_its_records_there(acct, world, page):
    bee = world.host("bee")
    world.link(bee)
    ch = [{"kind": "plugin", "cfg": "~/.claude", "id": "idle@mk", "on": True}]
    code, p = page("POST", "/api/skills/op", {"machine": "bee", "op": "preview", "changes": ch})
    assert code == 200 and p["machine"] == "bee"                       # answered by bee's own process
    assert [c for hst, c in world.ssh_log() if hst == "bee" and "_skills_op" in c]
    code, r = page("POST", "/api/skills/op", {"machine": "bee", "op": "apply", "changes": ch, "token": p["token"]})
    assert code == 200 and r["all_ok"]
    assert os.path.exists(os.path.join(bee.home, "skills-changes.json"))
    assert not os.path.exists(os.path.join(world.here.home, "skills-changes.json"))   # nothing recorded on here
    code, e = page("POST", "/api/skills/op", {"machine": "bee", "op": "undo", "id": "c0"})
    assert code == 400 and "newest" in e["error"]


def test_skill_overrides_never_change_a_plugins_skill(acct):
    # measured with `claude -p /context`: a plugin skill listed under its own name stays listed whatever skillOverrides says
    s = jread(settings_path(acct))
    s["skillOverrides"] = {"a-old": "off", "mine": "off", "kit-skill": "name-only"}
    put(settings_path(acct), s)
    by = sources(sk.scan(ctx()))
    assert by["alpha"]["c"][0]["mode"]["~/.claude"] == "on" and by["kit"]["c"][0]["mode"]["~/.claude"] == "on"
    assert by["Your skills"]["c"][0]["mode"]["~/.claude"] == "off"      # a skill outside plugins obeys it
