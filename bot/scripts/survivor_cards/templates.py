"""The six survivor cards as templates: a record from the game and pictures from the renderer go in, a card comes out.

    draw("resident", record, shots)      -> RGB picture

record: plain values (numbers, names, short texts); every field may be missing. shots: {name: RGBA picture} as listed in
SHOTS, each made by look_render from the player's look; a missing one leaves an empty print. Wording lives here, figures
never do. How old the figures are ("as_of") stands on every card.
"""

from __future__ import annotations

from PIL import Image, ImageDraw

from materials import (BLAZE, CREAM, FLAME, FUEL, INFERNO, CINDER, INK, LINE, PEN, RANKS, RED, SHEET, SOFT, SPARK, Sheet, boards,
                       light, mix, on_boards, paper)

STATION, ON_AIR = "Barangay radio", "98.6 MHz"           # as Barangay Siege's calls name it (BSiege/Text.lua, radio)
GREEN = (40, 74, 44)

# What the renderer is asked for: size, and how the camera stands. "prop" is a thing alone: the best weapon.
SHOTS = {
    "portrait": dict(size=(860, 865), view="bust", yaw=22, light="warm"),
    "face": dict(size=(420, 420), view="bust", yaw=25),
    "figure": dict(size=(800, 1200), yaw=22),
    "leader": dict(size=(360, 432), view="bust", yaw=20),
    "resting": dict(size=(1500, 900), yaw=75, pitch=58, anim="Bob_Deadbody_OnBack", light="warm"),
    "prop": dict(size=(420, 420), yaw=90, pitch=0),
}


# ---- figures into words ---------------------------------------------------------------------------------------------

def num(v, unit=""):
    return "none yet" if v is None else f"{v:,}{unit}"


def money(v):
    """None: the player or the game keeps it private. A text stands as it is."""
    return "hidden" if v is None else v if isinstance(v, str) else f"${v:,.0f}"


def nth(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def span(hours):
    d, h = divmod(int(hours), 24)
    return " and ".join(p for p in (d and plural(d, "day"), h and plural(h, "hour")) if p) or "less than an hour"


def lines(words, wide=27):
    """A list written out, a few words to a line."""
    out = [""]
    for i, t in enumerate(words):
        out[-1] += (" " if out[-1] else "") + t.lower() + ("," if i < len(words) - 1 else "")
        if len(out[-1]) > wide and i < len(words) - 1:
            out.append("")
    return out if words else []


def tidy(im):
    box = im and im.getchannel("A").getbbox()
    return im.crop(box) if box else None


def tool(im):
    """A weapon, lying across its place."""
    im = tidy(im)
    return tidy(im.rotate(-45, expand=True, resample=Image.BICUBIC)) if im else None


def put_tool(s, im, wide, cx, cy):
    im = tool(im)
    if im:
        k = min(wide / im.width, wide * 1.1 / im.height)
        s.lay(im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS), cx, cy, 0, .9, .4)


def foot(c, d, left=None):
    if left or d.get("as_of"):
        c.note(40, c.h - 20, left or f"As of {d['as_of']}", "l")
    if d.get("sample"):
        c.note(c.w - 40, c.h - 20, "Draft. Sample names and figures.")


# ---- 1. a notice of death ---------------------------------------------------------------------------------------------

