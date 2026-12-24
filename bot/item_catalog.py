"""item_catalog.py — the game's item names and icons, for item links in the chat relay.

Names: `blib2_items.txt`, which BLib2 Admin writes at each server start
(`id<TAB>name<TAB>icon`). `name(full)` is None for an id the server does not
have; without the file it is read from the id ("Base.ChickenFoot" ->
"Chicken Foot").

Icons: `item_icons.zip` beside this file (<icon>.png), made by BLib2's
`tools/item_icons.py`. A `blib2_item_icons.zip` on the game server, beside
`blib2_items.txt`, is fetched here when its size differs. The pictures are The
Indie Stone's and the mod authors' and this repository is public: the file is
gitignored, NEVER commit it or a picture from it.

An icon becomes one of the bot's application emojis (`it_<icon>_<hash>`) when
its item is first linked. Discord allows 2000 per bot, so past MAX_ICONS the
oldest go.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
import re
import time
import zipfile
from pathlib import Path

from PIL import Image

import game_files
import sftp_client

ITEMS_FILE = "blib2_items.txt"
ICONS_FILE = "blib2_item_icons.zip"
ICONS_PATH = Path(__file__).parent / "item_icons.zip"
MAX_ICONS = 1500
_HEAD = "# blib2 items 1"
_RECHECK_SECONDS = 60
_CHUNK = 1 << 20
_PREFIX = "it_"

_items: dict[str, tuple[str, str]] = {}      # id -> (name, icon)
_items_seen: tuple | None = None             # (path, size, mtime) of the list in use
_checked_at: float | None = None
_zip_names: dict[str, str] = {}              # lower-case icon -> its entry in the zip
_zip_seen: tuple | None = None
_emojis: dict[str, object] | None = None     # emoji name -> emoji (ours on Discord); None = not read yet
_markup: dict[str, str] = {}                 # lower-case icon -> emoji markup
_uploads: dict[str, asyncio.Task] = {}
_dead: set[str] = set()                      # icons that failed; tried again after a restart


# ---- names -------------------------------------------------------------------

def name_from_id(full: str) -> str:
    """"Base.ChickenFoot" -> "Chicken Foot"."""
    s = full.split(".", 1)[-1].replace("_", " ").replace("-", " ")
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return re.sub(r" +", " ", s).strip() or full


def name(full: str) -> str | None:
    """The game's name; None when the server has no such item."""
    if not _items:
        return name_from_id(full)
    row = _items.get(full)
    return row[0] if row else None


