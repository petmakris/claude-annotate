"""The skills webcompanion wakes describe the wake as webcompanion sends it since 7 December 2026: a message whose
first line is `WEBCOMPANION_EVENT skill=... sid=... event_id=...`, acked with `webcompanion ack` only. Fleet's
messaging is gone, so no skill may tell a session to run `fleet ack`, `fleet join` or `fleet name`, or expect a
`Fleet tell <n>` line."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
WOKEN = ["skills/_shared/README.md", "skills/deck/SKILL.md", "skills/walkthrough/SKILL.md", "skills/ask_diff/SKILL.md",
         "skills/dataflow/SKILL.md", "skills/walkthrough/references/handling-events.md",
         "skills/ask_diff/references/handling-events.md", "skills/dataflow/references/handling-events.md"]


def read(rel):
    with open(os.path.join(ROOT, rel)) as f:
        return f.read()


def test_no_woken_skill_names_a_removed_fleet_verb_or_the_old_first_line():
    for rel in WOKEN:
        text = read(rel)
        for gone in (r"fleet ack", r"fleet join", r"fleet name", r"Fleet tell", r"fleet message"):
            assert not re.search(gone, text), (rel, gone)


def test_each_woken_skill_gives_the_first_line_webcompanion_sends():
    for rel, kind in (("skills/walkthrough/SKILL.md", "walkthrough"), ("skills/ask_diff/SKILL.md", "interactive-review"),
                      ("skills/dataflow/SKILL.md", "dataflow"), ("skills/deck/SKILL.md", "deck")):
        assert re.search(r"`WEBCOMPANION_EVENT skill=%s sid=<sid>\s+event_id=<id>`" % re.escape(kind), read(rel)), rel
    assert "    WEBCOMPANION_EVENT skill=<kind> sid=<sid> event_id=<id>\n" in read("skills/_shared/README.md")