def memorial(d, shots):
    W, H = 1600, 1000
    c, s, up = on_boards(W, H, 1530, 926, 3)
    s.drawn("street.png", 560, 626, 966, .17)
    s.badge(44, 40, 150)
    s.text(222, 86, "BARANGAY TAMBAYAN", 46, INK, "s")
    s.text(222, 138, f"As read on {STATION}, {ON_AIR}", 31, SOFT)
    s.stroke(556, 176, 936, 104, (30, 27, 26), 5)
    s.text(1022, 229, "IN LOVING MEMORY OF", 58, CREAM, "t", "m", 3)
    s.text(1025, 368, str(d["name"]).upper(), 138, INK, "t", "m", max_w=890)
    s.hand(1025, 474, f"{span(d['hours'])} with us" if d.get("hours") is not None else "gone, not forgotten", 50, RED, 1.2, "m", 860)
    x0, x1 = 590, 1470
    rows = (("Died", ", ".join(t for t in (d.get("died"), d.get("place")) if t)), ("Cause", d.get("cause")),
            ("Work", ", ".join(t for t in (d.get("work"), d.get("faction")) if t)))
    for i, (a, b) in enumerate(rows):
        y = 546 + i * 56
        s.text(x0, y, a, 32, SOFT)
        s.text(x0 + 130, y, b or "not known", 35, INK if b else SOFT, "s", max_w=x1 - x0 - 130)
        s.rule(x0, y + 28, x1)
    s.text(x0, 760, num(d.get("kills") or 0), 76, INK, "t", max_w=240)
    s.text(x0, 822, "zombies went first", 29, SOFT, max_w=250)
    if d.get("longer_than") is not None and d.get("lives"):
        s.text(x0 + 270, 760, f"{d['longer_than']}%", 76, INK, "t")
        s.text(x0 + 270, 822, f"of {plural(d['lives'], 'life', 'lives')} were shorter", 29, SOFT, max_w=280)
    if d.get("weapon"):
        put_tool(s, shots.get("prop"), 128, 1204, 786)
        s.text(1282, 762, d["weapon"], 40, INK, "s", max_w=200)
        s.text(1282, 814, f"{num(d.get('weapon_kills') or 0)} kills, to the end", 28, SOFT, max_w=200)
    up()
    c.photo(shots.get("portrait"), 318, 508, 420, 500, 3, (112, 94, 70), anchor=(.62, 1), caption=str(d["name"]).split()[0], seed=4, tape=False)
    c.pin(330, 236, 12, (60, 58, 56))
    c.ribbon(520, 330, 172, -9)
    for x, tall in ((150, 58), (318, 92), (486, 44)):
        c.candle(x, 926, tall)
    if d.get("life"):
        c.stamp(1392, 134, ["FAREWELL", f"{nth(d['life'])} life"], 46, RED, 6)
    c.pin(800, 52)
    foot(c, d)
    return c.im


# ---- 2. an announcement -----------------------------------------------------------------------------------------------

def milestone(d, shots):
    W, H = 1500, 400
    c, s, up = on_boards(W, H, 1440, 336, 7, torn=True)
    s.drawn("street.png", 760, 116, 720, .15)
    s.stroke(326, 26, 680, 72, RED, 4)
    s.text(368, 62, STATION.upper(), 42, CREAM, "t", gap=2)
    s.text(924, 62, ON_AIR, 34, CREAM, "o", "r")
    w = s.text(340, 160, str(d["name"]).upper(), 74, INK, "t", max_w=430)
    s.text(362 + w, 164, d["did"], 48, INK, "s", max_w=900 - w)
    s.rule(340, 214, 1080)
    if d.get("more"):
        s.hand(338, 264, d["more"], 42, PEN, .4, max_w=740)
    up()
    c.photo(shots.get("face"), 190, 196, 210, 210, -3, (138, 116, 78), seed=9)
    if d.get("title"):
        c.stamp(1282, 282, [str(d["title"]).upper(), "New title"], 40, RED, 4, max_w=310)
    c.pin(1444, 52, 11)
    foot(c, d)
    return c.im


# ---- 3. the barangay ID -----------------------------------------------------------------------------------------------

