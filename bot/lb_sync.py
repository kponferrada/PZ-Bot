"""lb_sync.py: keep the bot's leaderboard copy up to date (SFTP loop, staff notice, /leaderboardsync).

Every two minutes: read BLib2's index, fetch only the files with a new revision, put each into `leaderboards.db`
(`lb_files`, `lb_store`). In the same round the short view of Barangay Tales' export is stored beside it when the export
is new: this week's ranking and the Deeds. The panels read the copy only, never the server.

A restored backup or a new season stops the copying. Staff are told once, in LEADERBOARD_STAFF_CHANNEL_ID (0 = the admin
panel's channel), and decide with `/leaderboardsync action:Continue`; `/seasonreset` agrees to the next season by itself.
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import bt_progression
import game_files
import lb_boards
import lb_files
import lb_periods as periods
import lb_store
import sftp_client
from checks import admin_only

EVERY_SECONDS = 120

STOPPED = {
    "season": ("New season on the server",
               "The game server's leaderboards are of a new world. The bot has stopped copying them and still shows the "
               "season before.\n\nIf the new season is right, run `/seasonreset`, or `/leaderboardsync action:Continue` to "
               "change only the leaderboards. The old season stays in the bot's database."),
    "backup": ("The server's leaderboards went back in time",
               "This looks like a restored backup. The bot has stopped copying and changed nothing.\n\nIf the backup is "
               "right, run `/leaderboardsync action:Continue`: the bot then copies its days again."),
    "format": ("Leaderboard files of another format",
               "BLib2 on the server writes leaderboard files this bot cannot read. Nothing was copied. The bot needs an "
               "update; it looks again every two minutes."),
}


class LeaderboardSync(commands.Cog):
    def __init__(self, bot: commands.Bot, store: Optional[lb_store.Store] = None):
        self.bot = bot
        self.store = store or lb_store.get()
        self._lock = asyncio.Lock()
        self._export_seen = None         # (path, stat) of the last export read
        self._said = ""                  # the last line printed, so a server that is off is one line

    async def cog_load(self) -> None:
        self._loop.start()

    def cog_unload(self) -> None:
        self._loop.cancel()

    def _say(self, line: str) -> None:
        if line != self._said:
            print(f"[Leaderboards] {line}")
        self._said = line

    # ---- one round -------------------------------------------------------------

    async def copy_files(self) -> str:
        """One look at the server's files. -> what happened, for the log and /leaderboardsync."""
        if await asyncio.to_thread(self.store.get, "stopped"):
            return "stopped, staff have to decide"
        path, st = await game_files.resolve_read(lb_files.INDEX)
        if st is None:
            return "the server has no leaderboard files (BLib2 > Leaderboards by date is off, or an older BLib2)"
        sftp = sftp_client.get()
        data = await sftp.read_bytes(path)
        try:
            todo = await asyncio.to_thread(lb_files.plan, self.store, data)
        except lb_files.OtherFormat as e:
            await self._stop("format", str(e))
            return f"files of another format: {e}"
        if todo.stop:
            await self._stop(todo.stop, todo.index["season"])
            return f"stopped: {todo.stop}"
        folder, failed = path.rsplit("/", 1)[0], []
        for name in todo.fetch:
            if todo.index["files"][name]["size"] > lb_files.MAX_BYTES:
                failed.append(name)
                continue
            try:
                await asyncio.to_thread(lb_files.copy, self.store, todo.index, name,
                                        await sftp.read_bytes(f"{folder}/{name}"))
            except lb_files.OtherFormat as e:
                await self._stop("format", f"{name}: {e}")
                failed.append(name)
            except lb_files.BadFile as e:
                failed.append(name)       # half-written, or the index is one step behind: next round
                print(f"[Leaderboards] not taken: {e}")
            except sftp_client.SftpError as e:
                if not e.not_found:
                    raise
                failed.append(name)
        await asyncio.to_thread(lb_files.finish, self.store, todo.index, not failed)
        if not failed:
            await asyncio.to_thread(self.store.set, "format_told", None)
        if failed:
            return f"{len(failed)} file(s) wait for the next round: {', '.join(failed[:4])}"
        return "up to date"

    async def copy_export(self) -> None:
        """Keep the short view of Barangay Tales' export beside the files, when the export is a new one."""
        path = await bt_progression.resolve_export_path(self.bot)
        st = await sftp_client.get().stat(path) if path else None
        if st is None or (path, st) == self._export_seen:
            return
        data = await bt_progression.read_progression(self.bot, force=True)
        if not data or not data.get("weeklyRanking"):
            return
        view = await asyncio.to_thread(bt_progression.leaderboard_view, data)
        people = await asyncio.to_thread(bt_progression.people_view, data)
        old = await asyncio.to_thread(self.store.get, lb_boards.VIEW) or {}
        if view["at"] >= (old.get("at") or 0) or await asyncio.to_thread(self.store.get, "view_reset"):
            await asyncio.to_thread(self.store.set, lb_boards.VIEW, view)
            await asyncio.to_thread(self.store.set, lb_boards.PEOPLE, people)
            await asyncio.to_thread(self.store.set, "view_reset", None)
        self._export_seen = (path, st)

    async def round(self) -> str:
        """Both copies. A failure of one does not hold up the other."""
        async with self._lock:
            result = "?"
            for job in (self.copy_files, self.copy_export):
                try:
                    result = await job() or result
                except sftp_client.SftpError as e:
                    result = f"cannot read the server: {e}"
                except (sqlite3.Error, lb_files.BadFile) as e:
                    result = f"not copied: {type(e).__name__}: {e}"
                except Exception as e:
                    result = f"error: {type(e).__name__}: {e}"
            self._say(result)
            return result

    @tasks.loop(seconds=EVERY_SECONDS)
    async def _loop(self):
        await self.round()

    @_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # ---- staff ---------------------------------------------------------------------

    def _staff_channel(self):
        config = self.bot.config
        channel_id = int(getattr(config, "LEADERBOARD_STAFF_CHANNEL_ID", 0) or 0) \
            or int(getattr(config, "ADMIN_PANEL_CHANNEL_ID", 0) or 0)
        return self.bot.get_channel(channel_id) if channel_id else None

    async def _stop(self, why: str, detail: str) -> None:
        """Remember it, and tell staff once (also over a restart of the bot)."""
        print(f"[Leaderboards] copying stopped: {why} ({detail})")
        if why == "format":              # not kept as a stop: it goes on by itself once the files can be read
            if await asyncio.to_thread(self.store.get, "format_told") == detail:
                return
            await asyncio.to_thread(self.store.set, "format_told", detail)
        else:
            await asyncio.to_thread(self.store.set, "stopped", why)
        title, text = STOPPED[why]
        channel = self._staff_channel()
        if channel is None:
            print("[Leaderboards] no staff channel is set (LEADERBOARD_STAFF_CHANNEL_ID): only this log says it")
            return
        try:
            await channel.send(embed=discord.Embed(title=f"⚠️ {title}", description=text,
                                                   colour=discord.Colour.orange()),
                               allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            print(f"[Leaderboards] could not tell staff: {e}")

    def status_text(self) -> str:
        """For staff: what the copy holds."""
        store, lines = self.store, []
        why = store.get("stopped")
        lines.append(f"**Copying:** stopped ({STOPPED[why][0]})" if why else "**Copying:** every two minutes")
        season = store.season()
        if season is None:
            lines.append("Nothing has been copied yet.")
        else:
            lines.append(f"**Season:** since {season[2]}" if season[2] else "**Season:** first day not known")
            written = store.get("written")
            if written:
                lines.append(f"**Numbers as of:** <t:{int(written)}:f> (<t:{int(written)}:R>)")
            lines.append(f"**Files:** {len(store.files())}, **players:** {len(store.logins())}")
        view = store.get(lb_boards.VIEW)
        if view and view.get("at"):
            lines.append(f"**This week's ranking and Deeds as of:** <t:{int(view['at'])}:f>")
        return "\n".join(lines)

    async def go_on(self) -> str:
        """Staff agree to what stopped the copying."""
        why = await asyncio.to_thread(self.store.get, "stopped")
        if not why:
            return "The copying was not stopped."
        async with self._lock:
            path, st = await game_files.resolve_read(lb_files.INDEX)
            if st is None:
                return "The server has no leaderboard files right now. Nothing changed."
            index = lb_files.read_index(await sftp_client.get().read_bytes(path))
            await asyncio.to_thread(lb_files.accept, self.store, index)
            await asyncio.to_thread(self.store.set, "view_reset", True)
            self._export_seen = None
        return f"Copying goes on: {await self.round()}."

    @app_commands.command(name="leaderboardsync",
                          description="The bot's copy of the leaderboards: how fresh it is, or go on after a stop.")
    @app_commands.describe(action="Status, or Continue after a new season or a restored backup")
    @app_commands.choices(action=[app_commands.Choice(name="Status", value="status"),
                                  app_commands.Choice(name="Continue", value="continue")])
    @admin_only()
    async def cmd_leaderboardsync(self, interaction: discord.Interaction,
                                  action: Optional[app_commands.Choice[str]] = None) -> None:
        await interaction.response.defer(ephemeral=True)
        head = ""
        if action is not None and action.value == "continue":
            try:
                head = await self.go_on() + "\n\n"
            except (sftp_client.SftpError, lb_files.BadFile, lb_files.OtherFormat) as e:
                head = f"❌ Nothing changed: {e}\n\n"
        text = await asyncio.to_thread(self.status_text)
        await interaction.followup.send(embed=discord.Embed(
            title="Leaderboards", description=head + text, colour=discord.Colour.blurple()), ephemeral=True)


# ---- for the other cogs ------------------------------------------------------------

def next_season(store: lb_store.Store) -> None:
    """/seasonreset: the next new season on the server is meant to be."""
    store.set("expect_season", True)
    if store.get("stopped") == "season":
        store.set("stopped", None)
    store.set("view_reset", True)


def known_players(store: lb_store.Store) -> set:
    return set(store.logins())


def deaths_in_files(store: lb_store.Store, login: str) -> tuple:
    """(all-time deaths in the copied files, the server time up to which they are counted). (0, 0) without files."""
    at = store.get("deaths_at") or 0
    who = store.find_player(login)
    return (int(store.total(who, "deaths")) if who is not None else 0), at


async def setup(bot: commands.Bot):
    await bot.add_cog(LeaderboardSync(bot))
    print("[Leaderboards] Extension loaded.")
