"""survivor_records.py: what stands on each survivor card (no Discord, no drawing).

A record holds plain values for the templates in `scripts/survivor_cards/templates.py`. Every figure comes from the
bot's copies: BLib2's leaderboards (`lb_boards.Reader`), Barangay Tales' export (`bt_progression.people_view`), BLib2's
character files and BLib2 Economy's wallets (`survivor_files`). What is not known is left out, never guessed.

Beside the record goes `cast`: who stands on which picture of the card, {place: Person}.

No record holds a player key, a Steam ID, a PvP victim or a coordinate. Another player's skills, traits and wallet are
only in it when `own` is set, or when that player lets others see their sheet.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from typing import Optional

import lb_boards
import lb_periods as periods
from lb_boards import BOARDS, clean
from lb_store import PLAYERS, Store
from survivor_look import simple_look

DESIGN = "card design "              # notes in survivors.db, + player key: {look, stage} chosen in the studio
LAST_DEATH = "last death "           # {female}: what the death log told about the last character
OPEN_SHEETS = "open_sheets"          # note in survivors.db: the players who let others see their sheet
OLD_SHEET = 7 * 86400
FEW_LIVES = 20                       # below this "longer than n% of lives" says nothing
KILL_STEP = 1000                     # kill titles from here on are announced
DAY_STEPS = (28, 100, 196, 365)
NEW_TITLE = 7 * 86400
STEPS = ((0, 0), (1, 250), (251, 1000), (1001, 5000), (5001, 20000), (20001, 10 ** 12))   # as templates.STEPS

_DONE = {"Kill": "killed", "Survive": "survived", "Gain": "gained", "Discover": "discovered", "Travel": "travelled",
         "Complete": "completed", "Craft": "crafted", "Drive": "drove", "Catch": "caught", "Take": "took",
         "Harvest": "harvested", "Forage": "foraged", "Make": "made", "Build": "built", "Finish": "finished",
         "Give": "gave", "Patch": "patched", "Sneak": "sneaked", "Bury": "buried", "Explore": "explored"}


@dataclass
class Person:
    """Whose picture is wanted: a look to draw, and the Discord picture of `login` for when it cannot be drawn."""
    name: str
    login: str = ""
    look: Optional[dict] = None
    pose: str = ""                                # of a studio design; "" = as the card has it
    at: float = 0


@dataclass
class Card:
    card: str
    record: dict
    cast: dict = field(default_factory=dict)      # {place in the template: Person}
    prop: str = ""                                # the weapon's name, for its own picture
    alt: str = ""


class Book:
    """One look at everything the cards are made of."""

    def __init__(self, store: Store, files, season_label: str = "", now=None):
        self.store, self.files = store, files
        self.r = lb_boards.Reader(store, now)
        self.now = self.r.now
        self.people = store.get(lb_boards.PEOPLE) or {}
        self.tales = self.people.get("people") or {}
        self.season_label = clean(season_label, 30)
        self.season_name = self.r.season[0] if self.r.season else ""
        self.count = sum(1 for p in self.r.people.values() if p["kind"] == PLAYERS and p["login"])
        self._open = set(files.get(OPEN_SHEETS) or ())
        self._economy = files.get("economy")
        self._lower = {k.lower(): k for k in self.tales}

    # ---- one player --------------------------------------------------------------

    def key(self, who: int) -> str:
        return (self.r.people.get(who) or {}).get("key") or ""

    def tale(self, who: int) -> dict:
        login = self.r.login(who)
        return self.tales.get(login) or self.tales.get(self._lower.get(login.lower(), "")) or {}

    def sheet(self, who: int) -> dict:
        return self.files.sheet(self.key(who)) or {}

    def design(self, who: int) -> Optional[dict]:
        """{look, stage}: the studio design this player wants on their cards."""
        found = self.files.get(DESIGN + self.key(who))
        return found if isinstance(found, dict) and isinstance(found.get("look"), dict) else None

    def character(self, who: int) -> dict:
        """What the character looks like: as the game wrote it, else a simple survivor of their own."""
        sheet = self.sheet(who)
        if isinstance(sheet.get("look"), dict):
            return sheet["look"]
        last = self.files.get(LAST_DEATH + self.key(who)) or {}
        return simple_look(self.key(who), last.get("female"), job_of(sheet))

    def person(self, who: int, name: str = "", look: Optional[dict] = None) -> Person:
        """`look`: what to show in place of the character of today (the one that died)."""
        design = self.design(who)
        if design:
            stage = design.get("stage") or {}
            return Person(name or self.r.name(who), self.r.login(who), design["look"], str(stage.get("pose") or ""), stage.get("at") or 0)
        return Person(name or self.r.name(who), self.r.login(who), look or self.character(who))

    def number(self, who: int) -> str:
        return f"{self.files.number(self.season_name, self.key(who)):04d}" if self.season_name else ""

    def shares(self, who: int) -> bool:
        return self.key(who) in self._open

    def figure(self, board: str, period: str, who: int) -> tuple:
        """(place or None, value) of a player on a board."""
        entries = self.r.places(BOARDS[board], PLAYERS, periods.resolve(period, self.now)) or []
        return next(((e[0], e[3]) for e in entries if e[1] == who), (None, 0))

    def wallets(self) -> list:
        """[(who, money)], the fullest first; None in place of the money while the game hides it."""
        e = self._economy
        if not e or e["by"] != "balance":
            return []
        by_key = {p["key"]: i for i, p in self.r.people.items() if p["kind"] == PLAYERS}
        rows = sorted(((-v, k) for k, v in e["wallets"].items() if k in by_key))
        return [(by_key[k], None if e["hidden"] else -v) for v, k in rows]

    def stamp(self, at=None) -> str:
        at = at or self.store.get("written")
        if not at:
            return ""
        t = periods.now_local(at)
        return f"{t.day} {t:%b}, {t:%H:%M}" if t.year == self.now.year else f"{t.day} {t:%b %Y}"

    def season_text(self) -> str:
        first = self.r.season[2] if self.r.season else None
        dates = periods.dates_text(first, self.now.date()) if first else ""
        return ", ".join(x for x in (self.season_label, dates) if x)


def job_of(sheet: dict) -> str:
    job = sheet.get("profession")
    return clean(job.get("name"), 30) if isinstance(job, dict) else ""


# ---- the resident's file (/stats) --------------------------------------------------------------------------

def _levels(sheet: dict) -> dict:
    """{group: [(skill, level)]}, the best first, nothing at 0."""
    out: dict = {}
    for s in sheet.get("skills") if isinstance(sheet.get("skills"), list) else ():
        if isinstance(s, dict) and isinstance(s.get("level"), (int, float)) and s["level"] > 0:
            out.setdefault(clean(s.get("group"), 24) or "Other", []).append((clean(s.get("name"), 24), min(10, int(s["level"]))))
    for rows in out.values():
        rows.sort(key=lambda r: (-r[1], r[0]))
    return out


def _place(mine, others) -> int:
    return 1 + sum(v > mine for v in others)


def _skills(book: Book, who: int, sheet: dict) -> dict:
    """Skill groups with this player's place in each, their place among all, and among their own trade."""
    mine, everyone = _levels(sheet), {k: _levels(s) for k, s in book.files.sheets().items()}
    everyone.pop(book.key(who), None)

    def total(groups, name=None):
        return sum(v for g, rows in groups.items() if name in (None, g) for _s, v in rows)

    groups = [{"name": g, "place": _place(total(mine, g), [total(o, g) for o in everyone.values()]), "rows": rows}
              for g, rows in sorted(mine.items(), key=lambda e: -sum(v for _s, v in e[1]))]
    out = {"skills": groups, "skill_place": _place(total(mine), [total(o) for o in everyone.values()]),
           "skill_of": len(everyone) + 1}
    trade = [k for k, s in book.files.sheets().items() if job_of(s) == job_of(sheet) and k != book.key(who)]
    if job_of(sheet) and trade:
        out["work_place"] = [_place(total(mine), [total(everyone[k]) for k in trade]), len(trade) + 1]
    return out


