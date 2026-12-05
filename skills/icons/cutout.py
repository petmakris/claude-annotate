"""Cut a drawing out of its mint background, with numpy and Pillow only (no scipy).

Gemini cannot draw transparency, so a style asks for a plain pale mint background and this removes it
(design 9.3):

1. A pixel is tinted when green minus red is over 14 and green is over 120. A tint test, not a distance
   to mint: a white or pale object picks up mint in its shading and a distance test ate the white tower.
2. Only tinted regions that touch the image's edge are background. Mint inside the object stays.
   The regions are found by joining runs of tinted pixels row by row (4-connected, as scipy's
   default `label` structure), so no scipy is needed.
3. The 2 px ring round the background (4-connected dilation, twice) gets a soft alpha from its tint:
   `clip((30 - tint) / 16, 0, 1) * 255`.
4. The picture is trimmed to alpha over 16, centred in a square with a 4% margin, and resized.
5. `clear` is the share of background pixels. Under 0.30 the model drew a tile or a scene.

`build_128` is the built-picture rule of ADR-095, used by `get --built` and Keep: trim to alpha over 16,
centre in a square with a 4% margin, 128 px, WebP q90. A file that is already a 128 px WebP is copied by
the caller, never re-encoded.
"""
from __future__ import annotations

TINT_MIN = 14
GREEN_MIN = 120
RING = 2
ALPHA_TRIM = 16
FILL = 0.92
TILE_UNDER = 0.30
SIZE = 512


def background(tinted):
    """The tinted pixels joined (4-connected) to the image's edge, as a bool array."""
    import numpy as np

    h, w = tinted.shape
    # Runs of True per row: (row, start, end) with end exclusive.
    padded = np.zeros((h, w + 2), dtype=np.int8)
    padded[:, 1:-1] = tinted
    diff = np.diff(padded, axis=1)
    rows_s, starts = np.nonzero(diff == 1)
    _, ends = np.nonzero(diff == -1)
    n = len(starts)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # Runs come out sorted by row then column. Two runs in neighbouring rows join when their columns
    # overlap (4-connected); a two-pointer walk over each pair of rows finds every overlap.
    bounds = np.searchsorted(rows_s, np.arange(h + 1))
    for r in range(1, h):
        i, i_end = int(bounds[r]), int(bounds[r + 1])
        j, j_end = int(bounds[r - 1]), int(bounds[r])
        while i < i_end and j < j_end:
            if int(starts[i]) < int(ends[j]) and int(starts[j]) < int(ends[i]):
                a, b = find(i), find(j)
                if a != b:
                    parent[a] = b
            if int(ends[i]) < int(ends[j]):
                i += 1
            else:
                j += 1
    edge_roots = set()
    for i in range(n):
        r = int(rows_s[i])
        if r == 0 or r == h - 1 or int(starts[i]) == 0 or int(ends[i]) == w:
            edge_roots.add(find(i))
    bg = np.zeros((h, w), dtype=bool)
    for i in range(n):
        if find(i) in edge_roots:
            bg[int(rows_s[i]), int(starts[i]):int(ends[i])] = True
    return bg


def dilate(mask, times):
    """4-connected binary dilation, `times` steps (scipy's `binary_dilation` with its default structure)."""
    import numpy as np

    out = mask.copy()
    for _ in range(times):
        grown = out.copy()
        grown[1:, :] |= out[:-1, :]
        grown[:-1, :] |= out[1:, :]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        out = grown
    return out


def alpha_of(rgb):
    """(alpha as a float array, clear share) for an RGB array of ints."""
    import numpy as np

    a = rgb.astype(int)
    tint = a[..., 1] - a[..., 0]
    tinted = (tint > TINT_MIN) & (a[..., 1] > GREEN_MIN)
    bg = background(tinted)
    near = dilate(bg, RING) & ~bg
    alpha = np.where(bg, 0.0, 255.0)
    alpha[near] = np.minimum(alpha[near], np.clip((30 - tint[near]) / 16, 0, 1) * 255)
    return alpha, float(bg.mean())


def square(img, size):
    """Trim an RGBA picture to alpha over 16, centre it in a square with a 4% margin, `size` px."""
    from PIL import Image

    box = img.getchannel("A").point(lambda v: 255 if v > ALPHA_TRIM else 0).getbbox()
    if box:
        img = img.crop(box)
    side = max(1, int(max(img.size) / FILL))
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    return sq.resize((size, size), Image.LANCZOS)


def cutout(raw, size=SIZE):
    """(the cut-out RGBA picture at `size` px, clear share) for a PIL picture on mint."""
    import numpy as np
    from PIL import Image

    rgb = np.asarray(raw.convert("RGB"))
    alpha, clear = alpha_of(rgb)
    img = Image.fromarray(np.dstack([rgb.astype(int), alpha]).astype(np.uint8))
    return square(img, size), clear


def flag_of(clear):
    """`tile` when the model drew a tile or a scene behind the object, else None."""
    return "tile" if clear < TILE_UNDER else None


def tone_of(img):
    """`dark`, `light` or `any` from the mean brightness of the opaque pixels (design 4.2)."""
    import numpy as np

    a = np.asarray(img.convert("RGBA")).astype(float)
    solid = a[..., 3] > 128
    if not solid.any():
        return "any"
    lum = (0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2])[solid].mean() / 255
    if lum < 0.2:
        return "dark"
    if lum > 0.8:
        return "light"
    return "any"


def build_128(img):
    """The built-picture rule: trimmed, centred with a 4% margin, 128 px, RGBA (save as WebP q90)."""
    return square(img.convert("RGBA"), 128)
