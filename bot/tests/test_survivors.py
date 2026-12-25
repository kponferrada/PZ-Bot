"""The cards in Discord: the drawing process, the copy of BLib2's files, commands, buttons, memorials and milestones."""

import asyncio
import io
import json
import os
import sys
import types

import discord
import pytest
from PIL import Image

pytest.importorskip("numpy")
BOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [BOT, os.path.dirname(os.path.abspath(__file__))]

import death_log  # noqa: E402
import lb_boards  # noqa: E402
import survivor_draw  # noqa: E402
import survivor_files as F  # noqa: E402
import survivor_records as R  # noqa: E402
import survivors  # noqa: E402
from command_panel import PrivateInteraction  # noqa: E402
from lb_help import NOW  # noqa: E402
from survivor_help import PEOPLE, economy, raw, sheet, stores  # noqa: E402
from test_stats import Interaction, Links, _ids  # noqa: E402


def run(coro):
    return asyncio.run(coro)


# ---- the drawing process ------------------------------------------------------------------

def test_a_card_is_drawn_without_any_art(tmp_path):
    async def go():
        d = survivor_draw.Drawer([str(tmp_path / "not there")], tmp_path / "cache")
        face = io.BytesIO()
        Image.new("RGB", (64, 64), "navy").save(face, "PNG")
        import base64
        ask = {"card": "milestone", "record": {"name": "Zoë", "did": "is alive for 100 days"}}
        out = await d.ask("card", cast={"face": {"name": "Zoë", "look": {"worn": []}, "face": None}}, **ask)
        pid = d._process.pid
        two = await d.ask("card", cast={"face": {"name": "Zoë", "face": base64.b64encode(face.getvalue()).decode()}}, **ask)
        assert d._process.pid == pid and out[1] != two[1]
        with pytest.raises(survivor_draw.Refused):          # the studio needs the art, and says so
            await d.ask("catalog")
        with pytest.raises(survivor_draw.NotDrawn):
            await d.ask("card", card="no such", record={})
        assert (await d.ask("card", cast={}, **ask))[0]["ok"]  # and it still answers
        d.close()
        return out
    head, data = run(go())
    assert head["kind"] == "image/jpeg" and Image.open(io.BytesIO(data)).size == (1500, 400)


def test_turns_a_stuck_picture_and_the_quiet_stop(tmp_path, monkeypatch):
    fake = tmp_path / "fake.py"
    fake.write_text("import json,sys,time\n"
                    "for line in sys.stdin.buffer:\n"
                    "    a=json.loads(line)\n"
                    "    if a['do']=='hang': time.sleep(60)\n"
                    "    if a['do']=='die': sys.exit(3)\n"
                    "    if a['do']=='env': import os; d=json.dumps(sorted(os.environ)).encode()\n"
                    "    else: time.sleep(.05); d=a['do'].encode()\n"
                    "    sys.stdout.buffer.write(json.dumps({'ok':True,'id':a['id'],'size':len(d)}).encode()+b'\\n'+d); sys.stdout.buffer.flush()\n")
    monkeypatch.setattr(survivor_draw, "SCRIPT", fake)
    monkeypatch.setenv("DISCORD_TOKEN", "not a real one")
    monkeypatch.setenv("SFTP_PASSWORD", "nor this")

    async def go():
        d, order = survivor_draw.Drawer([], tmp_path, idle=.2), []

        async def one(name, priority):
            order.append((await d.ask(name, priority))[1].decode())
        await asyncio.gather(one("first", 1), one("studio", survivor_draw.STUDIO), one("studio2", survivor_draw.STUDIO), one("card", survivor_draw.CARDS))
        assert order == ["first", "card", "studio", "studio2"]
        names = json.loads((await d.ask("env"))[1])
        assert not {"DISCORD_TOKEN", "SFTP_PASSWORD"} & set(names)             # the bot's keys stay with the bot
        for bad in ("hang", "die"):
            with pytest.raises(survivor_draw.NotDrawn):
                await d.ask(bad, longest=.6 if bad == "hang" else 20)
            assert (await d.ask("again"))[1] == b"again"
        gone = asyncio.create_task(d.ask("hang"))                              # who asked went away
        await asyncio.sleep(.1)
        gone.cancel()
        assert (await d.ask("after"))[1] == b"after" and not d._busy
        await asyncio.sleep(.5)
        assert d._process is None                                              # nobody asked: its memory is free
        d.close()
    run(go())


