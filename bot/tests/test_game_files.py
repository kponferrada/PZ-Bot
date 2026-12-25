"""PZ 42.23 mod storage (game_files.py): every game file's path on 42.22 and 42.23.

The fake SFTP below holds a server's files by path. Its 42.23 layout follows the
42.23.0-RC1 jar (zombie.Lua.ModStorage): a mod's files are in
<Zomboid>/mod_storage/<mod id lowercased>/, a read falls back to <Zomboid>/Lua/.
Run from bot/:  python -m pytest tests
"""

import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import game_files  # noqa: E402
import lb_files  # noqa: E402
import lua_bridge  # noqa: E402
import death_log  # noqa: E402
import bt_progression  # noqa: E402

ROOT = "/srv/Zomboid"
LUA = ROOT + "/Lua"
MS = ROOT + "/mod_storage"


class FakeSftp:
    def __init__(self, files=None, dirs=()):
        self.files = dict(files or {})          # path -> text
        self.dirs = set(dirs)
        self.made = []

    async def stat(self, path):
        if path in self.files:
            return (len(self.files[path].encode()), 1000)
        if path in self.dirs or any(p.startswith(path.rstrip("/") + "/") for p in self.files):
            return (0, 1000)
        return None

    async def makedirs(self, path):
        self.made.append(path)
        self.dirs.add(path)

    async def write_text(self, path, content):
        self.files[path] = content
        return True

    async def read_text(self, path):
        if path not in self.files:
            import sftp_client
            err = sftp_client.SftpError(f"read_text({path}): no such file")
            err.not_found = True
            raise err
        return self.files[path]

    async def tail(self, path, offset):
        data = self.files[path].encode()
        return data[offset:].decode(), len(data)


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_game_files():
    """Other test modules expect the plain Lua/ layout: leave game_files as found."""
    saved = (game_files._lua_dir, game_files._ms_dir, game_files._mode, dict(game_files._ids),
             game_files._auto_seen, set(game_files._made_dirs))
    yield
    (game_files._lua_dir, game_files._ms_dir, game_files._mode, game_files._ids,
     game_files._auto_seen, game_files._made_dirs) = saved


def cfg(**kw):
    c = types.SimpleNamespace(SFTP_ZOMBOID_ROOT=ROOT, SFTP_LUA_DIR=LUA, GAME_STORAGE="auto",
                              SFTP_MOD_STORAGE_DIR=MS, MOD_STORAGE_IDS="", GAME_BRIDGE="auto")
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def setup(monkeypatch, sftp, **kw):
    monkeypatch.setattr(game_files.sftp_client, "get", lambda: sftp)
    game_files.init(cfg(**kw))


def run(coro):
    return asyncio.run(coro)


def test_42_22_server_everything_stays_in_lua(monkeypatch):
    sftp = FakeSftp({LUA + "/blib2_discord_status.txt": "return {}"})
    setup(monkeypatch, sftp)
    assert run(game_files.modern()) is False
    assert run(game_files.write_path("blib2_discord_commands.txt")) == LUA + "/blib2_discord_commands.txt"
    assert run(game_files.read_path("blib2_discord_status.txt")) == LUA + "/blib2_discord_status.txt"
    assert sftp.made == [], "no folders made on 42.22"


def test_42_23_server_writes_go_to_the_owner_mods_folder(monkeypatch):
    sftp = FakeSftp(dirs={MS})
    setup(monkeypatch, sftp)
    assert run(game_files.modern()) is True
    cases = {
        "blib2_discord_commands.txt": MS + "/blib2/blib2_discord_commands.txt",
        "siege_night_commands.txt": MS + "/blib2/siege_night_commands.txt",
        "blib2_discord_ranks.txt": MS + "/blib2/blib2_discord_ranks.txt",
        "jeeves_commands.txt": MS + "/jeevesintegration/jeeves_commands.txt",
        "jeeves_chat.txt": MS + "/jeevesintegration/jeeves_chat.txt",
        "jeeves_ranks.lua": MS + "/jeevesintegration/jeeves_ranks.lua",
    }
    for name, want in cases.items():
        assert run(game_files.write_path(name)) == want, name
    assert MS + "/jeevesintegration" in sftp.made, "the owner's folder is made before the mod ever wrote"


