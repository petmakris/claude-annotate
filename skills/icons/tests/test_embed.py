"""`icons embed`: placeholders anywhere in the text, no resize, budget, unknown refs, --check (design 5.3 T2)."""
import os

from skills.icons.tests.kit import run, run_json

PAGE = """<!doctype html>
<html><head><style>.a{background:url(icon:fluent/camera)}</style></head><body>
<img src="icon:billpod-categories/dentist?size=48" alt="tooth">
<img src="icon:fluent/camera?size=64" width="20">
<script>const pic = "icon:fluent/camera"; const deck = {"img": "icon:shared-clay/key"};</script>
</body></html>
"""


def page(env, text=PAGE, name="mock.html"):
    p = env["tmp"] / name
    p.write_text(text)
    return p


def test_every_placeholder_becomes_a_data_uri(env):
    p = page(env)
    code, data, _ = run_json(["embed", str(p)])
    text = p.read_text()
    assert code == 0 and "icon:fluent" not in text and "icon:shared" not in text and "icon:billpod" not in text
    assert text.count("data:image/webp;base64,") == 5
    assert data["placeholders"] == 5 and data["pictures"] == 3 and data["left"] == 0


def test_size_becomes_width_and_height_and_the_picture_is_not_resized(env):
    p = page(env)
    run(["embed", str(p)])
    text = p.read_text()
    assert 'alt="tooth" width="48" height="48">' in text
    assert 'width="20">' in text and 'width="64"' not in text
    stored = open(os.path.join(env["lib"], "own/billpod-categories/dentist/128.webp"), "rb").read()
    import base64
    assert base64.b64encode(stored).decode() in text


def test_the_licence_texts_go_into_one_comment_after_the_doctype(env):
    p = page(env)
    run(["embed", str(p)])
    text = p.read_text()
    assert text.startswith("<!doctype html>\n<!-- icons: fluent/camera (mit), billpod-categories/dentist (generated), shared-clay/key (generated)")
    assert "MIT License" in text and "== Fluent 3D (mit) ==" in text
    run(["embed", str(p)])
    assert p.read_text().count("<!-- icons:") == 1


def test_an_unknown_ref_stops_the_run_with_exit_3_and_nothing_written(env):
    p = page(env, PAGE + '<img src="icon:fluent/nope">')
    before = p.read_text()
    code, _, err = run(["embed", str(p)])
    assert code == 3 and "fluent/nope" in err and p.read_text() == before


def test_over_budget_exits_7_and_writes_nothing(env):
    p = page(env)
    before = p.read_text()
    code, data, _ = run_json(["embed", str(p), "--budget", "1KB"])
    assert code == 7 and data["over_budget"] is True and p.read_text() == before


def test_check_exits_3_on_a_leftover_and_0_after_embed(env):
    p = page(env)
    code, data, _ = run_json(["embed", str(p), "--check"])
    assert code == 3 and data["left"] == 5
    run(["embed", str(p)])
    assert run(["embed", str(p), "--check"])[0] == 0


def test_a_picture_that_may_not_be_copied_stops_embed(env):
    import json
    cat = os.path.join(env["lib"], "catalog.json")
    entries = json.load(open(cat))
    for e in entries:
        if e["ref"] == "fluent/camera":
            e["redistribute"] = "none"
    from skills.icons.library import catalog_text
    open(cat, "w").write(catalog_text(entries))
    p = page(env)
    code, _, err = run(["embed", str(p)])
    assert code == 2 and "fluent/camera" in err


def test_embed_runs_with_no_uv_and_no_pillow(env, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    import builtins
    real = builtins.__import__

    def no_pil(name, *a, **k):
        if name.startswith("PIL") or name.startswith("numpy"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_pil)
    p = page(env)
    assert run(["embed", str(p)])[0] == 0
