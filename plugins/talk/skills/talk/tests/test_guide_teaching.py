"""The guide a session reads (SKILL.md and references/): what it must teach, and that what it shows runs."""
import re

from helpers import make_args, stage_rule_breaks, talk

GUIDE = talk.SKILL_DIR / "SKILL.md"


def _tables(text):
    """Every markdown table of a document as a list of rows, each row its cells split at unescaped pipes."""
    out, run = [], []
    for line in text.splitlines() + [""]:
        if line.startswith("|"):
            run.append([c.strip() for c in re.split(r"(?<!\\)\|", line.strip()[1:-1])])
        elif run:
            out.append(run)
            run = []
    return out


def test_the_guide_opens_with_a_decision_table_that_puts_the_table_board_last():
    text = GUIDE.read_text()
    decision, boards = text.index("### Choose the board by the question"), text.index("### Teaching with the board")
    assert decision < boards < text.index("| Board | Use it for | Tag |")
    table = next(t for t in _tables(text) if t[0][0].startswith("The question is about"))
    starts = ["sequence", "sequence with compare", "map", "flowchart", "bars", "graph", "code, change", "code board with", "the verdict first",
              "what blocks what", "a map with a solid red", "graph, with no `lane`", "bars when the cost decides", "no board draws it", "no board:", "table, last: at most 4"]
    assert len(table) - 2 == len(starts)
    for row, start in zip(table[2:], starts):
        assert row[1].startswith(start), (row[1], start)
    assert table[-1][1].startswith("table, last")  # the table board is the last row
    assert "could the viewer say what each column measures" in text.lower()
    assert "5 to 8 rows" not in text and "at most 4 rows by 4 columns" in text


def test_every_table_of_the_guide_has_the_same_cells_in_every_row():
    """An unescaped pipe in a cell (a `[[show sequence | T]]` tag) splits it, and the row grows a cell: the compare
    row of the board table once did, and its tag was lost."""
    for doc in (GUIDE, *sorted((GUIDE.parent / "references").glob("*.md"))):
        for table in _tables(doc.read_text()):
            widths = {len(row) for row in table}
            assert len(widths) == 1, (doc.name, table[0], widths)


def test_the_guides_boards_table_tags_all_survive_their_pipes():
    table = next(t for t in _tables(GUIDE.read_text()) if t[0][0] == "Board")
    tags = {row[0]: row[2] for row in table[2:]}
    assert set(tags) >= {"sequence", "sequence with compare", "map", "flowchart", "bars", "graph", "code", "change", "table", "page", "screen"}
    for name, cell in tags.items():
        assert re.search(r"\[\[show [a-z]+(?::[^\]]*)? \\\| [^\]]+\]\]|\[\[show [a-z]+: [^\]|]+ \\\| [^\]]+\]\]", cell), (name, cell)


def test_the_guides_references_exist_and_are_linked_from_it():
    text = GUIDE.read_text()
    for name in ("call-page", "server", "boards"):
        assert (GUIDE.parent / "references" / f"{name}.md").is_file()
        assert f"references/{name}.md" in text
    assert len(text.splitlines()) < 360 and max(len(ln) for ln in text.splitlines()) < 700  # no 3,000 character lines
    assert "scenes and stops" not in (talk.SKILL_DIR.parent / "stage" / "SKILL.md").read_text().lower()


def test_every_example_the_guide_gives_is_a_spec_the_real_validators_accept(tmp_path):
    text = GUIDE.read_text()
    examples = [b for b in re.findall(r"```\n(\[\[show .*?)```", text, re.S) if not b.startswith("[[show change")]
    assert len(examples) >= 6  # a map, a wait, a compare, bars, a graph and a flowchart
    for n, example in enumerate(examples):
        call = talk.Call(make_args(code=talk.SKILL_DIR.parents[1]), "Guide", tmp_path / f"out{n}")
        shown = call.split_reply(example)
        assert call.board.problems == [], (example[:60], call.board.problems)
        assert stage_rule_breaks(call, shown) == []


def test_the_guide_teaches_the_answer_shape_phases_the_outcome_and_the_map_points():
    """r2 guidance: no board for a turn with nothing for the eye, phases for a two-stage story, an outcome beside
    compare that [[point: outcome]] lights, and a map that takes no `edge a->b`."""
    text = GUIDE.read_text()
    assert "**A turn with nothing for the eye has no board.**" in text
    assert "No real shape means no diagram." in text
    assert "Say \"two stages\" or \"phases\" and give it `phases`" in text
    assert "**A sequence in two phases**" in text and '"start_at": "s3"' in text
    assert "(the board takes no `outcome` beside `compare`)" not in text
    assert '"outcome": {"tone": "amber", "title": "One module, two reports"' in text and "[[point: outcome]]" in text
    assert "a map takes only `box X`, `zone N` (the first zone is 0) and `route N`, and refuses `edge a->b`" in text
    assert "A file the user is working on and asked to see goes on the stage by name" in text
    boards = (GUIDE.parent / "references" / "boards.md").read_text()
    assert "A tree that does not change (a B-tree index" in boards and "a bare path" in boards and "More than 3 key points" not in boards


def test_the_guide_says_a_correction_redoes_the_board_it_corrects():
    text = GUIDE.read_text()
    assert "**A correction redoes the board it corrects.**" in text
    assert "the same columns and rows and the same kind of board, unless the user asked for a different view" in text
    assert "Never swap in a narrower chart of one column. Say the changed cells in the speech." in text
    boards = (GUIDE.parent / "references" / "boards.md").read_text()
    assert "## After a correction" in boards and "Never replace it with a narrower board of one column" in boards
