"""lb_draw.py: paint a leaderboard panel (`lb_boards.Panel`) as a picture. Pillow only, no Discord.

The look is the PZ Tambayan reputation poster of `rep_board.py`: its head, the red strip, the paint colours of the five
fire ranks. Every text is shrunk, then cut, to its place, so long names never run into a figure. Drawing takes some
100 ms: call `render` off the event loop, one at a time (the VPS is small).
"""

from __future__ import annotations

import datetime
import io
import unicodedata
from functools import lru_cache
from typing import Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

import rep_board
from lb_boards import Panel, Row

W, M = 1200, 40
INK, CREAM, DIM, RED = (24, 21, 19), (238, 226, 203), (168, 156, 138), (172, 38, 32)
ROW, ROW2, TRACK, GREY = (38, 34, 31), (46, 41, 37), (70, 63, 56), (120, 112, 100)
GOLD, AMBER = (236, 186, 52), (232, 150, 58)

# The head of the poster art, whole: the red strip starts under the logo.
_HEAD_BOX = (20, 22, 1004, 266)
_HEAD_H = 298
_STRIP = (296, 384)
_TOP = 450                         # where the rows or cells start

_ANTON, _OSWALD = rep_board._ANTON, rep_board._OSWALD
_NOTO = rep_board._FONTS / "NotoSans-Bold.ttf"


@lru_cache(maxsize=1)
def _head() -> Image.Image:
    with Image.open(rep_board._TEMPLATE) as art:
        return art.convert("RGB").crop(_HEAD_BOX).resize((W, _HEAD_H), Image.LANCZOS)


# ---- text ---------------------------------------------------------------------------

@lru_cache(maxsize=96)
def _font(path, size: int, variation: str = "") -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(path), size)
    if variation:
        font.set_variation_by_name(variation)
    return font


@lru_cache(maxsize=4096)
def _has(path, ch: str) -> bool:
    """The font has its own drawing for this character (not the empty box)."""
    if ch.isspace():
        return True
    font = _font(path, 20)
    glyph, box = font.getmask(ch), font.getmask("\U0010fffd")
    return glyph.size != box.size or bytes(glyph) != bytes(box)


def drawable(text: str, path=_OSWALD) -> list:
    """The text as [(font, part)]: characters the poster font lacks come from Noto Sans; what neither has is left out,
    or a "?" for a letter."""
    kept = []
    for ch in unicodedata.normalize("NFC", text):
        use = next((p for p in (path, _NOTO) if _has(p, ch)), None)
        if use is None:
            if not ch.isalnum():
                continue
            use, ch = path, "?"
        if kept and kept[-1][1] == " " and ch in " ,":
            kept.pop()                          # the space before something left out
        kept.append((use, ch))
    parts = []
    for use, ch in kept:
        if parts and parts[-1][0] == use:
            parts[-1][1] += ch
        else:
            parts.append([use, ch])
    if parts:
        parts[-1][1] = parts[-1][1].rstrip()
    return [tuple(p) for p in parts if p[1]]


class Pen:
    """Text on a picture: one line, inside a width."""

    def __init__(self, image: Image.Image):
        self.image, self.d = image, ImageDraw.Draw(image)

    def _fonts(self, parts, size, variation):
        return [(_font(p, size if p != _NOTO else round(size * 0.86), variation if p == _OSWALD else ""), t)
                for p, t in parts]

    def _width(self, runs) -> float:
        return sum(self.d.textlength(t, font=f) for f, t in runs)

    def text(self, x, y, text: str, size: int, fill=CREAM, anchor: str = "l", max_w: Optional[int] = None,
             least: int = 0, style: str = "Medium", path=_OSWALD) -> float:
        """Draw at the vertical middle `y`; `anchor` l, m or r. -> the width it took."""
        parts = drawable(text, path)
        if not parts:
            return 0
        runs = self._fonts(parts, size, style)
        width = self._width(runs)
        if max_w is not None and width > max_w:
            small = max(least or round(size * 0.62), min(size - 1, int(size * max_w / width)))
            runs = self._fonts(parts, small, style)
            while self._width(runs) > max_w and small > (least or round(size * 0.62)):
                small -= 1
                runs = self._fonts(parts, small, style)
            if self._width(runs) > max_w:
                runs = self._cut(runs, max_w)
            width = self._width(runs)
        x -= {"l": 0, "m": width / 2, "r": width}[anchor]
        # one baseline for every font of the line, from the height of the first one's capitals
        font = runs[0][0]
        top, bottom = font.getbbox("H", anchor="ls")[1::2]
        base = y - (top + bottom) / 2
        for f, t in runs:
            self.d.text((x, base), t, font=f, fill=fill, anchor="ls")
            x += self.d.textlength(t, font=f)
        return width

    def _cut(self, runs, max_w):
        runs = [list(r) for r in runs]
        while runs:
            font, text = runs[-1]
            text = text[:-1].rstrip()
            if text:
                runs[-1][1] = text
                if self._width(runs) + self.d.textlength("…", font=font) <= max_w:
                    runs[-1][1] = text + "…"
                    break
            else:
                runs.pop()
        return runs

    def box(self, x, y, w, h, fill, radius=8, outline=None, width=0):
        self.d.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius, fill=fill, outline=outline, width=width)


