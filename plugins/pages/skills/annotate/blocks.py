"""blocks.json document model — annotate's canonical doc structure.

Schema:
    {
      "response_id": str,
      "title": str,
      "blocks": [{"id": "section-N", "title": str, "markdown": str, ...}, ...]
    }

Per-block versions are NOT stored here. They are derived from a
per-block content-hash chain in `versions.json` (see versions.py). The
legacy `version` field on blocks (if present from older data or from
Claude habit) is stripped on save and ignored on read.

Block ids are stable for the session — minted once via next_block_id(),
never reassigned. update_block() is a no-op when content is unchanged
(content-hash dedup for re-apply safety).
"""
from __future__ import annotations

import json
import re as _re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from webcompanion.atomic import write_text_atomic
from skills.annotate.explain import _languages
from skills.annotate.kinds import KINDS, RETIRED, trait


# Every key the document format reads. A block with none of the content keys
# but an unknown one is an authoring mistake, not an empty block.
BLOCK_KEYS = frozenset({
    "id", "kind", "spec", "markdown", "title", "code", "anchor",
    "version", "warnings", "svg", "svgs", "key", "flavours", "views",
    # `explain`'s compiled pane, the same way `svg` carries a diagram's.
    "view",
    # The reader's words, and the hash of the stored text a pulled copy was
    # built on (pull.py); push.py reads both, neither renders.
    "mine", "base",
})


# Every kind the renderer knows. `diagram` (Mermaid) was removed once the
# flowchart kind covered its cases with a renderer the page understands; it is
# named below so a spec written against the old menu fails loudly instead of
# rendering as an empty card.
BLOCK_KINDS = frozenset(KINDS)
RETIRED_KINDS = {k: v["message"] for k, v in RETIRED.items()}


class UnknownBlockKindError(ValueError):
    """A block names a kind the renderer does not have."""


class BlockContentError(ValueError):
    """A block would render as nothing because its content is under a key the
    document format does not read."""


class BlocksFileError(ValueError):
    """blocks.json is missing or is not valid JSON.

    This used to come back as an empty document, and a push replaces the
    stored page wholesale, so a mistyped path or one trailing comma emptied the
    page the reader had open while the push reported success."""


class ChoiceSpecError(ValueError):
    """A choice block's `group`, or an option's `markdown`, has the wrong shape.

    Both are optional. A wrong shape is refused at push time rather than
    rendered, because the page would otherwise drop the field in silence: a
    numeric group would form no queue, and a list in `markdown` would render
    as nothing under its option."""


CHOICE_GROUP_MAX = 80


def _check_choice_specs(blocks: list[dict[str, Any]]) -> None:
    problems = []
    for b in blocks:
        if b.get("kind") != "choice":
            continue
        bid = b.get("id", "?")
        spec = b.get("spec") or {}
        if "group" in spec:
            g = spec["group"]
            if not isinstance(g, str) or not g.strip():
                problems.append(f"{bid}: `group` must be a non-blank string")
            elif len(g) > CHOICE_GROUP_MAX:
                problems.append(f"{bid}: `group` is {len(g)} characters, "
                                f"over the {CHOICE_GROUP_MAX} limit")
        options = spec.get("options") or []
        if not isinstance(options, list) or not all(isinstance(o, dict) for o in options):
            problems.append(f"{bid}: `options` must be a list of objects")
            continue
        for o in options:
            if "markdown" in o and not isinstance(o["markdown"], str):
                problems.append(f"{bid}: option {o.get('id', '?')!r} has a "
                                f"`markdown` that is not a string")
    if problems:
        raise ChoiceSpecError(
            f"{len(problems)} choice spec problem(s), and the page would drop "
            f"the field in silence — " + "; ".join(problems[:4]))


class CompareSpecError(ValueError):
    """A compare block's side has the wrong shape. The page reads `code`,
    `label`, `path` and `lang` as strings; anything else would draw an empty
    pane with no word of why."""


COMPARE_SIDES = ("before", "after")
COMPARE_SIDE_KEYS = ("label", "path", "lang", "code")


