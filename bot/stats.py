"""stats.py: the leaderboard panels (/leaderboard, /stats), the message that updates itself, the weekly winners.

The figures are the bot's copy of BLib2's leaderboards (`lb_sync` copies, `lb_boards` puts a panel together, `lb_draw`
paints it, `lb_views` adds the menus). Nothing here reads the game server, so the panels also answer while it is off.

/leaderboard and /stats post for everyone. A click on such a message answers only the one who clicked; that private
answer changes in place with the next click, and its "Show in channel" button posts it for all. Buttons carry their own
state, so they still work after the bot restarts.
"""

from __future__ import annotations

import asyncio
import io
import time
from collections import OrderedDict
from dataclasses import replace
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import lb_boards
import lb_draw
import lb_periods as periods
import lb_store
import lb_views
import survivors
from command_panel import PrivateInteraction
from lb_boards import BOARDS
from lb_store import FACTIONS, PLAYERS
from lb_views import State

NO_PINGS = discord.AllowedMentions.none()
LIVE_MINUTES = 10
AVATAR_PIXELS = 256
_AVATAR_KEEP = 6 * 3600             # seconds an avatar is used before it is fetched again
_AVATAR_WAIT = 3                    # seconds a panel waits for pictures it does not have yet
_SHOW_EVERY = 20                    # seconds between two "Show in channel" of one person
_PICTURES = 12                      # finished pictures kept (about 300 KB each)

