"""draft_cards.py: drafts of the survivor cards, for a decision, not for the running bot. Every name and figure is a
sample. The look is the bot's own poster and registry art: paper, paint, tape and stamps of the barangay. The people
come from pictures made by `look_render.py` (never committed: they show the game's and mods' art).

    python draft_cards.py <folder with the renders> <folder for the cards> [card ...]
"""

from __future__ import annotations

import math
import random
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

BOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BOT))
from ranks import RANKS  # noqa: E402

FONTS = {"t": "Anton-Regular.ttf", "o": "Oswald.ttf", "m": "IBMPlexMono-Bold.ttf", "s": "RobotoSlab-Bold.ttf",
         "h": "PermanentMarker-Regular.ttf"}
INK, SOFT, CREAM, RED = (30, 26, 24), (92, 80, 68), (240, 228, 204), (150, 28, 26)
FUEL, SPARK, CINDER, FLAME, BLAZE, INFERNO = (RANKS[i].rgb for i in range(1, 7))
ART = Path(".")
STATION, ON_AIR = "BARANGAY RADIO", "98.6 MHz"          # as Barangay Siege's calls name it (BSiege/Text.lua, radio)


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a[:3], b[:3]))


@lru_cache(maxsize=200)
def font(key, size):
    f = ImageFont.truetype(str(BOT / "assets" / "fonts" / FONTS[key]), size)
    if key == "o":
        f.set_variation_by_name("SemiBold")
    return f


def art(name):
    return Image.open(ART / f"{name}.png").convert("RGBA")


def tidy(im):
    return im.crop(im.getchannel("A").getbbox())


def tool(name):
    """A weapon, lying across its place."""
    return tidy(tidy(art(name)).rotate(-45, expand=True, resample=Image.BICUBIC))


# ---- material ---------------------------------------------------------------------------------------------------------

