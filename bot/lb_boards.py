"""lb_boards.py: what each leaderboard panel says (no Discord, no drawing).

The panels read the bot's copy of BLib2's store (`lb_store`) and the short view of Barangay Tales' export that is kept
beside it (`bt_progression.leaderboard_view`):

  - this week's Reputation is BT2's own ranking, the one that hands out the titles
  - a closed week is BT2's final list, never added up again
  - Deeds come from the export; everything else is the store

`build_*` return a `Panel`: the texts, rows and cells that lb_draw paints and that the plain text version lists. No panel
holds a player key; a name that looks like a Steam ID is not shown.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from typing import Optional

import lb_periods as periods
from lb_store import FACTIONS, FACTION_PREFIX, PLAYERS, Store

PAGE = 10
OLD_AFTER = 30 * 60                 # seconds without a new file before a panel says its numbers are old
VIEW = "progression"                # the store's note that holds bt_progression.leaderboard_view
PEOPLE = "people"                   # ... and the one that holds bt_progression.people_view (survivor cards)

REPUTATION = "barangaytales2.reputation"
FACTION_REPUTATION = "barangaytales2.factionReputation"
WEEKS = {PLAYERS: "barangaytales2.reputation", FACTIONS: "barangaytales2.factions"}
NPC = "npc:"


@dataclass(frozen=True)
class Board:
    id: str
    label: str
    unit: str
    stat: str = ""                  # the store's id; "" = Deeds
    factions: str = ""              # the faction stat of the same board, if there is one
    state: bool = False             # a state, not a sum of days: the time does not matter
    short: str = ""                 # its name on a small cell

    @property
    def cell(self) -> str:
        return self.short or self.label


BOARDS = {b.id: b for b in (
    Board("reputation", "Reputation", "RP", REPUTATION, FACTION_REPUTATION),
    Board("zombieKills", "Zombie kills", "n", "zombieKills", "barangaytales2.factionKills"),
    Board("deaths", "Deaths", "n", "deaths"),
    Board("playSeconds", "Playtime", "s", "playSeconds"),
    Board("quests", "Quests", "n", "barangaytales2.quests"),
    Board("eventsWon", "Event wins", "n", "barangaytales2.eventsWon"),
    Board("skills", "Skill levels", "n", "barangaytales2.skills"),
    Board("distance", "Distance on foot", "m", "distance", short="Distance"),
    Board("pvpKills", "PvP kills", "n", "pvpKills"),
    Board("npcKills", "NPC kills", "n", "npcKills"),
    Board("bestDays", "Longest life", "d", "bestDays", state=True),
    Board("daysSurvived", "Alive now", "d", "daysSurvived", state=True),
    Board("deeds", "Deeds", "n", "", "deeds", state=True),
    Board("friendlyKills", "Friendly kills", "n", "friendlyKills"),
    Board("pvpDeaths", "PvP deaths", "n", "pvpDeaths"),
    Board("hoursSurvived", "Game hours survived", "h", "hoursSurvived", short="Game hours"),
    Board("driven", "Driving distance", "m", "driven", short="Driving"),
    Board("drivingSeconds", "Driving time", "s", "drivingSeconds"),
    Board("sneakDistance", "Sneaking", "m", "sneakDistance"),
    Board("sprinterKills", "Sprinter kills", "n", "sprinterKills"),
    Board("bossKills", "Boss kills", "n", "bossKills"),
    Board("mutantKills", "Mutant kills", "n", "mutantKills"),
)}
_NPC_STANCES = {"npcHostile": "Hostile NPCs", "npcFriendly": "Friendly NPCs", "npcNeutral": "Neutral NPCs"}

# The cells of "All boards" (board, of) and of a player card, twelve to a page.
ALL_CELLS = (
    (("reputation", PLAYERS), ("reputation", FACTIONS), ("zombieKills", PLAYERS), ("zombieKills", FACTIONS),
     ("playSeconds", PLAYERS), ("quests", PLAYERS), ("eventsWon", PLAYERS), ("skills", PLAYERS),
     ("distance", PLAYERS), ("pvpKills", PLAYERS), ("npcKills", PLAYERS), ("bestDays", PLAYERS)),
    (("deaths", PLAYERS), ("deeds", PLAYERS), ("deeds", FACTIONS), ("daysSurvived", PLAYERS),
     ("hoursSurvived", PLAYERS), ("driven", PLAYERS), ("drivingSeconds", PLAYERS), ("sneakDistance", PLAYERS),
     ("friendlyKills", PLAYERS), ("sprinterKills", PLAYERS), ("bossKills", PLAYERS), ("mutantKills", PLAYERS)),
)
CARD_CELLS = (
    ("reputation", "zombieKills", "deaths", "playSeconds", "quests", "eventsWon", "skills", "distance",
     "pvpKills", "npcKills", "bestDays", "weapon"),
    ("deeds", "daysSurvived", "hoursSurvived", "driven", "drivingSeconds", "sneakDistance", "friendlyKills",
     "pvpDeaths", "sprinterKills", "bossKills", "mutantKills", "npcTop"),
)
GRAPHS = tuple(b.id for b in BOARDS.values() if not b.state)


def npc_groups(store: Store) -> dict:
    """{board id: label} of the NPC boards besides "all": the three stances, then every NPC group."""
    out = {}
    known = store.stat_names()
    names = set(known.values())
    for stat, label in _NPC_STANCES.items():
        if stat in names:
            out[stat] = label
    for number, name in known.items():
        if name.startswith(NPC) and len(name) > len(NPC):
            out[f"npc#{number}"] = clean(name[len(NPC):]) or "Unknown group"
    return out


def board_of(store: Store, board_id: str) -> Optional[Board]:
    """A board by its id: the menu's boards, an NPC stance, or npc#<number> for one NPC group."""
    if board_id in BOARDS:
        return BOARDS[board_id]
    label = npc_groups(store).get(board_id) if board_id.startswith("npc") else None
    if label is None:
        return None
    stat = store.stat_names(NPC)[int(board_id[4:])] if board_id.startswith("npc#") else board_id
    return Board(board_id, f"{label} kills" if stat.startswith(NPC) else f"{label} killed", "n", stat)