def _check_compare_specs(blocks: list[dict[str, Any]]) -> None:
    problems = []
    for b in blocks:
        if b.get("kind") != "compare":
            continue
        bid = b.get("id", "?")
        spec = b.get("spec") or {}
        for side in COMPARE_SIDES:
            if side not in spec or spec[side] is None:
                continue
            v = spec[side]
            if not isinstance(v, dict):
                problems.append(f"{bid}: `{side}` must be an object")
                continue
            for k in COMPARE_SIDE_KEYS:
                if k in v and not isinstance(v[k], str):
                    problems.append(f"{bid}: `{side}.{k}` must be a string")
            lang = v.get("lang")
            if isinstance(lang, str) and lang.strip():
                known = _languages()
                if known and lang.strip().lower() not in known:
                    problems.append(f"{bid}: `{side}.lang: {lang!r}` has no "
                                    f"highlighter (static/code-languages.json); "
                                    f"leave it out to go by `path`")
        if "code" in spec or "left" in spec or "right" in spec:
            problems.append(f"{bid}: the sides are `before` and `after`, each "
                            f"with its own `code`")
    if problems:
        raise CompareSpecError(
            f"{len(problems)} compare spec problem(s) — " + "; ".join(problems[:4]))


class PartSpecError(ValueError):
    """A `decisions`, `facts` or `jobs` block has the wrong shape. The page
    paints exactly what it is given, so a missing question or a job that waits
    on an id that does not exist would draw a part that is quietly wrong."""


DECISION_STATUSES = ("open", "answered")
DECISION_OPTION_IDS = ("a", "b", "c", "d")
DECISION_CHANGES = ("easy", "hard")
PART_TEXT_MAX, PART_LABEL_MAX, PART_DETAIL_MAX = 200, 80, 300
# As a page reads it: "<b" opens a tag, "costs < half" is words.
_HTML = _re.compile(r"<[A-Za-z/!]")
DECISION_OPTIONS_MIN, DECISION_OPTIONS_MAX = 2, 4
JOB_STATUSES = ("todo", "running", "done", "blocked")
FACTS_MIN, FACTS_MAX = 2, 6
FACT_VALUE_MAX, FACT_LABEL_MAX = 20, 40
_DECISION_ID = _re.compile(r"^D[1-9]\d*$")
_JOB_ID = _re.compile(r"^J[1-9]\d*$")


class BlockShapeError(ValueError):
    """A block has no usable id, shares one with another, or holds a value of
    the wrong type. Two blocks with one id were stored as one, so the first
    one's content was lost while the push reported success."""


def _where(i: int, b: dict) -> str:
    return b["id"] if isinstance(b.get("id"), str) and b["id"] else f"blocks[{i}]"


def _block_list(raw: dict, path: Path) -> list[dict[str, Any]]:
    """The blocks of the file, each an object whose fields have the types
    everything below reads them as."""
    blocks = raw.get("blocks") or []
    if not isinstance(blocks, list):
        raise BlocksFileError(f"{path}: `blocks` must be a list")
    problems = []
    for i, b in enumerate(blocks):
        if not isinstance(b, dict):
            problems.append(f"blocks[{i}]: must be an object")
            continue
        for key, want, word in (("kind", str, "a string"), ("markdown", str, "a string"),
                                ("spec", dict, "an object")):
            if key == "spec" and isinstance(b.get("kind"), str) and trait(b["kind"], "painter"):
                continue                      # _check_part_specs says it
            if b.get(key) is not None and not isinstance(b[key], want):
                problems.append(f"{_where(i, b)}: `{key}` must be {word}")
    if problems:
        raise BlockShapeError("; ".join(problems[:4]))
    return blocks


def _check_ids(blocks: list[dict[str, Any]]) -> None:
    problems, seen = [], set()
    for i, b in enumerate(blocks):
        bid = b.get("id")
        if not isinstance(bid, str) or not bid.strip():
            problems.append(f"blocks[{i}]: needs an `id`, such as {f'section-{i + 1}'!r}")
        elif bid.startswith("__"):
            problems.append(f"blocks[{i}]: the id {bid!r} starts with `__`, which is "
                            f"kept for the page's own data")
        elif bid in seen:
            problems.append(f"blocks[{i}]: the id {bid!r} is used twice, and one of the "
                            f"two would be lost")
        else:
            seen.add(bid)
    if problems:
        raise BlockShapeError("; ".join(problems[:4]))


def _text(v: Any, one_line: bool = False) -> bool:
    return isinstance(v, str) and bool(v.strip()) and not (one_line and "\n" in v.strip())


