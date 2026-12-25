"""lb_views.py: the menus and buttons under the leaderboard pictures.

Nothing about a message is remembered: every menu and button carries in its custom id the panel it belongs to (`State`),
so they all still work after the bot restarts. `stats.py` hears the clicks.

  lb:go<n>:<state>      a button that opens the panel <state>
  lb:<action>:<state>   a menu (board, time, npc, graph), the dates form (dates), or mine, text, show

A custom id holds 100 characters. A player is in there by the row number of leaderboards.db, never by a key or Steam ID.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

import discord

import lb_boards
import lb_periods as periods
from lb_boards import BOARDS, Panel
from lb_store import FACTIONS, PLAYERS, Store

PREFIX = "lb:"
GREY, BLUE = discord.ButtonStyle.secondary, discord.ButtonStyle.primary
PICK = "pick"                          # the menu entry that opens the dates form
_QUICK = (("today", "Today"), ("week", "Week"), ("month", "Month"), ("season", "Season"), ("all", "All time"))
_STATE_TIMES = ("season", "all")       # what a board without days (longest life) can be asked for
_NO_TIME = ("daysSurvived", "deeds")   # boards that only know "now"


@dataclass(frozen=True)
class State:
    """Which panel: view a (all boards), b (one board), c (card), r (the resident's record: the same player as a
    drawn sheet, by survivors.py), l (past lives), w (last weeks), v (winners)."""
    view: str
    period: str = "week"
    board: str = "reputation"          # on a card: the graph's figure; for the winners: nothing
    kind: str = PLAYERS
    who: int = 0                       # b: the row to mark; c, l, w: the player
    page: int = 0

    def text(self) -> str:
        return "|".join((self.view, self.period, self.board, self.kind, str(self.who), str(self.page)))

    @classmethod
    def parse(cls, text: str) -> "State":
        """ValueError for anything the bot did not write."""
        view, period, board, kind, who, page = text.split("|")
        if view not in "abclwvr" or len(view) != 1 or kind not in (PLAYERS, FACTIONS):
            raise ValueError("not a leaderboard panel")
        return cls(view, period, board, kind, int(who), int(page))


def parse_id(custom_id: str) -> tuple:
    """-> (action, State). ValueError for another id."""
    prefix, action, state = custom_id.split(":", 2)
    if prefix + ":" != PREFIX:
        raise ValueError("not a leaderboard button")
    return action, State.parse(state)


def make_panel(store: Store, state: State, now=None) -> Optional[Panel]:
    """What a state shows. None: the player or week is not known."""
    if state.view == "a":
        return lb_boards.build_all(store, state.period, state.page, now)
    if state.view == "b":
        return lb_boards.build_board(store, state.board, state.period, state.kind, state.page, state.who or None, now)
    if state.view in "cr":                 # the record's own texts are the same player's card
        return lb_boards.build_card(store, state.who, state.period, state.board, state.page, now)
    if state.view == "l":
        return lb_boards.build_lives(store, state.who, now)
    if state.view == "w":
        return lb_boards.build_weeks(store, state.who, now)
    return lb_boards.build_winners(store, state.period[1:], now)


def pick_board(state: State, board: str) -> State:
    """The state after a board was chosen from a menu: the first page, and a time that board has."""
    known = BOARDS.get(board)
    kind = state.kind if known is not None and known.factions else PLAYERS
    period = state.period
    if board != "reputation" and period.startswith("w20"):
        first, last = periods.week_days(period[1:])
        period = periods.range_id(first, last)
    return State("b", period, board, kind)


# ---- the parts ---------------------------------------------------------------------

def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _menu(action: str, state: State, placeholder: str, options: list, chosen: str) -> discord.ui.ActionRow:
    select = discord.ui.Select(custom_id=f"{PREFIX}{action}:{state.text()}", placeholder=_short(placeholder, 150))
    for value, label in options[:25]:
        select.add_option(label=_short(label, 100), value=value, default=value == chosen)
    return discord.ui.ActionRow(select)


def _board_menu(state: State, chosen: str, placeholder: str = "Open a board") -> discord.ui.ActionRow:
    return _menu("board", state, placeholder, [(b.id, b.label) for b in BOARDS.values()], chosen)


def _time_menu(state: State, weeks: list) -> Optional[discord.ui.ActionRow]:
    board = BOARDS.get(state.board) if state.view == "b" else None
    if board is not None and board.state:
        if board.id in _NO_TIME:
            return None
        chosen = state.period if state.period == "all" else "season"
        return _menu("time", state, "Time", [(p, periods.label(p)) for p in _STATE_TIMES], chosen)
    options = [(p, periods.label(p)) for p in periods.NAMED] + [(PICK, "Pick dates…")]
    if board is not None and board.id == "reputation":
        for week in weeks:
            options.append(("w" + week, f"{periods.label('w' + week)}: {periods.dates_text(*periods.week_days(week))}"))
    if state.period not in dict(options):
        options.insert(0, (state.period, periods.label(state.period)))
    return _menu("time", state, "Time", options, state.period)


def _npc_menu(state: State, groups: dict) -> Optional[discord.ui.ActionRow]:
    if state.view != "b" or not groups or not (state.board == "npcKills" or state.board in groups):
        return None
    return _menu("npc", state, "NPC group", [("npcKills", "All NPCs"), *groups.items()], state.board)


class _Buttons:
    """Rows of buttons; a "go" button gets a number, since two may open the same panel."""

    def __init__(self):
        self.rows, self.n = [[]], 0

    def go(self, label: str, state: State, on: bool = False, off: bool = False) -> None:
        self.n += 1
        self._add(label, f"go{self.n}", state, on, off)

    def do(self, action: str, label: str, state: State) -> None:
        self._add(label, action, state)

    def _add(self, label, action, state, on=False, off=False) -> None:
        self.rows[-1].append(discord.ui.Button(label=label, style=BLUE if on else GREY, disabled=off,
                                               custom_id=f"{PREFIX}{action}:{state.text()}"))

    def line(self) -> None:
        self.rows.append([])

    def finish(self, state: State, private: bool) -> list:
        """The text version, and on an answer only one person sees: a button that posts it for all."""
        self.do("text", "Text", state)
        if private:
            self.do("show", "Show in channel", state)
        return [discord.ui.ActionRow(*row) for row in self.rows if row]


def _controls(state: State, panel: Panel, private: bool, choices: tuple, own: bool = False) -> list:
    b, menus, (weeks, groups) = _Buttons(), [], choices
    if state.view == "a":
        menus.append(_board_menu(state, ""))
        for period, label in _QUICK:
            b.go(label, replace(state, period=period), on=period == state.period)
        b.line()
        b.do("mine", "My card", state)
        other = 1 - state.page
        b.go("More boards" if other else "First boards", replace(state, page=other))
    elif state.view == "b":
        board = BOARDS.get(state.board)
        menus.append(_board_menu(state, state.board if board else "npcKills", "Board"))
        menus.append(_npc_menu(state, groups))
        menus.append(_time_menu(state, weeks))
        two = board is not None and bool(board.factions)
        first = replace(state, page=0, who=0)
        kind = state.kind if two else PLAYERS
        b.go("Players", replace(first, kind=PLAYERS), on=kind == PLAYERS)
        b.go("Factions", replace(first, kind=FACTIONS), on=kind == FACTIONS, off=not two)
        b.do("mine", "My place", state)
        b.go("Previous 10", replace(state, page=max(0, panel.page - 1)), off=panel.page == 0)
        b.go("Next 10", replace(state, page=panel.page + 1), off=panel.page + 1 >= panel.pages)
        b.line()
        quick = state.period if state.period in lb_boards._ALL_TITLES else "week"
        b.go("All boards", State("a", quick))
    elif state.view == "c":
        menus.append(_time_menu(state, weeks))
        menus.append(_menu("graph", state, "Graph", [(g, f"Graph: {BOARDS[g].label}") for g in lb_boards.GRAPHS],
                           state.board))
        b.go("Past lives", replace(state, view="l"))
        b.go("Last weeks", replace(state, view="w"))
        other = 1 - panel.page
        b.go("More figures" if other else "First figures", replace(state, page=other))
        b.line()
        b.go("Record", replace(state, view="r", page=0))
        b.go("All boards", State("a"))
    elif state.view == "r":
        b.go("Figures and graph", replace(state, view="c"))
        b.go("Past lives", replace(state, view="l"))
        b.go("Last weeks", replace(state, view="w"))
        b.go("All boards", State("a"))
        b.line()
        if own:
            b.rows[-1].append(discord.ui.Button(label="Let others see my skills and wallet, or stop it", style=GREY,
                                                custom_id="sv:share"))
    elif state.view in "lw":
        b.go("Back to the card", replace(state, view="c"))
        b.go("Last weeks" if state.view == "l" else "Past lives", replace(state, view="w" if state.view == "l" else "l"))
    else:
        b.go("All players", State("b", state.period))
        b.go("All factions", State("b", state.period, kind=FACTIONS))
        b.go("All boards", State("a"))
    return [m for m in menus if m is not None] + b.finish(state, private)


def menu_choices(store: Store, state: State) -> tuple:
    """What the menus of a board read from the store: (closed weeks, NPC groups)."""
    return store.week_ids(lb_boards.WEEKS[state.kind]), lb_boards.npc_groups(store)


def build_view(state: State, panel: Panel, picture: str, private: bool, choices: tuple,
               line: str = "", alt: str = "", own: bool = False) -> discord.ui.LayoutView:
    """The message: the picture (an attachment called `picture`), then its menus and buttons.

    The view is stopped at once: discord.py then does not keep it, and the clicks come to `stats.py` alone.
    Call it on the event loop: a view made on another thread cannot be stopped."""
    view = discord.ui.LayoutView(timeout=None)
    if line:
        view.add_item(discord.ui.TextDisplay(line))
    view.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(
        f"attachment://{picture}", description=(alt or lb_boards.alt_text(panel))[:256])))
    for row in _controls(state, panel, private, choices, own):
        view.add_item(row)
    view.stop()
    return view


def text_message(panel: Panel, limit: int = 1900) -> str:
    """The plain text version. In a code block, so no name can become a mention, a link or bold text."""
    out = []
    for line in lb_boards.text_lines(panel):
        line = line.replace("`", "'")
        if sum(len(x) + 1 for x in out) + len(line) > limit:
            break
        out.append(line)
    return "```text\n" + "\n".join(out) + "\n```"


class DatesForm(discord.ui.Modal):
    """The two dates. Answered by `stats.py` like every other click, so it is not lost at a restart."""

    def __init__(self, state: State):
        super().__init__(title="Pick dates", custom_id=f"{PREFIX}dates:{state.text()}")
        try:
            period = periods.resolve(state.period)
            first, last = period.first or period.today, period.last or period.today
        except ValueError:
            first = last = periods.now_local().date()
        for custom_id, label, value in (("first", "First day (Philippine time)", first), ("last", "Last day", last)):
            self.add_item(discord.ui.Label(text=label, component=discord.ui.TextInput(
                custom_id=custom_id, default=value.isoformat(), placeholder="2026-12-25", min_length=8, max_length=10)))


def form_values(data) -> dict:
    """{custom id: value} of a sent form."""
    out = {}
    if isinstance(data, dict):
        if "value" in data and "custom_id" in data:
            out[data["custom_id"]] = data["value"]
        data = [data.get("components"), data.get("component")]
    for part in data or ():
        if isinstance(part, (dict, list)):
            out.update(form_values(part))
    return out