# ---- texts --------------------------------------------------------------------

_STEAM_ID = re.compile(r"7656119\d{10}")
_KEY_PREFIX = re.compile(r"^(user|steam|sid|faction|ip)\s*:", re.IGNORECASE)
NO_NAME = {PLAYERS: "A survivor", FACTIONS: "A former faction"}


def clean(text, limit: int = 48) -> str:
    """One line of a name as typed in game, without control characters."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(text or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def shown(*names, kind: str = PLAYERS) -> str:
    """The first of the names that can be shown. Never a player key or a Steam ID."""
    for name in names:
        name = clean(name)
        if name and not _KEY_PREFIX.match(name) and not _STEAM_ID.search(name.replace(" ", "")):
            return name
    return NO_NAME[kind]


def _count(n, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _near(value: float) -> str:
    """One decimal below 10, none above."""
    return f"{value:,.0f}" if value >= 9.95 or value == int(value) else f"{value:,.1f}"


def fmt(unit: str, value) -> str:
    """A figure as the panels write it."""
    value = value or 0
    if unit == "RP":
        return f"{int(value):,} RP"
    if unit == "s":
        return f"{_near(value / 3600)} h" if value >= 3600 else f"{int(value // 60)} min"
    if unit == "m":
        return f"{_near(value / 1000)} km" if value >= 1000 else f"{int(value):,} m"
    if unit == "h":
        return f"{_near(value)} h"
    if unit == "d":
        text = _near(value)
        return f"{text} day" if text == "1" else f"{text} days"
    return f"{int(value):,}"


# ---- the panel ------------------------------------------------------------------

@dataclass
class Row:
    place: int
    who: Optional[int]
    name: str
    value: float
    text: str
    sub: str = ""                    # the faction, the members, or a closed week's title
    login: str = ""                  # for the Discord avatar
    mark: bool = False


@dataclass
class Cell:
    label: str
    text: str
    name: str = ""
    place: int = 0


@dataclass
class Panel:
    kind: str                        # all | board | card | lives | weeks | winners
    title: str
    left: str
    right: str = ""
    rows: list = field(default_factory=list)
    cells: list = field(default_factory=list)
    bars: list = field(default_factory=list)       # [(date, value)]
    bars_title: str = ""
    bars_note: str = ""
    sections: list = field(default_factory=list)   # [(heading, rows)] of the weekly winners
    note: str = ""                   # days not kept, a list that is not there yet
    empty: str = ""                  # said in place of the rows
    as_of: str = ""
    old: bool = False                # the copied files are old
    pages: int = 1
    page: int = 0
    unit: str = "n"
    login: str = ""
    top: float = 0                   # the first place's figure, for the bars of the later pages


def _faction_id(key: str) -> str:
    return key[len(FACTION_PREFIX):]


class Reader:
    """One look at the store: what several boards of the same panel share is read once."""

    def __init__(self, store: Store, now=None):
        self.store = store
        self.now = periods.now_local(now)
        self.view = store.get(VIEW) or {}
        self.people = store.people()
        self.season = store.season()
        self._by_login = {}
        self._by_exact_login = {}
        self._by_faction = {}
        for who, p in self.people.items():
            if p["kind"] == FACTIONS:
                self._by_faction[_faction_id(p["key"])] = who
            elif p["login"]:
                self._by_login.setdefault(p["login"].lower(), who)
                self._by_exact_login[p["login"]] = who          # "Tess" and "tess" can be two players
        self._values: dict = {}

    # who is who

    def name(self, who: Optional[int], *more, kind: str = PLAYERS) -> str:
        p = self.people.get(who) or {}
        return shown(p.get("login"), *more, p.get("name"), kind=p.get("kind", kind))

    def sub(self, who: Optional[int], kind: str) -> str:
        p = self.people.get(who) or {}
        if kind == PLAYERS:
            return shown(p["faction"], kind=FACTIONS) if p.get("faction") else ""
        members = (self.view.get("members") or {}).get(_faction_id(p.get("key", FACTION_PREFIX)))
        return _count(members, "member") if members else ""

    def login(self, who: Optional[int]) -> str:
        return (self.people.get(who) or {}).get("login") or ""

    def bt2_who(self, pid: str, kind: str) -> Optional[int]:
        if kind == FACTIONS:
            return self._by_faction.get(pid)
        return self._by_exact_login.get(pid) or self._by_login.get(pid.lower())

    # figures

    def _store_values(self, period: periods.Period, kind: str) -> dict:
        key = (period.id, kind)
        if key not in self._values:
            self._values[key] = self.store.values(kind, period.kind, period.first, period.last)
        return self._values[key]

    def ranking_is_current(self) -> bool:
        return bool(self.view) and self.view.get("week") == periods.week_id(self.now.date())

    def places(self, board: Board, kind: str, period: periods.Period) -> Optional[list]:
        """Every place of a board: [(place, who, name BT2 gave, value, title)]. None: a closed week whose final list
        is not here yet."""
        if board.id == "deeds":
            rows = (self.view.get("deeds") or {}).get(kind) or []
            names = self.view.get("names") or {}
            return [(i, self.bt2_who(pid, kind), names.get(pid) if kind == FACTIONS else pid, n, None)
                    for i, (pid, n) in enumerate(rows, 1)]
        if board.id == "reputation":
            week = periods.closed_week(period)
            if week:
                final = self.store.week(WEEKS[kind], week)
                return [(place, who, name, value, title) for place, who, value, name, title in final] or None
            if period.id == "week" and self.ranking_is_current():
                rows = self.view["players" if kind == PLAYERS else "factions"]
                return [(i, self.bt2_who(pid, kind), name or pid, rp, None) for i, (pid, name, rp) in enumerate(rows, 1)]
        stat = board.factions if kind == FACTIONS else board.stat
        if board.state and period.kind != "all":
            period = periods.resolve("season", self.now)
        return [(i, who, None, value, None)
                for i, (who, value) in enumerate(self._store_values(period, kind).get(stat, ()), 1)]

    def row(self, entry, board: Board, kind: str, mark: Optional[int] = None) -> Row:
        place, who, name, value, title = entry
        return Row(place, who, self.name(who, name, kind=kind), value, fmt(board.unit, value),
                   title or self.sub(who, kind), self.login(who) if kind == PLAYERS else "",
                   mark is not None and who == mark)

    # how fresh, how complete

    def stamp(self, panel: Panel, live_ranking: bool = False) -> Panel:
        written = self.store.get("written")
        if panel.empty and self.season is None:
            panel.empty, panel.right = "No numbers from the server yet.", ""
        if live_ranking:
            written = self.view.get("at") or written
        if not written:
            return panel
        at = periods.now_local(written)
        panel.old = (self.now - at).total_seconds() > OLD_AFTER
        day = "" if at.date() == self.now.date() else f"{at.day} {at:%b} "
        panel.as_of = f"As of {day}{at:%H:%M}"
        if panel.old:
            panel.as_of += ", the server has sent nothing newer"
        return panel

    def not_kept(self, period: periods.Period, stats) -> str:
        """'Days are kept since 2 Nov 2026.' when the period starts before the figures do."""
        if self.season is None:
            return ""
        if period.kind != "days":
            open_stats = (self.store.get("not_whole") or {}).get(period.kind) or ()
            return "The figures from before the leaderboards are still being added." \
                if any(s in open_stats for s in stats) else ""
        firsts = self.store.first_days()
        days = [firsts.get(s) or self.season[2] for s in stats]
        late = [d for d in days if d and d > period.first]
        if not late:
            return ""
        day = max(late)
        return f"Days are kept since {day.day} {day:%b %Y}." if len(days) == 1 else \
            f"Some days are missing: not every figure was kept before {day.day} {day:%b %Y}."

    def when(self, period: periods.Period) -> str:
        if period.kind == "season" and self.season and self.season[2]:
            d = self.season[2]
            return f"This season: since {d.day} {d:%b %Y}"
        return periods.title(period)


def _state_text(period: periods.Period) -> str:
    return "final" if period.closed else "so far"


# ---- the four panels, and the two lists behind a player card ------------------------

_ALL_TITLES = {"today": "Leaders today", "yesterday": "Leaders yesterday", "week": "Leaders this week",
               "lastWeek": "Leaders last week", "month": "Leaders this month", "lastMonth": "Leaders last month",
               "season": "Leaders this season", "all": "Leaders of all time"}


def build_all(store: Store, period_id: str = "week", page: int = 0, now=None) -> Panel:
    """The leader of each board."""
    r = Reader(store, now)
    period = periods.resolve(period_id, r.now)
    page = min(max(page, 0), len(ALL_CELLS) - 1)
    left = periods.dates_text(period.first, period.last) if period.kind == "days" else r.when(period)
    panel = Panel("all", _ALL_TITLES.get(period_id, "Leaders"), left, page=page, pages=len(ALL_CELLS))
    for board_id, kind in ALL_CELLS[page]:
        board = BOARDS[board_id]
        label = board.cell if kind == PLAYERS else {"zombieKills": "Faction kills"}.get(board_id, f"Faction {board.label}")
        top = [e for e in (r.places(board, kind, period) or [])[:1] if e[3] > 0]
        if top:
            row = r.row(top[0], board, kind)
            panel.cells.append(Cell(label, row.text, row.name, 1))
        else:
            panel.cells.append(Cell(label, "", ""))
    if period.kind == "days":
        n = store.active(PLAYERS, period.first, period.last)
        panel.right = f"{_state_text(period)}, {_count(n, 'player')}"
    if not any(c.name for c in panel.cells):
        panel.empty = "Nobody is on a board for this time yet."
    panel.note = r.not_kept(period, [BOARDS[b].stat for b, k in ALL_CELLS[page] if not BOARDS[b].state])
    return r.stamp(panel)


def build_board(store: Store, board_id: str, period_id: str = "week", kind: str = PLAYERS, page: int = 0,
                mark: Optional[int] = None, now=None) -> Panel:
    """Ten places of one board."""
    r = Reader(store, now)
    board = board_of(store, board_id) or BOARDS["reputation"]
    if kind == FACTIONS and not board.factions:
        kind = PLAYERS
    period = periods.resolve(period_id, r.now)
    entries = r.places(board, kind, period)
    waiting = entries is None
    entries = entries or []
    pages = max(1, -(-len(entries) // PAGE))
    page = min(max(page, 0), pages - 1)
    title = board.label if kind == PLAYERS else f"Faction {board.label}"
    left = {"bestDays": "Of this season" if period.kind != "all" else "Of every season",
            "daysSurvived": "Right now", "deeds": "All time"}.get(board.id) or r.when(period)
    panel = Panel("board", title, left, page=page, pages=pages, unit=board.unit)
    panel.rows = [r.row(e, board, kind, mark) for e in entries[page * PAGE:(page + 1) * PAGE]]
    panel.top = max((e[3] for e in entries), default=0)
    count = _count(len(entries), "player" if kind == PLAYERS else "faction")
    panel.right = count if board.state or period.kind != "days" else f"{_state_text(period)}, {count}"
    if waiting:
        panel.right = ""
        old = period.id != "lastWeek"
        panel.empty = "The final list of that week is not kept." if old else "The final list of this week is not here yet."
    elif not entries:
        panel.empty = "Nobody is on this board yet." if not period.closed else "Nobody was on this board."
    live = board.id == "deeds" or (board.id == "reputation" and period.id == "week" and r.ranking_is_current())
    if not live and not board.state and not (board.id == "reputation" and periods.closed_week(period)):
        panel.note = r.not_kept(period, [board.factions if kind == FACTIONS else board.stat])
    return r.stamp(panel, live)


def place_of(store: Store, who: int, board_id: str, period_id: str, now=None) -> int:
    """The place of a player on a board, 0 without one."""
    r = Reader(store, now)
    board = board_of(store, board_id)
    entries = (r.places(board, PLAYERS, periods.resolve(period_id, r.now)) or []) if board else []
    return next((e[0] for e in entries if e[1] == who), 0)


def page_of(store: Store, who: int, board_id: str, period_id: str, now=None) -> Optional[int]:
    """The page of a board a player is on, None when they are not on it."""
    r = Reader(store, now)
    board = board_of(store, board_id)
    entries = (r.places(board, PLAYERS, periods.resolve(period_id, r.now)) or []) if board else []
    return next((i // PAGE for i, e in enumerate(entries) if e[1] == who), None)


def _graph_days(period: periods.Period, season_first: Optional[datetime.date]) -> tuple:
    """The days of the bars: the period's own, else (a day, a season, all time) the 30 up to its end."""
    last = period.last or period.today
    first = period.first
    if first is None or first == last:
        first = last - datetime.timedelta(days=29)
        if season_first and season_first > first and (last - season_first).days >= 6:
            first = season_first
    return first, last


