"""Copying pictures out of the library: `get`, `export`, and the image work they may need (design 5.3 T3).

The stored 128 px file serves every read with no Pillow: a data URI, a copy, `--built` at 128. Another size
or `--as png` needs Pillow and numpy; the CLI then runs itself again under
`uv run --with pillow==11.3.0 --with numpy==2.0.2` (the pinned pair, design 16.10). A size above 128 for a
free set would need upstream; this version refuses it with the reason instead of fetching.

`get --out` and `export` always write `icons.lock.json` and `LICENCES.txt` next to the files.
"""
from __future__ import annotations

import base64
import io
import os
import shutil

from .common import USAGE, IconsError, write_atomic
from .library import lock_entry, mime_of, refuse_redistribution, sha256_bytes, update_lock

SIZES = (24, 32, 48, 64, 96, 128, 256, 512)
LIGHT_PLATE = (0xE9, 0xEB, 0xEF, 255)


class NeedImaging(Exception):
    """Pillow or numpy is missing: run the same command again under uv with them."""


def imaging():
    try:
        import numpy  # noqa: F401
        from PIL import Image
    except ImportError:
        raise NeedImaging()
    return Image


def source_for(lib, e, size):
    """The stored file to start from: 512.webp for a drawn picture asked above 128, else the 128 file."""
    if size > 128:
        big = e.get("file512") or (e["file128"].replace("/128.webp", "/512.webp") if 512 in (e.get("sizes") or []) else None)
        if big and os.path.isfile(lib.path(big)):
            return big
        raise IconsError(USAGE, "%s is stored at 128 px only; a larger size needs its upstream source, "
                                "which this version does not fetch" % e["ref"])
    return e["file128"]


def picture_bytes(lib, e, size=128, fmt=None, plate=False, built=False):
    """(bytes, extension) of `e` at `size` px. Byte-exact for the stored 128 WebP when nothing changes."""
    src = source_for(lib, e, size)
    ext = os.path.splitext(src)[1].lstrip(".")
    fmt = (fmt or ext).lower()
    with open(lib.path(src), "rb") as f:
        data = f.read()
    if size == 128 and fmt == ext and not plate and src == e["file128"]:
        return data, ext
    Image = imaging()
    img = Image.open(io.BytesIO(data)).convert("RGBA")
    if built:
        from .cutout import square
        img = square(img, size)
    elif img.size != (size, size):
        img = img.resize((size, size), Image.LANCZOS)
    if plate:
        bg = Image.new("RGBA", img.size, LIGHT_PLATE)
        bg.alpha_composite(img)
        img = bg
    out = io.BytesIO()
    if fmt == "png":
        img.save(out, "PNG", optimize=True)
    elif fmt == "webp":
        img.save(out, "WEBP", quality=90, method=4)
    else:
        raise IconsError(USAGE, "format %s: use webp or png" % fmt)
    return out.getvalue(), fmt


def get(lib, ref, size=128, as_="file", out=None, built=False, plate=False):
    """`icons get`: a dict for --json, with `text` to print for the data-uri and svg-symbol forms."""
    if size not in SIZES:
        raise IconsError(USAGE, "--size %s: one of %s" % (size, ", ".join(map(str, SIZES))))
    e = lib.entry(ref)
    if e.get("redistribute", "any") == "none":
        refuse_redistribution([e], "get")
    if e.get("redistribute", "any") == "in-product-only" and not (built and out):
        raise IconsError(USAGE, "%s may only go into an app: use get --built --out FILE" % ref)
    fmt = "png" if as_ == "png" else None
    data, ext = picture_bytes(lib, e, size, fmt=fmt, plate=plate, built=built and size != 128)
    res = {"ref": ref, "size": size, "bytes": len(data), "sha256": sha256_bytes(data), "library": lib.version(),
           "licence": e.get("licence", "")}
    if out:
        write_atomic(out, data)
        folder = os.path.dirname(os.path.abspath(out))
        key = os.path.splitext(os.path.basename(out))[0]
        update_lock(folder, {key: lock_entry(lib, e, res["sha256"], size, os.path.basename(out))}, lib)
        res["file"] = out
        if size == 128 and data == _stored(lib, e):
            res["note"] = "the stored 128 px file, copied byte for byte"
        return res
    mime = "image/%s" % ext if ext != "jpg" else "image/jpeg"
    uri = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())
    if as_ == "data-uri":
        res["text"] = uri
    elif as_ == "svg-symbol":
        sym = ref.replace("/", "--")
        res["text"] = ('<svg xmlns="http://www.w3.org/2000/svg" style="display:none"><symbol id="%s" viewBox="0 0 %d %d">'
                       '<image href="%s" width="%d" height="%d"/></symbol></svg>' % (sym, size, size, uri, size, size))
    else:
        res["file"] = lib.path(e["file128"]) if size == 128 and ext == "webp" else None
        if res["file"] is None:
            raise IconsError(USAGE, "--as file at another size needs --out FILE")
        res["text"] = res["file"]
    return res


def _stored(lib, e):
    with open(lib.path(e["file128"]), "rb") as f:
        return f.read()


def export(lib, refs, to, size=128, fmt="webp", name=None):
    """`icons export`: the files, then the lock and LICENCES.txt. Every ref is checked before any file is written."""
    if name and len(refs) != 1:
        raise IconsError(USAGE, "--name renames one picture: give one ref")
    entries = [lib.entry(r) for r in refs]
    refuse_redistribution(entries, "export")
    os.makedirs(to, exist_ok=True)
    rows, lock = [], {}
    for e in entries:
        data, ext = picture_bytes(lib, e, size, fmt=fmt)
        base = name or e["ref"].split("/", 1)[1]
        fname = "%s.%s" % (base, ext)
        write_atomic(os.path.join(to, fname), data)
        sha = sha256_bytes(data)
        lock[base] = lock_entry(lib, e, sha, size, fname)
        rows.append({"file": os.path.join(to, fname), "ref": e["ref"], "size": size, "bytes": len(data), "sha256": sha,
                     "licence": e.get("licence", "")})
    update_lock(to, lock, lib)
    return {"files": rows, "lock": os.path.join(to, "icons.lock.json"), "licences": os.path.join(to, "LICENCES.txt")}


def copy_tree_file(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)


__all__ = ["get", "export", "picture_bytes", "NeedImaging", "imaging", "mime_of"]
