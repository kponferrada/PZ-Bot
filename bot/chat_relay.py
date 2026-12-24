"""
Chat Relay Extension (SFTP).

Bridges in-game PZ chat with a Discord channel.

Game -> Discord:
  - Tails the server chat log over SFTP
  - Strips <RGB:...> color tags from author names
  - Posts the line as BLib2 Client's chat shows it: the player's mood, the name,
    emojis as pictures, item and map links (chat_text.py, chat_emoji.py)

Discord -> Game:
  - Listens for messages in the relay channel
  - Emojis become the :code: the game draws, or a readable :name:
  - Forwards them to the PZ server via the Lua file bridge (SFTP)

Config (config.env):
  CHAT_RELAY_CHANNEL_ID=  (Discord channel ID for the relay)
  SFTP_LOGS_DIR=          (remote path to the PZ server Logs folder)
"""

import asyncio
import re
import os
import time
import discord
from discord.ext import commands, tasks
from typing import Optional

import chat_emoji
import chat_text
import item_catalog
import lua_bridge
import sftp_client

# Regex to strip PZ rich-text tags from author names
RGB_TAG_RE = re.compile(r'<RGB:[^>]+>')
SIZE_TAG_RE = re.compile(r'<SIZE:[^>]+>')

# Parse player chat lines from the PZ server chat log
# Format: [timestamp][info] Got message:ChatMessage{chat=General, author='StewBag', text='hello'}.
CHAT_LINE_RE = re.compile(
    r"\[.*?\]\[info\] Got message:ChatMessage\{chat=(\w+), author='([^']+)', text='(.*)'\}\."
)

# How often to re-list the Logs folder for a newer (rotated) chat log.
_RESCAN_SECONDS = 10
# BLib2 writes its status file (players' moods) every 10 s.
_MOODS_SECONDS = 10

# Chat types we relay
RELAY_CHAT_TYPES = {'General'}

# In-game chat must never ping anyone on Discord.
_NO_MENTIONS = discord.AllowedMentions.none()


def strip_rgb_tags(text: str) -> str:
    """Remove all <RGB:...> and <SIZE:...> tags from a string."""
    text = RGB_TAG_RE.sub('', text)
    text = SIZE_TAG_RE.sub('', text)
    return text.strip()