def build_card(store: Store, who: int, period_id: str = "month", graph: str = "zombieKills", page: int = 0,
               now=None) -> Optional[Panel]:
    """One player: every figure with its place, and a bar for each day. None: nobody by that number."""
    r = Reader(store, now)
    person = store.person(who)
    if person is None or person["kind"] != PLAYERS:
        return None
    period = periods.resolve(period_id, r.now)
    page = min(max(page, 0), len(CARD_CELLS) - 1)
    panel = Panel("card", r.name(who), r.when(period), page=page, pages=len(CARD_CELLS), login=person["login"] or "")
    title = next((t for _w, _p, _v, t in store.weeks_of(who, WEEKS[PLAYERS], 1)
                  if t and _w == periods.week_id(r.now.date() - datetime.timedelta(days=7))), None)
    panel.right = ", ".join(x for x in (r.sub(who, PLAYERS), clean(title)) if x)
    for board_id in CARD_CELLS[page]:
        if board_id == "weapon":
            panel.cells.append(Cell("Favourite weapon", clean(person["weapon"], 40) or "None yet"))
            continue
        if board_id == "npcTop":
            panel.cells.append(_top_npc_group(r, who, period))
            continue
        board = BOARDS[board_id]
        entry = next((e for e in r.places(board, PLAYERS, period) or () if e[1] == who), None)
        panel.cells.append(Cell(board.cell, fmt(board.unit, entry[3] if entry else 0),
                                place=entry[0] if entry else 0))
    board = BOARDS.get(graph) if graph in GRAPHS else None
    board = board or BOARDS["zombieKills"]
    first, last = _graph_days(period, r.season[2] if r.season else None)
    panel.bars = store.series(who, board.stat, first, last)
    panel.bars_title = f"{board.label} each day"
    if (first, last) != (period.first, period.last):
        panel.bars_title += f", {periods.dates_text(first, last)}"
    best = max(panel.bars, key=lambda b: b[1], default=None)
    if best and best[1] > 0:
        panel.bars_note = f"best: {fmt(board.unit, best[1])} on {best[0].day} {best[0]:%b}"
    else:
        panel.bars_note = "nothing on these days"
    panel.unit = board.unit
    stats = [BOARDS[b].stat for b in CARD_CELLS[page] if b in BOARDS and not BOARDS[b].state]
    panel.note = r.not_kept(period, stats)
    return r.stamp(panel)


