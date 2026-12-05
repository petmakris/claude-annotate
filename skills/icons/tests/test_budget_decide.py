"""`budget.decide()` against every case of contract/budget-golden.json, the edges, and a seeded fuzz (design 4, 8, 11, 27)."""
import copy
import json
import os
import random

import pytest

from skills.icons import budget

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = json.load(open(os.path.join(os.path.dirname(HERE), "contract", "budget-golden.json"), encoding="utf-8"))
PLAIN_TOTALS = {"burst_images": 0, "burst_oldest_age_min": 0, "day_images": 0, "day_usd_u": 0, "month_images": 0,
                "month_usd_u": 0, "source_day": {}}
PLAIN_REQUEST = {"n": 4, "source": "page", "price_u": 69_000}
PLAIN_ENV = {"now_day": "2026-12-17", "tz_label": "Zurich", "backend": "gemini", "switch": "on", "pause_text": "",
             "budget_file": "ok", "priced": True, "duplicate_id": None, "model": "gemini-3.1-flash-image", "size": "1K"}


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def run(case_in):
    return budget.decide(merge(GOLDEN["defaults"], case_in.get("budget")), merge(PLAIN_TOTALS, case_in.get("totals")),
                         merge(PLAIN_REQUEST, case_in.get("request")), merge(PLAIN_ENV, case_in.get("env")))


def one(totals=None, request=None, bud=None, env=None):
    return run({"totals": totals or {}, "request": request or {}, "budget": bud or {}, "env": env or {}})


def test_the_golden_file_has_41_cases():
    assert len(GOLDEN["cases"]) == 41


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=[c["id"] for c in GOLDEN["cases"]])
def test_golden_case(case):
    got, want = run(case["in"]), case["out"]
    for key in ("state", "code", "exit", "text", "fits", "needs", "ui"):
        assert got[key] == want[key], key
    assert got["reasons"] == want["reasons"]


@pytest.mark.parametrize("used,state,pct", [(18, "ok", 47), (19, "warn", 50), (26, "warn", 67), (27, "confirm", 70),
                                            (39, "confirm", 100), (40, "blocked", 102)])
def test_day_image_edges_at_cap_40(used, state, pct):
    got = one({"day_images": used}, {"n": 1})
    assert got["state"] == state
    if state != "ok":
        assert got["reasons"][0]["pct"] == pct


def test_burst_never_blocks_even_far_over_the_cap():
    got = one({"burst_images": 16}, {"n": 1})
    assert got["state"] == "confirm" and got["reasons"][0]["pct"] == 106
    assert one({"burst_images": 200}, {"n": 1})["state"] == "confirm"


def test_r4_a_draw_at_24_78_dollars_is_a_confirm_and_blocked_starts_at_the_worst_case():
    assert one({"month_usd_u": 24_780_000}, {"n": 1})["state"] == "confirm"
    assert one({"month_usd_u": 24_800_000}, {"n": 1})["state"] == "blocked"


def test_r1_the_text_names_the_highest_percent_and_reasons_are_sorted_that_way():
    got = one({"month_usd_u": 12_300_000, "month_images": 150})
    assert got["text"].startswith("Month dollars at 50%")
    assert [r["limit"] for r in got["reasons"]] == ["month.usd"]
    got = one({"month_usd_u": 14_640_000, "month_images": 208})
    assert [r["limit"] for r in got["reasons"]] == ["month.usd", "month.images"]


def test_r2_the_blocked_remedy_says_day_or_month_cap_never_the_limit_name():
    assert "raise the day cap on the page" in one({"day_images": 38})["text"]
    assert "raise the month cap on the page" in one({"month_images": 399})["text"]
    assert "raise the day cap on the page" in one({"day_usd_u": 2_600_000}, {"n": 4})["text"]


def test_r3_nothing_fits_until_names_the_latest_reset_among_the_blocked_limits():
    assert "Fri 1 Jan 00:00" in one({"day_images": 40, "month_images": 400})["text"]
    assert "Fri 18 Dec 00:00" in one({"day_images": 40})["text"]


@pytest.mark.parametrize("pct_after,state", [(49, "ok"), (50, "warn"), (69, "warn"), (70, "confirm"), (99, "confirm"),
                                             (100, "confirm"), (101, "blocked")])
@pytest.mark.parametrize("limit", ["day.images", "month.images", "day.usd", "month.usd"])
def test_every_limit_at_the_percent_edges(limit, pct_after, state):
    """Cap 1,000,000 units for every non-burst limit, so `after` is the percent times 10,000."""
    bud = {"limits": {"day": {"images": 100, "usd_u": 100_000_000}, "month": {"images": 100, "usd_u": 100_000_000}},
           "ceiling": {"day_images": 1000, "month_images": 1000, "day_usd_u": 10 ** 9, "month_usd_u": 10 ** 9}}
    totals = {}
    if limit.endswith("images"):
        totals[limit.replace(".", "_")] = pct_after - 1
        request = {"n": 1}
    else:
        # A one-micro-dollar price: only the percent decides, except that the worst case (three tries billing)
        # blocks a dollar draw that would land exactly on the cap.
        totals[limit.replace(".", "_") + "_u"] = pct_after * 1_000_000 - 1
        request = {"n": 1, "price_u": 1}
        if pct_after == 100:
            state = "blocked"
    got = one(totals, request, bud)
    assert got["state"] == state, got["text"]


