"""stats.py and lb_views.py: menus and buttons that carry their own state, who sees an answer, the two posts."""

import asyncio
import types

import discord
import pytest

import lb_boards
import lb_store
import lb_views
import stats
import survivors
from command_panel import PrivateInteraction
from lb_help import NOW, STEAM, filled
from lb_views import State


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    return filled(tmp_path_factory.mktemp("lb") / "lb.db")


# ---- fakes ----------------------------------------------------------------------------

class Response:
    def __init__(self, log):
        self.log, self.done = log, False

    def is_done(self):
        return self.done

    async def defer(self, **kw):
        self.done = True
        self.log.append(("defer", kw))

    async def send_message(self, content=None, **kw):
        self.done = True
        self.log.append(("say", {"content": content, **kw}))

    async def send_modal(self, modal):
        self.done = True
        self.log.append(("modal", {"modal": modal}))


class Interaction:
    def __init__(self, custom_id="", values=None, ephemeral=False, user=1, data=None, kind="component"):
        self.log = []
        self.type = getattr(discord.InteractionType, kind)
        self.data = {"custom_id": custom_id, **({"values": values} if values else {}), **(data or {})}
        self.user = types.SimpleNamespace(id=user, mention=f"<@{user}>")
        self.message = types.SimpleNamespace(flags=types.SimpleNamespace(ephemeral=ephemeral))
        self.response = Response(self.log)
        self.followup = types.SimpleNamespace(send=self._followup)

    async def _followup(self, content=None, **kw):
        self.log.append(("followup", {"content": content, **kw}))

    async def edit_original_response(self, **kw):
        self.log.append(("edit", kw))

    @property
    def names(self):
        return [n for n, _kw in self.log]


class Links:
    """RankSync, as far as the panels ask it."""
    links = {1: "tess", 2: "nobody_there", 4: "bob"}

    def pz_username_for_discord_id(self, i):
        return self.links.get(i)

    def discord_id_for_pz_username(self, _name):
        return None


class Channel:
    def __init__(self):
        self.sent, self.edits, self.gone, self.broken = [], [], False, False

    async def send(self, **kw):
        if self.broken:
            raise discord.HTTPException(types.SimpleNamespace(status=500, reason="x"), "x")
        self.sent.append(kw)
        return types.SimpleNamespace(id=100 + len(self.sent))

    def get_partial_message(self, i):
        async def edit(**kw):
            if self.gone:
                raise discord.NotFound(types.SimpleNamespace(status=404, reason="x"), "x")
            self.edits.append((i, kw))
        return types.SimpleNamespace(edit=edit)


def make_cog(store, monkeypatch, channel=None, off=(), cards=None, **config):
    monkeypatch.setattr(lb_boards.periods, "now_local", _clock(lb_boards.periods.now_local))
    bot = types.SimpleNamespace(
        config=types.SimpleNamespace(GUILD_ID=0, **config), get_cog=lambda n: Links() if n == "RankSync" else cards if n == "Survivors" else None,
        get_channel=lambda i: channel, features=types.SimpleNamespace(is_enabled=lambda k: k not in off))
    return stats.StatsCog(bot, store)


def _clock(real):
    return lambda now=None: real(NOW if now is None else now)


@pytest.fixture
def cog(full, monkeypatch):
    return make_cog(full, monkeypatch)


def click(cog, custom_id, *values, **kw):
    i = Interaction(custom_id, list(values), **kw)
    run(cog.on_interaction(i))
    return i


def _ids(view):
    return [c.custom_id for c in view.walk_children() if hasattr(c, "custom_id")]


def _build(store, state, panel, private):
    async def build():                         # on a loop, as in the bot: only then can a view be stopped
        return lb_views.build_view(state, panel, "x.jpg", private, lb_views.menu_choices(store, state))
    return run(build())


# ---- the views ------------------------------------------------------------------------

def test_every_panel_that_can_be_reached_fits_into_discord(full):
    todo = [State("a"), State("b"), State("b", "season", "npcKills"), State("v", "w2026-W51"),
            State("c", "month", "zombieKills", who=full.find_player("tess"))]
    todo += [State("b", p, b) for b in lb_boards.BOARDS for p in ("r20261216-20261225", "all", "w2026-W50")]
    todo += [State("b", "week", g) for g in lb_boards.npc_groups(full)]
    seen = set()
    while todo:
        state = todo.pop()
        if state in seen:
            continue
        seen.add(state)
        panel = lb_views.make_panel(full, state, NOW)
        assert panel is not None, state
        for private in (True, False):
            view = _build(full, state, panel, private)
            ids = _ids(view)
            assert len(ids) == len(set(ids)) and all(len(i) <= 100 for i in ids), ids
            assert not any(STEAM in i or "user:" in i for i in ids)
            assert view.is_finished(), "discord.py must not keep the view"
            assert view.to_components() and len(list(view.walk_children())) <= 40
            assert any(i.startswith("lb:show:") for i in ids) == private
        for i in ids:
            action, target = lb_views.parse_id(i)
            if action.startswith("go"):
                todo.append(target)
    assert len(seen) > 100