def barangay_id(d, shots):
    W, H = 1500, 1000
    rank = RANKS.get(d.get("rank") or 0, RANKS[0])
    k = rank.rgb
    ink = INK if light(mix(k, INK, .28)) else CREAM
    c, s, up = on_boards(W, H, 1410, 840, 12, (232, 224, 204), (W / 2, 540), -.8, wear=.35, crease=.35)
    s.drawn("street.png", 500, 440, 1010, .13)
    s.im.paste(mix(k, INK, .28), (0, 0, s.w, 132), s.im.getchannel("A").crop((0, 0, s.w, 132)))
    s.badge(34, 8, 122)
    s.text(184, 50, "BARANGAY TAMBAYAN", 50, ink, "t", gap=1)
    s.text(184, 102, "Resident's card" + (f", {d['season']}" if d.get("season") else ""), 32, ink)
    if d.get("number"):
        s.text(1370, 50, f"No. {d['number']}", 36, ink, "s", "r")
    s.text(1370, 100, rank.name.upper() if d.get("rank") else "NEW RESIDENT", 36, ink, "t", "r", 1)
    # the holder, before the wall of the workshop
    room = Image.new("RGB", (430, 600), (84, 106, 110))
    rd = ImageDraw.Draw(room)
    for y in range(0, 430, 46):
        rd.line((0, y, 430, y), fill=(68, 88, 93), width=3)
        rd.line((0, y + 3, 430, y + 3), fill=(98, 120, 124), width=1)
    rd.rectangle((0, 430, 430, 600), fill=(110, 86, 62))
    for i in range(7):
        rd.line((215 + (i - 3) * 70, 430, 215 + (i - 3) * 150, 600), fill=(84, 64, 46), width=3)
    room, st = Sheet(room), tidy(shots.get("figure"))
    if st:
        q = min(556 / st.height, 420 / st.width)
        st = st.resize((round(st.width * q), round(st.height * q)), Image.LANCZOS)
        room.lay(st, 215, 590 - st.height / 2, 0, .8, .5)
    s.photo(room.im.convert("RGBA"), 266, 474, 420, 590, 0, seed=6, tape=False)
    x0 = 530
    s.text(x0, 176, "Name", 29, SOFT)
    s.text(x0, 226, str(d["name"]).upper(), 68, INK, "t", max_w=560)
    if d.get("title"):
        s.text(x0, 294, "Known in the barangay as", 29, SOFT)
        fill = mix(k, INK, .12)
        s.stroke(x0 - 12, 316, 640, 122, fill, 8)
        s.text(x0 + 30, 378, str(d["title"]).upper(), 86, INK if light(fill) else CREAM, "t", max_w=550)
        s.hand(x0, 478, d.get("title_for"), 44, PEN, .6, max_w=480)
        if d.get("title_holders") and d.get("residents"):
            s.text(1366, 478, f"{d['title_holders']:,} of {d['residents']:,} have this title", 30, SOFT, a="r", max_w=340)
    else:
        s.hand(x0, 380, "no title yet, the barangay is watching", 50, PEN, .6, max_w=800)
    for i, (n, v) in enumerate((("Work", d.get("work")), ("Alive", d.get("days") is not None and plural(d["days"], "day")), ("Best tool", d.get("weapon")),
                                ("Faction", d.get("faction")), ("Also", d.get("also")), ("Kills, season", num(d.get("kills") or 0)))):
        x, y = x0 + i % 3 * 286, 540 + i // 3 * 98
        s.text(x, y, n, 28, SOFT)
        s.text(x, y + 40, v or "none", 38, INK if v else SOFT, "s", max_w=262)
        s.rule(x, y + 68, x + 262)
    nxt = d.get("next")
    if nxt:
        s.text(x0, 742, f"Next title: {nxt['title']}", 31, INK, max_w=330)
        s.text(x0 + 560, 742, f"{nxt['have']:,} of {nxt['need']:,} {nxt.get('unit', '')}".strip(), 29, SOFT, a="r", max_w=220)
        s.meter(x0, 764, 560, 26, nxt["have"] / nxt["need"], mix(k, INK, .15), 4)
    s.seal(1206, 690, 142)
    up()
    # the hole and the strap it hangs on
    c.d.rounded_rectangle((748, 148, 872, 180), 16, fill=(24, 18, 14))
    q = 4
    strap = Image.new("RGBA", (400 * q, 190 * q), (0, 0, 0, 0))
    sd = ImageDraw.Draw(strap)
    for a, tone in ((-1, .46), (1, .38)):
        for wide, t in ((30, tone + .22), (26, tone), (3, tone + .16)):
            sd.line(((200 + a * 8) * q, 176 * q, (200 + a * 124) * q, -8 * q), fill=mix(k, INK, t) + (255,), width=wide * q)
    c.lay(strap.resize((400, 190), Image.LANCZOS), 810, 82, 0, 1, .7)
    clasp = Image.new("RGBA", (74, 44), (0, 0, 0, 0))
    cd = ImageDraw.Draw(clasp)
    for y in range(44):
        v = round(120 + 105 * max(0, 1 - abs(y - 13) / 13) - 34 * (y > 34))
        cd.line((0, y, 74, y), fill=(v, v, round(v * 1.02), 255))
    m = Image.new("L", (74 * q, 44 * q), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, 74 * q - 1, 44 * q - 1), 8 * q, fill=255)
    clasp.putalpha(m.resize((74, 44), Image.LANCZOS))
    c.lay(clasp, 810, 162, 0, 1, .4)
    if d.get("title_new"):
        c.stamp(1290, 344, ["NEW TITLE", "On record"], 36, RED, 7, 8)
    foot(c, d)
    return c.im