class ChatRelay(commands.Cog):
    """Relays chat between PZ server and Discord."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._channel_id = int(os.getenv('CHAT_RELAY_CHANNEL_ID', '0'))
        self._log_dir = getattr(bot.config, 'SFTP_LOGS_DIR', None) or os.getenv('CHAT_LOG_PATH', '')
        self._file_pos = 0
        self._current_log = None
        self._buffer = ""  # trailing partial line from the last read
        self._last_scan = 0.0  # monotonic time of the last Logs/ listing
        self._active = False
        self._moods = {}  # lower-case username -> emoji code
        self._moods_at = None  # monotonic time they were read
        self._emoji_task = None

        if not self._channel_id:
            print("[ChatRelay] WARNING: CHAT_RELAY_CHANNEL_ID not set. Relay disabled.")
            return

        self._active = True
        self._tail_chat_log.start()
        self._emoji_task = asyncio.create_task(self._sync_emoji())
        print(f"[ChatRelay] Relay active. Channel={self._channel_id} Logs={self._log_dir}")

    def cog_unload(self):
        if self._active:
            self._tail_chat_log.cancel()
            if self._emoji_task:
                self._emoji_task.cancel()

    def _get_channel(self) -> Optional[discord.TextChannel]:
        return self.bot.get_channel(self._channel_id)

    async def _sync_emoji(self):
        """Put the game's chat emojis on Discord (once; later starts only check)."""
        await self.bot.wait_until_ready()
        try:
            n = await chat_emoji.sync(self.bot)
            print(f"[ChatRelay] Chat emojis ready ({n} uploaded).")
        except Exception as e:
            print(f"[ChatRelay] Chat emojis not uploaded, plain ones are used: {e}")
        await self._refresh_items()

    async def _refresh_items(self):
        """The game's item names; the icon file is looked at with every new list."""
        if await item_catalog.refresh():
            self._icons_task = asyncio.create_task(item_catalog.fetch_icons())

    async def _mood_of(self, author: str) -> Optional[str]:
        """The player's mood (an emoji code) from BLib2 Admin's status file,
        which is read again only when it is needed and may have changed."""
        now = time.monotonic()
        if self._moods_at is None or now - self._moods_at >= _MOODS_SECONDS:
            self._moods_at = now
            self._moods = await lua_bridge.read_chat_moods()
        return self._moods.get(author.lower())

    # ================================================================
    # Game -> Discord: tail the chat log over SFTP
    # ================================================================

    async def _find_latest_chat_log(self) -> Optional[str]:
        """Find the most recent chat log (PZ names them YYYY-MM-DD_HH-MM_chat.txt)."""
        if not self._log_dir:
            return None
        sftp = sftp_client.get()
        return await sftp.newest_matching(self._log_dir, '*chat*.txt')

    @tasks.loop(seconds=2.0)
    async def _tail_chat_log(self):
        if not self._active:
            return

        try:
            sftp = sftp_client.get()
            now = time.monotonic()
            if self._current_log is None or now - self._last_scan >= _RESCAN_SECONDS:
                self._last_scan = now
                log_file = await self._find_latest_chat_log()
            else:
                log_file = self._current_log
            if not log_file:
                return

            # Log rotation (a new file each server session): read the new file
            # from the start so the first messages after a restart aren't lost.
            # On the first file seen (startup), skip its history instead.
            if log_file != self._current_log:
                first = self._current_log is None
                self._current_log = log_file
                self._buffer = ""
                if first:
                    st = await sftp.stat(log_file)
                    self._file_pos = st[0] if st else 0
                    print(f"[ChatRelay] Now tailing: {log_file} (from {self._file_pos})")
                    return
                self._file_pos = 0
                print(f"[ChatRelay] Now tailing: {log_file}")

            try:
                st = await sftp.stat(log_file)
                if st is None:
                    self._last_scan = 0.0  # gone (moved away) -> rescan next tick
                    return
                if st[0] == self._file_pos:
                    return
                if st[0] < self._file_pos:
                    self._file_pos = 0  # truncated
                    self._buffer = ""
                new_text, self._file_pos = await sftp.tail(log_file, self._file_pos)
            except sftp_client.SftpError:
                return
            if not new_text:
                return
            # The game may be mid-line when we read; keep the partial line.
            self._buffer += new_text
            new_lines = self._buffer.split("\n")
            self._buffer = new_lines.pop()

            channel = self._get_channel()
            if not channel:
                return

            for line in new_lines:
                line = line.strip()

                match = CHAT_LINE_RE.search(line)
                if not match:
                    continue

                chat_type = match.group(1)
                raw_author = match.group(2)
                message_text = match.group(3)

                if chat_type not in RELAY_CHAT_TYPES:
                    continue

                clean_author = strip_rgb_tags(raw_author)

                if not chat_text.plain(message_text):
                    continue

                if self.bot.features.is_enabled("chat_relay"):
                    if "[item:" in message_text:
                        await self._refresh_items()
                        await item_catalog.ensure(self.bot, chat_text.items(message_text))
                    msg = chat_text.render(clean_author, message_text, await self._mood_of(clean_author))
                    try:
                        await channel.send(msg, allowed_mentions=_NO_MENTIONS)
                    except discord.HTTPException as e:
                        print(f"[ChatRelay] Discord send error: {e}")

        except Exception as e:
            print(f"[ChatRelay] Tail error: {e}")

    @_tail_chat_log.before_loop
    async def _before_tail(self):
        await self.bot.wait_until_ready()

        # Seek to end of current log so we don't replay history. If SFTP is
        # down now, the loop does the same on the first file it finds.
        try:
            log_file = await self._find_latest_chat_log()
            if log_file:
                sftp = sftp_client.get()
                st = await sftp.stat(log_file)
                self._file_pos = st[0] if st else 0
                self._current_log = log_file
                print(f"[ChatRelay] Tailing {log_file} from position {self._file_pos}")
        except sftp_client.SftpError as e:
            print(f"[ChatRelay] Initial seek failed ({e}); will retry in the loop.")

    # ================================================================
    # Discord -> Game: listen for messages in the relay channel
    # ================================================================

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Forward Discord messages from the relay channel to the game."""
        if not self._active:
            return
        if message.author.bot:
            return
        if message.channel.id != self._channel_id:
            return
        if message.content.startswith('/') or message.content.startswith('!'):
            return
        if not message.content.strip():
            return

        if not self.bot.features.is_enabled("chat_relay"):
            return
        try:
            # clean_content turns <@123>/<#456> into readable @name/#channel.
            await lua_bridge.chat_relay(chat_text.from_discord(message.author.display_name),
                                        chat_text.from_discord(message.clean_content))
        except Exception as e:
            print(f"[ChatRelay] Relay error: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(ChatRelay(bot))
    print("[ChatRelay] Extension loaded.")
