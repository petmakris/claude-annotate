"""Finding old sessions (contract section 19): what each row says (real chat or hidden, day, title, fold), the
text the hub keeps for search, search itself, the made titles, and words that must stay on their machine."""
import json
import os
import sqlite3
import stat
import sys
import time

import pytest

from index_testkit import ROOT, hub, index_env, cluster, sid  # noqa: F401
import fleet_index_cli as cli  # noqa: E402
import fleet_index_hook as hook  # noqa: E402
import fleet_index_store as store  # noqa: E402
import fleet_index_text as textidx  # noqa: E402
import fleet_index_view as view  # noqa: E402
import fleet_work  # noqa: E402

LISTED = fleet_work.Rules(["me", "other"], [], None)


def row(**kw):
    base = {"sid": sid(1), "name": "", "name_source": "", "kind": "chat", "entrypoint": None, "turns": None,
            "first_prompt": None, "short_title": None, "updated": 1796400000.0, "ended": None, "started": 0}
    base.update(kw)
    return base


# ---------------------------------------------------------------- what a row says

def test_a_row_is_a_real_chat_unless_its_facts_say_who_started_it_or_that_nobody_asked():
    assert view.hidden_by(row(name="notes", name_source="custom", turns=3)) is None
    assert view.hidden_by(row(first_prompt="hello")) is None
    assert [view.hidden_by(row(kind=k, turns=2)) for k in ("job", "worker", "voice")] == ["job", "worker", "voice"]
    assert view.hidden_by(row(entrypoint="sdk-cli", first_prompt="Answer in two lines", turns=1)) == "tool"
    assert view.hidden_by(row(entrypoint="sdk-ts", turns=4)) == "tool"
    assert view.hidden_by(row(entrypoint="claude-desktop", turns=4)) is None
    assert view.hidden_by(row(entrypoint="cli", turns=0, name="named", name_source="custom")) == "empty"
    assert view.hidden_by(row()) == "empty"  # no prompt, no name, turns not counted yet
    v = view.view(row(kind="worker"))
    assert (v["real"], v["hidden_by"], v["hidden_why"]) == (False, "worker", "a script's one-shot call")


def test_a_sentence_for_a_name_shows_the_title_made_once_and_rows_of_one_day_and_title_fold_together():
    t = time.mktime((2026, 12, 4, 22, 19, 0, 0, 0, -1))
    said = row(name="you check why the delivery is blocked on Lungo, and I think…", name_source="prompt",
               short_title="Lungo delivery blocked", updated=t, turns=2)
    v = view.view(said)
    assert (v["title"], v["title_was"], v["day"], v["time"]) == (
        "Lungo delivery blocked", "you check why the delivery is blocked on Lungo, and I think…", "2026-12-04", "22:19")
    assert v["fold"] == "2026-12-04|lungo delivery blocked"
    own = view.view(row(name="mealy-watch-sync-help", name_source="custom", short_title="ignored", updated=t))
    assert (own["title"], own["title_was"]) == ("mealy-watch-sync-help", "")
    a = view.view(row(name="Claude Voice acceptance test", name_source="topic", updated=t))
    b = view.view(row(sid=sid(2), name="Claude Voice  acceptance test", name_source="topic", updated=t + 60))
    assert a["fold"] == b["fold"]
    other_day = view.view(row(name="Claude Voice acceptance test", name_source="topic", updated=t + 86400))
    assert other_day["fold"] != a["fold"]
    unmade = view.view(row(name="Read these image files in the current directory and tell me what they show",
                           name_source="prompt"))
    assert unmade["title"] == "Read these image files in the current directory and tell me…"


def test_the_list_carries_the_new_fields_and_hidden_0_leaves_out_what_is_not_a_real_chat(hub):
    hub.start("mac", sid(1), {"name": "watch help", "first_prompt": "my Garmin does not sync"})
    hub.start("mac", sid(2), {"name": "a one-shot", "first_prompt": "Answer in two lines", "entrypoint": "sdk-cli"})
    hub.start("mac", sid(3), {"name": "lungo-job", "name_source": "job", "kind": "job"})
    rows = store.list_rows(hub.con, limit=None)
    by = {r["sid"]: r for r in rows}
    assert (by[sid(2)]["entrypoint"], by[sid(2)]["hidden_by"], by[sid(3)]["hidden_by"]) == ("sdk-cli", "tool", "job")
    for k in view.FIELDS + ("short_title", "turns"):
        assert k in by[sid(1)]
    assert [r["sid"] for r in store.list_rows(hub.con, hidden=False)] == [sid(1)]


