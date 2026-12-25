"""The character files and what stands on the cards: figures from the samples, and who may see what."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bt_progression  # noqa: E402
import survivor_files as F  # noqa: E402
import survivor_records as R  # noqa: E402
from lb_help import NOW, STEAM  # noqa: E402
from survivor_look import CLOTH, HAIR, simple_look, WORK  # noqa: E402
from survivor_help import GOALS, economy, raw, sheet, stores  # noqa: E402


@pytest.fixture
def world(tmp_path):
    store, files, keys = stores(tmp_path)
    files.put("sheet", keys["tess"], NOW - 600, sheet(keys["tess"]))
    files.set("economy", F.read_economy(raw(economy({keys["bob"]: 500000, keys["tess"]: 12050, "nobody": 9 ** 9}))))
    yield store, files, keys
    files.close()


def book(world):
    return R.Book(world[0], world[1], "Season 5", NOW)


def who(world, name):
    return world[0].find_player(name)


# ---- the files ----------------------------------------------------------------------------

def test_index_takes_only_plain_file_names():
    got = F.read_index(raw({"format": 1, "kind": "characters", "characters": {
        "a": {"file": "c1.json", "at": 5}, "b": {"file": "../../server.ini", "at": 5}, "c": {"file": "x/y.json"}, "d": 7},
        "deaths": [{"player": "a", "at": 9, "file": "d1.json"}, {"player": 3, "file": "d2.json"}, {"player": "a", "file": "/etc/x.json"}, None]}))
    assert got == {"characters": {"a": ("c1.json", 5)}, "deaths": [("a", 9, "d1.json")]}


@pytest.mark.parametrize("data", [b"", b"{", b"\xff", b"[]", raw({"kind": "characters"}), raw({"format": 2, "kind": "characters"}),
                                  raw({"format": 1, "kind": "economy"})])
def test_not_an_index(data):
    with pytest.raises(F.BadFile):
        F.read_index(data)


def test_a_character_belongs_to_the_player_the_index_names():
    assert F.read_character(raw(sheet("a")), "a")["player"] == "a"
    with pytest.raises(F.BadFile):
        F.read_character(raw(sheet("a")), "b")


def test_economy_in_whole_units():
    got = F.read_economy(raw(economy({"a": 12050, "b": -5}, dropped={"wallets": 2, "money": 1000})))
    assert got["wallets"] == {"a": 120, "b": 0} and got["net"] == 500 and got["lost"] == {"wallets": 2, "money": 10}
    assert got["hidden"] is False
    assert F.read_economy(raw({"format": 1, "kind": "economy"}))["hidden"] is True          # not said = hidden


def test_what_is_fetched_and_forgotten(tmp_path):
    s = F.Store(tmp_path / "s.db")
    index = {"characters": {"a": ("c1.json", 5), "b": ("c2.json", 5)}, "deaths": [("a", 9, "d1.json")]}
    assert s.wanted(index) == [("death", "a", 9, "d1.json"), ("sheet", "a", 5, "c1.json"), ("sheet", "b", 5, "c2.json")]
    for what, k, at, _f in s.wanted(index):
        s.put(what, k, at, {"n": at})
    assert s.wanted(index) == [] and [t[1] for t in s.wanted({**index, "characters": {"a": ("c1.json", 6)}})] == ["a"]
    s.forget_others({"characters": {"a": ("c1.json", 5)}, "deaths": []})
    assert list(s.sheets()) == ["a"] and s.death("a", 500) == {"n": 9} and s.death("a", 5000) is None
    assert (s.number("S5", "a"), s.number("S5", "b"), s.number("S5", "a"), s.number("S6", "b")) == (1, 2, 1, 1)
    s.close()


# ---- the export ---------------------------------------------------------------------------------

def test_titles_for_a_number_are_read_from_the_export():
    data = {"generatedAt": 5, "reputation": {"personal": [{"min": 100, "name": "B"}, {"min": 0, "name": "A"}]},
            "achievementDefinitions": {"personal": [
                {"id": "k1", "title": "Walker Slayer", "description": "Kill 1,000 zombies."}, {"id": "x", "description": "Kill 5 zombies."},
                {"id": "y", "title": "Odd", "description": "Do 3 of 5 things."}]},
            "players": {"tess": {"rep": 120, "titles": [{"id": "k1", "name": "Walker Slayer"}], "equippedTitle": "k1",
                                 "achievements": {"k1": {"progress": 1000, "completed": True, "completedAt": 1790000000000}}}}}
    whole, slim = bt_progression.people_view(data), bt_progression.people_view(bt_progression.slim(data))
    assert whole == slim                                     # the bot shapes the slimmed copy
    assert whole["goals"] == {"k1": GOALS["k1"]} and whole["tiers"] == [[0, "A"], [100, "B"]] and whole["holders"] == {"k1": 1}
    assert whole["people"]["tess"]["title"] == ["k1", "Walker Slayer"] and whole["people"]["tess"]["goals"] == {"k1": [1000, 1790000000]}
    assert bt_progression.people_view({})["people"] == {}


# ---- the cards ----------------------------------------------------------------------------------------

def _words(card):
    return json.dumps([card.record, card.alt])


def test_the_resident_sees_their_own_sheet_and_others_do_not(world):
    tess = who(world, "tess")
    own, other = R.resident(book(world), tess, True), R.resident(book(world), tess)
    assert own.record["wallet"] == 120 and own.record["good_traits"] == ["Brave"] and own.record["bad_traits"] == ["Smoker"]
    assert [g["name"] for g in own.record["skills"]] == ["Survivalist", "Combat"] and own.record["skills"][1]["rows"] == [("Axe", 3)]
    assert own.record["rank"] == 3 and own.record["standing"] == {"name": "Neighbor", "have": 2100, "need": 5000, "next": "Pillar"}
    assert other.record["wallet"] is None and other.record["skills"] is None and "wallet" not in other.record["places"]
    assert not any(x in _words(other) for x in ("Brave", "Smoker", "First Aid", "120"))
    world[1].set(R.OPEN_SHEETS, [world[2]["tess"]])
    assert R.resident(book(world), tess).record["good_traits"] == ["Brave"]
    assert own.cast["figure"].look["skin"] == "FemaleBody01" and own.cast["figure"].login == "tess"


def test_hidden_amounts_stay_hidden_even_for_an_open_sheet(world):
    store, files, keys = world
    files.set("economy", F.read_economy(raw(economy({keys["tess"]: 12050, keys["bob"]: 500000}, hidden=True))))
    files.set(R.OPEN_SHEETS, [keys["tess"]])
    assert R.resident(book(world), who(world, "tess")).record["wallet"] is None
    assert R.resident(book(world), who(world, "tess"), True).record["wallet"] == 120        # their own purse, only to them
    t = R.treasury(book(world))
    assert [m for _n, m in t.record["top"]] == [None, None] and "total" not in t.record and "5,000" not in _words(t)
    assert R.board(book(world)).record["boards"]["wallet"]["top"][0][1] is None


def test_a_player_without_any_file(world):
    store, files, keys = world
    files.set("economy", None)
    card = R.resident(book(world), who(world, "bob"), True)
    assert card.record["wallet"] == "not known" and card.record["skills"] is None and card.record["skills_note"]
    assert card.cast["figure"].look == simple_look(keys["bob"]) and R.treasury(book(world)) is None
    assert R.board(book(world)).record["boards"]["wallet"] == {"empty": "not counted yet"}
    assert R.resident(book(world), 10 ** 6) is None


def test_standing():
    tiers = [[0, "A"], [100, "B"]]
    assert R.standing(tiers, 40) == {"name": "A", "have": 40, "need": 100, "next": "B"}
    assert R.standing(tiers, 500) == {"name": "B", "have": 500, "need": 500}
    assert R.standing(tiers, -5) is None and R.standing([], 5) is None


def test_barangay_id(world):
    d = R.barangay_id(book(world), who(world, "tess")).record
    assert (d["title"], d["title_holders"], d["title_for"], d["title_new"]) == ("Walker Slayer", 7, "killed 1,000 zombies", True)
    assert d["next"] == {"title": "Horde Breaker", "have": 2100, "need": 5000, "unit": "zombies"} and d["also"] == "Angler"
    d = R.barangay_id(book(world), who(world, "bob")).record
    assert "title" not in d and d["next"]["title"] == "Angler" and d["next"]["have"] == 12


def test_treasury_counts(world):
    t = R.treasury(book(world), who(world, "tess"))
    assert t.record["me"]["place"] == 2 and t.record["me"]["wallet"] == 120                  # a wallet nobody is known for is left out
    assert t.record["wallets"] == 2 and t.record["total"] == 5120 and t.record["half"] == 1 and sum(t.record["spread"]) == 2
    assert "me" not in R.treasury(book(world)).record


def test_no_card_holds_a_player_key(world):
    b = book(world)
    every = [p for p in range(1, 60) if (world[0].person(p) or {}).get("kind") == R.PLAYERS]
    cards = [f(b, p) for p in every for f in (R.resident, R.barangay_id)] + [R.board(b), R.treasury(b)]
    assert len(every) > 5 and STEAM not in "".join(map(_words, cards))
    assert STEAM not in "".join(p.name for c in cards for p in c.cast.values())


DEATH = {"survivor": "tess", "character_name": "Tess Lim", "survival_time": "23 days, 5 hours", "cause": "Zombie - Bite", "infected": "true",
         "zombie_kills": "1,204", "profession": "Nurse", "death_count": 2, "at": NOW, "place": "near Muldraugh", "died": "9 July"}


def test_memorial(world):
    d = R.memorial(book(world), DEATH).record
    assert (d["name"], d["hours"], d["kills"], d["cause"]) == ("Tess Lim", 557, 1204, "Zombies, bite, infected")
    world[1].put("death", world[2]["tess"], NOW - 30, sheet(world[2]["tess"], weapon={"name": "Axe", "kills": 900}))
    card = R.memorial(book(world), DEATH)
    assert card.prop == "Axe" and card.record["weapon_kills"] == 900 and card.cast["portrait"].look
    stranger = R.memorial(book(world), {"survivor": "newcomer", "cause": ""})
    assert stranger.record["name"] == "newcomer" and stranger.record["kills"] == 0


@pytest.mark.parametrize("cause", ["Player - Killed by Bob Reyes", "Gunshot — by bob"])
def test_a_killer_is_never_named(world, cause):
    assert "ob" not in R.memorial(book(world), {**DEATH, "cause": cause}).record["cause"].lower()


def test_milestones(world):
    tess = who(world, "tess")
    found, seen = R.news(book(world), {})
    assert found == [] and seen[world[2]["tess"]]["kills"] == 1000                 # the first look is silent
    before = {**seen, world[2]["tess"]: {"kills": 0, "days": seen[world[2]["tess"]]["days"]}, "gone": {"kills": 5, "days": 0}}
    found, after = R.news(book(world), before)
    assert found == [(tess, "kills", 1000)] and after["gone"] and R.news(book(world), after)[0] == []
    card = R.milestone(book(world), tess, "kills", 1000)
    assert card.record["title"] == "Walker Slayer" and "1,000 zombies" in card.alt
    assert "100 days" in R.milestone(book(world), tess, "days", 100).alt


# ---- who is on the picture ----------------------------------------------------------------------------------------

def test_a_simple_survivor_is_always_the_same_and_dressed():
    looks = [simple_look(f"user:{i}") for i in range(60)]
    assert looks == [simple_look(f"user:{i}") for i in range(60)] and len({json.dumps(x) for x in looks}) > 50
    assert {x["female"] for x in looks} == {True, False}
    for x in looks:
        types = [w["type"] for w in x["worn"]]
        assert len(types) in (3, 4) and types[0].startswith("Base.Trousers") and x["hair"]["style"] in HAIR[x["female"]]
        assert not (x["female"] and "beard" in x) and all(w.get("tint", CLOTH[0]) in CLOTH for w in x["worn"])
    man, woman = simple_look("a", False), simple_look("a", True)
    assert (man["skin"], woman["skin"]) in [(f"MaleBody0{i}", f"FemaleBody0{i}") for i in range(1, 6)] and man["worn"] == woman["worn"]
    assert [w["type"] for w in simple_look("a", True, "Police Officer")["worn"]] == [f"Base.{c}" for c in WORK[0][1]]


def test_design_then_game_then_simple(world):
    store, files, keys = world
    tess, bob = who(world, "tess"), who(world, "bob")
    assert book(world).person(tess).look["skin"] == "FemaleBody01"                          # BLib2 wrote it
    files.set(R.LAST_DEATH + keys["bob"], {"female": True})
    assert book(world).person(bob).look == simple_look(keys["bob"], True)
    files.set(R.DESIGN + keys["tess"], {"look": {"female": False, "worn": []}, "stage": {"pose": "Salute", "at": .5}})
    p = book(world).person(tess)
    assert (p.look["female"], p.pose, p.at) == (False, "Salute", .5) and book(world).character(tess)["skin"] == "FemaleBody01"
    assert R.board(book(world)).cast and R.memorial(book(world), DEATH).cast["portrait"].pose == "Salute"
    files.set(R.DESIGN + keys["tess"], None)
    assert book(world).person(tess).look["skin"] == "FemaleBody01" and book(world).person(tess).pose == ""


def test_the_dead_are_shown_as_the_death_log_told(world):
    look = R.memorial(book(world), {**DEATH, "survivor": "bob", "female": True, "profession": "Nurse"}).cast["portrait"].look
    assert look == simple_look(world[2]["bob"], True, "Nurse") and look["female"]
    assert R.memorial(book(world), {"survivor": "newcomer", "cause": "", "female": False}).cast["portrait"].look["female"] is False


def test_every_simple_piece_is_in_the_game():
    """Against the real game, where the studio's folders are set up."""
    folders = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "studio", "folders.json")
    if not os.path.isfile(folders):
        pytest.skip("no game folder")
    pytest.importorskip("numpy")
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(folders)), "scripts"))
    import survivor_studio as S
    import survivor_look as L
    closet = S.Closet(json.load(open(folders, encoding="utf8"))[-1:])
    pieces = {*L.TOPS, *L.OVER, *L.LEGS, *L.SHOES, *(c for _w, cs in L.WORK for c in cs)}
    assert {f"Base.{p}" for p in pieces} <= set(closet.clothes)
    assert set(L.HAIR[True]) <= set(closet.hair["female"]) and set(L.HAIR[False]) <= set(closet.hair["male"]) and set(L.BEARDS) <= set(closet.beards)
    for i in range(40):                                      # nothing is taken off again, or left out
        look = simple_look(str(i))
        assert len(closet.clean(look)["worn"]) == len(look["worn"])


def test_steps_are_those_of_the_card():
    pytest.importorskip("numpy")
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "survivor_cards"))
    import templates
    assert R.STEPS == tuple((a, b) for _n, a, b in templates.STEPS)
