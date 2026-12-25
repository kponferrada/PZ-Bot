"""Shared by the survivor card tests: BLib2's character and wallet files, and BT2's people, beside the sample boards."""

import json

import lb_boards
import survivor_files
from lb_help import NOW, filled

GOALS = {"k1": {"title": "Walker Slayer", "need": 1000, "kind": "Kill # zombies"},
         "k2": {"title": "Horde Breaker", "need": 5000, "kind": "Kill # zombies"},
         "f1": {"title": "Angler", "need": 50, "kind": "Catch # fish"}}
PEOPLE = {"at": NOW - 90, "tiers": [[0, "Stranger"], [1000, "Neighbor"], [5000, "Pillar"]], "holders": {"k1": 7}, "goals": GOALS,
          "people": {"tess": {"rep": 2100, "tier": "Neighbor", "fire": 3, "kills": 1400, "title": ["k1", "Walker Slayer"],
                              "also": "Angler", "goals": {"k1": [1000, NOW - 3600], "k2": [2100, None], "f1": [50, 0]}},
                     "bob": {"rep": 0, "tier": "Stranger", "fire": 0, "kills": 2, "title": None, "also": None,
                             "goals": {"f1": [12, None]}}}}
LOOK = {"female": True, "skin": "FemaleBody01", "worn": [{"type": "Base.Shirt_A"}], "held": []}


def sheet(key, at=NOW - 600, **more):
    return {"format": 1, "kind": "character", "player": key, "at": at, "profession": {"id": "nurse", "name": "Nurse"},
            "traits": [{"name": "Brave", "good": True}, {"name": "Smoker", "good": False}],
            "skills": [{"name": "First Aid", "group": "Survivalist", "level": 6}, {"name": "Axe", "group": "Combat", "level": 3},
                       {"name": "Aiming", "group": "Combat", "level": 0}], "look": LOOK, **more}


def economy(wallets, hidden=False, **more):
    return {"format": 1, "kind": "economy", "at": NOW - 60, "by": "balance", "amountsHidden": hidden, "money": {"unit": "cents"},
            "wallets": [{"player": k, "money": v} for k, v in wallets.items()], "days30": {"in": 90000, "out": 40000}, **more}


def raw(doc):
    return json.dumps(doc).encode()


def stores(folder):
    """-> (leaderboards store, character store, {login: player key})"""
    store, files = filled(folder / "lb.db"), survivor_files.Store(folder / "s.db")
    store.set(lb_boards.PEOPLE, PEOPLE)
    keys = {n: store.person(store.find_player(n))["key"] for n in ("tess", "bob", "mang_kanor")}
    return store, files, keys
