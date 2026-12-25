"""lb_store: the same cases BLib2 runs against its own two stores, so Discord and the Chronicle rank alike."""

import datetime
from collections import defaultdict
from pathlib import Path

import lb_help  # noqa: F401  (path)
import lb_store
import pytest

CASES = Path(__file__).parent / "fixtures" / "leaderboard_cases.txt"


def _date(text):
    return datetime.date.fromisoformat(text)


class Game:
    """BLib2's side in a few lines: what its files would hold after the operations of the case file."""

    def __init__(self, store):
        self.store, self.season, self.seen, self.skip = store, None, set(), False
        self.days, self.season_totals = {}, {}
        self.dirty = True

    def open(self, season, day, whole):
        self.season, self.skip = season, False
        self.days[season] = defaultdict(dict)
        self.season_totals[season] = {}
        self.store.season_number(season)
        self.store.set("season", season)
        self.store.put_firsts(season, _date(day), {})
        self.dirty = True

    def batch(self, name):
        self.skip = name in self.seen
        self.seen.add(name)

    def _add(self, key, stat, day, n):
        d, t = self.days[self.season][day], self.season_totals[self.season]
        d[key, stat] = d.get((key, stat), 0) + n
        t[key, stat] = t.get((key, stat), 0) + n

    def add(self, key, stat, day, n):
        self._add(key, stat, day, float(n))

    def fix(self, _rid, key, stat, day, _n, taken):
        self._add(key, stat, day, float(taken))

    def fill(self, name, key, stat, lifetime):
        if name not in self.seen:
            self.seen.add(name)
            t = self.season_totals[self.season]
            t[key, stat] = max(t.get((key, stat), 0), float(lifetime))

    def fillday(self, key, stat, day, value):
        self.days[self.season][day].setdefault((key, stat), float(value))

    def set(self, key, stat, value):
        self.season_totals[self.season][key, stat] = float(value)

    def max(self, key, stat, value):
        t = self.season_totals[self.season]
        t[key, stat] = max(t.get((key, stat), 0), float(value))

    def player(self, key, name):
        pass

    def flush(self):
        rows = lambda d: [(k, s, v) for (k, s), v in d.items()]  # noqa: E731
        for day, d in self.days[self.season].items():
            self.store.put_day(self.season, _date(day), rows(d))
        self.store.put_totals(self.season, rows(self.season_totals[self.season]), [])


def test_the_cases_of_blib2(tmp_path):
    store = lb_store.Store(tmp_path / "lb.db")
    game, boards, series = Game(store), 0, 0
    for line in CASES.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        op, *a = line.split("|")
        if op not in ("board", "series"):
            if op in ("open", "batch") or not game.skip:
                getattr(game, op)(*a)
            continue
        game.flush()
        keys = {who: p["key"] for who, p in store.people().items()}
        if op == "series":
            stat, first, last, player, _, want = a
            who = next(w for w, k in keys.items() if k == player)
            got = [f"{d}={v:g}" for d, v in store.series(who, stat, _date(first), _date(last)) if v]
            assert ",".join(got) == want, line
            series += 1
            continue
        stat, mode, first, last, of, limit, after, _player, _, count, _complete, want = a[:12]
        got = store.values(lb_store.FACTIONS if of == "factions" else lb_store.PLAYERS,
                           "days" if mode == "days" else "season",
                           _date(first) if first else None, _date(last) if last else None).get(stat, [])
        assert len(got) == int(count), line
        cut = list(enumerate(got, 1))[int(after):int(after) + int(limit)]
        assert ",".join(f"{i}:{keys[w]}:{v:g}" for i, (w, v) in cut) == want, line
        boards += 1
    assert boards >= 15 and series >= 1


def test_a_failed_write_changes_nothing(tmp_path):
    store = lb_store.Store(tmp_path / "lb.db")
    store.set("season", "s")
    day = datetime.date(2026, 12, 1)
    store.put_day("s", day, [("user:ann", "zombieKills", 5)])
    before = store.changes
    with pytest.raises(ZeroDivisionError):
        with store.write():
            store.put_day("s", day, [("user:ann", "zombieKills", 9)])
            1 / 0
    assert store.values("p", "days", day, day)["zombieKills"][0][1] == 5
    assert store.changes == before


def test_the_store_opens_again_and_keeps_its_seasons(tmp_path):
    path, day = tmp_path / "lb.db", datetime.date(2026, 12, 1)
    store = lb_store.Store(path)
    for season, kills in (("old", 7), ("new", 1)):
        store.set("season", season)
        store.put_day(season, day, [("user:ann", "zombieKills", kills)])
    store.close()
    store = lb_store.Store(path)
    assert store.values("p", "days", day, day)["zombieKills"][0][1] == 1
    store.set("season", "old")
    assert store.values("p", "days", day, day)["zombieKills"][0][1] == 7


def test_a_login_is_found_in_its_own_spelling_first(tmp_path):
    store = lb_store.Store(tmp_path / "lb.db")
    store.put_people([{"key": "user:Tess", "login": "Tess"}, {"key": "user:tess", "login": "tess"}], {})
    assert store.person(store.find_player("tess"))["login"] == "tess"
    assert store.person(store.find_player("Tess"))["login"] == "Tess"
    assert store.find_player("TESS") is not None
    assert store.find_player("") is None and store.find_player("nobody") is None