def _items(bid: str, spec: dict, key: str, problems: list) -> list:
    items = spec.get(key)
    if not isinstance(items, list) or not items:
        problems.append(f"{bid}: `spec.{key}` must be a non-empty list")
        return []
    return [(i, it) for i, it in enumerate(items) if isinstance(it, dict)
            or problems.append(f"{bid}: {key}[{i}] must be an object")]


def _short(where: str, key: str, v: Any, limit: int, problems: list, required: bool = True) -> None:
    """One line of plain words: a string, not blank, one line, under `limit`
    characters and with no HTML in it (the page paints it as text)."""
    if v is None and not required:
        return
    if not _text(v, one_line=True):
        problems.append(f"{where}: `{key}` must be a non-blank one-line string")
    elif len(v) > limit:
        problems.append(f"{where}: `{key}` is {len(v)} characters, over the {limit} limit")
    elif _HTML.search(v):
        problems.append(f"{where}: `{key}` must be plain words, no HTML")


def _check_decisions(bid: str, spec: dict, problems: list) -> None:
    seen = set()
    for i, d in _items(bid, spec, "decisions", problems):
        did = d.get("id")
        where = f"{bid}: decisions[{i}]"
        if not isinstance(did, str) or not _DECISION_ID.match(did):
            problems.append(f"{where}: `id` must look like D1, D2, ...")
        elif did in seen:
            problems.append(f"{where}: `id` {did!r} is used twice")
        else:
            seen.add(did)
        if "recommendation" in d:
            problems.append(f"{where}: `recommendation` is now `recommended`, the id of "
                            f"one of its `options`")
        if not _text(d.get("question")):
            problems.append(f"{where}: `question` must be a non-blank string")
        if not _text(d.get("why"), one_line=True):
            problems.append(f"{where}: `why` must be a non-blank string on one line")
        for key in ("switch_if", "next"):
            _short(where, key, d.get(key), PART_TEXT_MAX, problems, required=False)
        change = d.get("change", "easy")
        if change not in DECISION_CHANGES:
            problems.append(f"{where}: `change` must be one of {', '.join(DECISION_CHANGES)}")
        elif change == "hard" and not _text(d.get("change_note")):
            problems.append(f"{where}: a hard decision needs `change_note`, what undoing it costs")
        _short(where, "change_note", d.get("change_note"), PART_TEXT_MAX, problems, required=False)
        opts = d.get("options")
        ids: list = []
        if not isinstance(opts, list) or not DECISION_OPTIONS_MIN <= len(opts) <= DECISION_OPTIONS_MAX:
            problems.append(f"{where}: `options` must be a list of {DECISION_OPTIONS_MIN} "
                            f"to {DECISION_OPTIONS_MAX}")
        else:
            for k, o in enumerate(opts):
                if not isinstance(o, dict):
                    problems.append(f"{where}: options[{k}] must be an object")
                    continue
                ow = f"{where}: options[{k}]"
                oid = o.get("id")
                if oid not in DECISION_OPTION_IDS:
                    problems.append(f"{ow} `id` must be one of {', '.join(DECISION_OPTION_IDS)}")
                elif oid in ids:
                    problems.append(f"{where}: option id {oid!r} is used twice")
                else:
                    ids.append(oid)
                _short(ow, "label", o.get("label"), PART_LABEL_MAX, problems)
                if "trade" in o:
                    _short(ow, "trade", o.get("trade"), PART_TEXT_MAX, problems)
                elif "gain" not in o or "cost" not in o:
                    problems.append(f"{ow} needs `trade`, or both `gain` and `cost`")
                for key in ("gain", "cost"):
                    if key in o:
                        _short(ow, key, o.get(key), PART_TEXT_MAX, problems)
                _short(ow, "detail", o.get("detail"), PART_DETAIL_MAX, problems, required=False)
        rec = d.get("recommended")
        if rec not in ids:
            problems.append(f"{where}: `recommended` must name one of the option ids")
        status = d.get("status")
        chosen, answer = d.get("chosen"), d.get("answer")
        if status not in DECISION_STATUSES:
            problems.append(f"{where}: `status` must be one of {', '.join(DECISION_STATUSES)}")
        elif status == "open":
            if chosen not in (None, "") or answer not in (None, ""):
                problems.append(f"{where}: an open decision has no `chosen` or `answer` — "
                                f"silence is not a yes")
            if d.get("outcome") not in (None, ""):
                problems.append(f"{where}: `outcome` only goes on an answered decision")
        else:
            if chosen in (None, "") and not _text(answer):
                problems.append(f"{where}: an answered decision needs the reader's `chosen` "
                                f"option or their `answer`")
            if chosen not in (None, "") and chosen not in ids:
                problems.append(f"{where}: `chosen` must name one of the option ids")
            if answer not in (None, "") and not _text(answer):
                problems.append(f"{where}: `answer` must be a non-blank string")
            _short(where, "outcome", d.get("outcome"), PART_TEXT_MAX, problems, required=False)


