"""
PZ Tambayan Discord Bot — remote server monitor & Jeeves bridge.

A remote-only refactor of JeevesBot. Talks to the Project Zomboid server over
**RCON** (commands) and **SFTP** (file bridge to the server mods, log tailing).

This file holds config, RCON, shared server state, the up/down monitor and the
core admin commands; every other feature is a cog loaded in `setup_hook`.

The bot can STOP the server over RCON (save -> kick -> quit, see
restart_watch.py) but can never START it: bringing the process back up and
SteamCMD stay with the host. See ../README.md and ../CLAUDE.md.
"""

import os
import sys
import asyncio
import socket
import time
from pathlib import Path
from typing import Optional, List, Tuple, Set

# ---- load config.env ---------------------------------------------------------

try:
    from dotenv import load_dotenv
    _script_dir = os.path.dirname(os.path.abspath(__file__))
    _config_path = os.path.join(_script_dir, "config.env")
    if os.path.isfile(_config_path):
        load_dotenv(_config_path)
        print(f"Loaded {_config_path}")
    else:
        print(f"WARNING: config.env not found ({_config_path})")
except ImportError:
    print("WARNING: python-dotenv not installed, using system env vars only.")

import discord
from discord import app_commands
from discord.ext import commands, tasks

try:
    import rcon.source
    from rcon.source import Client
    from rcon.exceptions import EmptyResponse, SessionTimeout, UnexpectedTerminator, WrongPassword
except ImportError:
    sys.exit("ERROR: rcon package not installed. Install with: pip install rcon")

import lua_bridge
import status_notice
import ranks
import sftp_client
import features
from checks import require_role


# =============================================================================
# CONFIGURATION
# =============================================================================

def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default)


def _env_int(key: str, default: int = 0) -> int:
    return int(os.getenv(key, str(default)))


def _join(root: str, sub: str) -> str:
    if not root:
        return ""
    return f"{root.rstrip('/')}/{sub}"