def test_too_many_waiting(tmp_path):
    async def go():
        d = survivor_draw.Drawer([], tmp_path)
        d._busy, d._waiting = True, [None] * survivor_draw.MOST_WAITING
        with pytest.raises(survivor_draw.NotDrawn):
            await d.ask("card")
    run(go())


def test_folders():
    assert survivor_draw.folders(" /a/b ; ;C:/x;") == ["/a/b", "C:/x"] and survivor_draw.folders("") == []


# ---- the cog -----------------------------------------------------------------------------------

class Drawer:
    art = ["x"]

    def __init__(self, fail=None, late=()):
        self.asked, self.fail, self.late = [], fail, list(late)

    def possible(self):
        return True

    async def ask(self, do, priority=0, **what):
        if self.fail:
            raise self.fail
        self.asked.append(what)
        return {"ok": True, "kind": "image/jpeg", "late": self.late}, b"jpeg"

    def close(self):
        pass


class Channel:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        self.sent.append(kw)


class Sftp:
    def __init__(self, files):
        self.files, self.read = files, []

    async def read_bytes(self, path):
        self.read.append(path)
        return self.files[path]


def cog_of(world, monkeypatch, off=(), drawer=None, channel=None):
    monkeypatch.setattr(lb_boards.periods, "now_local", (lambda real: lambda now=None: real(NOW if now is None else now))(lb_boards.periods.now_local))
    monkeypatch.setattr(survivors.season, "load_state", lambda: {"season": "Season 5"})

    class Faces:
        async def faces(self, logins):
            return {n: b"png" for n in logins}
    cogs = {"RankSync": Links(), "StatsCog": Faces()}
    bot = types.SimpleNamespace(
        config=types.SimpleNamespace(SURVIVOR_ART_DIRS=""), get_cog=cogs.get, get_channel=lambda _i: channel,
        get_notification_channel=lambda: channel, features=types.SimpleNamespace(is_enabled=lambda k: k not in off))
    return survivors.Survivors(bot, world[0], world[1], drawer or Drawer())


@pytest.fixture
def world(tmp_path):
    store, files, keys = stores(tmp_path)
    files.put("sheet", keys["tess"], NOW - 600, sheet(keys["tess"]))
    files.set("economy", F.read_economy(raw(economy({keys["bob"]: 500000, keys["tess"]: 12050}))))
    yield store, files, keys
    files.close()


def click(cog, custom_id, user=1):
    i = Interaction(custom_id, user=user)
    run(cog.on_interaction(i))
    return i


def test_commands(world, monkeypatch):
    cog = cog_of(world, monkeypatch)

    def ask(cmd, user=1, private=False, **kw):
        i = Interaction(user=user)
        cog._drawn.clear()
        run(cmd.callback(cog, PrivateInteraction(i) if private else i, **kw))
        return i
    i = ask(cog.cmd_whoami)
    assert i.names == ["defer", "followup"] and not i.log[1][1]["ephemeral"] and i.log[1][1]["file"].filename == "id.jpg"
    assert "/linkme" in ask(cog.cmd_whoami, user=3).log[0][1]["content"]
    i = ask(cog.cmd_whoami, player="No**body**")
    assert i.log[0][1]["ephemeral"] and "No\\*\\*body" in i.log[0][1]["content"]
    assert cog.drawer.asked[-1]["cast"]["figure"]["look"]["skin"] == "FemaleBody01"
    assert ask(cog.cmd_scoreboard).names == ["defer", "followup"]
    i = ask(cog.cmd_economy)
    assert "me" not in cog.drawer.asked[-1]["record"] and "sv:mine" in _ids(i.log[1][1]["view"])
    i = ask(cog.cmd_economy, private=True)
    assert i.log[1][1]["ephemeral"] and cog.drawer.asked[-1]["record"]["me"]["place"] == 2
    world[1].set("economy", None)
    assert "no numbers yet" in ask(cog.cmd_economy).log[-1][1]["content"]


def test_buttons(world, monkeypatch):
    cog = cog_of(world, monkeypatch)
    i = click(cog, "sv:mine")
    assert i.log[0][1]["ephemeral"] and i.log[1][1]["ephemeral"] and "me" in cog.drawer.asked[-1]["record"]
    cog._drawn.clear()
    i = click(cog, "sv:show:treasury|0")                     # shown to all: without the own line
    assert not i.log[1][1]["ephemeral"] and "me" not in cog.drawer.asked[-1]["record"]
    assert "One moment" in click(cog, "sv:show:board|0").log[0][1]["content"]
    assert click(cog, "sv:share").log[0][1]["ephemeral"] and world[1].get(R.OPEN_SHEETS) == [world[2]["tess"]]
    click(cog, "sv:share")
    assert world[1].get(R.OPEN_SHEETS) == []
    for bad in ("sv:", "sv:show:x|1", "sv:show:id|x", "sv:show:id", "sv:nope"):
        assert click(cog, bad, user=2).names == ["say"]
    assert click(cog, "other:mine").names == []


