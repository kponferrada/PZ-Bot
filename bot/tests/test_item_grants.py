"""Item grants and kits (grants.py, item_grants.py): a stand-in server that keeps BLib2's record and its rules, the
bot's side of "never twice", the size of commands and cards, the kits' file, and the screens.

Run from bot/:  python -m pytest tests
"""

import asyncio
import json
import os
import sys
import time
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402

import grants  # noqa: E402
import item_grants as ig  # noqa: E402
import lua_bridge  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "blib2_discord_status.txt")
ITEMS = {"Base.Axe": ("Axe", 3), "Base.Nails": ("Nails", 0.01), "Base.Brick": ("Brick", 20)}


class Server:
    """BLib2 Admin's grant verbs. `drop`: answers lost, by command number; `down`: nothing is read."""

    def __init__(self, online, dead=(), no_room=(), old=False):
        self.online, self.dead, self.no_room, self.old = list(online), set(dead), set(no_room), old
        self.records, self.paid, self.said, self.sent, self.kits = {}, [], [], [], {}
        self.down, self.lose, self.never_read, self.n = False, set(), set(), 0
        self.limited = 0

    def head(self):
        if self.old:
            return {"bridge": {}}
        return {"grants": {"v": 1, "online": len(self.online), "names": "\n".join(self.online), "dead": "\n".join(self.dead),
                           "maxUnits": 3000, "maxPlayers": 150},
                "factions": {"count": 1, "f1": {"name": "Kanto Boys", "tag": "KB", "members": 3, "online": 1, "names": self.online[0] if self.online else ""}},
                "grantkits": {"count": len(self.kits), **{f"k{i}": {"id": k, "rev": r} for i, (k, r) in enumerate(self.kits.items(), 1)}}}

    async def status(self):
        return self.head()

    async def command(self, command, by=None, by_id=None, wait=None, **a):
        self.n += 1
        self.sent.append((command, a))
        assert len(lua_bridge._build_lua_table(command, self.n, timestamp=int(time.time()), protocol=2, by=by, byId=by_id, **a)) <= 4096
        if self.down or self.n in self.never_read:
            return {"sent": True, "result": None, "status": None}
        if self.limited:
            self.limited -= 1
            return self.reply(False, "rate_limited", {})
        ok, code, extra = (False, "unknown_command", {}) if self.old else getattr(self, "do_" + command)(**a)
        if self.n in self.lose:
            return {"sent": True, "result": None, "status": None}
        return self.reply(ok, code, extra)

    def reply(self, ok, code, extra):
        for v in extra.values():
            v.setdefault("id", self.n)
        return {"sent": True, "result": {"id": self.n, "ok": ok, "code": code, "message": code}, "status": {**self.head(), **extra}}

    def section(self, gid):
        r = self.records[gid]
        return {"grant": {"id": gid, "count": len(r), **{f"r{i}": dict(v) for i, v in enumerate(r.values(), 1)}}}

    def do_grant(self, grant, items, players, kit=None, offline=None):
        for part in items.split(";"):
            if part.split("=")[0] not in ITEMS:
                return False, "unknown_item", {}
        rec = self.records.setdefault(grant, {})
        on = {n.lower(): n for n in self.online}
        for name in players.split("\n"):
            if name.lower() in rec:
                continue
            real = on.get(name.lower())
            code = "left" if not real else "dead" if real in self.dead else "no_room" if real in self.no_room else "ok"
            if not real and offline:
                code = "held"
            if code == "ok":
                self.paid.append((real, items, kit))
            rec[name.lower()] = {"name": real or name, "code": code, "got": 1 if code == "ok" else 0}
        return True, "ok", self.section(grant)

    def do_grantstatus(self, grant):
        return (True, "ok", self.section(grant)) if grant in self.records else (False, "not_found", {})

    def do_grantsay(self, grant, **say):
        self.said.append(say)
        return True, "ok", {}

    def do_itemcheck(self, items):
        rows, missing = {}, 0
        for i, part in enumerate(items.split(";"), 1):
            ask, n = part.split("=")
            full = ask if "." in ask else "Base." + ask
            ok = full in ITEMS
            missing += not ok
            rows[f"i{i}"] = {"ask": ask, "id": full, "name": ITEMS.get(full, (ask, 0))[0], "weight": ITEMS.get(full, (0, 0))[1],
                             "count": int(n), "ok": ok}
        w = 0.5 + sum(r["weight"] * r["count"] for r in rows.values())
        return True, "missing" if missing else "ok", {"itemcheck": {"count": len(rows), "missing": missing, "weight": w, **rows}}

    def do_faction(self, faction):
        return True, "ok", {"faction": {"name": faction, "online": self.online[0], "offline": "Zed\nYa"}}

    def do_finditem(self, query):
        return True, "ok", {"lookup": {"i1": {"id": "Base.Axe", "name": "Axe"}}}

    def do_kitput(self, kit, rev, **_):
        if self.kits.get(kit, 0) >= rev:
            return False, "older", {}
        self.kits[kit] = rev
        return True, "ok", {}

    def do_kitdrop(self, kit):
        self.kits.pop(kit, None)
        return True, "ok", {}

    def do_kitlist(self):
        return True, "ok", {"gamekits": {"count": 1, "k1": {"id": "k1", "name": "Starter", "desc": "", "items": "Base.Axe=1;Base.Nails=5",
                                                              "weight": 3.6, "shown": True, "missing": ""}}}


