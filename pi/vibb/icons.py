"""The box's icon set (AM-133).

One family, one stroke weight, smooth edges. The screen's pictures used to
be polygons drawn pixel by pixel wherever they were needed — thin, jagged,
and each popup had its own. DejaVu has no media glyphs, so they stay
drawings; but every one is now drawn ONCE, four times too big, and scaled
down (that is the anti-aliasing), then kept as a mask.

    icons.mask("vol", 20) -> an "L" image, 20x20; paint it in any colour

All icons live on the same 24-unit grid around the centre, so two icons
at the same size sit level and weigh the same.
"""
from functools import lru_cache

from PIL import Image, ImageDraw

SS = 4          # drawn this many times too big
KINDS = ("vol", "sound", "mute", "seek", "rewind", "shuf", "wait", "wifi",
         "nowifi", "ok", "oops", "minus", "plus",
         # AM-138: the status bar and the corner markers
         "bt", "nobt", "play", "pause", "next", "prev",
         # AM-144: the shut down / restart question
         "power")


@lru_cache(maxsize=128)
def mask(kind, size):
    if kind not in KINDS:
        raise ValueError(f"no icon {kind!r}")
    if kind == "rewind":
        return mask("seek", size).transpose(Image.FLIP_LEFT_RIGHT)
    if kind == "prev":
        return mask("next", size).transpose(Image.FLIP_LEFT_RIGHT)
    s = size * SS
    m = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(m)
    c, u = s / 2.0, s / 24.0

    def line(pts, w=2.2):
        d.line([(c + x * u, c + y * u) for x, y in pts], fill=255,
               width=max(1, int(w * u)), joint="curve")

    def poly(pts):
        d.polygon([(c + x * u, c + y * u) for x, y in pts], fill=255)

    def arc(r, a0, a1, ox=0.0, oy=0.0, w=2.2):
        d.arc([c + (ox - r) * u, c + (oy - r) * u,
               c + (ox + r) * u, c + (oy + r) * u], a0, a1, fill=255,
              width=max(1, int(w * u)))

    def dot(x, y, r):
        d.ellipse([c + (x - r) * u, c + (y - r) * u,
                   c + (x + r) * u, c + (y + r) * u], fill=255)

    if kind in ("vol", "sound", "mute"):
        poly([(-10, -3.5), (-5.5, -3.5), (0, -8.5), (0, 8.5), (-5.5, 3.5),
              (-10, 3.5)])
        if kind == "mute":
            line([(4, -4), (10, 4)])
            line([(4, 4), (10, -4)])
        else:
            arc(5, -50, 50, 1)
            arc(9.5, -50, 50, 1)
    elif kind == "seek":
        poly([(-9, -7), (-9, 7), (0, 0)])
        poly([(1, -7), (1, 7), (10, 0)])
    elif kind == "shuf":
        line([(-10, -5), (-4, -5), (3, 5), (7, 5)])
        line([(-10, 5), (-4, 5), (3, -5), (7, -5)])
        poly([(6, -8.5), (11, -5), (6, -1.5)])
        poly([(6, 1.5), (11, 5), (6, 8.5)])
    elif kind == "wait":
        line([(-7, -9.5), (7, -9.5)], 2.4)
        line([(-7, 9.5), (7, 9.5)], 2.4)
        line([(-6, -9), (0, 0), (6, -9)], 1.8)
        poly([(-6, 9), (0, 1), (6, 9)])
    elif kind in ("wifi", "nowifi"):
        for r in (5.0, 9.5, 14.0):
            arc(r, 225, 315, 0, 7)
        dot(0, 7, 2)
        if kind == "nowifi":
            line([(-9, 10), (9, -10)], 2.4)
    elif kind == "ok":
        line([(-8, 0.5), (-2.5, 6), (8.5, -6)], 3)
    elif kind == "oops":
        line([(0, -10), (10.5, 8.5), (-10.5, 8.5), (0, -10)], 2)
        line([(0, -3.5), (0, 3)], 2.4)
        dot(0, 6, 1.3)
    elif kind in ("bt", "nobt"):
        line([(-5.5, -5), (5.5, 5), (0, 10.5), (0, -10.5), (5.5, -5),
              (-5.5, 5)])
        if kind == "nobt":
            line([(-9, 10), (9, -10)], 2.4)
    elif kind == "play":
        poly([(-7, -9), (-7, 9), (9, 0)])
    elif kind == "pause":
        for x in (-8, 2.5):
            d.rounded_rectangle([c + x * u, c - 9 * u, c + (x + 5.5) * u,
                                 c + 9 * u], radius=u, fill=255)
    elif kind == "next":
        poly([(-8, -8), (-8, 8), (4, 0)])
        d.rounded_rectangle([c + 5 * u, c - 8 * u, c + 8 * u, c + 8 * u],
                            radius=u, fill=255)
    elif kind == "power":
        arc(9, -55, 235, 0, 1)          # a ring, open at the top
        line([(0, -10.5), (0, -1)], 2.4)
    elif kind == "minus":
        line([(-7, 0), (7, 0)], 3)
    elif kind == "plus":
        line([(-7, 0), (7, 0)], 3)
        line([(0, -7), (0, 7)], 3)
    return m.resize((size, size), Image.LANCZOS)


def put(draw, kind, cx, cy, size, colour):
    """Paint icon `kind`, `size` px square, centred on (cx, cy)."""
    draw.bitmap((int(cx - size / 2), int(cy - size / 2)), mask(kind, size),
                fill=colour)