def _top_npc_group(r: Reader, who: int, period: periods.Period) -> Cell:
    best = None
    for stat, rows in r._store_values(period, PLAYERS).items():
        if stat.startswith(NPC):
            value = dict(rows).get(who, 0)
            if value and (best is None or (-value, stat) < best[:2]):
                best = (-value, stat)
    if best is None:
        return Cell("Most fought NPC group", "None yet")
    return Cell("Most fought NPC group", f"{clean(best[1][len(NPC):], 30)}, {int(-best[0]):,}")


def build_lives(store: Store, who: int, now=None) -> Optional[Panel]:
    """The last ten past characters of a player."""
    r = Reader(store, now)
    if store.person(who) is None:
        return None
    panel = Panel("lives", r.name(who), "Past lives, the newest first", unit="d", login=r.login(who))
    for i, life in enumerate(store.lives(who), 1):
        parts = [_count(int(life["kills"] or 0), "zombie")]
        if life["weapon"]:
            parts.append(clean(life["weapon"], 30))
        if life["died"]:
            died = periods.now_local(life["died"])
            parts.append(f"died {died.day} {died:%b %Y}")
        panel.rows.append(Row(i, None, shown(life["name"]), life["days"] or 0, fmt("d", life["days"]), ", ".join(parts)))
    panel.right = _count(len(panel.rows), "life", "lives") if panel.rows else ""
    panel.empty = "" if panel.rows else "No past lives: this is their first one."
    return r.stamp(panel)


