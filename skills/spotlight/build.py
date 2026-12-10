#!/usr/bin/env python3
"""Build a spotlight: a JSON spec plus its screens -> one self-contained HTML file.

    python3 build.py <folder>/spotlight.json

Writes the file the spec's "out" names (relative to the spec), or <slug>.html next to the spec.
Images are embedded as data: URIs. A box is [x, y, width, height] in the image's own pixels;
a box that leaves its image, or a step without a title, stops the build.
The spec format is in SKILL.md.
"""
import base64
import json
import mimetypes
import os
import pathlib
import re
import struct
import sys

HERE = pathlib.Path(__file__).resolve().parent


class SpecError(ValueError):
    pass


def image_size(data):
    """(width, height) of PNG or JPEG bytes."""
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return struct.unpack('>II', data[16:24])
    if data[:2] == b'\xff\xd8':
        i = 2
        while i < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            m = data[i + 1]
            if m in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack('>HH', data[i + 5:i + 9])
                return w, h
            i += 2 + struct.unpack('>H', data[i + 2:i + 4])[0]
    raise SpecError('not a PNG or JPEG')


def cropped(data, crop, size, sid):
    """Cut [x, y, width, height] out of the image, so the part that matters is drawn larger.
    Boxes stay in the full image's pixels; the caller moves them by the returned offset."""
    import io
    x, y, cw, ch = check_crop(crop, size, sid)
    try:
        from PIL import Image
    except ImportError:
        raise SpecError(f'{sid}: crop needs Pillow; run the build with uv run --with pillow python build.py')
    im = Image.open(io.BytesIO(data)).crop((x, y, x + cw, y + ch))
    buf = io.BytesIO()
    im.save(buf, 'PNG', optimize=True)
    return buf.getvalue(), 'image/png', (cw, ch), (x, y)


def slug(text):
    return re.sub(r'[^A-Za-z0-9]+', '-', text).strip('-') or 'spotlight'


def check_crop(crop, size, sid):
    """A crop's [x, y, width, height], checked against the full image's size."""
    if not isinstance(crop, (list, tuple)) or len(crop) != 4 or any(not isinstance(v, (int, float)) for v in crop):
        raise SpecError(f'{sid}: crop is [x, y, width, height], got {crop}')
    x, y, cw, ch = crop
    if cw <= 0 or ch <= 0 or x < 0 or y < 0 or x + cw > size[0] or y + ch > size[1]:
        raise SpecError(f'{sid}: crop {list(crop)} leaves the {size[0]}x{size[1]} image')
    return x, y, cw, ch


ASK_KINDS = ('yesno', 'choice', 'multi')


def check_ask(a, where, seen):
    """A question: a unique id, a kind, and its options (yesno has Yes and No unless it names its own)."""
    if not isinstance(a, dict) or not a.get('id'):
        raise SpecError(f'{where}: a question needs an id')
    if a['id'] in seen:
        raise SpecError(f"{where}: two questions are called {a['id']}")
    seen.add(a['id'])
    kind = a.setdefault('kind', 'yesno')
    if kind not in ASK_KINDS:
        raise SpecError(f"{where}: question {a['id']} kind is one of {', '.join(ASK_KINDS)}, not {kind!r}")
    if kind == 'yesno':
        a.setdefault('options', ['Yes', 'No'])
    opts = a.get('options')
    if not isinstance(opts, list) or len(opts) < 2 or not all(isinstance(o, str) and o for o in opts):
        raise SpecError(f"{where}: question {a['id']} needs two or more options")


