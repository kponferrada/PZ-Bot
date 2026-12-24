"""The bot's copy of BLib2's chat emojis, and their upload to Discord.

Run from bot/:  python -m pytest tests
"""

import asyncio
import io
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

BOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOT))

import chat_emoji  # noqa: E402

_LUA = "Contents/mods/blib2-client/42/media/lua/client/BLib2Client/ChatEmoji.lua"
_IN_WORKSPACE = "01-FRAMEWORKS/Barangay/blib-v2"


def _chat_emoji_lua():
    """BLib2's list: BLIB2_DIR, else the workspace this repo (or worktree) belongs to."""
    roots = [Path(os.environ["BLIB2_DIR"])] if os.environ.get("BLIB2_DIR") else []
    dirs = list(BOT.parents)
    git = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                         cwd=BOT, capture_output=True, text=True)
    if git.returncode == 0:
        dirs += Path(git.stdout.strip()).parents
    roots += [d / _IN_WORKSPACE for d in dirs]
    return next((r / _LUA for r in roots if (r / _LUA).is_file()), None)


def test_the_copy_is_blib2s_list():
    lua = _chat_emoji_lua()
    if lua is None:
        pytest.skip("no BLib2 checkout here (set BLIB2_DIR)")
    text = lua.read_text(encoding="utf-8")
    section = lambda name: re.search(rf"^E\.{name} = \{{(.*?)\}}$", text, re.S | re.M).group(1)  # noqa: E731
    hint = "run BLib2's tools/kit/fluent_emoji.py --bot <pz-bot>/bot"
    assert re.findall(r'\{ "(\w+)", "', section("LIST")) == list(chat_emoji.GLYPHS), hint
    assert dict(re.findall(r'\["(.+?)"\] = "(\w+)"', section("EMOTICONS"))) == chat_emoji.EMOTICONS, hint
    assert set(re.findall(r'"(\w+)"', section("STICKERS"))) == chat_emoji.STICKERS, hint


def test_every_code_has_a_picture_discord_takes_and_a_plain_emoji():
    names = set()
    for code, glyph in chat_emoji.GLYPHS.items():
        data = chat_emoji.png(code)
        assert len(data) <= 256 * 1024
        assert Image.open(io.BytesIO(data)).size[0] == 128      # Discord's emoji size
        name = chat_emoji.emoji_name(code, data)
        assert re.fullmatch(r"\w{2,32}", name) and chat_emoji.code_of(name) == code
        names.add(name)
        assert glyph and not glyph.isascii(), code
    assert len(names) == len(chat_emoji.GLYPHS) <= 2000
    assert {p.stem for p in (BOT / "assets" / "chat_emoji").glob("*.png")} == set(chat_emoji.GLYPHS)


class _Emoji:
    def __init__(self, client, name):
        self.client, self.name = client, name

    def __str__(self):
        return f"<:{self.name}:1>"

    async def delete(self):
        self.client.emojis.remove(self)


class _Client:
    def __init__(self, names=(), fail=()):
        self.emojis = [_Emoji(self, n) for n in names]
        self.fail, self.tries = fail, 0

    async def fetch_application_emojis(self):
        return list(self.emojis)

    async def create_application_emoji(self, name, image):
        self.tries += 1
        if self.fail == "all" or chat_emoji.code_of(name) in self.fail:
            raise RuntimeError("no")
        self.emojis.append(_Emoji(self, name))
        return self.emojis[-1]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(chat_emoji, "_markup", {})


def test_sync_uploads_once_and_replaces_only_its_own_old_pictures():
    c = _Client(["em_fire_000000", "pzs_day_123456", "em_gone_000000"])
    assert asyncio.run(chat_emoji.sync(c)) == len(chat_emoji.GLYPHS)
    names = {e.name for e in c.emojis}
    assert "pzs_day_123456" in names and not {"em_fire_000000", "em_gone_000000"} & names
    assert re.fullmatch(r"<:em_fire_[0-9a-f]{6}:1>", chat_emoji.markup("fire"))
    assert asyncio.run(chat_emoji.sync(c)) == 0


def test_fallbacks_and_failed_uploads():
    assert chat_emoji.markup("fire") == "\U0001f525"
    assert chat_emoji.markup("nope") == ":nope:"
    c = _Client(["em_fire_000000"], fail={"fire", "zombie"})
    assert asyncio.run(chat_emoji.sync(c)) == len(chat_emoji.GLYPHS) - 2
    assert chat_emoji.markup("fire") == "<:em_fire_000000:1>"          # the old picture stays
    assert chat_emoji.markup("zombie") == chat_emoji.GLYPHS["zombie"]
    assert chat_emoji.markup("fire", plain=True) == "\U0001f525"
    c = _Client(fail="all")
    assert asyncio.run(chat_emoji.sync(c)) == 0
    assert c.tries == 5