def parse(text: str) -> dict[str, tuple[str, str]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != _HEAD:
        return {}
    out = {}
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            out[parts[0]] = (parts[1].strip() or name_from_id(parts[0]), parts[2].strip() if len(parts) > 2 else "")
    return out


async def refresh() -> bool:
    """Read the list again when it changed (looked at once a minute at most).
    -> True when it did: BLib2 writes it at each server start."""
    global _items, _items_seen, _checked_at
    now = time.monotonic()
    if _checked_at is not None and now - _checked_at < _RECHECK_SECONDS:
        return False
    _checked_at = now
    try:
        path, st = await game_files.resolve_read(ITEMS_FILE)
        if st is None or (path, *st) == _items_seen:
            return False
        items = parse(await sftp_client.get().read_text(path))
        if items:                       # a half-written file: keep what we have, look again later
            _items, _items_seen = items, (path, *st)
            print(f"[ItemCatalog] {len(items)} item names read")
            return True
    except sftp_client.SftpError as e:
        print(f"[ItemCatalog] item names not read: {e}")
    return False


# ---- the icon file -----------------------------------------------------------

async def fetch_icons() -> bool:
    """Fetch the icon file from the game server when it is another one than ours."""
    try:
        path, st = await game_files.resolve_read(ICONS_FILE)
        if st is None or (ICONS_PATH.exists() and ICONS_PATH.stat().st_size == st[0]):
            return False
        sftp, part, at = sftp_client.get(), ICONS_PATH.with_suffix(".part"), 0
        with open(part, "wb") as f:
            while at < st[0]:
                data = await sftp.read_range(path, at, _CHUNK)
                if not data:
                    break
                f.write(data)
                at += len(data)
        if at != st[0] or not await asyncio.to_thread(zipfile.is_zipfile, part):
            part.unlink()
            print("[ItemCatalog] icon file on the server is not complete, ignored")
            return False
        os.replace(part, ICONS_PATH)
        print(f"[ItemCatalog] icon file fetched ({at / 1e6:.1f} MB)")
        return True
    except (sftp_client.SftpError, OSError) as e:
        print(f"[ItemCatalog] icon file not fetched: {e}")
        return False


def _picture(icon: str) -> bytes | None:
    """The icon as a square PNG for Discord, pixels kept sharp."""
    global _zip_names, _zip_seen
    try:
        st = ICONS_PATH.stat()
        with zipfile.ZipFile(ICONS_PATH) as z:
            if _zip_seen != (st.st_size, st.st_mtime):
                _zip_names = {n[:-4].lower(): n for n in z.namelist() if n.endswith(".png")}
                _zip_seen = (st.st_size, st.st_mtime)
            entry = _zip_names.get(icon.lower())
            if not entry:
                return None
            im = Image.open(io.BytesIO(z.read(entry))).convert("RGBA")
    except (OSError, zipfile.BadZipFile):
        return None
    side = max(im.size)
    square = Image.new("RGBA", (side, side))
    square.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    if side <= 64:
        square = square.resize((side * 2, side * 2), Image.NEAREST)
    buf = io.BytesIO()
    square.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---- icons on Discord --------------------------------------------------------

def emoji_name(icon: str, data: bytes) -> str:
    safe = re.sub(r"\W", "_", icon, flags=re.ASCII)[:20]
    return f"{_PREFIX}{safe}_{hashlib.sha1(data).hexdigest()[:6]}"


def icon(full: str) -> str:
    """The item's icon as emoji markup, "" when it is not on Discord."""
    row = _items.get(full)
    return _markup.get(row[1].lower(), "") if row else ""


async def _upload(client, key: str) -> None:
    global _emojis
    data = await asyncio.to_thread(_picture, key)
    if data is None:
        return                          # no picture of it (yet): the icon file may still come
    if _emojis is None:
        _emojis = {e.name: e for e in await client.fetch_application_emojis() if e.name.startswith(_PREFIX)}
    emoji_id = emoji_name(key, data)
    emoji = _emojis.get(emoji_id)
    if emoji is None:
        while len(_emojis) >= MAX_ICONS:
            old = min(_emojis.values(), key=lambda e: e.id)
            await old.delete()
            del _emojis[old.name]
            for k in [k for k, v in _markup.items() if v == str(old)]:
                del _markup[k]
        emoji = _emojis[emoji_id] = await client.create_application_emoji(name=emoji_id, image=data)
    _markup[key] = str(emoji)


async def _upload_all(client, keys: list[str]) -> None:
    for key in keys:
        try:
            await _upload(client, key)
        except Exception as e:
            _dead.add(key)
            print(f"[ItemCatalog] icon {key} not uploaded: {e}")
        finally:
            _uploads.pop(key, None)


async def ensure(client, fulls: list[str], timeout: float = 5.0) -> None:
    """Put these items' icons on Discord, waiting at most `timeout` seconds; a
    slower upload goes on and is there for the next line."""
    keys = {_items[f][1].lower() for f in fulls if f in _items and _items[f][1]}
    new = [k for k in sorted(keys) if k not in _markup and k not in _dead and k not in _uploads]
    if new:
        # one after the other: two at once could both make room or read the list
        before = set(_uploads.values())
        task = asyncio.create_task(_after(before, _upload_all(client, new)))
        _uploads.update({k: task for k in new})
    waiting = {_uploads[k] for k in keys if k in _uploads}
    if waiting:
        await asyncio.wait(waiting, timeout=timeout)


async def _after(tasks: set, work) -> None:
    if tasks:
        await asyncio.wait(tasks)
    await work