def standing(tiers: list, rep: int) -> Optional[dict]:
    """The Reputation rank and the way to the next one."""
    below, above = [t for t in tiers if t[0] <= rep], next((t for t in tiers if t[0] > rep), None)
    if not below or rep < 0:
        return None
    out = {"name": below[-1][1], "have": rep, "need": above[0] if above else rep}
    return {**out, "next": above[1]} if above else out


def resident(book: Book, who: int, own: bool = False) -> Optional[Card]:
    person = book.store.person(who)
    if person is None or person["kind"] != PLAYERS:
        return None
    sheet, tale = book.sheet(who), book.tale(who)
    season, week = (book.figure("zombieKills", p, who) for p in ("season", "week"))
    alive, played = book.figure("daysSurvived", "season", who), book.figure("playSeconds", "season", who)
    rows, wallet = book.wallets(), None
    see = own or book.shares(who)
    money = next(((i, m) for i, (w, m) in enumerate(rows, 1) if w == who), None)
    if not rows:
        wallet = "not known"
    elif see:
        wallet = book._economy["wallets"].get(book.key(who), 0) if own else (money[1] if money else 0)
    places = {"kills_season": season[0], "kills_week": week[0], "hours": alive[0], "played": played[0]}
    if see and money:
        places["wallet"] = money[0]
    name = book.r.name(who)
    d = {
        "name": name, "number": book.number(who), "season": book.season_text(), "residents": book.count,
        "rank": tale.get("fire") or 0, "faction": book.r.sub(who, PLAYERS),
        "kills_season": int(season[1]), "kills_week": int(week[1]), "kills_life": tale.get("kills"),
        "played": int(played[1] // 3600), "deaths": int(book.figure("deaths", "season", who)[1]), "wallet": wallet,
        "weapon": clean(person["weapon"], 30), "weapon_kills": person["weapon_kills"],
        "work": job_of(sheet), "as_of": book.stamp(sheet.get("at")), "saved": bool(sheet),
    }
    if alive[1]:
        d["hours"] = round(alive[1] * 24)
    if tale:
        d["rp"] = tale["rep"]
        places["rp"] = _place(tale["rep"], [t["rep"] for t in book.tales.values()])
        d["standing"] = standing(book.people.get("tiers") or [], tale["rep"])
    else:
        d["rp"] = int(book.figure("reputation", "season", who)[1])
    d["places"] = {k: v for k, v in places.items() if v}
    if not sheet:
        d["skills"], d["skills_note"] = None, "not on record yet"
    elif not see:
        d["skills"] = None
    else:
        d |= _skills(book, who, sheet)
        traits = [t for t in sheet.get("traits") or () if isinstance(t, dict) and t.get("name")]
        d["good_traits"] = [clean(t["name"], 24) for t in traits if t.get("good")]
        d["bad_traits"] = [clean(t["name"], 24) for t in traits if not t.get("good")]
    if sheet and book.now.timestamp() - (sheet.get("at") or 0) > OLD_SHEET:
        d["last_seen"] = d["as_of"]
    alt = f"{name}: {d['kills_season']:,} kills this season, {d['played']:,} h played, {d['deaths']:,} deaths, {d['rp']:,} RP"
    return Card("resident", d, {"figure": book.person(who, name)}, d["weapon"], alt)


# ---- the barangay ID (/whoami) -----------------------------------------------------------------------------

def _words(goal: dict) -> str:
    """"Kill # zombies", 25000 -> "killed 25,000 zombies"."""
    verb, _, rest = goal["kind"].replace("#", f"{goal['need']:,}").partition(" ")
    return f"{_DONE[verb]} {rest}" if verb in _DONE else f"for this: {verb.lower()} {rest}"


def next_title(tale: dict, goals: dict) -> Optional[dict]:
    """The next title of the row the worn one is from, else of the row the player is furthest in."""
    state = tale.get("goals") or {}
    worn = goals.get((tale.get("title") or [None])[0])

    def step(kind):
        left = sorted((g["need"], i) for i, g in goals.items() if g["kind"] == kind and (state.get(i) or [0, None])[1] is None)
        if not left:
            return None
        have = max(((state.get(i) or [0, None])[0] for i, g in goals.items() if g["kind"] == kind), default=0)
        need, gid = left[0]
        return {"title": goals[gid]["title"], "have": min(have, need), "need": need, "unit": kind.split("#", 1)[1].strip().split(",")[0]}

    found = step(worn["kind"]) if worn else None
    if found:
        return found
    open_steps = [s for s in (step(k) for k in sorted({g["kind"] for g in goals.values()})) if s and s["have"]]
    return max(open_steps, key=lambda s: s["have"] / s["need"], default=None)


def barangay_id(book: Book, who: int) -> Optional[Card]:
    person = book.store.person(who)
    if person is None or person["kind"] != PLAYERS:
        return None
    sheet, tale, name = book.sheet(who), book.tale(who), book.r.name(who)
    goals = book.people.get("goals") or {}
    d = {"name": name, "number": book.number(who), "season": book.season_label, "rank": tale.get("fire") or 0,
         "residents": book.count, "work": job_of(sheet), "faction": book.r.sub(who, PLAYERS),
         "weapon": clean(person["weapon"], 24), "kills": int(book.figure("zombieKills", "season", who)[1]),
         "also": clean(tale.get("also"), 30), "as_of": book.stamp(sheet.get("at"))}
    days = book.figure("daysSurvived", "season", who)[1]
    if days:
        d["days"] = int(days)
    title = tale.get("title")
    if title:
        d["title"], d["title_holders"] = clean(title[1], 40), (book.people.get("holders") or {}).get(title[0])
        if title[0] in goals:
            d["title_for"] = _words(goals[title[0]])
            at = ((tale.get("goals") or {}).get(title[0]) or [0, None])[1]
            d["title_new"] = bool(at) and book.now.timestamp() - at < NEW_TITLE
    d["next"] = next_title(tale, goals)
    alt = f"{name}, {d.get('title') or 'no title yet'}. {d['kills']:,} kills this season"
    return Card("id", d, {"figure": book.person(who, name)}, "", alt)


# ---- the notice board (/scoreboard) --------------------------------------------------------------------------

_BOARD = {"rp": ("reputation", "season", int), "kills_season": ("zombieKills", "season", int), "days": ("bestDays", "season", int),
          "kills_week": ("zombieKills", "week", int), "played": ("playSeconds", "season", lambda v: int(v // 3600))}


def board(book: Book) -> Optional[Card]:
    d = {"season": book.season_label, "as_of": book.stamp(), "boards": {}}
    cast, said = {}, []
    for key, (name, period, show) in _BOARD.items():
        entries = book.r.places(BOARDS[name], PLAYERS, periods.resolve(period, book.now)) or []
        rows = [(e[1], book.r.name(e[1], e[2]), show(e[3])) for e in entries if show(e[3]) > 0]
        d["boards"][key] = {"counted": len(rows), "top": [[n, v] for _w, n, v in rows[:6]]}
        if rows:
            cast[key] = book.person(rows[0][0], rows[0][1])
            said.append(f"{BOARDS[name].label}, {periods.label(period).lower()}: {rows[0][1]}, {rows[0][2]:,}")
    money = book.wallets()
    if money:
        d["boards"]["wallet"] = {"counted": len(money), "top": [[book.r.name(w), m] for w, m in money[:6]]}
        cast["wallet"] = book.person(money[0][0])
    else:
        d["boards"]["wallet"] = {"empty": "not counted yet"}
    return Card("board", d, cast, "", "Who leads the barangay? " + ". ".join(said)) if said else None


# ---- the treasury (/economy) ------------------------------------------------------------------------------------

def treasury(book: Book, who: Optional[int] = None) -> Optional[Card]:
    """`who`: the reader's own line, for an answer only they see."""
    rows, e = book.wallets(), book._economy
    if not rows:
        return None
    d = {"as_of": book.stamp(e["at"]), "wallets": len(rows), "top": [[book.r.name(w), m] for w, m in rows[:10]]}
    if who is not None:
        at = next((i for i, (w, _m) in enumerate(rows, 1) if w == who), None)
        if at:
            d["me"] = {"name": book.r.name(who), "place": at, "wallet": e["wallets"].get(book.key(who), 0)}
    if not e["hidden"]:
        money = [m for _w, m in rows]
        total = sum(money)
        d |= {"total": total, "middle": money[len(money) // 2], "net": e["net"], "lost": e["lost"],
              "spread": [sum(a <= m <= b for m in money) for a, b in STEPS]}
        if total:
            d["half"] = next(i for i in range(1, len(money) + 1) if sum(money[:i]) * 2 >= total)
    first = d["top"][0]
    alt = f"The fullest wallets of {len(rows):,}: " + ", ".join(n for n, _m in d["top"][:5])
    return Card("treasury", d, {"resting": book.person(rows[0][0], first[0])}, "", alt)


# ---- a death ----------------------------------------------------------------------------------------------------

def hours_of(text: str) -> Optional[int]:
    """"23 days, 5 hours" -> 557; None when it says no time."""
    found = re.findall(r"(\d+)\s*(year|month|day|hour)", text or "")
    if not found:
        return None
    return sum(int(n) * {"year": 8760, "month": 720, "day": 24, "hour": 1}[u] for n, u in found)


def cause_of(cause: str, infected: bool) -> str:
    """The death log's cause in words. A player who killed is not named."""
    kind, _, what = (part.strip() for part in cause.partition(" - "))
    if kind.lower() == "player" or " — by " in cause:
        return "Another survivor"
    text = {"zombie": "Zombies", "animal": "An animal"}.get(kind.lower(), clean(kind, 40) or "Not known")
    if what:
        text += f", {clean(what, 30).lower()}" if kind.lower() in ("zombie", "animal") else f", {clean(what, 30)}"
    return text + (", infected" if infected and "infect" not in text.lower() else "")


def memorial(book: Book, death: dict) -> Card:
    """`death`: what death_log read from the block, with `place` (a town, never coordinates) and `at` (server time)."""
    who = book.store.find_player(death["survivor"])
    login = death["survivor"]
    name = lb_boards.shown(death.get("character_name"), login)
    hours, person = hours_of(death.get("survival_time") or ""), book.store.person(who) if who else None
    d = {"name": name, "hours": hours, "died": death.get("died"), "place": death.get("place"),
         "cause": cause_of(death.get("cause") or "", death.get("infected") == "true"),
         "work": clean(death.get("profession"), 30), "faction": book.r.sub(who, PLAYERS) if who else "",
         "kills": int(re.sub(r"\D", "", str(death.get("zombie_kills") or "")) or 0), "life": death.get("death_count")}
    if hours is not None:
        shorter, lives = book.store.shorter_lives(hours / 24)
        if lives >= FEW_LIVES:
            d["longer_than"], d["lives"] = round(shorter * 100 / lives), lives
    fallen = (book.files.death(book.key(who), death["at"]) if who and death.get("at") else None) or {}
    weapon = fallen.get("weapon") if isinstance(fallen.get("weapon"), dict) else None
    if weapon:
        d["weapon"], d["weapon_kills"] = clean(weapon.get("name"), 30), weapon.get("kills")
    elif person and person["weapon"] and (person["weapon_kills"] or 0) <= d["kills"]:
        d["weapon"], d["weapon_kills"] = clean(person["weapon"], 30), person["weapon_kills"]
    look = fallen.get("look") if isinstance(fallen.get("look"), dict) else \
        simple_look(book.key(who) if who else login, death.get("female"), d["work"])
    alt = f"In loving memory of {name}. {d['cause']}. {d['kills']:,} zombies went first"
    return Card("memorial", d, {"portrait": book.person(who, name, look) if who else Person(name, login, look)}, d.get("weapon") or "", alt)


# ---- milestones ----------------------------------------------------------------------------------------------------

def reached(book: Book) -> dict:
    """{who: {"kills": the highest kill title, "days": the highest step of the running life}}, 0 = none yet."""
    goals = {i: g["need"] for i, g in (book.people.get("goals") or {}).items()
             if g["kind"] == "Kill # zombies" and g["need"] >= KILL_STEP}
    out: dict = {}
    for pid, tale in book.tales.items():
        who = book.r.bt2_who(pid, PLAYERS)
        if who is not None:
            done = [goals[i] for i, (_n, at) in (tale.get("goals") or {}).items() if i in goals and at is not None]
            out[who] = {"kills": max(done, default=0), "days": 0}
    for _p, who, _n, days, _t in book.r.places(BOARDS["daysSurvived"], PLAYERS, periods.resolve("season", book.now)) or ():
        out.setdefault(who, {"kills": 0, "days": 0})["days"] = max((s for s in DAY_STEPS if s <= days), default=0)
    return out


def news(book: Book, before: dict) -> tuple:
    """-> ([(who, "kills" | "days", step)], what to remember). `before`: {key: {kills, days}} of the last look.
    A player seen for the first time makes no news: what they did was done some time ago."""
    found, after = [], {}
    for who, now in reached(book).items():
        key, old = book.key(who), before.get(book.key(who))
        after[key] = now
        if old:
            found += [(who, what, now[what]) for what in ("kills", "days") if now[what] > old.get(what, 0)]
    return found, {**before, **after}


def milestone(book: Book, who: int, what: str, step: int) -> Card:
    name, person = book.r.name(who), book.store.person(who) or {}
    d = {"name": name, "as_of": ""}
    if what == "kills":
        d["did"] = f"put down {step:,} zombies"
        d["title"] = next((g["title"] for g in (book.people.get("goals") or {}).values()
                           if g["kind"] == "Kill # zombies" and g["need"] == step), None)
        life = book.tale(who).get("kills")
        more = [f"mostly with: {clean(person.get('weapon'), 24).lower()}" if person.get("weapon") else "",
                f"{life:,} this life" if life else ""]
    else:
        d["did"] = f"is alive for {step} days"
        more = [f"{int(book.figure('zombieKills', 'season', who)[1]):,} zombies put down this season"]
    d["more"] = ", ".join(m for m in more if m)
    return Card("milestone", d, {"face": book.person(who, name)}, "", f"Barangay radio: {name} {d['did']}")