class Channel:
    id, mention = 77, "#drops"

    def __init__(self):
        self.views, self.refuse = [], False

    async def send(self, view=None, **_):
        if self.refuse:
            raise discord.Forbidden(NS(status=403, reason="no"), "Missing Access")
        self.views.append(view)
        return NS(id=5, edit=self._edit)

    async def _edit(self, view=None, **_):
        self.views.append(view)

    def get_partial_message(self, _id):
        return NS(id=5, edit=self._edit)


class Interaction:
    def __init__(self, channel=None):
        self.user = NS(display_name="Keym", id=42)
        self.channel = channel or Channel()
        self.shown, self.modals, self._done = [], [], False
        self.response = NS(is_done=lambda: self._done, defer=self._defer, edit_message=self._show, send_message=self._show,
                           send_modal=self._modal)
        self.followup = NS(send=self._show)

    async def _defer(self, **_):
        self._done = True

    async def _show(self, view=None, **_):
        self._done = True
        json.dumps(view.to_components())
        assert ig.text_size(view) <= 4000 and view.total_children_count <= 40
        self.shown.append(view)

    async def _modal(self, modal):
        self._done = True
        json.dumps(modal.to_dict())
        self.modals.append(modal)

    edit_original_response = _show

    @property
    def text(self):
        return words(self.shown[-1])


def words(view):
    return "\n".join(i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay))


def press(view, label, it):
    b = next(b for b in view.walk_children() if isinstance(b, discord.ui.Button) and (b.label or "").startswith(label))
    assert not b.disabled, label
    return b.callback(it)


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setattr(grants, "KITS_FILE", tmp_path / "item_kits.json")
    monkeypatch.setattr(grants, "GRANTS_FILE", tmp_path / "item_grants.json")
    monkeypatch.setattr(grants, "RATE_WAIT", 0)

    def build(server):
        monkeypatch.setattr(lua_bridge, "discord_command", server.command)
        monkeypatch.setattr(lua_bridge, "read_discord_status", server.status)

        async def yes():
            return True
        monkeypatch.setattr(lua_bridge, "uses_blib2", yes)
        channel = Channel()
        bot = NS(config=NS(GRANT_CHANNEL_ID=0), get_channel=lambda _id: channel,
                 features=NS(is_disabled=lambda _k: False))
        cog = ig.ItemGrants(bot)
        cog.channel = channel
        return cog
    return build