def _check_facts(bid: str, spec: dict, problems: list) -> None:
    facts = [(i, f) for i, f in _items(bid, spec, "facts", problems)]
    if facts and not FACTS_MIN <= len(spec["facts"]) <= FACTS_MAX:
        problems.append(f"{bid}: a facts strip has {FACTS_MIN} to {FACTS_MAX} facts "
                        f"(found {len(spec['facts'])})")
    for i, f in facts:
        where = f"{bid}: facts[{i}]"
        for k, limit in (("value", FACT_VALUE_MAX), ("label", FACT_LABEL_MAX)):
            v = f.get(k)
            if not _text(v, one_line=True):
                problems.append(f"{where}: `{k}` must be a non-blank one-line string")
            elif len(v) > limit:
                problems.append(f"{where}: `{k}` is {len(v)} characters, over the {limit} limit")


def _check_jobs(bid: str, spec: dict, problems: list) -> None:
    jobs = _items(bid, spec, "jobs", problems)
    ids = [j.get("id") for _, j in jobs if isinstance(j.get("id"), str)]
    seen = set()
    for i, j in jobs:
        jid = j.get("id")
        where = f"{bid}: jobs[{i}]"
        if not isinstance(jid, str) or not _JOB_ID.match(jid):
            problems.append(f"{where}: `id` must look like J1, J2, ...")
        elif jid in seen:
            problems.append(f"{where}: `id` {jid!r} is used twice")
        else:
            seen.add(jid)
        for k in ("title", "does"):
            if not _text(j.get(k), one_line=True):
                problems.append(f"{where}: `{k}` must be a non-blank one-line string")
        if j.get("status") not in JOB_STATUSES:
            problems.append(f"{where}: `status` must be one of {', '.join(JOB_STATUSES)}")
        after = j.get("after", [])
        if not isinstance(after, list) or not all(isinstance(a, str) for a in after):
            problems.append(f"{where}: `after` must be a list of job ids")
            continue
        for a in after:
            if a == jid:
                problems.append(f"{where}: waits on itself")
            elif a not in ids:
                problems.append(f"{where}: `after` names {a!r}, which is not a job here")
    waits = {j["id"]: [a for a in j.get("after", []) if a in ids]
             for _, j in jobs if isinstance(j.get("id"), str)
             and isinstance(j.get("after", []), list)}
    state: dict = {}

    def loops(n):
        if state.get(n) == 1:
            return True
        if state.get(n) == 2:
            return False
        state[n] = 1
        if any(loops(m) for m in waits.get(n, []) if m != n):
            return True
        state[n] = 2
        return False
    if any(loops(n) for n in waits):
        problems.append(f"{bid}: jobs wait on each other in a circle")


# kind -> checker. The registry says which kinds are these (`painter` trait).
_PART_CHECKS = {"decisions": _check_decisions, "facts": _check_facts, "jobs": _check_jobs}


def _check_part_specs(blocks: list[dict[str, Any]]) -> None:
    problems: list = []
    for b in blocks:
        check = _PART_CHECKS.get(trait(b.get("kind"), "painter"))
        if not check:
            continue
        spec = b.get("spec")
        if not isinstance(spec, dict):
            problems.append(f"{b.get('id', '?')}: `spec` must be an object")
            continue
        check(b.get("id", "?"), spec, problems)
    if problems:
        raise PartSpecError(
            f"{len(problems)} part spec problem(s) — " + "; ".join(problems[:5]))


@dataclass
class BlocksDoc:
    response_id: str = ""
    title: str = ""
    blocks: list[dict[str, Any]] = field(default_factory=list)
    glossary: list[dict[str, Any]] = field(default_factory=list)


