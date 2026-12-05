"""Forwarding to home, the work-account refusal, pick and latest, and the draw entry (design 3.1, 8, 16)."""
import io
import json
import os
import subprocess

import pytest

from skills.icons import cli, common, forward, requests as rq
from skills.icons.tests.kit import run, run_json, set_config

REMOTE = "~/.local/share/icons-service/code/skills/icons/icons.py"


def mac(env):
    set_config(env, home="hub", remote_cli=REMOTE)


def test_the_forward_line_is_ssh_with_an_absolute_program_path(env):
    cfg = dict(common.DEFAULTS, home="hub", remote_cli=REMOTE)
    assert forward.line(cfg, "pick", ["bank, wallet", "--for", "billpod categories"]) == [
        "ssh", "-o", "ServerAliveInterval=30", "hub",
        "python3 ~/.local/share/icons-service/code/skills/icons/icons.py pick 'bank, wallet' --for 'billpod categories'"]


def test_a_home_verb_on_a_machine_that_is_not_home_is_forwarded(env, monkeypatch):
    mac(env)
    seen = {}

    class Proc:
        def __init__(self, argv, **kw):
            seen["argv"] = argv
            self.stdout = io.BytesIO(b'{"request": "r-81c0", "state": "open"}\n')
            self.stderr = io.BytesIO(b"")

        def wait(self):
            return 6

    monkeypatch.setattr(forward.subprocess, "Popen", Proc)
    code, out, err = run(["pick", "tooth", "--no-wait"])
    assert code == 6
    assert seen["argv"][-1] == "python3 %s pick tooth --no-wait" % REMOTE
    assert "asking hub (ssh) ..." in err and '"r-81c0"' in out


def test_ssh_failing_says_home_is_not_reachable_with_the_real_error(env, monkeypatch):
    mac(env)

    class Proc:
        def __init__(self, argv, **kw):
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"ssh: Could not resolve hostname hub: Name or service not known\n")

        def wait(self):
            return 255

    monkeypatch.setattr(forward.subprocess, "Popen", Proc)
    code, _, err = run(["pick", "tooth"])
    assert code == 5
    assert "hub is not reachable over ssh. Reads still work (icons find)." in err
    assert "Could not resolve hostname hub" in err


def test_a_local_file_argument_is_streamed_and_its_path_rewritten(env, monkeypatch):
    mac(env)
    pic = env["tmp"] / "drone.png"
    pic.write_bytes(b"png")
    sent = {}

    def fake_run(cmd, stdin=None, capture_output=True, **kw):
        import tarfile
        sent["cmd"] = cmd
        with tarfile.open(fileobj=io.BytesIO(stdin.read()), mode="r:gz") as tar:
            sent["names"] = tar.getnames()
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    class Proc:
        def __init__(self, argv, **kw):
            sent["argv"] = argv
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"")

        def wait(self):
            return 0

    monkeypatch.setattr(forward.subprocess, "Popen", Proc)
    code = forward.run(dict(common.DEFAULTS, home="hub", remote_cli=REMOTE), "add", [str(pic), "drone"],
                       out=io.StringIO(), err=io.StringIO(), run_=fake_run)
    assert code == 0 and sent["names"] == ["drone.png"]
    assert sent["cmd"][-1].startswith("mkdir -p ~/.local/state/icons/incoming/")
    remote = sent["argv"][-1]
    assert remote.startswith("python3 %s add ~/.local/state/icons/incoming/" % REMOTE)
    assert str(pic) not in remote and remote.endswith("/drone.png drone")


@pytest.mark.parametrize("verb", [["pick", "tooth"], ["draw", "air fryer"], ["keep", "r-1234", "1"],
                                  ["latest"], ["approve", "r-1234"], ["retire", "fluent/camera"],
                                  ["restore", "fluent/camera"], ["up"], ["worker"], ["spend"],
                                  ["import-env", "/tmp"], ["sync", "--push"]])