def test_a_new_card_every_half_minute_but_a_drawn_one_at_once(world, monkeypatch):
    cog = cog_of(world, monkeypatch)
    card = R.board(R.Book(world[0], world[1], "", NOW))
    run(cog.draw(card, 1))
    run(cog.draw(card, 1))
    assert len(cog.drawer.asked) == 1
    with pytest.raises(survivors.Say):
        run(cog.draw(R.treasury(R.Book(world[0], world[1], "", NOW)), 1))
    slow = cog_of(world, monkeypatch, drawer=Drawer(late=["wallet"]))
    run(slow.draw(card))
    run(slow.draw(card))
    assert len(slow.drawer.asked) == 2                       # not everyone was on it yet


def test_off_or_not_drawn(world, monkeypatch):
    off = cog_of(world, monkeypatch, off=("survivor_cards", "economy_card", "memorial_cards"))
    for cmd in (off.cmd_whoami, off.cmd_scoreboard, off.cmd_economy):
        i = Interaction()
        run(cmd.callback(off, i))
        assert i.names == ["say"] and i.log[0][1]["ephemeral"]
    assert run(off.record_picture(1, 1)) is None and run(off.memorial_picture({"survivor": "tess"})) is None
    broken = cog_of(world, monkeypatch, drawer=Drawer(fail=survivor_draw.NotDrawn("x")))
    i = Interaction()
    run(broken.cmd_scoreboard.callback(broken, i))
    assert "could not be drawn" in i.log[1][1]["content"] and i.log[1][1]["ephemeral"]
    assert run(broken.record_picture(world[0].find_player("tess"), 1)) is None


def test_the_death_log_tells_the_sex_for_other_cards(world, monkeypatch):
    cog = cog_of(world, monkeypatch, off=("memorial_cards",))
    assert run(cog.memorial_picture({**DEATH, "survivor": "bob", "female": True})) is None         # kept also while it is off
    assert R.Book(world[0], world[1], "", NOW).person(world[0].find_player("bob")).look["female"] is True


def test_the_way_to_the_studio(world, monkeypatch):
    cog, opened = cog_of(world, monkeypatch), []

    class Web:
        shut = ""

        def closed(self):
            return self.shut

        async def open_studio(self, interaction):
            opened.append(interaction.user.id)
    assert [i for _l, i in cog.own_buttons()] == ["sv:share"] and click(cog, "sv:studio").names == ["say"]
    web, get = Web(), cog.bot.get_cog
    cog.bot.get_cog = lambda n: web if n == "SurvivorWeb" else get(n)
    assert [i for _l, i in cog.own_buttons()] == ["sv:studio", "sv:share"]
    click(cog, "sv:studio", user=4)
    assert opened == [4]
    web.shut = "closed"
    assert [i for _l, i in cog.own_buttons()] == ["sv:share"]


def test_a_design_makes_a_new_picture_and_a_late_avatar_does_not(world, monkeypatch):
    store, files, keys = world
    cog = cog_of(world, monkeypatch)

    def draw():
        run(cog.draw(R.barangay_id(R.Book(store, files, "", NOW), store.find_player("tess"))))
        return len(cog.drawer.asked)
    assert draw() == 1

    async def no_faces(_logins):
        return {}
    cog._stats().faces = no_faces
    assert draw() == 1
    files.set(R.DESIGN + keys["tess"], {"look": {"worn": []}, "stage": {"pose": "Salute", "at": 0}})
    assert draw() == 2 and cog.drawer.asked[-1]["cast"]["figure"]["pose"] == "Salute"


def test_own_record(world, monkeypatch):
    cog, tess = cog_of(world, monkeypatch), world[0].find_player("tess")
    assert run(cog.record_picture(tess, 1))[0] == b"jpeg" and cog.drawer.asked[-1]["record"]["wallet"] == 120
    run(cog.record_picture(tess, 4))
    assert cog.drawer.asked[-1]["record"]["wallet"] is None