class Config:
    """Bot and server configuration (all remote)."""

    def __init__(self):
        # Discord
        self.TOKEN = _env("DISCORD_TOKEN")
        self.CHANNEL_ID = _env_int("DISCORD_CHANNEL_ID")
        self.GUILD_ID = _env_int("DISCORD_GUILD_ID")

        # RCON (unchanged from Jeeves)
        self.RCON_HOST = _env("RCON_HOST", "127.0.0.1")
        self.RCON_PORT = _env_int("RCON_PORT", 27015)
        self.RCON_PASSWORD = _env("RCON_PASSWORD")

        # Roles
        self.DEFAULT_ROLE = _env("DEFAULT_ROLE", "Admin")
        self.RANKS = {i: _env(f"RANK_{i}", f"Rank {i}") for i in range(1, 7)}

        # Announcement banners (local file paths, relative to the bot folder)
        self.ANNOUNCE_UP_IMAGE = _env("ANNOUNCE_UP_IMAGE", "assets/server-up.png")
        self.ANNOUNCE_RESTART_IMAGE = _env("ANNOUNCE_RESTART_IMAGE", "assets/server-restarting.png")
        self.ANNOUNCE_MOD_UPDATE_IMAGE = _env("ANNOUNCE_MOD_UPDATE_IMAGE", "assets/server-mod-update.png")
        self.ANNOUNCE_DOWN_IMAGE = _env("ANNOUNCE_DOWN_IMAGE", "assets/server-down.png")

        # Role to @-mention in every status announcement (0 = disabled)
        self.NOTIFY_ROLE_ID = _env_int("NOTIFY_ROLE_ID", 0)
        # Dedicated channel for server up/down banners (0 = fall back to DISCORD_CHANNEL_ID)
        self.SERVER_NOTIFICATION_CHANNEL_ID = _env_int("SERVER_NOTIFICATION_CHANNEL_ID", 0)
        # Extra channels that get a one-line "server down / back up" notice (status_notice.py)
        self.STATUS_NOTICE_CHANNEL_IDS = status_notice.channel_ids(_env("STATUS_NOTICE_CHANNEL_IDS", ""))
        self.STATUS_NOTICE_ROLE_ID = _env_int("STATUS_NOTICE_ROLE_ID", 0)
        # Dedicated channel for the workshop-update / restart relay (0 = fall back to chat relay, then notification)
        self.WORKSHOP_UPDATE_CHANNEL_ID = _env_int("WORKSHOP_UPDATE_CHANNEL_ID", 0)
        self.WORKSHOP_UPDATE_ROLE_ID = _env_int("WORKSHOP_UPDATE_ROLE_ID", 0)
        self.DEATH_LOGS_CHANNEL_ID = _env_int("DEATH_LOGS_CHANNEL_ID", 0)
        self.AIRDROP_CHANNEL_ID = _env_int("AIRDROP_CHANNEL_ID", 0)
        self.AIRDROP_ROLE_ID = _env_int("AIRDROP_ROLE_ID", 0)
        # Role pinged for supply drop events (0 = AIRDROP_ROLE_ID) and Siege Night (0 = SIEGE_ROLE_ID)
        self.EVENT_PING_ROLE_ID = _env_int("EVENT_PING_ROLE_ID", 0)
        self.SIEGE_CHANNEL_ID = _env_int("SIEGE_CHANNEL_ID", 0)
        # Jamie's Fortune jackpot announcements (0 = fall back to DISCORD_CHANNEL_ID)
        self.JACKPOT_CHANNEL_ID = _env_int("JACKPOT_CHANNEL_ID", 0)
        # Jamie's Collapse event announcements (0 = fall back to DISCORD_CHANNEL_ID)
        self.COLLAPSE_CHANNEL_ID = _env_int("COLLAPSE_CHANNEL_ID", 0)
        self.SIEGE_ROLE_ID = _env_int("SIEGE_ROLE_ID", 0)
        # Dedicated channel for join/leave notifications (0 = fall back to DISCORD_CHANNEL_ID)
        self.JOIN_LEAVE_CHANNEL_ID = _env_int("JOIN_LEAVE_CHANNEL_ID", 0)

        # Public result cards of /give and /givekit (0 = the channel the command ran in)
        self.GRANT_CHANNEL_ID = _env_int("GRANT_CHANNEL_ID", 0)

        # Whitelist request system
        self.WHITELIST_CHANNEL_ID = _env_int("WHITELIST_CHANNEL_ID", 0)
        self.WHITELIST_APPROVAL_CHANNEL_ID = _env_int("WHITELIST_APPROVAL_CHANNEL_ID", 0)
        self.WHITELIST_CSV_PATH = _env("WHITELIST_CSV_PATH", "whitelist_requests.csv")
        self.WHITELIST_ROLE_ID = _env_int("WHITELIST_ROLE_ID", 0)

        # Admin control panel (/adminpanel posts it here; 0 = the channel it is run in)
        self.ADMIN_PANEL_CHANNEL_ID = _env_int("ADMIN_PANEL_CHANNEL_ID", 0)
        # Player panel (/playerpanel posts it here; 0 = the channel it is run in)
        self.PLAYER_PANEL_CHANNEL_ID = _env_int("PLAYER_PANEL_CHANNEL_ID", 0)

        # Dashboard
        self.DASHBOARD_TITLE = _env("DASHBOARD_TITLE", "PZ TAMBAYAN")
        self.DASHBOARD_ICON_URL = _env("DASHBOARD_ICON_URL", "")
        self.DASHBOARD_ICON_IMAGE = _env("DASHBOARD_ICON_IMAGE", "assets/profile-pic.png")
        self.MAX_PLAYERS = _env_int("MAX_PLAYERS", 32)
        self.STATUS_MODE = _env("STATUS_MODE", "embed").strip().lower()

        # SFTP (NEW — remote server paths)
        self.SFTP_HOST = _env("SFTP_HOST")
        self.SFTP_PORT = _env_int("SFTP_PORT", 22)
        self.SFTP_USER = _env("SFTP_USER")
        self.SFTP_PASSWORD = _env("SFTP_PASSWORD")
        self.SFTP_KEY_PATH = _env("SFTP_KEY_PATH")
        self.SFTP_ZOMBOID_ROOT = _env("SFTP_ZOMBOID_ROOT")
        self.SFTP_LUA_DIR = _env("SFTP_LUA_DIR") or _join(self.SFTP_ZOMBOID_ROOT, "Lua")
        # Which game mod the Lua file bridge talks to: auto (BLib2 Admin's Discord bridge while its
        # status file is fresh, else Jeeve's Integration), blib2, or jeeves.
        self.GAME_BRIDGE = (_env("GAME_BRIDGE") or "auto").lower()
        # PZ 42.23 keeps each mod's files in mod_storage/<mod id>/ instead of Lua/ (game_files.py):
        # auto | lua | mod_storage; the folder; owner id overrides ("blib2=blib2-wip,...").
        self.GAME_STORAGE = (_env("GAME_STORAGE") or "auto").lower()
        self.SFTP_MOD_STORAGE_DIR = _env("SFTP_MOD_STORAGE_DIR") or _join(self.SFTP_ZOMBOID_ROOT, "mod_storage")
        self.MOD_STORAGE_IDS = _env("MOD_STORAGE_IDS", "")
        self.SFTP_LOGS_DIR = _env("SFTP_LOGS_DIR") or _join(self.SFTP_ZOMBOID_ROOT, "Logs")
        self.SFTP_SERVER_INI = _env("SFTP_SERVER_INI")
        self.SFTP_SERVER_DB = _env("SFTP_SERVER_DB") or _join(self.SFTP_ZOMBOID_ROOT, "db/pzserver.db")
        self.SFTP_MODS_DIR = _env("SFTP_MODS_DIR")

        # Leaderboards (lb_sync.py, stats.py). All 0 = off / not set.
        # The "All boards" message that updates itself every 10 minutes:
        self.LEADERBOARD_CHANNEL_ID = _env_int("LEADERBOARD_CHANNEL_ID", 0)
        # The winners of each closed week (0 = LEADERBOARD_CHANNEL_ID):
        self.WEEKLY_WINNERS_CHANNEL_ID = _env_int("WEEKLY_WINNERS_CHANNEL_ID", 0)
        # Staff notice when copying the leaderboards stopped (0 = ADMIN_PANEL_CHANNEL_ID):
        self.LEADERBOARD_STAFF_CHANNEL_ID = _env_int("LEADERBOARD_STAFF_CHANNEL_ID", 0)

        # Survivor cards (survivors.py). The milestones' channel (0 = DISCORD_CHANNEL_ID):
        self.MILESTONE_CHANNEL_ID = _env_int("MILESTONE_CHANNEL_ID", 0)
        # The private copy of the game's and mods' art, ";" between folders (empty = Discord pictures):
        self.SURVIVOR_ART_DIRS = _env("SURVIVOR_ART_DIRS", "")
        # Survivor studio in Discord (survivor_web.py). Port 0 = off.
        self.STUDIO_PORT = _env_int("STUDIO_PORT", 0)
        self.STUDIO_BIND = _env("STUDIO_BIND", "127.0.0.1")
        self.STUDIO_PUBLIC_URL = _env("STUDIO_PUBLIC_URL", "")
        self.STUDIO_ACTIVITY = _env("STUDIO_ACTIVITY", "false").strip().lower() in ("1", "true", "yes", "on")
        self.DISCORD_CLIENT_SECRET = _env("DISCORD_CLIENT_SECRET", "")

        # Barangay Tales progression export (weekly RP leaderboard, ladder ranks).
        # Defaults to BT2's {SFTP_LUA_DIR}/BLib2/mods/barangaytales2/progression.json
        # (bt_progression.export_path).
        self.BT_PROGRESSION_PATH = _env("BT_PROGRESSION_PATH")
        # Where in-game ranks come from: "bt_ladder" (Barangay Tales weekly
        # reputation ladder) or "roles" (the RANK_1..6 Discord roles).
        self.RANK_SOURCE = _env("RANK_SOURCE", "bt_ladder").strip().lower()
        # bt_ladder only: also give linked members the matching RANK_n role
        # (and take the other rank roles away). Needs Manage Roles.
        self.RANK_LADDER_ROLES = _env("RANK_LADDER_ROLES", "false").strip().lower() in ("1", "true", "yes", "on")

        # Mod update checker (Steam Workshop) — optional key for unlisted items.
        self.STEAM_API_KEY = _env("STEAM_API_KEY", "")
        self.MOD_UPDATE_STATE_PATH = _env("MOD_UPDATE_STATE_PATH", "mod_update_state.json")

        # Automatic cleanup of bot-generated files (see cleanup.py).
        self.CLEANUP_INTERVAL_HOURS = _env_int("CLEANUP_INTERVAL_HOURS", 24)
        self.CLEANUP_STALE_HOURS = _env_int("CLEANUP_STALE_HOURS", 24)

        print(f"Config loaded: RCON={self.RCON_HOST}:{self.RCON_PORT} "
              f"Guild={self.GUILD_ID} Channel={self.CHANNEL_ID} "
              f"SFTP={self.SFTP_HOST}:{self.SFTP_PORT}")

    def validate(self) -> List[str]:
        errors = []
        if not self.TOKEN:
            errors.append("DISCORD_TOKEN is not set")
        if not self.CHANNEL_ID:
            errors.append("DISCORD_CHANNEL_ID is not set")
        if not self.GUILD_ID:
            errors.append("DISCORD_GUILD_ID is not set")
        if not self.RCON_PASSWORD:
            errors.append("RCON_PASSWORD is not set")
        if not self.SFTP_HOST:
            errors.append("SFTP_HOST is not set")
        if not self.SFTP_USER:
            errors.append("SFTP_USER is not set")
        if not self.SFTP_PASSWORD and not self.SFTP_KEY_PATH:
            errors.append("SFTP_PASSWORD or SFTP_KEY_PATH is not set")
        return errors


