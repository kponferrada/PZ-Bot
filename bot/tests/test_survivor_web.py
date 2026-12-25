"""The studio inside Discord: who gets in, what a page may ask, and what goes out to a channel."""

import asyncio
import json
import os
import sys
import time
import types

import discord
import pytest
from aiohttp.test_utils import TestClient, TestServer

BOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [BOT, os.path.dirname(os.path.abspath(__file__))]

import survivor_draw  # noqa: E402
import survivor_files  # noqa: E402
import survivor_web as W  # noqa: E402
from command_panel import PrivateInteraction  # noqa: E402

GUILD, CHANNEL = 10, 77
GAME = {"female": True, "worn": [], "held": []}
LOOK = {"female": False, "worn": [{"type": "Base.Shirt_A"}], "held": []}


class Drawer:
    art = ["x"]

    def __init__(self):
        self.asked, self.slow, self.fail = [], 0, None

    def possible(self):
        return True

    async def ask(self, do, priority=0, **what):
        self.asked.append((do, priority, what))
        await asyncio.sleep(self.slow)
        if self.fail:
            raise self.fail
        kind = {"picture": "image/webp", "tried": "image/jpeg"}.get(do, "application/json")
        return {"kind": kind}, json.dumps(what.get("look") if do == "clean" else {"do": do}).encode()


class Studio:
    """The cog with a made-up Discord around it."""

    def __init__(self, tmp_path, off=(), **config):
        self.sent, self.may = [], dict(view_channel=True, attach_files=True, send_messages=True, send_messages_in_threads=True)
        self.members = {1: types.SimpleNamespace(display_name="Tess", mention="<@1>", guild=None)}
        self.instance = {"users": ["1"], "location": {"guild_id": str(GUILD), "channel_id": str(CHANNEL)}}
        guild = types.SimpleNamespace(get_member=self.members.get, fetch_member=self.fetch)
        self.members[1].guild = guild
        channel = types.SimpleNamespace(name="general", guild=guild, send=self.send, permissions_for=lambda _m: types.SimpleNamespace(**self.may))
        self.files, self.drawer = survivor_files.Store(tmp_path / "s.db"), Drawer()

        async def who_of(user):
            return 5 if user == 1 else None

        async def make(build):
            design = self.files.get(W.DESIGN + "k")
            return build(types.SimpleNamespace(design=lambda _w: design, character=lambda _w: GAME))
        cards = types.SimpleNamespace(files=self.files, drawer=self.drawer, who_of=who_of, make=make, store=types.SimpleNamespace(person=lambda _w: {"key": "k"}))
        config = {"GUILD_ID": GUILD, "STUDIO_PORT": 1, "STUDIO_PUBLIC_URL": "https://studio.example/", **config}
        self.cog = W.SurvivorWeb(types.SimpleNamespace(
            config=types.SimpleNamespace(**config), application_id=42, get_cog=lambda _n: cards, get_guild=lambda i: guild if i == GUILD else None,
            get_channel=lambda i: channel if i == CHANNEL else None, features=types.SimpleNamespace(is_enabled=lambda k: k not in off)))
        self.cog._runner = object()                          # as if it was serving

        async def identify(code):
            if code != "good":
                raise W.Refused("no", 403)
            return 1

        async def instance(_i):
            if self.instance is None:
                raise discord.NotFound(types.SimpleNamespace(status=404, reason="x"), "x")
            return self.instance
        self.cog._identify, self.cog._instance = identify, instance

    async def fetch(self, _i):
        raise discord.NotFound(types.SimpleNamespace(status=404, reason="x"), "x")

    async def send(self, content=None, **kw):
        self.sent.append((content, kw))


def with_page(studio, talk):
    """Run talk(ask, client); ask(path, body, token) -> (status, answer)."""
    async def go():
        async with TestClient(TestServer(studio.cog.app())) as c:
            async def ask(path, body=None, token="", **kw):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                r = await (c.get(path, headers=headers) if body is None else c.post(path, json=body, headers=headers, **kw))
                return r.status, await r.json() if r.content_type == "application/json" else await r.read()
            await talk(ask, c)
    asyncio.run(go())
    studio.files.close()


