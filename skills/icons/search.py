"""Search: the shared scorer (a port of lomem's `pictureSearch.ts`) and the CLI's `find` on top of it.

The scorer has three copies: the page's JS, this file and lomem's TypeScript. One file of golden queries,
`contract/golden-search.json`, holds them together (design 16.10): each side's tests run it.

Scores: name 10, name prefix 8, keyword 6, keyword prefix 4, one typo 2 (in a word of 5 letters or more),
summed over the words asked; equal scores keep the families' order. Filler words are dropped.

The CLI adds an English-first filter on top, not inside the scorer (design 5.3 T1): on the real catalog
"pain" has 43 keyword hits that are all French for bread. So `find` reads names and English keywords
unless the ask has non-Latin letters or `--lang any` is given, and a hit through another language is never
confident.
"""
from __future__ import annotations

import math
import re
import unicodedata

from . import budget
from .common import LANGS

FAMILIES = ["Gemini glossy", "Gemini clay", "Fluent 3D", "Noto 3D", "Noto flat"]
SCORE = {"name": 10, "namePrefix": 8, "keyword": 6, "keywordPrefix": 4, "typo": 2}
TYPO_MIN_LETTERS = 5
CONFIDENT = 8
FILLER = None  # filled below from the same words lomem lists
_FILLER_TEXT = ("the and for with that this some something what από για και που ένα μια κάτι una uno con que "
                "para por los las algo les des une avec pour qui sur quelque chose per che della del qualcosa")


def words(text):
    """Lower-case words without accents: "Ρολόι χειρός" is `ρολοι`, `χειροσ`."""
    text = unicodedata.normalize("NFD", text or "")
    text = "".join(c for c in text if not unicodedata.category(c).startswith("M")).lower().replace("ς", "σ")
    out, cur = [], []
    for c in text:
        if unicodedata.category(c)[0] in "LN":
            cur.append(c)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


FILLER = frozenset(words(_FILLER_TEXT))


def one_edit_away(a, b):
    """One letter added, left out, changed, or swapped with the next."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < len(a) and i < len(b) and a[i] == b[i]:
        i += 1
    swapped = (i + 1 < len(a) and i + 1 < len(b) and a[i] == b[i + 1] and a[i + 1] == b[i]
               and a[i + 2:] == b[i + 2:])
    return swapped or a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i:]


def family_index(family):
    return FAMILIES.index(family) if family in FAMILIES else len(FAMILIES)


def index_pictures(catalog, langs=None):
    """Each record with its words; `langs` limits the keywords read (None reads every language)."""
    out = []
    for p in catalog:
        kws = []
        for lang, items in (p.get("keywords") or {}).items():
            if langs is not None and lang not in langs:
                continue
            for text in items:
                kws.append({"text": text, "lang": lang, "words": words(text)})
        out.append({"picture": p, "family": family_index(p.get("family")), "name": words(p.get("name", "")),
                    "keywords": kws})
    return out


def score_word(word, target, exact, prefix):
    if word == target:
        return exact
    if len(word) > 2 and target.startswith(word):
        return prefix
    return SCORE["typo"] if len(target) >= TYPO_MIN_LETTERS and one_edit_away(word, target) else 0


def asked_words(query):
    typed = words(query)
    meaning = [w for w in typed if w not in FILLER]
    return meaning or typed


def search_pictures(index, query):
    """Every picture a word of the query matches, best first; equal scores in the families' order.

    Each match is {picture, score, matched, per_word, via}: `per_word` is each word's best score and
    `via` says where the best word hit came from ({"lang": "en", "keyword": "camera"} or keyword None for
    the name)."""
    asked = asked_words(query)
    found = []
    for item in index:
        score = 0
        matched = []
        per_word = []
        vias = []
        for word in asked:
            best = 0
            best_via = None
            for n in item["name"]:
                s = score_word(word, n, SCORE["name"], SCORE["namePrefix"])
                if s > best:
                    best, best_via = s, {"lang": "name", "keyword": None}
            for k in item["keywords"]:
                hit = 0
                for w in k["words"]:
                    hit = max(hit, score_word(word, w, SCORE["keyword"], SCORE["keywordPrefix"]))
                if hit and k["text"] not in matched:
                    matched.append(k["text"])
                if hit > best:
                    best, best_via = hit, {"lang": k["lang"], "keyword": k["text"]}
            score += best
            per_word.append(best)
            vias.append((best, best_via))
        # A word that matched only through another language shows: such a hit is never confident.
        other = [v for _, v in vias if v and v["lang"] not in ("name", "en")]
        strongest = sorted((x for x in vias if x[1]), key=lambda x: -x[0])
        via = other[0] if other else (strongest[0][1] if strongest else None)
        if score:
            found.append({"picture": item["picture"], "score": score, "matched": matched,
                          "per_word": per_word, "via": via, "family": item["family"]})
    found.sort(key=lambda m: (-m["score"], m["family"]))
    return found


def similar_pictures(index, ref, count):
    """The pictures most like one: those sharing its name's words first, then its rarer English keywords."""
    bags = []
    for p in index:
        en = [w for t in (p["picture"].get("keywords") or {}).get("en", []) for w in words(t)]
        bag = {w for w in p["name"] + en if len(w) > 2 and w not in FILLER}
        bags.append((p, bag))
    like = next(((p, b) for p, b in bags if p["picture"]["ref"] == ref), None)
    if like is None:
        return []
    seen = {}
    for _, bag in bags:
        for w in bag:
            seen[w] = seen.get(w, 0) + 1

    def rarity(w):
        return math.log(len(bags) / seen.get(w, 1))

    scored = []
    for p, bag in bags:
        if p is like[0]:
            continue
        shared = sum(rarity(w) for w in bag if w in like[1])
        score = shared / math.sqrt(8 + len(bag))
        for w in p["name"]:
            if w in like[0]["name"] and w in like[1]:
                score += rarity(w)
        if score > 0:
            scored.append((score, p["family"], p["picture"]))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [t[2] for t in scored[:count]]