# ---- 4. a resident's file ---------------------------------------------------------------------------------------------

def resident(d, shots):
    W, H = 1700, 1330
    rank = RANKS.get(d.get("rank") or 0, RANKS[0])
    k, manila = rank.rgb, (196, 156, 100)
    c = Sheet(boards(W, H, 21))
    tab = Sheet(paper(420, 100, 33, manila, .5))
    tab.text(210, 40, f"Resident no. {d['number']}" if d.get("number") else "Resident", 34, (70, 48, 26), "s", "m", max_w=370)
    c.lay(tab.im, 260, 50)
    c.lay(paper(1640, 1240, 31, manila, .8, crease=.8), W / 2, H / 2 + 14, 0, 1, 1.2)
    s = Sheet(paper(1090, 1186, 41))
    s.drawn("street.png", 734, 30, 340, .30)
    s.badge(40, 34, 140)
    s.text(204, 72, "RESIDENT'S RECORD", 50, INK, "s", max_w=520)
    s.text(204, 126, d.get("season") or "", 32, SOFT, max_w=480)
    s.stroke(24, 190, 1040, 110, RED, 6, .06)
    w = s.text(74, 245, str(d["name"]).upper(), 80, CREAM, "t", max_w=560)
    work = d.get("work") and (f"{d['work']}, {nth(d['work_place'][0])} of {d['work_place'][1]}" if d.get("work_place") else d["work"])
    s.text(972, 245, work or "", 38, CREAM, a="r", max_w=890 - w)
    x0, x1 = 44, 1046
    place = d.get("places") or {}
    alive = d.get("hours") is not None and " ".join(p for p in (plural(d["hours"] // 24, "day"), f"{d['hours'] % 24} h") if p)
    rows = (("Kills, this season", num(d.get("kills_season")), "kills_season"), ("Kills, this week", num(d.get("kills_week")), "kills_week"),
            ("Kills, this life", num(d.get("kills_life")), None), ("Alive", alive or "not known", "hours"),
            ("Time played", num(d.get("played"), " h"), "played"), ("Deaths", num(d.get("deaths")), None),
            ("Reputation", num(d.get("rp"), " RP"), "rp"), ("Wallet", money(d.get("wallet")), "wallet"))
    for i, (n, v, key) in enumerate(rows):
        x, y, r = x0 + i % 2 * 516, 344 + i // 2 * 66, place.get(key)
        s.text(x, y, n, 32, SOFT)
        s.text(x + (392 if r else 484), y, v, 40, INK if v[0] in "$0123456789" else SOFT, "s", "r", max_w=200)
        if r:
            s.patch(x + 444, y, str(r), 30, k if r <= 10 else (186, 174, 152), 78, i + 1)
        s.rule(x, y + 32, x + 486)
    groups = d.get("skills")
    s.text(x0, 626, "SKILLS", 44, INK, "t", gap=1)
    if groups:
        note = f"{sum(v for g in groups for _, v in g['rows'])} levels" + (f", {nth(d['skill_place'])} of {d.get('skill_of') or d['residents']:,}" if d.get("skill_place") else "")
        s.text(x1, 628, note, 31, SOFT, a="r")
    s.rule(x0, 656, x1, INK, 4)
    if groups is None:
        s.hand(x0, 720, d.get("skills_note") or f"{d['name']} keeps these private", 50, PEN, .4, max_w=960)
    else:
        ends, dark = [684, 684], mix(k, (110, 84, 50), .45)
        for g in groups:                                       # each group into the shorter column
            col = 0 if ends[0] <= ends[1] else 1
            x, y = x0 + col * 516, ends[col]
            fit = (1136 - y - 36) // 35
            if fit < 1:
                continue
            rows = g["rows"] if len(g["rows"]) <= fit else sorted(g["rows"], key=lambda r: -r[1])[:fit]     # the best that fit
            s.text(x, y, g["name"], 31, RED, "o")
            if g.get("place"):
                s.text(x + 484, y, nth(g["place"]), 28, SOFT, a="r")
            y += 36
            for j, (n, v) in enumerate(rows):
                s.text(x, y, n, 30, INK, max_w=176)
                s.meter(x + 186, y - 10, 236, 20, v / 10, mix(k, INK, .06) if v >= 8 else dark, j + v)
                s.text(x + 484, y, str(v), 31, INK, "s", "r")
                y += 35
            ends[col] = y + 12
        good, bad = d.get("good_traits") or [], d.get("bad_traits") or []
        x, y = x0 + 516, max(ends[1], 1000)
        if good or bad:
            s.text(x, y, "Traits", 31, RED)
            y += 38
            free = (1168 - y) // 34
            keep = max(1, free - 1) if good and bad else free  # a line is left for the bad ones
            for words, col, most in ((good, GREEN, keep), (bad, RED, free)):
                rows = lines(words)
                for i, row in enumerate(rows[:most]):
                    cut = i == most - 1 and len(rows) > most
                    s.hand(x, y, row.rstrip(",") + (" and more" if cut else ""), 30, col, .3, max_w=490)
                    y += 34
                free -= min(most, len(rows))
    s.text(x0, 1156, f"{'Last seen ' if d.get('last_seen') else 'Skills, traits and look as last saved, ' if d.get('saved', True) else 'As of '}{d['as_of']}" if d.get("as_of") else "", 26, SOFT, max_w=500)
    c.lay(s.im, 590, 700, -.5, 1, .8)
    # the look, before a wall with marks for the height
    wall = Image.new("RGBA", (440, 830), (164, 159, 143, 255))
    wd = Sheet(wall)
    for i in range(9):
        y = 60 + i * 86
        wd.d.line((0, y, 440, y), fill=(130, 125, 110, 255), width=3 if i % 2 == 0 else 1)
        if i % 2 == 0:
            wd.text(428, y - 18, f"{190 - i * 20}", 26, (104, 99, 87), "o", "r")
    fig = tidy(shots.get("figure"))
    if fig:
        q = min(738 / fig.height, 430 / fig.width)
        fig = fig.resize((round(fig.width * q), round(fig.height * q)), Image.LANCZOS)
        wd.lay(fig, 200 if fig.width < 380 else 220, 816 - fig.height / 2, 0, .9, .8)
    c.photo(wall, 1410, 566, 440, 830, 1.6, caption=d.get("faction") or d["name"], seed=14)
    card = Sheet(paper(430, 250, 51, (238, 228, 204), .8, torn=True, crease=.3))
    if d.get("weapon"):
        put_tool(card, shots.get("prop"), 100, 80, 84)
        card.text(144, 58, d["weapon"], 38, INK, "s", max_w=262)
        card.text(144, 104, f"{num(d.get('weapon_kills') or 0)} kills this life", 30, SOFT, max_w=260)
    else:
        card.hand(26, 84, "no kills yet this life", 40, PEN, max_w=370)
    st = d.get("standing")
    if st:
        card.rule(26, 146, 404)
        card.text(26, 178, st["name"].upper(), 30, INK, "t", max_w=170)
        card.text(404, 178, f"{st['need'] - st['have']:,} RP to {st['next']}" if st.get("next") else "the highest there is", 27, SOFT, a="r", max_w=200)
        card.meter(26, 200, 378, 22, st["have"] / st["need"] if st.get("next") else 1, mix(k, INK, .06), 3)
    c.lay(card.im, 1410, 1164, -1.6, 1, .6)
    c.tape(1410, 1042, 120, 38, -5, 5)
    if d.get("rank"):
        c.stamp(1282, 214, [rank.name.upper(), "Fire rank"], 38, RED, 7, 6)
    foot(c, {**d, "as_of": None})
    return c.im


# ---- 5. the notice board ------------------------------------------------------------------------------------------------

BOARDS = {  # key: (headline, what is counted, colour, how a figure reads)
    "rp": ("PILLARS OF THE BARANGAY", "Reputation, season", SPARK, lambda v: f"{v:,} RP"),
    "kills_season": ("ZOMBIE PROBLEM? CALL", "Kills, this season", INFERNO, lambda v: f"{v:,}"),
    "days": ("STILL BREATHING", "Longest life", FLAME, lambda v: plural(v, "day")),
    "wallet": ("DRINKS ARE ON THEM", "Fullest wallet", FUEL, money),
    "kills_week": ("BUSY THIS WEEK", "Kills, 7 days", (222, 118, 48), lambda v: f"{v:,}"),
    "played": ("GO TO SLEEP", "Time played", CINDER, lambda v: f"{v:,} h"),
}


def board(d, shots):
    W, H = 1600, 1770
    c = Sheet(boards(W, H, 27))
    head = Sheet(paper(1530, 262, 61, crease=.8))
    head.drawn("street.png", 1010, 50, 510, .26)
    head.badge(40, 28, 206)
    head.text(290, 66, "BARANGAY TAMBAYAN" + (f", {d['season'].upper()}" if d.get("season") else ""), 36, INK, "s", max_w=700)
    head.stroke(272, 102, 900, 126, RED, 3)
    head.text(326, 165, "WHO LEADS THE BARANGAY?", 72, CREAM, "t", gap=1, max_w=770)
    c.lay(head.im, W / 2, 156, .3, 1, 1.2)
    c.pin(62, 60)
    c.pin(1538, 64)
    pins = ((168, 26, 28), (214, 208, 196), (44, 104, 150), (196, 148, 40), (168, 26, 28), (214, 208, 196))
    for i, (key, turn) in enumerate(zip(BOARDS, (-1.1, .8, -.6, 1.2, -.9, .7))):
        title, what, k, show = BOARDS[key]
        rows, dark = (d["boards"].get(key) or {}), mix(k, INK, .42)
        top = rows.get("top") or []
        s = Sheet(paper(500, 690, 70 + i, mix(SHEET, k, .03)))
        fill = mix(k, INK, .14)
        s.stroke(18, 26, 464, 74, fill, i + 2, .09)
        s.text(250, 63, title, 38, INK if light(fill) else CREAM, "t", "m", 1, 350)
        s.text(262, 148, what, 30, SOFT, max_w=216)
        if top:
            s.text(262, 206, top[0][0], 44, INK, "s", max_w=216)
            s.text(262, 274, show(top[0][1]), 62, dark, "t", max_w=216)
        else:
            s.hand(262, 214, rows.get("empty") or "nobody yet", 44, PEN, max_w=216)
        s.photo(shots.get(key), 138, 238, 180, 200, (-2.2, 1.4, -1.2, 1.8, -1.6, 2.1)[i], mix((138, 130, 116), k, .22), seed=i + 3, tape=False)
        s.tape(138, 128, 104, 34, (-4, 3, 2, -3, 5, -2)[i], i)
        for j in range(5):
            y = 408 + j * 52
            s.text(36, y, str(j + 2), 34, dark, "t")
            if j + 1 < len(top):
                name, v = top[j + 1]
                vw = s.text(464, y, show(v), 32, INK, "s", "r", max_w=190)
                s.text(82, y, name, 34, INK, max_w=360 - vw)
            s.rule(36, y + 26, 464)
        if rows.get("counted"):
            s.text(250, 661, f"{plural(rows['counted'], 'resident')} counted", 26, SOFT, a="m")
        cx, cy = 276 + i % 3 * 524, 664 + i // 3 * 714 + (0, 7, -3, 4, -4, 6)[i]
        c.lay(s.im, cx, cy, turn, 1, 1.1)
        c.pin(cx, cy - 328, 12, pins[i])
    foot(c, d)
    return c.im


# ---- 6. the treasury ----------------------------------------------------------------------------------------------------

STEPS = (("empty", 0, 0), ("to $250", 1, 250), ("to $1k", 251, 1000), ("to $5k", 1001, 5000), ("to $20k", 5001, 20000), ("more", 20001, 10**12))


def treasury(d, shots):
    W, H = 1700, 1250
    c = Sheet(boards(W, H, 35, "wood_table_worn"))
    leather = paper(1656, 1176, 81, (112, 58, 40), .3, crease=.5, grain=3)
    c.lay(leather, W / 2, H / 2 - 8, 0, 1, 1.5)
    page = (236, 226, 202)
    for q in (9, 6, 3):                                        # the pages under these
        c.lay(paper(806, 1120, 90 + q, mix(page, SOFT, .12), .2, crease=0), 442 - q, 612 + q, 0, .35, .2)
        c.lay(paper(806, 1120, 95 + q, mix(page, SOFT, .12), .2, crease=0), 1258 + q, 612 + q, 0, .35, .2)
    left, right = Sheet(paper(806, 1120, 82, page, .4, crease=.35)), Sheet(paper(806, 1120, 83, page, .4, crease=.35))
    s = left
    for y in range(256, 1090, 62):
        s.rule(0, y, 806, (156, 176, 186))
    for x in (112, 117, 560):
        s.d.line((x, 196, x, 1118), fill=(204, 116, 104), width=2)
    s.badge(34, 26, 118)
    s.text(176, 64, "BARANGAY TREASURY", 48, INK, "s", max_w=590)
    s.text(176, 118, "Whose wallet is the fullest?", 33, SOFT)
    for x, t, a in ((71, "No.", "m"), (138, "Resident", "l"), (766, "In the wallet", "r")):
        s.text(x, 222, t, 31, RED, "o", a)

    def row(i, place, name, v):
        y = 288 + i * 62
        s.text(71, y, str(place), 34, INK, "s", "m")
        s.hand(140, y, name, 42, PEN, .2, max_w=410)
        s.text(766, y, money(v), 38, INK if v is not None else SOFT, "s", "r")
    me, mark = d.get("me"), Image.new("RGBA", (766, 50), (255, 226, 74, 118))
    for i, (name, v) in enumerate(d["top"][:10]):
        if me and me["place"] == i + 1:
            s.im.alpha_composite(mark, (22, 264 + i * 62))
            name, v = f"{me['name']} (you)", me["wallet"]
        row(i, i + 1, name, v)
    if me and me["place"] > 10:
        s.text(71, 907, "...", 34, SOFT, "s", "m")
        s.im.alpha_composite(mark, (22, 946))
        row(11, me["place"], f"{me['name']} (you)", me["wallet"])
    if d.get("total") is not None:
        s.text(138, 1034, f"All {plural(d['wallets'], 'wallet')}", 34, INK, "s")
        s.text(766, 1034, money(d["total"]), 40, RED, "s", "r")
        s.rule(572, 1060, 782, RED, 3)
        s.rule(572, 1067, 782, RED, 3)
    c.lay(left.im, 442, 612, 0, .5, .2)
    s = right
    s.text(44, 470, "WHAT IS IN A WALLET?", 44, INK, "t", gap=0)
    counts = d.get("spread") or []
    if counts:
        s.text(762, 472, "residents each", 30, SOFT, a="r")
    else:                                                      # the game keeps the amounts from the players
        s.hand(44, 580, "The treasurer does not", 54, PEN, .4)
        s.hand(44, 644, "tell the amounts.", 54, PEN, .4)
    each = max(1, -(-max(counts, default=0) // 19))                       # one bundle = this many residents
    for i, ((name, *_), q) in enumerate(zip(STEPS, counts)):
        x, bills = 44 + i * 122, round(q / each) or bool(q)
        for b in range(bills):
            y, dx = 716 - b * 10, (b * 7 + i * 3) % 5 - 2
            for dy in range(9):
                t = (.10, .02, .10, .02, .12, .04, .14, .10, .34)[dy]
                s.d.line((x + dx, y + dy, x + dx + 106, y + dy), fill=mix((136, 156, 116), INK, t))
            s.d.rectangle((x + dx + 44, y, x + dx + 62, y + 7), fill=(222, 208, 168))
            s.d.line((x + dx + 44, y + 8, x + dx + 62, y + 8), fill=(166, 148, 108))
        s.text(x + 53, 716 - bills * 10 - 14, f"{q:,}", 32, INK, "s", "m")
        s.text(x + 53, 752, name, 29, SOFT, a="m")
    s.rule(44, 730, 762, INK, 3)
    net = d.get("net")
    facts = ((d.get("middle") is not None and money(d["middle"]), "in the middle wallet"),
             (d.get("half") and num(d["half"]), "residents hold half of it" if d.get("half") != 1 else "resident holds half of it"),
             (net is not None and f"{'+' if net >= 0 else '-'}${abs(net):,}", f"{'more earned than spent' if (net or 0) >= 0 else 'more spent than earned'}, 30 days"))
    for i, (a, b) in enumerate(f for f in facts if f[0]):
        y = 802 + i * 50
        s.text(262, y, a, 40, mix(FUEL, INK, .5), "t", "r")
        s.text(286, y, b, 33, INK, max_w=480)
    c.lay(right.im, 1258, 612, 0, .5, .2)
    # the fold between the pages
    fold = Image.new("L", (150, 1), 0)
    for x in range(150):
        fold.putpixel((x, 0), round(150 * max(0, 1 - abs(x - 75) / 75) ** 2.2))
    c.im.paste((52, 34, 18), (775, 53), fold.resize((150, 1118)))
    lie, back = shots.get("resting"), None
    if lie:
        back = Image.new("RGBA", lie.size, (74, 84, 62, 255))
        back.paste(lie, (0, 0), lie)
    rich = d["top"][0][0] if d["top"] else "Nobody"
    c.photo(back, 1254, 262, 620, 300, 1.3, caption=f"{rich}, resting on the savings", seed=8, anchor=(.5, .3))
    lost = d.get("lost")
    if lost and lost["wallets"]:
        n = Sheet(paper(560, 166, 91, (242, 220, 118), .5, crease=.4))
        n.text(28, 46, "MISSING: LOST WALLETS", 42, RED, "t")
        one = lost["wallets"] == 1
        n.hand(28, 96, f"{lost['wallets']:,} still {'lies' if one else 'lie'} on the ground,", 38, PEN, max_w=500)
        n.hand(28, 136, f"{money(lost['money'])} in {'it' if one else 'them'}. Finders?", 38, PEN, max_w=500)
        c.lay(n.im, 1310, 1090, -1.6, 1, .7)
        c.tape(1310, 1010, 120, 38, -5, 7)
    foot(c, d, d.get("as_of") and f"BLib2 Economy, {d['as_of']}. Wallets only.")
    return c.im


CARDS = {"memorial": memorial, "milestone": milestone, "id": barangay_id, "resident": resident, "board": board, "treasury": treasury}


def draw(card, record, shots=None):
    return CARDS[card](record, shots or {}).convert("RGB")
