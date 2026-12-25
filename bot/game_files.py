"""game_files.py — where each game-side file lives, on PZ 42.22 and 42.23.

Up to 42.22 every mod file is in `Zomboid/Lua/`. From 42.23 on, a mod's files are
in `Zomboid/mod_storage/<its mod id, lowercased>/` (read in the 42.23.0-RC1 jar,
`zombie.Lua.ModStorage`). "Its mod" is the mod whose Lua FILE makes the call, so a
file written through BLib2 core (BotBridge, BLib2.Files) belongs to `blib2`, even
when blib2-admin or Barangay Tales asked for it.

The game's own rules, mirrored here:
  - a mod READS its folder first and falls back to the old `Lua/` file while its
    folder has none (`read_path`);
  - a mod WRITES only into its folder (so the bot writes there too: `write_path`).
    A command file the bot writes into `Lua/` is read once, then the mod empties
    its own copy in mod_storage, which hides every later command.

Config (main.Config):
  GAME_STORAGE           auto (default) | lua | mod_storage. auto = mod_storage once
                         `SFTP_MOD_STORAGE_DIR` exists on the server (checked every
                         60 s). Pin mod_storage on a 42.23 server: before any mod has
                         written, the folder may not exist yet.
  SFTP_MOD_STORAGE_DIR   default {SFTP_ZOMBOID_ROOT}/mod_storage
  MOD_STORAGE_IDS        overrides of the owners' mod ids, "key=id,key=id"; keys are
                         those of DEFAULT_IDS. The WIP test server: blib2=blib2-wip,
                         blib2_admin=blib2-admin-wip.
"""

from __future__ import annotations

import time
from pathlib import PurePosixPath

import sftp_client

# owner key -> the mod id as in Mods= (folder: lowercased)
DEFAULT_IDS = {
    "blib2": "blib2",                       # BLib2 core: BotBridge, BLib2.Files
    "blib2_admin": "blib2-admin",           # Deaths.lua writes the death log itself
    "jeeves": "JeevesIntegration",
    "jeeves_drops": "JeevesDrops",
    "jamies_collapse": "JamiesCollapse",
    "jamies_fortune": "JamiesFortune",
}

# file (relative to Lua/ or to the owner's folder) -> owner key
OWNERS = {
    "jeeves_commands.txt": "jeeves",
    "jeeves_chat.txt": "jeeves",
    "jeeves_world_status.txt": "jeeves",
    "jeeves_ranks.lua": "jeeves",
    "jeeves_drops_status.txt": "jeeves_drops",
    "jeeves_supply_event_status.txt": "jeeves_drops",
    "siege_night_status.txt": "blib2",
    "siege_night_commands.txt": "blib2",
    "blib2_discord_status.txt": "blib2",
    "blib2_discord_commands.txt": "blib2",
    "blib2_discord_chat.txt": "blib2",
    "blib2_discord_ranks.txt": "blib2",
    "blib2_items.txt": "blib2",
    "blib2_item_icons.zip": "blib2",         # put there by hand (item_catalog.py)
    "BLib2/mods/blib2/leaderboards/index.json": "blib2",   # its other files: the same folder (lb_sync.py)
    "BLib2/mods/barangaytales2/progression.json": "blib2",
    "BLib2/mods/blib2/characters/index.json": "blib2",     # its other files: the same folder (survivors.py)
    "BLib2/mods/blib2-economy/economy.json": "blib2",
    "player-death-logging.log": "blib2_admin",
    "JamiesCollapse_discord.log": "jamies_collapse",
    "JamiesFortune_JackpotLog.txt": "jamies_fortune",
}

MODES = ("auto", "lua", "mod_storage")
AUTO_RECHECK_SECONDS = 60.0

_lua_dir: str | None = None
_ms_dir: str | None = None
_mode: str = "auto"
_ids: dict = dict(DEFAULT_IDS)
_auto_seen: tuple[float, bool] | None = None   # (monotonic time, mod_storage exists)
_made_dirs: set = set()


def _join(*parts: str) -> str:
    return str(PurePosixPath(*[p for p in parts if p]))


def parse_ids(text: str | None) -> dict:
    """'blib2=blib2-wip, jeeves=X' -> {"blib2": "blib2-wip", "jeeves": "X"} (unknown keys dropped)."""
    out = {}
    for part in (text or "").split(","):
        key, sep, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key in DEFAULT_IDS and value:
            out[key] = value
    return out


