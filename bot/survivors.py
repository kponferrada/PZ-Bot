"""survivors.py: the survivor cards (/whoami, /scoreboard, /economy, the record in /stats, memorials, milestones).

`survivor_records` puts the words and figures of a card together, `survivor_draw` has it drawn in a process of its own,
and this cog copies BLib2's character and wallet files, answers the commands and posts the milestones. `stats.py` asks
for the resident's record, `death_log.py` for the memorial.

What a button does is in its custom id, so the buttons still work after a restart:
  sv:show:<card>|<who>   post what an answer only one person sees        sv:mine   your own line in the treasury
  sv:studio              open the survivor studio
  sv:share               let others see your skills, traits and wallet, or stop it
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import time
from collections import OrderedDict
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import death_card
import game_files
import lb_boards
import lb_store
import season
import sftp_client
import survivor_draw
import survivor_files
import survivor_records as records
from command_panel import PrivateInteraction
from lb_views import State

EVERY_SECONDS = 120
WAIT_BETWEEN = 30                    # seconds between two newly drawn cards of one person
SECONDS_FOR_PEOPLE = 10              # what is not drawn by then shows the Discord picture
KEPT = 16                            # finished cards kept in memory (0.2 to 1 MB each)
MOST_NEWS = 5                        # milestones in one round
PREFIX = "sv:"
TOWNS = {"MD": "Muldraugh", "WP": "West Point", "RS": "Riverside", "RW": "Rosewood", "MR": "March Ridge", "VS": "Valley Station",
         "LV": "Louisville"}                 # death_card writes them short
NO_PINGS = discord.AllowedMentions.none()
NOT_LINKED = "Your Discord account is not linked to a player yet. Link it with `/linkme`."
OFF = "The survivor cards are turned off right now."


class Say(Exception):
    """A text for the player in place of a card."""


class Survivors(commands.Cog):
    def __init__(self, bot, store=None, files=None, drawer=None):
        self.bot = bot
        self.store = store or lb_store.get()
        self.files = files or survivor_files.Store()
        self.drawer = drawer or survivor_draw.Drawer(survivor_draw.folders(getattr(bot.config, "SURVIVOR_ART_DIRS", "")))
        self._cards: OrderedDict = OrderedDict()          # hash of the request -> JPEG
        self._drawn: dict = {}                            # user id -> when a card was last drawn for them
        self._shown: dict = {}
        self._seen = None                                 # what the last look at the milestones was made of
        self._said = ""

    async def cog_load(self) -> None:
        if not self.drawer.possible():
            print("[Survivors] numpy is not installed: no survivor cards (pip install -r requirements.txt)")
        elif not self.drawer.art:
            print("[Survivors] SURVIVOR_ART_DIRS is not set: cards show Discord pictures")
        self._loop.start()

    def cog_unload(self) -> None:
        self._loop.cancel()
        self.drawer.close()
        self.files.close()

    def _log(self, line: str) -> None:
        if line != self._said:
            print(f"[Survivors] {line}")
        self._said = line

    def on(self, feature: str = "survivor_cards") -> bool:
        return self.bot.features.is_enabled(feature) and self.drawer.possible()

    # ---- BLib2's files -------------------------------------------------------------------

    async def _read(self, name: str) -> tuple:
        """([path, size, time], bytes) of a file when it is a new one, else (.., None). Noted with _taken once it is used."""
        path, st = await game_files.resolve_read(name)
        version = [path, *(st or ())]
        if st is None or version == await asyncio.to_thread(self.files.get, f"file {name}"):
            return version, None
        if st[0] > survivor_files.MAX_BYTES:
            raise survivor_files.BadFile(f"{name} is too large")
        return version, await sftp_client.get().read_bytes(path)

    async def _taken(self, name: str, version: list) -> None:
        await asyncio.to_thread(self.files.set, f"file {name}", version)

    async def copy_files(self) -> None:
        version, data = await self._read(survivor_files.ECONOMY)
        if data is not None:
            await asyncio.to_thread(self.files.set, "economy", await asyncio.to_thread(survivor_files.read_economy, data))
            await self._taken(survivor_files.ECONOMY, version)
        version, data = await self._read(survivor_files.INDEX)
        if data is None:
            return
        index = await asyncio.to_thread(survivor_files.read_index, data)
        todo, folder, failed = await asyncio.to_thread(self.files.wanted, index), version[0].rsplit("/", 1)[0], 0
        for what, key, at, name in todo:
            try:
                doc = survivor_files.read_character(await sftp_client.get().read_bytes(f"{folder}/{name}"), key)
                await asyncio.to_thread(self.files.put, what, key, at, doc)
            except survivor_files.BadFile as e:           # half-written: the next round
                failed += 1
                self._log(f"a character file was not taken: {e}")
        await asyncio.to_thread(self.files.forget_others, index)
        if not failed and not await asyncio.to_thread(self.files.wanted, index, 1):
            await self._taken(survivor_files.INDEX, version)

    @tasks.loop(seconds=EVERY_SECONDS)
    async def _loop(self):
        for job in (self.copy_files, self.post_news):
            try:
                await job()
            except sftp_client.SftpError as e:
                self._log(f"cannot read the server: {e}")
            except Exception as e:
                self._log(f"{job.__name__}: {type(e).__name__}: {e}")

    @_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # ---- a card -----------------------------------------------------------------------------

    def _stats(self):
        return self.bot.get_cog("StatsCog")

    def _login_of(self, user_id: int) -> Optional[str]:
        cog = self.bot.get_cog("RankSync")
        return cog.pz_username_for_discord_id(user_id) if cog else None

    async def who_of(self, user_id: int) -> Optional[int]:
        """The player a Discord member is linked to."""
        login = self._login_of(user_id)
        return await asyncio.to_thread(self.store.find_player, login) if login else None

    async def make(self, build, *args):
        """Put a card together off the event loop: build(book, *args)."""
        def work():
            return build(records.Book(self.store, self.files, season.load_state().get("season") or ""), *args)
        return await asyncio.to_thread(work)

    async def draw(self, card: records.Card, user_id: int = 0) -> bytes:
        """The JPEG of a card. NotDrawn when there is none; Say when this person has to wait."""
        stats = self._stats()
        logins = {p.login for p in card.cast.values() if p.login}         # the Discord picture is there if drawing fails
        faces = await stats.faces(logins) if stats and logins else {}
        cast = {place: {"name": p.name, "look": p.look if self.drawer.art else None, "pose": p.pose, "at": p.at,
                        "face": base64.b64encode(faces[p.login]).decode() if faces.get(p.login) else None}
                for place, p in card.cast.items()}
        ask = {"card": card.card, "record": card.record, "cast": cast, "prop": card.prop}
        same = {**ask, "cast": {k: {**c, "face": None} if c["look"] else c for k, c in cast.items()}}
        key = hashlib.sha256(json.dumps(same, sort_keys=True).encode()).hexdigest()
        if key in self._cards:
            self._cards.move_to_end(key)
            return self._cards[key]
        now = time.monotonic()
        if user_id:
            left = WAIT_BETWEEN - (now - self._drawn.get(user_id, -WAIT_BETWEEN))
            if left > 0:
                raise Say(f"One moment: your next card can be drawn in {int(left) + 1} seconds.")
            self._drawn = {u: t for u, t in self._drawn.items() if now - t < WAIT_BETWEEN} | {user_id: now}
        try:
            head, data = await self.drawer.ask("card", seconds=SECONDS_FOR_PEOPLE, **ask)
        except survivor_draw.NotDrawn:
            self._drawn.pop(user_id, None)                # nothing was drawn: they need not wait
            raise
        if not head.get("late"):                          # else the next one asks again, for the people not drawn yet
            self._cards[key] = data
            while len(self._cards) > KEPT:
                self._cards.popitem(last=False)
        return data

    # ---- for stats.py and death_log.py ----------------------------------------------------------

    async def record_picture(self, who: int, user_id: int) -> Optional[tuple]:
        """(JPEG, alt text) of a resident's record as this person may see it. None: show the other card."""
        if not self.on():
            return None
        own = await self.who_of(user_id) == who
        card = await self.make(records.resident, who, own)
        if card is None:
            return None
        try:
            return await self.draw(card, user_id), card.alt
        except survivor_draw.NotDrawn as e:
            self._log(f"record not drawn: {e}")
            return None

    def _note_death(self, death: dict) -> None:
        """Keep whether the character was a woman or a man, for the simple survivor on the player's other cards."""
        who = self.store.find_player(death["survivor"])
        if who is not None and death.get("female") is not None:
            self.files.set(records.LAST_DEATH + self.store.person(who)["key"], {"female": death["female"]})

    def own_buttons(self) -> list:
        """[(label, custom id)] on a player's own record."""
        web = self.bot.get_cog("SurvivorWeb")
        return [("Customize my look", PREFIX + "studio")] * bool(web and not web.closed()) + \
            [("Let others see my skills and wallet, or stop it", PREFIX + "share")]

    async def memorial_picture(self, death: dict) -> Optional[tuple]:
        """(JPEG, alt text) for a death, or None: the death certificate is posted instead."""
        await asyncio.to_thread(self._note_death, death)
        if not self.on("memorial_cards"):
            return None
        position = death_card.parse_position(death.get("location") or "")
        town = death_card.town_for(position[0], position[1]) if position else None
        death = {**death, "place": f"near {TOWNS.get(town, town)}" if town else "in the wilderness" if position else "",
                 "died": death_card.format_game_date(death.get("game_date_time") or "").replace("   ", ", ")}
        try:
            card = await self.make(records.memorial, death)
            return await self.draw(card), card.alt
        except survivor_draw.NotDrawn as e:
            self._log(f"memorial not drawn: {e}")
            return None

    # ---- commands ----------------------------------------------------------------------------------

    def view(self, card: records.Card, name: str, buttons=(), line: str = "") -> discord.ui.LayoutView:
        view = discord.ui.LayoutView(timeout=None)
        if line:
            view.add_item(discord.ui.TextDisplay(line))
        view.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{name}", description=card.alt[:256])))
        if buttons:
            view.add_item(discord.ui.ActionRow(*(
                discord.ui.Button(label=label, custom_id=custom_id, style=discord.ButtonStyle.secondary)
                for label, custom_id in buttons)))
        view.stop()                                       # discord.py must not keep it: on_interaction hears the clicks
        return view

    async def _build(self, kind: str, who: Optional[int], private: bool) -> tuple:
        """-> (card, buttons)"""
        if kind == "id":
            card = await self.make(records.barangay_id, who)
            buttons = [("Full record", f"lb:go1:{State('r', 'season', 'zombieKills', who=who).text()}"), *self.own_buttons()[:-1]]
            missing = "The barangay has no figures for that player yet."
        elif kind == "board":
            card = await self.make(records.board)
            buttons = [("All boards", f"lb:go1:{State('a', 'season').text()}")]
            missing = "No numbers from the server yet."
        else:
            card = await self.make(records.treasury, who)
            buttons = [] if private else [("My place", PREFIX + "mine")]
            missing = "The treasury has no numbers yet: the server does not send them."
        if card is None:
            raise Say(missing)
        if private:
            buttons.append(("Show in channel", f"{PREFIX}show:{kind}|{who if kind == 'id' else 0}"))
        return card, buttons

    async def answer(self, interaction, kind: str, who: Optional[int] = None, private: bool = False, line: str = "") -> None:
        """Send a card as the follow-up of an interaction that was already deferred."""
        try:
            card, buttons = await self._build(kind, who, private)
            try:
                data = await self.draw(card, interaction.user.id)
            except survivor_draw.NotDrawn as e:
                self._log(f"{kind} not drawn: {e}")
                raise Say(f"The picture could not be drawn right now.\n{discord.utils.escape_markdown(card.alt)}") from None
        except Say as e:
            await interaction.followup.send(str(e), ephemeral=True, allowed_mentions=NO_PINGS)
            return
        name = f"{kind}.jpg"
        await interaction.followup.send(view=self.view(card, name, buttons, line), file=discord.File(io.BytesIO(data), filename=name),
                                        ephemeral=private, allowed_mentions=NO_PINGS)

    async def _refuse(self, interaction, text: str) -> None:
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS)

    @app_commands.command(name="whoami", description="Your barangay ID: your title, who else has it, and the next one.")
    @app_commands.describe(player="Another player's in-game (login) name; leave empty for your own")
    async def cmd_whoami(self, interaction: discord.Interaction, player: Optional[str] = None) -> None:
        if not self.on():
            return await self._refuse(interaction, OFF)
        who = await (asyncio.to_thread(self.store.find_player, player) if player else self.who_of(interaction.user.id))
        if who is None:
            return await self._refuse(interaction, f"The barangay has no player called **{discord.utils.escape_markdown(player[:60])}**."
                                      if player else NOT_LINKED)
        await interaction.response.defer()
        await self.answer(interaction, "id", who, isinstance(interaction, PrivateInteraction))

    @cmd_whoami.autocomplete("player")
    async def _names(self, _interaction: discord.Interaction, current: str) -> list:
        logins = await asyncio.to_thread(self.store.logins)
        found = [x for x in logins if current.lower() in x.lower() and lb_boards.shown(x) == lb_boards.clean(x)]
        return [app_commands.Choice(name=x[:100], value=x[:100]) for x in found[:25]]

    @app_commands.command(name="scoreboard", description="The notice board: who leads the barangay this season.")
    async def cmd_scoreboard(self, interaction: discord.Interaction) -> None:
        if not self.on():
            return await self._refuse(interaction, OFF)
        await interaction.response.defer()
        await self.answer(interaction, "board", None, isinstance(interaction, PrivateInteraction))

    @app_commands.command(name="economy", description="The barangay's treasury: the fullest wallets and where the money is.")
    async def cmd_economy(self, interaction: discord.Interaction) -> None:
        if not self.on("economy_card"):
            return await self._refuse(interaction, OFF)
        private = isinstance(interaction, PrivateInteraction)
        await interaction.response.defer()
        await self.answer(interaction, "treasury", await self.who_of(interaction.user.id) if private else None, private)

    # ---- clicks ----------------------------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        custom_id = (interaction.data or {}).get("custom_id") or ""
        if interaction.type is not discord.InteractionType.component or not custom_id.startswith(PREFIX):
            return
        try:
            await self._click(interaction, custom_id[len(PREFIX):])
        except Exception as e:
            print(f"[Survivors] {custom_id}: {type(e).__name__}: {e}")
            if not interaction.response.is_done():
                await self._refuse(interaction, "⚠️ That did not work. Try the command again.")

    async def _click(self, interaction, action: str) -> None:
        user = interaction.user.id
        if action == "mine":
            if not self.on("economy_card"):
                return await self._refuse(interaction, OFF)
            who = await self.who_of(user)
            if who is None:
                return await self._refuse(interaction, NOT_LINKED)
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.answer(interaction, "treasury", who, True)
        elif action == "share":
            await self._share(interaction)
        elif action == "studio":
            web = self.bot.get_cog("SurvivorWeb")
            await (web.open_studio(interaction) if web else self._refuse(interaction, OFF))
        elif action.startswith("show:"):
            kind, who = action[5:].split("|")
            who = int(who) or None
            if kind not in ("id", "board", "treasury"):
                raise ValueError("no such card")
            if not self.on("economy_card" if kind == "treasury" else "survivor_cards"):
                return await self._refuse(interaction, OFF)
            now = time.monotonic()
            if now - self._shown.get(user, -20) < 20:
                return await self._refuse(interaction, "One moment: you just posted a card.")
            self._shown = {u: t for u, t in self._shown.items() if now - t < 20} | {user: now}
            await interaction.response.defer(thinking=True)
            await self.answer(interaction, kind, who, False, f"-# Shown by {interaction.user.mention}")
        else:
            raise ValueError("no such button")

    async def _share(self, interaction) -> None:
        """Turn the player's own switch."""
        who = await self.who_of(interaction.user.id)
        if who is None:
            return await self._refuse(interaction, NOT_LINKED)
        key = (await asyncio.to_thread(self.store.person, who))["key"]
        names = set(await asyncio.to_thread(self.files.get, records.OPEN_SHEETS) or ())
        names ^= {key}
        await asyncio.to_thread(self.files.set, records.OPEN_SHEETS, sorted(names))
        await self._refuse(interaction, "Others can now see your skills, traits and wallet on your record. Press the button again "
                           "to hide them." if key in names else "Your skills, traits and wallet are private again.")

    # ---- milestones ----------------------------------------------------------------------------------------

    def _news_channel(self):
        channel_id = int(getattr(self.bot.config, "MILESTONE_CHANNEL_ID", 0) or 0)
        return self.bot.get_channel(channel_id) if channel_id else self.bot.get_notification_channel()

    async def post_news(self) -> int:
        """Look for new kill titles and long lives, and post them. -> how many."""
        now = await asyncio.to_thread(self.store.season)
        people = await asyncio.to_thread(self.store.get, lb_boards.PEOPLE) or {}
        look = (now and now[0], people.get("at"), await asyncio.to_thread(self.store.get, "written"))
        if now is None or look == self._seen:
            return 0
        note = await asyncio.to_thread(self.files.get, "milestones") or {}
        before = note.get("seen") if note.get("season") == now[0] else {}
        found, after = await self.make(records.news, before or {})
        # noted before anything is sent: a crash in between loses a post, it never makes two
        await asyncio.to_thread(self.files.set, "milestones", {"season": now[0], "seen": after})
        self._seen = look
        channel, sent = self._news_channel(), 0
        if channel is None or not self.on("milestone_cards"):
            return 0
        found.sort(key=lambda f: -f[2])
        for who, what, step in found[:MOST_NEWS]:
            card = await self.make(records.milestone, who, what, step)
            try:
                data = await self.draw(card)
                await channel.send(view=self.view(card, "milestone.jpg"), file=discord.File(io.BytesIO(data), filename="milestone.jpg"),
                                   allowed_mentions=NO_PINGS)
                sent += 1
            except (survivor_draw.NotDrawn, discord.HTTPException) as e:
                self._log(f"milestone not posted: {type(e).__name__}: {e}")
        return sent


async def setup(bot: commands.Bot):
    await bot.add_cog(Survivors(bot))
    print("[Survivors] Extension loaded.")
