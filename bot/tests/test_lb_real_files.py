"""The files of BLib2's real writer (its docs/leaderboards/samples, commit 7513b68e) go in as they are.

`fixtures/leaderboards` is the older, hand-made set the other tests count on; this one says what the game writes."""

import json
from pathlib import Path

import pytest

import lb_boards
import lb_files
import lb_periods
import lb_store
from lb_help import STEAM, copy_all, reindex

FILES = Path(__file__).parent / "fixtures" / "leaderboards_real"


@pytest.fixture
def files():
    return {p.name: p.read_bytes() for p in FILES.glob("*.json")}


@pytest.fixture
def store(tmp_path):
    return lb_store.Store(tmp_path / "lb.db")


def test_every_figure_of_every_file_is_in_the_store(store, files):
    assert len(copy_all(store, files).fetch) == 14
    people = {who: p["key"] for who, p in store.people().items()}

    def lines(doc, pick=lambda v: v):
        for names, who in (("playerStats", "players"), ("factionStats", "factions")):
            for key, values in doc[who].items():
                for stat, value in zip(doc[names], pick(values)):
                    if value:
                        yield (key, stat), value

    def stored(mode, day=None):
        return {(people[who], stat): value for kind in "pf"
                for stat, rows in store.values(kind, mode, day, day).items() for who, value in rows}

    days = [n for n in files if n.startswith("day-")]
    for name in days:
        assert stored("days", lb_periods.date_of(name[4:14])) == dict(lines(json.loads(files[name]))), name
    totals = json.loads(files["totals.json"])
    assert stored("season") == dict(lines(totals, lambda v: v["season"]))
    assert stored("all") == dict(lines(totals, lambda v: v.get("all", v["season"])))
    assert len(days) == 10


def test_revisions_that_skip_numbers_and_old_times_of_closed_days(store, files):
    copy_all(store, files)
    now = store.get("written") + 60
    assert not lb_boards.build_board(store, "zombieKills", "r20261221-20261222", now=now).old, \
        "a closed day keeps its old asOf; how fresh the copy is comes from the index"
    later = reindex(files, sequence=57, revisions={"totals.json": 57})
    assert lb_files.plan(store, later["index.json"]).fetch == ["totals.json"]
    copy_all(store, later)
    assert lb_files.plan(store, files["index.json"]).stop == "backup"


def test_no_steam_id_in_a_panel(store, files):
    copy_all(store, files)
    now = store.get("written") + 60
    panels = [lb_boards.build_all(store, "season", p, now) for p in (0, 1)]
    panels += [lb_boards.build_board(store, b, "season", now=now) for b in lb_boards.BOARDS]
    panels += [lb_boards.build_card(store, w, "season", now=now) for w, p in store.people().items() if p["kind"] == "p"]
    text = "\n".join(line for p in panels for line in lb_boards.text_lines(p))
    assert STEAM not in text and "user:" not in text and "mang_kanor" in text
