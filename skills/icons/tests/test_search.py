"""The scorer against the golden file the page and lomem also run (design 16.10), and the CLI's find on top."""
import json

from skills.icons import search
from skills.icons.tests.kit import FIXTURE, GOLDEN

G = json.load(open(GOLDEN, encoding="utf-8"))
FULL = json.load(open(FIXTURE + "/catalog.json", encoding="utf-8"))
INDEX = search.index_pictures(G["catalog"])


def refs(q):
    return [m["picture"]["ref"] for m in search.search_pictures(INDEX, q)]


def test_every_case_of_the_golden_file_with_its_pinned_scores():
    for case in G["cases"]:
        found = search.search_pictures(INDEX, case["q"])
        assert [m["picture"]["ref"] for m in found] == case["refs"], case["q"]
        for ref, score in (case.get("scores") or {}).items():
            assert next(m["score"] for m in found if m["picture"]["ref"] == ref) == score, (case["q"], ref)
    assert len(G["cases"]) >= 15


def test_the_golden_scores_name_over_keyword_and_sum_over_words():
    pinned = {c["q"]: (c.get("scores") or {}).get("fluent/watch") for c in G["cases"]}
    assert [pinned[q] for q in ("watch", "wat", "clock", "clo", "clocc", "watch clock", "w")] == [10, 8, 6, 4, 2, 16, None]


def test_one_edit_and_words_as_the_golden_file_says():
    for w in G["one_edit"]["near"]:
        assert search.one_edit_away(w, G["one_edit"]["target"]), w
    for w in G["one_edit"]["far"]:
        assert not search.one_edit_away(w, G["one_edit"]["target"]), w
    for w in G["words"]:
        assert search.words(w["text"]) == w["words"]
    assert search.words("Café-crème, 2") == ["cafe", "creme", "2"]


def test_the_golden_file_pins_the_cases_the_design_names():
    queries = [c["q"] for c in G["cases"]]
    for q in ("wach", "ρολοι", "ρολόγια", "cam", "something on the wrist"):
        assert q in queries
    assert {f["ask"] for f in G["find"]} >= {"pain", "son", "sale"}


def test_find_is_english_first_so_french_words_are_never_confident():
    for f in G["find"]:
        got = search.find_one(G["catalog"], f["ask"])
        assert got["confident"] == f["confident"], f["ask"]
        assert (got["hits"][0]["ref"] if got["hits"] else None) == f["first"], f["ask"]
    assert search.find_one(G["catalog"], "pain")["hits"] == []
    any_lang = search.find_one(G["catalog"], "pain", lang="any")
    assert any_lang["hits"][0]["ref"] == "fluent/bread"
    assert any_lang["hits"][0]["via"] == {"lang": "fr", "keyword": "pain"}
    assert any_lang["confident"] is False


def test_a_hit_says_why_it_matched():
    hit = search.find_one(G["catalog"], "camera")["hits"][0]
    assert hit["via"] == {"lang": "en", "keyword": None}
    kw = search.find_one(G["catalog"], "dentist")["hits"][0]
    assert kw["ref"] == "billpod-categories/dentist" and kw["via"] == {"lang": "en", "keyword": "dentist"}


def test_a_miss_lists_near_pictures_and_a_draw_hint():
    got = search.find_one(G["catalog"], "pocket watch")
    assert got["hits"] == [] and got["near"][0]["ref"] == "shared-glossy/watch"
    assert got["hint"].startswith('icons draw "pocket watch" --style clay') and "ask first)" in got["hint"]


def test_greek_asks_read_every_language():
    got = search.find_one(G["catalog"], "ρολόι")
    assert got["hits"][0]["ref"] == "shared-glossy/watch" and got["confident"] is False


def test_small_sizes_rank_flat_pictures_first():
    got = search.find_one(FULL, "camera", size=24)
    assert got["hits"][0]["ref"] == "noto-flat/camera"


def test_on_dark_ranks_dark_pictures_after_the_others():
    got = search.find_one(FULL, "camera", on="dark")
    order = [h["ref"] for h in got["hits"]]
    assert order.index("noto/camera") > order.index("fluent/camera")


def test_one_style_covers_the_most_asks_and_names_what_it_misses():
    got = search.one_style(FULL, ["camera", "wallet", "bank"])
    assert got["style"] == "3d"
    assert got["covers"] == ["camera", "bank"] and got["missing"] == ["wallet"]
    assert got["other"]["wallet"] == {"clay": "billpod-categories/wallet"}


def test_similar_pictures_share_the_name_first():
    assert [p["ref"] for p in search.similar_pictures(INDEX, "fluent/watch", 3)] == [
        "noto/watch", "noto-flat/watch", "shared-glossy/watch"]