# Position badges of the text leaderboards (weekly_rp.py): medals on the podium, keycaps after.
_MEDALS = ("\U0001f947", "\U0001f948", "\U0001f949")
_KEYCAPS = ("4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "\U0001f51f")

_NOT_LINKED = ("Your Discord account is not linked to a player yet. Link it with `/linkme`, or look up a player with "
               "`/stats player:<name>`.")


def _badge(position: int) -> str:
    if position <= 3:
        return _MEDALS[position - 1]
    return _KEYCAPS[position - 4]


class Say(Exception):
    """A text for the player in place of a panel."""


class StatsCog(commands.Cog):
    def __init__(self, bot, store: Optional[lb_store.Store] = None):
        self.bot = bot
        self.store = store or lb_store.get()
        self._drawing = asyncio.Semaphore(1)       # one picture at a time: the VPS is small
        self._pictures: OrderedDict = OrderedDict()
        self._avatars: dict = {}                   # login -> (time, bytes or None)
        self._shown: dict = {}                     # user id -> time of the last "Show in channel"
        self._live_text = None
        self._half_week = ""                       # a closed week that had only one of its two lists
        self._said = ""

    async def cog_load(self) -> None:
        self._live_loop.start()
        self._winners_loop.start()

    def cog_unload(self) -> None:
        self._live_loop.cancel()
        self._winners_loop.cancel()

    def _log(self, line: str) -> None:
        if line != self._said:
            print(f"[Stats] {line}")
        self._said = line

    # ---- who is who ------------------------------------------------------------------

    def _ranks(self):
        return self.bot.get_cog("RankSync")

    def _login_of(self, user_id: int) -> Optional[str]:
        cog = self._ranks()
        return cog.pz_username_for_discord_id(user_id) if cog else None

    async def _own(self, user_id: int) -> int:
        """The player linked to a Discord member. Say when there is none."""
        login = self._login_of(user_id)
        if not login:
            raise Say(_NOT_LINKED)
        who = await asyncio.to_thread(self.store.find_player, login)
        if who is None:
            raise Say(f"You are linked to **{discord.utils.escape_markdown(login)}**, but the leaderboards have no "
                      "figures for that name yet.")
        return who

    async def _avatar(self, login: str) -> Optional[bytes]:
        cog = self._ranks()
        user_id = cog.discord_id_for_pz_username(login) if cog else None
        if not user_id:
            return None
        linked = cog.pz_username_for_discord_id(user_id) or login
        if linked != login and await asyncio.to_thread(self._two_players, linked, login):
            return None                            # "Tess" and "tess" are two players: the link is the other one's
        try:
            guild = self.bot.get_guild(self.bot.config.GUILD_ID)
            user = (guild.get_member(user_id) if guild else None) or self.bot.get_user(user_id) \
                or await self.bot.fetch_user(user_id)
            return await user.display_avatar.replace(size=AVATAR_PIXELS, static_format="png").read()
        except (discord.DiscordException, ValueError) as e:
            print(f"[Stats] no avatar for {login}: {type(e).__name__}: {e}")
            return None

    def _two_players(self, a: str, b: str) -> bool:
        return self.store.find_player(a) != self.store.find_player(b)

    async def _faces(self, panel: lb_boards.Panel) -> dict:
        """The avatars of a panel's players."""
        logins = {r.login for r in panel.rows if panel.kind == "board"} | {panel.login}
        logins |= {r.login for _h, rows in panel.sections for r in rows}
        return await self.faces(logins)

    async def faces(self, logins: set) -> dict:
        """{login: avatar}. What does not come in time is there for the next picture."""
        logins.discard("")
        now = time.monotonic()
        for login in [k for k, (at, _p) in self._avatars.items() if now - at > _AVATAR_KEEP]:
            del self._avatars[login]

        async def fetch(login):
            self._avatars[login] = (time.monotonic(), await self._avatar(login))

        new = [asyncio.create_task(fetch(x)) for x in logins if x not in self._avatars]
        if new:
            await asyncio.wait(new, timeout=_AVATAR_WAIT)
        return {x: self._avatars[x][1] for x in logins if x in self._avatars and self._avatars[x][1]}

    # ---- a panel ------------------------------------------------------------------------

    async def _panel(self, state: State) -> lb_boards.Panel:
        try:
            panel = await asyncio.to_thread(lb_views.make_panel, self.store, state)
        except ValueError as e:
            raise Say(str(e)) from None
        if panel is None:
            raise Say("That week or player is not in the leaderboards any more.")
        return panel

    async def _picture(self, panel: lb_boards.Panel) -> bytes:
        faces = await self._faces(panel)
        key = (repr(panel), tuple(sorted(faces)))
        async with self._drawing:
            data = self._pictures.pop(key, None)
            if data is None:
                data = await asyncio.to_thread(lb_draw.render, panel, faces)
            self._pictures[key] = data
            while len(self._pictures) > _PICTURES:
                self._pictures.popitem(last=False)
        return data

    async def _record(self, state: State, user_id: int) -> Optional[tuple]:
        """(picture, alt text) of a player's drawn record, None when there is none: then the plain card is shown."""
        cog = self.bot.get_cog("Survivors")
        if cog is None:
            return None
        try:
            return await cog.record_picture(state.who, user_id)
        except survivors.Say as e:
            raise Say(str(e)) from None

    async def _message(self, state: State, private: bool, line: str = "", panel=None, user_id: int = 0) -> tuple:
        """-> (view, file) of a panel. `user_id`: who asks; their own record holds what others do not see."""
        if state.view == "r":
            record = await self._record(state, user_id)
            if record is None:
                state = replace(state, view="c")
            else:
                panel = await self._panel(state)
                own = private and self._login_of(user_id) is not None and await self._own(user_id) == state.who
                view = lb_views.build_view(state, panel, "record.jpg", private, ([], {}), line, record[1],
                                           tuple(self.bot.get_cog("Survivors").own_buttons()) if own else ())
                return view, discord.File(io.BytesIO(record[0]), filename="record.jpg")
        panel = panel or await self._panel(state)
        data = await self._picture(panel)
        choices = await asyncio.to_thread(lb_views.menu_choices, self.store, state)
        view = lb_views.build_view(state, panel, "leaderboard.jpg", private, choices, line)
        return view, discord.File(io.BytesIO(data), filename="leaderboard.jpg")

    # ---- commands -----------------------------------------------------------------------

    async def _command(self, interaction, state: State) -> None:
        """Post a panel as the answer to a slash command (or a button of the player panel: private)."""
        private = isinstance(interaction, PrivateInteraction)
        if state.view == "r" and not private and await self._mine_and_drawn(interaction.user.id, state.who):
            private = True                                 # your own record shows your skills and wallet: only to you
            await interaction.response.defer(ephemeral=True)
        else:
            await interaction.response.defer()
        try:
            view, file = await self._message(state, private, user_id=interaction.user.id)
        except Say as e:
            await interaction.followup.send(str(e), allowed_mentions=NO_PINGS)
            return
        await interaction.followup.send(view=view, file=file, allowed_mentions=NO_PINGS)

    async def _mine_and_drawn(self, user_id: int, who: int) -> bool:
        cog = self.bot.get_cog("Survivors")
        login = self._login_of(user_id)
        return bool(cog and cog.on() and login) and await asyncio.to_thread(self.store.find_player, login) == who

    async def _refuse(self, interaction, text: str) -> None:
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS)

    @app_commands.command(name="leaderboard", description="The leaderboards: every leader, or one board with its places.")
    @app_commands.describe(board="One board (leave empty for the leaders of all boards)",
                           period="The time (default this week)",
                           show="Players or factions (Reputation, zombie kills and Deeds have both)",
                           npc_group="With NPC kills: one group",
                           dates="Your own dates instead: 2026-12-01 to 2026-12-10")
    @app_commands.choices(
        board=[app_commands.Choice(name=b.label, value=b.id) for b in BOARDS.values()],
        period=[app_commands.Choice(name=periods.label(p), value=p) for p in periods.NAMED],
        show=[app_commands.Choice(name="Players", value=PLAYERS), app_commands.Choice(name="Factions", value=FACTIONS)])
    async def cmd_leaderboard(self, interaction: discord.Interaction,
                              board: Optional[app_commands.Choice[str]] = None,
                              period: Optional[app_commands.Choice[str]] = None,
                              show: Optional[app_commands.Choice[str]] = None,
                              npc_group: Optional[str] = None,
                              dates: Optional[str] = None) -> None:
        when = period.value if period else "week"
        if dates:
            try:
                when = periods.parse_range(dates)
            except ValueError as e:
                await self._refuse(interaction, f"❌ {e}")
                return
        kind = show.value if show else PLAYERS
        if npc_group:
            groups = await asyncio.to_thread(lb_boards.npc_groups, self.store)
            wanted = next((g for g, label in groups.items() if npc_group == g or npc_group.lower() == label.lower()), None)
            if wanted is None:
                await self._refuse(interaction, "❌ No NPC group by that name is on the leaderboards.")
                return
            state = State("b", when, wanted)
        elif board is None and kind == PLAYERS:
            state = State("a", when)
        else:
            state = State("b", when, board.value if board else "reputation", kind)
        await self._command(interaction, state)

    @cmd_leaderboard.autocomplete("npc_group")
    async def _npc_names(self, _interaction: discord.Interaction, current: str) -> list:
        groups = await asyncio.to_thread(lb_boards.npc_groups, self.store)
        return [app_commands.Choice(name=label[:100], value=g) for g, label in groups.items()
                if current.lower() in label.lower()][:25]

    @app_commands.command(name="stats", description="A player's record: figures, places, skills. With a period: the graph by day.")
    @app_commands.describe(player="The player's in-game (login) name; leave empty for your own card",
                           period="A time: opens the figures and the graph by day instead of the record")
    @app_commands.choices(period=[app_commands.Choice(name=periods.label(p), value=p) for p in periods.NAMED])
    async def cmd_stats(self, interaction: discord.Interaction, player: Optional[str] = None,
                        period: Optional[app_commands.Choice[str]] = None) -> None:
        try:
            if player:
                who = await asyncio.to_thread(self.store.find_player, player)
                if who is None:
                    raise Say(f"The leaderboards have no player called **{discord.utils.escape_markdown(player[:60])}**.")
            else:
                who = await self._own(interaction.user.id)
        except Say as e:
            await self._refuse(interaction, str(e))
            return
        await self._command(interaction, State("c", period.value, "zombieKills", who=who) if period
                            else State("r", "season", "zombieKills", who=who))

    @cmd_stats.autocomplete("player")
    async def _player_names(self, _interaction: discord.Interaction, current: str) -> list:
        logins = await asyncio.to_thread(self.store.logins)
        found = [x for x in logins if current.lower() in x.lower() and lb_boards.shown(x) == lb_boards.clean(x)]
        found.sort(key=lambda x: not x.lower().startswith(current.lower()))
        return [app_commands.Choice(name=x[:100], value=x[:100]) for x in found[:25]]

    # ---- clicks -----------------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type not in (discord.InteractionType.component, discord.InteractionType.modal_submit):
            return
        data = interaction.data or {}
        custom_id = data.get("custom_id") or ""
        if not custom_id.startswith(lb_views.PREFIX):
            return
        try:
            action, state = lb_views.parse_id(custom_id)
            await self._click(interaction, action, state, data)
        except Say as e:
            await self._tell(interaction, str(e))
        except Exception as e:
            print(f"[Stats] {custom_id}: {type(e).__name__}: {e}")
            await self._tell(interaction, "⚠️ That did not work. Try `/leaderboard` again.")

    async def _tell(self, interaction, text: str) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_PINGS)
            else:
                await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS)
        except discord.HTTPException as e:
            print(f"[Stats] could not answer: {e}")

    async def _click(self, interaction, action: str, state: State, data: dict) -> None:
        chosen = (data.get("values") or [""])[0]
        if action == "text":
            panel = await self._panel(state)
            await interaction.response.send_message(lb_views.text_message(panel), ephemeral=True,
                                                    allowed_mentions=NO_PINGS)
            return
        if action == "show":
            await self._show(interaction, state)
            return
        if action == "time" and chosen == lb_views.PICK:
            await interaction.response.send_modal(lb_views.DatesForm(state))
            return
        if action == "dates":
            values = lb_views.form_values(data)
            try:
                period = periods.parse_range(f"{values.get('first', '')} to {values.get('last', '')}")
            except ValueError as e:
                raise Say(f"❌ {e}") from None
            state = replace(state, period=period, page=0)
        elif action == "time":
            state = replace(state, period=chosen, page=state.page if state.view == "c" else 0)
        elif action in ("board", "npc"):
            state = lb_views.pick_board(state, chosen)
        elif action == "graph":
            state = replace(state, board=chosen)
        elif action == "mine":
            state = await self._mine(interaction.user.id, state)
        elif not action.startswith("go"):
            raise ValueError(f"unknown action {action}")
        await self._answer(interaction, state)

    async def _mine(self, user_id: int, state: State) -> State:
        who = await self._own(user_id)
        if state.view == "a":
            return State("c", state.period, "zombieKills", who=who)
        page = await asyncio.to_thread(lb_boards.page_of, self.store, who, state.board, state.period)
        if page is None:
            raise Say("You are not on this board for this time yet.")
        return replace(state, kind=PLAYERS, who=who, page=page)

    async def _answer(self, interaction, state: State) -> None:
        """A click on a public message gets an answer of its own, only for the one who clicked. A click on that
        answer changes it."""
        message = interaction.message
        if message is not None and message.flags.ephemeral:
            await interaction.response.defer()
        else:
            await interaction.response.defer(ephemeral=True, thinking=True)
        view, file = await self._message(state, True, user_id=interaction.user.id)
        await interaction.edit_original_response(view=view, attachments=[file], allowed_mentions=NO_PINGS)

    async def _show(self, interaction, state: State) -> None:
        now = time.monotonic()
        if now - self._shown.get(interaction.user.id, -_SHOW_EVERY) < _SHOW_EVERY:
            raise Say("One moment: you just posted a panel.")
        self._shown = {u: t for u, t in self._shown.items() if now - t < _SHOW_EVERY}
        self._shown[interaction.user.id] = now
        await interaction.response.defer(thinking=True)          # not ephemeral: this answer is for the channel
        view, file = await self._message(state, False, f"-# Shown by {interaction.user.mention}",
                                         user_id=interaction.user.id)
        await interaction.followup.send(view=view, file=file, allowed_mentions=NO_PINGS)

    # ---- the message that updates itself --------------------------------------------------------

    def _channel(self, *names: str):
        """The first of these channel settings that is set. -> (id, channel or None)."""
        for name in names:
            channel_id = int(getattr(self.bot.config, name, 0) or 0)
            if channel_id:
                return channel_id, self.bot.get_channel(channel_id)
        return 0, None

    async def update_live(self) -> None:
        """Bring the "All boards" message up to date; post it when it is not there (any more)."""
        channel_id, channel = self._channel("LEADERBOARD_CHANNEL_ID")
        if not channel_id or not self.bot.features.is_enabled("leaderboard_message"):
            return
        if channel is None:
            self._log("the bot cannot see LEADERBOARD_CHANNEL_ID")
            return
        if await asyncio.to_thread(self.store.season) is None:
            return                                          # nothing copied yet
        state = State("a")
        panel = await self._panel(state)
        text = repr(panel)
        note = await asyncio.to_thread(self.store.get, "live_message") or {}
        if note.get("channel") == channel_id:
            if text == self._live_text:
                return
            try:
                view, file = await self._message(state, False, panel=panel)
                await channel.get_partial_message(note["id"]).edit(view=view, attachments=[file],
                                                                   allowed_mentions=NO_PINGS)
                self._live_text = text
                return
            except discord.NotFound:
                pass                                        # deleted: a new one below
        view, file = await self._message(state, False, panel=panel)
        message = await channel.send(view=view, file=file, allowed_mentions=NO_PINGS)
        await asyncio.to_thread(self.store.set, "live_message", {"channel": channel_id, "id": message.id})
        self._live_text = text

    @tasks.loop(minutes=LIVE_MINUTES)
    async def _live_loop(self):
        try:
            await self.update_live()
        except Exception as e:
            self._log(f"leaderboard message: {type(e).__name__}: {e}")

    # ---- the winners of a closed week --------------------------------------------------------------

    async def post_winners(self, now=None) -> bool:
        """Post last week's winners once its final list is here. -> posted."""
        week = periods.week_id(periods.resolve("lastWeek", now).first)
        lists = [await asyncio.to_thread(self.store.week, lb_boards.WEEKS[k], week) for k in (PLAYERS, FACTIONS)]
        posted = await asyncio.to_thread(self.store.get, "winners_posted")
        if posted is None:
            if "weeks.json" not in await asyncio.to_thread(self.store.files):
                return False
            # the first look at a server's weeks: what is closed by now was news some time ago
            posted = week if any(lists) else ""
            await asyncio.to_thread(self.store.set, "winners_posted", posted)
        if week <= posted or not any(lists):
            return False
        channel_id, channel = self._channel("WEEKLY_WINNERS_CHANNEL_ID", "LEADERBOARD_CHANNEL_ID")
        if not channel_id or not self.bot.features.is_enabled("weekly_winners"):
            return False
        if channel is None:
            self._log("the bot cannot see the channel of the weekly winners")
            return False
        if not all(lists) and self._half_week != week:
            self._half_week = week                          # the other list may be one copy behind: next time
            return False
        view, file = await self._message(State("v", "w" + week), False)
        # noted before it is sent: a crash in between loses a post, it never makes two
        await asyncio.to_thread(self.store.set, "winners_posted", week)
        try:
            await channel.send(view=view, file=file, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            await asyncio.to_thread(self.store.set, "winners_posted", posted)
            raise
        return True

    @tasks.loop(minutes=LIVE_MINUTES)
    async def _winners_loop(self):
        try:
            await self.post_winners()
        except Exception as e:
            self._log(f"weekly winners: {type(e).__name__}: {e}")

    @_live_loop.before_loop
    @_winners_loop.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsCog(bot))
    print("[Stats] Extension loaded.")