def test_a_work_account_gets_read_verbs_only_and_forwards_nothing(env, monkeypatch, verb):
    (env["tmp"] / "accounts").write_text("main-person\nalpha\nbeta\ndefault beta\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/tmp/u/.claude-work")
    mac(env)
    monkeypatch.setattr(forward.subprocess, "Popen", lambda *a, **k: pytest.fail("forwarded"))
    code, _, err = run(verb)
    assert code == 5
    assert "this session is on a work account (.claude-work). Home verbs are off. Ask the library's owner." in err
    assert run(["find", "camera"])[0] == 0


def test_personal_accounts_are_not_refused(env, monkeypatch):
    (env["tmp"] / "accounts").write_text("main-person\nalpha\nbeta\ndefault beta\n")
    for folder in ("/tmp/u/.claude", "/tmp/u/.claude-alpha", "/tmp/u/.claude-beta/"):
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", folder)
        assert common.refused_account() is None, folder
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert common.refused_account() is None


def test_an_account_named_in_the_config_is_refused_even_without_an_accounts_file(env, monkeypatch):
    set_config(env, refuse_accounts=[".claude-work"], accounts_file="")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/tmp/u/.claude-work")
    assert common.refused_account() == ".claude-work"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/tmp/u/.claude-other")
    assert common.refused_account() is None


def test_latest_without_a_request_returns_only_a_selection_made_with_no_request_open(env):
    assert run(["latest"])[0] == 3
    env["daemon"].put("selection", {"ref": "fluent/watch", "at": "2026-12-05T10:00:00Z"})
    code, data, _ = run_json(["latest"])
    assert code == 0 and data == {"selection": "fluent/watch", "at": "2026-12-05T10:00:00Z"}
    item = rq.create("pick", state="open", asks=["tooth"], **{"from": "session"})
    env["daemon"].put("ans-" + item["id"], {"action": "pick", "picks": {"tooth": "billpod-categories/dentist"}})
    env["daemon"].put("selection", {"ref": "billpod-categories/dentist", "request": item["id"]})
    assert run(["latest"])[0] == 3


def test_latest_with_a_request_reads_its_answer(env):
    item = rq.create("pick", state="open", asks=["tooth"], **{"from": "session"})
    code, data, _ = run_json(["latest", "--request", item["id"]])
    assert code == 6 and data["state"] == "open"
    env["daemon"].put("ans-" + item["id"], {"action": "pick", "picks": {"tooth": "billpod-categories/dentist"}})
    code, data, _ = run_json(["latest", "--request", item["id"]])
    assert code == 0 and data["state"] == "picked" and data["picks"] == {"tooth": "billpod-categories/dentist"}


def test_a_request_from_a_newer_program_exits_4(env):
    item = rq.create("pick", state="open", asks=["tooth"])
    env["daemon"].store["req-" + item["id"]]["proto"] = 3
    assert run(["latest", "--request", item["id"]])[0] == 4


def test_pick_waits_holding_the_stream_and_prints_the_picks(env):
    fake = env["daemon"]

    def answer():
        rid = next(a[4:] for a in fake.store if a.startswith("req-"))
        assert fake.store["req-" + rid]["waiting"] is True
        fake.put("ans-" + rid, {"action": "pick", "picks": {"bank": "billpod-categories/bank", "tooth": "billpod-categories/dentist"}})
        return ("item-changed", {"anchor": "ans-" + rid})

    fake.frames = [("connected", {}), answer]
    code, out, _ = run(["pick", "bank, tooth", "--for", "billpod categories", "--wait", "60"])
    assert code == 0
    lines = out.splitlines()
    assert lines[0].startswith("request  r-") and lines[0].endswith("open")
    assert lines[1].startswith("link     https://companion.example/s/icons/#r=r-")
    assert lines[-1].startswith("picked   bank -> billpod-categories/bank   tooth -> billpod-categories/dentist")
    item = next(v for k, v in fake.store.items() if k.startswith("req-"))
    assert item["waiting"] is False and item["state"] == "picked" and item["for"] == "billpod categories"


def test_pick_resume_returns_at_once_when_the_answer_exists(env):
    item = rq.create("pick", state="open", asks=["tooth"], **{"from": "session"})
    env["daemon"].put("ans-" + item["id"], {"action": "pick", "picks": {"tooth": "billpod-categories/dentist"}})
    code, out, _ = run(["pick", "--resume", item["id"]])
    assert code == 0 and "picked   tooth -> billpod-categories/dentist" in out


