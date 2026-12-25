"""death_log.py — rich player-death announcements from the "Death Log" mod.

The "[Server Tool] Death Log" mod (Steam Workshop 2972685375) writes detailed
death info to `Lua/player-death-logging.log` on the server. This cog tails that
file over SFTP and posts an enriched death announcement — cause of death,
survived time, location, zombie kills, favourite weapon, infected flag.

When the Death Log file is present this cog is the authoritative death source;
`player_tracker`'s vanilla `_user.txt` death detection is then skipped via
`ServerState.death_log_active`, so you never get a duplicate announcement.
"""

import asyncio
import datetime
import io
import re
from typing import Optional, Tuple

import discord
from discord.ext import commands, tasks

import death_store
import game_files
import lb_store
import lb_sync
import sftp_client
from death_card import format_location, render_death_card

_TZ = datetime.timezone(datetime.timedelta(hours=8))  # PHT, as in death_store

_DEATH_LOG_NAME = "player-death-logging.log"

# A block in player-death-logging.log looks like:
#
#   Username: foo
#   SteamID: 76561198252998080
#   Character Name: baz
#   Gender: Male
#   Profession: Unemployed
#   Infected: true
#   Cause of Death: Zombie - Shambler
#   Injuries: Hand_L: Bleeding, Scratched, Cut
#   Zombie Kills: 147
#   Survival Time: 23 days, 5 hours
#   Location: X: 12345, Y: 67890, Z: 0
#   Game Date Time: 1993-7-22 14:32
#   Details: baz was attacked by a zombie, suffering a bite to the neck and bleeding out.
#   =================================


class DeathLogCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._lua_dir = getattr(bot.config, "SFTP_LUA_DIR", None)
        self._file: Optional[str] = None
        self._pos = 0
        self._buffer = ""
        self._saw_absent = False  # True once we've observed the file missing
        self._written_at = None   # the log file's own time (the game server's clock)
        self._active = bool(self._lua_dir)
        if not self._active:
            print("[DeathLog] Disabled (SFTP_LUA_DIR not set).")
        else:
            self._tail.start()
            print("[DeathLog] Watching player-death-logging.log")

    def cog_unload(self):
        if self._active:
            self._tail.cancel()

    def _log_path(self) -> str:
        return f"{self._lua_dir.rstrip('/')}/{_DEATH_LOG_NAME}"

    @staticmethod
    def _parse_block(block: str) -> dict:
        """Parse one death block into {lowercased key: value}."""
        d = {}
        for line in block.splitlines():
            line = line.strip()
            if not line or line.startswith("="):
                continue
            if ":" in line:
                key, _, value = line.partition(":")
                key = key.strip().lower()
                if key:
                    d[key] = value.strip()
        return d

    @staticmethod
    def _simplify_position(position: str) -> str:
        """Round the X/Y/Z floats in a position string to whole numbers."""
        m = re.search(
            r"X:\s*(-?\d+(?:\.\d+)?)\s*,\s*Y:\s*(-?\d+(?:\.\d+)?)\s*,\s*Z:\s*(-?\d+(?:\.\d+)?)",
            position,
        )
        if m:
            x, y, z = (round(float(v)) for v in m.groups())
            return f"X: {x}, Y: {y}, Z: {z}"
        return position

    async def _linked_discord(self, survivor: str) -> Tuple[str, Optional[bytes]]:
        """(Discord username, avatar bytes) of the user linked to `survivor`
        with /linkme; ("", None) when unlinked or unreachable."""
        rank_cog = self.bot.get_cog("RankSync")
        discord_id = rank_cog.discord_id_for_pz_username(survivor) if rank_cog else None
        if not discord_id:
            return "", None
        try:
            guild = self.bot.get_guild(self.bot.config.GUILD_ID)
            user = (guild.get_member(discord_id) if guild else None) \
                or self.bot.get_user(discord_id) \
                or await self.bot.fetch_user(discord_id)
        except (discord.DiscordException, ValueError) as e:
            print(f"[DeathLog] Could not fetch linked user for {survivor}: {e}")
            return "", None
        try:
            asset = user.display_avatar.replace(size=256, static_format="png")
            avatar = await asset.read()
        except (discord.DiscordException, ValueError) as e:
            print(f"[DeathLog] Could not fetch avatar for {survivor}: {e}")
            avatar = None
        return user.name, avatar

    async def _handle_block(self, d: dict) -> None:
        # "Survivor" is the stable Steam username — that's what the death
        # counter keys on, since the character name changes each run.
        survivor = d.get("username") or d.get("character name") or d.get("steam name")
        if not survivor:
            return  # not a death block

        character_name = d.get("character name") or ""
        # Read both the current field names (post-rename) and the pre-rename
        # names, so deaths logged by an old mod build don't render as "Unknown".
        cause = d.get("cause of death") or d.get("death cause") or "Unknown"
        # The Death Log mod now writes the killer directly in "Cause of Death" as
        # "Player - <username>" (PvP), "Zombie - <type>", or "Animal - <type>".
        # The older separate "Last attacker" field ("username / character name /
        # steamid") is kept as a backward-compat fallback for legacy log entries
        # written by a pre-f41f2f3 build — new entries never populate it.
        attacker_raw = d.get("last attacker") or ""
        if attacker_raw:
            parts = [p.strip() for p in attacker_raw.split("/")]
            username = parts[0] if len(parts) > 0 else ""
            char_name = parts[1] if len(parts) > 1 else ""
            if username:
                killer = f"{username} ({char_name})" if char_name and char_name != username else username
                cause = f"{cause} — by {killer}"
        injuries = d.get("injuries") or d.get("last injuries") or "None"
        survived = d.get("survival time") or d.get("survived time") or ""
        kills = d.get("zombie kills") or "0"
        position = self._simplify_position(d.get("location") or d.get("position") or "")
        game_date_time = d.get("game date time") or ""
        infected = (d.get("infected") or "").strip().lower() in ("true", "yes", "1")
        profession = d.get("profession") or ""
        details = d.get("details") or ""
        died_at = datetime.datetime.now(_TZ)

        # Record this death first: its number is the deaths in the copied
        # leaderboard files plus the ones logged after those files' time.
        if not death_store.record_death(survivor, game_date_time, self._written_at):
            print(f"[DeathLog] Already posted: {survivor}, {game_date_time}")
            return
        in_files, files_at = await asyncio.to_thread(lb_sync.deaths_in_files, lb_store.get(), survivor)
        death_count = death_store.number_death(survivor, in_files, files_at)
        deaths_today = death_store.count_today(survivor)
        deaths_week = death_store.count_week(survivor)
        registry_serial = death_store.count_all()

        if not self.bot.features.is_enabled("deaths"):
            print(f"[DeathLog] Death -> {survivor} (#{death_count}) (notifications disabled)")
            return

        channel = self.bot.get_death_logs_channel()
        if not channel:
            return

        lines = [f"👤 Survivor: {survivor}"]
        if character_name:
            lines.append(f"🎭 Character Name: {character_name}")
        lines += [
            f"🦠 Infected: {'true' if infected else 'false'}",
            f"💀 Cause of Death: {cause}",
            f"🩸 Injuries: {injuries}",
            f"🧟 Zombie Kills: {kills}",
            f"⏳ Survival Time: {survived}",
            f"📍 {format_location(position)}",
            f"📅 Game Date Time: {game_date_time}",
            f"☠️ Death Counter: {death_count}",
        ]

        # Render the death card image; fall back to the text embed on failure.
        data = {
            "survivor": survivor,
            "character_name": character_name,
            "infected": "true" if infected else "false",
            "survival_time": survived,
            "zombie_kills": kills,
            "cause": cause,
            "injuries": injuries,
            "location": position,
            "game_date_time": game_date_time,
            "death_count": death_count,
            "deaths_today": deaths_today,
            "deaths_week": deaths_week,
            "profession": profession,
            "female": {"female": True, "male": False}.get((d.get("gender") or "").strip().lower()),
            "details": details,
            "registry_serial": registry_serial,
            "issued_at": died_at,
        }

        if await self._memorial(channel, {**data, "at": self._written_at}):
            print(f"[DeathLog] Death -> {survivor} (#{death_count}) cause={cause} (memorial)")
            return

        try:
            discord_name, avatar = await self._linked_discord(survivor)
            data["discord_name"] = discord_name
            buf = await asyncio.to_thread(self._render_png, data, avatar)
            await channel.send(
                file=discord.File(buf, filename="death-notification.png"),
            )
        except (discord.Forbidden, discord.HTTPException) as e:
            print(f"[DeathLog] Failed to send death log: {e}")
        except Exception as e:
            print(f"[DeathLog] Card render failed ({e}); falling back to embed.")
            embed = discord.Embed(
                title="☠️ Death Notification",
                description="\n".join(lines),
                colour=discord.Colour.red(),
            )
            try:
                await channel.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException) as e:
                print(f"[DeathLog] Failed to send death log: {e}")
        print(f"[DeathLog] Death -> {survivor} (#{death_count}) cause={cause}")

    async def _memorial(self, channel, death: dict) -> bool:
        """Post the memorial card. False: it is off or could not be made, and the certificate goes out."""
        cog = self.bot.get_cog("Survivors")
        if cog is None:
            return False
        try:
            made = await cog.memorial_picture(death)
        except Exception as e:
            print(f"[DeathLog] Memorial failed ({type(e).__name__}: {e}); posting the certificate.")
            return False
        if made is None:
            return False
        try:
            await channel.send(file=discord.File(io.BytesIO(made[0]), filename="memorial.jpg", description=made[1][:1024]))
        except (discord.Forbidden, discord.HTTPException) as e:
            print(f"[DeathLog] Failed to send death log: {e}")
        return True                                            # sent, or not allowed to: a second try would not help

    @staticmethod
    def _render_png(data: dict, avatar: Optional[bytes]) -> io.BytesIO:
        buf = io.BytesIO()
        render_death_card(data, avatar).save(buf, format="PNG")
        buf.seek(0)
        return buf

    @tasks.loop(seconds=2.0)
    async def _tail(self):
        if not self._active:
            return
        try:
            sftp = sftp_client.get()
            # 42.23: mod_storage/<owner>/ once the mod wrote there, else the old Lua/ file
            path, st = await game_files.resolve_read(_DEATH_LOG_NAME)
            if st is None:
                # Mod not installed / file not written yet — fall back to _user.txt.
                self.bot.state.death_log_active = False
                self._file = None
                self._pos = 0
                self._buffer = ""
                self._saw_absent = True
                return

            size = st[0]
            self.bot.state.death_log_active = True
            self._written_at = st[1] or None

            if self._file is None:
                # File just appeared. If we had seen it missing (it was freshly
                # created by a death), read from the start so that first death
                # isn't dropped; on startup with an already-populated log, skip
                # historical entries instead.
                self._pos = 0 if self._saw_absent else size
                self._file = path
                self._buffer = ""
            elif path != self._file:
                # The mod's first write on 42.23 starts a new file in mod_storage that hides
                # the old one: everything in it is new.
                print(f"[{type(self).__name__}] now reading {path}")
                self._pos = 0
                self._file = path
                self._buffer = ""
            elif size < self._pos:
                # File truncated (server restart / rotation) — start over.
                self._pos = 0
                self._buffer = ""

            if size == self._pos:
                return  # nothing new; skip opening the file

            text, self._pos = await sftp.tail(path, self._pos)
            if not text:
                return

            self._buffer += text
            parts = self._buffer.split("=================================")
            self._buffer = parts[-1]  # keep any trailing (incomplete) block
            for block in parts[:-1]:
                d = self._parse_block(block)
                if d:
                    await self._handle_block(d)

        except sftp_client.SftpError:
            pass
        except Exception as e:
            print(f"[DeathLog] tail error: {e}")

    @_tail.before_loop
    async def _before_tail(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(DeathLogCog(bot))
    print("[DeathLog] Extension loaded.")