def grant(names, items=(("Base.Axe", 1),), **kw):
    return grants.new_grant(items=list(items), names=names, label=kw.pop("label", "Axe"), target=kw.pop("target", "everyone online"),
                            by="Keym", by_id="42", **kw)


def run(coro):
    return asyncio.run(coro)


# ---- never twice ---------------------------------------------------------------

def test_everyone_gets_it_once_and_failures_are_not_received(make):
    s = Server(["Ann", "Bob", "Cy"], dead=["Cy"], no_room=["Bob"])
    make(s)
    g = grant(["Ann", "ann", "Bob", "Cy", "Gone"])
    run(grants.run(g))
    assert {r["name"]: r["code"] for r in grants.rows(g)} == {"Ann": "ok", "Bob": "no_room", "Cy": "dead", "Gone": "left"}
    assert len(s.paid) == 1 and len(grants.received(g)) == 1
    text = words(ig.cards.CardView(ig.result_card(g)))
    assert "1 of 4 received" in text and "Did not receive (3)" in text
    assert text.index("Did not receive") < text.index("**Received (1)")


def test_a_lost_answer_is_asked_for_not_paid_again(make):
    s = Server(["Ann", "Bob"])
    s.lose = {1}
    make(s)
    g = grant(["Ann", "Bob"])
    run(grants.run(g))
    assert [c for c, _ in s.sent] == ["grant", "grantstatus"]
    assert len(s.paid) == 2 and len(grants.received(g)) == 2


def test_a_command_the_server_never_read_is_sent_again_with_the_same_id(make):
    s = Server(["Ann"])
    s.never_read = {1}
    make(s)
    g = grant(["Ann"])
    run(grants.run(g))
    assert [c for c, _ in s.sent] == ["grant", "grantstatus", "grant"]
    assert s.sent[0][1]["grant"] == s.sent[2][1]["grant"] and len(s.paid) == 1


def test_no_answer_stays_unknown_and_settles_after_a_bot_restart(make):
    s = Server(["Ann", "Bob"])
    cog = make(s)
    it = Interaction(cog.channel)
    s.lose = {1, 2}
    g = grant(["Ann", "Bob"], say={"title": "Hi", "message": "Take {gift}, {name}", "scope": "recipients", "show": "card"})
    run(cog.give(it, g, None))
    assert len(grants.missing(g)) == 2 and grants.received(g) == []
    assert "No answer from the server yet" in words(cog.channel.views[-1]) and "No answer yet" in it.text
    assert s.said == []
    again = make(s)                        # a new bot process reads the file
    assert list(again.open.items) == [g["id"]]
    run(again.settle())
    assert "2 of 2 received" in words(again.channel.views[-1])
    assert "Announced in game" in words(again.channel.views[-1])
    assert len(s.paid) == 2 and len(s.said) == 1
    assert grants.OpenGrants(grants.GRANTS_FILE).items == {}


def test_a_grant_the_server_never_got_ends_as_not_given(make):
    s = Server(["Ann"])
    cog = make(s)
    s.down = True
    g = grant(["Ann"])
    run(cog.give(Interaction(cog.channel), g, None))
    s.down = False
    run(cog.settle())
    g = cog.open.items.get(g["id"]) or g
    assert grants.rows(g)[0]["code"] == grants.NOT_RUN and s.paid == []


def test_after_six_hours_it_is_told_as_not_known(make):
    s = Server(["Ann"])
    cog = make(s)
    s.down = True
    g = grant(["Ann"])
    g["at"] -= grants.SETTLE_SECONDS + 5
    cog.open.save(g)
    run(cog.settle())
    assert grants.rows(g)[0]["code"] == "unsure" and cog.open.items == {}


def test_rate_limited_waits_and_an_unknown_item_gives_nothing(make):
    s = Server(["Ann"])
    s.limited = 2
    make(s)
    g = grant(["Ann"])
    run(grants.run(g))
    assert len(s.paid) == 1
    g = grant(["Ann"], items=[("Base.Axe", 1), ("Base.Hamer", 1)], kit="K")
    run(grants.run(g))
    assert grants.rows(g)[0]["code"] == grants.NOT_RUN and len(s.paid) == 1