def test_menus_offer_what_a_board_has(full):
    def menu(state, action):
        view = _build(full, state, lb_views.make_panel(full, state, NOW), True)
        found = [c for c in view.walk_children() if isinstance(c, discord.ui.Select) and f"lb:{action}:" in c.custom_id]
        return [o.value for o in found[0].options] if found else None

    assert "w2026-W50" in menu(State("b", "week", "reputation"), "time")
    assert "w2026-W50" not in menu(State("b", "week", "zombieKills"), "time")
    assert menu(State("b", "week", "bestDays"), "time") == ["season", "all"]
    assert menu(State("b", "week", "deeds"), "time") is None
    assert menu(State("b", "r20261216-20261220", "deaths"), "time")[0] == "r20261216-20261220"
    assert menu(State("b", "week", "deaths"), "npc") is None
    assert menu(State("b", "week", "npcKills"), "npc")[0] == "npcKills"


def test_a_picked_week_becomes_its_dates_on_another_board():
    state = lb_views.pick_board(State("b", "w2026-W51", "reputation", "f", 3, 2), "deaths")
    assert state == State("b", "r20261214-20261220", "deaths", "p")
    assert lb_views.pick_board(State("b", "week", "deaths"), "npc#12").board == "npc#12"


# ---- clicks -----------------------------------------------------------------------------

def test_a_click_on_a_public_message_answers_only_the_one_who_clicked(cog):
    i = click(cog, "lb:board:" + State("a").text(), "deaths")
    assert i.names == ["defer", "edit"]
    assert i.log[0][1] == {"ephemeral": True, "thinking": True}
    assert i.log[1][1]["attachments"][0].filename == "leaderboard.jpg"
    assert i.log[1][1]["view"].is_finished(), "discord.py must not keep the view"
    assert "lb:show:" + State("b", "week", "deaths").text() in _ids(i.log[1][1]["view"])


def test_a_click_on_the_private_answer_changes_it(cog):
    i = click(cog, "lb:time:" + State("b", "week", "deaths").text(), "season", ephemeral=True)
    assert i.log[0] == ("defer", {})
    assert "lb:show:" + State("b", "season", "deaths").text() in _ids(i.log[1][1]["view"])


def test_show_in_channel_is_public_and_not_twice_in_a_row(cog):
    custom_id = "lb:show:" + State("b", "week", "deaths").text()
    i = click(cog, custom_id, ephemeral=True)
    assert i.names == ["defer", "followup"] and i.log[0][1] == {"thinking": True}
    sent = i.log[1][1]
    assert not any("lb:show" in x for x in _ids(sent["view"]))
    assert sent["allowed_mentions"].to_dict() == {"parse": []}
    again = click(cog, custom_id, ephemeral=True)
    assert again.names == ["say"] and again.log[0][1]["ephemeral"]


def test_the_dates_form(cog):
    state = State("b", "week", "deaths")
    i = click(cog, "lb:time:" + state.text(), "pick")
    modal = i.log[0][1]["modal"]
    assert modal.custom_id == "lb:dates:" + state.text() and modal.to_dict()

    def send(first, last):
        return click(cog, modal.custom_id, kind="modal_submit", data={"components": [
            {"type": 18, "component": {"type": 4, "custom_id": "first", "value": first}},
            {"type": 1, "components": [{"type": 4, "custom_id": "last", "value": last}]}]})

    good = send("2026-12-16", "2026-12-20")
    assert "lb:show:" + State("b", "r20261216-20261220", "deaths").text() in _ids(good.log[1][1]["view"])
    bad = send("2026-12-20", "2026-12-16")
    assert bad.names == ["say"] and "after the last" in bad.log[0][1]["content"] and bad.log[0][1]["ephemeral"]


