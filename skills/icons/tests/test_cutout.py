"""The numpy-only cutout (design 9.3): shading kept, tiles flagged, the ring's alpha pinned exactly."""
import io

import pytest

np = pytest.importorskip("numpy")
PIL = pytest.importorskip("PIL.Image")

from skills.icons import cutout  # noqa: E402
from skills.icons.tests.kit import mint_picture  # noqa: E402

MINT = (0xBF, 0xE3, 0xD6)


def load(data):
    return PIL.open(io.BytesIO(data)).convert("RGB")


def test_a_white_object_on_mint_keeps_its_mint_tinted_shading():
    raw = load(mint_picture(256))
    alpha, clear = cutout.alpha_of(np.asarray(raw))
    assert alpha[128, 128] == 255          # the mint-tinted spot inside the object stays
    assert alpha[0, 0] == 0 and alpha[128, 10] == 0
    assert 0.58 < clear < 0.85
    img, clear2 = cutout.cutout(raw)
    assert img.size == (512, 512) and clear2 == clear
    assert cutout.flag_of(clear) is None


def test_a_full_tile_is_flagged():
    raw = load(mint_picture(256, tile=True))
    _, clear = cutout.alpha_of(np.asarray(raw))
    assert clear < 0.30 and cutout.flag_of(clear) == "tile"


def test_the_two_pixel_ring_gets_a_soft_alpha_from_its_tint():
    a = np.zeros((7, 9, 3), dtype=int)
    a[...] = MINT                         # tint 36: background
    a[2:5, 3:6] = (200, 214, 200)         # tint 14: not tinted, so not background
    a[3, 4] = (200, 206, 200)             # tint 6, inside the object
    alpha, clear = cutout.alpha_of(a)
    # The ring: object pixels within two 4-connected steps of the background, alpha = clip((30 - tint) / 16) * 255.
    assert alpha.tolist() == [
        [0.0] * 9,
        [0.0] * 9,
        [0.0, 0.0, 0.0, 255.0, 255.0, 255.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 255.0, 255.0, 255.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 255.0, 255.0, 255.0, 0.0, 0.0, 0.0],
        [0.0] * 9,
        [0.0] * 9,
    ]
    assert round(clear, 4) == round(54 / 63, 4)
    b = np.zeros((5, 5, 3), dtype=int)
    b[...] = MINT
    b[1:4, 1:4] = (200, 222, 200)         # tint 22 and green over 120: tinted, and joined to the edge
    alpha_b, _ = cutout.alpha_of(b)
    assert alpha_b.max() == 0             # a tinted region joined to the edge goes whole


def test_mint_inside_the_object_is_not_background():
    a = np.zeros((9, 9, 3), dtype=int)
    a[...] = MINT
    a[1:8, 1:8] = (40, 40, 40)
    a[4, 4] = MINT                        # a mint hole enclosed by the object
    alpha, _ = cutout.alpha_of(a)
    assert alpha[4, 4] == 255.0           # not joined to the edge, so it stays opaque
    assert alpha[3, 4] == 255.0


def test_ring_values_between_the_extremes_are_exact():
    a = np.zeros((5, 7, 3), dtype=int)
    a[...] = MINT
    a[1:4, 2:5] = (100, 110, 100)          # tint 10: object
    a[2, 1] = (100, 112, 100)              # tint 12 next to the background: ring, alpha (30-12)/16 > 1 -> 255
    a[0, 3] = (100, 124, 100)              # tint 24, green 124: background (tinted, on the edge)
    a[1, 3] = (100, 122, 100)              # tint 22 but green 122 > 120: tinted, joined to the edge: background
    a[2, 3] = (100, 108, 100)              # tint 8 inside
    a[3, 1] = (50, 70, 50)                 # tint 20, green 70: not tinted (green too low); ring: (30-20)/16*255
    alpha, _ = cutout.alpha_of(a)
    assert alpha[3, 1] == pytest.approx((30 - 20) / 16 * 255)
    assert alpha[3, 1] == 159.375
    assert alpha[1, 3] == 0.0
    assert alpha[2, 3] == 255.0


def test_tone_reads_the_mean_brightness():
    dark = PIL.new("RGBA", (8, 8), (10, 10, 10, 255))
    light = PIL.new("RGBA", (8, 8), (250, 250, 250, 255))
    mid = PIL.new("RGBA", (8, 8), (120, 120, 120, 255))
    assert [cutout.tone_of(x) for x in (dark, light, mid)] == ["dark", "light", "any"]


def test_build_128_trims_and_centres_with_a_four_percent_margin():
    img = PIL.new("RGBA", (300, 200), (0, 0, 0, 0))
    img.paste((255, 0, 0, 255), (50, 50, 150, 100))
    out = cutout.build_128(img)
    assert out.size == (128, 128)
    box = out.getchannel("A").point(lambda v: 255 if v > 16 else 0).getbbox()
    assert box[0] in (4, 5) and box[2] in (123, 124)