def test_nothing_is_given_when_the_card_or_the_file_fails(make, monkeypatch):
    s = Server(["Ann"])
    cog = make(s)
    cog.channel.refuse = True
    it = Interaction(cog.channel)
    run(cog.give(it, grant(["Ann"]), None))
    assert "nothing was given" in it.text and s.sent == []
    cog.channel.refuse = False

    def broken(*_):
        raise OSError("disk full")
    monkeypatch.setattr(grants, "write_json", broken)
    run(cog.give(it, grant(["Ann"]), None))
    assert s.paid == [] and "0 of 1" in it.text


def test_a_full_server_with_long_names_is_split_and_fits(make):
    names = [f"Jos\u00e9 \u00f1a {i:03d} xxxxxxxxxx" for i in range(150)]
    s = Server(names, dead=names[:70])
    make(s)
    g = grant(names, items=[("Base.Axe", 1), ("Base.Nails", 30)], kit="Siege Supplies \u00f1", label="Siege Supplies \u00f1")
    run(grants.run(g))
    assert len([c for c in s.sent if c[0] == "grant"]) > 1
    assert len(s.paid) == 80 and len(set(s.paid)) == 80 and not grants.missing(g)
    card = ig.result_card(g)
    assert ig.text_size(card) <= 4000
    text = words(ig.cards.CardView(card))
    assert "80 of 150 received" in text and "Did not receive (70)" in text and "more" in text


@pytest.mark.parametrize("notes", [1, 40])
def test_the_card_fits_whatever_happened(notes):
    names = [f"Player_With_Long_Name_{i}" for i in range(400)]
    g = grant(names, items=[(f"Base.Something_Long_{i}", 9) for i in range(25)], kit="K" * 40, label="K" * 40,
              say={"title": "*" * 60, "message": "_" * 300, "scope": "all", "show": "card"})
    g["said"] = "ok"
    codes = ["ok", "no_room", "dead", "left", "failed", "held", "unsure", "partial"]
    for i, n in enumerate(names[:390]):
        g["results"][n.lower()] = {"name": n, "code": codes[i % 8], "got": 1, "note": f"needs {i % notes} kg" + "*" * 80}
    view = ig.cards.CardView(ig.result_card(g))
    assert ig.text_size(view) <= 4000 and view.total_children_count <= 40


def test_names_cannot_ping_or_format():
    g = grant(["@everyone", "**x**"])
    text = words(ig.cards.CardView(ig.result_card(g)))
    assert "@everyone" not in text and "**x**" not in text.replace("\\*", "")


# ---- the screens ----------------------------------------------------------------

def test_give_to_a_faction_from_the_command(make):
    s = Server(["Ann", "Bob"])
    cog = make(s)
    it = Interaction(cog.channel)

    async def go():
        await cog.cmd_give.callback(cog, it, "Axe", 2, "kanto boys")
        assert "This player gets 2" in it.text and "Ann" in it.text
        await press(it.shown[-1], "Hold for offline", it)
        assert "These 3 players" in it.text and "Zed" in it.text
        await press(it.shown[-1], "Give to 3 players", it)
    run(go())
    assert s.paid == [("Ann", "Base.Axe=2", None)]
    text = words(cog.channel.views[-1])
    assert "1 of 3 received" in text and "Waits for their next login (2)" in text and "faction Kanto Boys" in text


def test_everyone_the_list_is_the_one_shown_and_the_missed_can_be_tried_again(make):
    s = Server(["Ann", "Bob"], no_room=["Bob"])
    cog = make(s)
    it = Interaction(cog.channel)

    async def go():
        await cog.cmd_give.callback(cog, it, "Base.Axe", 1, "")
        await press(it.shown[-1], "Everyone online (2)", it)
        s.online.append("Late")
        await press(it.shown[-1], "Give to 2 players", it)
        assert [n for n, *_ in s.paid] == ["Ann"]
        s.no_room.clear()
        await press(it.shown[-1], "Try the missed one again", it)
    run(go())
    assert [n for n, *_ in s.paid] == ["Ann", "Bob"]
    ids = {a["grant"] for c, a in s.sent if c == "grant"}
    assert len(ids) == 2


