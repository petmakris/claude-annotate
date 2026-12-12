"""Each language's table names a key once: a second entry silently replaces the first, so one screen's words show on another."""
import re
from pathlib import Path

I18N = Path(__file__).resolve().parent.parent / "static" / "call-i18n.js"


def test_no_language_names_a_key_twice():
    text = I18N.read_text(encoding="utf-8")
    body = text[text.index("const I18N = {"):text.index("\n};", text.index("const I18N = {"))]
    blocks = re.split(r"\n  ([a-z]{2}): \{", body)[1:]
    assert len(blocks) >= 4, "the language tables were not found"
    twice = {}
    for lang, block in zip(blocks[::2], blocks[1::2]):
        keys = re.findall(r'"([A-Za-z0-9_.]+)":', block)
        seen = set()
        twice[lang] = sorted({k for k in keys if k in seen or seen.add(k)})
    assert twice == {lang: [] for lang in twice}