def test_the_burst_limit_at_each_percent_edge():
    for after, state in ((7, "ok"), (8, "warn"), (11, "warn"), (12, "confirm"), (16, "confirm"), (17, "confirm")):
        assert one({"burst_images": after - 1}, {"n": 1})["state"] == state


def test_per_source_is_blocking_only_and_only_outside_confirm_from():
    assert one({"source_day": {"session": 8}}, {"source": "session"})["state"] == "ok"
    assert one({"source_day": {"session": 9}}, {"source": "session"})["state"] == "blocked"
    assert one({"source_day": {"page": 99}}, {"source": "page"})["state"] == "ok"
    assert one({"source_day": {"nightly": 9}}, {"source": "nightly"}, {"per_source_day": {"nightly": 20}})["state"] == "ok"


def test_a_request_is_blocked_whole_and_fits_is_the_largest_that_passes():
    got = one({"day_images": 38})
    assert got["state"] == "blocked" and got["fits"] == 2
    assert one({"day_images": 40})["fits"] == 0


def test_fits_never_exceeds_per_request_images():
    assert one({}, {"n": 4}, {"per_request_images": 2})["fits"] == 2


def test_a_pro_model_price_reserves_136000_per_image():
    got = one({"month_usd_u": 24_200_000}, {"price_u": 136_000})
    assert got["state"] == "blocked" and got["fits"] == 1 and "up to $1.63" in got["text"]


def test_confirm_every_draw_only_raises_ok_and_warn_never_lowers_a_block():
    assert one(bud={"confirm_every_draw": {"on": True}})["state"] == "confirm"
    assert one({"day_images": 40}, bud={"confirm_every_draw": {"on": True}})["state"] == "blocked"


def test_the_extension_counts_only_on_its_day_and_is_clipped_to_the_ceiling():
    ext = {"extension": {"day": "2026-12-17", "images": 100, "usd_u": 0}}
    assert one({"day_images": 79}, bud=ext)["reasons"][0]["cap"] == 80
    old = {"extension": {"day": "2026-12-16", "images": 20, "usd_u": 0}}
    assert one({"day_images": 40}, bud=old)["state"] == "blocked"


def test_the_ceiling_is_held_at_the_defaults_while_google_is_not_isolated():
    bud = {"google_isolated": False, "limits": {"day": {"images": 60}}}
    assert one({"day_images": 40}, bud=bud)["state"] == "blocked"


def test_the_fake_backend_is_never_counted_but_the_switch_stops_it():
    assert one({"day_images": 40, "month_usd_u": 25_000_000}, env={"backend": "fake"})["state"] == "ok"
    got = one(env={"backend": "fake", "switch": "paused", "pause_text": "x"})
    assert got["state"] == "off" and got["exit"] == 8


def test_a_random_input_never_raises_and_never_lets_a_draw_past_a_dollar_or_image_cap():
    rng = random.Random(20261205)
    for _ in range(2000):
        n = rng.randint(1, 4)
        price = rng.choice([41_000, 69_000, 136_000])
        bud = {"warn_pct": rng.choice([10, 50, 60]), "confirm_pct": rng.choice([61, 70, 90, 100]),
               "limits": {"day": {"images": rng.randint(0, 80), "usd_u": rng.randint(0, 6_000_000)},
                          "month": {"images": rng.randint(0, 600), "usd_u": rng.randint(0, 40_000_000)},
                          "burst": {"images": rng.randint(1, 30), "minutes": 15}},
               "confirm_every_draw": {"on": rng.random() < 0.3}}
        totals = {"burst_images": rng.randint(0, 40), "burst_oldest_age_min": rng.randint(0, 15),
                  "day_images": rng.randint(0, 90), "day_usd_u": rng.randint(0, 7_000_000),
                  "month_images": rng.randint(0, 650), "month_usd_u": rng.randint(0, 45_000_000),
                  "source_day": {"session": rng.randint(0, 90)}}
        request = {"n": n, "price_u": price, "source": rng.choice(["page", "session"])}
        got = run({"budget": bud, "totals": totals, "request": request})
        if got["state"] in ("ok", "warn", "confirm"):
            b = merge(GOLDEN["defaults"], bud)
            caps = budget._effective_caps(b, "2026-12-17")
            t = merge(PLAIN_TOTALS, totals)
            for limit in budget.SEQ[1:]:
                used = budget._used(t)[limit]
                if limit.endswith("images"):
                    assert used + n <= caps[limit]
                else:
                    assert used + n * price <= caps[limit]
                    assert used + n * price * 3 <= caps[limit]
