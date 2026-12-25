"""What the survivor cards are made of: photographed boards and paper (assets/materials, CC0), our own printed art, and
the things that lie on them. numpy and Pillow only.

One light, from the upper left. Ink takes the grain of the paper. Edges are handled, not chewed.
"""

from __future__ import annotations

import math
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

BOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BOT))
from ranks import RANKS  # noqa: E402

FONTS = {"t": "Anton-Regular.ttf", "o": "Oswald.ttf", "m": "IBMPlexMono-Bold.ttf", "s": "RobotoSlab-Bold.ttf", "h": "ReenieBeanie.ttf"}
INK, SOFT, CREAM, RED = (34, 30, 27), (92, 80, 68), (240, 228, 204), (150, 28, 26)
PEN, LINE = (36, 46, 88), (164, 146, 120)
FUEL, SPARK, CINDER, FLAME, BLAZE, INFERNO = (RANKS[i].rgb for i in range(1, 7))
SHEET = (226, 212, 184)


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a[:3], b[:3]))


def light(c):
    return sum(v * k for v, k in zip(c, (.3, .59, .11))) > 135


@lru_cache(maxsize=200)
def font(key, size):
    f = ImageFont.truetype(str(BOT / "assets" / "fonts" / FONTS[key]), size)
    if key == "o":
        f.set_variation_by_name("SemiBold")
    return f