def load(path: Path) -> BlocksDoc:
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BlocksFileError(f"{path}: no such file") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise BlocksFileError(f"{path}: not valid JSON ({e})") from None
    except OSError as e:
        raise BlocksFileError(f"{path}: cannot be read ({e})") from None
    if not isinstance(raw, dict):
        raise BlocksFileError(f"{path}: expected a JSON object with a `blocks` list")
    source = _block_list(raw, path)
    # Drop markdown blocks with no content — a blank card is pure noise (one
    # real push shipped a 0-char untitled block). Spec blocks (kind set) carry
    # their content in `spec`, so they pass regardless of markdown.
    #
    # A block carrying content under some OTHER key is an authoring mistake,
    # not an empty block, and dropping it silently loses work: a push that put
    # its prose in `text` instead of `markdown` shipped two pages with every
    # paragraph missing and reported success. Those are named and refused.
    unknown = [b for b in source
               if b.get("kind") and b["kind"] not in BLOCK_KINDS]
    if unknown:
        detail = "; ".join(
            f'{b.get("id", "?")}: {b["kind"]!r}'
            + (f' ({RETIRED_KINDS[b["kind"]]})' if b["kind"] in RETIRED_KINDS else "")
            for b in unknown[:4])
        raise UnknownBlockKindError(
            f"{len(unknown)} block(s) name a kind the renderer does not have, "
            f"and an unknown kind renders as an empty card — {detail}. "
            f"Known kinds: {', '.join(sorted(BLOCK_KINDS))}.")
    blocks, mistaken = [], []
    for b in source:
        if b.get("kind") or (b.get("markdown") or "").strip():
            blocks.append(b)
        elif set(b) - BLOCK_KEYS:
            mistaken.append(b)
    if mistaken:
        detail = "; ".join(
            f'{b.get("id", "?")} has {sorted(set(b) - BLOCK_KEYS)}'
            for b in mistaken[:4])
        raise BlockContentError(
            f"{len(mistaken)} block(s) would render as nothing: no `kind`, no "
            f"`markdown`, and an unknown key holding the content — {detail}. "
            f"Prose goes in `markdown`.")
    _check_ids(blocks)
    _check_choice_specs(blocks)
    _check_compare_specs(blocks)
    _check_part_specs(blocks)
    return BlocksDoc(
        response_id=raw.get("response_id", ""),
        title=raw.get("title", ""),
        blocks=blocks,
        glossary=list(raw.get("glossary") or []),
    )


def save_atomic(path: Path, doc: BlocksDoc) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = [{k: v for k, v in b.items() if k != "version"} for b in doc.blocks]
    out: dict[str, Any] = {
        "response_id": doc.response_id,
        "title": doc.title,
        "blocks": cleaned,
    }
    if doc.glossary:
        out["glossary"] = doc.glossary
    write_text_atomic(path, json.dumps(out, indent=2))


def find_block(doc: BlocksDoc, block_id: str) -> dict[str, Any]:
    for b in doc.blocks:
        if b.get("id") == block_id:
            return b
    raise KeyError(block_id)


def update_block(doc: BlocksDoc, block_id: str, new_markdown: str) -> bool:
    """Update a block's markdown. Returns True if content changed.

    No version field is mutated — versions are derived in versions.py.
    Content-hash dedup makes a no-op rewrite a true no-op.
    """
    b = find_block(doc, block_id)
    if b.get("markdown") == new_markdown:
        return False
    b["markdown"] = new_markdown
    return True


def next_block_id(doc: BlocksDoc) -> str:
    """Mint a fresh block id never used in this doc.

    Returns "section-N" where N is the smallest positive integer (1-based) not
    currently used as a block id. The trailing-integer match also accounts for
    any legacy "b-N" ids so a mixed doc never collides.
    """
    used = set()
    for b in doc.blocks:
        m = _re.search(r"(\d+)$", b.get("id", ""))
        if m:
            used.add(int(m.group(1)))
    n = 1
    while n in used:
        n += 1
    return f"section-{n}"


def _canonical_spec(spec: dict[str, Any]) -> str:
    """Stable JSON serialization for content-hash dedup."""
    return json.dumps(spec, sort_keys=True, separators=(",", ":"))