# --- the CLI's find -------------------------------------------------------------------------------------

LATIN = re.compile(r"^[a-z0-9]*$")


def non_latin(ask):
    return any(not LATIN.match(w) for w in words(ask))


def split_asks(args):
    """`find camera wallet "pocket watch"` and `pick "bank, wallet, tooth"` both give a list of asks."""
    asks = []
    for a in args:
        for part in a.split(","):
            part = part.strip()
            if part:
                asks.append(part)
    return asks


def _filter(catalog, style=None, set_=None, group=None):
    out = []
    for e in catalog:
        if e.get("retired"):
            continue
        if style and e.get("style") != style:
            continue
        if set_ and e["ref"].split("/")[0] != set_:
            continue
        if group and (e.get("group") or "").lower() != group.lower():
            continue
        out.append(e)
    return out


def _rank_key(m, size, on):
    e = m["picture"]
    small = 0
    if size and size <= 24:
        small = 0 if e.get("style") == "flat" else 1
    contrast = 0
    if on == "dark" and e.get("tone") == "dark":
        contrast = 1
    if on == "light" and e.get("tone") == "light":
        contrast = 1
    return (small, -m["score"], contrast, m["family"])


def hit_of(m):
    e = m["picture"]
    via = m["via"] or {"lang": "name", "keyword": None}
    return {"ref": e["ref"], "name": e.get("name", ""), "family": e.get("family", ""), "style": e.get("style", ""),
            "group": e.get("group", ""), "score": m["score"], "licence": e.get("licence", ""),
            "via": {"lang": "en" if via["lang"] == "name" else via["lang"], "keyword": via["keyword"]}}


def find_one(catalog, ask, style=None, set_=None, group=None, on=None, size=None, lang="en", n=5):
    """The answer for one ask: {ask, hits, near?, hint?, confident}.

    A hit matches every word of the ask; anything else that scores is near. A hit is confident when its
    score is 8 or more (a name, a name prefix, or several keywords) and it came through the name or an
    English keyword."""
    if lang == "en" and non_latin(ask):
        lang = "any"
    langs = None if lang == "any" else {lang}
    pool = _filter(catalog, style, set_, group)
    matches = search_pictures(index_pictures(pool, langs), ask)
    full = [m for m in matches if all(m["per_word"])]
    part = [m for m in matches if not all(m["per_word"])]
    full.sort(key=lambda m: _rank_key(m, size, on))
    part.sort(key=lambda m: _rank_key(m, size, on))
    hits = [hit_of(m) for m in full[:n]]
    out = {"ask": ask, "hits": hits}
    out["confident"] = bool(hits) and hits[0]["score"] >= CONFIDENT and hits[0]["via"]["lang"] in ("en",)
    if not hits:
        out["near"] = [{"ref": m["picture"]["ref"], "score": m["score"]} for m in part[:n]]
        draw_style = style if style in ("clay", "glossy") else "clay"
        out["hint"] = 'icons draw "%s" --style %s   (costs about $%.2f; ask first)' % (
            ask, draw_style, 4 * budget.default_price_u() / budget.MICRO)
    return out


def one_style(catalog, asks, lang="en", size=None, on=None):
    """The one style that covers the most asks (design 5.3 T16); ties go to clay, the default look."""
    order = ["clay", "glossy", "3d", "flat"]
    styles = sorted({e.get("style") for e in catalog if e.get("style")}, key=lambda s: order.index(s) if s in order else 9)
    best = None
    per_style = {}
    for st in styles:
        picks = {}
        for ask in asks:
            r = find_one(catalog, ask, style=st, lang=lang, size=size, on=on, n=1)
            if r["hits"]:
                picks[ask] = r["hits"][0]["ref"]
        per_style[st] = picks
        if best is None or len(picks) > len(per_style[best]):
            best = st
    if best is None:
        return {"style": None, "covers": [], "missing": list(asks), "picks": {}, "other": {}}
    picks = per_style[best]
    missing = [a for a in asks if a not in picks]
    other = {}
    for a in missing:
        alts = {st: p[a] for st, p in per_style.items() if a in p}
        if alts:
            other[a] = alts
    return {"style": best, "covers": [a for a in asks if a in picks], "missing": missing, "picks": picks, "other": other}


def nearest(catalog, ask, lang="en"):
    """The best ref for an ask, hit or near, with a flag; None when nothing scores."""
    r = find_one(catalog, ask, lang=lang, n=1)
    if r["hits"]:
        return r["hits"][0]["ref"], False
    if r.get("near"):
        return r["near"][0]["ref"], True
    return None, False


__all__ = ["words", "one_edit_away", "index_pictures", "search_pictures", "similar_pictures", "find_one",
           "one_style", "split_asks", "nearest", "LANGS"]