def build_weeks(store: Store, who: int, now=None) -> Optional[Panel]:
    """A player's last ten closed weeks of the Reputation ranking."""
    r = Reader(store, now)
    if store.person(who) is None:
        return None
    panel = Panel("weeks", r.name(who), "Reputation of the last weeks", unit="RP", login=r.login(who))
    for week, place, value, title in store.weeks_of(who, WEEKS[PLAYERS]):
        panel.rows.append(Row(place, who, periods.dates_text(*periods.week_days(week)), value, fmt("RP", value),
                              clean(title) if title else ""))
    panel.right = "final" if panel.rows else ""
    panel.empty = "" if panel.rows else "No closed week with this player yet."
    return r.stamp(panel)


def build_winners(store: Store, week: str, now=None) -> Optional[Panel]:
    """The final top five of a closed week, players and factions, with the titles they won."""
    r = Reader(store, now)
    board = BOARDS["reputation"]
    panel = Panel("winners", "Winners of the week", periods.dates_text(*periods.week_days(week)), "final", unit="RP")
    for kind, heading in ((PLAYERS, "Players"), (FACTIONS, "Factions")):
        entries = [(p, w, n, v, t) for p, w, v, n, t in store.week(WEEKS[kind], week)][:5]
        panel.sections.append((heading, [r.row(e, board, kind) for e in entries]))
    if not any(rows for _h, rows in panel.sections):
        return None
    panel.as_of = periods.label("w" + week)
    return panel