def test_the_copy_of_the_files(world, monkeypatch):
    store, files, keys = world
    cog, top = cog_of(world, monkeypatch), "ms/characters"
    index = {"format": 1, "kind": "characters", "characters": {keys["bob"]: {"file": "c2.json", "at": 7}},
             "deaths": [{"player": keys["bob"], "at": 8, "file": "d1.json"}]}
    sftp = Sftp({"ms/economy.json": raw(economy({keys["bob"]: 100})), f"{top}/index.json": raw(index),
                 f"{top}/c2.json": b"{half", f"{top}/d1.json": raw(sheet(keys["bob"]))})

    async def resolve(name):
        path = f"{top}/index.json" if name == F.INDEX else "ms/economy.json"
        return path, (len(sftp.files[path]), 1) if path in sftp.files else None
    monkeypatch.setattr(survivors.game_files, "resolve_read", resolve)
    monkeypatch.setattr(survivors.sftp_client, "get", lambda: sftp)
    run(cog.copy_files())
    assert files.get("economy")["wallets"] == {keys["bob"]: 1} and files.sheet(keys["tess"]) is None    # not in the index any more
    assert files.sheet(keys["bob"]) is None and files.death(keys["bob"], 8)
    sftp.files[f"{top}/c2.json"] = raw(sheet(keys["bob"], at=7))
    sftp.read.clear()
    run(cog.copy_files())                                                      # half-written: taken in the next round
    assert files.sheet(keys["bob"])["at"] == 7 and sftp.read == [f"{top}/index.json", f"{top}/c2.json"]
    sftp.read.clear()
    run(cog.copy_files())
    assert sftp.read == []
    sftp.files.clear()                                                         # BLib2 does not write them (yet)
    run(cog.copy_files())
    assert files.get("economy")


def test_milestones(world, monkeypatch):
    store, files, keys = world
    channel = Channel()
    cog = cog_of(world, monkeypatch, channel=channel)
    assert run(cog.post_news()) == 0 and not channel.sent                      # the first look
    people = json.loads(json.dumps(PEOPLE))
    people["people"]["tess"]["goals"]["k2"] = [5000, NOW]
    people["at"] += 60
    store.set(lb_boards.PEOPLE, people)
    assert run(cog.post_news()) == 1 and cog.drawer.asked[-1]["record"]["title"] == "Horde Breaker"
    assert run(cog.post_news()) == 0
    again = cog_of(world, monkeypatch, channel=channel)                        # after a restart
    assert run(again.post_news()) == 0 and len(channel.sent) == 1
    off = cog_of(world, monkeypatch, channel=channel, off=("milestone_cards",))
    people["people"]["bob"]["goals"]["k1"] = [1000, NOW]
    store.set(lb_boards.PEOPLE, {**people, "at": people["at"] + 60})
    assert run(off.post_news()) == 0
    assert run(cog_of(world, monkeypatch, channel=channel).post_news()) == 0   # turned on later: no old news


LOCATION = "X: 10612.4, Y: 9845.9, Z: 0"
DEATH = {"survivor": "tess", "character_name": "Tess Lim", "survival_time": "2 days", "cause": "Zombie", "zombie_kills": "5",
         "location": LOCATION, "game_date_time": "1993-07-09 14:20"}


def test_memorial_has_a_town_and_no_coordinates(world, monkeypatch):
    cog = cog_of(world, monkeypatch)
    data, alt = run(cog.memorial_picture({**DEATH, "at": NOW}))
    assert data == b"jpeg" and "Tess Lim" in alt
    told = json.dumps(cog.drawer.asked[-1]["record"])
    assert "10612" not in told and "9845" not in told and cog.drawer.asked[-1]["record"]["place"] == "near Muldraugh"
    assert set(survivors.TOWNS) == {n for n, _box in survivors.death_card._TOWNS}


@pytest.mark.parametrize("made,sent", [((b"jpeg", "alt"), True), (None, False), (RuntimeError("x"), False)])
def test_the_certificate_goes_out_when_there_is_no_memorial(made, sent):
    async def memorial_picture(_death):
        if isinstance(made, Exception):
            raise made
        return made
    channel = Channel()
    log = types.SimpleNamespace(bot=types.SimpleNamespace(get_cog=lambda _n: types.SimpleNamespace(memorial_picture=memorial_picture)))
    cls = next(c for c in vars(death_log).values() if isinstance(c, type) and hasattr(c, "_memorial"))
    assert run(cls._memorial(log, channel, dict(DEATH))) is sent and bool(channel.sent) is sent
    if sent:
        assert isinstance(channel.sent[0]["file"], discord.File)
