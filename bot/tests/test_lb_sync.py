"""lb_sync: one round over (fake) SFTP, a server that is off, the one notice to staff, and the death number."""

import asyncio
import types

import discord
import pytest

import bt_progression
import death_store
import game_files
import lb_boards
import lb_files
import lb_store
import lb_sync
import sftp_client
from lb_help import VIEW, reindex, samples

FOLDER = "/srv/Lua/BLib2/mods/blib2/leaderboards/"


def run(coro):
    return asyncio.run(coro)


class Sftp:
    def __init__(self, files):
        self.files, self.read, self.off = files, [], False

    async def read_bytes(self, path):
        name = path.rsplit("/", 1)[1]
        self.read.append(name)
        if self.off:
            raise sftp_client.SftpError("server is off")
        if name not in self.files:
            raise sftp_client.SftpError(f"no such file: {path}") from FileNotFoundError(path)
        return self.files[name]

    async def stat(self, path):
        if self.off:
            raise sftp_client.SftpError("server is off")
        name = path.rsplit("/", 1)[1]
        return (len(self.files[name]), 1000) if name in self.files else None


class Channel:
    def __init__(self):
        self.sent = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)


@pytest.fixture
def world(tmp_path, monkeypatch):
    sftp, channel = Sftp(samples()), Channel()
    monkeypatch.setattr(sftp_client, "get", lambda: sftp)

    async def resolve_read(name):
        path = "/srv/Lua/" + name
        return path, await sftp.stat(path)

    async def no_export(_bot):
        return None

    monkeypatch.setattr(game_files, "resolve_read", resolve_read)
    monkeypatch.setattr(bt_progression, "resolve_export_path", no_export)
    bot = types.SimpleNamespace(
        config=types.SimpleNamespace(LEADERBOARD_STAFF_CHANNEL_ID=0, ADMIN_PANEL_CHANNEL_ID=7),
        get_channel=lambda i: channel if i == 7 else None)
    store = lb_store.Store(tmp_path / "lb.db")
    return types.SimpleNamespace(sftp=sftp, channel=channel, bot=bot, store=store,
                                 cog=lb_sync.LeaderboardSync(bot, store))


def test_a_round_copies_everything_once(world):
    assert run(world.cog.round()) == "up to date"
    assert len(world.sftp.read) == 15
    world.sftp.read.clear()
    assert run(world.cog.round()) == "up to date"
    assert world.sftp.read == ["index.json"], "nothing new: only the index is read"
    assert len(lb_sync.known_players(world.store)) == 12
    assert "Players:** 12" in world.cog.status_text() or "players:** 12" in world.cog.status_text()


def test_a_missing_file_does_not_hold_up_the_others(world):
    lost = world.sftp.files.pop("weeks.json")
    assert "weeks.json" in run(world.cog.round())
    assert world.store.find_player("tess") and world.store.get("written") is None
    world.sftp.files["weeks.json"] = lost
    world.sftp.read.clear()
    assert run(world.cog.round()) == "up to date"
    assert sorted(world.sftp.read) == ["index.json", "weeks.json"]


def test_the_server_is_off(world):
    run(world.cog.round())
    world.sftp.off = True
    assert "cannot read" in run(world.cog.round())
    assert lb_boards.build_board(world.store, "zombieKills", "season").rows, "the panels still answer"
    assert not world.channel.sent


def test_no_files_on_the_server(world):
    world.sftp.files.clear()
    assert "no leaderboard files" in run(world.cog.round())


def test_a_restored_backup_tells_staff_once_and_goes_on_when_told(world):
    run(world.cog.round())
    world.sftp.files = reindex(world.sftp.files, sequence=3)
    for _ in range(3):
        run(world.cog.round())
    again = lb_sync.LeaderboardSync(world.bot, world.store)      # the bot restarts
    run(again.round())
    assert len(world.channel.sent) == 1
    assert isinstance(world.channel.sent[0]["embed"], discord.Embed)
    assert "stopped" in world.cog.status_text()
    assert "up to date" in run(again.go_on())
    assert world.store.get("stopped") is None
    assert run(again.go_on()) == "The copying was not stopped."


