"""The barangay as flat shapes: watchtower, tin roofs, poles and wires, a palm, a jeepney, fiesta bunting.

Every piece stands on `base` (its feet) at `x` (its middle or left, as named) and is `s` high or long. `on` is the
colour of the piece, `off` the colour of what shows through it: windows, gaps, spokes.
"""

import math

import skia

from press import paint


def shape(c, points, fill):
    p = skia.Path()
    p.addPoly([skia.Point(*q) for q in points], True)
    c.c.drawPath(p, paint(fill))


def stroke(c, points, fill, w):
    p = skia.Path()
    p.addPoly([skia.Point(*q) for q in points], False)
    c.c.drawPath(p, paint(fill, line=w, StrokeCap=skia.Paint.kButt_Cap, StrokeJoin=skia.Paint.kMiter_Join))


def tower(c, x, base, s, on, off, lamp=None):
    """The barangay's watchtower, as on the badge."""
    u = s / 100
    deck, w = base - 58 * u, 2.4 * u
    for side in (-1, 1):
        stroke(c, [(x + side * 21 * u, base), (x + side * 13 * u, deck)], on, w * 1.25)
    for k in range(3):                                          # the braces between the legs
        y0, y1 = base - k * 19.3 * u, base - (k + 1) * 19.3 * u
        a, b = (21 - k * 2.67) * u, (21 - (k + 1) * 2.67) * u
        stroke(c, [(x - a, y0), (x + b, y1)], on, w * .6)
        stroke(c, [(x + a, y0), (x - b, y1)], on, w * .6)
        stroke(c, [(x - b, y1), (x + b, y1)], on, w * .8)
    c.box(x - 20 * u, deck - 3 * u, 40 * u, 3.4 * u, on)
    for k in range(9):                                          # the railing
        c.box(x - 19.5 * u + k * 4.72 * u, deck - 12 * u, 1.1 * u, 10 * u, on)
    c.box(x - 20 * u, deck - 13 * u, 40 * u, 1.8 * u, on)
    c.box(x - 12 * u, deck - 27 * u, 24 * u, 25 * u, on)
    c.box(x - 8.5 * u, deck - 24 * u, 17 * u, 9 * u, lamp or off)
    c.box(x - .8 * u, deck - 24 * u, 1.6 * u, 9 * u, on)
    shape(c, [(x - 19 * u, deck - 27 * u), (x - 6 * u, deck - 37 * u), (x + 6 * u, deck - 37 * u), (x + 19 * u, deck - 27 * u)], on)
    c.box(x - .6 * u, deck - 42 * u, 1.2 * u, 6 * u, on)


def house(c, x, base, w, h, on, off, roof=.42, doors=1, lit=()):
    """A gabled house seen from its long side, with the ribs of its tin roof. x: its left wall."""
    wall, eave = h * (1 - roof), w * .06
    c.box(x, base - wall, w, wall, on)
    top = base - h
    shape(c, [(x - eave, base - wall + 1), (x + w * .10, top), (x + w * .90, top), (x + w + eave, base - wall + 1)], on)
    ribs = max(4, int(w / 16))
    for k in range(1, ribs):
        t = k / ribs
        stroke(c, [(x + w * (.10 + .80 * t), top + 3), (x - eave + (w + 2 * eave) * t, base - wall - 2)], off, 1.4)
    n = max(2, int(w / 58))
    size = min(wall * .34, w / n * .46)
    for k in range(n):
        wx = x + w * (k + .5) / n
        if k == n // 2 and doors:
            c.box(wx - size * .42, base - wall * .62, size * .84, wall * .62, off)
        else:
            c.box(wx - size / 2, base - wall * .66, size, size, lit[k % len(lit)] if lit else off)
            c.box(wx - 1.2, base - wall * .66, 2.4, size, on)


def store(c, x, base, w, h, on, off):
    """The sari-sari store: a counter behind bars, under a striped awning."""
    c.box(x, base - h, w, h, on)
    c.box(x - w * .04, base - h - h * .10, w * 1.08, h * .12, on)
    c.box(x + w * .10, base - h * .62, w * .80, h * .30, off)
    for k in range(1, 8):
        c.box(x + w * (.10 + .10 * k) - 1, base - h * .62, 2, h * .30, on)
    y0, y1 = base - h * .84, base - h * .62
    shape(c, [(x + w * .06, y0), (x + w * .94, y0), (x + w * 1.04, y1), (x - w * .04, y1)], on)
    for k in range(0, 10, 2):
        a, b = k / 10, (k + 1) / 10
        shape(c, [(x + w * (.06 + .88 * a), y0), (x + w * (.06 + .88 * b), y0), (x + w * (-.04 + 1.08 * b), y1), (x + w * (-.04 + 1.08 * a), y1)], off)


def pole(c, x, base, s, on):
    """Returns where its wires hang."""
    c.box(x - s * .012, base - s, s * .024, s, on)
    ends = []
    for y, arm in ((.95, .13), (.86, .10)):
        c.box(x - s * arm, base - s * y, s * arm * 2, s * .016, on)
        ends += [(x + s * arm * q, base - s * y - s * .02) for q in (-.9, .9)]
        for px, py in ends[-2:]:
            c.box(px - s * .007, py - s * .004, s * .014, s * .026, on)
    c.c.drawOval(skia.Rect.MakeXYWH(x + s * .008, base - s * .80, s * .055, s * .09), paint(on))       # the transformer
    return ends