# ---------------------------------------------------------------- the kept text

def text_item(s, offset, end, *msgs, replace=False, **facts):
    return {"sid": s, "facts": facts, "text": {"offset": offset, "end": end, "replace": replace,
                                               "messages": [{"role": r, "text": t, "at": 1796400000.0 + i}
                                                            for i, (r, t) in enumerate(msgs)]}}


def test_text_is_appended_where_the_hubs_copy_ends_and_a_gap_answers_where_that_is(hub):
    hub.start("mac", sid(1))
    r = store.apply_text(hub.con, "mac", [text_item(sid(1), 0, 100, ("user", "my Garmin watch"), replace=True,
                                                    turns=1, entrypoint="cli")])
    assert r["results"] == [{"sid": sid(1), "outcome": "applied"}]
    assert (hub.row(sid(1))["turns"], hub.row(sid(1))["entrypoint"], store.text_upto(hub.con, sid(1))) == (1, "cli", 100)
    gap = store.apply_text(hub.con, "mac", [text_item(sid(1), 250, 300, ("user", "lost"))])
    assert gap["results"] == [{"sid": sid(1), "outcome": "need", "need": 100}]
    store.apply_text(hub.con, "mac", [text_item(sid(1), 100, 180, ("assistant", "Sync it from Garmin Connect"),
                                                turns=1)])
    assert sorted(store.search(hub.con, "connect")) == [sid(1)]
    assert store.search(hub.con, "lost") == {}
    store.apply_text(hub.con, "mac", [text_item(sid(1), 0, 40, ("user", "fresh start"), replace=True)])
    assert (store.search(hub.con, "garmin"), sorted(store.search(hub.con, "fresh"))) == ({}, [sid(1)])


def test_only_the_transcripts_machine_sends_facts_and_text_and_only_chats_keep_text(hub):
    hub.start("mac", sid(1))
    hub.start("mac", sid(2), {"kind": "job", "name": "j", "name_source": "job"})
    r = store.apply_text(hub.con, "main", [text_item(sid(1), 0, 10, ("user", "from elsewhere"), turns=9)])
    assert r["results"][0]["outcome"] == "not-machine" and hub.row(sid(1))["turns"] is None
    r = store.apply_text(hub.con, "mac", [text_item(sid(2), 0, 10, ("user", "a job's words"), turns=1),
                                          text_item(sid(9), 0, 10, ("user", "no row"))])
    assert [x["outcome"] for x in r["results"]] == ["kind", "no-session"]
    assert hub.row(sid(2))["turns"] == 1 and store.text_upto(hub.con, sid(2)) == 0


def test_a_machine_that_finds_a_session_is_work_masks_its_row_and_its_words_never_reach_the_store(hub, index_env):
    secret = "zebracorn-plan-7781"
    hub.start("mac", sid(1), {"name": secret, "name_source": "prompt", "first_prompt": secret + " please",
                              "cwd": "/w/" + secret, "account": "me"})
    store.set_titles(hub.con, {sid(1): secret + " title"})
    r = store.apply_text(hub.con, "mac", [text_item(sid(1), 0, 50, ("user", secret), work=True, turns=1)])
    assert r["results"][0]["outcome"] == "work-refused"
    got = hub.row(sid(1))
    assert (got["work"], got["first_prompt"], got["cwd"], got["account"], got["name"], got["short_title"],
            got["turns"]) == (True, None, None, None, "", None, 1)
    hub.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    hub.con.execute("VACUUM")
    for f in os.listdir(str(index_env / "fleet" / "index")):
        with open(str(index_env / "fleet" / "index" / f), "rb") as fh:
            assert secret.encode() not in fh.read(), f
    again = store.apply_text(hub.con, "mac", [text_item(sid(1), 0, 50, ("user", secret), replace=True)])
    assert again["results"][0]["outcome"] == "work-refused" and store.search(hub.con, secret) == {}


# ---------------------------------------------------------------- search