def test_42_23_reads_fall_back_to_lua_like_the_game(monkeypatch):
    sftp = FakeSftp({LUA + "/jeeves_drops_status.txt": "old",
                     LUA + "/player-death-logging.log": "old",
                     MS + "/blib2-admin/player-death-logging.log": "new"}, dirs={MS})
    setup(monkeypatch, sftp)
    assert run(game_files.read_path("jeeves_drops_status.txt")) == LUA + "/jeeves_drops_status.txt"
    assert run(game_files.read_path("player-death-logging.log")) == MS + "/blib2-admin/player-death-logging.log"
    path, st = run(game_files.resolve_read("JamiesCollapse_discord.log"))
    assert path == LUA + "/JamiesCollapse_discord.log" and st is None
    sftp.files[MS + "/jamiescollapse/JamiesCollapse_discord.log"] = "x"
    path, st = run(game_files.resolve_read("JamiesCollapse_discord.log"))
    assert path == MS + "/jamiescollapse/JamiesCollapse_discord.log" and st is not None


def test_owner_ids_for_the_wip_server_and_unknown_files(monkeypatch):
    sftp = FakeSftp(dirs={MS})
    setup(monkeypatch, sftp, MOD_STORAGE_IDS="blib2=blib2-wip, blib2_admin=blib2-admin-wip, nonsense=x")
    assert run(game_files.write_path("blib2_discord_chat.txt")) == MS + "/blib2-wip/blib2_discord_chat.txt"
    assert run(game_files.read_path("player-death-logging.log")) == LUA + "/player-death-logging.log"
    sftp.files[MS + "/blib2-admin-wip/player-death-logging.log"] = "x"
    assert run(game_files.read_path("player-death-logging.log")) == MS + "/blib2-admin-wip/player-death-logging.log"
    assert "nonsense" not in game_files.describe()["ids"]
    assert run(game_files.write_path("someone_elses.txt")) == LUA + "/someone_elses.txt", "no owner: Lua/"
    assert game_files.parse_ids("jeeves_drops=JD2,=x,blib2=") == {"jeeves_drops": "JD2"}


def test_pinned_modes(monkeypatch):
    sftp = FakeSftp(dirs={MS})
    setup(monkeypatch, sftp, GAME_STORAGE="lua")
    assert run(game_files.write_path("blib2_discord_commands.txt")) == LUA + "/blib2_discord_commands.txt"
    setup(monkeypatch, FakeSftp(), GAME_STORAGE="mod_storage")
    assert run(game_files.write_path("blib2_discord_commands.txt")) == MS + "/blib2/blib2_discord_commands.txt", \
        "pinned: mod_storage before any mod made the folder"
    setup(monkeypatch, FakeSftp(), GAME_STORAGE="bogus")
    assert game_files.mode() == "auto"


def test_auto_detection_is_cached_then_rechecked(monkeypatch):
    sftp = FakeSftp()
    setup(monkeypatch, sftp)
    assert run(game_files.modern()) is False
    sftp.dirs.add(MS)
    assert run(game_files.modern()) is False, "cached"
    game_files._auto_seen = (game_files._auto_seen[0] - game_files.AUTO_RECHECK_SECONDS - 1, False)
    assert run(game_files.modern()) is True


def test_the_trap_command_files_land_where_the_mod_reads_and_empties_them(monkeypatch):
    """42.23: a mod reads its own folder first and empties the file there. The bot must write there,
    or every command after the first is hidden by the emptied copy."""
    sftp = FakeSftp({MS + "/blib2/blib2_discord_commands.txt": ""}, dirs={MS})   # emptied by BLib2
    monkeypatch.setattr(lua_bridge.sftp_client, "get", lambda: sftp)

    class _Bot:
        config = cfg(GAME_BRIDGE="blib2")

    lua_bridge.init(_Bot())

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(lua_bridge.asyncio, "sleep", no_sleep)
    got = run(lua_bridge.write_discord_command("broadcast", message="hi"))
    assert got is not None
    assert "broadcast" in sftp.files[MS + "/blib2/blib2_discord_commands.txt"]
    assert LUA + "/blib2_discord_commands.txt" not in sftp.files, "nothing written into Lua/"
    assert run(lua_bridge.write_command("rankpush"))
    assert "rankpush" in sftp.files[MS + "/jeevesintegration/jeeves_commands.txt"]