def ticket(studio, user=1):
    return studio.cog.link(user, CHANNEL).split("#t=")[1]


def test_a_link_works_once_and_not_for_long(tmp_path):
    s = Studio(tmp_path)

    async def talk(ask, _c):
        assert s.cog.link(1, CHANNEL).startswith("https://studio.example/#t=")
        t = ticket(s)
        code, got = await ask("/api/enter", {"ticket": t})
        assert code == 200 and got["name"] == "Tess" and got["designs"] == [] and got["linked"] and got["look"] == GAME and got["custom"] is False
        assert (await ask("/api/enter", {"ticket": t}))[0] == 403
        old, new = ticket(s), ticket(s)                       # a newer link ends the one before
        assert (await ask("/api/enter", {"ticket": old}))[0] == 403 and (await ask("/api/enter", {"ticket": new}))[0] == 200
        t = ticket(s)
        s.cog._tickets[t] = (1, CHANNEL, time.monotonic() - 1)
        assert (await ask("/api/enter", {"ticket": t}))[0] == 403
        assert (await ask("/api/enter", {"ticket": ticket(s, user=9)}))[0] == 403           # left the server
        assert (await ask("/api/enter", {}))[0] == 403 and (await ask("/api/enter", [1]))[0] == 400
        assert (await ask("/api/enter", {"code": "good", "instance": "i-123-gc"}))[0] == 403     # no Activity is set up
    with_page(s, talk)


def test_the_activity_asks_discord_and_believes_nothing_else(tmp_path):
    s = Studio(tmp_path, STUDIO_ACTIVITY=True, DISCORD_CLIENT_SECRET="made up")

    async def talk(ask, _c):
        good = {"code": "good", "instance": "i-123-gc-1-2"}
        assert (await ask("/api/enter", good))[0] == 200
        assert next(iter(s.cog._sessions.values())).channel_id == CHANNEL
        assert (await ask("/api/enter", {**good, "code": "bad"}))[0] == 403
        assert (await ask("/api/enter", {**good, "instance": "../../users/@me"}))[0] == 403
        for other in ({"users": ["2"], "location": s.instance["location"]}, {"users": ["1"], "location": {"guild_id": "11", "channel_id": "77"}}, {}, None):
            s.instance = other
            assert (await ask("/api/enter", good))[0] == 403
    with_page(s, talk)