def test_every_word_must_be_said_somewhere_in_the_session_and_the_hit_is_the_line_that_says_most(hub):
    hub.start("mac", sid(1), {"name": "mealy-watch-sync-help"})
    hub.start("mac", sid(2), {"name": "music"})
    store.apply_text(hub.con, "mac", [
        text_item(sid(1), 0, 10, ("user", "Hello\nFortunately, my Garmin Watch app is not synchronizing\nthanks"),
                  ("assistant", "Open Garmin Connect, then Health Connect."), replace=True),
        text_item(sid(2), 0, 10, ("assistant", "the watch plays music"), replace=True)])
    hits = store.search(hub.con, "garmin")
    assert set(hits) == {sid(1)}
    assert hits[sid(1)] == {"line": "Fortunately, my Garmin Watch app is not synchronizing", "role": "user",
                            "at": 1796400000.0, "field": "said", "n": 2}
    assert set(store.search(hub.con, "watch")) == {sid(1), sid(2)}
    assert set(store.search(hub.con, "watch health")) == {sid(1)}  # two words, two messages, one session
    assert set(store.search(hub.con, "synchron")) == {sid(1)}      # a word matches the words it starts
    assert store.search(hub.con, "garmin music") == {}
    by_name = store.search(hub.con, "mealy-watch")
    assert by_name[sid(1)]["field"] == "name" and by_name[sid(1)]["line"] == "mealy-watch-sync-help"


def test_greek_is_found_without_its_accents_and_a_long_line_is_cut_round_the_word(hub):
    hub.start("main", sid(1))
    long = "x" * 300 + " the needle is here " + "y" * 300
    store.apply_text(hub.con, "main", [text_item(sid(1), 0, 10, ("user", "Θέλω να δω το ρολόι"),
                                                 ("assistant", long), replace=True)])
    assert set(store.search(hub.con, "ρολοι")) == {sid(1)}
    line = store.search(hub.con, "needle")[sid(1)]["line"]
    assert line.startswith("…") and line.endswith("…") and "the needle is here" in line and len(line) <= 162


# ---------------------------------------------------------------- the machine side

def owner_line(uuid, s):
    return json.dumps({"type": "session-owner", "accountUuid": uuid, "sessionId": s}) + "\n"


def write_transcript(path, s, prompts, answers=(), uuid=None, entrypoint="cli", cwd="/home/me/app"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        if uuid:
            f.write(owner_line(uuid, s))
        for i, p in enumerate(prompts):
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": p}, "entrypoint": entrypoint,
                                "cwd": cwd, "timestamp": "2026-12-04T10:%02d:00Z" % i}) + "\n")
            if i < len(answers):
                f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "text", "text": answers[i]}]}, "timestamp": "2026-12-04T10:%02d:30Z" % i}) + "\n")
    return path