# =============================================================================
# CUSTOM EMOJIS
# =============================================================================

class Emojis:
    HAPPY          = _env("EMOJI_HAPPY")          or "\U0001f7e2"   # 🟢
    DIZZY          = _env("EMOJI_DIZZY")          or "\U0001f635"   # 😵
    PANIC          = _env("EMOJI_PANIC")          or "\U0001f534"   # 🔴
    ANGRY          = _env("EMOJI_ANGRY")          or "\u26d4"       # ⛔
    JEEVES         = _env("EMOJI_JEEVES")         or "\U0001f9d1"   # 🧑
    SPIFFO_POP     = _env("EMOJI_SPIFFO_POP")     or "\U0001f389"   # 🎉
    SPIFFO_WAVE    = _env("EMOJI_SPIFFO_WAVE")    or "\U0001f44b"   # 👋
    SPIFFO_EDUCATE = _env("EMOJI_SPIFFO_EDUCATE") or "\u2757"       # ❗
    SPIFFO_KATANA  = _env("EMOJI_SPIFFO_KATANA")  or "\u26a0\ufe0f" # ⚠️
    SPIFFO_STOP    = _env("EMOJI_SPIFFO_STOP")    or "\U0001f6d1"   # 🛑


# =============================================================================
# SERVER STATE
# =============================================================================

class ServerState:
    def __init__(self):
        self.server_ready = False        # bot is monitoring (set True on startup)
        self.skip_next_restart = False   # inert — restart scheduling is host-managed
        self.players_online = False
        self.player_count = 0
        self.player_names: Set[str] = set()
        self.last_rcon_ok = False
        self.last_alive_ts: float = 0.0
        self.alive_source: str = "none"
        self.expecting_restart = False
        self.restart_expected_until = 0.0
        self.restart_shutdown_started = False  # set True once players are kicked (real shutdown)
        self.maintenance = False  # /maintenance: players kicked, admins restart from the console
        self.death_log_active = False  # True once the Death Log mod's file is seen
        self.server_started_at = 0.0  # epoch time the server last came up (mod-check baseline)
        # Latest RCON probe by monitor_server_state, shared so other loops
        # (the dashboard) don't open their own connection for the same answer.
        self.rcon_online: Optional[bool] = None
        self.rcon_checked_at = 0.0  # time.monotonic() of that probe

    def record_rcon_probe(self, online: bool) -> None:
        self.rcon_online = online
        self.rcon_checked_at = time.monotonic()

    def recent_rcon_probe(self, max_age: float) -> Optional[bool]:
        """The shared probe result if it's at most `max_age` seconds old, else None."""
        if self.rcon_online is None or time.monotonic() - self.rcon_checked_at > max_age:
            return None
        return self.rcon_online

    def mark_alive(self, source: str) -> None:
        """Record that the server was observably alive just now."""
        self.last_alive_ts = time.time()
        self.alive_source = source

    def seconds_since_alive(self) -> Optional[float]:
        if self.last_alive_ts <= 0:
            return None
        return max(0.0, time.time() - self.last_alive_ts)

    def expect_restart(self, duration_seconds: float = 900.0) -> None:
        """Flag that a restart is in progress (mod update / scheduled)."""
        self.expecting_restart = True
        self.restart_expected_until = time.time() + duration_seconds
        self.restart_shutdown_started = False  # will flip True once players are kicked

    def restart_expected(self) -> bool:
        """True while a restart is expected (auto-expires)."""
        if self.expecting_restart and time.time() > self.restart_expected_until:
            self.expecting_restart = False
            self.restart_shutdown_started = False
            self.maintenance = False
        return self.expecting_restart


