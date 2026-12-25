"""The drawing kit of the survivor cards: exact type, one colour system, plain shapes.

Type is Archivo (OFL), one family from condensed to wide, shaped with HarfBuzz so kerning and table figures are right.
Drawing is Skia. Nothing here imitates paper, paint or wear: the figure is the only rich thing on a card.
"""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

import numpy as np
import skia
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

INK, WHITE = "#121212", "#FFFFFF"
RED, AMBER = "#B5121B", "#F2A51E"                        # the badge's own red and orange
FONT = Path(__file__).with_name("Archivo.ttf")

CUTS = {  # name: (weight, width). Four cuts, each with one job
    "head": (800, 62),        # names and the one big figure
    "figure": (700, 75),      # figures and names in lists
    "text": (500, 88),        # sentences
    "label": (500, 80),       # what a figure is
}


def colour(c, a=1.0):
    c = c.lstrip("#")
    return skia.Color4f(int(c[:2], 16) / 255, int(c[2:4], 16) / 255, int(c[4:6], 16) / 255, a)


def paint(c, a=1.0, line=0, **k):
    p = skia.Paint(AntiAlias=True, **k)
    p.setColor4f(colour(c, a))
    if line:
        p.setStyle(skia.Paint.kStroke_Style)
        p.setStrokeWidth(line)
    return p


@lru_cache(None)
def cut(name):
    weight, width = CUTS[name]
    f = instancer.instantiateVariableFont(TTFont(FONT), {"wght": weight, "wdth": width})
    out = BytesIO()
    f.save(out)
    data = out.getvalue()
    os2, head = f["OS/2"], f["head"]
    return (skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(data)), hb.Font(hb.Face(data)),
            head.unitsPerEm, os2.sCapHeight / head.unitsPerEm)


class Line:
    """One line of type. Its y is the top of the capitals, so things can be set against each other exactly."""

    def __init__(self, text, name, size, track=0.0, table=False):
        self.face, font, upem, cap = cut(name)
        buf = hb.Buffer()
        buf.add_str(str(text))
        buf.guess_segment_properties()
        hb.shape(font, buf, {"kern": True, "liga": True, "tnum": table, "lnum": True})
        k, x, self.glyphs, self.xs = size / upem, 0.0, [], []
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
            self.glyphs.append(info.codepoint)
            self.xs.append(x + pos.x_offset * k)
            x += pos.x_advance * k + track * size
        self.width, self.cap, self.size = x - track * size, cap * size, size


