"""The hub's store: lists, the legacy note, imports, deletes and the file's own protection."""
import os

import pytest

from index_testkit import hub, index_env, sid  # noqa: F401

import fleet_index_store as store  # noqa: E402


def test_the_store_is_private(hub, index_env):
    d = str(index_env / "fleet" / "index")
    assert os.stat(d).st_mode & 0o777 == 0o700
    assert os.stat(os.path.join(d, "hub.db")).st_mode & 0o777 == 0o600


def test_list_filters_by_words_kind_machine_and_owner_and_keeps_live_rows_past_the_limit(hub):
    hub.start("mac", sid(1), {"name": "fix the build"})
    hub.start("lat", sid(2), {"name": "plan the trip", "kind": "job"})
    hub.start("mac", sid(3), {"name": "old notes"})
    hub.apply("mac", hub.entry("mac", sid(1), "prompt", {"last_prompt": "run the tests",
                                                         "observed": {"live": True, "observed_at": 1.0}}))
    hub.apply("mac", hub.entry("mac", sid(3), "end", {"observed": {"live": False, "observed_at": 1.0}}))
    assert [r["sid"] for r in store.list_rows(hub.con, q="BUILD tests")] == [sid(1)]
    assert [r["sid"] for r in store.list_rows(hub.con, kinds=["job"])] == [sid(2)]
    assert {r["sid"] for r in store.list_rows(hub.con, machine="mac")} == {sid(1), sid(3)}
    assert [r["sid"] for r in store.list_rows(hub.con, owner="lat")] == [sid(2)]
    rows = store.list_rows(hub.con, limit=1)
    assert [r["sid"] for r in rows] == [sid(3), sid(1)]
    r = rows[1]
    assert (r["key"], r["head"], r["chain"], r["observed"]["source"], r["observed"]["stale"]) == (
        "mac:" + sid(1), True, [sid(1)], "journal", True)


def test_a_phone_writers_observed_values_never_turn_stale(hub):
    hub.start("main", sid(4), {"kind": "voice", "observed": {"live": True, "state": "idle", "observed_at": 1.0}},
              writer="phone:prod")
    assert store.list_rows(hub.con)[0]["observed"]["stale"] is False


def test_import_keeps_the_higher_epoch(hub):
    hub.start("mac", sid(6))
    hub.take(sid(6), "lat", 1)
    row = dict(hub.row(sid(6)))
    assert store.import_row(hub.con, dict(row, epoch=1, owner="mac"), origin="t") == "conflict-kept"
    assert store.import_row(hub.con, row, origin="t") == "same"
    assert store.import_row(hub.con, dict(row, epoch=3, owner="mac"), origin="t") == "updated"
    assert hub.row(sid(6))["owner"] == "mac"
    assert store.import_row(hub.con, dict(row, sid=sid(7)), origin="t") == "new"


def test_delete_refuses_a_conversation_that_has_not_ended(hub):
    hub.start("mac", sid(8))
    with pytest.raises(store.Refused) as e:
        store.delete_conversation(hub.con, sid(8))
    assert e.value.code == "not-ended"
    hub.apply("mac", hub.entry("mac", sid(8), "end", {}))
    assert store.delete_conversation(hub.con, sid(8)) == [sid(8)]
    assert hub.row(sid(8)) is None


def test_a_take_runs_in_one_transaction_against_a_second_connection(hub, index_env):
    hub.start("mac", sid(9))
    other = store.connect(str(index_env / "fleet" / "index" / "hub.db"))
    store.take(other, sid(9), "lat", 1, "lat", hub="main", machines=hub.machines)
    with pytest.raises(store.Refused) as e:
        hub.take(sid(9), "mac", 1)
    assert e.value.code == "stale-epoch"
    other.close()


def test_a_later_event_turns_a_chat_into_a_worker_but_never_back(hub):
    hub.start("mac", sid(7), {})
    assert hub.row(sid(7))["kind"] == "chat"
    hub.apply("mac", hub.entry("mac", sid(7), "prompt", {"name": "dashboard-worker dashboard", "kind": "worker"}))
    assert hub.row(sid(7))["kind"] == "worker"
    hub.apply("mac", hub.entry("mac", sid(7), "stop", {"kind": "chat"}))
    assert hub.row(sid(7))["kind"] == "worker"


def test_reclassify_refiles_old_chats_by_the_rules_and_only_with_apply(hub):
    import fleet_index_cli as cli
    hub.start("main", sid(8), {"first_prompt": "You decide which model each job uses. The jobs:"})
    hub.start("mac", sid(9), {"name": "dashboard-worker dashboard"})
    hub.start("mac", sid(10), {"name": "fix the build", "first_prompt": "fix the build"})
    rules = {"worker_prompts": ["You decide which model"]}
    seen = cli.reclassify(hub.con, rules)
    assert sorted((m["sid"], m["kind"]) for m in seen) == [(sid(8), "worker"), (sid(9), "worker")]
    assert hub.row(sid(8))["kind"] == "chat"  # a dry run writes nothing
    cli.reclassify(hub.con, rules, apply=True)
    assert [hub.row(s)["kind"] for s in (sid(8), sid(9), sid(10))] == ["worker", "worker", "chat"]