def noise(w, h, grain, seed):
    """Smooth random spots, about -1 to 1."""
    rng = np.random.default_rng(seed)
    small = rng.normal(0, 1, (max(2, h // grain + 2), max(2, w // grain + 2))).astype(np.float32)
    return np.asarray(Image.fromarray(small, "F").resize((w, h), Image.BICUBIC), np.float32) * .6


def wood(w, h, seed=1):
    """Dark boards."""
    rng = np.random.default_rng(seed)
    a = np.zeros((h, w), np.float32)
    x = 0
    while x < w:
        bw = int(rng.integers(130, 210))
        a[:, x:x + bw] = rng.uniform(-.25, .25)
        a[:, max(0, x - 3):x + 3] = -2.4
        x += bw
    fibre = np.asarray(Image.fromarray(rng.normal(0, 1, (h // 60 + 2, w // 2)).astype(np.float32), "F")
                       .resize((w, h), Image.BICUBIC), np.float32)
    a += fibre * .28 + noise(w, h, 90, seed + 1) * .3
    base = np.array((52, 40, 32), np.float32)
    return Image.fromarray(np.clip(base * (1 + a[..., None] * .5), 6, 255).astype(np.uint8), "RGB")


def paper(w, h, seed=1, tone=(217, 201, 173), torn=7, stains=2):
    """A sheet with worn edges: RGBA."""
    rng = np.random.default_rng(seed)
    n = noise(w, h, 220, seed) * .5 + noise(w, h, 40, seed + 1) * .3 + rng.normal(0, .25, (h, w))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    edge = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    rough = noise(w, h, 46, seed + 3) * torn + noise(w, h, 9, seed + 4) * torn * .5 + torn
    dark = np.exp(-np.maximum(edge - rough, 0) / 26) * .30
    for _ in range(stains):
        cx, cy, r = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(60, 170)
        d = np.hypot(xx - cx, yy - cy)
        dark += np.exp(-((d - r) / 5) ** 2) * .07 + (d < r) * .025
    v = np.array(tone, np.float32) * (1 + n[..., None] * .045) * (1 - dark[..., None] * np.array((.8, 1.0, 1.25), np.float32))
    a = np.clip((edge - rough) * .8 + .5, 0, 1) * 255
    return Image.fromarray(np.dstack([np.clip(v, 0, 255), a]).astype(np.uint8), "RGBA")


def worn(mask, seed, much=.5):
    """A stamp's or a brush's mask, with places where the ink did not take."""
    w, h = mask.size
    n = noise(w, h, 5, seed) + noise(w, h, 26, seed + 1) * .8
    return ImageChops.multiply(mask, Image.fromarray((np.clip((n + 1.25 - much) * 2.4, 0, 1) * 255).astype(np.uint8), "L"))


def brush(w, h, seed=1, ragged=16):
    """The shape of a broad stroke of paint."""
    n1 = noise(w, h, 12, seed)
    rows = np.repeat(np.random.default_rng(seed + 9).normal(0, 1, (h // 4 + 1, 1)), 4, 0)[:h]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    side = np.minimum(xx, w - 1 - xx) - ragged * (1.2 + rows.astype(np.float32) + n1 * .7)
    top = np.minimum(yy, h - 1 - yy) - 3 - noise(w, h, 60, seed + 2) * 4 - n1 * 1.6
    return Image.fromarray((np.clip(np.minimum(side, top) * .7, 0, 1) * 255).astype(np.uint8), "L")


@lru_cache(maxsize=4)
def _poster(name):
    return Image.open(BOT / "assets" / name).convert("RGB")


def printed(name, box, ground=178, soft=26):
    """A part of our own poster art as ink alone, fading out at its edges: RGB to multiply with a sheet."""
    a = np.asarray(_poster(name).crop(box), np.float32) / np.array((ground, ground * .92, ground * .80))
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    edge = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    keep = np.clip(edge / soft, 0, 1)[..., None] if soft else 1
    return Image.fromarray((np.clip(1 - (1 - np.clip(a, 0, 1)) * keep, 0, 1) * 255).astype(np.uint8), "RGB")


POSTER, FORM = "reputation-board.png", "death-certificate.png"
TOWER, TOWN, NAMEPLATE = (POSTER, (842, 48, 992, 244)), (POSTER, (262, 1262, 778, 1424)), (POSTER, (492, 108, 846, 218))
SEAL, HANDLINE = (FORM, (1306, 806, 1500, 996)), (POSTER, (302, 36, 462, 168))
BADGE = (POSTER, (58, 38, 294, 264))


# ---- a sheet to work on ---------------------------------------------------------------------------------------------

class Sheet:
    def __init__(self, im):
        self.im = im
        self.d = ImageDraw.Draw(im)
        self.w, self.h = im.size

    @property
    def rgb(self):
        return self.im.mode == "RGB"

    def width(self, text, size, f="o", gap=0):
        return self.d.textlength(text, font=font(f, size)) + gap * max(0, len(text) - 1)

    def text(self, x, y, text, size, fill=INK, f="o", a="l", gap=0, max_w=None):
        """`y` is the middle of the capitals; a: l, m, r. A long text gets smaller. -> the width"""
        while max_w and self.width(text, size, f, gap) > max_w and size > 10:
            size -= 1
        w = self.width(text, size, f, gap)
        x -= {"l": 0, "m": w / 2, "r": w}[a]
        fo = font(f, size)
        top, bottom = fo.getbbox("H", anchor="ls")[1::2]
        base = y - (top + bottom) / 2
        for ch in (text if gap else [text]):
            self.d.text((x, base), ch, font=fo, fill=fill, anchor="ls")
            x += self.d.textlength(ch, font=fo) + gap
        return w

    def hand(self, x, y, text, size, fill=INK, turn=2, a="l", max_w=None):
        """Written with a marker, a little askew."""
        while max_w and self.width(text, size, "h") > max_w:
            size -= 1
        w = round(self.width(text, size, "h")) + 20
        t = Image.new("L", (w, size * 2), 0)
        ImageDraw.Draw(t).text((10, size), text, font=font("h", size), fill=235, anchor="lm")
        t = t.rotate(turn, expand=True, resample=Image.BICUBIC)
        x -= {"l": 0, "m": t.width / 2, "r": t.width}[a]
        self.im.paste(fill, (round(x), round(y - t.height / 2)), t)

    def stroke(self, x, y, w, h, colour, seed=1, ragged=16):
        x, y, w, h = map(round, (x, y, w, h))
        self.im.paste(colour, (x, y), worn(brush(w, h, seed, ragged), seed + 5, -.22))

    def rule(self, x0, y, x1, colour=(120, 104, 86), width=2):
        self.d.line((x0, y, x1, y), fill=colour, width=width)

    def ink(self, piece, x, y, w=None, fade=1.0):
        """Our printed art, as ink on this sheet."""
        im = printed(*piece)
        if w:
            im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
        if fade < 1:
            im = Image.blend(Image.new("RGB", im.size, (255, 255, 255)), im, fade)
        x, y = round(x), round(y)
        box = (x, y, x + im.width, y + im.height)
        self.im.paste(ImageChops.multiply(self.im.crop(box).convert("RGB"), im), (x, y),
                      self.im.crop(box).getchannel("A") if not self.rgb else None)

    def badge(self, x, y, size):
        im = _poster(POSTER).crop(BADGE[1]).resize((size, round(size * 226 / 236)), Image.LANCZOS)
        m = Image.new("L", (im.width * 3, im.height * 3), 0)
        ImageDraw.Draw(m).ellipse((6, 6, im.width * 3 - 8, im.height * 3 - 8), fill=255)
        self.im.paste(im, (round(x), round(y)), m.resize(im.size, Image.LANCZOS))

    def lay(self, piece, cx, cy, turn=0, shade=.55, off=(7, 10)):
        """Put a sheet, photo or piece of tape on this one, with its shadow."""
        p = piece.rotate(turn, expand=True, resample=Image.BICUBIC) if turn else piece
        x, y = round(cx - p.width / 2), round(cy - p.height / 2)
        if shade:
            pad = 30
            m = Image.new("L", (p.width + 2 * pad, p.height + 2 * pad), 0)
            m.paste(p.getchannel("A"), (pad, pad))
            m = m.filter(ImageFilter.GaussianBlur(9)).point(lambda v: round(v * shade))
            self.im.paste((8, 6, 5), (x - pad + off[0], y - pad + off[1]), m)
        self.im.paste(p, (x, y), p)

    def tape(self, cx, cy, w=130, h=40, turn=0, seed=1):
        t = np.zeros((h, w, 4), np.float32)
        t[..., :3] = np.array((214, 186, 128)) * (1 + noise(w, h, 14, seed)[..., None] * .07)
        t[..., 3] = 205
        zig = (np.abs(np.arange(h) % 8 - 4)).astype(int)
        for i, z in enumerate(zig):
            t[i, :z + 1, 3] = t[i, w - z - 1:, 3] = 0
        self.lay(Image.fromarray(np.clip(t, 0, 255).astype(np.uint8), "RGBA"), cx, cy, turn, .25, (2, 3))

    def nail(self, cx, cy, r=12):
        s = 4
        im = Image.new("RGBA", (r * 2 * s, r * 2 * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((0, 0, r * 2 * s - 1, r * 2 * s - 1), fill=(92, 88, 84, 255))
        d.ellipse((r * s * .3, r * s * .25, r * s * 1.4, r * s * 1.3), fill=(168, 164, 156, 255))
        self.lay(im.resize((r * 2, r * 2), Image.LANCZOS), cx, cy, 0, .7, (3, 5))

    def photo(self, im, cx, cy, w, h, turn=0, ground=(96, 90, 80), fit="cover", caption=None, tape=True, anchor=(.5, 1), seed=1):
        """A print with a white edge."""
        foot = 58 if caption else 16
        p = paper(w + 32, h + 16 + foot, seed, (232, 224, 206), 2, 0)
        win = Image.new("RGB", (w, h), ground)
        lit = Image.new("L", (w // 8, h // 8), 0)
        ImageDraw.Draw(lit).ellipse((w // 32, h // 40, w * 3 // 32, h // 10), fill=120)
        win.paste(mix(ground, (255, 240, 210), .5), (0, 0), lit.filter(ImageFilter.GaussianBlur(w // 40)).resize((w, h)))
        k = max(w / im.width, h / im.height) if fit == "cover" else min(w / im.width, h / im.height)
        q = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        win.paste(q, (round((w - q.width) * anchor[0]), round((h - q.height) * anchor[1])), q)
        # an old print: warmer, and paler in the dark parts
        a = np.asarray(win, np.float32)
        a = a * .9 + np.array((26, 21, 14), np.float32) + noise(w, h, 3, seed + 7)[..., None] * 3
        p.paste(Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)), (16, 16))
        if caption:
            Sheet(p).hand(p.width / 2, h + 16 + foot / 2, caption, 32, turn=0, a="m", max_w=w)
        self.lay(p, cx, cy, turn)
        if tape:
            t = math.radians(turn)
            self.tape(cx - math.sin(t) * p.height / 2, cy - math.cos(t) * p.height / 2 + 4, 120, 38, turn - 4, seed)

    def stamp(self, cx, cy, lines, size=44, colour=RED, turn=8, seed=3, much=.12):
        """[line, smaller line ...] in a rubber stamp's frame."""
        tmp = Sheet(Image.new("L", (10, 10)))
        w = round(max(tmp.width(t, size if i == 0 else round(size * .56), "t" if i == 0 else "o", 2)
                      for i, t in enumerate(lines))) + 56
        h = round(size * 1.5 + (len(lines) - 1) * size * .84) + 30
        s = Sheet(Image.new("L", (w, h), 0))
        s.d.rounded_rectangle((3, 3, w - 4, h - 4), 12, outline=255, width=6)
        s.d.rounded_rectangle((13, 13, w - 14, h - 14), 6, outline=255, width=2)
        for i, t in enumerate(lines):
            s.text(w / 2, 20 + size * .72 if i == 0 else 20 + size * (1.05 + .84 * i), t, size if i == 0 else round(size * .56), 255,
                   "t" if i == 0 else "o", "m", 2)
        m = worn(s.im, seed, much).rotate(turn, expand=True, resample=Image.BICUBIC)
        self.im.paste(colour, (round(cx - m.width / 2), round(cy - m.height / 2)), m.point(lambda v: round(v * .88)))

    def patch(self, cx, cy, text, size, colour, w=None, seed=1):
        """A place number on a dab of paint."""
        w = w or round(self.width(text, size, "t")) + 44
        h = round(size * 1.5)
        self.stroke(cx - w / 2, cy - h / 2, w, h, colour, seed, 6)
        light = sum(c * k for c, k in zip(colour, (.3, .59, .11))) > 135
        self.text(cx, cy, text, size, INK if light else CREAM, "t", "m")

    def meter(self, x, y, w, h, part, colour, seed=1):
        self.d.rounded_rectangle((x, y, x + w, y + h), 4, outline=SOFT, width=2, fill=(196, 180, 152))
        if part > 0:
            self.stroke(x - 3, y - 2, max(26, w * part + 6), h + 5, colour, seed, 4)

    def sample(self, x, y, a="r", fill=(190, 178, 158), size=22):
        self.text(x, y, "DRAFT · SAMPLE NAMES AND FIGURES", size, fill, "o", a, 1)


def on_wood(w, h, pw, ph, seed, tone=(217, 201, 173), at=None, turn=0, torn=8):
    """A sheet nailed to boards. -> (card, the sheet to write on, a function that puts it up)"""
    c, s = Sheet(wood(w, h, seed)), Sheet(paper(pw, ph, seed + 10, tone, torn))

    def up():
        c.lay(s.im, *(at or (w / 2, h / 2)), turn, .8, (10, 14))
        return c
    return c, s, up


def dollars(v):
    return f"${v:,.0f}"


# ---- 1. a notice of death ---------------------------------------------------------------------------------------------

def memorial():
    W, H = 1600, 1000
    c, s, up = on_wood(W, H, 1530, 930, 3, (214, 200, 176))
    s.ink(TOWN, 610, 660, 880, .20)
    s.badge(44, 40, 150)
    s.text(222, 84, "BARANGAY TAMBAYAN", 46, INK, "s")
    s.text(222, 136, f"AS READ ON {STATION}, {ON_AIR}", 28, SOFT, gap=2)
    s.stroke(560, 176, 930, 104, (26, 24, 24), 5, 20)
    s.text(1025, 230, "IN LOVING MEMORY OF", 56, CREAM, "t", "m", 8)
    s.text(1025, 368, "BERTO REYES", 138, INK, "t", "m", max_w=890)
    s.hand(1025, 474, "24 days and 6 hours with us", 48, RED, 1.5, "m")
    x0, x1 = 590, 1470
    for i, (a, b) in enumerate((("DIED", "14 Sep 1993, 21:40, Muldraugh"), ("CAUSE", "Bitten on the left arm, infected"),
                                ("WORK", "Carpenter, Sampaguita Street"))):
        y = 546 + i * 56
        s.text(x0, y, a, 30, SOFT, "o", gap=2)
        s.text(x0 + 150, y, b, 35, INK, "s", max_w=x1 - x0 - 150)
        s.rule(x0, y + 28, x1, (164, 146, 120))
    for i, (v, n) in enumerate((("1,842", "zombies went first"), ("71%", "of 214 lives were shorter"))):
        x = x0 + i * 270
        s.text(x, 760, v, 76, INK, "t")
        s.text(x, 822, n, 28, SOFT, max_w=250)
    axe = tool("w_axe")
    s.lay(axe.resize((130, round(130 * axe.height / axe.width)), Image.LANCZOS), 1200, 786, 0, .4)
    s.text(1282, 762, "Fire axe", 40, INK, "s", max_w=190)
    s.text(1282, 814, "1,204 kills, to the end", 27, SOFT, max_w=190)
    up()
    c.photo(art("mem"), 318, 520, 420, 500, 3, (92, 74, 52), anchor=(.62, 1), caption="Berto", seed=4)
    # the black ribbon of a wake
    q = 4
    r = Image.new("RGBA", (120 * q, 190 * q), (0, 0, 0, 0))
    d = ImageDraw.Draw(r)
    for a, b, col, edge in (((92, 178), (38, 62), (18, 17, 18, 255), (58, 54, 54, 255)), ((28, 178), (82, 62), (30, 28, 29, 255), (74, 70, 70, 255))):
        d.line([(v[0] * q, v[1] * q) for v in (a, b)], fill=edge, width=25 * q)
        d.line([(v[0] * q, v[1] * q) for v in (a, b)], fill=col, width=21 * q)
    d.ellipse((26 * q, 8 * q, 94 * q, 84 * q), outline=(74, 70, 70, 255), width=24 * q)
    d.ellipse((28 * q, 10 * q, 92 * q, 82 * q), outline=(24, 23, 24, 255), width=20 * q)
    c.lay(r.resize((108, 171), Image.LANCZOS), 524, 330, -10, .5, (3, 5))
    for x, tall in ((150, 60), (318, 96), (486, 48)):                            # candles on a board under the photo
        base = 930
        g = Image.new("L", (W, H), 0)
        ImageDraw.Draw(g).ellipse((x - 70, base - tall - 90, x + 70, base - tall + 50), fill=190)
        c.im.paste((255, 176, 84), (0, 0), g.filter(ImageFilter.GaussianBlur(34)))
        c.d.rounded_rectangle((x - 20, base - tall, x + 20, base), 5, fill=(236, 220, 186))
        c.d.rounded_rectangle((x - 20, base - tall, x - 9, base), 5, fill=(208, 186, 146))
        c.d.line((x, base - tall, x, base - tall - 10), fill=(40, 28, 20), width=4)
        for k, col in ((1, (255, 170, 60)), (.5, (255, 240, 200))):
            top, low = base - tall - 10 - 46 * k, base - tall - 6
            c.d.polygon((x, top, x + 12 * k, low - 14 * k, x, low, x - 12 * k, low - 14 * k), fill=col)
    c.stamp(1390, 138, ["FAREWELL", "9TH LIFE"], 46, RED, 7)
    c.nail(800, 52)
    c.sample(W - 44, H - 18)
    return c.im


# ---- 2. an announcement -----------------------------------------------------------------------------------------------

def milestone():
    W, H = 1500, 380
    c, s, up = on_wood(W, H, 1440, 326, 7, torn=11)
    s.ink(TOWER, 1236, 14, 128, .55)
    s.stroke(330, 28, 640, 70, RED, 4)
    s.text(370, 63, STATION, 42, CREAM, "t", gap=4)
    s.text(934, 63, ON_AIR, 34, CREAM, "m", "r")
    s.text(340, 162, "MANG KANOR", 72, INK, "t", max_w=420)
    w = s.width("MANG KANOR", 72, "t")
    s.text(362 + w, 166, "put down 25,000 zombies", 48, INK, "s", max_w=900 - w)
    s.rule(340, 216, 1250, (164, 146, 120))
    s.hand(336, 262, "mostly with a shotgun, 3,117 this life", 38, SOFT, .6)
    up()
    c.photo(art("strip"), 190, 192, 210, 210, -4, (104, 88, 54), seed=9)
    c.stamp(1280, 286, ["HORDE BREAKER", "NEW TITLE"], 40, RED, 5)
    c.nail(1462, 40, 10)
    c.sample(W - 40, H - 14, size=19)
    return c.im


# ---- 3. the barangay ID -----------------------------------------------------------------------------------------------

def barangay_id():
    W, H = 1500, 1000
    c, s, up = on_wood(W, H, 1410, 840, 12, (224, 214, 192), (W / 2, 548), -1.2, 1)
    k = BLAZE
    s.ink(TOWN, 520, 520, 860, .14)
    s.im.paste(mix(k, INK, .28), (0, 0, s.w, 132), s.im.getchannel("A").crop((0, 0, s.w, 132)))
    s.badge(34, 8, 122)
    s.text(184, 50, "BARANGAY TAMBAYAN", 50, CREAM, "t", gap=1)
    s.text(184, 102, "RESIDENT'S CARD · CHAPTER V", 29, mix(CREAM, k, .25), gap=3)
    s.text(1370, 50, "No. 0312-0147", 34, CREAM, "m", "r")
    s.text(1370, 100, "BLAZE", 36, CREAM, "t", "r", 3)
    # the holder: a print with the workshop behind them
    room = Image.new("RGB", (430, 600), (70, 92, 98))
    rd = ImageDraw.Draw(room)
    for y in range(0, 430, 46):
        rd.line((0, y, 430, y), fill=(62, 82, 88), width=3)
    rd.rectangle((0, 430, 430, 600), fill=(96, 74, 54))
    for i in range(7):
        rd.line((215 + (i - 3) * 70, 430, 215 + (i - 3) * 150, 600), fill=(78, 60, 44), width=3)
    st = tidy(art("stage"))
    st = st.resize((round(st.width * 560 / st.height), 560), Image.LANCZOS)
    room = room.convert("RGBA")
    room.paste(st, (round(215 - st.width * .5), 30), st)
    s.photo(room, 266, 474, 420, 590, 0, seed=6, tape=False)
    x0, x1 = 530, 1366
    s.text(x0, 176, "NAME", 26, SOFT, gap=2)
    s.text(x0, 226, "TOTOY BAKAL", 68, INK, "t", max_w=520)
    s.text(x0, 294, "KNOWN IN THE BARANGAY AS", 26, SOFT, gap=2)
    s.stroke(x0 - 12, 316, 640, 122, mix(k, INK, .12), 8, 18)
    s.text(x0 + 24, 379, "THE CRAFTSMAN", 86, INK, "t", max_w=560)
    s.hand(x0, 474, "made 250 things by hand", 40, INK, .8)
    s.text(x0 + 520, 478, "19 of 312 have this title", 30, SOFT, max_w=330)
    for i, (n, v) in enumerate((("WORK", "Mechanic"), ("ALIVE", "39 days"), ("BEST TOOL", "Wrench"), ("FACTION", "Sampaguita St."),
                                ("ALSO", "Road Warrior"), ("KILLS, SEASON", "4,906"))):
        x, y = x0 + i % 3 * 286, 540 + i // 3 * 98
        s.text(x, y, n, 25, SOFT, gap=2)
        s.text(x, y + 40, v, 38, INK, "s", max_w=266)
        s.rule(x, y + 68, x + 262, (164, 146, 120))
    s.text(x0, 742, "NEXT TITLE: THE ARTISAN", 28, INK, gap=1)
    s.text(x0 + 560, 742, "612 of 1,000 made", 28, SOFT, a="r")
    s.meter(x0, 766, 560, 24, .612, mix(k, INK, .15), 4)
    s.ink(SEAL, 1168, 670, 160)
    up()
    # the hole and the string it hangs on
    c.d.rounded_rectangle((750, 146, 870, 176), 15, fill=(26, 20, 17))
    for dx in (-1, 1):
        c.d.line((810 + dx * 14, 162, 810 + dx * 120, -10), fill=mix(k, INK, .5), width=24)
        c.d.line((810 + dx * 14, 162, 810 + dx * 120, -10), fill=mix(k, INK, .3), width=10)
    c.d.rounded_rectangle((776, 140, 844, 172), 8, fill=(150, 146, 138))
    c.stamp(1290, 336, ["NEW TITLE", "ON RECORD"], 36, RED, 8, 8)
    c.sample(W - 40, H - 14, size=20)
    return c.im


# ---- 4. a resident's file ---------------------------------------------------------------------------------------------

SKILLS = (
    ("FIGHTING", 12, (("Long blunt", 9), ("Maintenance", 7), ("Axe", 5), ("Short blade", 2))),
    ("BODY", 18, (("Fitness", 8), ("Strength", 8), ("Sprinting", 6), ("Nimble", 5))),
    ("SHOOTING", 41, (("Aiming", 6), ("Reloading", 5))),
    ("LIVING OFF THE LAND", 63, (("First aid", 4), ("Foraging", 4), ("Farming", 3))),
    ("MAKING", 77, (("Carpentry", 5), ("Tailoring", 4), ("Mechanics", 2))))


def resident():
    W, H = 1700, 1330
    k = FLAME
    c = Sheet(wood(W, H, 21))
    # the folder under the papers
    f = Sheet(paper(1640, 1240, 31, (176, 138, 88), 3, 1))
    c.lay(f.im, W / 2, H / 2 + 14, 0, .8)
    tab = Sheet(paper(420, 90, 33, (176, 138, 88), 3, 0))
    tab.text(210, 40, "RESIDENT No. 0147", 32, (70, 48, 26), "m", "m")
    c.lay(tab.im, 260, 40, 0, 0)
    s = Sheet(paper(1090, 1190, 41))
    s.ink(NAMEPLATE, 748, 48, 296)
    s.badge(40, 34, 140)
    s.text(204, 70, "RESIDENT'S RECORD", 50, INK, "s", max_w=520)
    s.text(204, 122, "CHAPTER V · 1 to 26 December", 29, SOFT)
    s.stroke(24, 190, 1040, 110, RED, 6, 20)
    s.text(66, 246, "INDAY CRUZ", 80, CREAM, "t", max_w=520)
    s.text(1010, 246, "Lumberjack · 3rd of 48", 38, CREAM, a="r")
    x0, x1 = 44, 1046
    for i, (n, v, r) in enumerate((("Kills, this season", "12,906", 14), ("Kills, this week", "1,208", 9),
                                   ("Kills, this life", "4,377", None), ("Alive", "41 days 3 h", 9),
                                   ("Time played", "124 h", 10), ("Deaths", "7", None), ("Reputation", "5,140 RP", 9),
                                   ("Wallet", dollars(purses()[21]), 22))):
        x, y = x0 + i % 2 * 516, 344 + i // 2 * 66
        s.text(x, y, n, 31, SOFT)
        s.text(x + (392 if r else 484), y, v, 40, INK, "s", "r")
        if r:
            s.patch(x + 444, y, f"{r}", 30, k if r <= 10 else (176, 164, 144), 76, i + 1)
        s.rule(x, y + 32, x + 486, (164, 146, 120))
    s.text(x0, 624, "SKILLS", 44, INK, "t", gap=2)
    s.text(x1, 626, f"{sum(v for *_, rows in SKILLS for _, v in rows)} levels, 17th of 312", 30, SOFT, a="r")
    s.rule(x0, 656, x1, INK, 4)
    for col, groups in ((0, (SKILLS[0], SKILLS[2], SKILLS[4])), (1, (SKILLS[1], SKILLS[3]))):
        x, y = x0 + col * 516, 684
        for name, place, rows in groups:
            s.text(x, y, name, 27, RED, gap=2)
            s.text(x + 484, y, f"{place}th", 26, SOFT, a="r")
            y += 36
            for j, (n, v) in enumerate(rows):
                s.text(x, y, n, 29, INK)
                s.meter(x + 186, y - 10, 236, 19, v / 10, k if v >= 8 else mix(k, (150, 120, 70), .55), j + v)
                s.text(x + 484, y, str(v), 31, INK, "s", "r")
                y += 35
            y += 10
    y = 1012
    s.text(x0 + 516, y, "TRAITS", 27, RED, gap=2)
    s.hand(x0 + 510, y + 38, "strong, athletic, fast learner,", 28, (40, 74, 44), .5, max_w=500)
    s.hand(x0 + 510, y + 72, "outdoorsy, baseball player", 28, (40, 74, 44), .5, max_w=500)
    s.hand(x0 + 510, y + 106, "smoker, light eater, short sighted", 28, RED, .5, max_w=500)
    s.text(x0, 1152, "Skills, traits and look as last saved, 26 Dec 15:15", 25, SOFT)
    c.lay(s.im, 590, 700, -.6, .6)
    # the look, before a wall with marks for the height
    wall = Image.new("RGBA", (440, 830), (150, 146, 132, 255))
    wd = Sheet(wall)
    for i in range(9):
        y = 60 + i * 86
        wd.d.line((0, y, 440, y), fill=(118, 114, 102, 255), width=3 if i % 2 == 0 else 1)
        if i % 2 == 0:
            wd.text(428, y - 18, f"{190 - i * 20}", 26, (96, 92, 82), "m", "r")
    fig = tidy(art("full"))
    fig = fig.resize((round(fig.width * 742 / fig.height), 742), Image.LANCZOS)
    wall.paste(fig, (200 - fig.width // 2, 74), fig)
    c.photo(wall, 1410, 566, 440, 830, 2, caption="Sampaguita Street", seed=14)
    card = Sheet(paper(430, 250, 51, (228, 216, 190), 4, 0))
    bat = tool("w_bat")
    card.lay(bat.resize((104, round(104 * bat.height / bat.width)), Image.LANCZOS), 80, 84, 0, .4)
    card.text(144, 58, "Baseball bat", 38, INK, "s", max_w=260)
    card.text(144, 104, "2,418 kills this life", 30, SOFT, max_w=260)
    card.rule(26, 146, 404, (164, 146, 120))
    card.text(26, 180, "RESPECTED", 30, INK, "t", gap=1)
    card.text(404, 180, "2,360 RP to Reliable", 26, SOFT, a="r")
    card.meter(26, 202, 378, 22, 5140 / 7500, k, 3)
    c.lay(card.im, 1410, 1164, -2)
    c.tape(1410, 1040, 120, 38, -5, 5)
    c.stamp(1282, 212, ["FLAME", "FIRE RANK"], 38, RED, 9, 6)
    c.sample(W - 40, H - 12, size=20)
    return c.im


# ---- 5. the notice board ------------------------------------------------------------------------------------------------

NAMES = ["Mang Kanor", "Inday Cruz", "Totoy Bakal", "Berto Reyes", "Aling Rosa", "Kuya Jun", "Neneng", "Boy Tapang", "Lola Basyang",
         "Dodong", "Ate Vi", "Pedro P."]
ME = "Inday Cruz"
RICH = ["Aling Rosa", "Mang Kanor", "Boy Tapang", "Totoy Bakal", "Ate Vi", "Kuya Jun", "Neneng", "Pedro P.", "Lola Basyang", "Dodong"]


def board():
    W, H = 1600, 1760
    c = Sheet(wood(W, H, 27))
    head = Sheet(paper(1530, 270, 61, torn=9))
    head.badge(40, 24, 206)
    head.ink(TOWER, 1350, 22, 150, .8)
    head.ink(HANDLINE, 1186, 34, 150, .8)
    head.text(286, 66, "BARANGAY TAMBAYAN · CHAPTER V", 36, INK, "s")
    head.stroke(268, 104, 900, 128, RED, 3, 24)
    head.text(312, 170, "WHO LEADS THE BARANGAY?", 72, CREAM, "t", gap=2, max_w=810)
    c.lay(head.im, W / 2, 158, .4)
    rng = random.Random(7)
    cols = (("PILLARS OF THE BARANGAY", "Reputation, this season", SPARK, 9, lambda v: f"{v:,} RP", 14210, "s1", -1.4),
            ("ZOMBIE PROBLEM? CALL", "Kills, this season", INFERNO, 0, lambda v: f"{v:,}", 41870, "s6", 1.1),
            ("STILL BREATHING", "Longest life", FLAME, 5, lambda v: f"{v} days", 96, "s5", -.8),
            ("DRINKS ARE ON THEM", "Fullest wallet", FUEL, 4, lambda v: f"${v:,}", 48250, "s4", 1.5),
            ("BUSY THIS WEEK", "Kills, 7 days", (222, 118, 48), 6, lambda v: f"{v:,}", 3964, "s3", -1.2),
            ("GO TO SLEEP", "Time played", CINDER, 7, lambda v: f"{v:,} h", 402, "s2", .9))
    for i, (title, what, k, first, show, top, pic, turn) in enumerate(cols):
        s = Sheet(paper(500, 690, 70 + i, mix((219, 204, 177), k, .05)))
        s.stroke(18, 26, 464, 74, mix(k, INK, .1), i + 2, 14)
        light = sum(a * b for a, b in zip(k, (.3, .59, .11))) > 135
        s.text(250, 64, title, 38, INK if light else CREAM, "t", "m", 1, 400)
        s.text(262, 148, what, 28, SOFT, max_w=220)
        s.text(262, 206, NAMES[first], 44, INK, "s", max_w=216)
        s.text(262, 276, show(top), 62, mix(k, INK, .38), "t", max_w=216)
        s.photo(art(pic), 138, 238, 180, 200, -2.5, mix((112, 104, 92), k, .35), seed=i + 3)
        s.patch(58, 344, "1", 42, k, 70, i)
        others = [n for n in NAMES if n not in (NAMES[first], ME)]
        rng.shuffle(others)
        money = purses() if first == 4 else None
        others = RICH[1:] if money else others
        v = top
        for j in range(5):
            v = money[j + 1] if money else round(v * rng.uniform(.8, .95))
            y = 408 + j * 52
            s.text(36, y, str(j + 2), 34, mix(k, INK, .4), "t")
            vw = s.text(464, y, show(v), 32, INK, "s", "r")
            s.text(82, y, others[j], 33, INK, max_w=360 - vw)
            s.rule(36, y + 26, 464, (164, 146, 120))
        s.text(250, 662, f"{rng.randint(196, 312)} residents counted", 25, SOFT, a="m")
        cx, cy = 276 + i % 3 * 524, 662 + i // 3 * 714
        c.lay(s.im, cx, cy, turn)
        c.nail(cx, cy - 326, 11)
    c.sample(W - 40, H - 22)
    c.text(40, H - 22, "As of 26 Dec 2026, 15:15", 26, (190, 178, 158))
    return c.im


# ---- 6. the treasury ----------------------------------------------------------------------------------------------------

def purses(n=312):
    """Sample wallets; every figure on the card is counted from them, as the real one would be."""
    rng = random.Random(11)
    v = [0] * 38 + [round(min(41000, rng.lognormvariate(6.7, 1.45))) for _ in range(n - 38)]
    v = sorted(v, reverse=True)
    v[0] = 48250
    return v


def treasury():
    W, H = 1700, 1240
    v = purses()
    n, total = len(v), sum(v)
    c = Sheet(wood(W, H, 35))
    cover = Sheet(paper(1650, 1170, 81, (74, 44, 34), 3, 0))
    c.lay(cover.im, W / 2, H / 2 - 6, 0, .8)
    left, right = Sheet(paper(806, 1120, 82, (222, 210, 182), 3)), Sheet(paper(806, 1120, 83, (222, 210, 182), 3))
    # the left page: who holds what
    s = left
    for y in range(256, 1090, 62):
        s.rule(30, y, 776, (166, 178, 176))
    for x in (112, 560):
        s.d.line((x, 196, x, 1090), fill=(190, 96, 84), width=2)
    s.badge(34, 26, 118)
    s.text(176, 64, "BARANGAY TREASURY", 48, INK, "s", max_w=590)
    s.text(176, 116, "Whose wallet is the fullest?", 31, SOFT)
    for x, t, a in ((71, "No.", "m"), (134, "Resident", "l"), (760, "In the wallet", "r")):
        s.text(x, 222, t, 29, RED, "o", a)
    for i in range(10):
        y = 288 + i * 62
        s.text(71, y, str(i + 1), 34, INK, "s", "m")
        s.hand(126, y, RICH[i], 38, (34, 48, 92), .4, max_w=410)
        s.text(760, y, dollars(v[i]), 38, INK, "m", "r")
    s.text(71, 907, "...", 34, SOFT, "s", "m")
    s.stroke(24, 942, 758, 56, (240, 208, 92), 9, 10)
    s.text(71, 970, "22", 34, INK, "s", "m")
    s.hand(126, 970, "Inday Cruz (you)", 38, (34, 48, 92), .4, max_w=410)
    s.text(760, 970, dollars(v[21]), 38, INK, "m", "r")
    s.text(134, 1032, f"All {n} wallets", 34, INK, "s")
    s.text(760, 1032, dollars(total), 40, RED, "m", "r")
    s.rule(560, 1058, 776, RED, 3)
    s.rule(560, 1065, 776, RED, 3)
    c.lay(left.im, 442, 614, 0, .5)
    # the right page: how it is spread
    s = right
    s.text(44, 470, "WHAT IS IN A WALLET?", 44, INK, "t", gap=1)
    s.text(762, 472, "residents each", 28, SOFT, a="r")
    steps = (("empty", 0, 0), ("to $250", 1, 250), ("to $1k", 251, 1000), ("to $5k", 1001, 5000), ("to $20k", 5001, 20000), ("more", 20001, 10**9))
    counts = [sum(a <= q <= b for q in v) for _, a, b in steps]
    for i, ((name, *_), q) in enumerate(zip(steps, counts)):                      # one bill = 5 residents
        x, bills = 44 + i * 122, max(1, round(q / 5))
        for b in range(bills):
            y, dx = 716 - b * 11, (b * 7 + i * 3) % 5 - 2
            s.d.rectangle((x + dx, y, x + dx + 106, y + 9), fill=(122, 146, 106), outline=(66, 86, 58))
            s.d.rectangle((x + dx + 44, y, x + dx + 62, y + 9), fill=(206, 190, 150))
        s.text(x + 53, 716 - bills * 11 - 14, str(q), 32, INK, "s", "m")
        s.text(x + 53, 752, name, 27, SOFT, a="m")
    s.rule(44, 730, 762, INK, 3)
    half = sum(1 for q in range(n) if sum(v[:q + 1]) <= total / 2) + 1
    for i, (a, b) in enumerate(((dollars(v[n // 2]), "in the middle wallet"), (str(half), f"residents hold half of it"),
                                ("+$9,310", "more earned than spent, 30 days"))):
        y = 800 + i * 50
        s.text(262, y, a, 40, mix(FUEL, INK, .45), "t", "r")
        s.text(286, y, b, 32, INK, max_w=480)
    c.lay(right.im, 1258, 614, 0, .5)
    c.d.line((850, 60, 850, 1172), fill=(40, 26, 20), width=5)
    lie = art("lie")
    back = Image.new("RGBA", lie.size, (62, 66, 48, 255))
    back.paste(lie, (0, 0), lie)
    c.photo(back, 1254, 266, 620, 300, 1.6, caption="Aling Rosa, resting on the savings", seed=8, anchor=(.5, .2))
    lost = Sheet(paper(560, 170, 91, (236, 214, 120), 5, 0))
    lost.text(28, 48, "MISSING: LOST WALLETS", 42, RED, "t", gap=1)
    lost.text(28, 98, "11 still lie on the ground,", 32, INK, "s")
    lost.text(28, 138, "$2,740 in them. Finders?", 32, INK, "s")
    c.lay(lost.im, 1310, 1096, -2)
    c.tape(1310, 1016, 120, 38, -6, 7)
    c.text(40, H - 18, "BLib2 Economy, 26 Dec 15:15 · wallets only", 25, (190, 178, 158))
    c.sample(W - 40, H - 18, size=20)
    return c.im


CARDS = {"1-memorial": memorial, "2-milestone": milestone, "3-barangay-id": barangay_id, "4-resident-record": resident,
         "5-notice-board": board, "6-treasury": treasury}


def main():
    global ART
    ART, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for name, make in CARDS.items():
        if len(sys.argv) < 4 or any(name.startswith(a) for a in sys.argv[3:]):
            make().convert("RGB").save(out / f"{name}.png", optimize=True)
            print(name)


if __name__ == "__main__":
    main()