class Card:
    def __init__(self, w, h, ground):
        self.w, self.h = w, h
        self.surface = skia.Surface(w, h)
        self.c = self.surface.getCanvas()
        self.c.clear(colour(ground) if ground else skia.ColorTRANSPARENT)

    def type(self, x, y, text, name="text", size=30, fill=INK, a=1.0, align="l", fit=None, table=False, track=0.0):
        """Returns the line, so the next thing can be placed from its width and cap height. fit: the widest it may be."""
        line = Line(text, name, size, track, table)
        if fit and line.width > fit:
            line = Line(text, name, size * fit / line.width, track, table)
        x -= {"l": 0, "m": line.width / 2, "r": line.width}[align]
        font = skia.Font(line.face, line.size)
        font.setSubpixel(True)
        font.setHinting(skia.FontHinting.kNone)
        font.setEdging(skia.Font.Edging.kAntiAlias)
        run = skia.TextBlobBuilder()
        run.allocRunPosH(font, line.glyphs, line.xs, 0)
        self.c.drawTextBlob(run.make(), x, y + line.cap, paint(fill, a))
        line.x, line.right, line.bottom = x, x + line.width, y + line.cap
        return line

    def words(self, x, y, text, width, name="text", size=30, fill=INK, a=1.0, lead=1.36):
        """A paragraph, ragged right. Returns the y under its last line."""
        row = ""
        for word in text.split() + [None]:
            longer = f"{row} {word}".strip() if word else None
            if word is None or Line(longer, name, size).width > width:
                bottom = self.type(x, y, row, name, size, fill, a).bottom
                y, row = y + size * lead, word
            else:
                row = longer
        return bottom

    def box(self, x, y, w, h, fill, a=1.0, r=0):
        self.c.drawRoundRect(skia.Rect.MakeXYWH(x, y, w, h), r, r, paint(fill, a))

    def rule(self, x, y, w, fill=INK, a=1.0, thick=2):
        self.box(x, y, w, thick, fill, a)

    def bar(self, x, y, w, h, share, fill, back=INK, back_a=.14):
        self.box(x, y, w, h, back, back_a)
        self.box(x, y, w * min(1, share), h, fill)

    def picture(self, im, x, y, w=None, h=None, a=1.0, grey=False, contrast=1.0, crisp=.35):
        """im: a Pillow picture with its own cut-out. Give w or h; the other follows."""
        im = im.convert("RGBA")
        k = w / im.width if w else h / im.height
        px = np.asarray(im)
        pic = skia.Image.fromarray(px, colorType=skia.kRGBA_8888_ColorType)
        p = skia.Paint(AntiAlias=True)
        p.setAlphaf(a)
        filters = None
        if crisp:                                             # the game's textures are small: a little edge helps
            s = crisp / 4
            filters = skia.ImageFilters.MatrixConvolution((3, 3), [0, -s, 0, -s, 1 + 4 * s, -s, 0, -s, 0], 1, 0, (1, 1),
                                                          skia.TileMode.kClamp, False)
        r, g, b = (.30, .59, .11) if grey else (0, 0, 0)
        c, o = contrast, (1 - contrast) / 2
        m = [c * r, c * g, c * b, 0, o] * 3 + [0, 0, 0, 1, 0] if grey else \
            [c, 0, 0, 0, o, 0, c, 0, 0, o, 0, 0, c, 0, o, 0, 0, 0, 1, 0]
        p.setColorFilter(skia.ColorFilters.Matrix(m))
        if filters:
            p.setImageFilter(filters)
        self.c.save()
        self.c.translate(x, y)
        self.c.scale(k, k)
        self.c.drawImage(pic, 0, 0, skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear), p)
        self.c.restore()
        return im.width * k, im.height * k

    def ground(self, x, y, w, a=.35, h=None):
        """The shadow where a figure stands."""
        h = h or w * .13
        p = paint("#000000", a, MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, h * .30))
        self.c.drawOval(skia.Rect.MakeXYWH(x - w / 2, y - h / 2, w, h), p)
        p = paint("#000000", a * 1.2, MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, h * .10))
        self.c.drawOval(skia.Rect.MakeXYWH(x - w * .30, y - h * .22, w * .60, h * .40), p)

    def fade(self, x, y, w, h, c, a0, a1, down=True):
        ends = [skia.Point(x, y), skia.Point(x, y + h) if down else skia.Point(x + w, y)]
        p = skia.Paint(Shader=skia.GradientShader.MakeLinear(ends, [colour(c, a0).toColor(), colour(c, a1).toColor()]))
        self.c.drawRect(skia.Rect.MakeXYWH(x, y, w, h), p)

    def guilloche(self, cx, cy, r, waves, c, a, lines=22, turns=.5, depth=.34, thick=1.1, squash=1.0):
        """The engraved rosette of banknotes and identity papers: one wave drawn many times, each a little turned."""
        t = np.linspace(0, 2 * np.pi, 1400)
        p = paint(c, a, thick)
        for i in range(lines):
            s = i / lines
            rr = r * (1 - depth + depth * np.sin(waves * t + 2 * np.pi * s * turns) * np.cos(np.pi * s)) * (1 - .30 * s)
            pts = np.stack([cx + rr * np.cos(t), cy + rr * np.sin(t) * squash], 1)
            path = skia.Path()
            path.addPoly([skia.Point(*map(float, q)) for q in pts], True)
            self.c.drawPath(path, p)

    def image(self):
        from PIL import Image
        a = self.surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType) \
            if hasattr(skia, "kUnpremul_AlphaType") else self.surface.toarray(colorType=skia.kRGBA_8888_ColorType)
        return Image.fromarray(np.asarray(a), "RGBA")