def test_nothing_without_a_session(tmp_path):
    s = Studio(tmp_path)

    async def talk(ask, c):
        assert (await ask("/api/start"))[1] == {"mode": "discord", "client_id": "42"}
        assert (await ask("/api/catalog"))[0] == 401 and (await ask("/api/render", {"look": LOOK}, "wrong"))[0] == 401
        token = (await ask("/api/enter", {"ticket": ticket(s)}))[1]["token"]
        assert (await ask("/api/catalog", token=token))[1] == {"do": "catalog"} and (await ask("/api/catalog", token=token))[0] == 200
        assert [a[0] for a in s.drawer.asked] == ["clean", "catalog"]                                 # drawn up once
        assert (await ask("/api/nope", {}, token))[0] == 404 and (await ask("/config.env"))[0] == 404
        assert (await ask("/api/save", {"name": "x" * W.MAX_BODY}, token))[0] == 413
        r = await c.post("/api/render", data="{}", headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"})
        assert r.status == 415
        r = await c.get("/")
        assert r.status == 200 and "discordsays.com" in r.headers["Content-Security-Policy"] and "unsafe" not in r.headers["Content-Security-Policy"]
        for path in W.FILES:
            assert (await ask(path))[0] == 200
        s.cog._sessions[token].until = 0
        assert (await ask("/api/catalog", token=token))[0] == 401
    with_page(s, talk)


def test_drawing(tmp_path):
    s = Studio(tmp_path)

    async def talk(ask, _c):
        token = (await ask("/api/enter", {"ticket": ticket(s)}))[1]["token"]
        assert (await ask("/api/render", {"look": LOOK, "size": "large", "yaw": 30, "pose": "x" * 90, "extra": 1}, token))[0] == 200
        do, priority, what = s.drawer.asked[-1]
        assert (do, priority, what) == ("picture", survivor_draw.STUDIO, {"look": LOOK, "size": "preview", "yaw": 30})   # the large one is not for the page
        assert (await ask("/api/card", {"look": LOOK, "card": "id"}, token))[0] == 200
        assert (await ask("/api/card", {"look": LOOK, "card": "treasury"}, token))[0] == 400
        s.drawer.slow = .2
        codes = await asyncio.gather(*(ask("/api/render", {"look": LOOK}, token) for _ in range(3)))
        assert sorted(c for c, _ in codes) == [200, 503, 503]                               # one at a time for each
        s.drawer.slow, s.drawer.fail = 0, survivor_draw.NotDrawn("too many pictures are waiting")
        assert (await ask("/api/render", {"look": LOOK}, token))[0] == 503
        s.drawer.fail = survivor_draw.NotDrawn("C:/secret/path broke")
        code, got = await ask("/api/render", {"look": LOOK}, token)
        assert code == 500 and "secret" not in got["error"]
    with_page(s, talk)


def test_designs_are_the_players_own(tmp_path):
    s = Studio(tmp_path)
    s.members[2] = types.SimpleNamespace(display_name="Bob", mention="<@2>", guild=s.members[1].guild)

    async def talk(ask, _c):
        tess, bob = [(await ask("/api/enter", {"ticket": ticket(s, u)}))[1]["token"] for u in (1, 2)]
        assert (await ask("/api/save", {"look": LOOK, "yaw": 5, "name": "Mine"}, tess))[1]["designs"] == ["Mine"]
        assert (await ask("/api/open", {"name": "Mine"}, tess))[1] == {"look": LOOK, "stage": {"yaw": 5}}
        assert (await ask("/api/open", {"name": "Mine"}, bob))[0] == 400 and (await ask("/api/save", {"look": LOOK, "name": "../x"}, tess))[0] == 400
        s.files.set("designs 1", {str(i): {} for i in range(W.MOST_DESIGNS)})
        assert (await ask("/api/save", {"look": LOOK, "name": "One more"}, tess))[0] == 400 and (await ask("/api/save", {"look": LOOK, "name": "3"}, tess))[0] == 200
        assert "3" not in (await ask("/api/delete", {"name": "3"}, tess))[1]["designs"]
    with_page(s, talk)


def test_a_design_on_the_own_cards(tmp_path):
    s = Studio(tmp_path)
    s.members[2] = types.SimpleNamespace(display_name="Bob", mention="<@2>", guild=s.members[1].guild)

    async def talk(ask, _c):
        tess, bob = [(await ask("/api/enter", {"ticket": ticket(s, u)}))[1] for u in (1, 2)]
        assert bob["linked"] is False and "look" not in bob
        for do in ("wear", "reset"):                         # not linked: there are no cards to put it on
            code, got = await ask(f"/api/{do}", {"look": LOOK}, bob["token"])
            assert code == 400 and "/linkme" in got["error"]
        assert (await ask("/api/wear", {"look": LOOK, "pose": "Salute", "at": .4, "yaw": 90, "player": "bob"}, tess["token"]))[0] == 200
        assert s.files.get(W.DESIGN + "k") == {"look": LOOK, "stage": {"pose": "Salute", "at": .4}}
        got = (await ask("/api/enter", {"ticket": ticket(s)}))[1]                 # the studio opens with it
        assert got["look"] == LOOK and got["custom"] and got["stage"]["pose"] == "Salute"
        got = (await ask("/api/reset", {}, tess["token"]))[1]
        assert got["look"] == GAME and got["custom"] is False and s.files.get(W.DESIGN + "k") is None
    with_page(s, talk)


def test_posting_only_where_the_player_may(tmp_path):
    s = Studio(tmp_path)

    async def talk(ask, _c):
        token = (await ask("/api/enter", {"ticket": ticket(s)}))[1]["token"]
        for right in ("view_channel", "attach_files", "send_messages"):
            s.may[right] = False
            assert (await ask("/api/share", {"look": LOOK}, token))[0] == 400 and not s.sent
            s.may[right] = True
        code, got = await ask("/api/share", {"look": LOOK, "name": "@everyone"}, token)
        assert code == 200 and got == {"said": "Posted in #general."} and s.drawer.asked[-1][2]["size"] == "share"
        text, kw = s.sent[0]
        assert "everyone" not in text and kw["allowed_mentions"].everyone is False and kw["allowed_mentions"].users is False
        assert (await ask("/api/share", {"look": LOOK}, token))[0] == 400 and len(s.sent) == 1        # a minute between two
        token = (await ask("/api/enter", {"ticket": ticket(s)}))[1]["token"]                          # also with a new session
        assert (await ask("/api/share", {"look": LOOK}, token))[0] == 400 and len(s.sent) == 1
    with_page(s, talk)


def test_two_posts_at_the_same_moment_are_one(tmp_path):
    s = Studio(tmp_path)

    async def talk(ask, _c):
        tokens = [(await ask("/api/enter", {"ticket": ticket(s)}))[1]["token"] for _ in range(2)]
        s.drawer.slow = .1
        await asyncio.gather(*(ask("/api/share", {"look": LOOK}, t) for t in tokens))
        assert len(s.sent) == 1
    with_page(s, talk)


class Response:
    def __init__(self, fail=False):
        self.said, self.launched, self.fail = [], 0, fail

    def is_done(self):
        return bool(self.launched)

    async def launch_activity(self):
        if self.fail:
            raise discord.HTTPException(types.SimpleNamespace(status=400, reason="x"), "x")
        self.launched += 1

    async def send_message(self, content=None, **kw):
        self.said.append((content, kw))


def command(studio, fail=False, panel=False):
    i = types.SimpleNamespace(user=types.SimpleNamespace(id=1), channel_id=CHANNEL, response=Response(fail), followup=None)
    if panel:                                                # the button on the player panel
        i = PrivateInteraction(i)

    async def go():
        await studio.cog.cmd_studio.callback(studio.cog, i)
    asyncio.run(go())
    return i._interaction.response if panel else i.response


def test_the_command(tmp_path):
    r = command(Studio(tmp_path))
    assert r.said[0][1]["ephemeral"] and r.said[0][1]["view"].children[0].url.startswith("https://studio.example/#t=")
    activity = dict(STUDIO_ACTIVITY=True, DISCORD_CLIENT_SECRET="made up")
    r = command(Studio(tmp_path, **activity))
    assert r.launched == 1 and not r.said
    assert command(Studio(tmp_path, **activity), panel=True).launched == 1
    assert "view" in command(Studio(tmp_path, **activity), fail=True).said[0][1]              # the link instead
    for shut in (Studio(tmp_path, off=("survivor_studio",)), Studio(tmp_path, STUDIO_PUBLIC_URL=""), Studio(tmp_path, STUDIO_PUBLIC_URL="", STUDIO_ACTIVITY=True)):
        r = command(shut)
        assert r.said[0][1]["ephemeral"] and "view" not in r.said[0][1]


def test_it_really_serves_and_stops(tmp_path):
    s = Studio(tmp_path)

    async def go():
        import socket
        import aiohttp
        with socket.socket() as k:
            k.bind(("127.0.0.1", 0))
            s.cog.port = k.getsockname()[1]
        s.cog._runner = None
        await s.cog.cog_load()
        async with aiohttp.ClientSession() as c, c.get(f"http://127.0.0.1:{s.cog.port}/") as r:
            assert r.status == 200
        await s.cog.cog_unload()
    asyncio.run(go())
