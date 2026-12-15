"""
jeeves_drops.py — Discord bot cog for Jeeve's Drops mod integration.

Provides /airdrop and /airdropstatus slash commands.
Supports crate type selection: military, medical, materials, fooddrink, toolsmelee, literature

Add to Jeeves bot:
  1. Place this file alongside Jeeves.py
  2. Add 'jeeves_drops' to the extensions list in setup_hook()
"""

import asyncio
import re
from typing import Dict, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import lua_bridge
from checks import admin_only

CRATE_TYPES = [
    app_commands.Choice(name="Military",    value="military"),
    app_commands.Choice(name="Medical",     value="medical"),
    app_commands.Choice(name="Materials",   value="materials"),
    app_commands.Choice(name="Food/Drink",  value="fooddrink"),
    app_commands.Choice(name="Tools/Melee", value="toolsmelee"),
    app_commands.Choice(name="Literature/Entertainment", value="literature"),
]

CRATE_EMOJIS = {
    "Military":    "🔫",
    "Medical":     "🏥",
    "Materials":   "🧱",
    "Food/Drink":  "🍖",
    "Tools/Melee": "🔧",
    "Literature/Entertainment": "📚",
}


def drop_mention(target: str, links: Dict[str, int]) -> Optional[int]:
    """The Discord id linked (/linkme) to a personal drop's target, or None.
    Jeeve's Drops writes the target's PZ username (`pending.username`);
    `links` maps lower-cased PZ username -> Discord id."""
    return links.get((target or "").strip().lower()) if links else None


def _plain(text: str) -> str:
    """Game text (player names, reasons) shown as plain text: no markdown, no pings."""
    return discord.utils.escape_mentions(discord.utils.escape_markdown(str(text)))[:1500]


def drops_reply(outcome: dict) -> tuple[bool | None, str]:
    """(ok, text) for a Drops command's outcome from lua_bridge (2026-12-01).

    ok None: BLib2's bridge did not answer in time. Through Jeeve's Integration (GAME_BRIDGE=jeeves) nothing answers,
    so a written command is all we know (ok True, text "")."""
    if not outcome.get("sent"):
        return False, "Could not write the command file (SFTP)."
    if outcome.get("bridge") != "blib2":
        return True, ""
    r = outcome.get("result")
    if not r:
        return None, (f"No answer from the game in {lua_bridge.DISCORD_RESULT_WAIT:g} s: the server may be down or "
                      "restarting, or BLib2 Admin's Discord bridge is off (setting DiscordBridge).")
    message = _plain(r.get("message") or "")
    if r.get("ok"):
        return True, message
    code = re.sub(r"[^A-Za-z0-9_]", "", str(r.get("code") or "error"))[:32] or "error"   # shown in `code`
    return False, f"{message or 'Refused.'}\n`{code}`"


def _log_outcome(command: str, user: str, ok: bool | None, text: str) -> None:
    state = "ok" if ok else ("no answer" if ok is None else "failed")
    print(f"[JeevesDrops] /{command} by {lua_bridge.log_value(user, 64)}: {state}"
          + (f": {lua_bridge.log_value(text, 200)}" if text else ""))


def _failed_embed(title: str, ok: bool | None, text: str) -> discord.Embed:
    return discord.Embed(title=title, description=text,
                         colour=discord.Colour.orange() if ok is None else discord.Colour.red())


class JeevesDropsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_poller_key = None
        self._sent_drops: set[tuple] = set()
        self._sent_events: set[tuple] = set()
        self._last_event_poller_key = None
        self._sent_error_key = None   # (dropId, timestamp) of the last error announced

    def _event_role(self) -> int:
        """The role pinged for supply drop events (EVENT_PING_ROLE_ID, else AIRDROP_ROLE_ID)."""
        cfg = self.bot.config
        return getattr(cfg, "EVENT_PING_ROLE_ID", 0) or cfg.AIRDROP_ROLE_ID

    async def _send_personal_drop(self, channel, target: str, embed: discord.Embed) -> None:
        """A personal drop pings only its target, when linked; nobody otherwise."""
        rank_cog = self.bot.get_cog("RankSync")
        did = drop_mention(target, rank_cog.discord_ids_by_pz_username() if rank_cog else {})
        try:
            if did:
                await channel.send(content=f"<@{did}>", embed=embed, allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False, users=[discord.Object(id=did)]))
            else:
                await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            print(f"[JeevesDrops] Failed to send drop notification: {e}")

    async def cog_load(self):
        self.drops_status_poller.start()
        self.supply_event_poller.start()

    async def cog_unload(self):
        self.drops_status_poller.cancel()
        self.supply_event_poller.cancel()

    # ── background poller ───────────────────────────────────────────────

    @tasks.loop(seconds=10)
    async def drops_status_poller(self):
        try:
            status = await lua_bridge.read_drops_status()
            if not status:
                return

            phase = status.get("phase")
            if not phase:
                return

            ts = status.get("timestamp", 0)
            drop_id = status.get("dropId", "?")
            poller_key = (phase, drop_id, ts)
            if poller_key != self._last_poller_key:
                print(f"[JeevesDrops] Poller: phase={phase}, dropId={drop_id}, ts={ts}")
                self._last_poller_key = poller_key

            if phase == "dropped":
                drop_id = status.get("dropId", 0)
                drop_key = (drop_id, ts)
                if drop_key in self._sent_drops:
                    return

                target = status.get("targetPlayer", "Unknown")
                item_count = status.get("itemCount", "?")
                source = status.get("source", "auto")
                crate_label = status.get("crateLabel", "Supply")

                channel = self.bot.get_airdrop_channel()
                if not channel:
                    print("[JeevesDrops] No notification channel found, skipping drop notification")
                    return

                source_label = "🤖 Bot" if source == "bot" else "🎲 Random"
                emoji = CRATE_EMOJIS.get(crate_label, "📦")

                # Location is deliberately omitted so the recipient isn't an
                # easy target for other players.
                embed = discord.Embed(
                    title=f"{emoji} {crate_label} Crate Incoming!",
                    description=(
                        f"An air drop has landed near **{target}**!\n\n"
                        f"🎁 Items: **{item_count}**\n"
                        f"📦 Type: **{crate_label}**\n"
                        f"Source: {source_label}"
                    ),
                    colour=discord.Colour.blue()
                )
                if self.bot.features.is_enabled("airdrops"):
                    await self._send_personal_drop(channel, target, embed)
                self._sent_drops.add(drop_key)

                print(f"[JeevesDrops] Notification sent for dropId={drop_id}, ts={ts}")

                if len(self._sent_drops) > 50:
                    sorted_keys = sorted(self._sent_drops, key=lambda k: k[1])
                    self._sent_drops = set(sorted_keys[-30:])

            elif phase == "error":
                # The status file keeps saying "error" until the next drop, and
                # this poll runs every 10 s: announce each error only once.
                error_key = (status.get("dropId", 0), ts)
                if error_key == self._sent_error_key:
                    return
                self._sent_error_key = error_key
                reason = status.get("reason", "unknown")
                target = status.get("targetPlayer", "")
                crate_type = status.get("crateType", "")
                valid_types = status.get("validTypes", "")
                channel = self.bot.get_airdrop_channel()
                if channel and self.bot.features.is_enabled("airdrops"):
                    desc = f"Air drop failed: **{reason}**"
                    if target:
                        desc += f" (target: {target})"
                    if crate_type:
                        desc += f"\nRequested type: `{crate_type}`"
                    if valid_types:
                        desc += f"\nValid types: `{valid_types}`"
                    await self.bot.send_to_channel(channel, self.bot.config.AIRDROP_ROLE_ID, discord.Embed(
                        title="⚠️ Air Drop Error",
                        description=desc,
                        colour=discord.Colour.orange()
                    ))

        except Exception as e:
            print(f"[JeevesDrops] Drops status poller error: {e}")

    @drops_status_poller.before_loop
    async def before_drops_poller(self):
        await self.bot.wait_until_ready()
        # Seed sent_drops with any existing status file to suppress stale
        # notifications from before the bot started.
        try:
            status = await lua_bridge.read_drops_status()
            if status and status.get("phase") == "dropped":
                drop_id = status.get("dropId", 0)
                ts = status.get("timestamp", 0)
                self._sent_drops.add((drop_id, ts))
                print(f"[JeevesDrops] Suppressed stale drop on startup: dropId={drop_id}, ts={ts}")
            elif status and status.get("phase") == "error":
                self._sent_error_key = (status.get("dropId", 0), status.get("timestamp", 0))
        except Exception:
            pass

    # ── /airdrop ────────────────────────────────────────────────────────

    @app_commands.command(
        name="airdrop",
        description="Trigger an air drop on a random or specific player."
    )
    @app_commands.describe(
        player="Target player name (leave empty for random)",
        type="Crate type (leave empty for random)"
    )
    @app_commands.choices(type=CRATE_TYPES)
    @admin_only()
    async def cmd_airdrop(
        self,
        interaction: discord.Interaction,
        player: str = None,
        type: app_commands.Choice[str] = None
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        crate_type = type.value if type else None
        crate_label = type.name if type else "Random"

        outcome = await lua_bridge.airdrop(player, crate_type, by=interaction.user.display_name,
                                           by_id=str(interaction.user.id))
        ok, text = drops_reply(outcome)
        _log_outcome("airdrop", interaction.user.display_name, ok, text)
        if ok:
            target_str = f"**{player}**" if player else "**Random player**"
            emoji = CRATE_EMOJIS.get(crate_label, "📦")

            desc = (
                f"Triggered by **{interaction.user.display_name}**\n"
                f"🎯 Target: {target_str}\n"
                f"{emoji} Crate: **{crate_label}**"
            )
            if text:
                desc += f"\n{text}"

            embed = discord.Embed(
                title=f"{emoji} Air Drop Triggered!",
                description=desc,
                colour=discord.Colour.blue()
            )
            # Personal airdrops are confirmed privately so the target isn't
            # publicly announced (which would make them a target).
            await interaction.followup.send(embed=embed, ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())
        else:
            await interaction.followup.send(
                embed=_failed_embed("Air drop not triggered" if ok is False else "Air drop: no answer", ok, text),
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    # ── /airdropstatus ──────────────────────────────────────────────────

    @app_commands.command(
        name="airdropstatus",
        description="Show the current air drop status."
    )
    @admin_only()
    async def cmd_airdropstatus(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        outcome = await lua_bridge.airdrop_status(by=interaction.user.display_name, by_id=str(interaction.user.id))
        ok, text = drops_reply(outcome)
        _log_outcome("airdropstatus", interaction.user.display_name, ok, text)
        if not ok:
            await interaction.followup.send(
                embed=_failed_embed("📦 Air Drop Status: failed" if ok is False else "📦 Air Drop Status: no answer", ok, text),
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return

        if outcome.get("bridge") != "blib2":
            await asyncio.sleep(3)   # Jeeve's Integration: wait for Drops to write; BLib2 answers after it wrote

        status = await lua_bridge.read_drops_status()
        if not status or status.get("phase") != "status":
            await interaction.followup.send(embed=discord.Embed(
                title="📦 Air Drop Status",
                description="No status data available yet.",
                colour=discord.Colour.greyple()
            ))
            return

        active_count = status.get("activeCount", 0)
        next_hour = status.get("nextDropHour", 0)
        world_hour = status.get("worldHour", 0)
        drops_info = status.get("drops", "")

        hours_until = max(0, next_hour - world_hour) if next_hour > 0 else "?"

        desc = (
            f"**Active drops:** {active_count}\n"
            f"**Next auto-drop in:** {hours_until} hour(s)\n"
            f"**World hour:** {world_hour}"
        )

        if drops_info:
            desc += f"\n\n**Active drop details:**\n`{drops_info}`"

        embed = discord.Embed(
            title="📦 Air Drop Status",
            description=desc,
            colour=discord.Colour.blue()
        )
        await interaction.followup.send(embed=embed)

    # ── supply event background poller ──────────────────────────────────

    LOCATION_NAMES = {
        "March_Ridge": "March Ridge",
        "Muldraugh": "Muldraugh",
        "Dixie": "Dixie",
        "Doe_Valley": "Doe Valley",
        "Rosewood": "Rosewood",
        "Riverside": "Riverside",
        "West_Point": "West Point",
        "Valley_Station": "Valley Station",
        "Louis_Ville": "Louisville",
        "Irvington": "Irvington",
        "Brandenburg": "Brandenburg",
        "Ekron": "Ekron",
    }

    @tasks.loop(seconds=10)
    async def supply_event_poller(self):
        try:
            status = await lua_bridge.read_supply_event_status()
            if not status:
                return

            phase = status.get("phase")
            if not phase:
                return

            ts = status.get("timestamp", 0)
            event_id = status.get("eventId", "?")
            poller_key = (phase, event_id, ts)
            if poller_key == self._last_event_poller_key:
                return
            self._last_event_poller_key = poller_key

            channel = self.bot.get_airdrop_channel()
            if not channel:
                return

            if phase == "active":
                event_key = (event_id, ts)
                if event_key in self._sent_events:
                    return

                name_raw = status.get("name", "Unknown")
                loc_name = self.LOCATION_NAMES.get(name_raw, name_raw)
                x = status.get("x", "?")
                y = status.get("y", "?")
                despawn_hours = status.get("despawnHours", 24)
                loot_mult = status.get("lootMultiplier", 2)
                zombie_count = status.get("zombieCount", 200)

                embed = discord.Embed(
                    title="🚨 SUPPLY DROP EVENT",
                    description=(
                        f"A massive supply drop is incoming at **{loc_name}**!\n\n"
                        f"📍 Location: **{x}, {y}**\n"
                        f"📦 Crates: **Military**, **Food/Drink**, **Medical**\n"
                        f"🎁 Loot Boost: **{loot_mult}x**\n"
                        f"💀 Zombies: **{zombie_count}**\n"
                        f"⏰ Despawn: **{despawn_hours} hours**\n\n"
                        f"*Get to the drop zone before it's too late!*"
                    ),
                    colour=discord.Colour.red()
                )
                if self.bot.features.is_enabled("airdrops"):
                    await self.bot.send_to_channel(channel, self._event_role(), embed)
                self._sent_events.add(event_key)
                print(f"[JeevesDrops] Supply event notification sent: {loc_name} (id={event_id})")

                if len(self._sent_events) > 30:
                    sorted_keys = sorted(self._sent_events, key=lambda k: k[1])
                    self._sent_events = set(sorted_keys[-15:])

            elif phase == "materialized":
                name_raw = status.get("name", "Unknown")
                loc_name = self.LOCATION_NAMES.get(name_raw, name_raw)
                crates_spawned = status.get("cratesSpawned", 0)
                zombie_count = status.get("zombieCount", 0)

                embed = discord.Embed(
                    title="📦 Supply Event — Crates Landed!",
                    description=(
                        f"**{crates_spawned}** supply crates have landed at **{loc_name}**!\n"
                        f"💀 **{zombie_count}** zombies guarding the site.\n\n"
                        f"*The clock is ticking — grab what you can!*"
                    ),
                    colour=discord.Colour.dark_red()
                )
                if self.bot.features.is_enabled("airdrops"):
                    await self.bot.send_to_channel(channel, self._event_role(), embed)

            elif phase == "ended":
                skipped = status.get("skipped", False)
                if skipped:
                    embed = discord.Embed(
                        title="📦 Supply Event Expired",
                        description="The supply event expired — no one claimed the crates.",
                        colour=discord.Colour.greyple()
                    )
                else:
                    embed = discord.Embed(
                        title="📦 Supply Event Ended",
                        description="The supply event has concluded. Crates will be cleaned up on next restart.",
                        colour=discord.Colour.greyple()
                    )
                if self.bot.features.is_enabled("airdrops"):
                    await self.bot.send_to_channel(channel, self._event_role(), embed)

        except Exception as e:
            print(f"[JeevesDrops] Supply event poller error: {e}")

    @supply_event_poller.before_loop
    async def before_supply_event_poller(self):
        await self.bot.wait_until_ready()
        try:
            status = await lua_bridge.read_supply_event_status()
            if status and status.get("phase"):
                event_id = status.get("eventId", 0)
                ts = status.get("timestamp", 0)
                # Whatever phase the file is in at startup was already announced
                # (or happened while the bot was down): don't re-post it.
                self._last_event_poller_key = (status.get("phase"), status.get("eventId", "?"), ts)
                if status.get("phase") == "active":
                    self._sent_events.add((event_id, ts))
                print(f"[JeevesDrops] Suppressed stale supply event on startup: "
                      f"id={event_id}, phase={status.get('phase')}")
        except Exception:
            pass

    # ── /supplyevent ────────────────────────────────────────────────────

    @app_commands.command(
        name="supplyevent",
        description="Force-trigger a supply drop event at a random map location."
    )
    @admin_only()
    async def cmd_supply_event(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        outcome = await lua_bridge.supply_event(by=interaction.user.display_name, by_id=str(interaction.user.id))
        ok, text = drops_reply(outcome)
        _log_outcome("supplyevent", interaction.user.display_name, ok, text)
        if ok:
            embed = discord.Embed(
                title="🚨 Supply Event Triggered!",
                description=(
                    f"Triggered by **{_plain(interaction.user.display_name)}**\n"
                    f"A supply drop event will fire at the next tick."
                ),
                colour=discord.Colour.red()
            )
            await interaction.followup.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        else:
            await interaction.followup.send(
                embed=_failed_embed("Supply event not triggered" if ok is False else "Supply event: no answer", ok, text),
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    # ── /supplyeventstatus ──────────────────────────────────────────────

    @app_commands.command(
        name="supplyeventstatus",
        description="Show the current supply event status."
    )
    @admin_only()
    async def cmd_supply_event_status(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()

        outcome = await lua_bridge.supply_event_status(by=interaction.user.display_name, by_id=str(interaction.user.id))
        ok, text = drops_reply(outcome)
        _log_outcome("supplyeventstatus", interaction.user.display_name, ok, text)
        if not ok:
            await interaction.followup.send(
                embed=_failed_embed("🚨 Supply Event Status: failed" if ok is False else "🚨 Supply Event Status: no answer",
                                    ok, text),
                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return

        if outcome.get("bridge") != "blib2":
            await asyncio.sleep(3)   # Jeeve's Integration: wait for Drops to write; BLib2 answers after it wrote

        status = await lua_bridge.read_supply_event_status()
        if not status or status.get("phase") != "status":
            await interaction.followup.send(embed=discord.Embed(
                title="🚨 Supply Event Status",
                description="No status data available yet.",
                colour=discord.Colour.greyple()
            ))
            return

        has_active = status.get("hasActiveEvent", False)
        next_hour = status.get("nextEventHour", 0)
        counter = status.get("eventCounter", 0)
        materialized = status.get("materialized", False)

        desc = (
            f"**Active event:** {'Yes' if has_active else 'No'}\n"
            f"**Materialized:** {'Yes' if materialized else 'No'}\n"
            f"**Total events:** {counter}\n"
            f"**Next event hour:** {next_hour}"
        )

        embed = discord.Embed(
            title="🚨 Supply Event Status",
            description=desc,
            colour=discord.Colour.red() if has_active else discord.Colour.greyple()
        )
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(JeevesDropsCog(bot))