def _colour(place: int) -> tuple:
    return rep_board.place_colour(place) if 1 <= place <= 5 else GREY


def _on(colour) -> tuple:
    """A text colour that can be read on `colour`."""
    r, g, b = colour
    return INK if 0.299 * r + 0.587 * g + 0.114 * b > 135 else CREAM


# ---- faces ----------------------------------------------------------------------------

@lru_cache(maxsize=8)
def _round(size: int) -> Image.Image:
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    return mask.resize((size, size), Image.LANCZOS)


def _face(pen: Pen, x: int, y: int, r: int, colour, name: str, avatar: Optional[bytes]) -> None:
    """The Discord picture of a linked player, else the first letter of the name, in a ring."""
    size = r * 2
    disc = Image.new("RGB", (size, size), colour)
    pen.image.paste(disc, (x - r, y - r), _round(size))
    inner, picture = size - 6, None
    if avatar:
        try:
            with Image.open(io.BytesIO(avatar)) as raw:
                raw.seek(0)
                picture = ImageOps.fit(raw.convert("RGB"), (inner, inner), Image.LANCZOS)
        except Exception:                 # an avatar that cannot be read is no reason to lose the panel
            picture = None
    if picture is None:
        picture = Image.new("RGB", (inner, inner), tuple(c // 2 for c in colour))
    pen.image.paste(picture, (x - r + 3, y - r + 3), _round(inner))
    if not avatar or picture.getextrema() == tuple((c // 2, c // 2) for c in colour):
        letter = next((c for c in name if c.isalnum()), "?").upper()
        pen.text(x, y, letter, int(r * 1.05), CREAM, "m", style="Bold")


# ---- the parts of a panel ----------------------------------------------------------------

def _start(panel: Panel, height: int, avatar: Optional[bytes], face: bool) -> tuple:
    image = Image.new("RGB", (W, height), INK)
    image.paste(_head(), (0, 0))
    pen = Pen(image)
    y0, y1 = _STRIP
    pen.d.rectangle((0, y0, W, y1), fill=RED)
    x, middle = M, (y0 + y1) // 2
    if face:
        _face(pen, M + 34, middle, 34, CREAM if avatar else GREY, panel.title, avatar)
        x += 90
    title = panel.title if panel.kind in ("card", "lives", "weeks") else panel.title.upper()
    pen.text(x, middle, title, 54, max_w=W - M - x, least=26, path=_ANTON)
    right = pen.text(W - M, 416, panel.right, 26, DIM, "r", 560, 18, "Regular") if panel.right else 0
    pen.text(M, 416, panel.left, 30, max_w=int(W - 2 * M - right - 30), least=20)
    return image, pen


def _foot_height(panel: Panel) -> int:
    return 92 if panel.note else 56


def _foot(panel: Panel, pen: Pen, height: int) -> None:
    if panel.note:
        pen.text(M, height - 64, panel.note, 22, DIM, max_w=W - 2 * M, style="Regular")
    pages = f"Page {panel.page + 1} of {panel.pages}    " if panel.pages > 1 else ""
    right = pen.text(W - M, height - 28, f"{pages}Barangay Tales numbers", 22, DIM, "r", style="Regular")
    pen.text(M, height - 28, panel.as_of or "Nothing copied from the server yet", 22, AMBER if panel.old else DIM,
             max_w=int(W - 2 * M - right - 30), style="Regular")


_PITCH = 67


def _place(pen: Pen, x: int, y: int, h: int, place: int, ranked: bool = True) -> tuple:
    colour = _colour(place) if ranked else GREY
    pen.box(x, y, 64, h, colour)
    pen.text(x + 32, y + h // 2, str(place), 32, _on(colour), "m", 54, 14, path=_ANTON)
    return colour


def _row(pen: Pen, row: Row, i: int, y: int, kind: str, top: float, avatars: dict) -> None:
    bars = faces = kind == "board"
    h, middle = 60, y + 30
    pen.box(M, y, W - 2 * M, h, ROW if i % 2 else ROW2, outline=GOLD if row.mark else None, width=3 if row.mark else 0)
    colour = _place(pen, M, y, h, row.place, kind != "lives")
    x = M + 80
    if faces:
        _face(pen, M + 104, middle, 23, colour, row.name, avatars.get(row.login))
        x = M + 146
    value = pen.text(W - M - 20, middle, row.text, 30, anchor="r", max_w=170 if bars else 220, least=18, path=_ANTON)
    end = 620 if bars else int(W - M - 20 - value - 24)
    split = M + 400
    pen.text(x, middle, row.name, 31, max_w=(split - 16 if row.sub else end) - x, least=19, style="SemiBold")
    if row.sub:
        pen.text(split, middle, row.sub, 24, DIM, max_w=end - split, least=17, style="Regular")
    if bars:
        length = 320 * max(0.0, min(1.0, row.value / top)) if top > 0 else 0
        pen.box(640, y + 22, 320, 16, TRACK)
        if length >= 1:
            pen.box(640, y + 22, max(16, int(length)), 16, colour)


def _empty(pen: Pen, text: str, y: int, h: int) -> None:
    pen.box(M, y, W - 2 * M, h, ROW2, 10)
    pen.text(W // 2, y + h // 2, text, 32, DIM, "m", W - 2 * M - 60, 20)


def _rows(panel: Panel, avatars: dict) -> Image.Image:
    body = _PITCH * len(panel.rows) if panel.rows else 200
    height = _TOP + body + 14 + _foot_height(panel)
    person = panel.kind != "board"
    image, pen = _start(panel, height, avatars.get(panel.login), person)
    if not panel.rows:
        _empty(pen, panel.empty or "Nobody is on this board yet.", _TOP, 190)
    # the bars are measured against the first place, also on the later pages
    top = panel.top or max((r.value for r in panel.rows), default=0)
    for i, row in enumerate(panel.rows):
        _row(pen, row, i, _TOP + i * _PITCH, panel.kind, top, avatars)
    _foot(panel, pen, height)
    return image


def _all(panel: Panel, _avatars: dict) -> Image.Image:
    body = 200 if panel.empty else 138 * -(-len(panel.cells) // 3)
    height = _TOP + body + _foot_height(panel)
    image, pen = _start(panel, height, None, False)
    if panel.empty:
        _empty(pen, panel.empty, _TOP, 190)
    else:
        for i, cell in enumerate(panel.cells):
            x, y = M + (i % 3) * 379, _TOP + (i // 3) * 138
            pen.box(x, y, 362, 124, ROW2, 10)
            pen.d.rectangle((x, y + 12, x + 5, y + 111), fill=_colour(i // 3 + 1) if cell.name else TRACK)
            used = pen.text(x + 344, y + 30, cell.text, 26, GOLD, "r", 170, 17, path=_ANTON) if cell.name else 0
            pen.text(x + 24, y + 30, cell.label, 24, DIM, max_w=int(320 - used - (16 if used else 0)), least=16,
                     style="Regular")
            pen.text(x + 24, y + 82, cell.name or "Nobody yet", 33 if cell.name else 26, CREAM if cell.name else GREY,
                     max_w=320, least=19, style="SemiBold" if cell.name else "Regular")
    _foot(panel, pen, height)
    return image


def _day(day: datetime.date) -> str:
    return f"{day.day} {day:%b}"


def _card(panel: Panel, avatars: dict) -> Image.Image:
    rows = -(-len(panel.cells) // 4)
    graph = _TOP + rows * 140 + 8
    height = graph + 262 + _foot_height(panel)
    image, pen = _start(panel, height, avatars.get(panel.login), True)
    for i, cell in enumerate(panel.cells):
        x, y = M + (i % 4) * 284, _TOP + (i // 4) * 140
        pen.box(x, y, 268, 126, ROW2, 10)
        if cell.place:
            colour = _colour(cell.place) if cell.place <= 5 else (84, 76, 68)
            pen.box(x + 196, y + 12, 60, 34, colour)
            pen.text(x + 226, y + 29, f"#{cell.place}", 22, _on(colour), "m", 54, 12, "Bold")
        pen.text(x + 18, y + 30, cell.label, 24, DIM, max_w=172 if cell.place else 232, least=16, style="Regular")
        pen.text(x + 18, y + 82, cell.text, 36, max_w=232, least=18, path=_ANTON)
    note = pen.text(W - M, graph + 18, panel.bars_note, 24, DIM, "r", 420, 16, "Regular")
    pen.text(M, graph + 18, panel.bars_title, 28, max_w=int(W - 2 * M - note - 30), least=18)
    base, tall = graph + 218, 170
    best = max((v for _d, v in panel.bars), default=0)
    if panel.bars:
        step = (W - 2 * M) / len(panel.bars)
        gap = min(11, step * 0.25) if step >= 4 else 0
        first_best = next((i for i, (_d, v) in enumerate(panel.bars) if v == best), -1)
        for i, (_d, value) in enumerate(panel.bars):
            if value > 0:
                x = M + i * step
                pen.d.rectangle((x, base - max(3, round(tall * value / best)), max(x, x + step - gap - 1), base - 1),
                                fill=GOLD if i == first_best else RED)
        pen.text(M, base + 20, _day(panel.bars[0][0]), 20, DIM, style="Regular")
        if len(panel.bars) > 1:
            pen.text(W - M, base + 20, _day(panel.bars[-1][0]), 20, DIM, "r", style="Regular")
    pen.d.line((M, base, W - M, base), fill=DIM, width=2)
    _foot(panel, pen, height)
    return image


def _winners(panel: Panel, avatars: dict) -> Image.Image:
    most = max((len(rows) for _h, rows in panel.sections), default=0)
    height = _TOP + 44 + max(1, most) * 96 + 6 + _foot_height(panel)
    image, pen = _start(panel, height, None, False)
    wide = 552
    for column, (heading, rows) in enumerate(panel.sections):
        left = M + column * (W - 2 * M - wide)
        pen.text(left, _TOP + 12, heading, 28)
        if not rows:
            pen.box(left, _TOP + 44, wide, 86, ROW2)
            pen.text(left + wide // 2, _TOP + 87, "Nobody this week", 26, DIM, "m", style="Regular")
        for i, row in enumerate(rows):
            y = _TOP + 44 + i * 96
            pen.box(left, y, wide, 86, ROW if i % 2 else ROW2)
            colour = _place(pen, left, y, 86, row.place)
            _face(pen, left + 108, y + 43, 28, colour, row.name, avatars.get(row.login))
            used = pen.text(left + wide - 16, y + 43, row.text, 25, anchor="r", max_w=150, least=16, path=_ANTON)
            room = int(wide - 150 - 16 - used - 16)
            middle = y + (28 if row.sub else 43)
            pen.text(left + 150, middle, row.name, 29, max_w=room, least=18, style="SemiBold")
            if row.sub:
                pen.text(left + 150, y + 62, row.sub, 22, GOLD, max_w=room, least=15, style="Regular")
    _foot(panel, pen, height)
    return image


_DRAW = {"all": _all, "board": _rows, "lives": _rows, "weeks": _rows, "card": _card, "winners": _winners}


def draw(panel: Panel, avatars: Optional[dict] = None) -> Image.Image:
    """`avatars`: {login name: the bytes of the linked member's Discord picture}."""
    return _DRAW[panel.kind](panel, avatars or {})


def render(panel: Panel, avatars: Optional[dict] = None) -> bytes:
    out = io.BytesIO()
    draw(panel, avatars).save(out, "JPEG", quality=90, subsampling=0, optimize=False)
    return out.getvalue()