def test_my_card_and_my_place(cog, full):
    i = click(cog, "lb:mine:" + State("a", "month").text())
    who = full.find_player("tess")
    assert "lb:show:" + State("c", "month", "zombieKills", who=who).text() in _ids(i.log[1][1]["view"])
    i = click(cog, "lb:mine:" + State("b", "lastWeek").text(), user=4)
    bob = State("b", "lastWeek", who=full.find_player("bob"))
    assert "lb:show:" + bob.text() in _ids(i.log[1][1]["view"]), "10th: still the first page"
    for user, text in ((3, "/linkme"), (2, "no figures for that name")):
        i = click(cog, "lb:mine:" + State("a").text(), user=user)
        assert i.names == ["say"] and text in i.log[0][1]["content"] and i.log[0][1]["ephemeral"]


def test_the_text_version(cog):
    i = click(cog, "lb:text:" + State("b", "season", "zombieKills").text())
    said = i.log[0][1]
    assert said["ephemeral"] and said["allowed_mentions"].to_dict() == {"parse": []}
    assert said["content"].startswith("```") and "@everyone" in said["content"] and len(said["content"]) < 2000
    assert said["content"].count("`") == 6


def test_a_broken_button_gets_an_answer(cog):
    for custom_id in ("lb:go1:x|week", "lb:board:a|week|reputation|p|0", "lb:nonsense:" + State("a").text(),
                      "lb:go1:" + State("c", "week", "zombieKills", who=9999).text(),
                      "lb:go1:" + State("a", "r20261201-20991231").text()):
        i = click(cog, custom_id)
        assert "content" in i.log[-1][1] and i.log[-1][1]["ephemeral"], custom_id
    other = click(cog, "playerpanel:stats")
    assert other.log == []


# ---- the commands --------------------------------------------------------------------------

def _choice(value):
    return types.SimpleNamespace(value=value)


def test_leaderboard_command(cog):
    def ask(**kw):
        i = Interaction()
        run(cog.cmd_leaderboard.callback(cog, i, **kw))
        return i

    def state(i):
        return next(x for x in _ids(i.log[1][1]["view"]) if x.startswith("lb:text:"))[8:]

    assert state(ask()) == State("a").text()
    assert state(ask(board=_choice("deaths"), period=_choice("all"))) == State("b", "all", "deaths").text()
    assert state(ask(show=_choice("f"))) == State("b", kind="f").text()
    assert state(ask(board=_choice("deaths"), dates="2026-12-16 to 2026-12-18")) == \
        State("b", "r20261216-20261218", "deaths").text()
    assert state(ask(npc_group="bandits")).startswith("b|week|npc#")
    for bad in ({"npc_group": "elves"}, {"dates": "yesterday"}):
        i = ask(**bad)
        assert i.names == ["say"] and i.log[0][1]["ephemeral"]


def test_stats_command(cog, full):
    def ask(user=1, private=False, **kw):
        i = Interaction(user=user)
        run(cog.cmd_stats.callback(cog, PrivateInteraction(i) if private else i, **kw))
        return i

    assert ask().names == ["defer", "followup"]
    assert "/linkme" in ask(user=3).log[0][1]["content"]
    i = ask(player="No**body**")
    assert i.log[0][1]["ephemeral"] and "No\\*\\*body" in i.log[0][1]["content"]
    i = ask(private=True, player="bob")                      # from the player panel
    assert i.log[1][1]["ephemeral"] and any("lb:show" in x for x in _ids(i.log[1][1]["view"]))


class Cards:
    """The survivor cards, as far as /stats asks them."""

    def __init__(self, picture=(b"jpeg", "tess: 1 kill"), say=None):
        self.picture, self.say, self.asked = picture, say, []

    def on(self):
        return True

    def own_buttons(self):
        return [("Customize my look", "sv:studio"), ("Share", "sv:share")]

    async def record_picture(self, who, user_id):
        self.asked.append((who, user_id))
        if self.say:
            raise survivors.Say(self.say)
        return self.picture