def test_picked_players_and_the_announcement_form(make):
    s = Server([f"P{i:02d}" for i in range(60)])
    cog = make(s)
    it = Interaction(cog.channel)

    async def go():
        await cog.cmd_give.callback(cog, it, "Base.Axe", 1, "")
        await press(it.shown[-1], "Pick players", it)
        menus = [m for m in it.shown[-1].walk_children() if isinstance(m, discord.ui.Select)]
        assert len(menus) == 3
        menus[2]._values = ["55", "51"]
        await menus[2].callback(it)
        assert "P51, P55" in it.text
        await press(it.shown[-1], "Announcement", it)
        form = it.modals[-1]
        form.headline._value, form.words._value = "Hello <b>", "Take {gift}"
        await form.on_submit(it)
        assert it.shown[-1].say == {"title": "Hello b", "message": "Take {gift}", "scope": "recipients", "show": "card"}
        await press(it.shown[-1], "Give to 2 players", it)
    run(go())
    assert sorted(n for n, *_ in s.paid) == ["P51", "P55"] and len(s.said) == 1


def test_an_older_server_an_unknown_item_and_a_switched_off_feature(make):
    s = Server(["Ann"], old=True)
    cog = make(s)
    it = Interaction()
    run(cog.cmd_give.callback(cog, it, "Base.Axe", 1, ""))
    assert "older" in it.text and s.sent == []
    s = Server(["Ann"])
    cog = make(s)
    run(cog.cmd_give.callback(cog, it, "Base.Hamer", 1, ""))
    assert "not an item on this server" in it.text and "Base.Axe" in it.text
    cog.bot.features = NS(is_disabled=lambda k: k == "item_grants")
    run(cog.cmd_kits.callback(cog, it))
    assert "turned off" in it.text


def test_a_kit_is_made_checked_synced_given_and_deleted(make):
    s = Server(["Ann", "Bob"])
    cog = make(s)
    it = Interaction(cog.channel)

    async def fill(name, items):
        form = it.modals[-1]
        form.name_box._value, form.items_box._value = name, items
        await form.on_submit(it)

    async def go():
        await cog.cmd_kits.callback(cog, it)
        assert "Starter" in it.text and "made in the game" in it.text
        await press(it.shown[-1], "New kit", it)
        await fill("Siege", "Axe 1\nBase.Hamer 1")
        assert "Not an item on this server" in it.text
        with pytest.raises(AssertionError):
            await press(it.shown[-1], "Save", it)
        await press(it.shown[-1], "Edit the list", it)
        await fill("Siege", "Axe 1\nBase.Nails x30")
        await press(it.shown[-1], "Save", it)
        assert "31 items, 3.8 kg" in it.text
        await cog.sync_kits()
        kit = cog.kits.by_name("siege")
        assert s.kits == {kit["id"]: 1} and kit["items"][0] == ["Base.Axe", 1]
        await press(it.shown[-1], "Give", it)
        await press(it.shown[-1], "Everyone", it)
        await press(it.shown[-1], "Give to 2", it)
        assert s.paid[0] == ("Ann", "Base.Axe=1;Base.Nails=30", "Siege")
        cog.kits.delete(kit["id"])
        await cog.sync_kits()
        assert s.kits == {}
    run(go())


def test_a_game_kit_is_given_from_its_items_as_they_are_now(make):
    s = Server(["Ann"])
    cog = make(s)
    it = Interaction(cog.channel)

    async def go():
        await cog.cmd_givekit.callback(cog, it, "starter", "")
        await press(it.shown[-1], "Everyone", it)
        await press(it.shown[-1], "Give to 1 player", it)
    run(go())
    assert s.paid == [("Ann", "Base.Axe=1;Base.Nails=5", "Starter")]