def accounts(home, **uuids):
    """`.claude.json` files: `me` is ~/.claude's account, every other name a `~/.claude-<name>` folder's."""
    for name, uuid in uuids.items():
        path = os.path.join(home, ".claude.json") if name == "me" else os.path.join(home, ".claude-" + name,
                                                                                     ".claude.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"oauthAccount": {"accountUuid": uuid}}, f)


def test_a_transcript_written_by_an_account_no_listed_folder_holds_is_work_even_in_a_listed_folder(tmp_path):
    home = str(tmp_path)
    accounts(home, me="u-me", other="u-other", firm="u-firm")
    rules = fleet_work.Rules(["me", "other"], [], None, home=home)
    proj = os.path.join(home, ".claude", "projects", "-p")
    mine = write_transcript(os.path.join(proj, sid(1) + ".jsonl"), sid(1), ["hi"], uuid="u-other")
    firm = write_transcript(os.path.join(proj, sid(2) + ".jsonl"), sid(2), ["hi"], uuid="u-firm")
    unknown = write_transcript(os.path.join(proj, sid(3) + ".jsonl"), sid(3), ["hi"], uuid="u-nobody")
    old = write_transcript(os.path.join(proj, sid(4) + ".jsonl"), sid(4), ["hi"])
    assert [fleet_work.is_work("/home/me/app", t, rules) for t in (mine, firm, unknown, old)] == \
        [False, True, False, False]
    assert fleet_work.parent_job_id(home + "/.claude/jobs/cb7d7814/tmp/v343") == "cb7d7814"
    assert fleet_work.parent_job_id("/home/me/app") is None


def test_the_recorder_notes_how_a_session_started_and_a_job_of_a_work_session_is_work(index_env):
    fh = str(index_env / "fleet")
    rules = fleet_work.Rules(["me"], [], None, home=str(index_env / "home"))
    hk = {"hook_event_name": "SessionStart", "session_id": sid(5), "cwd": "/home/me/app"}
    e = hook.entry_for(hk, environ={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, fleet_home=fh, machine="mac", rules=rules)
    assert (e["fields"]["entrypoint"], e["fields"]["work"]) == ("sdk-cli", False)
    os.makedirs(os.path.join(fh, "index", "cache"), exist_ok=True)
    with open(os.path.join(fh, "index", "cache", "cb7d7814-0000-4000-8000-000000000000.json"), "w") as f:
        json.dump({"sid": "cb7d7814-0000-4000-8000-000000000000", "work": True}, f)
    job = dict(hk, session_id=sid(6), cwd=str(index_env / "home" / ".claude" / "jobs" / "cb7d7814" / "tmp" / "v1"))
    e = hook.entry_for(job, environ={}, fleet_home=fh, machine="mac", rules=rules)
    assert e["fields"]["work"] is True and "cwd" not in e["fields"]
    # with no transcript yet, the config folder in use stands for it
    e = hook.entry_for(dict(hk, session_id=sid(7)), environ={"CLAUDE_CONFIG_DIR": str(index_env / "home" / ".claude-firm")},
                       fleet_home=fh, machine="mac", rules=rules)
    assert e["fields"]["work"] is True


def test_sync_sends_what_is_new_and_a_work_sessions_words_stay_on_its_machine(hub, index_env):
    home = str(index_env / "home")
    accounts(home, me="u-me", firm="u-firm")
    proj = os.path.join(home, ".claude", "projects", "-p")
    chat = write_transcript(os.path.join(proj, sid(1) + ".jsonl"), sid(1), ["my Garmin watch"], ["Use Connect"],
                            uuid="u-me")
    write_transcript(os.path.join(proj, sid(2) + ".jsonl"), sid(2), ["the firm's garmin secret plan"], uuid="u-firm")
    write_transcript(os.path.join(proj, sid(3) + ".jsonl"), sid(3), ["a job"], entrypoint="sdk-cli")
    hub.start("mac", sid(1), {"first_prompt": "my Garmin watch", "account": "me"})
    hub.start("mac", sid(2), {"first_prompt": "the firm's garmin secret plan"})
    hub.start("mac", sid(3), {"kind": "job", "name": "j", "name_source": "job"})
    write_transcript(os.path.join(proj, sid(4) + ".jsonl"), sid(4), ["/firm-skill do it"], uuid="u-firm")
    hub.start("mac", sid(4), {"kind": "job", "name": "/firm-skill do it", "name_source": "prompt",
                              "first_prompt": "/firm-skill do it"})
    fh = str(index_env / "m-mac")
    rules = fleet_work.Rules(["me"], [], None, home=home)
    sent = []

    def send(batch):
        sent.append(batch)
        return store.apply_text(hub.con, batch["machine"], batch["items"])
    rep = textidx.sync(fh, "mac", send, every=True, home=home, rules=rules,
                       known=store.machine_rows(hub.con, "mac"))
    assert rep == {"sent": 3, "applied": 3, "refused": 0, "batches": 1}  # facts alone are taken too
    items = {i["sid"]: i for i in sent[0]["items"]}
    assert set(items) == {sid(1), sid(2), sid(4)}  # the job is not read; the firm's job is only masked
    assert items[sid(4)] == {"sid": sid(4), "facts": {"work": True}}
    assert (hub.row(sid(4))["work"], hub.row(sid(4))["name"], hub.row(sid(4))["first_prompt"]) == (True, "", None)
    assert items[sid(2)] == {"sid": sid(2), "facts": {"turns": 1, "entrypoint": "cli", "work": True}}
    assert "secret" not in json.dumps(sent)
    assert hub.row(sid(2))["work"] is True and hub.row(sid(2))["first_prompt"] is None
    assert set(store.search(hub.con, "garmin")) == {sid(1)}
    # a new turn sends only what is new
    with open(chat, "a") as f:
        f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "and the watch face?"}}) + "\n")
    sent.clear()
    textidx.sync(fh, "mac", send, sids=[sid(1)], home=home, rules=rules)
    msgs = sent[0]["items"][0]["text"]["messages"]
    assert [m["text"] for m in msgs] == ["and the watch face?"] and sent[0]["items"][0]["facts"]["turns"] == 2
    assert textidx.sync(fh, "mac", send, sids=[sid(1)], home=home, rules=rules)["sent"] == 0
    # the work session is searched where it is, from the messages kept on its machine
    assert textidx.read_local(fh, sid(2)) == [{"role": "user", "text": "the firm's garmin secret plan",
                                               "at": 1796378400.0}]
    local = textidx.search_local(fh, "garmin plan", home=home)
    assert local["hits"] == [{"sid": sid(2), "line": "the firm's garmin secret plan", "role": "user",
                              "at": 1796378400.0, "n": 1}]  # 2026-12-04T10:00:00Z
    assert local["searched"] == 2  # the firm's chat and its job