def normalize(spec, base, embed=True):
    """Check the spec and give every screen what the viewer reads, and steps with boxes in the screen's own pixels.

    With `embed` (the self-contained page) an image screen gets `src`, a data: URI of the image, cut to its crop
    (Pillow). Without it (the stage, which serves the image from its folder) it keeps `image`, its path relative to
    the spec, with `full` (the whole image's size) and `off` (where the crop starts): the page cuts it itself.
    Either way `w` and `h` are the drawn size and every box is moved into it."""
    spec = dict(spec)
    # feature-walkthrough specs name the ticket instead of a tag and a link
    spec.setdefault('tag', spec.get('ticket', ''))
    spec.setdefault('link', spec.get('ticket_url', ''))
    if not spec.get('title'):
        raise SpecError('the spec has no title')
    screens = spec.get('screens') or []
    if not screens:
        raise SpecError('the spec has no screens')
    seen = set()
    asks_seen = set()
    spec.setdefault('id', slug(spec['title']).lower())
    out = []
    for n, s in enumerate(screens, 1):
        s = dict(s)
        sid = s.get('id') or f'screen-{n}'
        if sid in seen:
            raise SpecError(f'two screens are called {sid}')
        seen.add(sid)
        s['id'] = sid
        if s.get('phase') not in (None, 'today', 'design'):
            raise SpecError(f"{sid}: phase is today or design, not {s['phase']!r}")
        is_image = bool(s.get('image'))
        off = (0, 0)
        if is_image:
            p = base / s['image']
            if not p.is_file():
                raise SpecError(f'{sid}: no image at {p}')
            data = p.read_bytes()
            try:
                w, h = image_size(data)
            except SpecError as e:
                raise SpecError(f'{sid}: {p.name} is {e}')
            crop = s.pop('crop', None)
            if crop:
                x, y, cw, ch = check_crop(crop, (w, h), sid)
            if embed:
                mime = mimetypes.guess_type(p.name)[0] or 'image/png'
                if crop:
                    data, mime, (w, h), off = cropped(data, crop, (w, h), sid)
                s.update(w=w, h=h, src=f'data:{mime};base64,' + base64.b64encode(data).decode())
                s.pop('image', None)
            else:
                s.update(full=[w, h], off=[x, y] if crop else [0, 0])
                if crop:
                    w, h, off = cw, ch, (x, y)
                s.update(w=w, h=h, image=pathlib.PurePath(s['image']).as_posix())
        elif s.get('html') or s.get('html_file'):
            if s.get('html_file'):
                s['html'] = (base / s.pop('html_file')).read_text()
        elif s.get('card'):
            pass
        else:
            raise SpecError(f'{sid}: a screen needs an image, html, or "card": true')
        steps = s.get('steps') or []
        if not steps:
            raise SpecError(f'{sid}: a screen needs at least one step')
        fixed = []
        for k, st in enumerate(steps, 1):
            st = dict(st)
            where = f'{sid} step {k}'
            if not st.get('title'):
                raise SpecError(f'{where}: no title')
            boxes = [list(b) if isinstance(b, (list, tuple)) else b
                     for b in (st.pop('boxes', None) or ([st.pop('box')] if st.get('box') else []))]
            st.pop('box', None)
            if boxes and not is_image:
                raise SpecError(f'{where}: boxes belong to an image screen; an html screen uses focus')
            if st.get('focus') and is_image:
                raise SpecError(f'{where}: focus belongs to an html screen; an image screen uses box')
            if boxes and is_image:
                for b in boxes:
                    if isinstance(b, list) and len(b) == 4:
                        b[0] -= off[0]
                        b[1] -= off[1]
            for b in boxes:
                if not isinstance(b, list) or len(b) != 4 or any(not isinstance(v, (int, float)) for v in b):
                    raise SpecError(f'{where}: a box is [x, y, width, height], got {b}')
                x, y, bw, bh = b
                if bw <= 0 or bh <= 0 or x < 0 or y < 0 or x + bw > s['w'] or y + bh > s['h']:
                    raise SpecError(f"{where}: box {b} leaves the {s['w']}x{s['h']} image")
            st['boxes'] = boxes
            notes = st.get('notes') or []
            for j, n in enumerate(notes, 1):
                nw = f'{where} note {j}'
                if not isinstance(n, dict) or not n.get('title'):
                    raise SpecError(f'{nw}: no title')
                nb = [n['box']] + list(n.get('also') or []) if n.get('box') else []
                if nb and not is_image:
                    raise SpecError(f'{nw}: box belongs to an image screen; an html screen uses focus')
                if n.get('focus') and is_image:
                    raise SpecError(f'{nw}: focus belongs to an html screen; an image screen uses box')
                if not nb and not n.get('focus'):
                    raise SpecError(f'{nw}: a note needs a box (image screen) or a focus (html screen)')
                fixed_boxes = []
                for b in nb:
                    if not isinstance(b, (list, tuple)) or len(b) != 4 or any(not isinstance(v, (int, float)) for v in b):
                        raise SpecError(f'{nw}: a box is [x, y, width, height], got {b}')
                    b = [b[0] - off[0], b[1] - off[1], b[2], b[3]]
                    x, y, bw, bh = b
                    if bw <= 0 or bh <= 0 or x < 0 or y < 0 or x + bw > s['w'] or y + bh > s['h']:
                        raise SpecError(f"{nw}: box {b} leaves the {s['w']}x{s['h']} image")
                    fixed_boxes.append(b)
                if fixed_boxes:
                    n['box'], n['also'] = fixed_boxes[0], fixed_boxes[1:]
                if n.get('ask'):
                    check_ask(n['ask'], nw, asks_seen)
            for a in st.get('asks') or []:
                check_ask(a, where, asks_seen)
            fixed.append(st)
        s['steps'] = fixed
        out.append(s)
    spec['screens'] = out
    return spec


# The backdrop looks the bundled backdrop.min.css carries as bd-<look>: the same list as the plugin's `backdrop` setting,
# which the settings bridge hands over as CLAUDE_ANNOTATE_BACKDROP. Anything else gives mist, the library's default.
LOOKS = ('mist', 'haze', 'frost', 'snow', 'slate', 'storm', 'dusk', 'graphite', 'slate-night', 'abyss')
LIGHT_LOOKS = ('mist', 'haze', 'frost', 'snow')


def backdrop_look(environ=None):
    look = (os.environ if environ is None else environ).get('CLAUDE_ANNOTATE_BACKDROP', '').strip()
    return look if look in LOOKS else 'mist'


def render(spec, extra_css=''):
    data = json.dumps(spec, ensure_ascii=False).replace('</', '<\\/')
    title = ' · '.join(x for x in (spec.get('tag'), spec['title']) if x)
    html = (HERE / 'template.html').read_text()
    esc = title.replace('&', '&amp;').replace('<', '&lt;')
    css = f'<style>\n{extra_css}\n</style>' if extra_css else ''
    backdrop = (HERE.parent / '_shared' / 'static' / 'backdrop.min.css').read_text()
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
    raw = json.loads(spec_path.read_text())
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
    print(f'{out}  {screens} screens, {steps} parts, {out.stat().st_size // 1024} KB')


if __name__ == '__main__':
    main(sys.argv)