def noise(w, h, grain, seed, wide=1):
    """Smooth random spots, about -1 to 1. wide: how much longer they are than high."""
    rng = np.random.default_rng(seed)
    small = rng.normal(0, 1, (max(2, h // grain + 2), max(2, w // (grain * wide) + 2))).astype(np.float32)
    return np.asarray(Image.fromarray(small, "F").resize((w, h), Image.BICUBIC), np.float32) * .6


@lru_cache(maxsize=12)
def _scan(name, zoom):
    im = Image.open(BOT / "assets" / "materials" / f"{name}.jpg").convert("RGB")
    return np.asarray(im.resize((round(im.width * zoom),) * 2, Image.LANCZOS), np.float32) / 255


def scan(name, w, h, seed=0, zoom=1.0, mean=False):
    """A piece of a photographed surface. mean: grey, its mean brought to 1, to multiply with."""
    a = _scan(name, zoom)
    y, x = np.random.default_rng(seed).integers(0, a.shape[0], 2)
    a = np.roll(a, (-y, -x), (0, 1))
    a = np.tile(a, (h // a.shape[0] + 1, w // a.shape[1] + 1, 1))[:h, :w]
    return a.mean(2) / a.mean() if mean else a


def boards(w, h, seed=1, name="brown_planks_03"):
    """Old boards, lit from the upper left."""
    a = scan(name, w, h, seed, 1.5) ** 1.25 * np.array((1.0, .84, .70), np.float32) * .62
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.hypot((xx - w * .3) / w, (yy - h * .2) / h)
    return Image.fromarray((np.clip(a * (1.18 - .62 * d)[..., None], 0, 1) * 255).astype(np.uint8), "RGB")


def paper(w, h, seed=1, tone=SHEET, wear=1.0, torn=False, crease=.6, grain=1.5):
    """A handled sheet: RGBA. torn: its lower edge was torn off a pad."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    def edge(n, s):                                            # nearly straight, with a few small nicks
        a = noise(n, 4, 150, s)[1] * 1.6 + noise(n, 4, 24, s + 1)[1] * .7
        return 2.5 + wear * (a + 5 * np.clip(noise(n, 4, 17, s + 2)[1] - .95, 0, 1))
    top, bottom, left, right = edge(w, seed), edge(w, seed + 20), edge(h, seed + 40), edge(h, seed + 60)
    if torn:
        bottom = 9 + noise(w, 4, 70, seed + 5)[1] * 6 + noise(w, 4, 11, seed + 6)[1] * 2.6 + noise(w, 4, 3, seed + 7)[1] * 1.2
    inside = np.minimum(np.minimum(xx - left[:, None], w - 1 - xx - right[:, None]), np.minimum(yy - top[None], h - 1 - yy - bottom[None]))
    corner = np.minimum(xx, w - 1 - xx) + np.minimum(yy, h - 1 - yy)
    inside = np.minimum(inside, corner - 5 * wear)
    v = np.array(tone, np.float32) * (1 + (scan("Paper001", w, h, seed, .9, True) - 1) * grain)[..., None]
    if crease:
        big = Image.fromarray(scan("Paper003", 1024, 1024, seed, 1, True).astype(np.float32), "F").resize((w, h), Image.BICUBIC)
        v *= (1 + (np.asarray(big) - 1) * crease)[..., None]
    age = np.exp(-np.maximum(inside, 0) / 38) * .085 * np.clip(1 + noise(w, h, 120, seed + 9), .2, 2)
    v *= 1 - age[..., None] * np.array((.7, 1.0, 1.5), np.float32)
    v += np.exp(-np.abs(inside - 1.2) / .8)[..., None] * 16      # the cut takes the light
    if torn:                                                   # white fibre along the tear
        v += np.exp(-np.maximum(h - 1 - yy - bottom[None], 0) / 2.4)[..., None] * 30
    out = Image.fromarray(np.dstack([np.clip(v, 0, 255), np.clip(inside + .5, 0, 1) * 255]).astype(np.uint8), "RGBA")
    out.info["grain"] = seed
    return out


def paint_stroke(w, h, seed=1, ends=.07):
    """A broad stroke of a flat brush: solid where it presses, bristle marks only where it lands and lifts."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rng = np.random.default_rng(seed)

    def bristles(step, s):
        n = np.random.default_rng(s).normal(0, 1, h // step + 3)
        return np.interp(np.arange(h) / step, np.arange(len(n)), n).astype(np.float32)[:, None]
    e = max(8, min(w * ends, 60))
    start = e * (.32 + .10 * bristles(9, seed) + .07 * bristles(2, seed + 1))
    stop = e * (.62 + .26 * bristles(8, seed + 2) + .20 * bristles(2, seed + 3))
    lean = (yy / h - .5) * rng.uniform(-.25, .25) * h
    side = np.minimum(xx - start - lean, w - 1 - xx - stop - lean)
    top = np.minimum(yy, h - 1 - yy) - 2.2 - noise(w, h, 90, seed + 4) * 1.6 - noise(w, h, 7, seed + 5, 8) * .5
    m = np.clip(np.minimum(side * .5, top) + .5, 0, 1)
    dry = np.clip(1 - np.minimum(xx - start, (w - 1 - xx - stop) * .7) / (e * 1.7), 0, 1)
    m *= np.clip(1.15 - dry * np.clip(.35 + noise(w, h, 2, seed + 6, 60) * 1.9, 0, 1), 0, 1)
    return Image.fromarray((m * np.clip(.965 + noise(w, h, 3, seed + 7, 40) * .05, 0, 1) * 255).astype(np.uint8), "L")


def rubbed(mask, seed, much=.5):
    """A rubber stamp's mask: ink a little thin in places, never holes in the letters."""
    w, h = mask.size
    keep = .90 - much * np.clip(noise(w, h, 90, seed) + .25, 0, 1) - .16 * np.clip(noise(w, h, 2, seed + 1), 0, 1) \
        - .5 * np.clip(noise(w, h, 4, seed + 2) - .85, 0, 1)
    return ImageChops.multiply(mask, Image.fromarray((np.clip(keep, .1, 1) * 255).astype(np.uint8), "L"))


@lru_cache(maxsize=4)
def _poster(name):
    return Image.open(BOT / "assets" / name).convert("RGB")


@lru_cache(maxsize=4)
def _drawn(name):
    return Image.open(BOT / "assets" / "materials" / name).convert("L")


def seal_ink():
    """The registry's seal, as ink alone: RGB to multiply with a sheet."""
    a = np.asarray(_poster("death-certificate.png").crop((1306, 806, 1500, 996)), np.float32) / np.array((178, 163.8, 142.4))
    yy, xx = np.mgrid[0:a.shape[0], 0:a.shape[1]]
    a[np.hypot(xx - 97, yy - 95) > 96] = 1                     # the seal alone, without the corner of the form
    return Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8), "RGB")


class Sheet:
    """A picture to work on."""

    def __init__(self, im):
        self.im, self.d = im, ImageDraw.Draw(im)
        self.w, self.h = im.size

    def width(self, text, size, f="o", gap=0):
        return self.d.textlength(text, font=font(f, size)) + gap * max(0, len(text) - 1)

    def text(self, x, y, text, size, fill=INK, f="o", a="l", gap=0, max_w=None):
        """`y` is the middle of the capitals; a: l, m, r. A long text gets smaller, a very long one is cut. -> the width"""
        text, least = str(text), max(12, round(size * .46))
        while max_w and self.width(text, size, f, gap) > max_w:
            if size > least:
                size -= 1
            else:
                text = text.rstrip(".")[:-1].rstrip() + "..."
        w = self.width(text, size, f, gap)
        x -= {"l": 0, "m": w / 2, "r": w}[a]
        fo = font(f, size)
        top, bottom = fo.getbbox("H", anchor="ls")[1::2]
        base = y - (top + bottom) / 2
        for ch in (text if gap else [text]):
            self.d.text((x, base), ch, font=fo, fill=fill, anchor="ls")
            x += self.d.textlength(ch, font=fo) + gap
        return w

    def hand(self, x, y, text, size, fill=PEN, turn=0, a="l", max_w=None):
        """Written with a pen, a little askew. Word gaps are closed: the font's own are too wide."""
        size, words = round(size * 1.6), str(text).split()

        def long():
            return sum(self.width(t, size, "h") for t in words) + size * .20 * (len(words) - 1)
        while max_w and long() > max_w and size > 14:
            size -= 1
        w = round(long()) + 24
        t = Image.new("L", (w * 2, size * 4), 0)
        d, at, fo = ImageDraw.Draw(t), 24, font("h", size * 2)
        for word in words:
            d.text((at, size * 2), word, font=fo, fill=240, anchor="lm", stroke_width=1, stroke_fill=240)
            at += d.textlength(word, font=fo) + size * .40
        t = t.resize((w, size * 2), Image.LANCZOS).rotate(turn, expand=True, resample=Image.BICUBIC)
        x -= {"l": 10, "m": t.width / 2, "r": t.width}[a]
        self.im.paste(fill, (round(x), round(y - t.height / 2)), t)

    def stroke(self, x, y, w, h, colour, seed=1, ends=.07):
        x, y, w, h = map(round, (x, y, w, h))
        self.im.paste(colour, (x, y), paint_stroke(w, h, seed, ends))

    def rule(self, x0, y, x1, colour=LINE, width=2):
        self.d.line((x0, y, x1, y), fill=colour, width=width)

    def drawn(self, name, x, y, w, fade=.2, box=None, colour=(74, 62, 48)):
        """Our own drawing of the barangay (street.png), printed in one thin ink."""
        im = _drawn(name)
        im = im.crop(box) if box else im
        im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
        self.im.paste(colour, (round(x), round(y)), im.point(lambda v: round(v * fade)))

    def seal(self, x, y, w):
        im = seal_ink()
        im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
        box = (x, y, x + im.width, y + im.height)
        self.im.paste(ImageChops.multiply(self.im.crop(box).convert("RGB"), im), (x, y), self.im.crop(box).getchannel("A"))

    def badge(self, x, y, size):
        im = _poster("reputation-board.png").crop((58, 38, 294, 264)).resize((size, round(size * 226 / 236)), Image.LANCZOS)
        m = Image.new("L", (im.width * 4, im.height * 4), 0)
        ImageDraw.Draw(m).ellipse((8, 8, im.width * 4 - 10, im.height * 4 - 10), fill=255)
        self.im.paste(im, (round(x), round(y)), m.resize(im.size, Image.LANCZOS))

    def lay(self, piece, cx, cy, turn=0, shade=1.0, lift=1.0):
        """Put a sheet, a print or a thing on this one, with the two shadows it throws: close and wide."""
        seed = piece.info.get("grain")
        if seed is not None:                                   # the ink sinks into the paper
            g = 1 + (scan("Paper001", piece.width, piece.height, seed, .9, True) - 1) * 1.6
            a = np.asarray(piece, np.float32).copy()
            a[..., :3] = np.clip(a[..., :3] * g[..., None], 0, 255)
            piece = Image.fromarray(a.astype(np.uint8), "RGBA")
        p = piece.rotate(turn, expand=True, resample=Image.BICUBIC) if turn else piece
        x, y = round(cx - p.width / 2), round(cy - p.height / 2)
        if shade:
            pad = 60
            m = Image.new("L", (p.width + 2 * pad, p.height + 2 * pad), 0)
            m.paste(p.getchannel("A"), (pad, pad))
            for blur, dx, dy, k in ((17 * lift, 7 * lift, 12 * lift, .42), (3.5 * lift, 2 * lift, 3.5 * lift, .46)):
                s = m.filter(ImageFilter.GaussianBlur(blur)).point(lambda v, k=k: round(v * k * shade))
                self.im.paste((10, 6, 3), (round(x - pad + dx), round(y - pad + dy)), s)
        self.im.paste(p, (x, y), p)

    def tape(self, cx, cy, w=130, h=40, turn=0, seed=1):
        """Clear tape gone a little yellow: what is under it shows."""
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        t = np.zeros((h, w, 4), np.float32)
        t[..., :3] = np.array((232, 214, 164)) + (h / 2 - yy)[..., None] * .55
        for q in np.random.default_rng(seed).uniform(.08, .92, 3):
            t[..., :3] += np.exp(-np.abs(xx - w * q - (yy - h / 2) * .1) / 1.1)[..., None] * 14
        t[..., 3] = 150 + 26 * np.exp(-np.minimum(yy, h - 1 - yy) / 2)
        saw = np.abs(np.arange(h) % 7 - 3.5) * .9
        t[..., 3] *= np.clip(np.minimum(xx - saw[:, None], w - 1 - xx - saw[:, None]) + .5, 0, 1)
        self.lay(Image.fromarray(np.clip(t, 0, 255).astype(np.uint8), "RGBA"), cx, cy, turn, .45, .25)

    def pin(self, cx, cy, r=13, colour=(168, 26, 28)):
        """A push pin, seen from above."""
        q, n = 4, r * 2 * 4
        yy, xx = (np.mgrid[0:n, 0:n].astype(np.float32) + .5) / n * 2 - 1
        out = np.zeros((n, n, 4), np.float32)
        for size, up in ((1.0, 0), (.64, .10)):
            d = np.hypot(xx, yy + up) / size
            lit = np.clip(1.25 - np.hypot(xx / size + .40, (yy + up) / size + .46) * .72, .25, 1.35)
            m = d < 1
            out[m, :3] = (np.array(colour, np.float32) * lit[..., None])[m]
            out[m, 3] = 255
        glow = np.exp(-(np.hypot(xx + .25, yy + .36) / .13) ** 2)
        out[..., :3] += glow[..., None] * 170
        im = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGBA").resize((n // q, n // q), Image.LANCZOS)
        self.lay(im, cx, cy, 0, 1.3, .35)

    def photo(self, im, cx, cy, w, h, turn=0, ground=(96, 90, 80), fit="cover", caption=None, tape=True, anchor=(.5, 1), seed=1):
        """A glossy print with a white edge."""
        foot = 60 if caption else 16
        p = paper(w + 32, h + 16 + foot, seed, (240, 236, 226), .25, crease=.12, grain=.5)
        win = Image.new("RGB", (w, h), ground)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        a = np.asarray(win, np.float32) * (1.28 - .62 * np.hypot((xx - w * .4) / w, (yy - h * .3) / h))[..., None]
        win = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
        if im is not None:
            k = max(w / im.width, h / im.height) if fit == "cover" else min(w / im.width, h / im.height)
            q = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
            win.paste(q, (round((w - q.width) * anchor[0]), round((h - q.height) * anchor[1])), q)
        a = np.asarray(win, np.float32) / 255
        a = a * .94 + .035 + np.random.default_rng(seed).normal(0, .011, (h, w, 1))          # film: soft blacks, fine grain
        a += (np.clip(1 - np.abs(xx / w + yy / h * .7 - .42) / .30, 0, 1) * .055)[..., None]  # gloss
        a = np.clip(a, 0, 1) * np.array((1.0, .985, .95))
        p.paste(Image.fromarray((a * 255).astype(np.uint8)), (16, 16))
        ImageDraw.Draw(p).rectangle((15, 15, 16 + w, 16 + h), outline=(70, 62, 52))
        if caption:
            Sheet(p).hand(p.width / 2, h + 16 + foot / 2, caption, 32, a="m", max_w=w)
        p.info.pop("grain", None)
        self.lay(p, cx, cy, turn, 1, .7)
        if tape:
            t = math.radians(turn)
            self.tape(cx - math.sin(t) * p.height / 2, cy - math.cos(t) * p.height / 2 + 4, 120, 38, turn - 3, seed)

    def stamp(self, cx, cy, lines, size=44, colour=RED, turn=8, seed=3, much=.45, max_w=None):
        """[line, smaller line ...] in a rubber stamp's frame."""
        tmp, q = Sheet(Image.new("L", (10, 10))), 2
        w = round(max(tmp.width(t, size if i == 0 else round(size * .56), "t" if i == 0 else "o", 2) for i, t in enumerate(lines))) + 56
        if max_w and w > max_w and size > 16:
            return self.stamp(cx, cy, lines, size - 2, colour, turn, seed, much, max_w)
        h = round(size * 1.5 + (len(lines) - 1) * size * .84) + 30
        s = Sheet(Image.new("L", (w * q, h * q), 0))
        s.d.rounded_rectangle((3 * q, 3 * q, (w - 4) * q, (h - 4) * q), 12 * q, outline=255, width=5 * q)
        s.d.rounded_rectangle((12 * q, 12 * q, (w - 13) * q, (h - 13) * q), 6 * q, outline=255, width=2 * q)
        for i, t in enumerate(lines):
            s.text(w * q / 2, q * (20 + size * .72 if i == 0 else 20 + size * (1.05 + .84 * i)), t, (size if i == 0 else round(size * .56)) * q,
                   255, "t" if i == 0 else "o", "m", 2 * q)
        m = rubbed(s.im.resize((w, h), Image.LANCZOS), seed, much).rotate(turn, expand=True, resample=Image.BICUBIC)
        x, y = round(cx - m.width / 2), round(cy - m.height / 2)
        box = (x, y, x + m.width, y + m.height)
        under = self.im.crop(box).convert("RGB")
        inked = ImageChops.multiply(under, Image.new("RGB", under.size, mix(colour, (255, 90, 80), .15)))
        self.im.paste(Image.composite(Image.blend(inked, Image.new("RGB", under.size, colour), .45), under, m), (x, y))

    def patch(self, cx, cy, text, size, colour, w=None, seed=1):
        """A place number on a dab of paint."""
        w = w or round(self.width(text, size, "t")) + 44
        h = round(size * 1.4)
        self.stroke(cx - w / 2, cy - h / 2, w, h, colour, seed, .16)
        self.text(cx, cy, text, size, INK if light(colour) else CREAM, "t", "m")

    def meter(self, x, y, w, h, part, colour, seed=1):
        """A printed box, filled in with a felt pen."""
        self.d.rectangle((x, y, x + w, y + h), outline=SOFT, width=2)
        if part and part > 0:
            wide = max(8, round((w - 6) * min(1, part)))
            m = np.clip(.90 + noise(wide, h - 5, 3, seed, 14) * .16, 0, 1)
            self.im.paste(colour, (round(x + 3), round(y + 3)), Image.fromarray((m * 255).astype(np.uint8), "L"))

    def ribbon(self, cx, cy, h=170, turn=-10):
        """The black ribbon of a wake: one satin band, crossed under its loop."""
        q, s = 4, h / 170
        n = Image.new("RGBA", (int(130 * s * q), int(180 * s * q)), (0, 0, 0, 0))
        t = np.linspace(0, 1, 160)
        # up the left tail, round the loop, down the right tail
        px = np.interp(t, (0, .30, .38, .5, .62, .70, 1), (100, 54, 38, 65, 92, 76, 30))
        py = np.interp(t, (0, .30, .38, .5, .62, .70, 1), (172, 78, 46, 14, 46, 78, 172))
        k = np.hanning(25) / np.hanning(25).sum()
        px, py = (np.convolve(np.pad(v, 12, mode="edge"), k, "valid") for v in (px, py))
        dx, dy = np.gradient(px), np.gradient(py)
        ln = np.hypot(dx, dy)
        half = 10.5
        nx, ny = -dy / ln * half, dx / ln * half
        d = ImageDraw.Draw(n)
        order = list(range(80, 159)) + list(range(0, 80))
        for i in order:
            sheen = 26 + 58 * abs(math.sin(math.atan2(dy[i], dx[i]) * 1.5 + .5)) ** 4
            quad = [((px[j] + sg * nx[j]) * s * q, (py[j] + sg * ny[j]) * s * q) for j, sg in ((i, 1), (i + 1, 1), (i + 1, -1), (i, -1))]
            d.polygon(quad, fill=(round(sheen), round(sheen * .96), round(sheen), 255))
            for sg in (1, -1):
                d.line([((px[j] + sg * nx[j] * .97) * s * q, (py[j] + sg * ny[j] * .97) * s * q) for j in (i, i + 1)], fill=(12, 11, 13, 255), width=q)
        self.lay(n.resize((n.width // q, n.height // q), Image.LANCZOS), cx, cy, turn, 1, .4)

    def candle(self, x, base, tall, r=21):
        """A lit candle; x: its middle. Its light falls on what is round it."""
        w, h = self.im.size
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        top = base - tall
        a = np.asarray(self.im.convert("RGB"), np.float32)
        glow = np.exp(-(((xx - x) / 120) ** 2 + ((yy - top + 26) / 130) ** 2))[..., None]
        a = a + a * glow * np.array((.13, .05, -.10)) + glow * np.array((20, 9, 0))
        # the wax: round, brighter near the flame, a hollow at the top
        cyl = np.clip(1 - ((xx - x) / r) ** 2, 0, 1) ** .5
        body = (np.abs(xx - x) < r) & (yy > top + 5 * cyl * -1) & (yy < base + 6 * cyl)
        lit = (.62 + .40 * np.clip(cyl - .35 * (xx - x) / r, 0, 1)) * (.86 + .30 * np.exp(-(yy - top) / 26))
        a[body] = (np.array((238, 224, 194), np.float32) * lit[..., None])[body]
        rim = ((xx - x) / r) ** 2 + ((yy - top) / (r * .30)) ** 2 < 1
        a[rim] = np.array((255, 236, 196))
        wick = (np.abs(xx - x) < 1.8) & (yy < top + 1) & (yy > top - 14)
        a[wick] = (52, 34, 24)
        # the flame: a drop, blue at its foot, white in the middle
        v = (top - 5 - yy) / 48
        wide = np.where((v > 0) & (v < 1), 10.5 * np.clip(np.sin(np.pi * np.clip(v, 0, 1) ** .62), 0, 1) ** .9, 0)
        f = np.clip(1 - np.abs(xx - x - 1.5 * np.sin(v * 3)) / np.maximum(wide, .01), 0, 1) * (wide > .2)
        m = np.clip(f * 3, 0, 1)[..., None]
        core = np.clip(f * 1.5 - np.abs(v - .34) * 1.1, 0, 1)[..., None]
        a = a * (1 - m) + m * (np.array((255, 158, 44)) * (1 - core) + np.array((255, 246, 214)) * core)
        self.im.paste(Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)))
        self.d = ImageDraw.Draw(self.im)

    def note(self, x, y, text, a="r", fill=(196, 184, 164), size=22):
        self.text(x, y, text, size, fill, "o", a)


def on_boards(w, h, pw, ph, seed, tone=SHEET, at=None, turn=0, **k):
    """A sheet pinned to boards. -> (card, the sheet to write on, a function that puts it up)"""
    c, s = Sheet(boards(w, h, seed)), Sheet(paper(pw, ph, seed + 10, tone, **k))

    def up():
        c.lay(s.im, *(at or (w / 2, h / 2)), turn, 1, 1.2)
        return c
    return c, s, up