# ---- kits: the file and the copy on the server -------------------------------------

def _kit(kits, name="Siege", **kw):
    return kits.save(name=name, desc="", items=[("Base.Axe", 1)], names={}, weight=3, by="K", by_id="1", **kw)


def test_kits_survive_a_restart_and_two_editors(tmp_path):
    path = tmp_path / "item_kits.json"
    kits = grants.Kits(path)
    k = _kit(kits)
    with pytest.raises(grants.GrantError):
        _kit(kits, "SIEGE")
    _kit(kits, "Siege 2", kit_id=k["id"], rev=1)
    with pytest.raises(grants.GrantError, match="Someone else"):
        _kit(kits, "Mine", kit_id=k["id"], rev=1)
    assert grants.Kits(path).kits[k["id"]]["name"] == "Siege 2"
    assert not list(tmp_path.glob("*.tmp"))


def test_an_unreadable_kit_file_is_kept_aside(tmp_path):
    path = tmp_path / "item_kits.json"
    path.write_text("{broken", encoding="utf-8")
    assert grants.Kits(path).kits == {}
    assert [p.read_text(encoding="utf-8") for p in tmp_path.glob("item_kits.broken-*")] == ["{broken"]


def test_the_servers_copy(tmp_path):
    kits = grants.Kits(tmp_path / "k.json")
    a, b = _kit(kits, "A"), _kit(kits, "B")

    def status(held):
        return {"grants": {}, "grantkits": {f"k{i}": {"id": k, "rev": r} for i, (k, r) in enumerate(held.items(), 1)}}
    assert kits.out_of_step({"grants": {}}) == ([], [])
    put, drop = kits.out_of_step(status({a["id"]: 1, "stranger": 4}))
    assert [k["name"] for k in put] == ["B"] and drop == []
    put, _ = kits.out_of_step(status({a["id"]: 5, b["id"]: 1}))      # our file came from a backup
    assert put == [a] and a["rev"] == 6
    kits.delete(b["id"])
    assert kits.out_of_step(status({a["id"]: 6, b["id"]: 1})) == ([], [b["id"]])


# ---- text in, text out -----------------------------------------------------------------

def test_parse_items():
    assert grants.parse_items("Base.Nails 30\nBase.Axe\n2 x Base.Brick\nBase.Nails x5; Mod-1.A_b=3") == [
        ("Base.Nails", 35), ("Base.Axe", 1), ("Base.Brick", 2), ("Mod-1.A_b", 3)]
    for bad in ("", "Base.Nails 101", "Base.Nails 0", "two words here", "Base.A;b\"c 1", "\n".join(f"Base.I{i}" for i in range(26))):
        with pytest.raises(grants.GrantError):
            grants.parse_items(bad)


def test_the_largest_kit_fits_a_command():
    kit = {"id": "a" * 8, "rev": 99, "name": "\u00f1" * 40, "desc": "\U0001f525" * 300, "items": [["Base." + "x" * 60, 100]] * 25}
    assert grants.command_size("kitput", **grants.kitput_args(kit)) <= grants.COMMAND_MAX


def test_the_real_status_sample():
    with open(FIXTURE, encoding="utf-8") as fh:
        st = lua_bridge._parse_lua_nested(fh.read())
    assert grants.supported(st)
    assert sorted(grants.online(st)[0]) == ["Pe\u00f1a", "bob"]
    assert grants.factions(st)[0]["names"] == ["bob"]
    g = grant(["bob", "Pe\u00f1a", "Zed"])
    g["id"] = st["grant"]["id"]
    assert grants.merge(g, st["grant"])
    assert [r["code"] for r in grants.rows(g)] == ["ok", "no_room", "left"]
    assert grants.game_kits(st["gamekits"])[0]["items"] == [("Base.Nails", 5)]
    r = st["bridge"]["results"]["r1"]
    assert grants.answer({"result": r, "status": st}, "gamekits")["count"] == 1
    assert st["itemcheck"]["missing"] == 1
