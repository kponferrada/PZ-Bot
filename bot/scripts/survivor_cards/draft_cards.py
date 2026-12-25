"""The six survivor card drafts, drawn with press.py. Names and figures are samples.

    python draft_cards.py <folder of renders> <out folder> [1 2 ...]

One idea a card: a flat field in one colour with the resident in front of the barangay, then the facts on white.
"""

import random
import sys
from functools import lru_cache
from pathlib import Path

import skia
from PIL import Image, ImageDraw

from barangay import bunting, skyline, tower
from press import AMBER, INK, RED, WHITE, Card, Line

RENDERS = Path(".")
ASSETS = Path(__file__).resolve().parents[2] / "assets"
FLAME, BLAZE, MONEY = "#F0B823", "#1E9DB0", "#0E4A36"
STATION, ON_AIR = "Barangay radio", "98.6 MHz"
M, W = 64, 1200                                       # the margin and the width of every card


@lru_cache(None)
def figure(name, trim=True):
    im = Image.open(RENDERS / f"{name}.png").convert("RGBA")
    return im.crop(im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()) if trim else im


@lru_cache(None)
def badge():
    im = Image.open(ASSETS / "reputation-board.png").convert("RGBA").crop((58, 37, 293, 263)).resize((470, 470), Image.LANCZOS)
    mask = Image.new("L", (1880, 1880))
    ImageDraw.Draw(mask).ellipse((22, 22, 1858, 1858), fill=255)
    im.putalpha(mask.resize((470, 470), Image.LANCZOS))
    return im


def foot(c, note, fill=INK, right="Draft. Names and figures are samples."):
    """Whose card it is and how old its figures are."""
    y = c.h - M - 84
    c.picture(badge(), M, y, w=84, crisp=0)
    c.type(M + 104, y + 16, "Barangay Tambayan", "figure", 30, fill)
    c.type(M + 104, y + 50, note, "label", 26, fill, .72)
    c.type(W - M, y + 50, right, "label", 26, fill, .72, "r")


def stat(c, x, y, value, what, size=72, fill=INK, fit=None):
    k = c.type(x, y, value, "figure", size, fill, fit=fit)
    return c.type(x, k.bottom + 20, what, "label", 30, fill, .74).bottom


def clip(c, x, y, w, h):
    c.c.save()
    c.c.clipRect(skia.Rect.MakeXYWH(x, y, w, h))


def dollars(v):
    return f"${v:,}"


# 1 ------------------------------------------------------------------------------------------------------------------
def memorial():
    """A death: the only card without colour, but for the light in the watchtower."""
    c = Card(W, 1650, "#D9DAD8")
    F = 900
    skyline(c, F, 640, "#B4B7B4", "#C8CAC7", "#D9DAD8", lamp=AMBER, tower_at=.24, jeep=None)
    f = figure("mem")
    w = 800
    c.picture(f, W - w - 10, F - f.height * w / f.width + 6, w=w, grey=True, contrast=1.1)
    c.box(0, F, W, c.h - F, INK)
    c.type(M, M, "In loving memory", "text", 40)
    k = c.type(M - 5, F + 60, "Berto Reyes", "head", 226, WHITE, fit=W - 2 * M)
    c.words(M, k.bottom + 74, "Died on 14 September 1993 in Muldraugh, bitten on the left arm, after 24 days and 6 hours with us.",
            1000, "text", 38, WHITE)
    for i, (n, t) in enumerate((("1,842", "kills in this life"), ("1,204", "of them with a fire axe"), ("9th", "life this season"))):
        stat(c, M + i * 368, 1330, n, t, 66, WHITE)
    foot(c, f"Read out on {STATION}, {ON_AIR}", WHITE)
    return c


# 2 ------------------------------------------------------------------------------------------------------------------
def milestone():
    """A line in the chat: one figure, one face."""
    c = Card(W, 560, RED)
    skyline(c, 548, 400, "#980C14", "#A60F18", RED, tower_at=.52, jeep=.12)
    f = figure("biker")
    w = 500
    c.picture(f, W - w - 24, 560 - f.height * w / f.width + 6, w=w)
    c.type(M, 60, f"{STATION}, {ON_AIR}", "text", 34, WHITE)
    k = c.type(M - 4, 134, "25,000", "head", 250, WHITE)
    c.type(M, k.bottom + 66, "zombies put down by Mang Kanor", "figure", 42, WHITE)
    c.type(M, k.bottom + 122, "New title: Horde Breaker", "text", 34, WHITE)
    return c


