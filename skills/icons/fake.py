"""The test stand-in for Gemini drawing: the backend `fake`, free, local and with no network.

A real draw costs money; a test of the flow (draw, approve, the worker, Keep, Redo, the page) must not.
The fake backend makes the same number of candidates as a real draw, quickly: each is a library picture
of the nearest subject in the chosen style (any style when that style has none), tinted a different
colour per candidate, laid on the style's background as Gemini would, and stamped "TEST" so nobody
mistakes it for a real drawing. Its names and keywords come from the same picture, in every language.

Which backend draws: `ICONS_DRAW` (`fake` or `gemini`), else `draw.backend` in config.json, else `auto`.
`auto` is `gemini` only when a key is known without reading a vault (`GEMINI_API_KEY` is set), else `fake`.

A fake draw is marked everywhere it goes: the request (`backend: "fake"`), each candidate (`fake: true`),
every ledger row (`backend: "fake"`, `est_usd` 0) and the worker's `status` item (`draw: "fake"`). The
daily caps still count its images, so the cap path is testable. Keep refuses a fake picture unless the
library is a test copy (`is_test_copy`), which `icons test-library` makes.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess

from .common import USAGE, IconsError, LANGS, config, expand, slug_of

FAKE = "fake"
GEMINI = "gemini"
BACKENDS = (FAKE, GEMINI)
MODEL = "fake (test drawing)"
# Inside `.git`, so the mark is never in the tree, never committed and never pushed.
TEST_MARK = os.path.join(".git", "icons-test-copy")
TINTS = ((220, 50, 50), (40, 90, 220), (235, 140, 0), (130, 40, 200))
BACKGROUND = "#BFE3D6"


def backend(cfg=None, key=None):
    """`fake` or `gemini`. `key` is a key the caller already holds (a test's injected key)."""
    env = (os.environ.get("ICONS_DRAW") or "").strip().lower()
    if env:
        if env not in BACKENDS:
            raise IconsError(USAGE, "ICONS_DRAW is %s; use fake or gemini" % env)
        return env
    cfg = cfg or config()
    chosen = str(((cfg.get("draw") or {}).get("backend")) or "auto").strip().lower()
    if chosen in BACKENDS:
        return chosen
    if chosen != "auto":
        raise IconsError(USAGE, "draw.backend in config.json is %s; use fake, gemini or auto" % chosen)
    # Never run key_command here: deciding the backend must not read a vault.
    return GEMINI if (key or os.environ.get("GEMINI_API_KEY", "").strip()) else FAKE


def is_fake(cfg=None, key=None):
    return backend(cfg, key) == FAKE


def nearest(lib, subject, style, count):
    """`count` library entries for `subject`: the best hits in `style`, then in any style, then any picture."""
    from .search import index_pictures, search_pictures

    live = [e for e in lib.catalog() if not e.get("retired")]
    if not live:
        raise IconsError(USAGE, "the library has no picture for a test drawing")
    hits = [m["picture"] for m in search_pictures(index_pictures(live), subject)]
    ranked = [e for e in hits if e.get("style") == style] + [e for e in hits if e.get("style") != style]
    seen, out = set(), []
    for e in ranked + [e for e in live if e.get("style") == style] + live:
        if e["ref"] not in seen:
            seen.add(e["ref"])
            out.append(e)
        if len(out) == count:
            break
    while len(out) < count:
        out.append(out[len(out) % max(1, len(seen))])
    return out


def _source_image(lib, entry):
    big = os.path.join(os.path.dirname(lib.path(entry["file128"])), "512.webp")
    return big if os.path.isfile(big) else lib.path(entry.get("file128") or entry["file"])


def picture(lib, entry, n, background=BACKGROUND, size=512):
    """One test candidate as PNG bytes: the entry's picture tinted, on the background, stamped TEST."""
    from PIL import Image, ImageDraw, ImageFont

    from .copyout import imaging

    imaging()
    src = Image.open(_source_image(lib, entry)).convert("RGBA")
    inner = int(size * 0.62)
    src.thumbnail((inner, inner), Image.LANCZOS)
    tint = Image.new("RGBA", src.size, TINTS[(n - 1) % len(TINTS)] + (255,))
    tinted = Image.blend(src, tint, 0.6)
    tinted.putalpha(src.getchannel("A"))
    canvas = Image.new("RGBA", (size, size), background)
    canvas.alpha_composite(tinted, ((size - src.width) // 2, (size - src.height) // 2))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default(size=size // 8)
    except TypeError:  # Pillow before 10.1 has one small bitmap font
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), "TEST", font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    x, y = (size - w) // 2, size - h - size // 14
    pad = size // 40
    draw.rectangle([x - pad, y - pad, x + w + pad, y + h + pad + box[1]], fill=(200, 30, 30, 255))
    draw.text((x, y), "TEST", fill=(255, 255, 255, 255), font=font)
    out = io.BytesIO()
    canvas.convert("RGB").save(out, "PNG")
    return out.getvalue()


def cells(lib, style_name, style, subject, n):
    """n test candidates, shaped like `drawing.draw_cells`: ("ok", bytes, tries) each, one free try."""
    background = style.get("background") or BACKGROUND
    return [("ok", picture(lib, e, i + 1, background), [{"class": "ok", "usage": {"fake": True, "ref": e["ref"]}}])
            for i, e in enumerate(nearest(lib, subject, style_name, n))]


def suggest(lib, subject, style_name):
    """Name, group and keywords for a test drawing, with no network: the subject and its nearest picture."""
    entry = nearest(lib, subject, style_name, 1)[0]
    kws = entry.get("keywords") or {}
    name = subject if slug_of(subject) else entry.get("name", "")
    keywords = {}
    for lang in LANGS:
        words = [str(w) for w in kws.get(lang) or []][:8]
        keywords[lang] = words or [entry.get("name") or name]
    if name and name not in keywords["en"]:
        keywords["en"] = [name] + keywords["en"][:7]
    return {"name": name, "group": entry.get("group") or "test", "keywords": keywords, "fake": True}


# --- test copies of the library ------------------------------------------------------------------------

def is_test_copy(root):
    return os.path.isfile(os.path.join(root, TEST_MARK))


def make_test_copy(source, dest):
    """Clone the library to `dest` with no remote and the test mark. Returns dest."""
    dest = os.path.abspath(expand(dest))
    if os.path.exists(dest) and os.listdir(dest):
        if not is_test_copy(dest):
            raise IconsError(USAGE, "%s exists and is not a test copy; give an empty or new folder" % dest)
        return dest
    if not os.path.isdir(os.path.join(source, ".git")):
        raise IconsError(USAGE, "the library at %s is not a git repository; cannot copy it" % source)
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    res = subprocess.run(["git", "clone", "-q", "--no-hardlinks", source, dest], capture_output=True, text=True)
    if res.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise IconsError(USAGE, "cannot copy the library: %s" % (res.stderr.strip() or res.returncode))
    # No remote: a Keep in the copy can never reach the real library's repository.
    subprocess.run(["git", "-C", dest, "remote", "remove", "origin"], capture_output=True)
    # The source's own identity, when it has one, so a Keep can commit where no global identity exists.
    for key in ("user.name", "user.email", "commit.gpgsign"):
        got = subprocess.run(["git", "-C", source, "config", "--local", key], capture_output=True, text=True)
        if got.returncode == 0 and got.stdout.strip():
            subprocess.run(["git", "-C", dest, "config", key, got.stdout.strip()], capture_output=True)
    with open(os.path.join(dest, TEST_MARK), "w") as f:
        f.write("a test copy of %s; Keeps of test drawings land here only\n" % source)
    return dest


def refuse_keep(lib, item, cand):
    """Keep of a test drawing into a library that is not a test copy: refused, even with --force."""
    if item.get("backend") != FAKE and not (cand or {}).get("fake"):
        return
    if is_test_copy(lib.root):
        return
    raise IconsError(USAGE, "drawing %s of %s is a test drawing (fake backend) and %s is the real library. "
                     "Keep it in a test copy: icons test-library, then ICON_LIBRARY=<copy>."
                     % ((cand or {}).get("n", "?"), item.get("id", "?"), lib.root))