# =============================================================================
# RCON HELPER
# =============================================================================

class RCONHelper:
    def __init__(self, config: Config):
        self.host = config.RCON_HOST
        self.port = config.RCON_PORT
        self.password = config.RCON_PASSWORD
        # Last failure detail, for surfacing exact RCON errors to callers.
        self.last_error: Optional[str] = None

    async def send_command(self, command: str, timeout: int = 10) -> Optional[str]:
        try:
            result = await asyncio.wait_for(
                rcon.source.rcon(command, host=self.host, port=self.port, passwd=self.password),
                timeout=timeout,
            )
            self.last_error = None
            return result
        except asyncio.TimeoutError:
            self.last_error = f"RCON timed out after {timeout}s"
            print(f"RCON timeout ({timeout}s): {command}")
            return None
        except EmptyResponse:
            # Empty response = the command ran with no output (normal for
            # adduser/save/quit); not a failure.
            self.last_error = None
            return None
        except (socket.timeout, ConnectionRefusedError, OSError,
                SessionTimeout, UnexpectedTerminator, WrongPassword) as e:
            self.last_error = f"{type(e).__name__}: {e}"
            print(f"RCON error: {e}")
            return None

    async def broadcast(self, message: str) -> None:
        """Red-alert servermsg + alert sound via the Lua bridge."""
        await self.send_command(f'servermsg "{message}"')
        await lua_bridge.broadcast(message, sound_only=True)

    async def save_and_quit(self) -> None:
        await self.send_command("save")
        await asyncio.sleep(8)
        await self.send_command("quit")

    def is_server_online(self, timeout: int = 5) -> bool:
        try:
            with Client(self.host, self.port, passwd=self.password, timeout=timeout) as client:
                client.run("players")
                self.last_error = None
                return True
        except (socket.timeout, ConnectionRefusedError, OSError,
                EmptyResponse, SessionTimeout, UnexpectedTerminator, WrongPassword) as e:
            self.last_error = f"{type(e).__name__}: {e}"
            return False

    @staticmethod
    def parse_players(response: str) -> Tuple[Set[str], int]:
        """Parse player names and count from RCON 'players' output."""
        names: Set[str] = set()
        count = 0
        if not response:
            return names, count
        for line in response.splitlines():
            stripped = line.strip()
            if stripped.startswith("-"):
                name = stripped.lstrip("-").strip()
                if name:
                    names.add(name)
            elif "Players connected (" in stripped:
                try:
                    count = int(stripped[stripped.index("(") + 1:stripped.index(")")])
                except (ValueError, IndexError):
                    pass
        return names, count


# =============================================================================
# DISCORD BOT
# =============================================================================

RESTART_GRACE_SECONDS = 300  # 5 min: offline longer than this = a real "down", not a restart
UP_DEBOUNCE_SECONDS = 60   # min offline before "up/restart complete" is announced (filters RCON blips)