def test_a_new_season_waits_for_staff_or_a_season_reset(world):
    run(world.cog.round())
    files = {n: d.replace(b"w-1764547200000-4821", b"w-2") for n, d in samples().items()}
    world.sftp.files = reindex(files, sequence=1, startedAt=5)
    run(world.cog.round())
    assert world.store.get("stopped") == "season" and len(world.channel.sent) == 1
    lb_sync.next_season(world.store)
    assert run(world.cog.round()) == "up to date"
    assert world.store.season()[0] == "w-2" and len(world.channel.sent) == 1


def test_another_format_is_told_once_and_starts_again_by_itself(world):
    good = world.sftp.files["index.json"]
    world.sftp.files["index.json"] = good.replace(b'"format":1', b'"format":9', 1)
    run(world.cog.round())
    run(world.cog.round())
    assert len(world.channel.sent) == 1
    world.sftp.files["index.json"] = good
    assert run(world.cog.round()) == "up to date"


def test_an_older_export_does_not_replace_a_newer_one(world, monkeypatch):
    now = {"view": VIEW}

    async def path(_bot):
        return "/srv/progression.json"

    async def read(_bot, force=False):
        return {"weeklyRanking": {}, "x": 1} | {"weeklyRanking": {"a": 1}}

    monkeypatch.setattr(bt_progression, "resolve_export_path", path)
    monkeypatch.setattr(bt_progression, "read_progression", read)
    monkeypatch.setattr(bt_progression, "leaderboard_view", lambda _data: now["view"])
    world.sftp.files["progression.json"] = b"1"
    run(world.cog.round())
    assert world.store.get(lb_boards.VIEW)["at"] == VIEW["at"]
    now["view"] = {**VIEW, "at": VIEW["at"] - 100}
    world.sftp.files["progression.json"] = b"22"
    run(world.cog.round())
    assert world.store.get(lb_boards.VIEW)["at"] == VIEW["at"]


# ---- the death number ----------------------------------------------------------

@pytest.fixture
def deaths(tmp_path, monkeypatch):
    log = {"events": []}
    monkeypatch.setattr(death_store, "_load", lambda: [dict(e) for e in log["events"]])
    monkeypatch.setattr(death_store, "_save", lambda events: log.update(events=events))
    return log


def test_the_death_number(deaths):
    # 4 deaths in the files up to t=1000; a death at 1010 is the fifth
    assert death_store.record_death("ann", "d1", at=1010)
    assert death_store.number_death("ann", 4, 1000) == 5
    # the files have caught up (5 up to 1100); the next one is the sixth, not the seventh
    assert death_store.record_death("ann", "d2", at=1200)
    assert death_store.number_death("ann", 5, 1100) == 6
    # two deaths before the next copy
    assert death_store.record_death("ann", "d3", at=1210)
    assert death_store.number_death("ann", 5, 1100) == 7
    # the same block read again: nothing
    assert not death_store.record_death("ann", "d3", at=1300)


def test_a_death_already_in_the_files_is_not_counted_twice(deaths):
    death_store.record_death("ann", "d1", at=990)
    assert death_store.number_death("ann", 4, 1000) == 4


def test_the_same_number_is_never_posted_twice(deaths):
    death_store.record_death("ann", "d1", at=1010)
    assert death_store.number_death("ann", 4, 1000) == 5
    death_store.record_death("ann", "d2", at=1050)
    assert death_store.number_death("ann", 4, 1060) == 6, "files that lost a death do not bring 5 back"


def test_without_a_copy_the_bots_own_log_counts(deaths):
    death_store.record_death("ann", "d1", at=10)
    assert death_store.number_death("ann", 0, 0) == 1
    death_store.record_death("bob", "d1", at=20)
    death_store.record_death("ann", "d2", at=30)
    assert death_store.number_death("ann", 0, 0) == 2


def test_the_deaths_in_the_files(world):
    assert lb_sync.deaths_in_files(world.store, "ann") == (0, 0)
    run(world.cog.round())
    assert lb_sync.deaths_in_files(world.store, "Ann") == (3, 1798182896)
    assert lb_sync.deaths_in_files(world.store, "nobody") == (0, 1798182896)