# ---- the plain text version ---------------------------------------------------------

def text_lines(panel: Panel) -> list:
    """The panel as plain lines (no Discord markup in here; the caller escapes)."""
    lines = [panel.title, " | ".join(x for x in (panel.left, panel.right) if x)]

    def rows_of(rows):
        for row in rows:
            sub = f" ({row.sub})" if row.sub else ""
            yield f"{row.place}. {row.name}{sub}: {row.text}"

    if panel.empty:
        lines.append(panel.empty)
    if panel.kind == "all" and not panel.empty:
        lines += [f"{c.label}: {c.name}, {c.text}" if c.name else f"{c.label}: nobody yet" for c in panel.cells]
    elif panel.kind == "card":
        lines += [f"{c.label}: {c.text}" + (f" (#{c.place})" if c.place else "") for c in panel.cells]
        lines.append(f"{panel.bars_title}: {panel.bars_note}")
    for heading, rows in panel.sections:
        lines.append(f"{heading}:")
        lines += list(rows_of(rows)) or ["nobody"]
    lines += rows_of(panel.rows)
    lines += [x for x in (panel.note, panel.as_of) if x]
    return lines


def alt_text(panel: Panel, limit: int = 256) -> str:
    """The picture's description: as many whole lines as fit."""
    out = ""
    for line in text_lines(panel):
        more = f"{out}{' ' if out.endswith(':') else '. '}{line}" if out else line
        if len(more) > limit:
            break
        out = more
    return out or panel.title[:limit]