# 3 ------------------------------------------------------------------------------------------------------------------
def barangay_id():
    """An identity card: its own shape and corners, and the engraved rosette such cards carry."""
    H = 757                                                  # 85.6 x 54 mm, as every identity card
    c = Card(W, H, None)
    c.c.clipRRect(skia.RRect.MakeRectXY(skia.Rect.MakeWH(W, H), 44, 44), True)
    c.box(0, 0, W, H, "#EAF3F4")
    tower(c, 1010, H + 30, 560, "#D3E7EA", "#EAF3F4")
    c.guilloche(860, 470, 520, 9, BLAZE, .26, lines=26)
    c.guilloche(860, 470, 210, 14, BLAZE, .30, lines=14)
    c.box(0, 0, W, 132, BLAZE)
    c.picture(badge(), M - 14, 20, w=92, crisp=0)
    c.type(M + 100, 38, "Barangay Tambayan", "figure", 40, WHITE)
    c.type(M + 100, 82, "Resident's card, Chapter V", "text", 27, WHITE)
    c.type(W - M, 38, "0312-0147", "figure", 40, WHITE, align="r", table=True)
    c.type(W - M, 82, "Blaze rank", "text", 27, WHITE, align="r")
    px, py, pw, ph = M, 176, 356, 470
    c.box(px, py, pw, ph, "#C9D9DB")
    clip(c, px, py, pw, ph)
    f = figure("mech")
    w = 400
    c.picture(f, px + pw / 2 - w / 2 - 4, py + 26, w=w)
    c.c.restore()
    x = px + pw + 44
    c.type(x, 180, "Name", "label", 27, a=.74)
    c.type(x, 212, "Totoy Bakal", "head", 104)
    c.type(x, 318, "Known in the barangay as", "label", 27, a=.74)
    c.type(x, 350, "The Craftsman", "figure", 60, "#0B6676")
    c.type(x, 408, "For 250 things made by hand. 19 of 312 residents hold it.", "label", 28)
    for i, (t, v) in enumerate((("Work", "Mechanic"), ("Faction", "Sampaguita St."), ("Alive", "39 days"))):
        c.type(x + i * 236, 476, t, "label", 27, a=.74)
        c.type(x + i * 236, 508, v, "figure", 36)
    c.type(x, 578, "Next title: The Artisan", "label", 27, a=.74)
    c.type(W - M, 578, "612 of 1,000 made", "label", 27, a=.74, align="r")
    c.bar(x, 612, W - M - x, 14, .612, BLAZE)
    c.type(M, 692, "Issued 26 December 2026", "label", 26, a=.74)
    c.type(W - M, 692, "Draft. Names and figures are samples.", "label", 26, a=.74, align="r")
    return c


