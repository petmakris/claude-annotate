"""What the icons tests share: a copy of the fixture library, a fake daemon, a fake Gemini, a CLI runner.

The suite starts no daemon and calls no network: `FakeBackend` keeps the session's items in memory and
plays a stream from a list of frames, and `fake_image` draws an object on mint the way Gemini would.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess

import pytest

from skills.icons import cli, daemon

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
FIXTURE = os.path.join(SKILL, "contract", "library")
GOLDEN = os.path.join(SKILL, "contract", "golden-search.json")
ICONS_PY = os.path.join(SKILL, "icons.py")


class FakeBackend:
    """The `icons` session's items in memory; `frames` are replayed by `events`, then the stream drops."""

    def __init__(self):
        self.store = {}
        self.frames = []
        self.drops = 0
        self.writes = []
        self.on_put = None
        self.mounted = None
        self.assets_at = None

    def session(self, cwd=None):
        return "s-fake"

    def mount(self, root):
        self.mounted = root

    def assets(self, root, entry):
        self.assets_at = (root, entry)

    def items(self):
        return json.loads(json.dumps(self.store))

    def get(self, anchor):
        v = self.store.get(anchor)
        return json.loads(json.dumps(v)) if v is not None else None

    def put(self, anchor, body):
        self.store[anchor] = json.loads(json.dumps(body))
        self.writes.append(anchor)
        if self.on_put:
            self.on_put(anchor, body)

    def delete(self, anchor):
        self.store.pop(anchor, None)

    def events(self, timeout):
        while self.frames:
            frame = self.frames.pop(0)
            if frame == "drop":
                self.drops += 1
                raise OSError("stream closed")
            if callable(frame):
                frame = frame()
            yield frame
        self.drops += 1
        raise OSError("stream closed")

    def link(self):
        return "https://companion.example/s/icons/"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A machine of its own: config, state and the library in tmp_path, the fake daemon in place."""
    lib = tmp_path / "library"
    shutil.copytree(FIXTURE, lib)
    state = tmp_path / "state"
    state.mkdir()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"home": "local", "library": str(lib), "accounts_file": str(tmp_path / "accounts")}))
    monkeypatch.setenv("ICONS_CONFIG", str(cfg))
    monkeypatch.setenv("ICONS_STATE", str(state))
    monkeypatch.setenv("ICONS_NO_PULL", "1")
    monkeypatch.delenv("ICON_LIBRARY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ICONS_DRAW", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_LAUNCH_PROFILE", raising=False)
    monkeypatch.delenv("ICONS_FAIL_AT", raising=False)
    # A machine whose worker has started once: the budget file exists with the defaults (no audit log yet).
    from skills.icons import budget as budget_mod
    (state / "budget.json").write_text(json.dumps(budget_mod.DEFAULT_BUDGET, indent=1))
    fake = FakeBackend()
    monkeypatch.setattr(daemon, "BACKEND", fake)
    monkeypatch.setattr(daemon.time, "sleep", lambda s: None)
    monkeypatch.chdir(tmp_path)
    return {"tmp": tmp_path, "lib": str(lib), "state": str(state), "cfg": str(cfg), "daemon": fake}


def set_config(env, **values):
    data = json.loads(open(env["cfg"]).read())
    data.update(values)
    open(env["cfg"], "w").write(json.dumps(data))


def run(args, capsys=None):
    """Run the CLI in this process: (exit code, stdout, stderr)."""
    import contextlib

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err):
        code = cli.main(list(args), stdout=out)
    return code, out.getvalue(), err.getvalue()


def run_json(args):
    code, out, err = run(list(args) + ["--json"])
    lines = [l for l in out.splitlines() if l.strip()]
    return code, (json.loads(lines[-1]) if lines else None), err


def git_init(path):
    subprocess.run(["git", "-C", str(path), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "commit.gpgsign", "false"], check=True)
    (path / ".gitignore").write_text("drafts/\nbuild/\n")
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "fixture"], check=True)


def git_out(path, *args):
    return subprocess.run(["git", "-C", str(path)] + list(args), capture_output=True, text=True).stdout.strip()


def mint_picture(size=256, colour=(250, 250, 250), tile=False, hole=False):
    """An object on Gemini's pale mint, as PNG bytes: a pale disc (white objects pick up mint in shading),
    or with `tile` a square filling most of the picture (the model drew a tile)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (size, size), (0xBF, 0xE3, 0xD6))
    d = ImageDraw.Draw(img)
    if tile:
        d.rectangle([size // 16, size // 16, size - size // 16, size - size // 16], fill=(120, 90, 200))
    else:
        d.ellipse([size // 4, size // 4, size * 3 // 4, size * 3 // 4], fill=colour)
        # Mint-tinted shading inside the object: it must stay.
        d.ellipse([size * 3 // 8, size * 3 // 8, size * 5 // 8, size * 5 // 8], fill=(200, 230, 214))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def fake_image(calls=None, fail=None, usage=None):
    """A stand-in for `drawing.image_call`: an object on mint, returned as (PNG bytes, tries); `fail` maps a call
    number to a CellFailed (a string makes a billed block)."""
    from skills.icons.drawing import CellFailed

    counter = {"n": 0}

    def image(key, model, prompt, refs):
        counter["n"] += 1
        n = counter["n"]
        if calls is not None:
            calls.append({"key": key, "model": model, "prompt": prompt, "refs": len(refs)})
        if fail and n in fail:
            err = fail[n] if isinstance(fail[n], CellFailed) else CellFailed(
                fail[n], billed=True, usage={"candidatesTokenCount": 1290},
                tries=[{"class": "blocked", "usage": {"candidatesTokenCount": 1290}}])
            raise err
        return mint_picture(tile=(n == 4)), [{"class": "ok", "usage": usage or {"candidatesTokenCount": 1290}}]

    return image


def fake_text(result="ok"):
    def text(key, subject):
        if result is None:
            return None, [{"class": "ok", "usage": None}]
        return ({"name": subject, "group": "accessories",
                 "keywords": {"en": [subject], "el": ["ρολόι"], "es": ["reloj"], "fr": ["montre"], "it": ["orologio"]}},
                [{"class": "ok", "usage": {"promptTokenCount": 60, "candidatesTokenCount": 80}}])
    return text


def add_styles(lib):
    for name, ref in (("clay", "reference.jpg"), ("glossy", None)):
        d = os.path.join(lib, "styles", name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "style.json"), "w") as f:
            json.dump({"model": "gemini-3.1-flash-image", "background": "#BFE3D6", "reference": ref,
                       "template": "A square app icon of a single object. The object: {subject}."}, f)
        if ref:
            with open(os.path.join(d, ref), "wb") as f:
                f.write(b"\xff\xd8fakejpeg")


def write_budget(env, **over):
    """Change budget.json in this test's state folder: nested keys are merged (`limits={"day": {"images": 8}}`)."""
    from skills.icons import budget as budget_mod

    path = os.path.join(env["state"], "budget.json")
    cur = json.loads(open(path).read())
    open(path, "w").write(json.dumps(budget_mod.deep_merge(cur, over), indent=1))


def used_today(source=None):
    """Counted images drawn today (the fake backend counts nothing), by the budget's own totals."""
    from skills.icons import budget as budget_mod, common, drawing

    rows, _ = drawing.ledger()
    t = budget_mod.totals_of(rows, common.now(), budget_mod.tz_name())
    return t["day_images"] if source is None else t["source_day"].get(source, 0)