class PZBot(commands.Bot):
    Emojis = Emojis

    def __init__(self, config: Config):
        # Never let relayed text ping @everyone/@here; role/user pings stay
        # allowed for the announcements that use them on purpose.
        # Only the gateway events the bot uses (Intents.all() also cached every
        # member's presence, voice state, emoji and sticker, and streamed their
        # updates): guilds, members (get_member, on_member_update for rank roles)
        # and guild messages + content (chat relay). No message cache: nothing
        # reads cached messages (edits/deletes aren't handled; history is fetched).
        intents = discord.Intents.none()
        intents.guilds = True
        intents.members = True
        intents.guild_messages = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents, max_messages=None,
                         allowed_mentions=discord.AllowedMentions(everyone=False, roles=True, users=True))
        self.config = config
        self.state = ServerState()
        self.rcon = RCONHelper(config)
        self.features = features.FeatureFlags()
        self._was_online = None
        self._offline_since = None
        self._down_announced = False
        self._restart_announced = False
        self._down_noticed = False  # the one-line "down" notice went out (status_notice.py)

    async def setup_hook(self) -> None:
        guild = discord.Object(id=self.config.GUILD_ID)

        # Initialize the SFTP client and the Lua bridge (must happen before extensions load).
        sftp_client.init(
            host=self.config.SFTP_HOST,
            port=self.config.SFTP_PORT,
            username=self.config.SFTP_USER,
            password=self.config.SFTP_PASSWORD,
            key_path=self.config.SFTP_KEY_PATH,
        )
        lua_bridge.init(self)

        for ext in ("lb_sync", "player_tracker", "death_log", "rank_sync", "chat_relay", "siege_night",
                    "jeeves_drops", "jamies_fortune", "jamies_collapse", "jeeves_modmanager", "server_status",
                    "restart_watch", "feature_controls", "whitelist", "stats", "survivors", "survivor_web", "weekly_rp", "cleanup",
                    "help", "admin_panel", "player_panel", "season", "game_admin",
                    "item_grants"):
            try:
                await self.load_extension(ext)
                print(f"Loaded {ext}")
            except Exception as e:
                print(f"Failed to load {ext}: {e}")
                import traceback
                traceback.print_exc()

        self.tree.copy_global_to(guild=guild)
        try:
            await self.tree.sync(guild=guild)
            print(f"Commands synced to guild {guild.id}")
        except discord.Forbidden as e:
            print(f"WARNING: Could not sync slash commands — {e}")
            print("  The bot is likely missing the 'applications.commands' scope.")
            print("  Re-invite it with an OAuth2 URL that includes BOTH 'bot' AND 'applications.commands'.")
        except discord.HTTPException as e:
            print(f"WARNING: Could not sync slash commands — {e}")

    def get_notification_channel(self) -> Optional[discord.TextChannel]:
        return self.get_channel(self.config.CHANNEL_ID)

    def get_server_notification_channel(self) -> Optional[discord.TextChannel]:
        """Channel for server up/down banners (dedicated if configured, else the main channel)."""
        ch_id = self.config.SERVER_NOTIFICATION_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    def get_death_logs_channel(self) -> Optional[discord.TextChannel]:
        """Channel for death-log notifications (dedicated if configured, else the main channel)."""
        ch_id = self.config.DEATH_LOGS_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    def get_airdrop_channel(self) -> Optional[discord.TextChannel]:
        """Channel for air-drop notifications (dedicated if configured, else the main channel)."""
        ch_id = self.config.AIRDROP_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    def get_jackpot_channel(self) -> Optional[discord.TextChannel]:
        """Channel for Jamie's Fortune jackpots (dedicated if configured, else the main channel)."""
        ch_id = self.config.JACKPOT_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    def get_collapse_channel(self) -> Optional[discord.TextChannel]:
        """Channel for Jamie's Collapse announcements (dedicated if configured, else the main channel)."""
        ch_id = self.config.COLLAPSE_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    def get_siege_channel(self) -> Optional[discord.TextChannel]:
        """Channel for siege-night notifications (dedicated if configured, else the main channel)."""
        ch_id = self.config.SIEGE_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    def get_join_leave_channel(self) -> Optional[discord.TextChannel]:
        """Channel for join/leave notifications (dedicated if configured, else the main channel)."""
        ch_id = self.config.JOIN_LEAVE_CHANNEL_ID or self.config.CHANNEL_ID
        return self.get_channel(ch_id)

    async def send_notification(self, title: str, colour: discord.Colour = discord.Colour.purple(),
                                description: Optional[str] = None) -> None:
        channel = self.get_notification_channel()
        if not channel:
            print(f"Warning: notification channel {self.config.CHANNEL_ID} not found")
            return
        try:
            await channel.send(embed=discord.Embed(title=title, colour=colour, description=description))
        except discord.Forbidden:
            print(f"Warning: Missing 'Send Messages' permission in notification channel "
                  f"{self.config.CHANNEL_ID}. Re-invite the bot with 'Send Messages' and 'Embed Links'.")
        except discord.HTTPException as e:
            print(f"Warning: failed to send notification: {e}")

    async def send_notification_to(self, channel, title: str,
                                   colour: discord.Colour = discord.Colour.purple(),
                                   description: Optional[str] = None) -> None:
        """Send a simple title+colour embed to a specific channel."""
        if not channel:
            return
        try:
            await channel.send(embed=discord.Embed(title=title, colour=colour, description=description))
        except discord.Forbidden:
            print(f"Warning: Missing 'Send Messages' permission in channel {channel.id}.")
        except discord.HTTPException as e:
            print(f"Warning: failed to send notification: {e}")

    async def send_to_channel(self, channel, role_id: int, embed: discord.Embed) -> None:
        """Send an embed to a channel with an optional role @mention."""
        if not channel:
            return
        content = f"<@&{role_id}> " if role_id else None
        try:
            await channel.send(content=content, embed=embed)
        except discord.HTTPException as e:
            print(f"Warning: failed to send embed: {e}")

    async def send_banner(self, image_path: str, caption: str = None) -> None:
        """Send a banner image (local file) + @-mention to the server-notification channel."""
        channel = self.get_server_notification_channel()
        if not channel:
            print(f"[Announce] No notification channel for banner: {image_path}")
            return
        path = Path(image_path)
        if not path.is_absolute():
            path = Path(__file__).parent / path
        mention = f"<@&{self.config.NOTIFY_ROLE_ID}> " if self.config.NOTIFY_ROLE_ID else ""
        content = (mention + (caption or "")).strip() or None
        if not path.is_file():
            print(f"[Announce] Banner image not found: {image_path} — falling back to text")
            if content:
                await channel.send(content=content)
            else:
                await self.send_notification(caption or "Announcement", discord.Colour.purple())
            return
        try:
            await channel.send(content=content, file=discord.File(str(path)))
            print(f"[Announce] Sent banner: {image_path}")
        except Exception as e:
            print(f"[Announce] Failed to send banner {image_path}: {e}")

    # ---- Monitoring ----------------------------------------------------------

    async def poll_players(self) -> Optional[str]:
        """Update player state, preferring the mod bridge and falling back to RCON.

        The mod's `jeeves_world_status.txt` (written by `getOnlinePlayers()`) is the
        authoritative roster; RCON `players` is the English-prose fallback that has to
        be re-parsed. A fresh status file also proves the game loop is ticking, which
        RCON alone cannot.
        """
        status, age = await lua_bridge.read_world_status_with_age()

        if (status is not None and age is not None
                and age <= 90.0
                and status.get("playerCount") is not None):
            try:
                count = int(status["playerCount"])
            except (TypeError, ValueError):
                count = None
            if count is not None:
                raw = str(status.get("players", "") or "")
                names = {n.strip() for n in raw.split(",") if n.strip()}
                self.state.player_names = names
                self.state.player_count = count
                self.state.players_online = count > 0
                self.state.mark_alive("bridge")
                return None

        response = await self.rcon.send_command("players")
        if response is not None:
            self.state.last_rcon_ok = True
            self.state.player_names, self.state.player_count = self.rcon.parse_players(response)
            self.state.players_online = self.state.player_count > 0
            self.state.mark_alive("rcon")
        else:
            self.state.last_rcon_ok = False
        return response

    @tasks.loop(seconds=15)
    async def monitor_server_state(self):
        """Announce server up/down, distinguishing restarts from real outages."""
        # The RCON probe is a blocking socket call; keep it off the event loop.
        online = await asyncio.to_thread(self.rcon.is_server_online)
        self.state.record_rcon_probe(online)
        prev = self._was_online
        now = time.time()

        if prev is not None:
            if online and not prev:
                # Server came back online — but ignore brief RCON blips so we don't
                # announce "restart complete" before the real restart.
                offline_duration = (now - self._offline_since) if self._offline_since else None
                if offline_duration is None and not self.state.restart_shutdown_started:
                    # Never seen going offline (no offline start time): nothing to announce.
                    print("[Announce] Online again without a recorded outage; no banner")
                elif (offline_duration is not None and offline_duration < UP_DEBOUNCE_SECONDS
                        and not self.state.restart_shutdown_started):
                    print(f"[Announce] Ignoring brief offline blip ({offline_duration:.0f}s)")
                    self._offline_since = None
                else:
                    if self.features.is_enabled("server_up_down"):
                        if self.state.maintenance:
                            await self.send_banner(self.config.ANNOUNCE_UP_IMAGE,
                                                   f"{Emojis.HAPPY} Maintenance complete — server is back online!")
                        elif self._down_announced:
                            await self.send_banner(self.config.ANNOUNCE_UP_IMAGE,
                                                   f"{Emojis.HAPPY} Server is back online!")
                        elif self.state.restart_expected():
                            await self.send_banner(self.config.ANNOUNCE_UP_IMAGE,
                                                   f"{Emojis.HAPPY} Server restart complete!")
                        else:
                            await self.send_banner(self.config.ANNOUNCE_UP_IMAGE,
                                                   f"{Emojis.HAPPY} Server is back online!")
                    print("[Announce] Server UP transition")
                    if self._down_noticed:
                        await self._status_notice(True)
                    self._down_announced = False
                    self._offline_since = None
                    self.state.expecting_restart = False
                    self.state.restart_shutdown_started = False
                    self.state.maintenance = False
                    self.state.server_started_at = now  # mod-check baseline
            elif not online and prev:
                # Just went offline — debounce first (filters brief RCON blips),
                # then announce "restarting" once it's clearly a real offline.
                self._offline_since = now
                self._down_announced = False
                self._restart_announced = False
                print("[Announce] Server offline (debouncing)")
            elif not online and not prev:
                # Still offline. After the blip debounce, announce "restarting";
                # after the longer grace period, correct it to a real "down".
                offline_duration = (now - self._offline_since) if self._offline_since else 0
                # A restart the bot started (players kicked) is down for sure: no need to wait.
                if not self._down_noticed and (offline_duration > UP_DEBOUNCE_SECONDS
                                               or self.state.restart_shutdown_started):
                    if self.state.maintenance:
                        reason = "maintenance"
                    elif self.state.restart_expected():
                        reason = "restarting"
                    else:
                        reason = ""
                    await self._status_notice(False, reason)
                if (not self._restart_announced
                        and not self.state.restart_expected()
                        and offline_duration > UP_DEBOUNCE_SECONDS):
                    if self.features.is_enabled("server_up_down"):
                        await self.send_banner(self.config.ANNOUNCE_RESTART_IMAGE,
                                               "🔄 Server is restarting...")
                    self._restart_announced = True
                    print("[Announce] Server restarting banner sent")
                if (not self._down_announced
                        and not self.state.restart_expected()
                        and self._offline_since is not None
                        and offline_duration > RESTART_GRACE_SECONDS):
                    if self.features.is_enabled("server_up_down"):
                        await self.send_banner(self.config.ANNOUNCE_DOWN_IMAGE,
                                               f"{Emojis.PANIC} Server went offline!")
                    self._down_announced = True
                    print("[Announce] Server DOWN (real outage)")

        self._was_online = online

    async def _status_notice(self, up: bool, reason: str = "") -> None:
        """The one-line notice in STATUS_NOTICE_CHANNEL_IDS (status_notice.py)."""
        self._down_noticed = not up
        ids = self.config.STATUS_NOTICE_CHANNEL_IDS
        if not ids or not self.features.is_enabled("status_notices"):
            return
        sent = await status_notice.send(self, ids, status_notice.notice_text(up, reason),
                                        self.config.STATUS_NOTICE_ROLE_ID)
        print(f"[StatusNotice] {'up' if up else 'down'} notice sent to {sent}/{len(ids)} channel(s)")

    @monitor_server_state.before_loop
    async def _before_monitor(self):
        await self.wait_until_ready()