def update_spec_block(doc: BlocksDoc, block_id: str, new_spec: dict[str, Any]) -> bool:
    """Update a spec-bearing block's spec (sequence/map/choice/explain/mockup/compare).

    Returns True if changed. Kind-agnostic on purpose: it swaps `spec` and
    nothing else, so a new spec-bearing kind needs no change here.

    No version field is mutated — versions are derived in versions.py.
    Canonical-JSON compare so reordered keys are a no-op.
    """
    b = find_block(doc, block_id)
    if _canonical_spec(b.get("spec") or {}) == _canonical_spec(new_spec):
        return False
    b["spec"] = new_spec
    return True


def next_step_id(spec: dict[str, Any]) -> str:
    """Mint a fresh step id never used in this spec. Returns 'sN'."""
    used: set[int] = set()
    for s in (spec.get("steps") or []):
        sid = s.get("id", "")
        if sid.startswith("s"):
            try:
                used.add(int(sid[1:]))
            except ValueError:
                pass
    n = 1
    while n in used:
        n += 1
    return f"s{n}"


def choice_option_ids(spec: dict[str, Any]) -> list[str]:
    """Return the option ids of a choice block's spec, in order."""
    return [o.get("id") for o in (spec.get("options") or []) if o.get("id")]


def validate_choice_selection(
    spec: dict[str, Any], selected: Any, *, has_text: bool = False
) -> str | None:
    """Validate a submitted selection against a choice spec.

    Returns None when valid, else a short human-readable error string.
    An empty selection is valid only when the submission carries a note
    (has_text) — that is the "none of these, here's my direction" case.
    """
    if not isinstance(selected, list) or not all(isinstance(s, str) for s in selected):
        return "selected_options must be a list of strings"
    if not selected:
        return None if has_text else "selected_options must not be empty"
    valid = set(choice_option_ids(spec))
    unknown = [s for s in selected if s not in valid]
    if unknown:
        return f"unknown option id(s): {', '.join(unknown)}"
    if not spec.get("multiSelect") and len(selected) != 1:
        return "single-select choice requires exactly one option"
    return None


def convert_block_to_markdown(doc: BlocksDoc, block_id: str, new_markdown: str) -> bool:
    """Resolve a block to a markdown block: set markdown, drop kind/spec.

    Returns True if the block changed. Used when a choice block is resolved
    into a decision paragraph after the user picks.
    """
    b = find_block(doc, block_id)
    already_md = (b.get("kind") or "markdown") == "markdown"
    if already_md and b.get("markdown") == new_markdown:
        return False
    b.pop("kind", None)
    b.pop("spec", None)
    b["markdown"] = new_markdown
    return True


def remove_block(doc: BlocksDoc, block_id: str) -> bool:
    """Remove a block by id. Returns True if a block was removed.

    No-op (returns False) when the id is absent — required for watcher
    re-apply safety, where a dismiss event may be re-emitted after the
    block is already gone. Version chains for removed ids are pruned by
    versions.derive_versions on the next read, so a later reused id starts
    fresh at v1.
    """
    before = len(doc.blocks)
    doc.blocks = [b for b in doc.blocks if b.get("id") != block_id]
    return len(doc.blocks) != before


def _term_appears(term: str, text: str) -> bool:
    """Case-sensitive whole-word match for `term` in `text`.

    Case-sensitive on purpose: popover.js decorates and looks up terms
    case-sensitively, so the drop rule must agree — otherwise a term kept
    here (because a lowercased form appears) would never get a tooltip.
    """
    if not term:
        return False
    pattern = r"(?<![A-Za-z0-9_])" + _re.escape(term) + r"(?![A-Za-z0-9_])"
    return _re.search(pattern, text) is not None


def drop_unused_terms(doc: BlocksDoc) -> bool:
    """Remove glossary entries whose `term` does not appear in any block.

    Returns True if any entries were dropped.
    """
    # Concatenate markdown from all markdown blocks; sequence-block specs
    # are skipped (terms in spec labels are out of scope for v1).
    haystack = "\n".join(b.get("markdown", "") for b in doc.blocks
                         if (b.get("kind") or "markdown") == "markdown")
    kept = [g for g in doc.glossary if _term_appears(g.get("term", ""), haystack)]
    if len(kept) == len(doc.glossary):
        return False
    doc.glossary = kept
    return True
