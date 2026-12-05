"""`icons embed`: replace `icon:<ref>[?size=N]` placeholders anywhere in a file with data URIs (design 5.3 T2).

Anywhere in the text: an `<img src>`, a CSS `url()`, a JS string, a JSON block. The stored 128 px file is
embedded as it is, never resized: a `?size=N` on an `<img>` becomes its `width` and `height`. The full
licence text of each family used goes into one HTML comment at the top. An unknown ref, or a picture
whose licence does not allow a standalone copy, stops the run before anything is written; so does a page
that would pass `--budget`. Every run ends with the `--check` pass.
"""
from __future__ import annotations

import os
import re

from .common import BUDGET, NOTHING, OK, IconsError, write_atomic
from .library import refuse_redistribution

PLACEHOLDER = re.compile(r"icon:([a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*)(?:\?size=(\d+))?")
IMG_TAG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
COMMENT = re.compile(r"<!-- icons:.*?-->\n?", re.DOTALL)
UNITS = {"KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30, "B": 1}


def parse_budget(text):
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([KMG]?B)?\s*$", (text or "5MB").upper())
    if not m:
        raise IconsError(2, "--budget %r is not a size like 5MB" % text)
    return int(float(m.group(1)) * UNITS[m.group(2) or "B"])


def human(n):
    if n >= 1 << 20:
        return "%.1f MB" % (n / (1 << 20))
    return "%d KB" % max(1, round(n / 1024))


def leftovers(text):
    return PLACEHOLDER.findall(text)


def _sized_img(tag):
    """An <img> holding one placeholder with ?size gets width and height, unless it has a width already."""
    m = PLACEHOLDER.search(tag)
    if not m or not m.group(2) or re.search(r"\swidth\s*=", tag, re.IGNORECASE):
        return tag
    n = m.group(2)
    if tag.endswith("/>"):
        head, tail = tag[:-2].rstrip(), " />"
    else:
        head, tail = tag[:-1].rstrip(), ">"
    return head + ' width="%s" height="%s"' % (n, n) + tail


def plan(text, lib):
    """(new text, report) or IconsError. Nothing is written here."""
    refs = []
    for ref, _ in PLACEHOLDER.findall(text):
        if ref not in refs:
            refs.append(ref)
    by_ref = lib.by_ref()
    unknown = [r for r in refs if r not in by_ref]
    if unknown:
        raise IconsError(NOTHING, "unknown refs: %s. Nothing written." % ", ".join(unknown), {"unknown": unknown})
    entries = [by_ref[r] for r in refs]
    refuse_redistribution(entries, "embed")
    uris = {r: lib.data_uri(r) for r in refs}
    count = len(PLACEHOLDER.findall(text))
    text = IMG_TAG.sub(lambda m: _sized_img(m.group(0)), text)
    out = PLACEHOLDER.sub(lambda m: uris[m.group(1)], text)
    if refs:
        out = COMMENT.sub("", out)
        out = _with_comment(out, licence_comment(lib, entries))
    return out, {"placeholders": count, "pictures": len(refs), "refs": refs,
                 "licences": sorted({e.get("licence", "") for e in entries})}


def licence_comment(lib, entries):
    head = ", ".join("%s (%s)" % (e["ref"], e.get("licence", "")) for e in entries)
    body = lib.licences_block(entries).replace("--", "- -")
    return "<!-- icons: %s\n\n%s-->\n" % (head, body)


def _with_comment(text, comment):
    m = re.match(r"\s*<!doctype[^>]*>\n?", text, re.IGNORECASE)
    if m:
        return text[:m.end()] + ("" if text[m.end() - 1:m.end()] == "\n" else "\n") + comment + text[m.end():]
    return comment + text


def embed(path, lib, budget="5MB", check_only=False):
    """Run embed on `path`; returns (exit code, report)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    name = os.path.basename(path)
    if check_only:
        left = leftovers(text)
        return (NOTHING if left else OK), {"file": name, "left": len(left),
                                           "refs": sorted({r for r, _ in left})}
    new, report = plan(text, lib)
    added = len(new.encode("utf-8")) - len(text.encode("utf-8"))
    limit = parse_budget(budget)
    report.update({"file": name, "added_bytes": added, "budget_bytes": limit,
                   "total_bytes": len(new.encode("utf-8"))})
    if len(new.encode("utf-8")) > limit:
        report["over_budget"] = True
        return BUDGET, report
    if new != text:
        write_atomic(path, new)
    left = leftovers(new)
    report["left"] = len(left)
    return (NOTHING if left else OK), report