# =============================================================================
# BOT INSTANCE
# =============================================================================

print("=" * 50)
print("PZ Tambayan Discord Bot starting...")
print("=" * 50)

config = Config()
errors = config.validate()
if errors:
    for e in errors:
        print(f"  ❌ {e}")
    sys.exit(1)
print("\n✅ Configuration validated successfully!\n")

bot = PZBot(config)


@bot.event
async def on_ready() -> None:
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    # The bot monitors regardless of server state; SFTP connects lazily on first use.
    bot.state.server_ready = True
    if bot.monitor_server_state.is_running():
        # on_ready fires again after a gateway reconnect; the monitor already
        # has its baseline, and re-probing here would race it.
        return
    # Set the online baseline silently — no startup message or up/down banner here.
    # Real up/down transitions are announced by monitor_server_state after startup.
    # The baseline is set BEFORE the monitor starts: running both probes at
    # once raced (two RCON connections), and a failed baseline probe followed
    # by a good monitor probe looked like "server back online".
    bot._was_online = await asyncio.to_thread(bot.rcon.is_server_online, 10)
    bot.state.record_rcon_probe(bot._was_online)
    if bot._was_online:
        # Server was already up at boot — we can't know its exact start time, so
        # baseline the mod-check from now.
        bot.state.server_started_at = time.time()
    else:
        # Count the offline time from boot, so a probe that fails once at boot
        # and then succeeds is filtered as a blip (UP_DEBOUNCE_SECONDS).
        bot._offline_since = time.time()
    bot.monitor_server_state.start()
    print(f"[Startup] Bot started up OK — server {'online' if bot._was_online else 'offline'} (baseline set; no Discord message sent)")


