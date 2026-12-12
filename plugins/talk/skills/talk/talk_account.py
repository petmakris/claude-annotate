"""Which speech key Talk uses, and who pays: what the page's Speech service card and the setup check say.

The service is handed its own row of env's key list as one setting, `TALK_SPEECH_ACCOUNT`, a JSON object:
`{"provider", "resource", "billed_to", "region", "tier", "key", "shared_with": [the other tools reading the same key]}`.
`key` is the vault entry's id, never the key. Nothing here reads, returns or prints the key itself: the page is given
`view()` and the setup check prints `lines()`. A setting that is missing or not that object is not an error: the card says
what the other settings tell (the engine, the region) and that the account is not described.
"""

from __future__ import annotations

import concurrent.futures
import json
import os

FIELDS = ("provider", "resource", "billed_to", "region", "tier", "key")
LIMIT = 80  # a field longer than this is cut: the card is a line of words, not a place for a document
CONCURRENT = 5  # recognitions started at once by the setup check
NEEDED = 2  # a meeting's words and its speaker labels run two at once
NOT_DESCRIBED = "the service was started without TALK_SPEECH_ACCOUNT"


def _text(value) -> str:
    return " ".join(str(value).split())[:LIMIT] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def parse(raw: str | None) -> dict | None:
    """The setting as a row, or None when it is absent, not JSON or not an object."""
    if not (raw or "").strip():
        return None
    try:
        row = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(row, dict):
        return None
    shared = row.get("shared_with")
    names = [n for n in (_text(x) for x in shared) if n] if isinstance(shared, list) else []
    return {**{f: _text(row.get(f)) for f in FIELDS}, "shared_with": names}


def _engine_provider(env) -> str:
    return "Local speech" if (env.get("TALK_SPEECH") or "").strip().lower() == "local" else "Azure Speech"


def view(environ=None) -> dict:
    """What the page gets, and all of it: `described` says whether the setting was there. With no setting the provider
    and the region come from TALK_SPEECH and the region settings, and the rest is empty."""
    env = os.environ if environ is None else environ
    row = parse(env.get("TALK_SPEECH_ACCOUNT"))
    if row:
        return {"described": True, **row}
    region = (env.get("AZURE_SPEECH_REGION") or env.get("TALK_AZURE_REGION") or "").strip()
    local = _engine_provider(env) == "Local speech"
    return {"described": False, "provider": _engine_provider(env), "resource": "", "billed_to": "", "tier": "", "key": "",
            "region": "" if local else _text(region), "shared_with": []}


def lines(row: dict) -> list[str]:
    """The setup check's lines about the account, from `view()`'s answer."""
    if not row["described"]:
        where = f", {row['region']}" if row["region"] else ""
        return [f"[warn] speech account not described: {NOT_DESCRIBED} ({row['provider']}{where})"]
    what = ", ".join(x for x in (f"resource {row['resource']}" if row["resource"] else "", row["region"], row["tier"]) if x)
    out = [f"[ok] {row['provider']}: {what or 'no resource named'}"]
    out.append("[ok] billed to " + (row["billed_to"] or "no one named") + (f"; key from vault {row['key']}" if row["key"] else ""))
    if row["shared_with"]:
        out.append(f"[warn] the key {row['key'] or '(unnamed)'} is also used by {', '.join(row['shared_with'])}")
    else:
        out.append("[ok] the key is Talk's own: no other tool on the Keys list uses it")
    return out


def too_many(err: Exception) -> bool:
    return "4429" in str(err) or "concurrent transcriptions" in str(err)


def probe(transcribe, audio: bytes, count: int = CONCURRENT) -> tuple[int, str]:
    """Start `count` recognitions of one clip at once; return how many the service accepted (finished without an error)
    and the first reason of one that was not. `transcribe(audio, language)` is the engine's."""
    def one(_):
        try:
            transcribe(audio, "en")
            return None
        except Exception as err:  # noqa: BLE001 - any refusal is the answer; the engine raises its own kinds
            return err

    with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
        failed = [e for e in pool.map(one, range(count)) if e is not None]
    why = ""
    if failed:
        why = "Azure answered 4429 (too many concurrent transcriptions)" if too_many(failed[0]) else (str(failed[0]).splitlines() or [type(failed[0]).__name__])[0][:120]
    return count - len(failed), why


def concurrency_line(accepted: int, count: int, why: str) -> str:
    if accepted < NEEDED:
        return (f"[warn] only {accepted} of {count} transcriptions at once accepted ({why or 'no reason given'}); "
                f"meeting and speaker labels need {NEEDED}")
    got = f"{count}" if accepted == count else f"{accepted} of {count}"
    return f"[ok] {got} transcriptions at once accepted (meeting and speaker labels need {NEEDED})"
