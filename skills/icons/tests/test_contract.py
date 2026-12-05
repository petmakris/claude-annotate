"""Every verb's --json answer equals its sample in contract/ (design 16.10), and export-golden records a sha."""
import hashlib
import json
import os

import pytest

from skills.icons.contract import make_samples
from skills.icons.tests.kit import GOLDEN, run_json

SAMPLES = make_samples.SAMPLES


def test_every_sample_matches_what_the_program_answers_now(tmp_path):
    got = make_samples.collect(str(tmp_path))
    names = sorted(n[:-5] for n in os.listdir(SAMPLES) if n.endswith(".json"))
    try:
        import PIL  # noqa: F401
        import numpy  # noqa: F401
        assert sorted(got) == names
    except ImportError:
        names = [n for n in names if n in got]
    for name in names:
        want = json.load(open(os.path.join(SAMPLES, name + ".json"), encoding="utf-8"))
        assert got[name] == want, "contract/samples/%s.json no longer matches: run make_samples" % name


def test_the_samples_cover_the_verbs_a_consumer_calls():
    names = {n[:-5] for n in os.listdir(SAMPLES)}
    assert {"find", "get-out", "export", "embed", "check", "ping", "latest-picked", "pick-headless", "draw-awaiting",
            "draw-worker-down", "keep", "uses", "spend"} <= names


def test_a_failure_in_json_mode_still_answers_json():
    sample = json.load(open(os.path.join(SAMPLES, "draw-worker-down.json")))
    assert sample["exit"] == 5 and sample["answer"]["exit"] == 5 and "worker is down" in sample["answer"]["error"]


def test_export_golden_writes_the_file_and_its_sha(env):
    out = env["tmp"] / "fixtures"
    code, data, _ = run_json(["export-golden", str(out)])
    body = open(GOLDEN, "rb").read()
    assert code == 0 and (out / "golden-search.json").read_bytes() == body
    sha = hashlib.sha256(body).hexdigest()
    assert data["sha256"] == sha
    assert (out / "golden-search.sha256").read_text() == sha + "  golden-search.json\n"


def test_export_golden_also_writes_the_budget_contract_and_its_sha_and_the_page_copy_is_a_byte_copy(env):
    out = env["tmp"] / "fixtures"
    code, data, _ = run_json(["export-golden", str(out)])
    contract = os.path.join(os.path.dirname(GOLDEN), "budget-golden.json")
    body = open(contract, "rb").read()
    assert (out / "budget-golden.json").read_bytes() == body
    sha = hashlib.sha256(body).hexdigest()
    assert data["budget_sha256"] == sha
    assert (out / "budget-golden.sha256").read_text() == sha + "  budget-golden.json\n"
    page_copy = os.path.join(os.path.dirname(os.path.dirname(GOLDEN)), "static", "tests", "budget-golden.json")
    assert open(page_copy, "rb").read() == body
