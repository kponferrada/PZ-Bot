"""draft_cards.py: drafts of the survivor cards, for a decision, not for the running bot. Every name and figure is a
sample. The people come from pictures made by `look_render.py` (never committed: they show the game's and mods' art).

    python draft_cards.py <folder with the renders> <folder for the cards> [card ...]
"""

from __future__ import annotations

import math
import random
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

BOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BOT))
from ranks import RANKS  # noqa: E402

FONTS = {"t": "Anton-Regular.ttf", "o": "Oswald.ttf", "m": "IBMPlexMono-Bold.ttf", "n": "NotoSans-Bold.ttf"}
CREAM, DIM, INK = (240, 232, 216), (168, 164, 156), (14, 13, 12)
FUEL, SPARK, CINDER, FLAME, BLAZE, INFERNO = (RANKS[i].rgb for i in range(1, 7))
AMBER = (240, 176, 84)


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a[:3], b[:3]))


@lru_cache(maxsize=200)
def font(key, size):
    f = ImageFont.truetype(str(BOT / "assets" / "fonts" / FONTS[key]), size)
    if key == "o":
        f.set_variation_by_name("SemiBold")
    return f


def rounded(size, radius):
    m = Image.new("L", (size[0] * 2, size[1] * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size[0] * 2 - 1, size[1] * 2 - 1), radius * 2, fill=255)
    return m.resize(size, Image.LANCZOS)


