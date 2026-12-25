"""lb_store.py: the bot's own copy of BLib2's leaderboards (`leaderboards.db`, SQLite).

BLib2 writes small files from its leaderboard store (`lb_files.py` reads them); each file goes in here in one
transaction, so the panels answer at once, also while the game server is off. A file holds full values, never
additions: the same file twice changes nothing.

Seasons stay: every row carries its season, and a new one starts beside the old one. The store counts nothing and
decides nothing, the figures are the game's. Never in here: PvP victims, the kill log, money.

Every call is plain blocking SQLite: use `asyncio.to_thread` from the bot. One connection, one lock.

Player keys can hold a Steam ID. They stay inside this file: everything outside uses the row number (`who`).
"""

from __future__ import annotations

import datetime
import json
import sqlite3
import threading
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Optional

DB_PATH = Path(__file__).parent / "leaderboards.db"
VERSION = 1
ALL = 0                      # the "season" of the all-time totals

PLAYERS, FACTIONS = "p", "f"
FACTION_PREFIX = "faction:"

_EPOCH = datetime.date(1970, 1, 1)

_SCHEMA = """
CREATE TABLE seasons (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, first_day INTEGER);
CREATE TABLE stats (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE who (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
    login TEXT, name TEXT, faction TEXT, weapon TEXT, weapon_kills INTEGER);
CREATE INDEX who_login ON who (login COLLATE NOCASE);
CREATE TABLE days (season INTEGER, stat INTEGER, day INTEGER, who INTEGER, value REAL NOT NULL,
    PRIMARY KEY (season, stat, day, who)) WITHOUT ROWID;
CREATE TABLE totals (season INTEGER, stat INTEGER, who INTEGER, value REAL NOT NULL,
    PRIMARY KEY (season, stat, who)) WITHOUT ROWID;
CREATE TABLE firsts (season INTEGER, stat INTEGER, day INTEGER NOT NULL, PRIMARY KEY (season, stat)) WITHOUT ROWID;
CREATE TABLE weeks (season INTEGER, board TEXT, week TEXT, place INTEGER, who INTEGER, value REAL NOT NULL,
    name TEXT, title TEXT, PRIMARY KEY (season, board, week, place, who)) WITHOUT ROWID;
CREATE TABLE lives (season INTEGER, who INTEGER, n INTEGER, name TEXT, died INTEGER, days REAL, kills INTEGER,
    weapon TEXT, weapon_kills INTEGER, PRIMARY KEY (season, who, n)) WITHOUT ROWID;
CREATE TABLE files (name TEXT PRIMARY KEY, season TEXT NOT NULL, revision INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""


def day_number(day: datetime.date) -> int:
    return (day - _EPOCH).days


def day_date(number: int) -> datetime.date:
    return _EPOCH + datetime.timedelta(days=int(number))


class Store:
    def __init__(self, path=DB_PATH):
        self.path = str(path)
        self._lock = threading.RLock()
        self.changes = 0            # goes up with every write, so a picture made before is known to be old
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("PRAGMA cache_size=-4096")          # 4 MB: the VPS is small
        found = self._db.execute("PRAGMA user_version").fetchone()[0]
        if found > VERSION:
            self._db.close()
            raise RuntimeError(f"{self.path} is from a newer bot (version {found})")
        if found == 0:
            with self.write():
                for statement in _SCHEMA.split(";\n"):
                    if statement.strip():
                        self._db.execute(statement)
                self._db.execute(f"PRAGMA user_version={VERSION}")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- writing -------------------------------------------------------------

    def write(self) -> "_Write":
        """`with store.write():` one transaction; an exception takes all of it back."""
        return _Write(self)

    def _number(self, table: str, column: str, value: str) -> int:
        row = self._db.execute(f"SELECT id FROM {table} WHERE {column} = ?", (value,)).fetchone()
        if row:
            return row[0]
        return self._db.execute(f"INSERT INTO {table} ({column}) VALUES (?)", (value,)).lastrowid

    def _who(self, cache: dict, key: str) -> int:
        if key not in cache:
            row = self._db.execute("SELECT id FROM who WHERE key = ?", (key,)).fetchone()
            cache[key] = row[0] if row else self._db.execute(
                "INSERT INTO who (key, kind) VALUES (?, ?)",
                (key, FACTIONS if key.startswith(FACTION_PREFIX) else PLAYERS)).lastrowid
        return cache[key]

    def season_number(self, name: str) -> int:
        return self._number("seasons", "name", name)

    def _amounts(self, sql: str, head: tuple, rows: Iterable[tuple]) -> None:
        """rows: (player key, stat, value); a value of 0 is not kept."""
        who, stats, out = {}, {}, []
        for key, stat, value in rows:
            if not value:
                continue
            if stat not in stats:
                stats[stat] = self._number("stats", "name", stat)
            out.append((*head, stats[stat], self._who(who, key), value))
        self._db.executemany(sql, out)

    def put_day(self, season: str, day: datetime.date, rows: Iterable[tuple]) -> None:
        """The full figures of one day: (player key, stat, value). What was there before goes."""
        with self.write():
            s, d = self.season_number(season), day_number(day)
            self._db.execute("DELETE FROM days WHERE season = ? AND stat IN (SELECT id FROM stats) AND day = ?", (s, d))
            self._amounts("INSERT INTO days (season, day, stat, who, value) VALUES (?, ?, ?, ?, ?)", (s, d), rows)

    def put_totals(self, season: str, of_season: Iterable[tuple], of_all: Iterable[tuple]) -> None:
        with self.write():
            for number, rows in ((self.season_number(season), of_season), (ALL, of_all)):
                self._db.execute("DELETE FROM totals WHERE season = ?", (number,))
                self._amounts("INSERT INTO totals (season, stat, who, value) VALUES (?, ?, ?, ?)", (number,), rows)

    def put_people(self, players: Iterable[dict], factions: dict) -> None:
        """players: {key, login, name, faction (its name), weapon, weapon_kills}; factions: {key: name}."""
        with self.write():
            who: dict = {}
            for key, name in factions.items():
                self._db.execute("UPDATE who SET name = ? WHERE id = ?", (name, self._who(who, key)))
            self._db.execute("UPDATE who SET faction = NULL WHERE kind = ?", (PLAYERS,))
            for p in players:
                self._db.execute(
                    "UPDATE who SET login = COALESCE(?, login), name = COALESCE(?, name), faction = ?, weapon = ?, "
                    "weapon_kills = ? WHERE id = ?",
                    (p.get("login"), p.get("name"), p.get("faction"), p.get("weapon"), p.get("weapon_kills"),
                     self._who(who, p["key"])))

    def put_weeks(self, season: str, rows: Iterable[tuple]) -> None:
        """rows: (board, week, place, key, value, name, title)."""
        with self.write():
            s, who = self.season_number(season), {}
            self._db.execute("DELETE FROM weeks WHERE season = ?", (s,))
            self._db.executemany(
                "INSERT INTO weeks (season, board, week, place, who, value, name, title) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(s, b, w, p, self._who(who, k), v, n, t) for b, w, p, k, v, n, t in rows])

    def put_lives(self, season: str, rows: Iterable[tuple]) -> None:
        """rows: (key, n, name, died (epoch s), days, kills, weapon, weapon kills), n = 0 the newest."""
        with self.write():
            s, who = self.season_number(season), {}
            self._db.execute("DELETE FROM lives WHERE season = ?", (s,))
            self._db.executemany(
                "INSERT INTO lives (season, who, n, name, died, days, kills, weapon, weapon_kills) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [(s, self._who(who, k), *rest) for k, *rest in rows])

    def put_firsts(self, season: str, first_day: Optional[datetime.date], firsts: dict) -> None:
        """The season's first day, and for each stat the first day that has figures: {stat: date}. A day already
        known stays when the game later keeps fewer days: its figures are still in here."""
        with self.write():
            s = self.season_number(season)
            if first_day:
                n = day_number(first_day)
                self._db.execute("UPDATE seasons SET first_day = MIN(COALESCE(first_day, ?), ?) WHERE id = ?", (n, n, s))
            self._db.executemany("INSERT INTO firsts VALUES (?, ?, ?) ON CONFLICT (season, stat) DO UPDATE SET "
                                 "day = MIN(day, excluded.day)",
                                 [(s, self._number("stats", "name", stat), day_number(d)) for stat, d in firsts.items()])

    def drop_days(self, season: str, first: datetime.date) -> None:
        """Forget the days from `first` on (a restored backup: they are copied again)."""
        with self.write():
            self._db.execute("DELETE FROM days WHERE season = ? AND stat IN (SELECT id FROM stats) AND day >= ?",
                             (self.season_number(season), day_number(first)))

    # ---- what was read, and small notes ---------------------------------------

    def files(self) -> dict:
        with self._lock:
            return {n: (s, r) for n, s, r in self._db.execute("SELECT name, season, revision FROM files")}

    def set_file(self, name: str, season: str, revision: int) -> None:
        with self.write():
            self._db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (name, season, revision))

    def forget_files(self) -> None:
        """Every file counts as new again."""
        with self.write():
            self._db.execute("DELETE FROM files")

    def get(self, key: str, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key: str, value) -> None:
        with self.write():
            if value is None:
                self._db.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                self._db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                                 (key, json.dumps(value, ensure_ascii=False)))

    # ---- reading ---------------------------------------------------------------

    def _rows(self, sql: str, args: tuple = ()) -> list:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def season(self) -> Optional[tuple]:
        """(name, number, first day or None) of the season being copied, or None before the first file."""
        name = self.get("season")
        rows = self._rows("SELECT id, first_day FROM seasons WHERE name = ?", (name,)) if name else []
        if not rows:
            return None
        return name, rows[0][0], day_date(rows[0][1]) if rows[0][1] is not None else None

    def values(self, kind: str, mode: str, first: Optional[datetime.date] = None,
               last: Optional[datetime.date] = None, stats: Optional[Iterable[str]] = None) -> dict:
        """{stat: [(who, value), ...]}, best first, the same value in the order of the keys, nothing at 0 or below.
        `mode`: "days" (first to last), "season" or "all"."""
        season = self.season()
        if season is None:
            return {}
        names = list(stats) if stats is not None else None
        pick = f" AND s.name IN ({','.join('?' * len(names))})" if names is not None else ""
        if mode == "days":
            # CROSS JOIN: the stats first, so each one is a range of the days' own order
            sql = ("SELECT s.name, d.who, SUM(d.value) AS v, w.key FROM stats s CROSS JOIN days d ON d.season = ? AND "
                   "d.stat = s.id AND d.day BETWEEN ? AND ? JOIN who w ON w.id = d.who WHERE w.kind = ?" + pick +
                   " GROUP BY s.id, d.who")
            args = (season[1], day_number(first), day_number(last), kind, *(names or ()))
        else:
            sql = ("SELECT s.name, t.who, t.value AS v, w.key FROM stats s CROSS JOIN totals t ON t.season = ? AND "
                   "t.stat = s.id JOIN who w ON w.id = t.who WHERE w.kind = ?" + pick)
            args = (ALL if mode == "all" else season[1], kind, *(names or ()))
        out = defaultdict(list)
        for stat, who, value, key in self._rows(sql, args):
            value = round(value, 6)                      # 0.1 + 0.2 and 0.3 are the same place
            if value > 0:
                out[stat].append((-value, key, who))
        for stat, rows in out.items():
            rows.sort()
            out[stat] = [(who, -negative) for negative, _key, who in rows]
        return dict(out)

    def active(self, kind: str, first: datetime.date, last: datetime.date) -> int:
        """How many have any figure in these days."""
        season = self.season()
        if season is None:
            return 0
        return self._rows("SELECT COUNT(DISTINCT d.who) FROM stats s CROSS JOIN days d ON d.season = ? AND "
                          "d.stat = s.id AND d.day BETWEEN ? AND ? JOIN who w ON w.id = d.who WHERE w.kind = ?",
                          (season[1], day_number(first), day_number(last), kind))[0][0]

    def series(self, who: int, stat: str, first: datetime.date, last: datetime.date) -> list:
        """[(date, value)] for every day, the empty ones too."""
        season, found = self.season(), {}
        if season is not None:
            found = dict(self._rows(
                "SELECT day, value FROM days WHERE season = ? AND stat = (SELECT id FROM stats WHERE name = ?) AND "
                "day BETWEEN ? AND ? AND who = ?", (season[1], stat, day_number(first), day_number(last), who)))
        return [(day_date(n), found.get(n, 0)) for n in range(day_number(first), day_number(last) + 1)]

    def first_days(self) -> dict:
        """{stat: the first day that has figures}, this season."""
        season = self.season()
        if season is None:
            return {}
        return {name: day_date(d) for name, d in self._rows(
            "SELECT s.name, f.day FROM firsts f JOIN stats s ON s.id = f.stat WHERE f.season = ?", (season[1],))}

    def stat_names(self, prefix: str = "") -> dict:
        """{number: name} of the stats whose name starts with `prefix`."""
        return {i: n for i, n in self._rows("SELECT id, name FROM stats ORDER BY name") if n.startswith(prefix)}

    def people(self) -> dict:
        """{who: {login, name, faction, kind, key}}; `faction` is the faction's name."""
        rows = self._rows("SELECT id, kind, login, name, faction, key FROM who")
        return {i: {"kind": k, "login": lo, "name": n, "faction": f, "key": key} for i, k, lo, n, f, key in rows}

    def person(self, who: int) -> Optional[dict]:
        rows = self._rows("SELECT kind, login, name, faction, weapon, weapon_kills, key FROM who WHERE id = ?", (who,))
        if not rows:
            return None
        return dict(zip(("kind", "login", "name", "faction", "weapon", "weapon_kills", "key"), rows[0]))

    def find_player(self, login: str) -> Optional[int]:
        """The row of a login name; the exact spelling first, then any case."""
        login = (login or "").strip()
        rows = self._rows("SELECT id, login FROM who WHERE kind = ? AND login = ? COLLATE NOCASE ORDER BY id",
                          (PLAYERS, login)) if login else []
        rows.sort(key=lambda r: r[1] != login)
        return rows[0][0] if rows else None

    def logins(self) -> list:
        return [r[0] for r in self._rows("SELECT login FROM who WHERE kind = ? AND login IS NOT NULL "
                                         "ORDER BY login COLLATE NOCASE", (PLAYERS,))]

    def total(self, who: int, stat: str) -> float:
        """A player's all-time figure."""
        rows = self._rows("SELECT t.value FROM totals t JOIN stats s ON s.id = t.stat WHERE t.season = ? AND "
                          "s.name = ? AND t.who = ?", (ALL, stat, who))
        return rows[0][0] if rows else 0

    def week(self, board: str, week: str) -> list:
        """A closed week as BT2 decided it: [(place, who, value, name, title)]."""
        season = self.season()
        return self._rows("SELECT place, who, value, name, title FROM weeks WHERE season = ? AND board = ? AND week = ? "
                          "ORDER BY place, who", (season[1], board, week)) if season else []

    def week_ids(self, board: str, limit: int = 12) -> list:
        season = self.season()
        return [r[0] for r in self._rows("SELECT DISTINCT week FROM weeks WHERE season = ? AND board = ? "
                                         "ORDER BY week DESC LIMIT ?", (season[1], board, limit))] if season else []

    def weeks_of(self, who: int, board: str, limit: int = 10) -> list:
        """One player's closed weeks, newest first: [(week, place, value, title)]."""
        season = self.season()
        return self._rows("SELECT week, place, value, title FROM weeks WHERE season = ? AND board = ? AND who = ? "
                          "ORDER BY week DESC LIMIT ?", (season[1], board, who, limit)) if season else []

    def lives(self, who: int, limit: int = 10) -> list:
        """Past characters, newest first: [{name, died, days, kills, weapon, weapon_kills}]."""
        season = self.season()
        rows = self._rows("SELECT name, died, days, kills, weapon, weapon_kills FROM lives WHERE season = ? AND "
                          "who = ? ORDER BY n LIMIT ?", (season[1], who, limit)) if season else []
        return [dict(zip(("name", "died", "days", "kills", "weapon", "weapon_kills"), r)) for r in rows]

    def shorter_lives(self, days: float) -> tuple:
        """(how many past characters of this season lived a shorter time, how many are known)."""
        season = self.season()
        if season is None:
            return 0, 0
        return self._rows("SELECT COALESCE(SUM(days < ?), 0), COUNT(*) FROM lives WHERE season = ? AND days IS NOT NULL",
                          (days, season[1]))[0]


class _Write:
    """One transaction; inside another one it is part of that one."""

    def __init__(self, store: Store):
        self.store = store

    def __enter__(self):
        self.store._lock.acquire()
        self.outer = not self.store._db.in_transaction
        try:
            if self.outer:
                self.store._db.execute("BEGIN IMMEDIATE")
        except BaseException:
            self.store._lock.release()
            raise
        return self.store

    def __exit__(self, kind, value, trace):
        try:
            if self.outer:
                self.store._db.execute("COMMIT" if kind is None else "ROLLBACK")
                if kind is None:
                    self.store.changes += 1
        finally:
            self.store._lock.release()
        return False


_store: Optional[Store] = None


def get() -> Store:
    """The bot's store, opened at the first use."""
    global _store
    if _store is None:
        _store = Store(DB_PATH)
    return _store
