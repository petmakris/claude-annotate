"""What a call costs: tokens to micro-dollars, per-try pricing, the settle that adds retries, the 1K pin (design 3.1, 9)."""
import json

import pytest

from skills.icons import budget, common, drawing
from skills.icons.tests.budget_kit import pin_now
from skills.icons.tests.kit import write_budget

FIXTURE = {"promptTokenCount": 40, "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}],
           "thoughtsTokenCount": 200}
FLASH = budget.DEFAULT_PRICES["models"]["gemini-3.1-flash-image"]["1K"]
PRO = budget.DEFAULT_PRICES["models"]["gemini-3-pro-image"]["1K"]


def test_a_measured_call_is_prompt_plus_image_plus_thinking_in_micro_dollars():
    assert budget.cost_of(FIXTURE, FLASH) == (67_820, True)          # 20 + 67,200 + 600


def test_a_cost_outside_half_to_double_the_fallback_is_not_trusted():
    huge = {"promptTokenCount": 40, "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 5000}]}
    tiny = {"promptTokenCount": 1}
    assert budget.cost_of(huge, FLASH) == (69_000, False)
    assert budget.cost_of(tiny, FLASH) == (69_000, False)


@pytest.mark.parametrize("usage", [None, {}, [], "x", {"promptTokenCount": "many"}, {"candidatesTokensDetails": "no"},
                                   {"candidatesTokensDetails": [None]}, {"thoughtsTokenCount": None}])
def test_missing_or_odd_fields_never_raise_and_give_the_fallback(usage):
    assert budget.cost_of(usage, FLASH) == (69_000, False)


def test_each_try_is_priced_by_its_class():
    t = lambda cls, usage=None: {"class": cls, "usage": usage}
    assert budget.try_cost(t("429"), FLASH) == (0, True)
    for cls in ("5xx", "timeout", "network", "4xx"):
        assert budget.try_cost(t(cls), FLASH) == (69_000, False)
    assert budget.try_cost(t("blocked", FIXTURE), FLASH) == (67_820, True)
    assert budget.try_cost(t("blocked"), FLASH) == (69_000, False)
    assert budget.try_cost(t("ok", FIXTURE), FLASH) == (67_820, True)


def test_a_settle_with_one_measured_try_and_two_timeouts_adds_exactly_136820(env):
    drawing.reserve("r-1111", 1, "page", "clay")
    row = [r for r in drawing.ledger()[0] if r["kind"] == "reserve"][0]
    assert round(row["est_usd"] * 1_000_000) == 69_000
    tries = [{"class": "timeout", "usage": None}, {"class": "timeout", "usage": None}, {"class": "ok", "usage": FIXTURE}]
    drawing.settle("r-1111", "page", "clay", tries, 0, 2, entry=FLASH)
    settle = [r for r in drawing.ledger()[0] if r["kind"] == "settle"][0]
    assert round(settle["adj_usd"] * 1_000_000) == 67_820 + 2 * 69_000 - 69_000 == 136_820
    assert settle["measured"] is False and settle["thoughts"] == 200
    assert [t["class"] for t in settle["tries"]] == ["timeout", "timeout", "ok"]


def test_a_429_storm_costs_nothing_beyond_nothing(env):
    drawing.reserve("r-1112", 1, "page", "clay")
    drawing.settle("r-1112", "page", "clay", [{"class": "429", "usage": None}] * 3, 0, 2, entry=FLASH)
    settle = [r for r in drawing.ledger()[0] if r["kind"] == "settle"][0]
    assert round(settle["adj_usd"] * 1_000_000) == -69_000        # reserved 69,000, billed nothing


def test_fake_rows_count_zero_dollars_and_zero_images(env, monkeypatch):
    drawing.reserve("r-1113", 4, "page", "clay", backend="fake")
    rows, _ = drawing.ledger()
    assert rows[0]["est_usd"] == 0 and rows[0]["backend"] == "fake"
    t = budget.totals_of(rows, common.now(), "Europe/Zurich")
    assert t["day_images"] == 0 and t["month_usd_u"] == 0 and t["burst_images"] == 0


def test_the_request_body_pins_the_1k_image_size():
    seen = {}

    def post(url, body, key, timeout=0):
        seen["body"] = body
        return {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"inlineData": {"data": "AAAA"}}]}}],
                "usageMetadata": FIXTURE}

    data, tries = drawing.image_call("k", "gemini-3.1-flash-image", "a cat", [], post=post)
    assert seen["body"]["generationConfig"]["imageConfig"]["imageSize"] == "1K"
    assert tries == [{"class": "ok", "usage": FIXTURE}]


def test_a_pro_image_style_reserves_136000_per_image(env):
    drawing.reserve("r-1114", 2, "page", "clay", model="gemini-3-pro-image")
    row = [r for r in drawing.ledger()[0] if r["kind"] == "reserve"][0]
    assert round(row["est_usd"] * 1_000_000) == 2 * 136_000 and row["model"] == "gemini-3-pro-image"


def test_the_naming_call_is_priced_from_its_usage(env):
    drawing.reserve("r-1115", 1, "page", "clay")
    entry = budget.text_entry(None, "gemini-3.1-flash-lite")
    usage = {"promptTokenCount": 100, "candidatesTokenCount": 200}
    drawing.text_row("r-1115", "page", "clay", "gemini", [{"class": "ok", "usage": usage}], entry, "gemini-3.1-flash-lite")
    row = [r for r in drawing.ledger()[0] if r["kind"] == "text"][0]
    assert round(row["usd"] * 1_000_000) == int(100 * 0.25 + 200 * 1.5) and row["measured"] is True


def test_call_classifies_every_try_and_a_failure_carries_them():
    import urllib.error
    answers = [urllib.error.HTTPError("u", 429, "slow", {}, None), TimeoutError("timed out"),
               urllib.error.HTTPError("u", 503, "down", {}, None)]

    def post(url, body, key, timeout=0):
        raise answers.pop(0)

    with pytest.raises(drawing.CellFailed) as e:
        drawing.call("u", {}, "k", post=post, sleep=lambda s: None)
    assert [t["class"] for t in e.value.tries] == ["429", "timeout", "5xx"] and e.value.retries == 2