def test_a_headless_pick_files_the_request_records_the_nearest_and_exits_6(env, monkeypatch):
    monkeypatch.setenv("CLAUDE_LAUNCH_PROFILE", "job")
    code, data, _ = run_json(["pick", "bank, wallet, pocket watch", "--for", "billpod categories"])
    assert code == 6 and data["waiting"] is False
    assert data["nearest"]["bank"] == {"ref": "fluent/bank", "near": False}
    assert data["nearest"]["pocket watch"]["near"] is True
    pending = json.load(open("icons-pending.json"))
    assert {p["place"] for p in pending} == {"bank", "wallet", "pocket watch"}
    assert all(p["request"] == data["request"] for p in pending)


def test_apply_swaps_in_the_answers(env, monkeypatch):
    monkeypatch.setenv("CLAUDE_LAUNCH_PROFILE", "job")
    code, data, _ = run_json(["pick", "tooth"])
    rid = data["request"]
    page = env["tmp"] / "page.html"
    first = data["nearest"]["tooth"]["ref"]
    page.write_text('<img src="icon:%s">' % first)
    rows = json.load(open("icons-pending.json"))
    rows[0]["files"] = [str(page)]
    json.dump(rows, open("icons-pending.json", "w"))
    assert run(["apply", "icons-pending.json"])[0] == 6
    env["daemon"].put("ans-" + rid, {"action": "pick", "picks": {"tooth": "fluent/camera"}})
    code, data, _ = run_json(["apply", "icons-pending.json"])
    assert code == 0 and data["answered"] == 1 and page.read_text() == '<img src="icon:fluent/camera">'
    assert json.load(open("icons-pending.json")) == []