# =============================================================================
# ROLE CHECKS
# =============================================================================

async def _send_error(interaction: discord.Interaction, embed: discord.Embed) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except discord.NotFound:
        pass
    except discord.HTTPException:
        pass


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    if isinstance(error, app_commands.MissingRole):
        embed = discord.Embed(
            title=f"{Emojis.ANGRY} Permission Denied",
            description=f"You need the **{error.missing_role}** role to use this command.",
            colour=discord.Colour.red())
    elif isinstance(error, app_commands.CheckFailure):
        embed = discord.Embed(
            title=f"{Emojis.ANGRY} Permission Denied",
            description="You don't have permission to use this command.",
            colour=discord.Colour.red())
    else:
        print(f"[CommandError] {type(error).__name__}: {error}")
        embed = discord.Embed(
            title=f"{Emojis.PANIC} An error occurred", description=str(error),
            colour=discord.Colour.red())
    await _send_error(interaction, embed)


async def _respond(interaction: discord.Interaction, title: str,
                   colour: discord.Colour = discord.Colour.purple(),
                   ephemeral: bool = True, description: str = None) -> None:
    embed = discord.Embed(title=title, colour=colour, description=description)
    await interaction.response.send_message(embed=embed, ephemeral=ephemeral)


# =============================================================================
# SLASH COMMANDS
# =============================================================================

@bot.tree.command(name="hello", description="Health check — the bot replies if it is alive.")
@require_role(config.DEFAULT_ROLE)
async def cmd_hello(interaction: discord.Interaction) -> None:
    await _respond(interaction, "Hello!")