def test_a_machine_answers_the_hubs_search_of_its_work_sessions_over_ssh(cluster, index_env, monkeypatch):
    home = str(index_env / "home")
    accounts(home, me="u-me", firm="u-firm")
    proj = os.path.join(home, ".claude", "projects", "-p")
    write_transcript(os.path.join(proj, sid(2) + ".jsonl"), sid(2), ["the firm's garmin plan"], uuid="u-firm")
    mac = cluster["mac"]
    with open(mac.file("work.json"), "w") as f:
        json.dump({"accounts": ["me"], "profile_paths": []}, f)
    os.makedirs(mac.file("index"), exist_ok=True)
    with open(mac.file("index", "text.json"), "w") as f:
        json.dump({sid(2): {"offset": 0, "skip": "work"}}, f)
    r = mac.cli("_search-local", stdin=json.dumps({"q": "Garmin"}))
    assert r.returncode == 0, r.stderr
    hits = json.loads(r.stdout)["hits"]
    assert [(h["sid"], h["line"]) for h in hits] == [(sid(2), "the firm's garmin plan")]
    main = cluster["main"]
    code, out, err = cli.run_on("mac", ["_search-local"], stdin=json.dumps({"q": "garmin"}), fleet_home=main.home)
    assert code == 0 and json.loads(out.strip().splitlines()[-1])["hits"][0]["sid"] == sid(2)


# ---------------------------------------------------------------- titles, backups

STUB = """#!%s
import json, sys
prompt = sys.stdin.read()
n = sum(1 for line in prompt.splitlines() if line[:1].isdigit() and ". " in line)
print(json.dumps({str(i + 1): "Title %%d" %% (i + 1) for i in range(n)}))
"""


def test_titles_are_made_once_for_sentences_and_never_for_named_or_hidden_rows(hub, index_env, monkeypatch):
    stub = str(index_env / "claude-stub")
    with open(stub, "w") as f:
        f.write(STUB % sys.executable)
    os.chmod(stub, os.stat(stub).st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FLEET_CLAUDE_BIN", stub)
    hub.start("main", sid(1), {"name": "you check why the delivery is blocked", "name_source": "prompt",
                               "first_prompt": "you check why the delivery is blocked"})
    hub.start("main", sid(2), {"name": "named", "name_source": "custom", "first_prompt": "hello there"})
    hub.start("main", sid(3), {"name": "Answer in two lines", "name_source": "prompt",
                               "first_prompt": "Answer in two lines", "entrypoint": "sdk-cli"})
    assert [r["sid"] for r in store.titles_due(hub.con)] == [sid(1)]
    rep = cli.make_titles(fleet_home=str(index_env / "fleet"))
    assert rep == {"due": 1, "made": 1, "failed": 0}
    assert hub.row(sid(1))["short_title"] == "Title 1" and hub.row(sid(2))["short_title"] is None
    assert store.set_titles(hub.con, {sid(1): "Another"}) == [] and hub.row(sid(1))["short_title"] == "Title 1"
    assert store.titles_due(hub.con) == []
    hub.start("main", sid(4), {"name": "", "name_source": ""})  # imported: no name, no first prompt
    assert store.titles_due(hub.con) == []
    store.apply_text(hub.con, "main", [text_item(sid(4), 0, 10, ("user", "why is my watch silent"), replace=True,
                                                 turns=1)])
    assert [(r["sid"], r["first_prompt"]) for r in store.titles_due(hub.con)] == [(sid(4), "why is my watch silent")]


def test_masking_reaches_the_backups_made_before_it(hub, index_env, monkeypatch):
    hub.start("mac", sid(1), {"first_prompt": "words of the firm", "account": "me"})
    path = store.backup(hub.con, label="before")
    store.apply_text(hub.con, "mac", [{"sid": sid(1), "facts": {"work": True}}])
    assert cli.mask_backups(hub.con) == {os.path.basename(path): 1}
    b = sqlite3.connect(path)
    try:
        assert b.execute("SELECT work, first_prompt FROM sessions WHERE sid=?", (sid(1),)).fetchone() == (1, None)
    finally:
        b.close()
    with open(path, "rb") as f:
        assert b"words of the firm" not in f.read()


def test_a_fleet_canary_run_is_a_job_not_a_chat():
    import fleet_sessions
    assert fleet_sessions.kind_of("fleet-canary-a41fb5", "/Users/me/projects/.fleet-canary/run-sv60ewcx") == "job"