def test_a_draw_from_a_session_waits_for_approval_and_spends_nothing(env, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc")
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    code, out, err = run(["draw", "pocket watch", "--style", "glossy"])
    assert code == 6
    assert out.splitlines()[0].endswith("awaiting-approval   4 images   about $0.28 (estimate)")
    assert "nothing was spent" in err
    item = next(v for k, v in env["daemon"].store.items() if k.startswith("req-"))
    assert item["state"] == "awaiting-approval" and item["approved"] is None and item["from"] == "session"


def test_an_approved_draw_with_the_worker_down_exits_5(env):
    code, _, err = run(["draw", "air fryer", "--from", "tunatutor-admin"])
    assert code == 5 and "worker is down" in err


def test_an_admin_draw_behind_another_withdraws_after_the_queue_wait(env, monkeypatch):
    from skills.icons import worker
    monkeypatch.setattr(worker, "alive", lambda: 4242)
    busy = rq.create("draw", state="working", approved="page", text="x", **{"from": "page"})
    code, _, err = run(["draw", "air fryer", "--from", "tunatutor-admin", "--queue-wait", "0"])
    assert code == 5 and "another draw is running (%s). Withdrawn; try again in a minute." % busy["id"] in err
    mine = [v for v in env["daemon"].store.values() if isinstance(v, dict) and v.get("text") == "air fryer"][0]
    assert mine["state"] == "withdrawn" and mine["waiting"] is False


def test_draw_estimate(env, monkeypatch):
    monkeypatch.setenv("ICONS_DRAW", "gemini")
    code, data, _ = run_json(["draw", "drone", "-n", "2", "--estimate"])
    assert code == 0 and data["estimate"] == "about $0.14 (estimate)" and data["images"] == 2


def test_approve_needs_a_person_at_a_terminal(env):
    item = rq.create("draw", state="awaiting-approval", text="x", n=4)
    code, _, err = run(["approve", item["id"]])
    assert code == 2 and "press Draw on the page" in err


FAKE_SSH = r'''#!/usr/bin/env python3
"""A fake ssh: the program's verbs print the answer the test left; anything else runs in the fake home."""
import os, subprocess, sys
args = sys.argv[1:]
while args and args[0] == "-o":
    args = args[2:]
host, remote = args[0], args[1]
home = os.environ["FAKE_SSH_HOME"]
if remote.startswith("python3 "):
    verb = remote.split()[2]
    hook = os.path.join(home, "on-" + verb)
    if os.path.exists(hook):
        subprocess.run(["sh", hook], check=True, stdout=sys.stderr)
    sys.stdout.write(open(os.path.join(home, "answer-" + verb)).read())
    sys.exit(0)
sys.exit(subprocess.run(["sh", "-c", remote], env=dict(os.environ, HOME=home)).returncode)
'''


def fake_ssh(env, monkeypatch):
    """A fake `ssh` on PATH and its home folder, with the library at ~/projects/icons there."""
    bin_dir = env["tmp"] / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text(FAKE_SSH)
    (bin_dir / "ssh").chmod(0o755)
    home = env["tmp"] / "hub-home"
    (home / "projects").mkdir(parents=True)
    monkeypatch.setenv("PATH", "%s%s%s" % (bin_dir, os.pathsep, os.environ["PATH"]))
    monkeypatch.setenv("FAKE_SSH_HOME", str(home))
    mac(env)
    return home


def test_a_forwarded_draw_brings_its_candidate_files_into_this_machines_drafts(env, monkeypatch):
    home = fake_ssh(env, monkeypatch)
    drafts = home / "projects" / "icons" / "drafts" / "r-dd2d"
    drafts.mkdir(parents=True)
    for n in range(1, 5):
        (drafts / ("%d.webp" % n)).write_bytes(b"picture %d" % n)
        (drafts / ("%d.raw.webp" % n)).write_bytes(b"raw %d" % n)
    cands = [{"n": n, "file": "drafts/r-dd2d/%d.webp" % n, "clear": 0.9, "fake": True} for n in range(1, 5)]
    (home / "answer-draw").write_text(json.dumps({"request": "r-dd2d", "state": "ready", "candidates": cands}) + "\n")
    code, out, err = run(["draw", "pocket watch", "--json"])
    assert code == 0, err
    assert json.loads(out.strip().splitlines()[-1])["request"] == "r-dd2d"
    local = os.path.join(env["lib"], "drafts", "r-dd2d")
    assert sorted(os.listdir(local)) == ["1.raw.webp", "1.webp", "2.raw.webp", "2.webp",
                                         "3.raw.webp", "3.webp", "4.raw.webp", "4.webp"]
    assert open(os.path.join(local, "3.webp"), "rb").read() == b"picture 3"
    assert "copied 4 drawings of r-dd2d from hub" in err


def test_a_forwarded_keep_leaves_this_machines_clone_at_the_new_commit(env, monkeypatch, tmp_path):
    from skills.icons.tests.kit import git_init, git_out
    home = fake_ssh(env, monkeypatch)
    hub_lib = home / "projects" / "icons"
    import shutil
    shutil.copytree(env["lib"], hub_lib)
    git_init(hub_lib)
    shutil.rmtree(env["lib"])
    subprocess.run(["git", "clone", "-q", str(hub_lib), env["lib"]], check=True)
    (home / "on-keep").write_text(
        "cd %s && echo kept > kept.txt && git add kept.txt && git commit -q -m 'keep pocket-watch'\n" % hub_lib)
    (home / "answer-keep").write_text(json.dumps({"ref": "drawn/pocket-watch", "commit": "abc"}) + "\n")
    code, out, err = run(["keep", "r-dd2d", "1", "--id", "pocket-watch", "--json"])
    assert code == 0, err
    assert git_out(env["lib"], "rev-parse", "HEAD") == git_out(hub_lib, "rev-parse", "HEAD")
    assert open(os.path.join(env["lib"], "kept.txt")).read() == "kept\n"


def test_a_draft_archive_with_a_file_outside_its_own_folder_is_refused(env):
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("drafts/r-dd2d/../../evil.txt")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"evil"))
    answer = subprocess.CompletedProcess([], 0, stdout=buf.getvalue(), stderr=b"")
    cfg = dict(common.DEFAULTS, home="hub", remote_cli=REMOTE)
    with pytest.raises(common.IconsError) as e:
        forward.fetch_drafts(cfg, ["r-dd2d"], env["lib"], run_=lambda cmd, **kw: answer)
    assert "refused a draft archive from hub: drafts/r-dd2d/../../evil.txt" in e.value.message
    assert not os.path.exists(os.path.join(env["tmp"], "evil.txt"))