@bot.tree.command(name="online", description="Checks if the game server is online.")
@require_role(config.DEFAULT_ROLE)
async def cmd_online(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    if await asyncio.to_thread(bot.rcon.is_server_online):
        await bot.send_notification(f"{Emojis.HAPPY} Server is Online!", discord.Colour.green())
    else:
        await bot.send_notification(f"{Emojis.PANIC} Server is Offline!", discord.Colour.red())
    await interaction.followup.send(
        embed=discord.Embed(title="Check complete — see the notification channel.",
                            colour=discord.Colour.purple()),
        ephemeral=True)


@bot.tree.command(name="players", description="List players currently connected.")
@require_role(config.DEFAULT_ROLE)
async def cmd_players(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)  # RCON can take longer than 3 s
    response = await bot.rcon.send_command("players")
    await interaction.followup.send(embed=discord.Embed(
        title="Connected players", colour=discord.Colour.purple(),
        description=response or "Failed to get player list"), ephemeral=True)


@bot.tree.command(name="playerlist", description="Show everyone who has ever joined.")
@require_role(config.DEFAULT_ROLE)
async def cmd_playerlist(interaction: discord.Interaction) -> None:
    from player_tracker import get_all_players
    players = get_all_players()
    if not players:
        await _respond(interaction, "No players recorded yet.")
        return
    lines = [f"**{u}** — {c} session(s), first seen {f[:10]}"
             for u, f, _, c in players[:25]]
    desc = "\n".join(lines)
    if len(players) > 25:
        desc += f"\n\n*...and {len(players) - 25} more*"
    desc += "\n\n*Kills, deaths and playtime: `/stats <name>` or `/leaderboard`.*"
    await _respond(interaction, f"Player Database ({len(players)} total)", description=desc)


@bot.tree.command(name="teleport", description="Teleport player1 to player2's location.")
@require_role(config.DEFAULT_ROLE)
async def cmd_teleport(interaction: discord.Interaction, player1: str, player2: str) -> None:
    await interaction.response.defer(ephemeral=True)
    await bot.rcon.send_command(f'teleport ("{player1}", "{player2}")')
    await interaction.followup.send(embed=discord.Embed(
        title=f"Attempting to teleport {player1} to {player2}.", colour=discord.Colour.purple()),
        ephemeral=True)


@bot.tree.command(name="setaccesslevel", description="Set a player's server access level.")
@require_role(config.DEFAULT_ROLE)
async def cmd_setaccesslevel(interaction: discord.Interaction, player: str, level: str) -> None:
    valid_levels = ["admin", "moderator", "overseer", "gm", "observer", "none"]
    if level.lower() not in valid_levels:
        await _respond(interaction, f"Invalid access level: {level}. Valid: {', '.join(valid_levels)}",
                       discord.Colour.red())
        return
    await interaction.response.defer(ephemeral=True)
    await bot.rcon.send_command(f'setaccesslevel "{player}" "{level.lower()}"')
    await interaction.followup.send(embed=discord.Embed(
        title=f"Set {player}'s access level to **{level.lower()}**.", colour=discord.Colour.purple()),
        ephemeral=True)


@cmd_setaccesslevel.autocomplete("level")
async def _accesslevel_autocomplete(interaction: discord.Interaction, current: str):
    levels = ["admin", "moderator", "overseer", "gm", "observer", "none"]
    return [app_commands.Choice(name=lvl, value=lvl) for lvl in levels if current.lower() in lvl.lower()]


@bot.tree.command(name="msg", description="Broadcast a message to the server.")
@require_role(config.DEFAULT_ROLE)
async def cmd_msg(interaction: discord.Interaction, message: str) -> None:
    await interaction.response.defer(ephemeral=True)
    await bot.rcon.broadcast(message)
    await interaction.followup.send(embed=discord.Embed(title="Message sent", colour=discord.Colour.purple()),
                                    ephemeral=True)


@bot.tree.command(name="stop", description="Gracefully shut the game server down (RCON save + quit).")
@require_role(config.DEFAULT_ROLE)
async def cmd_stop(interaction: discord.Interaction) -> None:
    await _respond(interaction, "Saving and shutting down via RCON...", ephemeral=False)
    await bot.rcon.save_and_quit()
    await bot.send_notification(
        f"{Emojis.PANIC} Shutdown command sent (RCON save + quit). Start it again via the host panel.",
        discord.Colour.red())


@bot.tree.command(name="announce", description="Post a server announcement banner.")
@require_role(config.DEFAULT_ROLE)
@app_commands.choices(kind=[
    app_commands.Choice(name="Server Up", value="up"),
    app_commands.Choice(name="Server Restarting", value="restarting"),
    app_commands.Choice(name="Server Down", value="down"),
    app_commands.Choice(name="Mod Update", value="modupdate"),
])
async def cmd_announce(interaction: discord.Interaction, kind: app_commands.Choice[str]) -> None:
    banners = {
        "up": (bot.config.ANNOUNCE_UP_IMAGE, f"{Emojis.HAPPY} Server is up!"),
        "restarting": (bot.config.ANNOUNCE_RESTART_IMAGE, f"{Emojis.SPIFFO_STOP} Server restarting — find shelter!"),
        "down": (bot.config.ANNOUNCE_DOWN_IMAGE, f"{Emojis.PANIC} Server is down!"),
        "modupdate": (bot.config.ANNOUNCE_MOD_UPDATE_IMAGE, f"{Emojis.SPIFFO_EDUCATE} Mod update — server restarting soon!"),
    }
    image, caption = banners[kind.value]
    await _respond(interaction, f"Posting {kind.name} announcement...", ephemeral=False)
    await bot.send_banner(image, caption)


@bot.tree.command(name="playsound", description="Trigger a Jeeves Alerts sound on all connected players.")
@require_role(config.DEFAULT_ROLE)
@app_commands.choices(sound=[
    app_commands.Choice(name="Alarm 1", value="1"),
    app_commands.Choice(name="Alarm 2", value="2"),
    app_commands.Choice(name="Alarm 3", value="3"),
    app_commands.Choice(name="Alarm 4", value="4"),
    app_commands.Choice(name="Alarm 5", value="5"),
    app_commands.Choice(name="Ambient Creak", value="6"),
    app_commands.Choice(name="Ambient Keyboard", value="7"),
    app_commands.Choice(name="Chime Peaceful", value="8"),
    app_commands.Choice(name="Chime Sword", value="9"),
    app_commands.Choice(name="Chime Walkie", value="10"),
    app_commands.Choice(name="Chime Wrong", value="11"),
])
async def cmd_playsound(interaction: discord.Interaction, sound: app_commands.Choice[str], message: str = None) -> None:
    await interaction.response.defer(ephemeral=True)
    success = await lua_bridge.playsound(int(sound.value), message)
    desc = f"Sound: **{sound.name}**"
    if message:
        desc += f"\nMessage: *{message}*"
    colour = discord.Colour.purple() if success else discord.Colour.red()
    title = "\U0001f50a Sound triggered!" if success else "Failed to trigger sound"
    await interaction.followup.send(embed=discord.Embed(title=title, description=desc, colour=colour),
                                    ephemeral=True)


# =============================================================================
# RANK COMMAND
# =============================================================================

_RANK_INFO = {n: (r.name, r.colour, r.emoji) for n, r in ranks.RANKS.items()}


@bot.tree.command(name="myrank", description="Show your current in-game rank and chat color.")
async def cmd_myrank(interaction: discord.Interaction) -> None:
    rank_cog = bot.get_cog("RankSync")
    if rank_cog is not None and rank_cog.ranks_from_ladder:
        # Ranks follow the Barangay Tales ladder, keyed on the linked PZ name.
        highest = rank_cog.rank_for_discord_id(interaction.user.id)
        if highest is None:
            await _respond(interaction, "Not linked",
                           description="Link your PZ username with `/linkme` to see your rank. "
                                       "Ranks come from the Barangay Tales reputation ladder.")
            return
    else:
        highest = 0
        for role in interaction.user.roles:
            for rank_num, rank_role in config.RANKS.items():
                if role.name == rank_role and rank_num > highest:
                    highest = rank_num
    name, color, emoji = _RANK_INFO.get(highest, ("Unknown", "None", "\u2753"))
    await _respond(
        interaction,
        f"{emoji} {name} — Rank {highest}",
        description=f"Your in-game chat name color: **{color}**\n"
                    f"Your rank shows in-game as your chat name color.")


# =============================================================================
# ENTRY POINT
# =============================================================================

LOCK_FILE = Path(__file__).parent / "jeeves.lock"


def enforce_single_instance() -> None:
    my_pid = os.getpid()
    if LOCK_FILE.exists():
        try:
            old_pid = int(LOCK_FILE.read_text().strip())
        except (ValueError, OSError):
            old_pid = None
        if old_pid and old_pid != my_pid:
            # Check if the old PID is still alive (bot-local, same VPS).
            try:
                os.kill(old_pid, 0)
                print(f"[SingleInstance] Killing previous instance (PID {old_pid})...")
                import signal
                os.kill(old_pid, signal.SIGTERM)
                time.sleep(2)
            except ProcessLookupError:
                print(f"[SingleInstance] Stale lock file (PID {old_pid} gone).")
            except PermissionError:
                print(f"[SingleInstance] Cannot kill PID {old_pid} (permission denied).")
    try:
        LOCK_FILE.write_text(str(my_pid))
    except OSError as e:
        print(f"[SingleInstance] Warning: {e}")


if __name__ == "__main__":
    enforce_single_instance()
    try:
        print("Starting bot...")
        bot.run(config.TOKEN)
    finally:
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except OSError:
            pass
