"""Write `contract/samples/<name>.json`: the real `--json` answer of each verb on the fixture library.

lomem's fake CLI and its zod schemas copy these files with a recorded sha256 (design 16.10), and
`tests/test_contract.py` runs this generator again and fails when a verb's answer no longer matches its
sample. Values that change from run to run (folders, request ids, commits, times) are written as
placeholders: `<tmp>`, `r-0000`, `<commit>`, `<time>`.

Run: `uv run --with pillow==11.3.0 --with numpy==2.0.2 python -m skills.icons.contract.make_samples`
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")


def normalise(obj, tmp):
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    text = text.replace(os.path.realpath(tmp), "<tmp>").replace(tmp, "<tmp>")
    text = re.sub(r"r-[0-9a-f]{4}", "r-0000", text)
    text = re.sub(r"\b1\.0\+[0-9a-f]{6}\b", "1.0+<commit>", text)
    text = re.sub(r'"(commit|library_commit)": "[0-9a-f]{6,}"', r'"\1": "<commit>"', text)
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|[+-]\d\d:\d\d)", "<time>", text)
    text = re.sub(r'"(python)": "[0-9.]+"', r'"\1": "<python>"', text)
    return json.loads(text)


def collect(tmp):
    """{sample name: normalised answer} for every verb, run in a world made under `tmp`."""
    from skills.icons import cli, daemon
    from skills.icons.tests.kit import FakeBackend, git_init, mint_picture

    lib = os.path.join(tmp, "library")
    shutil.copytree(os.path.join(HERE, "library"), lib)
    state = os.path.join(tmp, "state")
    os.makedirs(state)
    cfg = os.path.join(tmp, "config.json")
    json.dump({"home": "local", "library": lib, "accounts_file": ""}, open(cfg, "w"))
    from skills.icons import budget
    json.dump(budget.DEFAULT_BUDGET, open(os.path.join(state, "budget.json"), "w"), indent=1)
    saved = {k: os.environ.get(k) for k in ("ICONS_CONFIG", "ICONS_STATE", "ICONS_NO_PULL", "ICON_LIBRARY",
                                             "CLAUDE_LAUNCH_PROFILE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR",
                                             "ICONS_DRAW")}
    # The samples are the paid Gemini path's shapes; the fake backend's are pinned by tests/test_fake.py.
    os.environ.update({"ICONS_CONFIG": cfg, "ICONS_STATE": state, "ICONS_NO_PULL": "1", "ICONS_DRAW": "gemini"})
    for k in ("ICON_LIBRARY", "CLAUDE_LAUNCH_PROFILE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR"):
        os.environ.pop(k, None)
    old_backend, old_cwd = daemon.BACKEND, os.getcwd()
    fake = daemon.BACKEND = FakeBackend()
    os.chdir(tmp)
    out = {}

    def call(name, args, env=None):
        buf, err = io.StringIO(), io.StringIO()
        for k, v in (env or {}).items():
            os.environ[k] = v
        try:
            with contextlib.redirect_stderr(err):
                code = cli.main(args + ["--json"], stdout=buf)
        finally:
            for k in env or {}:
                os.environ.pop(k, None)
        lines = [l for l in buf.getvalue().splitlines() if l.strip()]
        out[name] = normalise({"exit": code, "answer": json.loads(lines[-1]) if lines else None}, tmp)

    try:
        git_init_path = __import__("pathlib").Path(lib)
        git_init(git_init_path)
        call("find", ["find", "camera", "wallet", "pocket watch"])
        call("find-one-style", ["find", "camera", "wallet", "bank", "--one-style"])
        call("get-data-uri", ["get", "billpod-categories/dentist", "--size", "128", "--as", "data-uri"])
        call("get-out", ["get", "fluent/watch", "--built", "--out", os.path.join(tmp, "app", "movementSource.webp")])
        call("export", ["export", "shared-clay/key", "--name", "machine-main", "--to", os.path.join(tmp, "fleet")])
        page = os.path.join(tmp, "mock.html")
        open(page, "w").write('<!doctype html><img src="icon:billpod-categories/dentist?size=48">\n')
        call("embed-check-before", ["embed", page, "--check"])
        call("embed", ["embed", page])
        call("catalog-set", ["catalog", "--set", "shared-clay"])
        call("show", ["show", "shared-clay/key"])
        call("uses", ["uses", "fluent/watch"])
        call("check", ["check"])
        call("ping", ["ping"])
        call("latest-none", ["latest"])
        fake.put("selection", {"ref": "fluent/watch", "at": "2026-12-05T10:00:00Z"})
        call("latest-selection", ["latest"])
        call("pick-headless", ["pick", "bank, wallet, pocket watch", "--for", "billpod categories"],
             env={"CLAUDE_LAUNCH_PROFILE": "job"})
        rid = next(a[4:] for a in fake.store if a.startswith("req-"))
        call("latest-open", ["latest", "--request", rid])
        fake.put("ans-" + rid, {"action": "pick", "picks": {"bank": "billpod-categories/bank"}})
        call("latest-picked", ["latest", "--request", rid])
        call("draw-estimate", ["draw", "pocket watch", "--estimate"])
        call("draw-awaiting", ["draw", "pocket watch", "--style", "glossy"], env={"CLAUDE_CODE_SESSION_ID": "s"})
        call("draw-worker-down", ["draw", "pocket watch", "--from", "mealy-admin"])
        call("spend", ["spend", "--month"])
        call("budget-show", ["budget"])
        # The budget's three refusals, each from a real invocation: a yes needed (9), refused (8), a person needed (10).
        def day_cap(images):
            data = json.load(open(os.path.join(state, "budget.json")))
            data["limits"]["day"]["images"] = images
            json.dump(data, open(os.path.join(state, "budget.json"), "w"), indent=1)
        day_cap(4)
        call("draw-confirm", ["draw", "pocket watch", "--from", "mealy-admin"])
        day_cap(3)
        call("draw-blocked", ["draw", "pocket watch", "--from", "mealy-admin"])
        day_cap(40)
        call("budget-pause", ["budget", "pause", "too many tests", "--until", "none", "--from", "session"])
        call("budget-resume-refused", ["budget", "resume", "--from", "session"])
        call("draw-paused", ["draw", "pocket watch", "--from", "mealy-admin"])
        os.unlink(os.path.join(tmp, "PAUSED"))
        call("retire-refused", ["retire", "no/such"])
        try:
            from PIL import Image  # noqa: F401
            from skills.icons.cutout import cutout
            folder = os.path.join(lib, "drafts", "r-7f3a")
            os.makedirs(folder)
            raw = Image.open(io.BytesIO(mint_picture(256))).convert("RGB")
            cut, clear = cutout(raw)
            cut.save(os.path.join(folder, "1.webp"), "WEBP")
            fake.put("req-r-7f3a", {"id": "r-7f3a", "proto": 2, "kind": "draw", "state": "ready", "style": "glossy",
                                    "text": "pocket watch", "n": 1, "from": "page", "created": "2026-12-05T10:00:00Z",
                                    "candidates": [{"n": 1, "file": "drafts/r-7f3a/1.webp", "clear": round(clear, 2)}],
                                    "suggest": {"name": "pocket watch", "group": "accessories", "keywords": {
                                        "en": ["watch"], "el": ["ρολόι"], "es": ["reloj"], "fr": ["montre"], "it": ["orologio"]}}})
            env = dict(GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="T",
                       GIT_COMMITTER_EMAIL="t@example.com")
            call("keep", ["keep", "r-7f3a", "1"], env=env)
            call("latest-kept", ["latest", "--request", "r-7f3a"])
        except ImportError:
            pass
    finally:
        daemon.BACKEND = old_backend
        os.chdir(old_cwd)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return out


def main():
    tmp = tempfile.mkdtemp(prefix="icons-samples-")
    try:
        got = collect(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(SAMPLES, exist_ok=True)
    for name, obj in sorted(got.items()):
        with open(os.path.join(SAMPLES, name + ".json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print("samples: %d written to %s" % (len(got), SAMPLES))


if __name__ == "__main__":
    main()
