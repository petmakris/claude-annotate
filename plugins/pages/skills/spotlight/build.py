#!/usr/bin/env -S uv run -q --script
# /// script
# dependencies = ["webcompanion>=1.5.3"]
# ///
"""Build a spotlight: a JSON spec plus its screens -> one self-contained HTML file.

    python3 build.py <folder>/spotlight.json

Writes the file the spec's "out" names (relative to the spec), or <slug>.html next to the spec.
Images are embedded as data: URIs. A box is [x, y, width, height] in the image's own pixels;
a box that leaves its image, or a step without a title, stops the build.
The spec format is in SKILL.md.
"""
import json
import os
import pathlib
import sys

from webcompanion.shared import read_static
from webcompanion.spotlight import (ASK_KINDS, SpecError, check_ask, check_crop, cropped, image_size,  # noqa: F401
                                    normalize, slug)

HERE = pathlib.Path(__file__).resolve().parent


# The backdrop looks the bundled backdrop.min.css carries as bd-<look>: the same list as the plugin's `backdrop` setting,
# which the settings bridge hands over as CLAUDE_ANNOTATE_BACKDROP. Anything else gives mist, the library's default.
LOOKS = ('mist', 'haze', 'frost', 'snow', 'slate', 'storm', 'dusk', 'graphite', 'slate-night', 'abyss')
LIGHT_LOOKS = ('mist', 'haze', 'frost', 'snow')


def backdrop_look(environ=None):
    look = (os.environ if environ is None else environ).get('CLAUDE_ANNOTATE_BACKDROP', '').strip()
    return look if look in LOOKS else 'mist'


def render(spec, extra_css=''):
    # No "<" survives: "</script" would close the page's script, and "<!--<script" keeps it from ever closing.
    data = json.dumps(spec, ensure_ascii=False).replace('<', '\\u003c')
    title = ' · '.join(x for x in (spec.get('tag'), spec['title']) if x)
    html = (HERE / 'template.html').read_text()
    esc = title.replace('&', '&amp;').replace('<', '&lt;')
    css = f'<style>\n{extra_css}\n</style>' if extra_css else ''
    backdrop = read_static('backdrop.min.css')
    return (html.replace('__TITLE__', esc).replace('__EXTRA_CSS__', css).replace('__BACKDROP_CSS__', backdrop)
            .replace('__BACKDROP__', backdrop_look())
            .replace('__SPEC__', data))


def theme_css(raw):
    """The named slides theme's spotlight.css, only when the spec names one in "theme". A spotlight that names
    none keeps this viewer's own look: it often stands alone (a walkthrough, a help page), and the slides config's
    theme is a presentation's look, not a default for every page."""
    name = raw.get('theme')
    if not name:
        return ''
    sys.path.insert(0, str(HERE.parent / 'slides' / 'framework'))
    import slides_config
    f = slides_config.config_dir() / 'themes' / str(name) / 'spotlight.css'
    return f.read_text() if f.is_file() else ''


def build(spec_path):
    spec_path = pathlib.Path(spec_path).resolve()
    base = spec_path.parent
    raw = json.loads(spec_path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise SpecError('the spec must be a JSON object')
    spec = normalize(raw, base)
    extra = theme_css(raw) + ((base / raw['css']).read_text() if raw.get('css') else '')
    name = raw.get('out') or f"{slug(raw.get('ticket') or raw['title'])}.html"
    out = (base / name).resolve()
    out.write_text(render(spec, extra))
    steps = sum(len(s['steps']) for s in spec['screens'])
    return out, len(spec['screens']), steps


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    try:
        out, screens, steps = build(argv[1])
    except SpecError as e:
        sys.exit(f'spotlight: {e}')
    except (OSError, ValueError) as e:  # no such file, or not JSON
        sys.exit(f'spotlight: {argv[1]}: {e}')
    print(f'{out}  {screens} screens, {steps} parts, {out.stat().st_size // 1024} KB')


if __name__ == '__main__':
    main(sys.argv)