def test_status_reads_follow_the_owner(monkeypatch):
    sftp = FakeSftp({LUA + "/siege_night_status.txt": "return { phase = \"old\" }",
                     MS + "/blib2/siege_night_status.txt": "return { phase = \"active\" }"}, dirs={MS})
    monkeypatch.setattr(lua_bridge.sftp_client, "get", lambda: sftp)

    class _Bot:
        config = cfg(GAME_BRIDGE="blib2")

    lua_bridge.init(_Bot())
    assert run(lua_bridge.read_siege_status())["phase"] == "active"


def test_death_log_tailer_switches_to_the_new_mod_storage_file(monkeypatch):
    """On 42.23 the mod's first append starts a new file in mod_storage; the tailer moves to it
    and reads it from the start (all of it is new)."""
    block = "\nUsername: {u}\nCause of Death: Zombie - Walker\n=================================\n"
    sftp = FakeSftp({LUA + "/player-death-logging.log": "=================================" + block.format(u="old")},
                    dirs={MS})
    setup(monkeypatch, sftp)
    monkeypatch.setattr(death_log.sftp_client, "get", lambda: sftp)
    cog = death_log.DeathLogCog.__new__(death_log.DeathLogCog)
    cog.bot = types.SimpleNamespace(state=types.SimpleNamespace(death_log_active=False))
    cog._active, cog._file, cog._pos, cog._buffer, cog._saw_absent = True, None, 0, "", False
    seen = []

    async def handle(d):
        seen.append(d.get("username"))

    cog._handle_block = handle
    run(death_log.DeathLogCog._tail.coro(cog))
    assert seen == [] and cog._file == LUA + "/player-death-logging.log", "startup skips history"
    sftp.files[MS + "/blib2-admin/player-death-logging.log"] = block.format(u="ann")
    run(death_log.DeathLogCog._tail.coro(cog))
    assert cog._file == MS + "/blib2-admin/player-death-logging.log"
    assert seen == ["ann"], seen


def test_stats_readers_find_the_42_23_files(monkeypatch):
    index = "BLib2/mods/blib2/leaderboards/index.json"
    sftp = FakeSftp({MS + "/blib2/" + index: "{}",
                     MS + "/blib2/BLib2/mods/barangaytales2/progression.json": "{}"}, dirs={MS})
    setup(monkeypatch, sftp)
    bot = types.SimpleNamespace(config=cfg(BT_PROGRESSION_PATH=""))
    assert run(game_files.resolve_read(lb_files.INDEX))[0] == MS + "/blib2/" + index
    assert run(bt_progression.resolve_export_path(bot)) == MS + "/blib2/BLib2/mods/barangaytales2/progression.json"
    sftp.files = {MS + "/blib2-wip/" + index: "{}"}
    setup(monkeypatch, sftp, MOD_STORAGE_IDS="blib2=blib2-wip")
    assert run(game_files.resolve_read(lb_files.INDEX))[0] == MS + "/blib2-wip/" + index
    setup(monkeypatch, FakeSftp({LUA + "/" + index: "{}"}))
    assert run(game_files.resolve_read(lb_files.INDEX))[0] == LUA + "/" + index, "42.22"


def test_noclip_uses_noclipplayer_on_42_23(monkeypatch):
    """42.23: `noclip` only toggles the caller; another player needs `noclipplayer`."""
    import game_admin
    setup(monkeypatch, FakeSftp(dirs={MS}))
    assert run(game_admin.noclip_command()) == "noclipplayer"
    setup(monkeypatch, FakeSftp())
    assert run(game_admin.noclip_command()) == "noclip"
    setup(monkeypatch, FakeSftp(dirs={MS}), GAME_STORAGE="lua")
    assert run(game_admin.noclip_command()) == "noclip"