def test_the_drawn_record(full, monkeypatch):
    tess, bob = full.find_player("tess"), full.find_player("bob")

    def ask(cards, user=1, private=False, **kw):
        i = Interaction(user=user)
        cog = make_cog(full, monkeypatch, cards=cards)
        run(cog.cmd_stats.callback(cog, PrivateInteraction(i) if private else i, **kw))
        return i

    cards = Cards()
    i = ask(cards)                                           # your own: only you see it
    assert i.log[0][1].get("ephemeral") and cards.asked == [(tess, 1)]
    ids = _ids(i.log[1][1]["view"])
    assert {"sv:share", "sv:studio"} <= set(ids) and any(x.startswith("lb:show") for x in ids) and len(ids) == len(set(ids))
    i = ask(cards, player="bob")                             # somebody else's: for the channel
    assert not i.log[0][1].get("ephemeral") and cards.asked[-1] == (bob, 1)
    assert "sv:share" not in _ids(i.log[1][1]["view"])
    assert "sv:share" not in _ids(ask(cards, private=True, player="bob").log[1][1]["view"])
    cards.asked.clear()
    assert ask(cards, period=_choice("month")).names == ["defer", "followup"] and not cards.asked    # a time: the graph
    i = ask(Cards(picture=None), player="bob")               # not drawn: the card with the graph
    assert i.log[1][1]["file"].filename != "record.jpg" and i.log[1][1]["view"]
    i = ask(Cards(say="One moment"))
    assert i.log[-1][1]["content"] == "One moment"


def test_name_suggestions_hold_no_steam_id(cog):
    found = run(cog._player_names(None, "te"))
    assert {c.value for c in found[:2]} == {"tess", "Tess"}
    assert not any(STEAM in c.value for c in run(cog._player_names(None, "")))


# ---- the message that updates itself -----------------------------------------------------------

def test_the_live_message(tmp_path, monkeypatch):
    channel = Channel()
    store = filled(tmp_path / "lb.db")
    cog = make_cog(store, monkeypatch, channel, LEADERBOARD_CHANNEL_ID=5)
    run(cog.update_live())
    run(cog.update_live())
    assert len(channel.sent) == 1 and not channel.edits, "nothing new: no edit"
    store.set("written", NOW - 5 * 60)
    run(cog.update_live())
    assert [i for i, _kw in channel.edits] == [101]
    again = make_cog(store, monkeypatch, channel, LEADERBOARD_CHANNEL_ID=5)     # a restart
    run(again.update_live())
    assert len(channel.sent) == 1 and len(channel.edits) == 2
    channel.gone = True
    store.set("written", NOW - 4 * 60)
    run(again.update_live())
    assert len(channel.sent) == 2 and store.get("live_message")["id"] == 102


def test_the_live_message_is_off_until_a_channel_is_set(tmp_path, monkeypatch):
    channel = Channel()
    store = filled(tmp_path / "lb.db")
    run(make_cog(store, monkeypatch, channel).update_live())
    run(make_cog(store, monkeypatch, channel, off=("leaderboard_message",), LEADERBOARD_CHANNEL_ID=5).update_live())
    run(make_cog(lb_store.Store(tmp_path / "e.db"), monkeypatch, channel, LEADERBOARD_CHANNEL_ID=5).update_live())
    assert channel.sent == []


# ---- the weekly winners ------------------------------------------------------------------------

def test_winners_are_posted_once_a_week(tmp_path, monkeypatch):
    channel = Channel()
    store = filled(tmp_path / "lb.db")
    cog = make_cog(store, monkeypatch, channel, LEADERBOARD_CHANNEL_ID=5)
    assert run(cog.post_winners()) is False, "the weeks of before the first copy are not news"
    assert store.get("winners_posted") == "2026-W51"
    store.set("winners_posted", "2026-W50")                  # as if week 51 had just closed
    channel.broken = True
    with pytest.raises(discord.HTTPException):
        run(cog.post_winners())
    channel.broken = False
    assert run(cog.post_winners()) is True, "a post that failed is tried again"
    assert run(cog.post_winners()) is False
    again = make_cog(store, monkeypatch, channel, LEADERBOARD_CHANNEL_ID=5)
    assert run(again.post_winners()) is False, "nor after a restart"
    assert len(channel.sent) == 1


def test_winners_wait_for_both_lists_and_the_switch(tmp_path, monkeypatch):
    channel = Channel()
    store = filled(tmp_path / "lb.db")
    store.set("winners_posted", "2026-W50")
    assert run(make_cog(store, monkeypatch, channel).post_winners()) is False, "no channel"
    off = make_cog(store, monkeypatch, channel, off=("weekly_winners",), WEEKLY_WINNERS_CHANNEL_ID=5)
    assert run(off.post_winners()) is False
    with store.write():
        store._db.execute("DELETE FROM weeks WHERE board = 'barangaytales2.factions'")
    cog = make_cog(store, monkeypatch, channel, WEEKLY_WINNERS_CHANNEL_ID=5)
    assert run(cog.post_winners()) is False, "the factions may still come"
    assert run(cog.post_winners()) is True