def init(config) -> None:
    global _lua_dir, _ms_dir, _mode, _ids, _auto_seen
    lua = getattr(config, "SFTP_LUA_DIR", None) or "Lua"
    _lua_dir = str(PurePosixPath(lua))
    root = getattr(config, "SFTP_ZOMBOID_ROOT", None) or ""
    ms = getattr(config, "SFTP_MOD_STORAGE_DIR", None) or (_join(root, "mod_storage") if root else
                                                          _join(str(PurePosixPath(_lua_dir).parent), "mod_storage"))
    _ms_dir = str(PurePosixPath(ms))
    mode = str(getattr(config, "GAME_STORAGE", "auto") or "auto").strip().lower()
    if mode not in MODES:
        print(f"[GameFiles] WARNING: GAME_STORAGE={mode!r} unknown, using auto")
        mode = "auto"
    _mode = mode
    _ids = dict(DEFAULT_IDS)
    _ids.update(parse_ids(getattr(config, "MOD_STORAGE_IDS", "")))
    _auto_seen = None
    _made_dirs.clear()
    print(f"[GameFiles] storage {_mode}: Lua {_lua_dir}, mod storage {_ms_dir}")


def mode() -> str:
    return _mode


def owner_id(name: str) -> str | None:
    key = OWNERS.get(name)
    return _ids.get(key) if key else None


def legacy_path(name: str) -> str:
    return _join(_lua_dir or "Lua", name)


def storage_path(name: str) -> str | None:
    """The file in its owner's mod_storage folder (None for a file with no known owner)."""
    owner = owner_id(name)
    if not owner or not _ms_dir:
        return None
    return _join(_ms_dir, owner.lower(), name)


async def modern() -> bool:
    """True when the server keeps mod files in mod_storage (42.23+)."""
    global _auto_seen
    if _mode != "auto":
        return _mode == "mod_storage"
    now = time.monotonic()
    if _auto_seen is not None and now - _auto_seen[0] < AUTO_RECHECK_SECONDS:
        return _auto_seen[1]
    answer = False
    try:
        answer = _ms_dir is not None and await sftp_client.get().stat(_ms_dir) is not None
    except Exception as exc:
        print(f"[GameFiles] mod storage check failed: {exc}")
        if _auto_seen is not None:
            answer = _auto_seen[1]
    if _auto_seen is None or _auto_seen[1] != answer:
        print(f"[GameFiles] mod storage {'found' if answer else 'not found'} ({_ms_dir})")
    _auto_seen = (now, answer)
    return answer


async def resolve_read(name: str) -> tuple[str, tuple[int, int] | None]:
    """(path to read, its stat or None). On 42.23: the owner's file, else the old Lua/ one."""
    sftp = sftp_client.get()
    if await modern():
        ms = storage_path(name)
        if ms:
            st = await sftp.stat(ms)
            if st is not None:
                return ms, st
    path = legacy_path(name)
    return path, await sftp.stat(path)


async def read_path(name: str) -> str:
    """The path a mod would read `name` from (no stat when not on 42.23)."""
    if not await modern():
        return legacy_path(name)
    return (await resolve_read(name))[0]


async def read_path_or(name: str, legacy: str) -> str:
    """`legacy` (a caller's own Lua/ path), unless 42.23 and the owner's copy exists."""
    if await modern():
        ms = storage_path(name)
        if ms and await sftp_client.get().stat(ms) is not None:
            return ms
    return legacy


async def write_path(name: str) -> str:
    """Where the bot writes `name` so its owner mod reads it; makes the owner's folder on 42.23."""
    if await modern():
        ms = storage_path(name)
        if ms:
            await _ensure_parent(ms)
            return ms
    return legacy_path(name)


async def _ensure_parent(path: str) -> None:
    parent = str(PurePosixPath(path).parent)
    if parent in _made_dirs:
        return
    try:
        await sftp_client.get().makedirs(parent)
        _made_dirs.add(parent)
    except Exception as exc:
        print(f"[GameFiles] could not make {parent}: {exc}")


def describe() -> dict:
    """For /status-style diagnostics and tests."""
    return {"mode": _mode, "lua": _lua_dir, "mod_storage": _ms_dir,
            "auto": None if _auto_seen is None else _auto_seen[1], "ids": dict(_ids)}