def glow_field(size, colour, at, reach, power=1.0):
    """A soft light on nothing: RGBA."""
    w, h = max(1, size[0] // 8), max(1, size[1] // 8)
    a = Image.new("L", (w, h), 0)
    r = reach / 8
    ImageDraw.Draw(a).ellipse((at[0] / 8 - r * .5, at[1] / 8 - r * .5, at[0] / 8 + r * .5, at[1] / 8 + r * .5),
                              fill=round(255 * min(1, power)))
    a = a.filter(ImageFilter.GaussianBlur(r * .35)).resize(size, Image.BICUBIC)
    out = Image.new("RGBA", size, colour + (0,))
    out.putalpha(a)
    return out


class Card:
    def __init__(self, w, h, ground):
        self.im = Image.new("RGB", (w, h), ground)
        self.d = ImageDraw.Draw(self.im, "RGBA")
        self.w, self.h = w, h

    def light(self, colour, at, reach, power=.6):
        g = glow_field(self.im.size, colour, at, reach, power)
        self.im.paste(g, (0, 0), g)

    def width(self, text, size, f="o", gap=0):
        return self.d.textlength(text, font=font(f, size)) + gap * max(0, len(text) - 1)

    def text(self, x, y, text, size, fill=CREAM, f="o", a="l", gap=0, max_w=None, glow=None):
        """`y` is the middle of the capitals; a: l, m, r. A long text gets smaller. -> the width"""
        while max_w and self.width(text, size, f, gap) > max_w and size > 10:
            size -= 1
        w = self.width(text, size, f, gap)
        x -= {"l": 0, "m": w / 2, "r": w}[a]
        fo = font(f, size)
        top, bottom = fo.getbbox("H", anchor="ls")[1::2]
        base = y - (top + bottom) / 2
        if glow:
            g = Image.new("L", self.im.size, 0)
            ImageDraw.Draw(g).text((x, base), text, font=fo, fill=230, anchor="ls")
            g = g.filter(ImageFilter.GaussianBlur(size * .22))
            self.im.paste(glow, (0, 0), g.point(lambda v: round(v * .8)))
        if gap:
            for ch in text:
                self.d.text((x, base), ch, font=fo, fill=fill, anchor="ls")
                x += self.d.textlength(ch, font=fo) + gap
        else:
            self.d.text((x, base), text, font=fo, fill=fill, anchor="ls")
        return w

    def box(self, x, y, w, h, fill=None, r=14, line=None, lw=2):
        x, y, w, h = map(round, (x, y, w, h))
        m = rounded((w, h), r)
        if line:
            self.im.paste(Image.new("RGB", (w, h), line[:3]), (x, y), m)
            inner = (w - 2 * lw, h - 2 * lw)
            self.im.paste(Image.new("RGB", inner, fill or INK), (x + lw, y + lw), rounded(inner, max(1, r - lw)))
        else:
            a = fill[3] if len(fill) > 3 else 255
            self.im.paste(Image.new("RGB", (w, h), fill[:3]), (x, y), m.point(lambda v: v * a // 255))

    def frame(self, x, y, w, h, colour, ground, r=34, lw=11):
        """A panel with a border that goes from light to dark, and a light round it."""
        halo = Image.new("L", self.im.size, 0)
        ImageDraw.Draw(halo).rounded_rectangle((x, y, x + w, y + h), r, fill=150)
        self.im.paste(colour, (0, 0), halo.filter(ImageFilter.GaussianBlur(26)).point(lambda v: v * 2 // 5))
        across, down = Image.linear_gradient("L").rotate(90).resize((w, h)), Image.linear_gradient("L").resize((w, h))
        ramp = Image.blend(ImageChops.invert(across), down, .55)
        band = Image.composite(Image.new("RGB", (w, h), mix(colour, INK, .55)),
                               Image.new("RGB", (w, h), mix(colour, (255, 255, 255), .35)), ramp)
        self.im.paste(band, (x, y), rounded((w, h), r))
        self.im.paste(Image.new("RGB", (w - 2 * lw, h - 2 * lw), ground), (x + lw, y + lw),
                      rounded((w - 2 * lw, h - 2 * lw), r - lw))

    def picture(self, im, x, y, w, h, r=16, line=None, lw=3, ground=None, anchor=(.5, 1.0), fit="cover", glow=None):
        """A picture with clear ground in a window."""
        x, y, w, h = map(round, (x, y, w, h))
        back = Image.new("RGB", (w, h), ground or INK)
        if glow:
            g = glow_field((w, h), glow, (w / 2, h * .45), max(w, h) * .95, .75)
            back.paste(g, (0, 0), g)
        k = max(w / im.width, h / im.height) if fit == "cover" else min(w / im.width, h / im.height)
        p = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        back.paste(p, (round((w - p.width) * anchor[0]), round((h - p.height) * anchor[1])), p if p.mode == "RGBA" else None)
        if line:
            self.box(x - lw, y - lw, w + 2 * lw, h + 2 * lw, line, r + lw)
        self.im.paste(back, (x, y), rounded((w, h), r))

    def bar(self, x, y, w, h, part, colour, track=(44, 42, 42)):
        self.box(x, y, w, h, track, h // 2)
        if part > 0:
            self.box(x, y, max(h, w * min(1, part)), h, colour, h // 2)

    def segments(self, x, y, w, h, on, of, colour, track=(44, 40, 36), gap=6):
        k = (w - gap * (of - 1)) / of
        for i in range(of):
            self.d.rectangle((x + i * (k + gap), y, x + i * (k + gap) + k, y + h), fill=colour if i < on else track)

    def chip(self, x, y, text, size, fill, ink=None, f="o", a="l", pad=12, h=None, line=None):
        """`y` is the middle. -> its width"""
        w, h = self.width(text, size, f) + 2 * pad, h or round(size * 1.5)
        x -= {"l": 0, "m": w / 2, "r": w}[a]
        self.box(x, y - h / 2, w, h, fill, 7, line)
        ink = ink or (INK if sum(c * k for c, k in zip(fill, (.3, .59, .11))) > 118 else CREAM)
        self.text(x + w / 2, y, text, size, ink, f, "m")
        return w

    def hexagon(self, cx, cy, r, fill, line=CREAM):
        s = 3
        im = Image.new("L", (r * 2 * s + 8, r * 2 * s + 8), 0)
        inner = im.copy()
        for pic, k in ((im, r), (inner, r - 5)):
            c = r * s + 4
            ImageDraw.Draw(pic).polygon([(c + k * s * math.sin(math.radians(a)), c - k * s * math.cos(math.radians(a)))
                                         for a in range(0, 360, 60)], fill=255)
        size = (r * 2 + 3, r * 2 + 3)
        for pic, colour in ((im, line), (inner, fill)):
            self.im.paste(colour, (round(cx - r - 1), round(cy - r - 1)), pic.resize(size, Image.LANCZOS))

    def logo(self, x, y, size):
        with Image.open(BOT / "assets" / "pztlogo.png") as raw:
            art = raw.convert("RGB").resize((size, size), Image.LANCZOS)
        m = Image.new("L", (size * 3, size * 3), 0)
        ImageDraw.Draw(m).ellipse((8, 8, size * 3 - 8, size * 3 - 8), fill=255)
        self.im.paste(art, (round(x), round(y)), m.resize((size, size), Image.LANCZOS))

    def icon(self, name, cx, cy, r, colour, ground=INK, lw=4):
        """Our own small signs, drawn big and made small. r = half the size."""
        s, c = 4, r * 4
        im = Image.new("L", (c * 2, c * 2), 0)
        d = ImageDraw.Draw(im)
        k = c / 100

        def p(*xy):
            return [c + v * k for v in xy]
        lw_ = round(lw * s)
        if name == "skull":
            d.ellipse(p(-72, -88, 72, 42), fill=255)
            d.rounded_rectangle(p(-42, 10, 42, 82), 12 * k, fill=255)
            for sx in (-1, 1):
                d.ellipse(p(*sorted((sx * 14, sx * 54))[:1], -34, sorted((sx * 14, sx * 54))[1], 12), fill=0)
            d.polygon(p(0, 14, -12, 34, 12, 34), fill=0)
            for x in (-16, 16):
                d.line(p(x, 52, x, 84), fill=0, width=round(8 * k))
        elif name == "sun":
            d.pieslice(p(-46, -46, 46, 46), 180, 360, fill=255)
            for a in range(180, 361, 30):
                ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
                d.line(p(62 * ca, 62 * sa, 90 * ca, 90 * sa), fill=255, width=lw_)
            for y, w in ((12, 90), (36, 66), (60, 40)):
                d.line(p(-w, y, w, y), fill=255, width=lw_)
        elif name == "notes":
            d.rounded_rectangle(p(-70, -58, 92, 30), 12 * k, outline=255, width=lw_)
            d.rounded_rectangle(p(-96, -34, 66, 58), 12 * k, fill=255)
            d.ellipse(p(-45, -18, 15, 42), fill=0)
            for x in (-82, 38):
                d.ellipse(p(x, 4, x + 16, 20), fill=0)
        elif name == "flame":
            for grow, sink, ink in ((1, 0, 255), (.5, 40, 0), (.3, 52, 255)):
                edge = [(8, -96), (40, -40), (62, 10), (56, 58), (28, 86), (0, 92), (-28, 86), (-56, 58), (-60, 14), (-40, -22),
                        (-26, 2), (-14, -40)]
                out = []
                for q in range(len(edge)):
                    a, b, e, f = (edge[(q + o) % len(edge)] for o in (-1, 0, 1, 2))
                    for t in (0, .25, .5, .75):
                        out.append(tuple(.5 * (2 * b[z] + (e[z] - a[z]) * t + (2 * a[z] - 5 * b[z] + 4 * e[z] - f[z]) * t * t
                                               + (3 * b[z] - a[z] - 3 * e[z] + f[z]) * t ** 3) for z in (0, 1)))
                d.polygon([c + v * k for x, y in out for v in (x * grow, y * grow + sink)], fill=ink)
        elif name == "glass":
            for y in (-88, 72):
                d.rounded_rectangle(p(-58, y, 58, y + 16), 6 * k, fill=255)
            d.line(p(-44, -72, -44, -46, -8, 0, -44, 46, -44, 72), fill=255, width=lw_, joint="curve")
            d.line(p(44, -72, 44, -46, 8, 0, 44, 46, 44, 72), fill=255, width=lw_, joint="curve")
            d.polygon(p(-28, -44, 28, -44, 0, -8), fill=255)
            d.polygon(p(-32, 68, 32, 68, 0, 30), fill=255)
        elif name == "star":
            d.polygon([v for i in range(10) for v in p((90 if i % 2 == 0 else 40) * math.sin(math.radians(36 * i)),
                                                       -(90 if i % 2 == 0 else 40) * math.cos(math.radians(36 * i)))], fill=255)
        elif name == "drop":
            d.polygon(p(0, -90, 44, -8, -44, -8), fill=255)
            d.ellipse(p(-52, -36, 52, 68), fill=255)
        im = im.resize((r * 2, r * 2), Image.LANCZOS)
        self.im.paste(colour, (round(cx - r), round(cy - r)), im)

    def scan(self, x, y, w, h, power=26):
        """Lines of an old screen."""
        m = Image.new("L", (round(w), round(h)), 0)
        d = ImageDraw.Draw(m)
        for i in range(0, round(h), 4):
            d.line((0, i, w, i), fill=power)
        self.im.paste((0, 0, 0), (round(x), round(y)), m)

    def sample(self, x, y, size=22, a="r", colour=None):
        self.text(x, y, "DRAFT · SAMPLE NAMES AND FIGURES", size, colour or DIM, "o", a, gap=1)


ART = Path(".")


def art(name):
    return Image.open(ART / f"{name}.png").convert("RGBA")


def tidy(im):
    """Without the empty edges."""
    return im.crop(im.getchannel("A").getbbox())


def tool(name):
    """A weapon, lying across its little box."""
    return tidy(tidy(art(name)).rotate(-45, expand=True, resample=Image.BICUBIC))


def dollars(v):
    return f"${v:,.0f}"


# ---- 1. in memory ---------------------------------------------------------------------------------------------------

def memorial():
    W, H = 2000, 900
    c = Card(W, H, (10, 8, 6))
    c.light(AMBER, (270, 380), 1000, .22)
    # the picture
    c.box(44, 44, 460, 700, (20, 15, 9), 6, mix(AMBER, INK, .55), 3)
    c.picture(art("mem"), 66, 66, 416, 656, 3, mix(AMBER, INK, .25), 3, (22, 15, 8), (.62, 1), glow=(120, 74, 28))
    c.scan(66, 66, 416, 656, 34)
    band = Image.new("RGBA", (520, 74), (12, 12, 13, 255))
    bd = ImageDraw.Draw(band)
    for y, col in ((0, (52, 52, 54)), (7, (34, 34, 36)), (66, (34, 34, 36)), (73, (0, 0, 0))):
        bd.line((0, y, 520, y), fill=col + (255,), width=2)
    band = band.rotate(45, expand=True, resample=Image.BICUBIC)
    layer = Image.new("RGBA", (460, 700), (0, 0, 0, 0))
    layer.paste(band, (105 - band.width // 2, 105 - band.height // 2), band)
    c.im.paste(layer, (44, 44), layer)
    # three candles, as on the graves at Undas
    for x, tall in ((120, 74), (274, 112), (428, 60)):
        base = 850
        c.light((255, 170, 70), (x, base - tall - 18), 210, .62)
        c.box(x - 40, base - 6, 80, 14, (70, 52, 34), 6)
        c.box(x - 21, base - tall, 42, tall, (232, 214, 178), 7)
        c.box(x - 21, base - tall, 12, tall, (200, 176, 136), 6)
        c.d.line((x, base - tall, x, base - tall - 12), fill=(40, 26, 16), width=4)
        c.icon("drop", x, base - tall - 32, 24, (255, 178, 66))
        c.icon("drop", x, base - tall - 25, 12, (255, 240, 200))
    # the panel
    x0, x1 = 600, 1912
    c.box(550, 44, 1406, 812, (17, 13, 9), 20, mix(AMBER, INK, .6), 3)
    c.text(x0, 104, "RADYO TAMBAYAN", 46, AMBER, gap=6)
    c.text(x0, 154, "SA ALAALA · IN MEMORY", 28, mix(AMBER, INK, .3), gap=4)
    c.text(x1 - 98, 112, "98.7 FM", 38, AMBER, "m", "r")
    for i in range(5):
        c.d.rectangle((x1 - 78 + i * 17, 132 - (i + 1) * 9, x1 - 67 + i * 17, 132), fill=INFERNO if i == 0 else (62, 46, 28))
    for i in range(0, 83):
        c.d.line((x0 + i * 16, 190, x0 + i * 16, 206 if i % 5 else 214), fill=(82, 60, 34), width=2)
    line = [(x0, 222), (x0 + 250, 222), (x0 + 268, 190), (x0 + 288, 250), (x0 + 306, 204), (x0 + 322, 222), (x1, 222)]
    g = Image.new("L", c.im.size, 0)
    ImageDraw.Draw(g).line(line, fill=255, width=9, joint="curve")
    c.im.paste(INFERNO, (0, 0), g.filter(ImageFilter.GaussianBlur(8)))
    c.d.line(line, fill=mix(INFERNO, (255, 255, 255), .15), width=4, joint="curve")
    c.text(x0, 300, "HULING BIYAHE NI · THE LAST TRIP OF", 30, mix(INFERNO, (255, 255, 255), .2), gap=4)
    c.text(x0, 392, "BERTO REYES", 124, AMBER, "t", glow=AMBER, max_w=740)
    c.text(x0, 500, "WENT QUIET AFTER 24 DAYS 6 HOURS", 42, CREAM, max_w=740)
    c.text(x0, 556, "14 SEP 1993 · 21:40 · MULDRAUGH", 31, mix(AMBER, INK, .25), gap=1, max_w=740)
    for i, (icon, name, small, value, seg) in enumerate((
            ("skull", "KILLS", "76 A DAY", "1,842", None), ("glass", "LONGER THAN", "OF 214 LIVES", "71%", 7),
            ("drop", "INFECTED", "BITTEN, LEFT ARM", "YES", 10))):
        y = 304 + i * 112
        c.box(1376, y - 40, 80, 80, (28, 21, 13), 40, mix(AMBER, INK, .5), 3)
        c.icon(icon, 1416, y, 23, AMBER if i < 2 else mix(INFERNO, (255, 255, 255), .15))
        c.text(1478, y - 14, name, 34, CREAM, gap=1)
        c.text(1478, y + 22, small, 25, mix(AMBER, INK, .25))
        c.text(x1, y - 4, value, 54, AMBER if i < 2 else mix(INFERNO, (255, 255, 255), .15), "m", "r")
        if seg:
            c.segments(1478, y + 44, x1 - 1478, 9, seg, 10, AMBER if i < 2 else INFERNO)
    c.box(x0, 634, x1 - x0, 104, (33, 24, 14), 12, mix(AMBER, INK, .5), 2)
    c.box(x0 + 14, 646, 80, 80, (14, 11, 8), 10)
    c.picture(tool("w_axe"), x0 + 20, 652, 68, 68, 8, ground=(14, 11, 8), fit="contain", anchor=(.5, .5))
    c.text(x0 + 118, 686, "TRUSTED TO THE END", 30, mix(AMBER, INK, .2), gap=3)
    c.text(x1 - 28, 686, "FIRE AXE · 1,204 KILLS", 46, AMBER, "m", "r", max_w=780)
    c.box(x0, 758, x1 - x0, 70, (12, 9, 7), 10, (62, 46, 28), 2)
    c.text(x0 + 24, 794, "> Bitten in Muldraugh. Took 1,842 of them along.", 31, AMBER, "m", max_w=900)
    c.text(x1 - 24, 794, "9TH DEATH · BLAZE", 27, mix(AMBER, INK, .2), a="r")
    c.sample(x1, 878, 20)
    return c.im


# ---- 2. a milestone -------------------------------------------------------------------------------------------------

def milestone():
    W, H = 1500, 230
    c = Card(W, H, (9, 10, 13))
    c.box(6, 6, W - 12, H - 12, (15, 16, 20), 20, mix(FLAME, INK, .45), 3)
    c.picture(art("strip"), 24, 24, 182, 182, 12, mix(FLAME, INK, .2), 3, (34, 30, 20), glow=(110, 84, 30))
    c.scan(24, 24, 182, 182, 22)
    x0, x1 = 236, W - 32
    c.text(x0, 42, "RADYO TAMBAYAN", 27, FLAME, gap=4)
    left, right = x0 + 280, x1 - 214
    for i in range(int((right - left) / 14) + 1):
        c.d.line((left + i * 14, 32, left + i * 14, 52 if i % 5 == 0 else 44), fill=(92, 80, 50), width=2)
    c.d.line((left + 430, 26, left + 430, 58), fill=INFERNO, width=5)
    c.text(x1 - 78, 42, "98.7 FM", 27, FLAME, "m", "r")
    for i in range(5):
        c.d.rectangle((x1 - 62 + i * 13, 54 - (i + 1) * 6, x1 - 54 + i * 13, 54), fill=FLAME)
    c.box(x0, 72, x1 - x0, 78, (8, 8, 10), 10, (64, 56, 36), 2)
    c.text(x0 + 22, 112, "Mang Kanor has put down 25,000 zombies", 46, CREAM, max_w=x1 - x0 - 70)
    w = min(c.width("Mang Kanor has put down 25,000 zombies", 46), x1 - x0 - 70)
    c.d.rectangle((x0 + 34 + w, 92, x0 + 50 + w, 132), fill=FLAME)
    w = c.chip(x0, 184, "NEW TITLE · HORDE BREAKER", 27, FLAME, INK)
    c.text(x0 + w + 20, 184, "Shotgun · 3,117 kills this life", 27, mix(CREAM, INK, .2), max_w=420)
    c.sample(x1, 186, 17)
    return c.im


# ---- 3. who am I ----------------------------------------------------------------------------------------------------

def title_card():
    W, H = 1600, 900
    k = BLAZE
    c = Card(W, H, (9, 10, 12))
    # the stage: wall, floor, two lamps
    wall, floor = (46, 40, 36), (58, 42, 30)
    for y in range(H):
        t = y / 640
        col = mix(mix(wall, (14, 12, 12), .55), wall, min(1, t)) if y < 640 else mix(floor, (20, 14, 10), (y - 640) / 260)
        c.d.line((760, y, W, y), fill=col)
    for i in range(8):                                                       # the boards of the floor
        c.d.line((1230 + (i - 4) * 60, 640, 1230 + (i - 4) * 190, H), fill=(30, 21, 15), width=3)
    for x in range(800, W, 130):
        c.d.line((x, 0, x, 640), fill=(34, 29, 26), width=3)
    c.box(880, 150, 330, 190, (30, 62, 70), 10, (18, 34, 38), 6)
    c.text(1045, 202, "TALYER NG", 50, (214, 226, 206), "t", "m")
    c.text(1045, 264, "BARANGAY", 50, (214, 226, 206), "t", "m")
    c.text(1045, 312, "REPAIRS · TRADES · KAPE", 23, (156, 186, 178), a="m", gap=1)
    beam = Image.new("L", (W, H), 0)
    ImageDraw.Draw(beam).polygon((900, -20, 980, -20, 1420, 860, 1040, 860), fill=70)
    ImageDraw.Draw(beam).polygon((1560, -20, 1640, -20, 1440, 860, 1060, 860), fill=60)
    c.im.paste((255, 226, 170), (0, 0), beam.filter(ImageFilter.GaussianBlur(24)))
    shade = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shade).ellipse((1090, 780, 1580, 872), fill=150)
    c.im.paste((8, 6, 5), (0, 0), shade.filter(ImageFilter.GaussianBlur(20)))
    st = tidy(art("stage"))
    st = st.resize((round(st.width * 740 / st.height), 740), Image.LANCZOS)
    c.im.paste(st, (1306 - st.width // 2, 118), st)
    dark = Image.new("L", (W, 1))
    for x in range(W):
        dark.putpixel((x, 0), 255 if x < 740 else max(0, round(255 * (1 - (x - 740) / 150))))
    c.im.paste((9, 10, 12), (0, 0), dark.resize((W, H)))
    vign = Image.new("L", (W // 4, H // 4), 170)
    ImageDraw.Draw(vign).ellipse((-40, -60, W // 4 + 40, H // 4 + 50), fill=0)
    c.im.paste((0, 0, 0), (0, 0), vign.filter(ImageFilter.GaussianBlur(36)).resize((W, H)))
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle((18, 18, W - 19, H - 19), 24, outline=255, width=5)
    c.im.paste(k, (0, 0), m.filter(ImageFilter.GaussianBlur(9)))
    c.im.paste(k, (0, 0), m)
    x0 = 68
    c.text(x0, 78, "/WHOAMI · KABANATA V", 28, mix(CREAM, INK, .25), "m")
    w = c.chip(x0, 136, "RARE", 32, k, INK, pad=62)
    c.icon("star", x0 + 30, 136, 14, INK)
    c.icon("star", x0 + w - 30, 136, 14, INK)
    c.text(x0 + w + 18, 136, "HELD BY 19 OF 312 SURVIVORS", 27, CREAM, gap=1)
    c.text(x0, 242, "THE CRAFTSMAN", 124, mix(k, (255, 255, 255), .25), "t", glow=k, max_w=770)
    c.text(x0, 336, "250 THINGS MADE BY HAND", 35, CREAM, gap=4)
    w = c.text(x0, 414, "Totoy Bakal", 60, CREAM, "t")
    c.text(x0 + w + 22, 420, "MECHANIC · BLAZE", 28, mix(CREAM, INK, .3), "m")
    for i, line in enumerate(("Shelves, spears, half a truck: if the camp needs it,", "this one makes it. 39 days in, with a wrench",
                              "that has seen things.")):
        c.text(x0, 482 + i * 42, line, 32, mix(CREAM, INK, .12))
    for i, (v, n) in enumerate((("612", "THINGS MADE"), ("39", "DAYS ALIVE"), ("4,906", "KILLS, SEASON"))):
        x = x0 + i * 236
        c.box(x, 616, 220, 104, (24, 26, 30), 12, (58, 62, 68), 2)
        c.text(x + 18, 652, v, 48, CREAM, "t")
        c.text(x + 18, 696, n, 24, mix(CREAM, INK, .28), max_w=190)
    c.box(x0, 736, 336, 60, (24, 26, 30), 10)
    c.picture(tool("w_wrench"), x0 + 8, 742, 48, 48, 6, ground=(24, 26, 30), fit="contain", anchor=(.5, .5))
    c.text(x0 + 68, 766, "Wrench · 2,310 kills", 28, CREAM, max_w=256)
    x = x0 + 352
    for t in ("ROAD WARRIOR", "THE PRODIGY"):
        x += c.chip(x, 766, t, 24, (16, 18, 21), CREAM, line=mix(k, INK, .3), h=50) + 10
    c.logo(x0 - 4, 806, 66)
    c.text(x0 + 74, 840, "PZ TAMBAYAN", 30, CREAM, gap=3)
    c.text(x0 + 300, 840, "NEXT: THE ARTISAN · 612 OF 1,000 MADE", 26, mix(k, (255, 255, 255), .2), max_w=520)
    c.sample(W - 54, 850, 20, colour=(196, 190, 180))
    tag = Image.new("RGBA", (232, 62), k + (255,))
    ImageDraw.Draw(tag).text((116, 31), "NEW TITLE", font=font("t", 36), fill=INK, anchor="mm")
    tag = tag.rotate(-3, expand=True, resample=Image.BICUBIC)
    c.im.paste(tag, (1322, 40), tag)
    return c.im


# ---- 4. the stats of one player -------------------------------------------------------------------------------------

SKILLS = (
    ("COMBAT", 12, (("Long blunt", 9), ("Maintenance", 7), ("Axe", 5), ("Short blade", 2))),
    ("FIREARMS", 41, (("Aiming", 6), ("Reloading", 5))),
    ("CRAFTING", 77, (("Carpentry", 5), ("Tailoring", 4), ("Mechanics", 2))),
    ("BODY", 18, (("Fitness", 8), ("Strength", 8), ("Sprinting", 6), ("Nimble", 5))),
    ("SURVIVAL", 63, (("First aid", 4), ("Foraging", 4))),
    ("FARMING", 90, (("Farming", 3),)))


def stats():
    W, H = 2000, 1000
    k, ground = FLAME, (17, 18, 22)
    cell = (30, 31, 36)
    c = Card(W, H, (7, 7, 9))
    # who
    c.frame(24, 24, 620, 936, k, ground)
    x0, x1 = 60, 608
    c.text(x0, 98, "Inday Cruz", 70, CREAM, "t", max_w=400)
    c.text(x0, 160, "@indaycruz", 30, DIM)
    c.hexagon(544, 116, 66, k)
    c.text(544, 92, "RANK", 24, INK, a="m", gap=2)
    c.text(544, 128, "FLAME", 34, INK, "t", "m")
    c.box(x0, 196, x1 - x0, 58, k, 10)
    c.text((x0 + x1) / 2, 225, "#3 OF 48 LUMBERJACKS", 36, INK, a="m", gap=3)
    c.picture(art("face"), x0, 276, x1 - x0, 380, 14, mix(k, INK, .4), 3, (36, 32, 22), (.0, 1), "contain", glow=(130, 100, 34))
    c.chip(x1 - 16, 306, "ALIVE", 26, (20, 40, 22), mix(FUEL, (255, 255, 255), .35), a="r")
    c.box(330, 440, 264, 200, (18, 18, 22, 235), 12)
    c.picture(tool("w_bat"), 344, 452, 66, 66, 8, ground=(34, 35, 41), fit="contain", anchor=(.5, .5))
    c.text(424, 468, "TOP WEAPON", 22, DIM)
    c.text(424, 500, "Baseball bat", 30, CREAM, max_w=160)
    c.text(346, 540, "2,418 kills this life", 25, mix(CREAM, INK, .15), max_w=240)
    c.text(346, 582, "TITLE", 22, DIM)
    c.text(346, 614, "The Survivor", 30, k, max_w=236)
    for i, (n, r, v) in enumerate((("REPUTATION", 9, "5,140"), ("KILLS", 14, "12,906"), ("ALIVE", 9, "41 days"), ("WALLET", 22, dollars(purses()[21])))):
        x = x0 + i * 139
        c.box(x, 678, 131, 146, cell, 12)
        c.text(x + 65, 702, n, 22, DIM, a="m", max_w=118)
        c.text(x + 65, 750, f"#{r}", 48, k if r <= 10 else CREAM, "t", "m")
        c.text(x + 65, 800, v, 28, CREAM, a="m", max_w=118)
    c.bar(x0, 846, x1 - x0, 14, 5140 / 7500, k)
    c.text(x0, 886, "5,140 RP · Respected", 27, CREAM)
    c.text(x1, 886, "2,360 RP to Reliable", 27, DIM, a="r")
    c.text(x0, 926, "PZ TAMBAYAN · KABANATA V", 21, DIM, gap=1)
    # the record
    c.frame(670, 24, 790, 936, k, ground)
    x0, x1 = 706, 1424
    c.text(x0, 84, "SURVIVOR RECORD", 46, CREAM, "t")
    c.text(x1, 86, "Lumberjack", 30, k, a="r")
    for i, (n, v, r) in enumerate((("KILLS, SEASON", "12,906", 14), ("THIS LIFE", "4,377", None), ("THIS WEEK", "1,208", 9),
                                   ("THIS MONTH", "5,512", 11), ("ALIVE", "41 d 3 h", 9), ("DEATHS", "7", None),
                                   ("WALLET", dollars(purses()[21]), 22), ("PLAYED", "124 h", 10))):
        x, y = x0 + i % 4 * 181, 124 + i // 4 * 98
        c.box(x, y, 174, 88, cell, 10)
        c.text(x + 13, y + 24, n, 22, DIM, max_w=150)
        c.text(x + 13, y + 62, v, 33, CREAM, "t", max_w=96 if r else 150)
        if r:
            c.chip(x + 165, y + 63, f"#{r}", 23, k if r <= 10 else (60, 61, 68), a="r", pad=7, h=31)
    c.text(x0, 352, f"SKILLS · {sum(v for _, _, rows in SKILLS for _, v in rows)} LEVELS", 34, CREAM, "t")
    c.text(x1, 352, "#17 of 312", 28, DIM, a="r")
    for col, groups in ((0, SKILLS[:3]), (1, SKILLS[3:])):
        y, x = 394, x0 + col * 371
        for name, rank, rows in groups:
            c.text(x, y, name, 25, k, gap=2)
            c.text(x + 347, y, f"#{rank}", 24, DIM, a="r")
            y += 33
            for n, v in rows:
                c.text(x, y, n, 25, CREAM)
                c.segments(x + 146, y - 7, 160, 14, v, 10, k if v >= 8 else mix(k, INK, .3), (48, 48, 54), 3)
                c.text(x + 347, y, str(v), 25, CREAM, a="r")
                y += 30
            y += 8
    c.d.line((x0, 796, x1, 796), fill=(60, 61, 68), width=2)
    good = "Strong · Athletic · Fast learner · Outdoorsy · Baseball player"
    bad = "Smoker · Light eater · Short sighted · Prone to illness"
    c.text(x0, 826, "+", 34, mix(FUEL, (255, 255, 255), .3))
    c.text(x0 + 32, 826, good, 27, CREAM, max_w=x1 - x0 - 34)
    c.text(x0, 866, "–", 34, mix(INFERNO, (255, 255, 255), .3))
    c.text(x0 + 32, 866, bad, 27, CREAM, max_w=x1 - x0 - 34)
    c.text(x0, 912, "Skills and traits as last saved, 26 Dec 15:15", 23, DIM)
    # the look
    c.frame(1486, 24, 490, 936, k, ground)
    x0 = 1520
    c.text(x0, 84, "CURRENT LOOK", 46, CREAM, "t")
    c.d.rectangle((x0, 122, x0 + 18, 140), fill=INFERNO)
    c.text(x0 + 30, 131, "SAMPAGUITA STREET", 28, CREAM, max_w=380)
    c.picture(tidy(art("full")), x0, 164, 422, 730, 14, mix(k, INK, .5), 2, (30, 31, 38), (.5, .72), "contain", glow=(104, 92, 60))
    c.text(x0, 926, "LOOK AS LAST SAVED · 26 DEC", 23, DIM)
    c.sample(W - 28, 982, 19)
    return c.im


# ---- 5. the season's scoreboard ---------------------------------------------------------------------------------------

NAMES = ["Mang Kanor", "Inday Cruz", "Totoy Bakal", "Berto Reyes", "Aling Rosa", "Kuya Jun", "Neneng", "Boy Tapang", "Lola Basyang",
         "Dodong", "Ate Vi", "Pedro P."]
ME = "Inday Cruz"
RICH = ["Aling Rosa", "Mang Kanor", "Boy Tapang", "Totoy Bakal", "Ate Vi", "Kuya Jun", "Neneng", "Pedro P.", "Lola Basyang", "Dodong"]


def scoreboard():
    W, H = 1800, 1180
    c = Card(W, H, (7, 7, 9))
    c.logo(36, 22, 86)
    c.text(140, 66, "KABANATA V · SCOREBOARD", 60, CREAM, "t")
    c.text(W - 40, 54, "PZ TAMBAYAN · 26 DEC 2026", 28, DIM, a="r", gap=1)
    c.sample(W - 40, 92, 20)
    rng = random.Random(7)
    cols = (("REPUTATION", "pillar of the barangay", SPARK, "star", 9, lambda v: f"{v:,}", "RP EARNED", 14210, "s1"),
            ("MOST KILLS", "the body count", INFERNO, "skull", 0, lambda v: f"{v:,}", "ZOMBIES KILLED", 41870, "s6"),
            ("LONGEST LIFE", "buhay pa rin", FLAME, "sun", 5, lambda v: f"{v} days", "WITHOUT DYING", 96, "s5"),
            ("RICHEST", "libre naman diyan", FUEL, "notes", 4, lambda v: f"${v:,}", "IN THE WALLET", 48250, "s4"),
            ("THIS WEEK", "on a rampage", (226, 122, 52), "flame", 6, lambda v: f"{v:,}", "KILLS IN 7 DAYS", 3964, "s3"),
            ("MOST PLAYED", "tulog na", CINDER, "glass", 7, lambda v: f"{v:,} h", "HOURS ONLINE", 402, "s2"))
    for i, (head, sub, k, icon, first, show, unit, top, pic) in enumerate(cols):
        x, w = 24 + i * 294, 282
        ground = mix((12, 12, 15), k, .07)
        bright = mix(k, (255, 255, 255), .22)
        c.frame(x, 128, w, 1024, k, ground, 28, 7)
        cx = x + w / 2
        g = glow_field((w - 14, 240), k, (w / 2, 66), 190, .55)
        c.im.paste(g, (x + 7, 137), g)
        c.icon(icon, cx, 202, 46, bright)
        c.text(cx, 284, head, 38, bright, "t", "m", max_w=w - 36)
        c.text(cx, 324, sub, 25, mix(CREAM, INK, .2), a="m", max_w=w - 30)
        c.picture(art(pic), cx - 84, 352, 168, 196, 14, k, 3, mix((20, 20, 24), k, .22), glow=mix(k, INK, .35))
        c.chip(cx, 550, "#1", 34, bright, INK, "t", "m", 16, 44)
        c.text(cx, 606, NAMES[first], 38, CREAM, "t", "m", max_w=w - 36)
        c.text(cx, 660, show(top), 54, bright, "t", "m", max_w=w - 36)
        c.text(cx, 706, unit, 24, mix(CREAM, INK, .2), a="m", gap=1)
        c.d.line((x + 24, 736, x + w - 24, 736), fill=mix(k, INK, .6), width=2)
        others = [n for n in NAMES if n not in (NAMES[first], ME)]
        rng.shuffle(others)
        money = purses() if head == "RICHEST" else None
        others = RICH[1:] if money else others
        v = top
        for j in range(6):
            v = money[j + 1] if money else round(v * rng.uniform(.8, .95))
            y = 772 + j * 57
            c.chip(x + 20, y, f"#{j + 2}", 24, mix(k, INK, .12 + .09 * j), CREAM if j > 1 else None, pad=7, h=34)
            vw = c.text(x + w - 20, y, show(v), 26, bright, a="r")
            c.text(x + 68, y, others[j], 24, CREAM, max_w=w - 94 - vw)
            c.bar(x + 20, y + 23, w - 40, 5, v / top, k, mix(ground, (255, 255, 255), .1))
        c.text(cx, 1122, f"of {rng.randint(196, 312)} ranked", 23, DIM, a="m")
    return c.im


# ---- 6. the economy ---------------------------------------------------------------------------------------------------

def purses(n=312):
    """Sample wallets; every figure on the card is counted from them, as the real one would be."""
    rng = random.Random(11)
    v = [0] * 38 + [round(min(41000, rng.lognormvariate(6.7, 1.45))) for _ in range(n - 38)]
    v = sorted(v, reverse=True)
    v[0] = 48250
    return v


def economy():
    W, H = 1800, 1060
    k, ground, cell = FUEL, (13, 18, 14), (24, 33, 25)
    bright = mix(k, (255, 255, 255), .3)
    v = purses()
    n, total = len(v), sum(v)
    gap = sum((2 * i - n - 1) * x for i, x in enumerate(sorted(v), 1)) / (n * total)
    c = Card(W, H, (6, 8, 7))
    c.frame(28, 24, 850, 1000, k, ground)
    x0, x1 = 68, 838
    c.text(x0, 78, "PZ TAMBAYAN", 28, bright, gap=5)
    c.text(x0, 134, "ECONOMY", 76, CREAM, "t")
    c.text(x0, 194, f"Kabanata V · {n} wallets", 28, DIM)
    c.hexagon(774, 126, 66, k)
    c.icon("notes", 774, 126, 36, INK)
    c.box(x0, 224, x1 - x0, 60, k, 10)
    c.text((x0 + x1) / 2, 254, f"{dollars(total)} IN THE BARANGAY'S POCKETS", 36, INK, a="m", gap=2, max_w=740)
    lie = art("lie")
    back = Image.new("RGB", lie.size, (34, 44, 30))
    back.paste(lie, (0, 0), lie)
    c.picture(back, x0, 306, x1 - x0, 380, 14, mix(k, INK, .4), 3, anchor=(.5, 0))
    c.box(x0 + 14, 588, x1 - x0 - 28, 84, (14, 22, 15, 238), 12)
    c.icon("notes", x0 + 62, 630, 28, bright)
    c.text(x0 + 108, 612, "FULLEST WALLET", 24, bright, gap=2)
    c.text(x0 + 108, 648, "Aling Rosa", 36, CREAM, "t")
    c.text(x1 - 36, 630, dollars(v[0]), 52, bright, "t", "r")
    for i, (a, b, s) in enumerate((("TYPICAL", dollars(v[n // 2]), "middle wallet"), ("AVERAGE", dollars(total / n), "per wallet"),
                                   ("TOP 10 HOLD", f"{sum(v[:10]) / total:.0%}", "of all money"),
                                   ("IN 30 DAYS", "+$9,310", "earned less spent"))):
        x = x0 + i * 195
        c.box(x, 706, 185, 122, cell, 12)
        c.text(x + 92, 730, a, 24, DIM, a="m", max_w=168)
        c.text(x + 92, 768, b, 40, bright, "t", "m", max_w=168)
        c.text(x + 92, 808, s, 23, DIM, a="m", max_w=168)
    c.text(x0, 864, f"WEALTH GAP {gap:.2f}", 32, CREAM, "t")
    c.text(x1, 864, "a few hold most of it" if gap > .6 else "shared around", 27, DIM, a="r")
    ramp = Image.new("RGB", (x1 - x0, 1))
    for x in range(x1 - x0):
        ramp.putpixel((x, 0), mix(FUEL, FLAME, x / 385) if x < 385 else mix(FLAME, INFERNO, (x - 385) / 385))
    c.im.paste(ramp.resize((x1 - x0, 18)), (x0, 892), rounded((x1 - x0, 18), 9))
    c.box(x0 + gap * (x1 - x0) - 5, 884, 10, 34, CREAM, 5)
    c.text(x0, 938, "everyone equal", 25, DIM)
    c.text(x1, 938, "one has it all", 25, DIM, a="r")
    c.text(x0, 982, "BLib2 Economy · 26 Dec 15:15 · wallets only", 23, DIM)
    # the list
    c.frame(922, 24, 850, 1000, k, ground)
    x0, x1 = 962, 1732
    c.text(x0, 84, "FULLEST WALLETS", 50, bright, "t")
    c.text(x1, 88, f"top 10 of {n}", 27, DIM, a="r")
    for i in range(10):
        x, y = x0 + i // 5 * 394, 148 + i % 5 * 60
        c.chip(x, y, f"#{i + 1}", 26, mix(k, INK, .06 * i), pad=8, h=36)
        vw = c.text(x + 376, y, dollars(v[i]), 32, bright, a="r")
        c.text(x + 66, y, RICH[i], 30, CREAM, max_w=300 - vw)
        c.bar(x, y + 24, 376, 6, v[i] / v[0], k, (36, 48, 37))
    c.d.line((x0, 442, x1, 442), fill=(50, 66, 51), width=2)
    c.text(x0, 478, "HOW THE MONEY IS SPREAD", 34, CREAM, "t")
    c.text(x1, 480, "players per wallet size", 26, DIM, a="r")
    steps = (("$0", 0, 0), ("to $250", 1, 250), ("to $1k", 251, 1000), ("to $5k", 1001, 5000), ("to $20k", 5001, 20000), ("more", 20001, 10**9))
    counts = [sum(a <= q <= b for q in v) for _, a, b in steps]
    for i, ((name, *_), q) in enumerate(zip(steps, counts)):
        x, h = x0 + i * 130, max(4, 150 * q / max(counts))
        c.box(x, 696 - h, 120, h, mix(k, INK, .1), 6)
        c.text(x + 60, 676 - h, str(q), 30, CREAM, a="m")
        c.text(x + 60, 720, name, 25, DIM, a="m")
    for i, (a, b, s) in enumerate((("LOST WALLETS OUT THERE", "$2,740", "in 11 wallets, still on the ground"),
                                   ("ALAM MO BA?", f"{counts[0]} wallets are empty", "Kape muna, then a quest."))):
        x = x0 + i * 390
        c.box(x, 754, 380, 126, cell, 12)
        c.text(x + 18, 780, a, 25, DIM, gap=1)
        c.text(x + 18, 820, b, 38, bright, "t", max_w=344)
        c.text(x + 18, 858, s, 25, mix(CREAM, INK, .15), max_w=344)
    c.box(x0, 898, x1 - x0, 66, (18, 30, 20), 12, k, 2)
    c.text(x0 + 22, 931, "IKAW", 32, bright, "t")
    c.text(x0 + 104, 931, "Inday Cruz", 32, CREAM)
    w = c.chip(x1 - 16, 931, f"#{22}", 30, k, a="r")
    c.text(x1 - 34 - w, 931, dollars(v[21]), 34, bright, a="r")
    c.text(x0, 988, "Amounts show only while staff show them in game", 23, DIM)
    c.sample(W - 30, 1042, 19)
    return c.im


CARDS = {"1-memorial": memorial, "2-milestone": milestone, "3-title": title_card, "4-stats": stats, "5-scoreboard": scoreboard,
         "6-economy": economy}


def main():
    global ART
    ART, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for name, make in CARDS.items():
        if len(sys.argv) < 4 or any(name.startswith(a) for a in sys.argv[3:]):
            make().save(out / f"{name}.png", optimize=True)
            print(name)


if __name__ == "__main__":
    main()
