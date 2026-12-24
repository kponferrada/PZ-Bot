"""chat_emoji.py — the game chat's emojis as the bot's own Discord emojis.

The list and the pictures are BLib2's (`assets/chat_emoji.json`,
`assets/chat_emoji/<code>.png`, Microsoft Fluent Emoji, MIT). Never edit them
here: change `EMOJI` in BLib2's `tools/kit/fluent_emoji.py` and run it with
`--bot <this folder>`. `tests/test_chat_emoji.py` fails when they drift apart.

`sync` uploads each picture once as an *application emoji* (2000 per bot,
256 KiB each) named `em_<code>_<hash>`: a changed picture gets a new name, is
uploaded again, and the old one goes. `markup(code)` gives the uploaded emoji,
else the plain Unicode one, else `:code:`.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"
_DATA = json.loads((ASSETS / "chat_emoji.json").read_text(encoding="utf-8"))

GLYPHS: dict[str, str] = {e["code"]: e["glyph"] for e in _DATA["emoji"]}
EMOTICONS: dict[str, str] = _DATA["emoticons"]
STICKERS: frozenset[str] = frozenset(_DATA["stickers"])

_NAME_RE = re.compile(r"^em_(\w+)_[0-9a-f]{6}$")
_GIVE_UP_AFTER = 5          # failed uploads in a row (no permission, Discord down)

_markup: dict[str, str] = {}


def code_of(emoji_name: str) -> str | None:
    """`em_fire_1a2b3c` -> `fire`; None for an emoji that is not ours."""
    m = _NAME_RE.match(emoji_name)
    return m.group(1) if m else None


def markup(code: str, plain: bool = False) -> str:
    return (not plain and _markup.get(code)) or GLYPHS.get(code) or f":{code}:"


def png(code: str) -> bytes:
    return (ASSETS / "chat_emoji" / f"{code}.png").read_bytes()


def emoji_name(code: str, data: bytes) -> str:
    return f"em_{code}_{hashlib.sha1(data).hexdigest()[:6]}"


async def sync(client) -> int:
    """Upload the missing pictures, delete the outdated ones. -> uploaded.
    An emoji is usable as soon as it is up; the others show as plain ones."""
    existing = {}
    for e in await client.fetch_application_emojis():
        code = code_of(e.name)
        if code:
            existing[e.name] = e
            if code in GLYPHS:
                _markup[code] = str(e)
    wanted, uploaded, failed = set(), 0, 0
    for code in GLYPHS:
        data = await asyncio.to_thread(png, code)
        name = emoji_name(code, data)
        emoji = existing.get(name)
        if emoji is None:
            try:
                emoji = await client.create_application_emoji(name=name, image=data)
            except Exception as e:
                print(f"[ChatEmoji] could not upload {name}: {e}")
                failed += 1
                if failed >= _GIVE_UP_AFTER:
                    print("[ChatEmoji] giving up until the next start; plain emojis are used instead")
                    return uploaded
                # an older picture of this code stays in use until the next start
                wanted.update(n for n in existing if code_of(n) == code)
                continue
            uploaded += 1
            failed = 0
        wanted.add(name)
        _markup[code] = str(emoji)
    for name, emoji in existing.items():
        if name not in wanted:
            try:
                await emoji.delete()
            except Exception as e:  # an old picture left behind is harmless
                print(f"[ChatEmoji] could not delete old emoji {name}: {e}")
    return uploaded