# 4 ------------------------------------------------------------------------------------------------------------------
def resident():
    """One player's file."""
    H, F = 1840, 790
    c = Card(W, H, WHITE)
    c.box(0, 0, W, F, FLAME)
    skyline(c, F - 14, 560, "#D9A312", "#E6AF1B", FLAME, tower_at=.60, jeep=.10)
    f = figure("rock")
    h = 1010
    clip(c, 0, 0, W, F)
    c.picture(f, W - f.width * h / f.height - 30, 44, h=h)
    c.c.restore()
    c.type(M, M, "Resident no. 147", "text", 36)
    k = c.type(M - 6, 146, "Inday", "head", 250)
    k = c.type(M - 6, k.bottom + 44, "Cruz", "head", 250)
    c.type(M, k.bottom + 58, "Lumberjack from Sampaguita Street", "text", 36)
    c.type(M, k.bottom + 108, "Flame rank, Respected in the barangay", "text", 36)
    y = F + 56
    for i, (n, t) in enumerate((("12,906", "kills this season, 14th"), ("1,208", "kills this week, 9th"), ("4,377", "kills this life"),
                                ("41 days", "alive, 9th"), ("124 h", "played, 10th"), ("7", "deaths this season"),
                                ("5,140", "reputation, 9th"), ("$6,642", "in the wallet, 22nd"), ("2,418", "kills with a baseball bat"))):
        stat(c, M + i % 3 * 368, y + i // 3 * 136, n, t, 66)
    y += 428
    c.rule(M, y, W - 2 * M, thick=3)
    y += 38
    for j, rows in enumerate(((("Long blunt", 9), ("Maintenance", 7), ("Aiming", 6), ("Axe", 5), ("Carpentry", 5), ("Tailoring", 4)),
                              (("Fitness", 8), ("Strength", 8), ("Sprinting", 6), ("Nimble", 5), ("First aid", 4), ("Foraging", 4)))):
        for i, (n, v) in enumerate(rows):
            xx, yy = M + j * 564, y + i * 46
            c.type(xx, yy, n, "label", 31)
            for q in range(10):
                c.box(xx + 200 + q * 24, yy + 1, 20, 21, FLAME if q < v else INK, 1 if q < v else .10)
            c.type(xx + 508, yy, v, "figure", 31, align="r", table=True)
    c.type(M, y + 296, "Strong, athletic, outdoorsy, a fast learner. Smokes, eats little, short-sighted.", "text", 30, fit=W - 2 * M)
    foot(c, "As last saved, 26 Dec, 15:15")
    return c


# 5 ------------------------------------------------------------------------------------------------------------------
BOARDS = (("Dodong", "14,210", "reputation", "g1", (("Ate Vi", "13,307"), ("Aling Rosa", "11,074"), ("Totoy Bakal", "9,002"), ("Kuya Jun", "7,766"))),
          ("Mang Kanor", "41,870", "kills this season", "g2", (("Kuya Jun", "33,807"), ("Pedro P.", "28,167"), ("Aling Rosa", "24,886"), ("Ate Vi", "20,406"))),
          ("Kuya Jun", "96 days", "longest life", "g3", (("Dodong", "85"), ("Lola Basyang", "69"), ("Aling Rosa", "56"), ("Pedro P.", "47"))),
          ("Aling Rosa", "$48,250", "fullest wallet", "g4", (("Mang Kanor", "$31,436"), ("Boy Tapang", "$29,177"), ("Totoy Bakal", "$26,074"), ("Ate Vi", "$20,150"))),
          ("Neneng", "3,964", "kills this week", "g5", (("Totoy Bakal", "3,241"), ("Mang Kanor", "2,796"), ("Ate Vi", "2,554"), ("Lola Basyang", "2,101"))),
          ("Boy Tapang", "402 h", "time played", "g6", (("Mang Kanor", "326 h"), ("Pedro P.", "265 h"), ("Kuya Jun", "223 h"), ("Aling Rosa", "202 h"))))


def board():
    """The six leaders, standing together, and who is behind each of them."""
    H, F = 1900, 940
    c = Card(W, H, WHITE)
    c.box(0, 0, W, F, AMBER)
    skyline(c, F - 122, 560, "#D68A0C", "#E5980F", AMBER, lamp="#FFF1CC", tower_at=.5, jeep=None)
    c.box(0, F - 122, W, 122, "#D68A0C")
    bunting(c, -6, 44, (RED, WHITE, BLAZE, MONEY))
    c.type(M - 4, 146, "Who leads the barangay", "head", 136, fit=W - 2 * M)
    c.type(M, 280, "Chapter V, 1 to 26 December", "text", 36)
    order = (4, 2, 0, 1, 3, 5)                              # the tall and the light ones spread out
    base, step = F - 104, 184
    for k, i in sorted(enumerate(order), key=lambda t: -abs(t[0] - 2.5)):
        f = figure(BOARDS[i][3])
        h = 480
        w = f.width * h / f.height
        x = W / 2 + (k - 2.5) * step
        c.ground(x, base - 8, 150)
        c.picture(f, x - w / 2, base - h, h=h)
    for k, i in enumerate(order):
        c.type(W / 2 + (k - 2.5) * step, base + 36, BOARDS[i][0], "figure", 32, align="m", fit=step - 12)
    for i, (who, n, what, _, rest) in enumerate(BOARDS):
        x, y, wide = M + i % 3 * 376, F + 52 + i // 3 * 380, 320
        c.type(x, y, what[0].upper() + what[1:], "label", 30, a=.74)
        k = c.type(x, y + 38, n, "figure", 66)
        c.type(x, k.bottom + 22, who, "figure", 34)
        yy = k.bottom + 68
        c.rule(x, yy, wide)
        for r, (name, v) in enumerate(rest):
            t = yy + 22 + r * 41
            c.type(x, t, r + 2, "label", 29, a=.6)
            c.type(x + 32, t, name, "label", 29)
            c.type(x + wide, t, v, "label", 29, align="r", table=True)
    foot(c, "Counted on 26 Dec, 15:15")
    return c


# 6 ------------------------------------------------------------------------------------------------------------------
def purses(n=312):
    """Sample wallets; every figure on the card is counted from them, as the real one would be."""
    rng = random.Random(11)
    v = sorted([0] * 38 + [round(min(41000, rng.lognormvariate(6.7, 1.45))) for _ in range(n - 38)], reverse=True)
    v[0] = 48250
    return v


def treasury():
    """All the money: the bills themselves, the sum, who holds it."""
    H, F = 1780, 600
    own = purses()
    total, mid = sum(own), own[len(own) // 2]
    half = next(i for i in range(1, len(own)) if sum(own[:i]) * 2 >= total)
    c = Card(W, H, WHITE)
    c.box(0, 0, W, F + 290, MONEY)
    skyline(c, F + 290, 270, "#0A3B2B", "#0C4231", MONEY, tower_at=.86, jeep=.62)
    f = figure("lie", False)
    clip(c, 0, 0, W, F)
    c.picture(f, -16, -96, w=1300)
    c.c.restore()
    c.type(M - 6, F + 48, dollars(total), "head", 190, WHITE)
    c.type(M, F + 222, f"in the wallets of {len(own)} residents. {half} of them hold half of it.", "text", 38, WHITE)
    names = ["Aling Rosa", "Mang Kanor", "Boy Tapang", "Totoy Bakal", "Ate Vi", "Kuya Jun", "Neneng", "Pedro P.", "Lola Basyang", "Dodong"]
    y, wide = F + 344, 500
    c.type(M, y, "Fullest wallets", "figure", 38)
    for i, name in enumerate(names):
        t = y + 66 + i * 45
        c.rule(M, t + 33, wide, "#7FA796", .7, 1.5)
        c.type(M + 32, t, i + 1, "label", 31, a=.6, align="r", table=True)
        c.type(M + 64, t, name, "label", 31)
        c.type(M + wide, t, dollars(own[i]), "label", 31, align="r", table=True)
    for q in (0, 5):                                        # the ledger's red margin
        c.box(M + 44 + q, y + 54, 1.5, 10 * 45, RED, .8)
    t = y + 66 + 10 * 45 + 10
    c.box(M - 14, t - 14, wide + 28, 50, MONEY)
    c.type(M + 32, t, 22, "figure", 31, WHITE, align="r", table=True)
    c.type(M + 64, t, "Inday Cruz, you", "figure", 31, WHITE)
    c.type(M + wide, t, dollars(own[21]), "figure", 31, WHITE, align="r", table=True)
    x, wide = 660, W - M - 660
    c.type(x, y, "What is in a wallet", "figure", 38)
    steps = (("Nothing", 0, 0), ("Up to $250", 1, 250), ("Up to $1,000", 251, 1000), ("Up to $5,000", 1001, 5000), ("Up to $20,000", 5001, 20000), ("More", 20001, 1e9))
    counts = [sum(lo <= v <= hi for v in own) for _, lo, hi in steps]
    for i, ((name, _, _), n) in enumerate(zip(steps, counts)):
        t = y + 66 + i * 45
        c.type(x, t, name, "label", 31)
        c.box(x + 200, t - 2, 200 * n / max(counts), 26, MONEY)
        c.type(x + 200 + 200 * n / max(counts) + 14, t, n, "label", 31)
    c.words(x, y + 366, f"The middle wallet holds {dollars(mid)}. In 30 days the barangay earned $9,310 more than it spent. "
            "11 lost wallets still lie on the ground, with $2,740 in them.", wide, "text", 31)
    foot(c, "BLib2 Economy, 26 Dec, 15:15")
    return c


CARDS = {"1-memorial": memorial, "2-milestone": milestone, "3-barangay-id": barangay_id, "4-resident-record": resident,
         "5-notice-board": board, "6-treasury": treasury}


def main():
    global RENDERS
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    RENDERS, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for name, draw in CARDS.items():
        if len(sys.argv) == 3 or name[0] in sys.argv[3:]:
            draw().image().save(out / f"{name}.png", optimize=True)
            print(name)


if __name__ == "__main__":
    main()
