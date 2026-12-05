"""Make the 20-icon fixture library in `contract/library/` (run with Pillow: `uv run --with pillow==11.3.0 python -m skills.icons.contract.make_fixture`).

The pictures are plain coloured shapes drawn here, so the public repo holds nobody's art; each is a few
hundred bytes. The records copy the shape of real ones (design 4.2) and the refs are the real refs the
design's screens use, so the page, lomem's tests and the CLI's tests all speak about the same pictures.
lomem copies this folder with a recorded sha256 (design 16.10).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "library")

K = lambda en, el=(), es=(), fr=(), it=(): {"en": list(en), "el": list(el), "es": list(es), "fr": list(fr), "it": list(it)}

# ref, name, group, keywords, colour, shape, tone
PICTURES = [
    ("fluent/camera", "camera", "light-video", K(["camera", "photo"], ["κάμερα", "φωτογραφία"], ["cámara"], ["appareil photo"], ["fotocamera"]), "#4a5568", "box", "any"),
    ("fluent/watch", "watch", "time", K(["watch", "clock"], ["ρολόι"], ["reloj"], ["montre"], ["orologio"]), "#2b6cb0", "circle", "any"),
    ("fluent/bank", "bank", "place-building", K(["bank", "money"], ["τράπεζα"], ["banco"], ["banque"], ["banca"]), "#718096", "box", "any"),
    ("fluent/laptop", "laptop", "computer", K(["laptop", "computer"], ["φορητός υπολογιστής"], ["portátil"], ["ordinateur portable"], ["portatile"]), "#a0aec0", "box", "any"),
    ("fluent/bread", "bread", "food-prepared", K(["bread", "loaf"], ["ψωμί"], ["pan"], ["pain", "baguette"], ["pane"]), "#d69e2e", "circle", "any"),
    ("fluent/speaker", "speaker high volume", "sound", K(["speaker", "loud"], ["ηχείο"], ["altavoz"], ["haut-parleur", "son"], ["altoparlante"]), "#805ad5", "box", "any"),
    ("noto/camera", "camera", "light-video", K(["camera", "photo"], ["κάμερα"], ["cámara"], ["appareil photo"], ["fotocamera"]), "#2d3748", "box", "dark"),
    ("noto/watch", "watch", "time", K(["watch", "clock"], ["ρολόι"], ["reloj"], ["montre"], ["orologio"]), "#3182ce", "circle", "any"),
    ("noto-flat/camera", "camera", "light-video", K(["camera", "photo"], ["κάμερα"], ["cámara"], ["appareil photo"], ["fotocamera"]), "#1a202c", "box", "dark"),
    ("noto-flat/watch", "watch", "time", K(["watch", "clock"], ["ρολόι"], ["reloj"], ["montre"], ["orologio"]), "#63b3ed", "circle", "any"),
    ("noto-flat/bank", "bank", "place-building", K(["bank"], ["τράπεζα"], ["banco"], ["banque"], ["banca"]), "#4a5568", "box", "any"),
    ("noto-flat/teddy-bear", "teddy bear", "game", K(["teddy bear", "toy"], ["αρκουδάκι"], ["osito"], ["ours en peluche", "sale"], ["orsacchiotto"]), "#c05621", "circle", "any"),
    ("noto-flat/gear", "gear", "tool", K(["gear", "settings", "cog"], ["γρανάζι"], ["engranaje"], ["engrenage"], ["ingranaggio"]), "#718096", "circle", "any"),
    ("shared-glossy/camera", "camera", "Shared glossy", K(["camera", "photo", "lens", "photography"], ["κάμερα", "φωτογραφία"], ["cámara"], ["appareil photo"], ["fotocamera"]), "#e53e3e", "box", "any"),
    ("shared-glossy/watch", "black watch", "Shared glossy", K(["wrist", "steps"], ["ρολόι χειρός", "ρολόγιο"], ["reloj de pulsera"], ["montre"], ["orologio da polso"]), "#1a202c", "circle", "dark"),
    ("shared-glossy/scale", "weighing scale", "Shared glossy", K(["scale", "weight", "bathroom"], ["ζυγαριά"], ["báscula"], ["balance"], ["bilancia"]), "#f7fafc", "box", "light"),
    ("shared-glossy/settings", "settings sliders", "Shared glossy", K(["settings", "sliders", "options"], ["ρυθμίσεις"], ["ajustes"], ["réglages"], ["impostazioni"]), "#38a169", "box", "any"),
    ("billpod-categories/dentist", "tooth", "health", K(["tooth", "dentist", "teeth"], ["δόντι", "οδοντίατρος"], ["diente"], ["dent"], ["dente"]), "#edf2f7", "circle", "light"),
    ("billpod-categories/wallet", "wallet", "money", K(["wallet", "purse", "money"], ["πορτοφόλι"], ["cartera"], ["portefeuille"], ["portafoglio"]), "#744210", "box", "any"),
    ("shared-clay/key", "house key", "home", K(["key", "house", "door"], ["κλειδί"], ["llave"], ["clé"], ["chiave"]), "#ecc94b", "circle", "any"),
]

SETS = [
    {"set": "fluent", "family": "Fluent 3D", "style": "3d", "licence": "mit", "redistribute": "any", "kind": "free"},
    {"set": "noto", "family": "Noto 3D", "style": "3d", "licence": "ofl", "redistribute": "any", "kind": "free"},
    {"set": "noto-flat", "family": "Noto flat", "style": "flat", "licence": "apache", "redistribute": "any", "kind": "free"},
    {"set": "shared-glossy", "family": "Gemini glossy", "style": "glossy", "licence": "generated", "redistribute": "any", "kind": "own", "owner": "lomem"},
    {"set": "billpod-categories", "family": "Gemini clay", "style": "clay", "licence": "generated", "redistribute": "any", "kind": "own", "owner": "lomem"},
    {"set": "shared-clay", "family": "Gemini clay", "style": "clay", "licence": "generated", "redistribute": "any", "kind": "own", "owner": "lomem"},
    {"set": "clay", "family": "Gemini clay", "style": "clay", "licence": "generated", "redistribute": "any", "kind": "own"},
    {"set": "glossy", "family": "Gemini glossy", "style": "glossy", "licence": "generated", "redistribute": "any", "kind": "own"},
]


def shape(size, colour, kind):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = round(size * 0.08)
    if kind == "circle":
        d.ellipse([m, m, size - m, size - m], fill=colour)
    else:
        d.rounded_rectangle([m, m * 2, size - m, size - m * 2], radius=size // 8, fill=colour)
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=80, method=6)
    return buf.getvalue()


def main():
    from skills.icons.importers import LICENCES

    for sub in ("thumbs", "free", "own"):
        shutil.rmtree(os.path.join(OUT, sub), ignore_errors=True)
    sets = {s["set"]: s for s in SETS}
    entries = []
    for ref, name, group, kws, colour, kind, tone in PICTURES:
        set_, id_ = ref.split("/")
        s = sets[set_]
        if s["kind"] == "free":
            thumb, f128 = "thumbs/%s/%s.webp" % (set_, id_), "free/%s/%s.webp" % (set_, id_)
            files = {thumb: shape(72, colour, kind), f128: shape(128, colour, kind)}
            sizes = [72, 128]
        else:
            thumb = f128 = "own/%s/%s/128.webp" % (set_, id_)
            files = {f128: shape(128, colour, kind)}
            sizes = [128]
        for rel, data in files.items():
            p = os.path.join(OUT, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
        entries.append({"ref": ref, "family": s["family"], "name": name, "group": group, "keywords": kws,
                        "file": thumb, "file128": f128, "style": s["style"], "sizes": sizes, "tone": tone,
                        "sha256": hashlib.sha256(files[f128]).hexdigest(), "licence": s["licence"],
                        "redistribute": "any",
                        "origin": {"how": "imported", "from": "lomem 2026-12-05"} if s["kind"] == "own" else
                        {"how": "imported", "from": "upstream"},
                        "retired": False, "new": False})
    meta = {"schema": 1, "version": "1.0", "sets": SETS, "styles": ["clay", "glossy"], "licences": LICENCES}
    with open(os.path.join(OUT, "library.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
    from skills.icons.library import catalog_text
    with open(os.path.join(OUT, "catalog.json"), "w", encoding="utf-8") as f:
        f.write(catalog_text(entries))
    first = open(os.path.join(OUT, "licences", "noto-ofl.txt"), encoding="utf-8").readline().strip()
    sources = {"from": "fixture", "sets": [
        {"set": "fluent", "repo": "microsoft/fluentui-emoji", "commit": "1ffb34c752ecf5d402f04cfb4b392c77f57c54bc", "licence": "mit"},
        {"set": "noto", "repo": "googlefonts/noto-emoji", "commit": "99701e07d3d1fe1bdbcdb14964547f0fd592966f", "licence": "ofl",
         "licence_check": {"file": "licences/noto-ofl.txt", "first_line": first}},
        {"set": "noto-flat", "repo": "googlefonts/noto-emoji", "commit": "41e31b110b4eb929dffb410264694a06205b7ad7", "licence": "apache"}]}
    with open(os.path.join(OUT, "sources.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(sources, ensure_ascii=False, indent=1) + "\n")
    for name, text in (("consumers.json", "[]\n"), ("aliases.json", "{}\n"),
                       ("NOTICE", "Fixture library: plain shapes drawn by contract/make_fixture.py under the real refs.\n")):
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
            f.write(text)
    print("fixture: %d pictures in %s" % (len(entries), OUT))


if __name__ == "__main__":
    main()