def wire(c, a, b, on, sag=.10, w=2.0):
    p = skia.Path()
    p.moveTo(*a)
    p.quadTo((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + abs(b[0] - a[0]) * sag * 2, *b)
    c.c.drawPath(p, paint(on, line=w))


def palm(c, x, base, s, on, lean=.10):
    top = (x + s * lean, base - s * .80)
    p = skia.Path()
    p.moveTo(x - s * .026, base)
    p.quadTo(x + s * lean * .2, base - s * .45, top[0] - s * .012, top[1])
    p.lineTo(top[0] + s * .012, top[1])
    p.quadTo(x + s * lean * .2 + s * .036, base - s * .42, x + s * .026, base)
    c.c.drawPath(p, paint(on))
    for deg, r in ((-168, .30), (-205, .29), (-140, .28), (-108, .23), (-72, .24), (-40, .30), (-12, .31), (25, .28)):
        a = math.radians(deg)
        tip = (top[0] + math.cos(a) * s * r, top[1] + math.sin(a) * s * r * .62 + s * .07)
        mid = ((top[0] + tip[0]) / 2, min(top[1], tip[1]) - s * .055)
        p = skia.Path()
        p.moveTo(*top)
        p.quadTo(*mid, *tip)
        p.quadTo(mid[0], mid[1] + s * .075, *top)
        c.c.drawPath(p, paint(on))


def jeepney(c, x, base, s, on, off):
    """Seen from its side, nose to the right. s: its length."""
    u = s / 100
    y = base - 5 * u
    shape(c, [(x, y), (x, y - 27 * u), (x + 2 * u, y - 30 * u), (x + 69 * u, y - 30 * u), (x + 75 * u, y - 18 * u),
              (x + 95 * u, y - 16.5 * u), (x + 97 * u, y - 14 * u), (x + 97 * u, y)], on)
    c.box(x + 1 * u, y - 33 * u, 68 * u, 1.8 * u, on)                 # the rack on the roof
    for k in range(8):
        c.box(x + (3 + 9 * k) * u, y - 33 * u, 1 * u, 4 * u, on)
    c.box(x + 5 * u, y - 25 * u, 46 * u, 9 * u, off, r=1.5 * u)
    for k in range(1, 5):
        c.box(x + (5 + 9.2 * k) * u - .6 * u, y - 25 * u, 1.2 * u, 9 * u, on)
    shape(c, [(x + 55 * u, y - 25 * u), (x + 66 * u, y - 25 * u), (x + 70 * u, y - 16 * u), (x + 55 * u, y - 16 * u)], off)
    c.box(x + 3 * u, y - 12 * u, 70 * u, 1.4 * u, off)
    c.box(x + 3 * u, y - 8.6 * u, 70 * u, 1.4 * u, off)
    c.box(x + 95 * u, y - 4 * u, 5 * u, 3 * u, on)
    shape(c, [(x + 88 * u, y - 16 * u), (x + 90 * u, y - 21 * u), (x + 91.4 * u, y - 21 * u), (x + 91 * u, y - 16 * u)], on)   # the horse
    for wx in (17, 82):
        c.c.drawCircle(x + wx * u, base - 6.6 * u, 8.6 * u, paint(off))
        c.c.drawCircle(x + wx * u, base - 6.6 * u, 6.8 * u, paint(on))
        c.c.drawCircle(x + wx * u, base - 6.6 * u, 2.4 * u, paint(off))


def skyline(c, base, s, near, far, ground, lamp=None, tower_at=.5, w=1200, jeep=.60):
    """The whole street across a card. s: how high the watchtower stands. near and far: its two tones."""
    for x, ww, h in ((-30, 190, .30), (190, 150, .36), (410, 210, .27), (690, 160, .34), (880, 200, .29), (1090, 170, .37)):
        house(c, x / 1200 * w, base, ww / 1200 * w, s * h, far, far, doors=0)
    palm(c, w * .365, base, s * .62, far)
    palm(c, w * .955, base, s * .70, far, -.08)
    tower(c, w * tower_at, base, s, near, ground, lamp)
    house(c, w * .02, base, w * .17, s * .26, near, ground)
    store(c, w * .225, base, w * .10, s * .20, near, ground)
    house(c, w * .77, base, w * .15, s * .25, near, ground)
    tops = [pole(c, w * q, base, s * .66, near) for q in (.005, .345, .725, 1.03)]
    for a, b in zip(tops, tops[1:]):
        for i in range(4):
            wire(c, a[i], b[i], near, .045 + .012 * i, max(1.4, s * .004))
    c.box(0, base - 1, w, s * .03, near)
    if jeep is not None:
        jeepney(c, w * jeep, base, w * .15, near, ground)


def bunting(c, y, sag, colours, flag=46, w=1200, spans=2, cord="#121212"):
    """Banderitas: fiesta flags on a cord, hanging in `spans` bows from edge to edge."""
    k = 0
    for i in range(spans):
        x0, x1 = w * i / spans, w * (i + 1) / spans

        def at(t):
            return x0 + (x1 - x0) * t, y + 4 * sag * t * (1 - t)
        n = int((x1 - x0) / (flag * 1.22))
        for j in range(n):
            (ax, ay), (bx, by) = at((j + .1) / n), at((j + .9) / n)
            dx, dy = -(by - ay) * .35, flag * 1.05
            shape(c, [(ax, ay), (bx, by), ((ax + bx) / 2 + dx, (ay + by) / 2 + dy)], colours[k % len(colours)])
            k += 1
        stroke(c, [at(t / 40) for t in range(41)], cord, 2.5)
